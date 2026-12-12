import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ACTION_DIR = Path(__file__).resolve().parent.parent / "actions" / "git" / "commit-bot"
SCRIPT = ACTION_DIR / "commit_bot.sh"
BOT_NAME = "kings-actions-bot[bot]"
BOT_EMAIL = "368077650+kings-actions-bot[bot]@users.noreply.github.com"


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class ActionDefaultsTests(unittest.TestCase):
    def test_default_author_is_the_kings_actions_bot(self):
        text = (ACTION_DIR / "action.yml").read_text()
        self.assertIn(f"default: {BOT_NAME}\n", text)
        self.assertIn(f"default: {BOT_EMAIL}\n", text)


class CommitBotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name) / "work"
        remote = Path(tmp.name) / "remote.git"
        git(tmp.name, "init", "--bare", "-b", "main", str(remote))
        git(tmp.name, "init", "-b", "main", str(self.work))
        git(self.work, "remote", "add", "origin", str(remote))
        # The first commit has its own author, so the assertions only see what the script wrote.
        git(self.work, "-c", "user.name=seed", "-c", "user.email=seed@example.com", "commit", "--allow-empty", "-m", "seed")
        git(self.work, "push", "-u", "origin", "main")

    def run_script(self, **env):
        base = {k: v for k, v in os.environ.items() if k not in ("AUTHOR_NAME", "AUTHOR_EMAIL", "COMMIT_MESSAGE")}
        base["GIT_CONFIG_GLOBAL"] = os.devnull
        base["GIT_CONFIG_SYSTEM"] = os.devnull
        subprocess.run(["bash", str(SCRIPT)], cwd=self.work, env={**base, **env}, check=True, capture_output=True)

    def test_commits_and_pushes_as_the_given_author(self):
        (self.work / "a.txt").write_text("a")
        self.run_script(AUTHOR_NAME=BOT_NAME, AUTHOR_EMAIL=BOT_EMAIL, COMMIT_MESSAGE="chore: x")
        self.assertEqual(git(self.work, "log", "-1", "--format=%an <%ae>|%s"), f"{BOT_NAME} <{BOT_EMAIL}>|chore: x")
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), git(self.work, "rev-parse", "origin/main"))

    def test_custom_author(self):
        (self.work / "a.txt").write_text("a")
        self.run_script(AUTHOR_NAME="someone", AUTHOR_EMAIL="someone@example.com")
        self.assertEqual(git(self.work, "log", "-1", "--format=%an <%ae>"), "someone <someone@example.com>")

    def test_nothing_to_commit_leaves_the_history_alone(self):
        before = git(self.work, "rev-parse", "HEAD")
        self.run_script(AUTHOR_NAME=BOT_NAME, AUTHOR_EMAIL=BOT_EMAIL)
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), before)


if __name__ == "__main__":
    unittest.main()
