import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from loader import load

build = load("site-build/site_build.py")

STALE = (
    "ERROR: Could not find a version that satisfies the requirement x==2 (from versions: 1)",
    "ERROR: Could not find a version that satisfies the requirement x==2 (from y==1) (from versions: 0.9, 1)",
)


class ParseEnvTests(unittest.TestCase):
    def test_key_value_lines_with_comments_and_blanks(self):
        text = "A=1\n\n# note\n  B = two words \nC=a=b\nD="
        self.assertEqual(build.parse_env(text), {"A": "1", "B": " two words", "C": "a=b", "D": ""})

    def test_a_line_without_equals_or_with_a_bad_name_is_an_error(self):
        for text in ("JUST_A_NAME", "1BAD=x", "A B=x"):
            with self.subTest(text=text), redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit):
                build.parse_env(text)
            self.assertIn("::error", out.getvalue())


class SiteBuildTests(unittest.TestCase):
    """Runs the real script against a tiny project: the command is a Python one-liner."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name, "project")
        self.root.mkdir()
        self.output = Path(self.tmp.name, "output")

    def run_main(self, **overrides):
        py = f'"{sys.executable}"'
        env = {
            "WORKING_DIRECTORY": str(self.root),
            "INSTALL": "",
            "COMMAND": f"{py} -c \"import pathlib; p = pathlib.Path('out'); p.mkdir(); (p / 'index.html').write_text('hello')\"",
            "SITE_DIR": "out",
            "QT": "false",
            "EXTRA_ENV": "",
            "GITHUB_OUTPUT": str(self.output),
            **overrides,
        }
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.dict(os.environ, env):
            try:
                build.main()
                code = 0
            except SystemExit as exit_:
                code = exit_.code
        written = self.output.read_text() if self.output.exists() else ""
        return code, out.getvalue(), written

    def test_a_successful_build_reports_the_folder_and_its_size(self):
        code, out, written = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn(f"path={(self.root / 'out').resolve()}", written)
        self.assertIn("size=5\n", written)
        self.assertIn("Built", out)

    def test_a_failing_command_fails_the_step_with_its_exit_code(self):
        code, out, written = self.run_main(COMMAND=f'"{sys.executable}" -c "raise SystemExit(3)"')
        self.assertEqual(code, 1)
        self.assertIn("exit code 3", out)
        self.assertEqual(written, "")

    def test_a_missing_site_dir_is_an_error(self):
        code, out, _ = self.run_main(SITE_DIR="nowhere")
        self.assertEqual(code, 1)
        self.assertIn("missing or empty", out)

    def test_an_empty_site_dir_is_an_error(self):
        (self.root / "out").mkdir()
        code, out, _ = self.run_main(COMMAND=f'"{sys.executable}" -c "pass"')
        self.assertEqual(code, 1)
        self.assertIn("missing or empty", out)

    def test_empty_html_pages_fail_the_build_and_are_listed(self):
        command = (
            f"{sys.executable!r} -c \"import pathlib; p = pathlib.Path('out/guide'); p.mkdir(parents=True); "
            "pathlib.Path('out/index.html').write_text('x'); (p / 'index.html').touch(); (p / '.nojekyll').touch()\""
        )
        code, out, written = self.run_main(COMMAND=command)
        self.assertEqual(code, 1)
        self.assertIn("1 empty HTML page(s): guide/index.html", out)
        self.assertEqual(written, "")

    def test_the_extra_environment_reaches_the_command(self):
        command = f"{sys.executable!r} -c \"import os, pathlib; p = pathlib.Path('out'); p.mkdir(); (p / 'v').write_text(os.environ['MY_FLAG'])\""
        code, _, _ = self.run_main(COMMAND=command, EXTRA_ENV="MY_FLAG=on")
        self.assertEqual(code, 0)
        self.assertEqual((self.root / "out" / "v").read_text(), "on")

    def test_python_runs_in_utf8_mode_unless_the_caller_says_otherwise(self):
        command = f"{sys.executable!r} -c \"import os, pathlib; p = pathlib.Path('out'); p.mkdir(exist_ok=True); (p / 'v').write_text(os.environ['PYTHONUTF8'])\""
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PYTHONUTF8", None)
            self.run_main(COMMAND=command)
            self.assertEqual((self.root / "out" / "v").read_text(), "1")
            self.run_main(COMMAND=command, EXTRA_ENV="PYTHONUTF8=0")
            self.assertEqual((self.root / "out" / "v").read_text(), "0")

    def test_qt_sets_the_offscreen_platform_and_otherwise_leaves_it_alone(self):
        command = f"{sys.executable!r} -c \"import os, pathlib; p = pathlib.Path('out'); p.mkdir(); (p / 'v').write_text(os.environ.get('QT_QPA_PLATFORM', 'unset'))\""
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("QT_QPA_PLATFORM", None)
            self.run_main(COMMAND=command, QT="true")
            self.assertEqual((self.root / "out" / "v").read_text(), "offscreen")
            (self.root / "out" / "v").unlink()
            (self.root / "out").rmdir()
            self.run_main(COMMAND=command, QT="false")
            self.assertEqual((self.root / "out" / "v").read_text(), "unset")

    def test_qt_on_windows_points_to_the_system_fonts_unless_the_caller_did(self):
        seen = []

        def fake_run(argv, **kwargs):
            seen.append(kwargs["env"].get("QT_QPA_FONTDIR"))
            (self.root / "out").mkdir(exist_ok=True)
            (self.root / "out" / "index.html").write_text("x")
            return mock.Mock(returncode=0)

        with mock.patch.object(build.subprocess, "run", fake_run), mock.patch.dict(os.environ):
            os.environ.pop("QT_QPA_FONTDIR", None)
            with mock.patch.object(build.sys, "platform", "win32"):
                self.run_main(QT="true")
                self.run_main(QT="true", EXTRA_ENV="QT_QPA_FONTDIR=D:/fonts")
                self.run_main(QT="false")
            with mock.patch.object(build.sys, "platform", "linux"):
                self.run_main(QT="true")
        self.assertEqual(seen, ["C:/Windows/Fonts", "D:/fonts", None, None])

    def test_install_runs_pip_with_the_split_arguments_before_the_command(self):
        calls = []

        def fake_run(argv, **kwargs):
            calls.append(argv)
            if kwargs.get("shell"):
                (self.root / "out").mkdir()
                (self.root / "out" / "index.html").write_text("x")
            return mock.Mock(returncode=0)

        def fake_popen(argv, **kwargs):
            calls.append(argv)
            pip = mock.MagicMock(returncode=0, stdout=[])
            pip.__enter__.return_value = pip
            return pip

        with mock.patch.object(build.subprocess, "Popen", fake_popen), mock.patch.object(build.subprocess, "run", fake_run):
            code, _, _ = self.run_main(INSTALL='-e ".[docs]"')
        self.assertEqual(code, 0)
        self.assertEqual(calls[0][1:], ["-m", "pip", "install", "-e", ".[docs]"])
        self.assertEqual(len(calls), 2)

    def fake_pip(self, *attempts):
        """A `pip` module in the project, which `python -m pip` finds first: one (stdout, stderr, exit code) per call."""
        (self.root / "pip.py").write_text(
            "import pathlib, sys\n"
            "log = pathlib.Path('calls')\n"
            "n = len(log.read_text()) if log.exists() else 0\n"
            "log.write_text('x' * (n + 1))\n"
            f"out, err, code = {list(attempts)!r}[n]\n"
            "print(out)\n"
            "print(err, file=sys.stderr)\n"
            "print('last line', file=sys.stderr)\n"
            "sys.exit(code)\n"
        )

    def run_install(self):
        with mock.patch.object(build.time, "sleep") as sleep:
            code, out, _ = self.run_main(INSTALL="x==2")
        calls = len((self.root / "calls").read_text())
        return code, out, calls, [call.args[0] for call in sleep.call_args_list]

    def test_a_version_the_index_does_not_have_yet_is_tried_again(self):
        for number, message in enumerate(STALE):
            with self.subTest(message=message):
                self.fake_pip(("first", message, 1), ("installed", "", 0))
                code, out, calls, waits = self.run_install()
                self.assertEqual((code, calls, waits), (0, 2, [30]))
                self.assertIn("::notice", out)
                (self.root / "calls").unlink()
                (self.root / "out" / "index.html").unlink()
                (self.root / "out").rmdir()

    def test_it_gives_up_after_the_last_wait(self):
        self.fake_pip(*[("", STALE[0], 1)] * 6)
        code, out, calls, waits = self.run_install()
        self.assertEqual((code, calls, waits), (1, 5, [30, 60, 90, 120]))
        self.assertIn("::error title=site-build::pip install failed: x==2", out)
        self.assertFalse((self.root / "out").exists())

    def test_any_other_pip_failure_is_not_tried_again(self):
        for message in ("ERROR: ResolutionImpossible", "ERROR: No matching distribution found for x==2",
                        "ERROR: Could not find a version that satisfies the requirement x==2 (from versions: none)"):
            with self.subTest(message=message):
                self.fake_pip(("", message, 1))
                code, out, calls, waits = self.run_install()
                self.assertEqual((code, calls, waits), (1, 1, []))
                self.assertNotIn("::notice", out)
                self.assertIn("pip install failed", out)
                self.assertFalse((self.root / "out").exists())
                (self.root / "calls").unlink()

    def test_the_output_of_pip_is_printed_inside_its_group(self):
        self.fake_pip(("to stdout", "to stderr", 0))
        _, out, _, _ = self.run_install()
        group = out.split("::group::pip install x==2\n")[1].split("::endgroup::")[0]
        self.assertEqual(group, "to stdout\nto stderr\nlast line\n")

    def test_a_missing_working_directory_is_an_error(self):
        code, out, _ = self.run_main(WORKING_DIRECTORY=str(self.root / "gone"))
        self.assertEqual(code, 1)
        self.assertIn("does not exist", out)


if __name__ == "__main__":
    unittest.main()
