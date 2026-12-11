import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from loader import load

unit = load("python-unit-test/python_unit_test.py")

JUNIT = """<testsuites><testsuite tests="5" failures="1" errors="1" skipped="1"/></testsuites>"""
OK_TEST = "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertTrue(True)\n"
SKIP_TEST = "import unittest\nclass S(unittest.TestCase):\n    @unittest.skip('x')\n    def test_s(self):\n        pass\n"
FAIL_TEST = "import unittest\nclass F(unittest.TestCase):\n    def test_f(self):\n        self.fail()\n"


class PythonUnitTestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cwd = os.getcwd()

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def write(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def run_main(self, **env):
        env.setdefault("WORKING_DIRECTORY", str(self.root))
        env.setdefault("INSTALL", "")
        env.setdefault("GITHUB_STEP_SUMMARY", str(self.root / "summary.md"))
        env.setdefault("GITHUB_OUTPUT", str(self.root / "output.txt"))
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = unit.main(env)
        return code, out.getvalue()

    def test_parse_unittest_counts(self):
        text = "Ran 6 tests in 0.1s\n\nFAILED (failures=2, errors=1, skipped=1)\n"
        self.assertEqual(unit.parse_unittest(text), {"total": 6, "failed": 3, "skipped": 1})
        self.assertEqual(unit.parse_unittest("Ran 1 test in 0s\n\nOK\n"), {"total": 1, "failed": 0, "skipped": 0})

    def test_parse_junit_counts(self):
        report = self.root / "junit.xml"
        report.write_text(JUNIT, encoding="utf-8")
        self.assertEqual(unit.parse_junit(report), {"total": 5, "failed": 2, "skipped": 1})
        self.assertEqual(unit.parse_junit(self.root / "missing.xml"), {"total": 0, "failed": 0, "skipped": 0})

    def test_summary_table(self):
        text = unit.summary("pytest", {"total": 5, "failed": 2, "skipped": 1})
        self.assertIn("| 2 | 2 | 1 |", text)

    def test_pytest_config_detection(self):
        self.assertFalse(unit.has_pytest_config(self.root))
        self.write("pyproject.toml", "[tool.pytest.ini_options]\naddopts = '-q'\n")
        self.assertTrue(unit.has_pytest_config(self.root))

    def test_other_pytest_config_files(self):
        self.write("tox.ini", "[pytest]\n")
        self.assertTrue(unit.has_pytest_config(self.root))

    def test_auto_picks_unittest_without_pytest_or_config(self):
        with mock.patch.object(unit.importlib.util, "find_spec", return_value=None):
            self.assertEqual(unit.resolve_runner("auto", self.root), "unittest")
        with mock.patch.object(unit.importlib.util, "find_spec", return_value=object()):
            self.assertEqual(unit.resolve_runner("auto", self.root), "pytest")
        self.assertEqual(unit.resolve_runner("unittest", self.root), "unittest")

    def test_invalid_runner_fails(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            unit.resolve_runner("nose", self.root)

    def test_unittest_run_writes_summary_and_outputs(self):
        self.write("tests/test_a.py", OK_TEST)
        self.write("tests/test_b.py", SKIP_TEST)
        with mock.patch.object(unit.importlib.util, "find_spec", return_value=None):
            code, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("| 1 | 0 | 1 |", (self.root / "summary.md").read_text())
        self.assertIn("runner=unittest", (self.root / "output.txt").read_text())

    def test_unittest_failure_returns_nonzero(self):
        self.write("tests/test_a.py", FAIL_TEST)
        with mock.patch.object(unit.importlib.util, "find_spec", return_value=None):
            code, _ = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("failed=1", (self.root / "output.txt").read_text())

    def test_missing_tests_dir_fails(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.run_main(TESTS_DIR="nope")

    def test_qt_sets_offscreen_platform(self):
        self.write("tests/test_a.py", OK_TEST)
        with mock.patch.dict(os.environ, {}, clear=False), \
                mock.patch.object(unit.importlib.util, "find_spec", return_value=None):
            os.environ.pop("QT_QPA_PLATFORM", None)
            self.run_main(QT="true")
            self.assertEqual(os.environ["QT_QPA_PLATFORM"], "offscreen")

    def test_install_and_requirements_run_pip(self):
        self.write("tests/test_a.py", OK_TEST)
        with mock.patch.object(unit.subprocess, "run") as run, \
                mock.patch.object(unit.importlib.util, "find_spec", return_value=None):
            run.return_value = mock.Mock(returncode=0, stderr="Ran 0 tests\n")
            self.run_main(INSTALL=".[test] --quiet", REQUIREMENTS="req.txt")
        commands = [call.args[0] for call in run.call_args_list]
        self.assertEqual(commands[0][-2:], ["-r", "req.txt"])
        self.assertEqual(commands[1][-2:], [".[test]", "--quiet"])

    def test_pip_failure_stops_the_run(self):
        with mock.patch.object(unit.subprocess, "run", return_value=mock.Mock(returncode=1)), \
                redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.run_main(INSTALL=".[test]")

    def test_pytest_command_has_junit_and_extra_args(self):
        self.write("tests/test_a.py", OK_TEST)
        with mock.patch.object(unit.subprocess, "run", return_value=mock.Mock(returncode=0)) as run, \
                mock.patch.object(unit.importlib.util, "find_spec", return_value=object()):
            self.run_main(RUNNER="pytest", PYTEST_ARGS="-x -q")
        command = run.call_args.args[0]
        self.assertEqual(command[1:4], ["-m", "pytest", "tests"])
        self.assertTrue(any(arg.startswith("--junitxml=") for arg in command))
        self.assertEqual(command[-2:], ["-x", "-q"])


if __name__ == "__main__":
    unittest.main()
