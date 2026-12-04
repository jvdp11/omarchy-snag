import importlib.machinery
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

loader = importlib.machinery.SourceFileLoader("snag", str(Path(__file__).resolve().parents[1] / "bin/snag"))
spec = importlib.util.spec_from_loader(loader.name, loader)
snag = importlib.util.module_from_spec(spec)
loader.exec_module(snag)


class PrivacyTest(unittest.TestCase):
    def test_new_jobs_and_existing_history_are_private(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d) / "state"
            jobs = state / "jobs"
            jobs.mkdir(parents=True)
            old = jobs / "old.json"
            old.write_text("{}")
            old.chmod(0o644)
            with patch.multiple(snag, STATE=state, JOBS=jobs, THUMBS=state / "thumbs", TMP=state / "tmp", SLOTS=state / "slots"):
                snag.new_job({"url": "https://example.invalid", "site": "Example", "kind": "page"}, "video",
                             {**snag.DEFAULTS, "folder": str(Path(d) / "out")})
                self.assertEqual(state.stat().st_mode & 0o777, 0o700)
                self.assertEqual(jobs.stat().st_mode & 0o777, 0o700)
                for path in jobs.iterdir():
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_listing_migrates_permissions_without_new_download(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d) / "state"
            jobs = state / "jobs"
            jobs.mkdir(parents=True)
            with patch.multiple(snag, STATE=state, JOBS=jobs, THUMBS=state / "thumbs", TMP=state / "tmp", SLOTS=state / "slots"), patch.object(snag, "all_jobs", return_value=[]):
                snag.listing()
                self.assertEqual(state.stat().st_mode & 0o777, 0o700)
                self.assertEqual(jobs.stat().st_mode & 0o777, 0o700)


if __name__ == "__main__":
    unittest.main()
