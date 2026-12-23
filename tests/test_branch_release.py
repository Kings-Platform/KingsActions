import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

branch_release = load("git/branch-release/branch_release.py")


class BumpVersionTests(unittest.TestCase):
    def test_major_resets_minor_and_patch(self):
        self.assertEqual(branch_release.bump_version((1, 2, 3), "major"), (2, 0, 0))

    def test_minor_resets_patch(self):
        self.assertEqual(branch_release.bump_version((1, 2, 3), "minor"), (1, 3, 0))

    def test_patch(self):
        self.assertEqual(branch_release.bump_version((1, 2, 3), "patch"), (1, 2, 4))

    def test_invalid_kind_exits(self):
        with self.assertRaises(SystemExit):
            branch_release.bump_version((1, 2, 3), "huge")


class MainTests(unittest.TestCase):
    def run_main(self, remote_exists: bool):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "pyproject.toml").write_text('[project]\nversion = "1.2.3"\n', encoding="utf-8")
            output = Path(tmp) / "output"
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                env = {"GITHUB_OUTPUT": str(output)}
                with mock.patch.dict(os.environ, env), \
                        mock.patch.object(branch_release.sys, "argv", ["branch_release.py", "minor"]), \
                        mock.patch.object(branch_release, "git") as git, \
                        mock.patch.object(branch_release, "remote_branch_exists", return_value=remote_exists), \
                        mock.patch.object(branch_release, "write_lock_version") as self.write_lock:
                    branch_release.main()
                written = (Path(tmp) / "pyproject.toml").read_text(encoding="utf-8")
                lines = output.read_text(encoding="utf-8").splitlines()
            finally:
                os.chdir(cwd)
        return git, written, dict(line.split("=", 1) for line in lines)

    def test_new_branch_bumps_pyproject(self):
        git, written, out = self.run_main(remote_exists=False)
        git.assert_called_once_with("checkout", "-b", "release/1.3.0")
        self.assertIn('version = "1.3.0"', written)
        self.write_lock.assert_called_once_with((1, 3, 0))
        self.assertEqual(out, {"version": "1.3.0", "branch": "release/1.3.0", "created": "true"})

    def test_existing_remote_branch_is_reused_without_bumping(self):
        git, written, out = self.run_main(remote_exists=True)
        self.assertEqual(
            [c.args for c in git.call_args_list],
            [("fetch", "origin", "+refs/heads/release/1.3.0:refs/remotes/origin/release/1.3.0"),
             ("checkout", "-b", "release/1.3.0", "origin/release/1.3.0")],
        )
        self.assertIn('version = "1.2.3"', written)
        self.assertEqual(out["created"], "false")


LOCK = """version = 1
requires-python = ">=3.13"

[[package]]
name = "dependency"
version = "1.2.3"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "my-app"
version = "1.2.3"
source = { @SOURCE@ }
dependencies = [
    { name = "dependency" },
]
"""


class LockVersionTests(unittest.TestCase):
    def write(self, lock: str | None, name: str = "My_App") -> tuple[str | None, str]:
        with tempfile.TemporaryDirectory() as tmp:
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                Path("pyproject.toml").write_text(f'[project]\nname = "{name}"\nversion = "1.3.0"\n', encoding="utf-8")
                if lock is not None:
                    Path("uv.lock").write_bytes(lock.encode("utf-8"))
                with mock.patch("builtins.print") as printed:
                    branch_release.write_lock_version((1, 3, 0))
                written = Path("uv.lock").read_bytes().decode("utf-8") if Path("uv.lock").exists() else None
            finally:
                os.chdir(cwd)
        return written, "".join(str(call.args[0]) for call in printed.call_args_list)

    def test_only_the_project_version_changes(self):
        for source in ('editable = "."', 'virtual = "."'):
            for newline in ("\n", "\r\n"):
                with self.subTest(source=source, newline=newline):
                    lock = LOCK.replace("@SOURCE@", source).replace("\n", newline)
                    own = f'name = "my-app"{newline}version = "1.2.3"'
                    expected = lock.replace(own, own.replace("1.2.3", "1.3.0"))
                    self.assertEqual(self.write(lock), (expected, ""))

    def test_a_package_of_the_same_name_from_elsewhere_is_left_alone(self):
        lock = LOCK.replace("@SOURCE@", 'editable = "libs/my-app"')
        written, out = self.write(lock)
        self.assertEqual(written, lock)
        self.assertIn("::warning title=branch-release::", out)

    def test_no_lock_is_not_created(self):
        self.assertEqual(self.write(None), (None, ""))


class GitHelperTests(unittest.TestCase):
    def test_failure_prints_stderr_and_raises(self):
        failed = mock.Mock(returncode=1, stderr="fatal: nope", stdout="", args=["git", "fetch"])
        with mock.patch.object(branch_release.subprocess, "run", return_value=failed), \
                mock.patch("builtins.print") as printed, self.assertRaises(branch_release.subprocess.CalledProcessError):
            branch_release.git("fetch", "origin")
        self.assertIn("fatal: nope", printed.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
