import os
import unittest
from unittest import mock

from pathlib import Path

from loader import load

tag_create = load("git/tag-create/tag_create.py")
major_tag_move = load("git/major-tag-move/major_tag_move.py")
cache_clear = load("git/actions-cache-clear/cache_clear.py")


ACTIONS = Path(__file__).resolve().parent.parent / "actions" / "git"
BOT_NAME = "kings-actions-bot[bot]"
BOT_EMAIL = "368077650+kings-actions-bot[bot]@users.noreply.github.com"


class TaggerIdentityTests(unittest.TestCase):
    def test_defaults_are_the_kings_actions_bot(self):
        for action in ("tag-create", "major-tag-move"):
            text = (ACTIONS / action / "action.yml").read_text()
            self.assertIn(f"default: {BOT_NAME}\n", text)
            self.assertIn(f"default: {BOT_EMAIL}\n", text)

    def test_scripts_configure_the_identity_from_the_inputs(self):
        env = {"AUTHOR_NAME": "n", "AUTHOR_EMAIL": "e@x"}
        for module, argv in ((tag_create, None), (major_tag_move, ["x", "2.0.0"])):
            with mock.patch.dict(os.environ, {**env, "TAG_NAME": "t", "TAG_MESSAGE": ""}), \
                    mock.patch.object(module.subprocess, "run") as run, mock.patch("builtins.print"), \
                    mock.patch.object(major_tag_move.sys, "argv", argv or []):
                run.return_value = mock.Mock(returncode=0)
                module.main()
            commands = [c.args[0] for c in run.call_args_list]
            self.assertIn(["git", "config", "user.name", "n"], commands)
            self.assertIn(["git", "config", "user.email", "e@x"], commands)


class TagCreateTests(unittest.TestCase):
    def test_moves_the_tag_with_forced_tag_and_push_without_deleting_it(self):
        env = {"TAG_NAME": "nightly", "TAG_MESSAGE": "", "GITHUB_REPOSITORY": "o/r", "AUTHOR_NAME": BOT_NAME, "AUTHOR_EMAIL": BOT_EMAIL}
        with mock.patch.dict(os.environ, env), mock.patch.object(tag_create.subprocess, "run") as run, \
                mock.patch("builtins.print"):
            run.return_value = mock.Mock(returncode=0)
            tag_create.main()
        commands = [c.args[0] for c in run.call_args_list]
        self.assertIn(["git", "tag", "-fa", "nightly", "-m", "Tag nightly"], commands)
        self.assertIn(["git", "push", "-f", "origin", "nightly"], commands)
        self.assertFalse([c for c in commands if c[0] == "gh"])

    def test_git_failure_prints_stderr(self):
        failed = mock.Mock(returncode=1, stderr="remote: denied", stdout="", args=["git", "push"])
        with mock.patch.object(tag_create.subprocess, "run", return_value=failed), \
                mock.patch("builtins.print") as printed, self.assertRaises(tag_create.subprocess.CalledProcessError):
            tag_create.git("push", "origin", "t")
        self.assertIn("remote: denied", printed.call_args[0][0])


class MajorTagMoveTests(unittest.TestCase):
    def test_moves_vN_with_a_single_forced_push(self):
        env = {"AUTHOR_NAME": BOT_NAME, "AUTHOR_EMAIL": BOT_EMAIL}
        with mock.patch.dict(os.environ, env), mock.patch.object(major_tag_move.sys, "argv", ["x", "2.0.0"]), \
                mock.patch.object(major_tag_move.subprocess, "run") as run, mock.patch("builtins.print"):
            run.return_value = mock.Mock(returncode=0)
            major_tag_move.main()
        commands = [c.args[0] for c in run.call_args_list]
        self.assertIn(["git", "tag", "-fa", "v2", "-m", "v2 - 2.0.0"], commands)
        self.assertIn(["git", "push", "-f", "origin", "v2"], commands)

    def test_git_failure_prints_stderr(self):
        failed = mock.Mock(returncode=1, stderr="remote: denied", stdout="", args=["git", "push"])
        with mock.patch.object(major_tag_move.subprocess, "run", return_value=failed), \
                mock.patch("builtins.print") as printed, self.assertRaises(major_tag_move.subprocess.CalledProcessError):
            major_tag_move.git("push")
        self.assertIn("remote: denied", printed.call_args[0][0])


class CacheClearTests(unittest.TestCase):
    def clear(self, returncode, stderr=""):
        result = mock.Mock(returncode=returncode, stderr=stderr, stdout="")
        with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "o/r"}), \
                mock.patch.object(cache_clear.sys, "argv", ["x", "nuitka-Windows-abc"]), \
                mock.patch.object(cache_clear.subprocess, "run", return_value=result) as run, mock.patch("builtins.print"):
            cache_clear.main()
        return run

    def test_deleted(self):
        self.assertIn("key=nuitka-Windows-abc", self.clear(0).call_args[0][0][-1])

    def test_not_found_moves_on(self):
        self.clear(1, "gh: Not Found (HTTP 404)")

    def test_other_errors_fail(self):
        with self.assertRaises(SystemExit):
            self.clear(1, "gh: Resource not accessible by integration (HTTP 403)")


if __name__ == "__main__":
    unittest.main()
