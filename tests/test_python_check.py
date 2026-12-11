import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from loader import load

check = load("python-check/python_check.py")


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class PythonCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_check(self, **env):
        out = io.StringIO()
        with redirect_stdout(out):
            code = check.check(self.root, env)
        return code, out.getvalue()

    def test_compile_reports_the_line_and_leaves_no_cache(self):
        write(self.root, "ok.py", "x = 1\n")
        write(self.root, "pkg/bad.py", "x = 1\ndef f(:\n")
        write(self.root, "venv/skip.py", "def (\n")
        code, out = self.run_check(EXCLUDE="venv")
        self.assertEqual(code, 1)
        self.assertIn("::error file=pkg/bad.py,line=2::SyntaxError", out)
        self.assertNotIn("venv", out)
        self.assertFalse(list(self.root.rglob("__pycache__")))

    def test_compile_can_be_turned_off(self):
        write(self.root, "bad.py", "def (\n")
        self.assertEqual(self.run_check(COMPILE="false")[0], 0)

    def test_runs_unittest_discover(self):
        write(self.root, "tests/test_a.py", "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertTrue(True)\n")
        self.assertEqual(self.run_check(TESTS_DIR="tests")[0], 0)
        write(self.root, "tests/test_b.py", "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.fail()\n")
        self.assertEqual(self.run_check(TESTS_DIR="tests")[0], 1)
        self.assertEqual(self.run_check(TESTS_DIR="tests", PATTERN="test_a.py")[0], 0)

    def test_missing_tests_dir_fails(self):
        code, out = self.run_check(COMPILE="false", TESTS_DIR="nope")
        self.assertEqual(code, 1)
        self.assertIn("tests folder nope not found", out)


if __name__ == "__main__":
    unittest.main()
