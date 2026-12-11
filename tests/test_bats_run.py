import io
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from loader import load

bats = load("bats-run/bats_run.py")

TAP = "1..4\nok 1 adds\nnot ok 2 removes\n# (in test file t.bats, line 5)\nok 3 later # skip not yet\nok 4 lists\n"


class BatsRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cwd = os.getcwd()
        os.chdir(self.root)

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def test_parse_tap(self):
        self.assertEqual(bats.parse_tap(TAP), {"passed": 2, "failed": 1, "skipped": 1, "failures": ["removes"]})

    def test_summary_lists_failures(self):
        text = bats.summary(bats.parse_tap(TAP), "tests")
        self.assertIn("| 2 | 1 | 1 |", text)
        self.assertIn("- removes", text)

    def test_no_bats_file_skips(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(bats.main({"TESTS_DIR": "tests"}), 0)
        self.assertIn("skipped", out.getvalue())

    def test_command_options(self):
        with mock.patch.object(bats.shutil, "which", return_value=None):
            args = bats.command(Path("b"), "t", {"JOBS": "4", "FILTER": "x"})
        self.assertEqual(args, ["b", "--recursive", "--formatter", "tap", "--filter", "x", "t"])
        with mock.patch.object(bats.shutil, "which", return_value="/usr/bin/parallel"):
            self.assertIn("--jobs", bats.command(Path("b"), "t", {"JOBS": "4"}))

    def test_main_installs_pinned_tags_and_writes_reports(self):
        (self.root / "tests").mkdir()
        (self.root / "tests" / "a.bats").write_text("@test x { true; }\n")
        env = {"TESTS_DIR": "tests", "RUNNER_TEMP": str(self.root / "tmp"), "TAP_FILE": "out.tap",
               "GITHUB_ENV": "env.txt", "GITHUB_OUTPUT": "out.txt", "GITHUB_STEP_SUMMARY": "sum.md",
               "BATS_VERSION": "v1.14.0", "SUPPORT_VERSION": "v0.3.0", "ASSERT_VERSION": "v2.2.4", "FILE_VERSION": "v0.4.0"}
        calls = []

        def fake_run(args, **kwargs):
            calls.append((args, kwargs))
            return subprocess.CompletedProcess(args, 1, stdout=TAP, stderr="")

        with mock.patch.object(bats.subprocess, "run", side_effect=fake_run), redirect_stdout(io.StringIO()):
            self.assertEqual(bats.main(env), 1)
        clones = [a for a, _ in calls if a[0] == "git"]
        self.assertEqual([c[c.index("--branch") + 1] for c in clones], ["v1.14.0", "v0.3.0", "v2.2.4", "v0.4.0"])
        lib = str(self.root / "tmp" / "bats")
        self.assertEqual(calls[-1][1]["env"]["BATS_LIB_PATH"], lib)
        self.assertEqual(Path("out.tap").read_text(), TAP)
        self.assertEqual(Path("env.txt").read_text(), f"BATS_LIB_PATH={lib}\n")
        self.assertIn("passed=2\nfailed=1\n", Path("out.txt").read_text())
        self.assertIn("removes", Path("sum.md").read_text())

    def test_main_writes_tap_outside_the_checkout_by_default(self):
        (self.root / "tests").mkdir()
        (self.root / "tests" / "a.bats").write_text("@test x { true; }\n")
        env = {"TESTS_DIR": "tests", "RUNNER_TEMP": str(self.root / "tmp"),
               "BATS_VERSION": "v1.14.0", "SUPPORT_VERSION": "v0.3.0", "ASSERT_VERSION": "v2.2.4", "FILE_VERSION": "v0.4.0"}
        run = subprocess.CompletedProcess([], 0, stdout=TAP, stderr="")
        with mock.patch.object(bats.subprocess, "run", return_value=run), redirect_stdout(io.StringIO()):
            bats.main(env)
        self.assertEqual((self.root / "tmp" / "bats-report.tap").read_text(), TAP)
        self.assertFalse(Path("bats-report.tap").exists())


if __name__ == "__main__":
    unittest.main()
