import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ACTION_DIR = Path(__file__).resolve().parent.parent / "actions" / "snapshot-commit"
SCRIPT = ACTION_DIR / "snapshot_commit.sh"
BOT_NAME = "kings-actions-bot[bot]"
BOT_EMAIL = "368077650+kings-actions-bot[bot]@users.noreply.github.com"


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class ActionDefaultsTests(unittest.TestCase):
    def test_default_author_is_the_kings_actions_bot(self):
        text = (ACTION_DIR / "action.yml").read_text()
        self.assertIn(f"default: {BOT_NAME}\n", text)
        self.assertIn(f"default: {BOT_EMAIL}\n", text)


class SnapshotCommitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.work = self.tmp / "work"
        remote = self.tmp / "remote.git"
        git(tmp.name, "init", "--bare", "-b", "main", str(remote))
        git(tmp.name, "init", "-b", "main", str(self.work))
        git(self.work, "remote", "add", "origin", str(remote))
        (self.work / "tests" / "snapshots").mkdir(parents=True)
        (self.work / "tests" / "snapshots" / "old.png").write_text("old")
        git(self.work, "add", "-A")
        git(self.work, "-c", "user.name=seed", "-c", "user.email=seed@example.com", "commit", "-m", "seed")
        git(self.work, "push", "-u", "origin", "main")

    def run_script(self):
        output = self.tmp / "output"
        output.write_text("")
        env = {k: v for k, v in os.environ.items()}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, BASELINES="tests/snapshots",
                   COMMIT_MESSAGE="chore: baselines", AUTHOR_NAME=BOT_NAME, AUTHOR_EMAIL=BOT_EMAIL, GITHUB_OUTPUT=str(output))
        subprocess.run(["bash", str(SCRIPT)], cwd=self.work, env=env, check=True, capture_output=True)
        return dict(line.split("=", 1) for line in output.read_text().splitlines())

    def test_commits_only_files_under_the_baselines(self):
        (self.work / "tests" / "snapshots" / "new.png").write_text("new")
        (self.work / "tests" / "snapshots" / "old.png").write_text("changed")
        (self.work / "snapshot-report.json").write_text("{}")
        (self.work / "tests" / "other.txt").write_text("x")
        result = self.run_script()
        self.assertEqual(result["changed"], "true")
        self.assertEqual(result["sha"], git(self.work, "rev-parse", "origin/main"))
        files = git(self.work, "show", "--name-only", "--format=", "HEAD").splitlines()
        self.assertEqual(sorted(files), ["tests/snapshots/new.png", "tests/snapshots/old.png"])
        self.assertEqual(git(self.work, "log", "-1", "--format=%an <%ae>|%s"), f"{BOT_NAME} <{BOT_EMAIL}>|chore: baselines")

    def test_deleted_baselines_are_committed(self):
        (self.work / "tests" / "snapshots" / "old.png").unlink()
        self.assertEqual(self.run_script()["changed"], "true")
        self.assertEqual(git(self.work, "show", "--name-status", "--format=", "HEAD"), "D\ttests/snapshots/old.png")

    def test_changes_outside_the_baselines_do_nothing(self):
        before = git(self.work, "rev-parse", "HEAD")
        (self.work / "snapshot-report.json").write_text("{}")
        result = self.run_script()
        self.assertEqual(result, {"changed": "false", "sha": before})
        self.assertEqual(git(self.work, "rev-parse", "origin/main"), before)


if __name__ == "__main__":
    unittest.main()
