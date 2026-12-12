import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from loader import load

ia = load("import-all/import_all.py")


class ImportAllTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.modules_before = set(sys.modules)
        self.path_before = list(sys.path)

    def tearDown(self):
        for name in set(sys.modules) - self.modules_before:
            del sys.modules[name]
        sys.path[:] = self.path_before
        self.tmp.cleanup()

    def write(self, rel: str, text: str = "") -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def run_main(self, package: str, **env):
        env = {"PACKAGE": package, "WORKING_DIRECTORY": str(self.root), **env}
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = ia.main(env)
        return code, out.getvalue()

    def test_module_names_walks_subpackages_with_the_package_first(self):
        self.write("pkg_a/__init__.py")
        self.write("pkg_a/core.py")
        self.write("pkg_a/ui/__init__.py")
        self.write("pkg_a/ui/window.py")
        self.assertEqual(
            ia.module_names("pkg_a", self.root),
            ["pkg_a", "pkg_a.core", "pkg_a.ui", "pkg_a.ui.window"],
        )

    def test_missing_package_folder_fails(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            ia.module_names("nope", self.root)

    def test_exclusion_globs_and_main_module(self):
        self.assertTrue(ia.is_excluded("pkg.__main__", []))
        self.assertTrue(ia.is_excluded("pkg.legacy.old", ["pkg.legacy.*"]))
        self.assertFalse(ia.is_excluded("pkg.core", ["pkg.legacy.*"]))

    def test_all_good_returns_zero(self):
        self.write("pkg_b/__init__.py")
        self.write("pkg_b/core.py", "VALUE = 1\n")
        code, out = self.run_main("pkg_b")
        self.assertEqual(code, 0)
        self.assertIn("Imported 2/2", out)

    def test_import_error_and_module_level_exception_fail_with_traceback(self):
        self.write("pkg_c/__init__.py")
        self.write("pkg_c/missing.py", "import module_that_does_not_exist\n")
        self.write("pkg_c/boom.py", "raise RuntimeError('boom')\n")
        self.write("pkg_c/leave.py", "raise SystemExit(3)\n")
        self.write("pkg_c/fine.py")
        code, out = self.run_main("pkg_c")
        self.assertEqual(code, 1)
        self.assertIn("Imported 2/5", out)
        self.assertIn("ModuleNotFoundError", out)
        self.assertIn("RuntimeError: boom", out)
        self.assertIn("::error title=import-all::cannot import pkg_c.leave", out)

    def test_excluded_module_is_not_imported(self):
        self.write("pkg_d/__init__.py")
        self.write("pkg_d/bad.py", "raise RuntimeError('boom')\n")
        self.write("pkg_d/__main__.py", "raise RuntimeError('app started')\n")
        code, out = self.run_main("pkg_d", EXCLUDE="pkg_d.bad\n")
        self.assertEqual(code, 0)
        self.assertIn("2 skipped", out)

    def test_qt_platform_only_set_when_asked(self):
        self.write("pkg_e/__init__.py")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("QT_QPA_PLATFORM", None)
            self.run_main("pkg_e")
            self.assertNotIn("QT_QPA_PLATFORM", os.environ)
            self.run_main("pkg_e", QT_PLATFORM="offscreen")
            self.assertEqual(os.environ["QT_QPA_PLATFORM"], "offscreen")

    def test_package_is_required(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            ia.main({"PACKAGE": " "})


if __name__ == "__main__":
    unittest.main()
