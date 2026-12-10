import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

plan = load("plugin-release-plan/release_plan.py")
prepare = load("plugin-release-prepare/release_prepare.py")


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def commit(root, message="change"):
    git(root, "add", "-A")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", message)
    return git(root, "rev-parse", "HEAD")


class RepoTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        git(base, "init", "-q", "--bare", "-b", "main", "origin.git")
        self.root = base / "work"
        git(base, "clone", "-q", "origin.git", "work")
        git(self.root, "checkout", "-q", "-b", "main")
        write(self.root, ".claude-plugin/marketplace.json", json.dumps({"plugins": [
            {"name": "core", "source": "./plugins/core"}, {"name": "extra", "source": "./plugins/extra"}]}))
        for name in ("core", "extra"):
            write(self.root, f"plugins/{name}/.claude-plugin/plugin.json", json.dumps({"name": name, "version": "1.0.0"}, indent=2) + "\n")
        self.first = commit(self.root, "init")
        git(self.root, "push", "-q", "origin", "main")

    def tearDown(self):
        self.tmp.cleanup()


class ReleasePlanTests(RepoTestCase):
    SUFFIXES = {"core": "core", "extra": "ex"}

    def run_plan(self, before, sha="HEAD", only=(), suffixes=None):
        with mock.patch("builtins.print"):
            return plan.plan(self.root, suffixes or self.SUFFIXES, before, sha, list(only))

    def test_only_changed_plugins(self):
        write(self.root, "plugins/extra/README.md", "x")
        write(self.root, "README.md", "root only")
        sha = commit(self.root)
        self.assertEqual(self.run_plan(self.first, sha), [{"name": "extra", "dir": "plugins/extra", "suffix": "ex"}])

    def test_nothing_changed_in_plugins(self):
        write(self.root, "README.md", "x")
        self.assertEqual(self.run_plan(self.first, commit(self.root)), [])

    def test_no_previous_commit_takes_every_mapped_plugin(self):
        for before in ("", "0" * 40, "f" * 40):
            with self.subTest(before=before):
                self.assertEqual([p["name"] for p in self.run_plan(before)], ["core", "extra"])

    def test_manual_selection(self):
        self.assertEqual([p["name"] for p in self.run_plan("", only=["core"])], ["core"])
        with self.assertRaises(SystemExit), mock.patch("builtins.print"):
            self.run_plan("", only=["nope"])

    def test_changed_plugin_without_suffix_fails(self):
        write(self.root, "plugins/core/x.md", "x")
        sha = commit(self.root)
        with self.assertRaises(SystemExit), mock.patch("builtins.print"):
            self.run_plan(self.first, sha, suffixes={"extra": "ex"})

    def test_parse_suffixes(self):
        self.assertEqual(plan.parse_suffixes("core=core\n\n extra = -ex \n"), {"core": "core", "extra": "ex"})
        for bad in ("core", "=x", "core="):
            with self.subTest(bad=bad), self.assertRaises(SystemExit), mock.patch("builtins.print"):
                plan.parse_suffixes(bad)


class ReleasePrepareTests(RepoTestCase):
    PLUGINS = [{"name": "core", "dir": "plugins/core", "suffix": "core"},
               {"name": "extra", "dir": "plugins/extra", "suffix": "ex"}]

    def run_prepare(self, sha, bump="minor", releases="RELEASES.md"):
        latest = {"-core": (1, 0, 0), "-ex": (0, 3, 1)}
        env = {"GITHUB_REPOSITORY": "o/r", "GITHUB_SERVER_URL": "https://github.com"}
        with mock.patch.object(prepare.version_bump, "latest_released_version", side_effect=lambda p, s: latest[s]), \
                mock.patch.dict(os.environ, env), mock.patch("builtins.print"):
            return prepare.prepare(self.root, self.PLUGINS, bump, sha, "main", releases)

    def test_writes_versions_and_releases_file(self):
        result = self.run_prepare(self.first)
        self.assertEqual([(p["version"], p["tag"]) for p in result["matrix"]], [("1.1.0", "1.1.0-core"), ("0.4.0", "0.4.0-ex")])
        self.assertEqual(result["release-sha"], "")
        self.assertEqual(result["message"], "chore(release): core 1.1.0-core, extra 0.4.0-ex [skip ci]")
        manifest = json.loads((self.root / "plugins/core/.claude-plugin/plugin.json").read_text())
        self.assertEqual(manifest["version"], "1.1.0")
        table = (self.root / "RELEASES.md").read_text()
        self.assertIn("| core | 1.1.0-core |", table)
        self.assertIn("[0.4.0-ex](https://github.com/o/r/releases/tag/0.4.0-ex)", table)

    def test_without_releases_file(self):
        self.run_prepare(self.first, releases="")
        self.assertFalse((self.root / "RELEASES.md").exists())

    def test_rerun_reuses_the_pushed_release_commit(self):
        result = self.run_prepare(self.first)
        release_sha = commit(self.root, result["message"])
        git(self.root, "push", "-q", "origin", "main")
        # A re-run checks out the merge commit again, with the release commit only on the remote.
        git(self.root, "reset", "-q", "--hard", self.first)
        again = self.run_prepare(self.first, bump="major")
        self.assertEqual(again["release-sha"], release_sha)
        self.assertEqual(again["matrix"], result["matrix"])
        self.assertEqual(git(self.root, "status", "--porcelain"), "")

    def test_other_commits_on_top_are_not_a_release(self):
        write(self.root, "README.md", "x")
        commit(self.root, "chore(release): looks alike but parent differs [skip ci]")
        write(self.root, "README.md", "y")
        commit(self.root, "feat: something")
        git(self.root, "push", "-q", "origin", "main")
        head = git(self.root, "rev-parse", "HEAD")
        self.assertEqual(self.run_prepare(head)["release-sha"], "")

    def test_bad_bump(self):
        with self.assertRaises(SystemExit), mock.patch("builtins.print"):
            self.run_prepare(self.first, bump="none")


if __name__ == "__main__":
    unittest.main()
