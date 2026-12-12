import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from loader import load

op = load("optional-pytest/optional_pytest.py")


class OptionalPytestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cwd = os.getcwd()

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def run_main(self, **env):
        env = {"WORKING_DIRECTORY": str(self.root), **env}
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = op.main(env)
        return code, out.getvalue()

    def test_missing_path_is_skipped_with_a_notice(self):
        with mock.patch.object(op.subprocess, "run") as run:
            code, out = self.run_main(TEST_PATH="tests/smoke")
        self.assertEqual(code, 0)
        self.assertIn("::notice", out)
        self.assertIn("no tests yet", out)
        run.assert_not_called()

    def test_path_is_required(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.run_main()

    def test_existing_path_runs_pytest_with_ignore_and_args(self):
        (self.root / "tests").mkdir()
        with mock.patch.object(op.subprocess, "run", return_value=mock.Mock(returncode=0)) as run, \
                mock.patch.object(op.importlib.util, "find_spec", return_value=object()):
            code, _ = self.run_main(TEST_PATH="tests", IGNORE="tests/smoke\n", PYTEST_ARGS="-x -q", TIMEOUT="30")
        self.assertEqual(code, 0)
        command = run.call_args.args[0]
        self.assertEqual(command, [sys.executable, "-m", "pytest", "tests", "--ignore=tests/smoke", "-x", "-q"])
        self.assertEqual(run.call_args.kwargs["timeout"], 30)

    def test_test_failure_is_returned(self):
        (self.root / "tests").mkdir()
        with mock.patch.object(op.subprocess, "run", return_value=mock.Mock(returncode=1)), \
                mock.patch.object(op.importlib.util, "find_spec", return_value=object()):
            code, _ = self.run_main(TEST_PATH="tests")
        self.assertEqual(code, 1)

    def test_no_tests_collected_is_skipped_with_a_notice(self):
        (self.root / "tests").mkdir()
        with mock.patch.object(op.subprocess, "run", return_value=mock.Mock(returncode=5)), \
                mock.patch.object(op.importlib.util, "find_spec", return_value=object()):
            code, out = self.run_main(TEST_PATH="tests")
        self.assertEqual(code, 0)
        self.assertIn("::notice", out)

    def test_timeout_fails(self):
        (self.root / "tests").mkdir()
        expired = op.subprocess.TimeoutExpired(cmd="pytest", timeout=1)
        with mock.patch.object(op.subprocess, "run", side_effect=expired), \
                mock.patch.object(op.importlib.util, "find_spec", return_value=object()), \
                redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.run_main(TEST_PATH="tests", TIMEOUT="1")

    def test_zero_timeout_means_none(self):
        (self.root / "tests").mkdir()
        with mock.patch.object(op.subprocess, "run", return_value=mock.Mock(returncode=0)) as run, \
                mock.patch.object(op.importlib.util, "find_spec", return_value=object()):
            self.run_main(TEST_PATH="tests", TIMEOUT="0")
        self.assertIsNone(run.call_args.kwargs["timeout"])

    def test_pytest_is_installed_when_missing(self):
        (self.root / "tests").mkdir()
        with mock.patch.object(op.subprocess, "run", return_value=mock.Mock(returncode=0)) as run, \
                mock.patch.object(op.importlib.util, "find_spec", return_value=None):
            self.run_main(TEST_PATH="tests")
        self.assertEqual(run.call_args_list[0].args[0][-2:], ["install", "pytest"])

    def test_qt_platform_is_removed_unless_given(self):
        with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            self.assertNotIn("QT_QPA_PLATFORM", op.child_env(""))
            self.assertEqual(op.child_env("minimal")["QT_QPA_PLATFORM"], "minimal")


if __name__ == "__main__":
    unittest.main()
