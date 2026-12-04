import contextlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from test_privacy import snag


ROOT = Path(__file__).resolve().parents[1]


class FixtureTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup((fixture := tempfile.TemporaryDirectory()).cleanup)
        self.root = Path(fixture.name)
        self.out = self.root / "out"
        self.out.mkdir()
        state = self.root / "state #"
        scope = patch.multiple(
            snag, STATE=state, JOBS=state / "jobs", THUMBS=state / "thumbs",
            TMP=state / "tmp", SLOTS=state / "slots", CONFIG=self.root / "settings.json",
        )
        scope.start()
        self.addCleanup(scope.stop)

    def job(self):
        return snag.new_job({"url": "https://example.invalid/clip.mp4?ticket=fixture", "site": "Example", "kind": "file"},
                            "video", {**snag.DEFAULTS, "folder": str(self.out), "notify": False})

    def test_explicit_empty_url_never_falls_back_to_clipboard(self):
        with patch.object(snag, "clipboard_text") as clipboard, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(snag.cmd_get(["--quiet", "--", ""]), 1)
            clipboard.assert_not_called()

    def test_automatic_get_obeys_persisted_mode_and_uses_trusted_links(self):
        snag.save_settings({**snag.DEFAULTS, "clipboard": "off"})
        with patch.object(snag, "spawn") as spawn, patch.object(snag, "clipboard_text") as clipboard:
            self.assertEqual(snag.cmd_get(["--auto", "--", "https://www.youtube.com/watch?v=fixture"]), 0)
            spawn.assert_not_called()
            clipboard.assert_not_called()
        snag.save_settings({**snag.DEFAULTS, "clipboard": "auto", "folder": str(self.out), "notify": False})
        with patch.object(snag, "spawn") as spawn, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(snag.cmd_get(["--auto", "--", "https://example.invalid/clip.mp4"]), 0)
            spawn.assert_not_called()
            self.assertEqual(snag.cmd_get(["--auto", "--", "https://www.youtube.com/watch?v=fixture"]), 0)
            self.assertEqual(snag.cmd_get(["--auto", "--", "https://www.youtube.com/watch?v=fixture"]), 0)
            spawn.assert_called_once()

    def test_clipboard_watcher_does_not_read_sensitive_off_or_invalid_settings(self):
        for state, settings in (("sensitive", {"clipboard": "auto"}), ("nil", {"clipboard": "auto"}),
                                ("data", {"clipboard": "off"}), ("data", "invalid")):
            snag.CONFIG.write_text(json.dumps(settings))
            buf = io.StringIO()
            with self.subTest(state=state, settings=settings), patch.dict(os.environ, {"CLIPBOARD_STATE": state}), \
                    patch.object(snag.sys, "stdin", None), contextlib.redirect_stdout(buf):
                self.assertEqual(snag.cmd_detect(["--watch-clipboard"]), 0)
            self.assertEqual(json.loads(buf.getvalue())["kind"], "none")

    def test_explicit_clipboard_respects_sensitive_mime_hint(self):
        with patch.object(snag, "bounded_output", return_value=b"text/plain\nx-kde-passwordManagerHint\n") as capture:
            self.assertEqual(snag.clipboard_text(), "")
        self.assertEqual(capture.call_count, 1)

    def test_private_directory_rejects_symlink_without_modifying_target(self):
        snag.STATE.mkdir()
        other = self.root / "another-directory"
        other.mkdir(mode=0o755)
        snag.JOBS.symlink_to(other, target_is_directory=True)
        with self.assertRaises(OSError):
            snag.private_state(migrate=True)
        self.assertEqual(stat.S_IMODE(other.stat().st_mode), 0o755)
        self.assertEqual(list(other.iterdir()), [])

    def test_invalid_regular_records_are_ignored_and_links_are_not_migrated(self):
        job = self.job()
        path = snag.job_path(job["id"])
        other = self.root / "another-file"
        other.write_text(path.read_text())
        other.chmod(0o644)
        path.unlink()
        path.symlink_to(other)
        self.assertEqual(snag.listing()["jobs"], [])
        self.assertEqual(stat.S_IMODE(other.stat().st_mode), 0o644)
        path.unlink()
        path.hardlink_to(other)
        self.assertEqual(snag.listing()["jobs"], [])
        self.assertEqual(stat.S_IMODE(other.stat().st_mode), 0o644)
        path.unlink()
        path.write_text("[]")
        self.assertEqual(snag.listing()["jobs"], [])

    def test_settings_are_bounded_private_and_only_sent_to_the_ui_on_request(self):
        snag.CONFIG.write_bytes(b" " * (snag.MAX_SETTINGS_JSON + 1))
        self.assertEqual(snag.load_settings()["clipboard"], "off")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(snag.cmd_settings(["set", "parallel", "NaN"]), 1)
        self.assertEqual(snag.cmd_settings(["set", "clipboard", "off"]), 0)
        self.assertEqual(stat.S_IMODE(snag.CONFIG.stat().st_mode), 0o600)
        for flags, sent in (([], False), (["--with-settings"], True)):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                snag.cmd_list(flags)
            self.assertEqual("settings" in json.loads(buf.getvalue()), sent)

    def test_thumbnails_require_the_private_expected_file_and_use_an_encoded_uri(self):
        job = self.job()
        expected = snag.THUMBS / f"{job['id']}.jpg"
        other = self.root / "picture.jpg"
        other.touch()
        job.update(state="done", thumb=str(expected))
        snag.write_json(snag.job_path(job["id"]), job)
        expected.symlink_to(other)
        self.assertEqual(snag.listing()["jobs"][0]["thumbUri"], "")
        expected.unlink()
        expected.touch()
        thumbnail = snag.listing()["jobs"][0]["thumbUri"]
        self.assertEqual(thumbnail, expected.as_uri())
        self.assertIn("%23", thumbnail)
        self.assertEqual(stat.S_IMODE(expected.stat().st_mode), 0o600)

    def test_publication_does_not_replace_a_name_claimed_concurrently(self):
        job = self.job()
        src = self.root / "clip.mp4"
        src.write_bytes(b"original")
        src.chmod(0o755)
        worker = snag.Worker(job["id"])
        rename = snag.rename_new

        def claim_first(source, dest):
            if dest.name == src.name:
                dest.write_bytes(b"other")
            return rename(source, dest)

        with patch.object(snag, "rename_new", side_effect=claim_first):
            saved = worker.commit(src, self.out)
        self.assertEqual((self.out / "clip.mp4").read_bytes(), b"other")
        self.assertEqual(saved.name, "clip (2).mp4")
        self.assertEqual(saved.read_bytes(), b"original")
        self.assertEqual(saved.stat().st_mode & 0o111, 0)

    def test_remove_does_not_delete_a_changed_or_unidentified_file(self):
        job = self.job()
        src = self.root / "clip.mp4"
        src.write_bytes(b"original")
        worker = snag.Worker(job["id"])
        saved = worker.commit(src, self.out)
        worker.save(force=True, state="done", files=[str(saved)], saved=worker.reserved, reserved=[])
        saved.write_bytes(b"updated")
        self.assertFalse(snag.listing()["jobs"][0]["exists"])
        self.assertEqual(snag.cmd_remove([job["id"], "--delete"]), 0)
        self.assertEqual(saved.read_bytes(), b"updated")

        legacy = self.job()
        legacy.update(state="done", files=[str(saved)])
        snag.write_json(snag.job_path(legacy["id"]), legacy)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(snag.cmd_remove([legacy["id"], "--delete"]), 1)
        self.assertTrue(saved.exists())

    def test_old_worker_and_cleanup_do_not_win_over_a_retry(self):
        job = self.job()
        work = self.out / f".snag-{job['id']}-{job['run']}"
        work.mkdir(mode=0o700)
        job.update(state="canceled", copyTmp=str(work), pid=0)
        snag.write_json(snag.job_path(job["id"]), job)
        snag.cmd_clear([])
        self.assertTrue(work.exists())
        with patch.object(snag, "spawn"):
            self.assertEqual(snag.cmd_retry([job["id"]]), 0)
        self.assertFalse(work.exists())
        self.assertIsNone(snag.Worker(job["id"], job["run"]).job)
        self.assertEqual(snag.read_job(job["id"])["state"], "queued")

    def test_spawn_failure_updates_job_and_does_not_leave_a_queue_entry(self):
        job = self.job()
        with patch.object(snag, "spawn", side_effect=OSError):
            self.assertFalse(snag.start_worker(job))
        self.assertEqual(snag.read_job(job["id"])["state"], "error")

    def test_cli_can_cancel_its_worker_and_passes_the_url_only_on_stdin(self):
        user_home = self.root / "home"
        fixture_bin = self.root / "bin"
        fixture_bin.mkdir()
        marker = self.root / "input.json"
        program = fixture_bin / "yt-dlp"
        program.write_text(
            "#!/usr/bin/env python3\nimport json, sys, time\nfrom pathlib import Path\n"
            f"Path({str(marker)!r}).write_text(json.dumps([sys.argv[1:], sys.stdin.readline().rstrip()]))\n"
            "time.sleep(60)\n"
        )
        program.chmod(0o700)
        env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS")}
        env.update(HOME=str(user_home), XDG_STATE_HOME=str(self.root / "xdg"), XDG_RUNTIME_DIR=str(self.root),
                   PATH=f"{fixture_bin}:{env['PATH']}", PYTHONDONTWRITEBYTECODE="1")

        def cli(*args):
            return subprocess.run([str(ROOT / "bin/snag"), *args], env=env, capture_output=True,
                                  text=True, timeout=10, check=True).stdout.strip()

        cli("settings", "set", "folder", str(self.out))
        cli("settings", "set", "notify", "false")
        url = "https://example.invalid/fixture.mp4?token=sample"
        jid = cli("get", "--quiet", "--", url)
        self.addCleanup(cli, "cancel", jid)
        path = self.root / "xdg" / "omarchy-snag" / "jobs" / f"{jid}.json"
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            row = json.loads(path.read_text())
            if marker.exists() and row.get("pgid"):
                break
            time.sleep(0.05)
        argv, payload = json.loads(marker.read_text())
        self.assertEqual(payload, url)
        self.assertNotIn(url, argv)
        self.assertGreater(row["pgid"], 0)
        cli("cancel", jid)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            row = json.loads(path.read_text())
            if row["pid"] == 0:
                break
            time.sleep(0.05)
        self.assertEqual((row["state"], row["pid"], row["tmp"]), ("canceled", 0, ""))
        self.assertFalse((path.parents[1] / "tmp" / jid).exists())

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg tools unavailable")
    def test_real_media_tools_accept_generated_local_video_and_palette(self):
        src = self.root / "generated clip.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=128x72:rate=15",
                        "-t", "1", "-c:v", "mpeg4", str(src)], check=True, timeout=15)
        job = self.job()
        worker = snag.Worker(job["id"])
        worker.deadline = time.monotonic() + 30
        errors = []
        with patch.object(snag, "disk_free", return_value=10 * 1024**3):
            gif = worker.to_gif(src, self.root, errors, self.out)
        self.assertIsNotNone(gif, errors)
        self.assertEqual(gif.read_bytes()[:3], b"GIF")
        thumb = Path(worker.thumbnail(str(src)))
        self.assertEqual(thumb.read_bytes()[:2], b"\xff\xd8")
        self.assertEqual(stat.S_IMODE(thumb.stat().st_mode), 0o600)


class BoundaryTest(unittest.TestCase):
    def test_auto_uses_https_and_exact_known_hosts(self):
        for url in ("http://x.com/a/status/1", "https://example.invalid/clip.mp4",
                    "https://extra.x.com/a/status/1", "https://x.com:8443/a/status/1"):
            with self.subTest(url=url):
                self.assertTrue(snag.detect(url)["url"])
                self.assertFalse(snag.detect(url).get("auto"))
        self.assertTrue(snag.detect("https://www.x.com/a/status/1")["auto"])
        for url in ("https://user:pass@x.com/a/status/1", "https://example.invalid:bad/clip.mp4"):
            self.assertFalse(snag.detect(url)["url"])
        self.assertEqual(snag.detect("https://www.facebook.com/watch?v=123&tracking=42")["url"],
                         "https://facebook.com/watch?v=123")

    def test_downloader_argv_does_not_contain_the_url_and_output_is_bounded(self):
        job = {"options": snag.DEFAULTS, "kind": "file", "as": "video", "url": "https://example.invalid/clip.mp4?k=x"}
        cmd = snag.ytdlp_command(job, Path("/stage"), Path("/tmp"), False)
        self.assertIn("--no-plugin-dirs", cmd)
        self.assertNotIn(job["url"], cmd)
        self.assertEqual(cmd[-2:], ["--batch-file", "-"])
        pipe = io.BytesIO(b"x" * (snag.MAX_TOOL_LINE + 2048) + b"\nSNAGP 15.0%|1|5\n")
        self.assertEqual(list(snag.tool_lines(pipe)), ["SNAGP 15.0%|1|5"])

    def test_markup_from_clipboard_and_settings_does_not_reach_shared_tooltips(self):
        widget = (ROOT / "BarWidget.qml").read_text()
        service = (ROOT / "Service.qml").read_text()
        # Remote titles, link previews, and errors go to explicit plain-text components.
        for title in ("Caption: Text", "text: row.job.title", "text: root.jobMeta"):
            self.assertRegex(widget, rf"(?s)(?:{re.escape(title)}.{{0,70}}textFormat: Text.PlainText|"
                                     rf"textFormat: Text.PlainText.{{0,30}}{re.escape(title)})")
        tooltip_values = re.findall(r"^\s*tooltipText:\s*(.+)$", widget, re.M)
        self.assertTrue(tooltip_values)
        self.assertTrue(all(re.fullmatch(r'"[^"]+"|root\.opened \? "" : root\.tooltip\(\)', value)
                            for value in tooltip_values))
        tooltip = widget.split("function tooltip() {", 1)[1].split("\n  }", 1)[0]
        self.assertNotIn("clipLink", tooltip)
        self.assertNotIn("folder", tooltip)
        self.assertNotIn('"--clipboard"', widget)
        self.assertIn("running: root.settingsLoaded && root.clipboardMode", service)
        self.assertIn("JSON.stringify({ active: root.activeCount, progress: root.progress })", service)
