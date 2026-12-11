import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from loader import load

guard = load("text-guard/text_guard.py")


class TextGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "a.md").write_text("hello\nworks at ACME corp\n", encoding="utf-8")
        (self.root / "bin.dat").write_bytes(b"acme\0")
        self.cwd = os.getcwd()
        os.chdir(self.root)

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def run_main(self, names):
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.dict(os.environ, {"PRIVATE_NAMES": names, "PATHS": ".", "EXCLUDE": ""}):
            try:
                guard.main()
                code = 0
            except SystemExit as exit_:
                code = exit_.code
        return code, out.getvalue()

    def test_finds_the_name_case_insensitive_without_printing_it(self):
        code, out = self.run_main("acme, other")
        self.assertEqual(code, 1)
        self.assertIn("::error file=a.md,line=2::private name found", out)
        self.assertNotIn("bin.dat", out)
        printed = [l for l in out.splitlines() if not l.startswith("::add-mask::")]
        self.assertFalse(any("acme" in l.lower() for l in printed))

    def test_no_names_skips(self):
        self.assertEqual(self.run_main(""), (0, "No private names given: skipped\n"))

    def test_clean_files_pass(self):
        self.assertEqual(self.run_main("nobody")[0], 0)


if __name__ == "__main__":
    unittest.main()
