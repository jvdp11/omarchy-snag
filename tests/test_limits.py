import importlib.machinery
import importlib.util
import os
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
        self.assertIsNone(w.to_gif(src, self.out, self.out, []))
        self.assertIn("-minute limit", w.limit)
        self.assertEqual(list(self.out.glob("*.gif")), [])

    def test_gif_conversion_is_capped(self):
        fake_tool(self.bin, "ffmpeg", 'head -c 2000 /dev/zero > "${@: -1}"\n')
        job = self.job("gif")
        self.out.mkdir()
        src = self.out / "clip.mp4"
        src.write_bytes(b"\0")
        errors = []
        with patch.object(snag, "GIF_MAX_BYTES", 1000):
            self.assertIsNone(self.worker(job).to_gif(src, self.out, self.out, errors))
        self.assertIn("try a smaller GIF width", errors[-1])
        self.assertEqual(list(self.out.glob("*.gif")), [])

    def test_gif_budget_is_for_the_whole_download(self):
        fake_tool(self.bin, "ffmpeg", 'head -c 600 /dev/zero > "${@: -1}"\n')
        job = self.job("gif")
        self.out.mkdir()
        errors = []
        w = self.worker(job)
        with patch.object(snag, "GIF_MAX_BYTES", 1000):
            for name in ("a.mp4", "b.mp4"):
                (self.out / name).write_bytes(b"\0")
            self.assertIsNotNone(w.to_gif(self.out / "a.mp4", self.out, self.out, errors))
            self.assertIsNone(w.to_gif(self.out / "b.mp4", self.out, self.out, errors))  # 600 + 600 > 1000
        self.assertEqual(len(list(self.out.glob("*.gif"))), 1)

    def test_gif_filters_cap_both_sides_and_run_in_two_passes(self):
        fake_tool(self.bin, "ffmpeg", 'echo "$@" >> "$(dirname "${@: -1}")/calls"; head -c 10 /dev/zero > "${@: -1}"\n')
        job = self.job("gif")
        self.out.mkdir()
        (self.out / "a.mp4").write_bytes(b"\0")
        self.assertIsNotNone(self.worker(job).to_gif(self.out / "a.mp4", self.out, self.out, []))
        calls = (self.out / "calls").read_text().splitlines()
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
            'echo hi > "$out/clip.mp4"; echo "SNAGF $out/clip.mp4"\n'))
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

    def test_an_existing_gif_is_checked_before_it_is_moved(self):
        job = self.job("gif")
        self.out.mkdir()
        src = Path(self.dir.name) / "in.gif"
        src.write_bytes(b"GIF89a" + b"\0" * 100)
        errors = []
        with patch.object(snag, "disk_free", return_value=1), patch.object(snag, "same_disk", return_value=False):
            self.assertIsNone(self.worker(job).to_gif(src, self.out, self.out, errors))
        self.assertTrue(src.exists())
        self.assertIn("left on the disk", errors[-1])
        with patch.object(snag, "job_limits", return_value=(60, 50, 1)):
            self.assertIsNone(self.worker(job).to_gif(src, self.out, self.out, errors))
        self.assertIn("over the", errors[-1])
        self.assertEqual(list(self.out.glob("*.gif")), [])

    def test_work_folder_is_on_the_same_disk_as_the_output(self):
        self.out.mkdir()
        self.assertEqual(snag.work_dir("20261203-120000-abcd", self.out), snag.TMP / "20261203-120000-abcd")
        with patch.object(snag, "same_disk", return_value=False):
            self.assertEqual(snag.work_dir("20261203-120000-abcd", self.out), self.out / ".snag-20261203-120000-abcd")

    def test_reap_removes_partial_files_of_dead_and_unknown_downloads(self):
        self.out.mkdir()
        dead = self.job()
        side = self.out / f".snag-{dead['id']}"
        side.mkdir()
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
        for _ in range(30):
            try:
                os.kill(pgid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        with self.assertRaises(ProcessLookupError):
            os.kill(pgid, 0)

    def test_reap_kills_what_a_dead_worker_left_running(self):
        import subprocess
        job = self.job()
        # A stand-in for yt-dlp: the job id is in its command line, as yt-dlp's temp path is.
        leftover = subprocess.Popen(["bash", "-c", "while :; do sleep 0.2; done", job["id"]], process_group=0)
        job.update(created=0, pgid=leftover.pid)
        snag.write_json(snag.job_path(job["id"]), job)
        snag.reap(snag.all_jobs())
        self.assertEqual(leftover.wait(timeout=5), -9)

    def test_cancel_leaves_nothing_behind(self):
        job = self.job("gif")
        self.out.mkdir()
        w = self.worker(job)
        done, partial = self.out / "done.gif", self.out / "half.gif"
        done.write_bytes(b"x")
        partial.write_bytes(b"x")
        w.outputs, w.partial = [str(done)], partial
        w.job["tmp"] = str(snag.TMP / job["id"])
        (snag.TMP / job["id"]).mkdir(parents=True)
        w.abort()
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertFalse((snag.TMP / job["id"]).exists())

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

    def test_a_run_that_saves_nothing_fails_cleanly(self):
        fake_tool(self.bin, "yt-dlp", "exit 0\n")
        job = self.job()
        snag.Worker(job["id"]).run()
        done = snag.read_job(job["id"])
        self.assertEqual(done["state"], "error")
        self.assertEqual(done["pid"], 0)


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
        job = {"id": "20261203-120000-abcd", "files": ["/x/clip.mp4"], "size": 1, "site": "X", "options": {}}
        with patch.object(snag, "notify", return_value="") as n:
            snag.notify_done(job, again=True, buttons=False)
        self.assertEqual(n.call_args.kwargs["wait"], False)
        self.assertFalse(any(a.startswith("--action") for a in n.call_args.args[0]))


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


if __name__ == "__main__":
    unittest.main()
