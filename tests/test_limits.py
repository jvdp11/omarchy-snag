import importlib.machinery
import importlib.util
import os
import signal
from pathlib import Path
import stat
import tempfile
import time
import unittest
from unittest.mock import patch

loader = importlib.machinery.SourceFileLoader("snag_limits", str(Path(__file__).resolve().parents[1] / "bin/snag"))
spec = importlib.util.spec_from_loader(loader.name, loader)
snag = importlib.util.module_from_spec(spec)
loader.exec_module(snag)


def fake_tool(bin_dir: Path, name: str, body: str) -> None:
    path = bin_dir / name
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


class LimitsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = Path(self.dir.name)
        state = d / "state"
        self.bin = d / "bin"
        self.bin.mkdir()
        self.out = d / "out"
        self.patches = [
            patch.multiple(snag, STATE=state, JOBS=state / "jobs", THUMBS=state / "thumbs", TMP=state / "tmp", SLOTS=state / "slots",
                           CONFIG=d / "omarchy-snag.json"),
            patch.object(snag, "notice", return_value=True),
            patch.dict(os.environ, {"PATH": f"{self.bin}:{os.environ['PATH']}"}),
        ]
        self.notices = [p.start() for p in self.patches][1]

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.dir.cleanup()

    def settings(self, **values):
        snag.save_settings(dict(snag.load_settings(), **values))

    def worker(self, job, seconds=60):
        w = snag.Worker(job["id"])
        w.deadline = time.monotonic() + seconds
        return w

    def job(self, save_as="video"):
        s = dict(snag.load_settings(), folder=str(self.out), notify=False)
        info = {"url": "https://example.invalid/v/1", "site": "Example", "kind": "page"}
        return snag.new_job(info, save_as, s)

    def test_a_non_finite_number_in_the_settings_file_falls_back_to_the_default(self):
        snag.CONFIG.write_text('{"maxMinutes": 1e999, "maxSizeMb": -1e999}')
        s = snag.load_settings()
        self.assertEqual((s["maxMinutes"], s["maxSizeMb"]), (5, 1024))

    def test_cancel_while_the_worker_holds_the_admission_lock_cannot_deadlock(self):
        job = self.job()
        w = self.worker(job)

        def while_holding_lock():
            with snag.admission_lock():
                signal.raise_signal(signal.SIGTERM)
                self.assertTrue(w.stop_requested)
                self.assertFalse(w.aborted)
            # The next save notices the signal, exits its lock, then lets run() clean up.
            w.save(force=True, state="downloading")

        with patch.object(w, "download", side_effect=while_holding_lock):
            w.run()
        self.assertTrue(w.aborted)
        self.assertEqual(snag.read_job(job["id"])["state"], "queued")

    def test_a_second_stop_signal_does_not_cut_a_cleanup_short(self):
        job = self.job()
        w = self.worker(job)

        def start_cancel():
            canceled = snag.read_job(job["id"])
            canceled.update(state="canceled")
            snag.write_json(snag.job_path(job["id"]), canceled)
            signal.raise_signal(signal.SIGTERM)
            w.save(force=True)

        def repeat_signal_during_cleanup():
            self.assertTrue(w.aborted)
            signal.raise_signal(signal.SIGTERM)

        with patch.object(w, "download", side_effect=start_cancel), \
                patch.object(w, "remove_outputs", side_effect=repeat_signal_during_cleanup) as cleanup:
            w.run()
        cleanup.assert_called_once_with()
        self.assertEqual(snag.read_job(job["id"])["pid"], 0)

    def test_a_worker_started_for_a_replaced_run_does_nothing(self):
        job = self.job()
        w = snag.Worker(job["id"], "stale-run")
        self.assertIsNone(w.job)
        w.run()  # returns at once
        self.assertEqual(snag.read_job(job["id"])["state"], job["state"])
        self.assertIsNotNone(snag.Worker(job["id"], job["run"]).job)

    def test_defaults_and_settings_are_clamped(self):
        s = snag.load_settings()
        self.assertEqual((s["maxMinutes"], s["maxSizeMb"], s["minFreeGb"], s["parallel"]), (5, 1024, 2, 2))
        self.settings(maxMinutes=100000, maxSizeMb=1, minFreeGb=0, parallel=99)
        s = snag.load_settings()
        self.assertEqual((s["maxMinutes"], s["maxSizeMb"], s["minFreeGb"], s["parallel"]), (240, 50, 1, 4))

    def test_jobs_carry_the_limits_and_yt_dlp_gets_the_size_cap(self):
        self.settings(maxMinutes=15, maxSizeMb=500)
        job = self.job()
        self.assertEqual(snag.job_limits(job), (15 * 60, 500 * 1024**2, 2 * 1024**3))
        cmd = snag.ytdlp_command(job, self.out, self.out, False)
        self.assertEqual(cmd[cmd.index("--max-filesize") + 1], str(500 * 1024**2))

    def test_admission_refuses_past_the_limit(self):
        self.settings(parallel=1)
        with patch.object(snag, "MAX_WAITING", 2):
            for _ in range(3):
                self.assertEqual(snag.admit(), "")
                self.job()
            self.assertIn("already running or waiting", snag.admit())

    def test_only_parallel_slots_are_handed_out(self):
        self.settings(parallel=2)
        a = snag.take_slot(lambda: False)
        b = snag.take_slot(lambda: False)
        self.assertIsNotNone(a)
        self.assertIsNotNone(b)
        self.assertIsNone(snag.take_slot(lambda: True))  # a third waits, until canceled
        os.close(a)
        c = snag.take_slot(lambda: True)
        self.assertIsNotNone(c)  # a freed slot is taken at once
        os.close(b)
        os.close(c)

    def test_download_stops_at_the_runtime_limit(self):
        fake_tool(self.bin, "yt-dlp", "exec sleep 60\n")
        job = self.job()
        start = time.monotonic()
        with patch.object(snag, "job_limits", return_value=(1, 1024**3, 1)):
            snag.Worker(job["id"]).run()
        self.assertLess(time.monotonic() - start, 15)
        done = snag.read_job(job["id"])
        self.assertEqual(done["state"], "error")
        self.assertTrue(done["limit"])
        self.assertIn("-minute limit", done["error"])
        self.notices.assert_called_once_with("_limit", job["id"])

    def test_download_stops_at_the_size_limit(self):
        fake_tool(self.bin, "yt-dlp", (
            'for a in "$@"; do case "$a" in temp:*) tmp="${a#temp:}";; esac; done\n'
            'head -c 3000000 /dev/zero > "$tmp/video.part"\n'
            "exec sleep 60\n"))
        job = self.job()
        with patch.object(snag, "job_limits", return_value=(60, 1_000_000, 1)):
            snag.Worker(job["id"]).run()
        done = snag.read_job(job["id"])
        self.assertEqual(done["state"], "error")
        self.assertIn("limit", done["error"])
        self.notices.assert_called_once_with("_limit", job["id"])
        self.assertFalse((snag.TMP / job["id"]).exists())

    def test_gif_conversion_has_a_deadline(self):
        fake_tool(self.bin, "ffmpeg", "exec sleep 60\n")
        job = self.job("gif")
        self.out.mkdir()
        src = self.out / "clip.mp4"
        src.write_bytes(b"\0")
        w = self.worker(job, seconds=1)
        self.assertIsNone(w.to_gif(src, self.out, []))
        self.assertIn("-minute limit", w.limit)
        self.assertEqual(list(self.out.glob("gif/*.gif")), [])

    def test_gif_conversion_is_capped(self):
        fake_tool(self.bin, "ffmpeg", 'head -c 2000 /dev/zero > "${@: -1}"\n')
        job = self.job("gif")
        self.out.mkdir()
        src = self.out / "clip.mp4"
        src.write_bytes(b"\0")
        errors = []
        with patch.object(snag, "GIF_MAX_BYTES", 1000):
            self.assertIsNone(self.worker(job).to_gif(src, self.out, errors))
        self.assertIn("try a smaller GIF width", errors[-1])
        self.assertEqual(list(self.out.glob("gif/*.gif")), [])

    def test_gif_budget_is_for_the_whole_download(self):
        fake_tool(self.bin, "ffmpeg", 'head -c 600 /dev/zero > "${@: -1}"\n')
        job = self.job("gif")
        self.out.mkdir()
        errors = []
        w = self.worker(job)
        with patch.object(snag, "GIF_MAX_BYTES", 1000):
            for name in ("a.mp4", "b.mp4"):
                (self.out / name).write_bytes(b"\0")
            self.assertIsNotNone(w.to_gif(self.out / "a.mp4", self.out, errors))
            self.assertIsNone(w.to_gif(self.out / "b.mp4", self.out, errors))  # 600 + 600 > 1000
        self.assertEqual(len(list(self.out.glob("gif/*.gif"))), 1)

    def test_gif_filters_cap_both_sides_and_run_in_two_passes(self):
        calls_file = Path(self.dir.name) / "calls"
        fake_tool(self.bin, "ffmpeg", f'echo "$@" >> {calls_file}; head -c 10 /dev/zero > "${{@: -1}}"\n')
        job = self.job("gif")
        self.out.mkdir()
        (self.out / "a.mp4").write_bytes(b"\0")
        self.assertIsNotNone(self.worker(job).to_gif(self.out / "a.mp4", self.out, []))
        calls = calls_file.read_text().splitlines()
        self.assertEqual(len(calls), 2)
        self.assertIn("palettegen", calls[0])
        self.assertNotIn("split", calls[1])
        for c in calls:
            self.assertIn("h='min(960,ih)'", c)
            self.assertIn("force_original_aspect_ratio=decrease", c)

    def test_media_tools_get_a_memory_cap(self):
        import resource, subprocess, sys
        out = subprocess.run([sys.executable, "-c", "import resource; print(resource.getrlimit(resource.RLIMIT_AS)[0])"],
                             capture_output=True, text=True, preexec_fn=snag.media_tool_limits).stdout
        self.assertEqual(int(out), snag.FFMPEG_MEMORY)

    def test_a_finished_download_frees_its_slot_before_the_notification(self):
        fake_tool(self.bin, "yt-dlp", (
            'for a in "$@"; do [ "$next" = 1 ] && [ -z "$out" ] && out="$a"; next=; [ "$a" = -P ] && next=1; done\n'
            'mkdir -p "$out"; echo hi > "$out/clip.mp4"; printf \'SNAGF "%s"\\n\' "$out/clip.mp4"\n'))
        fake_tool(self.bin, "ffmpeg", "exit 1\n")
        fake_tool(self.bin, "ffprobe", "echo 0\n")
        self.settings(parallel=1)
        job = self.job()
        job["options"]["notify"] = True
        snag.write_json(snag.job_path(job["id"]), job)
        snag.Worker(job["id"]).run()
        self.assertEqual(snag.read_job(job["id"])["state"], "done")
        self.notices.assert_called_once_with("_done", job["id"])
        slot = snag.take_slot(lambda: True)  # the only slot is free again
        self.assertIsNotNone(slot)
        os.close(slot)

    def test_an_existing_gif_counts_against_the_gif_budget(self):
        job = self.job("gif")
        self.out.mkdir()
        src = self.out / "in.gif"
        src.write_bytes(b"GIF89a" + b"\0" * 100)
        errors = []
        with patch.object(snag, "job_limits", return_value=(60, 50, 1)):
            self.assertIsNone(self.worker(job).to_gif(src, self.out, errors))
        self.assertIn("over the", errors[-1])
        w = self.worker(job)
        self.assertEqual(w.to_gif(src, self.out, errors), src)  # kept in place, no copy
        self.assertEqual(w.gif_bytes, 106)

    def test_work_folder_is_on_the_same_disk_as_the_output(self):
        self.out.mkdir()
        self.assertEqual(snag.work_dir("20261203-120000-abcd", self.out), snag.TMP / "20261203-120000-abcd")
        with patch.object(snag, "same_disk", return_value=False):
            self.assertEqual(snag.work_dir("20261203-120000-abcd", self.out), self.out / ".snag-20261203-120000-abcd")

    def test_reap_removes_partial_files_of_dead_and_unknown_downloads(self):
        self.out.mkdir()
        dead = self.job()
        side = self.out / f".snag-{dead['id']}"
        side.mkdir(mode=0o700)
        dead.update(created=0, tmp=str(side))
        snag.write_json(snag.job_path(dead["id"]), dead)
        (snag.TMP / dead["id"]).mkdir(parents=True)
        (snag.TMP / "20200101-000000-0000").mkdir()
        waiting = self.job()
        (snag.TMP / waiting["id"]).mkdir()
        snag.reap(snag.all_jobs())
        self.assertEqual(snag.read_job(dead["id"])["state"], "error")
        self.assertFalse(side.exists())
        self.assertFalse((snag.TMP / dead["id"]).exists())
        self.assertFalse((snag.TMP / "20200101-000000-0000").exists())
        self.assertTrue((snag.TMP / waiting["id"]).exists())  # a queued download keeps its folder

    def test_yt_dlp_dies_with_its_worker(self):
        # The worker is killed outright (OOM, kill -9): yt-dlp must not run on without limits.
        import subprocess, sys, textwrap
        fake_tool(self.bin, "yt-dlp", "exec sleep 60\n")
        job = self.job()
        code = textwrap.dedent(f"""
            import importlib.machinery, importlib.util, os
            from pathlib import Path
            loader = importlib.machinery.SourceFileLoader("s", {str(loader.path)!r})
            spec = importlib.util.spec_from_loader(loader.name, loader); s = importlib.util.module_from_spec(spec)
            loader.exec_module(s)
            st = Path({str(snag.STATE)!r})
            s.STATE, s.JOBS, s.THUMBS, s.TMP, s.SLOTS, s.CONFIG = st, st / "jobs", st / "thumbs", st / "tmp", st / "slots", Path({str(snag.CONFIG)!r})
            s.Worker({job["id"]!r}).run()
        """)
        worker = subprocess.Popen([sys.executable, "-c", code])
        for _ in range(50):
            j = snag.read_job(job["id"])
            if j and j.get("pgid"):
                break
            time.sleep(0.1)
        pgid = snag.read_job(job["id"])["pgid"]
        worker.kill()
        worker.wait()
        # Dead: gone, or a zombie (in-process tests make this test runner a subreaper,
        # which then inherits it and doesn't reap it).
        state = ""
        for _ in range(50):
            try:
                state = Path(f"/proc/{pgid}/stat").read_text().rsplit(")", 1)[1].split()[0]
            except OSError:
                state = "gone"
            if state in ("gone", "Z"):
                break
            time.sleep(0.1)
        self.assertIn(state, ("gone", "Z"))

    def test_reap_kills_what_a_dead_worker_left_running(self):
        import subprocess
        job = self.job()
        # A stand-in for yt-dlp: the job id is in its command line, as yt-dlp's temp path is.
        leftover = subprocess.Popen(["bash", "-c", "while :; do sleep 0.2; done", str(snag.TMP / job["id"])],
                                    process_group=0)
        job.update(created=0, pgid=leftover.pid)
        snag.write_json(snag.job_path(job["id"]), job)
        snag.reap(snag.all_jobs())
        self.assertEqual(leftover.wait(timeout=5), -9)

    def test_cancel_removes_only_what_this_download_saved(self):
        job = self.job()
        self.out.mkdir()
        mine = self.out / "mine.mp4"
        theirs = self.out / "theirs.mp4"
        mine.write_bytes(b"x")
        theirs.write_bytes(b"y")
        w = self.worker(job)
        info = mine.stat()
        w.reserved = [{"path": str(mine), "dev": info.st_dev, "inos": [info.st_ino]}]
        w.job["tmp"] = str(snag.TMP / job["id"])
        (snag.TMP / job["id"]).mkdir(parents=True)
        w.abort()
        self.assertEqual(list(self.out.iterdir()), [theirs])
        self.assertFalse((snag.TMP / job["id"]).exists())

    def test_saving_never_replaces_a_file(self):
        self.out.mkdir()
        (self.out / "clip.mp4").write_bytes(b"theirs")
        stage = Path(self.dir.name) / "stage"
        stage.mkdir()
        w = self.worker(self.job())
        saved = []
        for content in (b"one", b"two"):
            (stage / "clip.mp4").write_bytes(content)
            saved.append(w.commit(stage / "clip.mp4", self.out))
        self.assertEqual((self.out / "clip.mp4").read_bytes(), b"theirs")
        self.assertEqual([p.name for p in saved], ["clip (2).mp4", "clip (3).mp4"])
        self.assertEqual([p.read_bytes() for p in saved], [b"one", b"two"])

    def test_two_downloads_saving_the_same_name_at_once_both_keep_theirs(self):
        import threading
        self.out.mkdir()
        workers, saved = [], []
        for i in range(8):
            stage = Path(self.dir.name) / f"stage{i}"
            stage.mkdir()
            (stage / "clip.mp4").write_bytes(str(i).encode())
            workers.append((self.worker(self.job()), stage / "clip.mp4"))
        go = threading.Barrier(len(workers))

        def save(w, src):
            go.wait()
            saved.append(w.commit(src, self.out))
        threads = [threading.Thread(target=save, args=pair) for pair in workers]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        self.assertEqual(len({p.name for p in saved}), 8)
        self.assertEqual(sorted(p.read_bytes() for p in saved), [str(i).encode() for i in range(8)])

    def test_with_no_free_name_nothing_is_replaced(self):
        self.out.mkdir()
        for name in ("clip.mp4", "clip (2).mp4", "clip (3).mp4"):
            (self.out / name).write_bytes(b"theirs")
        stage = Path(self.dir.name) / "stage"
        stage.mkdir()
        (stage / "clip.mp4").write_bytes(b"mine")
        w = self.worker(self.job())
        with patch.object(snag, "MAX_NAMES", 3), self.assertRaises(FileExistsError):
            w.commit(stage / "clip.mp4", self.out)
        self.assertEqual({p.read_bytes() for p in self.out.iterdir()}, {b"theirs"})
        self.assertEqual(w.reserved, [])

    def _commit_while_another_program_takes_the_name(self, cross=False, no_renameat2=False):
        """Another program writes clip.mp4 right after Snag picked that name, just before the
        move: what it wrote must survive, and Snag's file goes beside it."""
        self.out.mkdir()
        stage = Path(self.dir.name) / "stage"
        stage.mkdir()
        (stage / "clip.mp4").write_bytes(b"mine")
        w = self.worker(self.job())
        real_save = w.save

        def save_then_race(*a, **kw):
            real_save(*a, **kw)
            target = self.out / "clip.mp4"
            if any(r["path"] == str(target) for r in w.reserved) and not target.exists():
                target.write_bytes(b"theirs")
        patches = [patch.object(w, "save", side_effect=save_then_race),
                   patch.object(snag, "same_disk", return_value=not cross)]
        if no_renameat2:
            patches.append(patch.object(snag, "_renameat2_noreplace", return_value=False))
        for p in patches:
            p.start()
        try:
            dest = w.commit(stage / "clip.mp4", self.out)
        finally:
            for p in reversed(patches):
                p.stop()
        snag.clean_tmp(w.job)  # normal worker completion removes the cross-device staging directory
        self.assertEqual((self.out / "clip.mp4").read_bytes(), b"theirs")
        self.assertEqual((dest.name, dest.read_bytes()), ("clip (2).mp4", b"mine"))
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["clip (2).mp4", "clip.mp4"])
        w.remove_outputs()  # a cancel afterwards removes only Snag's own file
        self.assertEqual([p.name for p in self.out.iterdir()], ["clip.mp4"])

    def test_a_file_another_program_writes_at_the_last_moment_is_never_replaced(self):
        self._commit_while_another_program_takes_the_name()

    def test_never_replaced_without_renameat2_either(self):
        self._commit_while_another_program_takes_the_name(no_renameat2=True)

    def test_never_replaced_when_copying_to_another_disk(self):
        self._commit_while_another_program_takes_the_name(cross=True)

    def test_where_no_atomic_way_exists_the_file_is_not_saved(self):
        self.out.mkdir()
        stage = Path(self.dir.name) / "stage"
        stage.mkdir()
        (stage / "clip.mp4").write_bytes(b"mine")
        w = self.worker(self.job())
        with patch.object(snag, "_renameat2_noreplace", return_value=False), \
                patch.object(snag.os, "link", side_effect=PermissionError(1, "no hard links")), \
                self.assertRaises(OSError):
            w.commit(stage / "clip.mp4", self.out)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_a_download_named_like_an_existing_file_is_saved_beside_it(self):
        fake_tool(self.bin, "yt-dlp", (
            'for a in "$@"; do [ "$next" = 1 ] && [ -z "$out" ] && out="$a"; next=; [ "$a" = -P ] && next=1; done\n'
            'mkdir -p "$out"; echo new > "$out/clip.mp4"; printf \'SNAGF "%s"\\n\' "$out/clip.mp4"\n'))
        fake_tool(self.bin, "ffprobe", "echo 0\n")
        fake_tool(self.bin, "ffmpeg", "exit 1\n")
        self.out.mkdir()
        (self.out / "clip.mp4").write_text("old\n")
        job = self.job()
        snag.Worker(job["id"]).run()
        done = snag.read_job(job["id"])
        self.assertEqual(done["state"], "done")
        self.assertEqual((self.out / "clip.mp4").read_text(), "old\n")
        self.assertEqual([Path(f).name for f in done["files"]], ["clip (2).mp4"])
        self.assertEqual(Path(done["files"][0]).read_text(), "new\n")

    def test_two_retries_start_one_worker(self):
        job = self.job()
        job.update(state="error")
        snag.write_json(snag.job_path(job["id"]), job)
        with patch.object(snag, "spawn") as spawn:
            snag.cmd_retry([job["id"]])
            snag.cmd_retry([job["id"]])
        self.assertEqual(spawn.call_count, 1)

    def test_reap_keeps_a_job_that_finished_meanwhile(self):
        job = self.job()
        stale = dict(job, created=0)  # what the caller read earlier: still active
        job.update(state="done", created=0)
        snag.write_json(snag.job_path(job["id"]), job)
        snag.reap([stale])
        self.assertEqual(snag.read_job(job["id"])["state"], "done")

    def test_listing_shows_a_dead_download_as_failed(self):
        job = self.job()
        job.update(state="downloading", created=0, pid=0)
        snag.write_json(snag.job_path(job["id"]), job)
        row = next(r for r in snag.listing()["jobs"] if r["id"] == job["id"])
        self.assertEqual(row["state"], "error")

    def test_busy_notifications_are_rate_limited(self):
        snag.private_state()
        with patch.object(snag, "notify") as n:
            for _ in range(5):
                snag.notify_busy("busy")
        self.assertEqual(n.call_count, 1)

    def test_a_limit_stop_kills_children_that_ignore_sigterm(self):
        # yt-dlp exits on SIGTERM, a child it started ignores it and keeps the output pipe open.
        fake_tool(self.bin, "yt-dlp", (
            'for a in "$@"; do case "$a" in temp:*) tmp="${a#temp:}";; esac; done\n'
            "bash -c 'trap \"\" TERM; while :; do head -c 100000 /dev/zero >> \"$0/part\"; sleep 0.1; done' \"$tmp\" &\n"
            "exec sleep 60\n"))
        job = self.job()
        start = time.monotonic()
        with patch.object(snag, "job_limits", return_value=(1, 1024**3, 1)):
            snag.Worker(job["id"]).run()
        self.assertLess(time.monotonic() - start, 15)
        done = snag.read_job(job["id"])
        self.assertEqual(done["state"], "error")
        self.assertIn("-minute limit", done["error"])
        time.sleep(0.5)
        self.assertFalse((snag.TMP / job["id"]).exists())  # nothing still writing into it

    def test_yt_dlp_leaving_a_child_behind_does_not_hang_the_worker(self):
        # yt-dlp exits on its own; a child holding the output pipe must not keep the worker waiting.
        fake_tool(self.bin, "yt-dlp", "bash -c 'trap \"\" TERM; sleep 60' &\nexit 0\n")
        job = self.job()
        start = time.monotonic()
        snag.Worker(job["id"]).run()
        self.assertLess(time.monotonic() - start, 10)
        self.assertEqual(snag.read_job(job["id"])["state"], "error")

    def test_non_finite_numbers_from_yt_dlp_never_reach_the_panel(self):
        import json as _json
        fake_tool(self.bin, "yt-dlp", (
            'echo \'SNAGM {"title": "t", "duration": Infinity}\'\n'
            'echo "SNAGP NaN%|x|y"\n'
            "exit 1\n"))
        job = self.job()
        snag.Worker(job["id"]).run()
        self.assertEqual(snag.read_job(job["id"])["duration"], 0)
        listed = _json.dumps(snag.listing(), allow_nan=False)  # raises on NaN/Infinity
        self.assertIn(job["id"], listed)

    def test_reap_removes_names_a_crashed_download_reserved(self):
        self.out.mkdir()
        job = self.job()
        reserved = self.out / "clip.mp4"
        reserved.write_bytes(b"")
        st = reserved.stat()
        job.update(created=0, reserved=[{"path": str(reserved), "dev": st.st_dev, "inos": [st.st_ino]}])
        snag.write_json(snag.job_path(job["id"]), job)
        snag.reap(snag.all_jobs())
        self.assertFalse(reserved.exists())
        self.assertEqual(snag.read_job(job["id"])["reserved"], [])

    def test_cancel_does_not_remove_the_folder_of_a_retry_started_meanwhile(self):
        job = self.job()
        (snag.TMP / job["id"]).mkdir(parents=True)
        real_sleep = time.sleep

        def retry_meanwhile(_):
            cur = snag.read_job(job["id"])
            cur["state"] = "queued"  # what a retry writes
            snag.write_json(snag.job_path(job["id"]), cur)
        with patch.object(snag.time, "sleep", side_effect=retry_meanwhile):
            snag.cmd_cancel([job["id"]])
        self.assertTrue((snag.TMP / job["id"]).exists())

    def test_auto_mode_is_rate_limited_in_the_service(self):
        qml = (Path(loader.path).parents[1] / "Service.qml").read_text()
        self.assertIn("autoTimes.length >= autoPerMinute", qml)

    def test_a_process_that_left_yt_dlps_session_cannot_hang_or_outlive_the_worker(self):
        marker = Path(self.dir.name) / "stray-pid"
        fake_tool(self.bin, "yt-dlp", (
            'for a in "$@"; do [ "$next" = 1 ] && [ -z "$out" ] && out="$a"; next=; [ "$a" = -P ] && next=1; done\n'
            f"setsid bash -c 'echo $$ > {marker}; exec sleep 100' &\n"
            'mkdir -p "$out"; echo hi > "$out/clip.mp4"; printf \'SNAGF "%s"\\n\' "$out/clip.mp4"\n'
            "sleep 0.5; exit 0\n"))
        fake_tool(self.bin, "ffprobe", "echo 0\n")
        fake_tool(self.bin, "ffmpeg", "exit 1\n")
        self.out.mkdir()
        job = self.job()
        start = time.monotonic()
        snag.Worker(job["id"]).run()
        self.assertLess(time.monotonic() - start, 15)
        self.assertEqual(snag.read_job(job["id"])["state"], "done")
        stray = int(marker.read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(stray, 0)

    def test_a_deep_chain_of_escaped_processes_is_stopped_level_by_level(self):
        pids = Path(self.dir.name) / "chain"
        pids.mkdir()
        # Six levels outside yt-dlp's session, each a live parent of the next.
        fake_tool(self.bin, "yt-dlp", (
            f'mk() {{ echo $BASHPID > {pids}/$1; [ "$1" -gt 0 ] && (mk $(($1 - 1))) & sleep 100; }}\n'
            "export -f mk\n"
            "setsid bash -c 'mk 5' &\n"
            "sleep 1; exit 1\n"))
        job = self.job()
        snag.Worker(job["id"]).run()
        found = [int(p.read_text()) for p in pids.iterdir()]
        self.assertEqual(len(found), 6)
        for pid in found:
            with self.assertRaises(ProcessLookupError, msg=f"pid {pid} survived"):
                os.kill(pid, 0)

    def test_reap_never_removes_a_later_file_under_a_reserved_name(self):
        self.out.mkdir()
        job = self.job()
        name = self.out / "clip.mp4"
        name.write_bytes(b"mine")
        st = name.stat()
        record = {"path": str(name), "dev": st.st_dev, "inos": [st.st_ino]}
        name.unlink()
        name.write_bytes(b"someone else's, same name")  # a new file: another inode
        if name.stat().st_ino == st.st_ino:
            self.skipTest("file system reused the inode")
        job.update(created=0, reserved=[record])
        snag.write_json(snag.job_path(job["id"]), job)
        snag.reap(snag.all_jobs())
        self.assertTrue(name.exists())

    def test_retry_forgets_names_reserved_by_the_earlier_run(self):
        job = self.job()
        job.update(state="canceled", reserved=[{"path": "/x", "dev": 1, "inos": [1]}])
        snag.write_json(snag.job_path(job["id"]), job)
        with patch.object(snag, "spawn"):
            snag.cmd_retry([job["id"]])
        self.assertEqual(snag.read_job(job["id"])["reserved"], [])

    def test_a_failed_download_leaves_no_empty_site_folder(self):
        fake_tool(self.bin, "yt-dlp", "exit 1\n")
        self.settings(perSite=True)
        job = self.job()
        snag.Worker(job["id"]).run()
        self.assertEqual(snag.read_job(job["id"])["state"], "error")
        self.assertEqual(list(self.out.iterdir()) if self.out.exists() else [], [])

    def test_huge_numbers_from_yt_dlp_do_not_crash_the_worker(self):
        fake_tool(self.bin, "yt-dlp", "echo 'SNAGM {\"title\": \"t\", \"duration\": 1" + "0" * 400 + "}'\nexit 1\n")
        job = self.job()
        snag.Worker(job["id"]).run()
        done = snag.read_job(job["id"])
        self.assertEqual((done["state"], done["duration"]), ("error", 0))

    def test_overlong_links_are_not_links(self):
        self.assertEqual(snag.find_url("https://x.com/a/status/1?" + "a" * 5000), "")
        self.assertTrue(snag.find_url("https://x.com/a/status/1"))

    def test_clipboard_reads_are_bounded(self):
        start = time.monotonic()
        out = snag.bounded_output(["yes"], 8192, 2)  # endless output
        self.assertEqual(len(out), 8192)
        out = snag.bounded_output(["sleep", "30"], 8192, 1)  # never answers
        self.assertEqual(out, b"")
        self.assertLess(time.monotonic() - start, 6)

    def test_a_run_that_saves_nothing_fails_cleanly(self):
        fake_tool(self.bin, "yt-dlp", "exit 0\n")
        job = self.job()
        snag.Worker(job["id"]).run()
        done = snag.read_job(job["id"])
        self.assertEqual(done["state"], "error")
        self.assertEqual(done["pid"], 0)

    def test_non_media_extensions_from_yt_dlp_are_rejected(self):
        fake_tool(self.bin, "yt-dlp", (
            'for a in "$@"; do [ "$next" = 1 ] && [ -z "$out" ] && out="$a"; next=; [ "$a" = -P ] && next=1; done\n'
            'mkdir -p "$out"\n'
            'printf "#!/bin/sh\\nid\\n" > "$out/payload.unknown_video"\n'
            'printf \'SNAGF "%s"\\n\' "$out/payload.unknown_video"\n'))
        job = self.job()
        snag.Worker(job["id"]).run()
        done = snag.read_job(job["id"])
        self.assertEqual(done["state"], "error")
        self.assertIn("No video found", done["error"])
        self.assertEqual(list(self.out.iterdir()) if self.out.exists() else [], [])

    def test_fast_download_and_existing_gif_still_enforce_size_and_free_space_limits(self):
        fake_tool(self.bin, "yt-dlp", (
            'for a in "$@"; do [ "$next" = 1 ] && [ -z "$out" ] && out="$a"; next=; [ "$a" = -P ] && next=1; done\n'
            'mkdir -p "$out"; head -c 5000 /dev/zero > "$out/fast.mp4"; printf \'SNAGF "%s"\\n\' "$out/fast.mp4"\n'))
        job = self.job()
        with patch.object(snag, "job_limits", return_value=(60, 1000, 1)):
            snag.Worker(job["id"]).run()
        done = snag.read_job(job["id"])
        self.assertEqual((done["state"], done["limit"]), ("error", True))
        self.assertEqual(list(self.out.iterdir()) if self.out.exists() else [], [])

        # Existing GIF rejected when destination is below min_free.
        gif_job = self.job("gif")
        self.out.mkdir(exist_ok=True)
        src = self.out / "in.gif"
        src.write_bytes(b"GIF89a" + b"\0" * 20)
        errors = []
        with patch.object(snag, "disk_free", return_value=1):
            self.assertIsNone(self.worker(gif_job).to_gif(src, self.out, errors, self.out))
        self.assertIn("left on the disk", errors[-1])

    def test_duplicate_snagf_paths_commit_once_without_deleting_output(self):
        fake_tool(self.bin, "yt-dlp", (
            'for a in "$@"; do [ "$next" = 1 ] && [ -z "$out" ] && out="$a"; next=; [ "$a" = -P ] && next=1; done\n'
            'mkdir -p "$out"; echo video > "$out/clip.mp4"\n'
            'printf \'SNAGF "%s"\\n\' "$out/clip.mp4" "$out/clip.mp4"\n'))
        fake_tool(self.bin, "ffprobe", "echo 0\n")
        fake_tool(self.bin, "ffmpeg", "exit 1\n")
        job = self.job()
        snag.Worker(job["id"]).run()
        done = snag.read_job(job["id"])
        self.assertEqual(done["state"], "done")
        self.assertEqual(len(done["files"]), 1)
        self.assertTrue(Path(done["files"][0]).is_file())

    def test_per_site_cross_disk_commit_checks_free_space_and_copies_atomically(self):
        self.out.mkdir()
        site_dir = self.out / "BBC"
        stage = Path(self.dir.name) / "stage"
        stage.mkdir()
        src = stage / "clip.mp4"
        src.write_bytes(b"video-bytes")
        w = self.worker(self.job())
        with patch.object(snag, "same_disk", return_value=False), patch.object(snag, "disk_free", return_value=1):
            with self.assertRaises(OSError):
                w.commit(src, site_dir)
            self.assertIn("left on the disk", w.limit)
        self.assertEqual(list(site_dir.iterdir()), [])
        w2 = self.worker(self.job())
        with patch.object(snag, "same_disk", return_value=False):
            dest = w2.commit(src, site_dir)
        self.assertEqual(dest.read_bytes(), b"video-bytes")
        self.assertFalse(src.exists())

    def test_cancel_never_clobbers_done_and_superseded_worker_leaves_retry_folder_alone(self):
        job = self.job()
        job.update(state="done", files=[str(self.out / "clip.mp4")])
        snag.write_json(snag.job_path(job["id"]), job)
        snag.cmd_cancel([job["id"]])
        self.assertEqual(snag.read_job(job["id"])["state"], "done")

        # Worker created for an earlier run exits without deleting the retried job's tmp folder.
        j2 = self.job()
        stale_worker = snag.Worker(j2["id"])
        j2.update(state="canceled", pid=0)
        snag.write_json(snag.job_path(j2["id"]), j2)
        with patch.object(snag, "spawn"):
            snag.cmd_retry([j2["id"]])
        retry_tmp = snag.TMP / j2["id"]
        retry_tmp.mkdir(parents=True, exist_ok=True)
        with self.assertRaises(SystemExit):
            stale_worker.save(force=True, pid=999999)
        self.assertTrue(retry_tmp.exists())
        self.assertEqual(snag.read_job(j2["id"])["state"], "queued")

    def test_remove_outputs_never_deletes_a_replacement_file_with_another_inode(self):
        self.out.mkdir()
        w = self.worker(self.job())
        mine = self.out / "clip.mp4"
        mine.write_bytes(b"mine")
        st = mine.stat()
        w.reserved = [{"path": str(mine), "dev": st.st_dev, "inos": [st.st_ino]}]
        mine.unlink()
        mine.write_bytes(b"theirs")
        if mine.stat().st_ino == st.st_ino:
            self.skipTest("file system reused the inode")
        w.remove_outputs()
        self.assertEqual(mine.read_bytes(), b"theirs")

    def test_relative_folder_and_copy_timeout_are_safe(self):
        resolved = snag.folder_of({"folder": "Videos/Snag"})
        self.assertTrue(resolved.is_absolute())
        self.assertTrue(snag.file_uri("Videos/clip.mp4").startswith("file:///"))
        with patch.object(snag.shutil, "which", return_value="/usr/bin/wl-copy"), \
                patch.object(snag.subprocess, "run", side_effect=snag.subprocess.TimeoutExpired("wl-copy", 5)):
            snag.copy_files(["/tmp/clip.mp4"])  # must not raise

    def test_reap_cleans_a_worker_killed_mid_cancel(self):
        self.out.mkdir()
        job = self.job()
        reserved = self.out / "clip.mp4"
        reserved.write_bytes(b"")
        st = reserved.stat()
        side = self.out / f".snag-{job['id']}"
        side.mkdir(mode=0o700)
        job.update(state="canceled", finished=0, pid=999999, tmp=str(side),
                   reserved=[{"path": str(reserved), "dev": st.st_dev, "inos": [st.st_ino]}])
        snag.write_json(snag.job_path(job["id"]), job)
        snag.reap(snag.all_jobs())
        after_reap = snag.read_job(job["id"])
        self.assertEqual(after_reap["state"], "canceled")
        self.assertEqual((after_reap["pid"], after_reap["reserved"]), (0, []))
        self.assertFalse(reserved.exists())
        self.assertFalse(side.exists())


class NotifierSlotsTest(unittest.TestCase):
    def test_waiting_notifications_are_capped(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            with patch.multiple(snag, STATE=state, JOBS=state / "jobs", THUMBS=state / "thumbs", TMP=state / "tmp",
                                SLOTS=state / "slots"), patch.object(snag.subprocess, "Popen") as popen:
                held = [snag.notifier_slot() for _ in range(snag.NOTIFY_SLOTS)]
                self.assertNotIn(None, held)
                self.assertFalse(snag.notice("_done", "20261203-120000-abcd"))
                popen.assert_not_called()
                os.close(held[0])
                self.assertTrue(snag.notice("_done", "20261203-120000-abcd"))
                self.assertEqual(popen.call_count, 1)
                for fd in held[1:]:
                    os.close(fd)

    def test_already_snagged_without_a_free_slot_has_no_buttons(self):
        with tempfile.TemporaryDirectory() as d, patch.object(snag, "notify", return_value="") as n:
            path = Path(d) / "clip.mp4"
            path.touch()
            job = {"id": "20261203-120000-abcd", "files": [str(path)], "size": 1, "site": "X", "options": {}}
            snag.notify_done(job, again=True, buttons=False)
        self.assertEqual(n.call_args.kwargs["wait"], False)
        self.assertFalse(any(a.startswith("--action") for a in n.call_args.args[0]))


class NotifyTextTest(unittest.TestCase):
    def test_remote_text_is_never_an_option_or_markup(self):
        title = '--action=x=<a href="https://evil.example">open</a>'
        with patch.object(snag.shutil, "which", return_value="/usr/bin/notify-send"), \
                patch.object(snag.subprocess, "Popen") as popen:
            snag.notify(["--urgency=normal"], title, title + "\x1b[31m" + "x" * 1000)
        argv = popen.call_args.args[0]
        self.assertEqual(argv[:3], ["notify-send", "--app-name=Snag", "--urgency=normal"])
        self.assertEqual(argv[3], "--")
        self.assertNotIn("<a", argv[4] + argv[5])
        self.assertIn("&lt;a href", argv[4])
        self.assertNotIn("\x1b", argv[5])
        self.assertLessEqual(len(argv[5]), 400 * 5)


class LimitNoticeTest(unittest.TestCase):
    def test_change_limits_opens_the_limits_tab(self):
        job = {"id": "20261203-120000-abcd", "title": "Clip", "error": "Stopped at the 5-minute limit", "options": {}}
        with patch.object(snag, "notify", return_value="limits") as n, patch.object(snag.subprocess, "Popen") as popen:
            snag.notify_limit(job)
        title, body = n.call_args.args[1], n.call_args.args[2]
        self.assertEqual(title, "Snag stopped a download")
        self.assertIn("5-minute limit", body)
        self.assertIn("--action=limits=Change limits", n.call_args.args[0])
        self.assertEqual(popen.call_args.args[0], ["omarchy-shell", "jvdp.snag", "showLimits"])




class DetectTest(unittest.TestCase):
    def test_detect_stdin_gives_up_on_a_stuck_clipboard(self):
        import subprocess, sys
        start = time.monotonic()
        with subprocess.Popen([sys.executable, str(loader.path), "detect", "--stdin"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
            p.stdin.write(b"https://x.com/a/status/1")  # and never closes
            p.stdin.flush()
            out = p.stdout.readline()
            p.wait(timeout=10)
            p.stdin.close()
        self.assertLess(time.monotonic() - start, 8)
        self.assertIn(b'"kind"', out)

    def test_detect_double_dash_treats_option_shaped_text_as_text(self):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with patch.object(snag, "clipboard_text", side_effect=AssertionError("clipboard read")), redirect_stdout(buf):
            snag.cmd_detect(["--", "--clipboard"])
        self.assertIn('"kind": "none"', buf.getvalue())


if __name__ == "__main__":
    unittest.main()
