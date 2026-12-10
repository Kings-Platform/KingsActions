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
                        mock.patch.object(branch_release, "remote_branch_exists", return_value=remote_exists):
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


class GitHelperTests(unittest.TestCase):
    def test_failure_prints_stderr_and_raises(self):
        failed = mock.Mock(returncode=1, stderr="fatal: nope", stdout="", args=["git", "fetch"])
        with mock.patch.object(branch_release.subprocess, "run", return_value=failed), \
                mock.patch("builtins.print") as printed, self.assertRaises(branch_release.subprocess.CalledProcessError):
            branch_release.git("fetch", "origin")
        self.assertIn("fatal: nope", printed.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
