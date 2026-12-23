import io
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from loader import load

python_lock = load("python-lock/python_lock.py")

EXPORTED = """coverage==7.18.0
colorama==0.4.6 ; sys_platform == 'win32'
iniconfig @ https://example.invalid/iniconfig-2.1.0-py3-none-any.whl
sampleproject @ git+https://example.invalid/sampleproject@0123456789abcdef
"""


NO_REQUIRES_PYTHON = "warning: No `requires-python` value found in the workspace. Defaulting to `>=3.13`.\n"

# Written by hand: a project with no dependency needs no index, only the uv wheel.
PYPROJECT = '[project]\nname = "probe"\nversion = "1"\nrequires-python = ">=3.13"\n'
LOCK = """version = 1
revision = 3
requires-python = ">=3.13"

[[package]]
name = "probe"
version = "1"
source = { virtual = "." }
"""


def pypi_reachable() -> bool:
    try:
        socket.create_connection(("pypi.org", 443), timeout=3).close()
    except OSError:
        return False
    return True


class PythonLockTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # A space, as in some runner work folders.
        self.root = (Path(tmp.name) / "a b").resolve()
        self.project = self.root / "project"
        self.project.mkdir(parents=True)
        self.out = io.StringIO()
        self.calls = []

    def lock(self):
        (self.project / "uv.lock").write_text("", encoding="utf-8")

    def run_main(self, export=(0, EXPORTED, ""), install=0, **env):
        def run(command, **kwargs):
            self.calls.append((command, kwargs))
            if "export" in command:
                return subprocess.CompletedProcess(command, *export)
            return subprocess.CompletedProcess(command, install)

        env = {"WORKING_DIRECTORY": str(self.project), "RUNNER_TEMP": str(self.root),
               "GITHUB_ENV": str(self.root / "env"), "GITHUB_OUTPUT": str(self.root / "output"), **env}
        with mock.patch.object(python_lock.subprocess, "run", run), mock.patch.dict(os.environ, env), \
                redirect_stdout(self.out):
            return python_lock.main(env)

    def read(self, name):
        path = self.root / name
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def constraint_files(self):
        return sorted(self.root.glob("python-lock-*/constraints.txt"))

    def test_without_a_lock_nothing_is_installed_or_set(self):
        self.assertEqual(self.run_main(), 0)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.read("output"), "locked=false\n")
        self.assertEqual(self.read("env"), "")
        self.assertEqual(len(self.out.getvalue().splitlines()), 1)

    def test_missing_working_directory_fails(self):
        with self.assertRaises(SystemExit):
            self.run_main(WORKING_DIRECTORY=str(self.root / "typo"))
        self.assertIn("::error title=python-lock::", self.out.getvalue())

    def test_lock_sets_pip_constraint_to_a_file_uri(self):
        self.lock()
        self.assertEqual(self.run_main(), 0)
        (file,) = self.constraint_files()
        self.assertEqual(self.read("env"), f"PIP_CONSTRAINT={file.as_uri()}\n")
        self.assertNotIn(" ", file.as_uri())
        self.assertEqual(self.read("output"), "locked=true\n")

    def test_version_control_lines_are_left_out_and_named(self):
        self.lock()
        self.run_main()
        (file,) = self.constraint_files()
        self.assertEqual(file.read_text(encoding="utf-8").splitlines(), EXPORTED.splitlines()[:3])
        self.assertIn("::notice title=python-lock::", self.out.getvalue())
        self.assertIn("sampleproject", self.out.getvalue())

    def test_keeps_the_constraint_of_the_caller(self):
        self.lock()
        self.run_main(PIP_CONSTRAINT="mine.txt\nother.txt")
        (file,) = self.constraint_files()
        self.assertEqual(self.read("env"), f"PIP_CONSTRAINT=mine.txt other.txt {file.as_uri()}\n")

    def test_a_second_call_keeps_the_first_file(self):
        self.lock()
        self.run_main()
        self.run_main()
        self.assertEqual(len(self.constraint_files()), 2)

    def test_uv_is_pinned_installed_apart_and_uses_the_python_of_the_job(self):
        self.lock()
        self.run_main(PIP_CONSTRAINT="mine.txt", UV_FROZEN="1", UV_NO_DEV="1", UV_VERSION="1.2.3")
        (venv, venv_kw), (install, install_kw), (export, export_kw) = self.calls
        self.assertEqual(venv[:3], [python_lock.sys.executable, "-m", "venv"])
        self.assertIn("uv==1.2.3", install)
        self.assertIn("--only-binary=:all:", install)
        self.assertTrue(Path(install[0]).is_relative_to(venv[3]))
        self.assertTrue(Path(export[0]).is_relative_to(venv[3]))
        self.assertNotIn("PIP_CONSTRAINT", venv_kw["env"])
        self.assertNotIn("PIP_CONSTRAINT", install_kw["env"])
        self.assertEqual(export[export.index("--python") + 1], python_lock.sys.executable)
        for flag in ("--locked", "--no-python-downloads", "--no-emit-project", "--no-emit-local", "--no-hashes",
                     "--all-extras", "--all-groups"):
            self.assertIn(flag, export)
        self.assertNotIn("UV_FROZEN", export_kw["env"])
        self.assertNotIn("UV_NO_DEV", export_kw["env"])
        self.assertEqual(export_kw["cwd"], self.project)

    def test_every_version_control_scheme_is_left_out(self):
        for scheme in ("git", "hg", "svn", "bzr"):
            with self.subTest(scheme=scheme):
                line = f"pkg @ {scheme}+https://example.invalid/pkg@abc ; sys_platform == 'linux'\n"
                self.assertEqual(python_lock.constraints(line), ("", ["pkg"]))

    def test_without_runner_temp_the_system_temp_is_used(self):
        self.lock()
        with mock.patch.object(tempfile, "tempdir", str(self.root)):
            self.assertEqual(self.run_main(RUNNER_TEMP=""), 0)
        self.assertEqual(len(self.constraint_files()), 1)

    def test_windows_paths_of_the_uv_environment(self):
        self.lock()
        windows = SimpleNamespace(name="nt", environ=os.environ)
        with mock.patch.object(python_lock, "os", windows):
            self.run_main()
        _, (install, _), (export, _) = self.calls
        self.assertEqual(Path(install[0]).parts[-3:], ("uv", "Scripts", "python.exe"))
        self.assertEqual(Path(export[0]).parts[-3:], ("uv", "Scripts", "uv.exe"))

    def test_missing_requires_python_warns_when_the_export_passes(self):
        self.lock()
        self.assertEqual(self.run_main(export=(0, EXPORTED, NO_REQUIRES_PYTHON)), 0)
        self.assertIn("::warning title=python-lock::", self.out.getvalue())
        self.assertEqual(self.read("output"), "locked=true\n")

    def test_missing_requires_python_is_not_reported_as_stale(self):
        stderr = NO_REQUIRES_PYTHON + "error: The lockfile " + python_lock.STALE + ".\n"
        self.assert_export_fails((1, "", stderr), "uv could not export uv.lock and pyproject.toml has no requires-python")
        self.assertNotIn("is out of date: run", self.out.getvalue())

    def assert_export_fails(self, export, message):
        self.lock()
        with self.assertRaises(SystemExit) as raised:
            self.run_main(export=export)
        self.assertEqual(raised.exception.code, 1)
        self.assertIn(f"::error title=python-lock::{message}", self.out.getvalue())
        self.assertIn(export[2], self.out.getvalue())
        self.assertEqual(self.read("env"), "")

    def test_stale_lock(self):
        stderr = "error: The lockfile at `uv.lock` needs to be updated, but `--locked` was provided.\n"
        self.assert_export_fails((1, "", stderr), "uv.lock is out of date: run `uv lock` and commit uv.lock")

    def test_another_failure_is_not_reported_as_stale(self):
        self.assert_export_fails((2, "", "error: Failed to parse `uv.lock`\n"), "uv could not export uv.lock (exit 2)")

    def test_failed_uv_install(self):
        self.lock()
        with self.assertRaises(SystemExit):
            self.run_main(install=1)
        self.assertIn("could not install uv 0.14.0", self.out.getvalue())
        self.assertEqual(self.read("env"), "")


class RealUvTests(unittest.TestCase):
    """No mock: the pinned uv from PyPI, installed and run by the script."""

    def test_up_to_date_and_stale_lock(self):
        if not pypi_reachable():
            self.skipTest("pypi.org is unreachable, so the pinned uv cannot be installed")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ):
            root = Path(tmp).resolve()
            (root / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
            (root / "uv.lock").write_text(LOCK, encoding="utf-8")
            os.environ.pop("PIP_CONSTRAINT", None)
            os.environ["GITHUB_OUTPUT"] = str(root / "output")
            env = {"WORKING_DIRECTORY": str(root), "RUNNER_TEMP": str(root), "GITHUB_ENV": str(root / "env")}
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(python_lock.main(env), 0)
                (file,) = root.glob("python-lock-*/constraints.txt")
                self.assertEqual((root / "env").read_text(encoding="utf-8"), f"PIP_CONSTRAINT={file.as_uri()}\n")

                (root / "pyproject.toml").write_text(PYPROJECT.replace("3.13", "3.12"), encoding="utf-8")
                uv = file.parent / "uv" / ("Scripts/uv.exe" if os.name == "nt" else "bin/uv")
                with self.assertRaises(SystemExit):
                    python_lock.export(uv, root)
            self.assertIn("::error title=python-lock::uv.lock is out of date", out.getvalue())


if __name__ == "__main__":
    unittest.main()
