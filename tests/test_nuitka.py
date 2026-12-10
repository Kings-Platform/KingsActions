import types
import unittest
from pathlib import Path

from loader import load

nuitka = load("nuitka/nuitka.py")

ENTRY = "demo_app"
OUTPUT_DIR = Path("/work/dist")
MODULE = types.SimpleNamespace(
    __name__=ENTRY,
    __app_name__="Demo",
    __version__="1.2.3",
    __icon_win__="assets/icon.ico",
    __company__="Acme",
    __description__="A demo app",
    __copyright__="(c) Acme",
)


def original_command(python: str) -> list[str]:
    """The argv of the first, hard-coded version of this script, kept verbatim as a reference."""
    return [
        python,
        "-m",
        "nuitka",
        "--onefile",
        "--assume-yes-for-downloads",
        "--show-progress",
        "--enable-plugin=pyqt6",
        "--windows-console-mode=disable",
        "--windows-icon-from-ico=assets/icon.ico",
        "--windows-product-name=Demo",
        "--windows-product-version=1.2.3.0",
        "--windows-file-version=1.2.3.0",
        "--windows-company-name=Acme",
        "--windows-file-description=A demo app",
        "--copyright=(c) Acme",
        f"--include-data-dir={ENTRY}/assets={ENTRY}/assets",
        "--include-data-files=pyproject.toml=pyproject.toml",
        "--include-package-data=tzdata",
        "--output-filename=Demo",
        f"--output-dir={OUTPUT_DIR}",
        ENTRY,
    ]


class BuildCommandTests(unittest.TestCase):
    def build(self, **kwargs):
        return nuitka.build_command("py", ENTRY, MODULE, OUTPUT_DIR, **kwargs)

    def test_defaults_have_no_plugin_data_or_extras(self):
        cmd = self.build()
        self.assertFalse([a for a in cmd if a.startswith("--enable-plugin")])
        self.assertFalse([a for a in cmd if a.startswith("--include-data-dir")])
        self.assertFalse([a for a in cmd if a.startswith("--include-package-data")])
        self.assertIn("--windows-console-mode=disable", cmd)
        self.assertIn("--onefile", cmd)
        self.assertEqual(cmd[-1], ENTRY)

    def test_windows_metadata_comes_from_the_module(self):
        cmd = self.build()
        self.assertIn("--windows-product-name=Demo", cmd)
        self.assertIn("--windows-product-version=1.2.3.0", cmd)
        self.assertIn("--windows-company-name=Acme", cmd)
        self.assertIn("--output-filename=Demo", cmd)

    def test_identical_to_the_original_argv_with_its_flags(self):
        cmd = self.build(
            plugins="pyqt6",
            include_data_dir="{entry}/assets={entry}/assets",
            include_package_data="tzdata",
        )
        self.assertEqual(cmd, original_command("py"))

    def test_multiple_plugins_and_dirs_become_one_flag_each(self):
        cmd = self.build(plugins="pyqt6 numpy", include_data_dir="a=a b=b")
        self.assertIn("--enable-plugin=pyqt6", cmd)
        self.assertIn("--enable-plugin=numpy", cmd)
        self.assertIn("--include-data-dir=a=a", cmd)
        self.assertIn("--include-data-dir=b=b", cmd)

    def test_console_mode_is_passed_through(self):
        self.assertIn("--windows-console-mode=force", self.build(console_mode="force"))

    def test_extra_args_are_shell_split_and_precede_the_output_flags(self):
        cmd = self.build(extra_args='--include-module=foo "--company-note=a b"')
        self.assertIn("--include-module=foo", cmd)
        self.assertIn("--company-note=a b", cmd)
        self.assertLess(cmd.index("--include-module=foo"), cmd.index("--output-filename=Demo"))


class CheckRequiredAttrsTests(unittest.TestCase):
    def test_missing_attribute_exits(self):
        incomplete = types.SimpleNamespace(__name__="m", __app_name__="x")
        with self.assertRaises(SystemExit):
            nuitka.check_required_attrs(incomplete)

    def test_complete_module_passes(self):
        nuitka.check_required_attrs(MODULE)


if __name__ == "__main__":
    unittest.main()
