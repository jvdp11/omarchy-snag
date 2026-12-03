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
            patch.multiple(snag, STATE=state, JOBS=state / "jobs", THUMBS=state / "thumbs", TMP=state / "tmp", SLOTS=state / "slots"),
            patch.dict(os.environ, {"PATH": f"{self.bin}:{os.environ['PATH']}"}),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.dir.cleanup()

    def job(self, save_as="video"):
        s = dict(snag.DEFAULTS, folder=str(self.out), notify=False)
        info = {"url": "https://example.invalid/v/1", "site": "Example", "kind": "page"}
        return snag.new_job(info, save_as, s)

    def test_admission_refuses_past_the_limit(self):
        with patch.object(snag, "MAX_ACTIVE", 3):
            for _ in range(3):
                self.assertEqual(snag.admit(), "")
                self.job()
            self.assertIn("already running or waiting", snag.admit())

    def test_only_max_running_slots_are_handed_out(self):
        with patch.object(snag, "MAX_RUNNING", 2):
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
        with patch.object(snag, "MAX_RUNTIME", 1):
            snag.Worker(job["id"]).run()
        self.assertLess(time.monotonic() - start, 15)
        done = snag.read_job(job["id"])
        self.assertEqual(done["state"], "error")
        self.assertIn("took longer", done["error"])

    def test_download_stops_at_the_size_limit(self):
        fake_tool(self.bin, "yt-dlp", (
            'for a in "$@"; do case "$a" in temp:*) tmp="${a#temp:}";; esac; done\n'
            'head -c 3000000 /dev/zero > "$tmp/video.part"\n'
            "exec sleep 60\n"))
        job = self.job()
        with patch.object(snag, "MAX_BYTES", 1_000_000):
            snag.Worker(job["id"]).run()
        done = snag.read_job(job["id"])
        self.assertEqual(done["state"], "error")
        self.assertIn("bigger than", done["error"])
        self.assertFalse((snag.TMP / job["id"]).exists())

    def test_gif_conversion_has_a_deadline(self):
        fake_tool(self.bin, "ffmpeg", "exec sleep 60\n")
        job = self.job("gif")
        self.out.mkdir()
        src = self.out / "clip.mp4"
        src.write_bytes(b"\0")
        errors = []
        with patch.object(snag, "GIF_TIMEOUT", 1):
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
