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
            patch.object(snag, "limit_notice"),
            patch.dict(os.environ, {"PATH": f"{self.bin}:{os.environ['PATH']}"}),
        ]
        self.notices = [p.start() for p in self.patches][1]

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.dir.cleanup()

    def settings(self, **values):
        snag.save_settings(dict(snag.load_settings(), **values))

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
        self.notices.assert_called_once_with(job["id"])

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
        self.notices.assert_called_once_with(job["id"])
        self.assertFalse((snag.TMP / job["id"]).exists())

    def test_gif_conversion_has_a_deadline(self):
        fake_tool(self.bin, "ffmpeg", "exec sleep 60\n")
        job = self.job("gif")
        self.out.mkdir()
        src = self.out / "clip.mp4"
        src.write_bytes(b"\0")
        errors = []
        with patch.object(snag, "job_limits", return_value=(1, 1024**3, 1)):
            self.assertIsNone(snag.Worker(job["id"]).to_gif(src, self.out, errors))
        self.assertIn("took longer", errors[-1])
        self.assertEqual(list(self.out.glob("*.gif")), [])

    def test_gif_conversion_is_capped(self):
        fake_tool(self.bin, "ffmpeg", 'head -c 2000 /dev/zero > "${@: -1}"\n')
        job = self.job("gif")
        self.out.mkdir()
        src = self.out / "clip.mp4"
        src.write_bytes(b"\0")
        errors = []
        with patch.object(snag, "GIF_MAX_BYTES", 1000):
            self.assertIsNone(snag.Worker(job["id"]).to_gif(src, self.out, errors))
        self.assertIn("try a smaller GIF width", errors[-1])


if __name__ == "__main__":
    unittest.main()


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
