import base64
import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

gitleaks_run = load("gitleaks/gitleaks_run.py")

GIT_ENV = {
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
}


class PullRequestRangeTests(unittest.TestCase):
    """An origin with a PR branch and its merge commit, checked out with depth 1 as actions/checkout does."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.origin = self.tmp / "origin"
        self.work = self.tmp / "work"
        env = mock.patch.dict(os.environ, GIT_ENV)
        env.start()
        self.addCleanup(env.stop)
        self.origin.mkdir()
        self.git("init", "-q", "-b", "main")
        self.commit("old.txt", "in-base-before-the-pr")
        self.git("checkout", "-q", "-b", "feature")

    def git(self, *args, cwd=None):
        return subprocess.run(
            ["git", *args], cwd=cwd or self.origin, check=True, capture_output=True, text=True
        ).stdout.strip()

    def commit(self, name, text):
        (self.origin / name).write_text(text + "\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", name)
        return self.git("rev-parse", "HEAD")

    def added_lines(self, event_base=None, token="", checkout_head=False):
        """What gitleaks reads for this PR: the added lines of `git log` over the computed revisions."""
        head = self.git("rev-parse", "feature")
        base = self.git("rev-parse", "main")
        self.git("checkout", "-q", "--detach", "main")
        self.git("merge", "-q", "--no-ff", "-X", "theirs", "-m", "merge ref", "feature")
        merge = self.git("rev-parse", "HEAD")
        self.git("update-ref", "refs/pull/1/merge", merge)
        self.work.mkdir()
        self.git("init", "-q", cwd=self.work)
        self.git("remote", "add", "origin", self.origin.as_uri(), cwd=self.work)
        self.git("fetch", "-q", "--depth=1", "origin", head if checkout_head else merge, cwd=self.work)
        self.git("checkout", "-q", "FETCH_HEAD", cwd=self.work)
        with contextlib.redirect_stdout(io.StringIO()):
            revisions = gitleaks_run.pull_request_range(event_base or base, head, self.work, token)
        opts = gitleaks_run.DIFF_OPTS.split()
        log = self.git("log", "-p", "-U0", *opts, *revisions.split(), cwd=self.work)
        return [line[1:] for line in log.splitlines() if line.startswith("+") and not line.startswith("+++")]

    def test_secret_added_then_removed_inside_the_pr_is_scanned(self):
        self.commit("config", "added-then-removed")
        (self.origin / "config").unlink()
        self.git("commit", "-q", "-am", "remove")
        self.assertIn("added-then-removed", self.added_lines())

    def test_commits_of_the_base_are_not_scanned(self):
        self.commit("new.txt", "from-the-pr")
        self.git("checkout", "-q", "main")
        self.commit("later.txt", "in-base-after-the-branch")
        self.assertEqual(self.added_lines(), ["from-the-pr"])

    def test_checkout_of_the_head_instead_of_the_merge_commit(self):
        self.commit("new.txt", "from-the-pr")
        self.assertEqual(self.added_lines(checkout_head=True), ["from-the-pr"])

    def test_merge_from_the_base_does_not_bring_its_commits(self):
        self.commit("new.txt", "from-the-pr")
        self.git("checkout", "-q", "main")
        self.commit("later.txt", "merged-from-base")
        self.git("checkout", "-q", "feature")
        self.git("merge", "-q", "--no-edit", "main")
        self.assertEqual(self.added_lines(), ["from-the-pr"])

    def test_line_typed_while_resolving_a_merge_is_scanned(self):
        self.commit("old.txt", "pr-side")
        self.git("checkout", "-q", "main")
        self.commit("old.txt", "base-side")
        self.git("checkout", "-q", "feature")
        subprocess.run(["git", "merge", "-q", "main"], cwd=self.origin, capture_output=True)
        self.commit("old.txt", "typed-in-the-resolution")
        self.assertIn("typed-in-the-resolution", self.added_lines())

    def test_content_of_binary_and_no_diff_files_is_scanned(self):
        self.commit(".gitattributes", "*.txt -diff")
        self.commit("marked.txt", "behind-the-attribute")
        self.commit("blob", "beside-a-nul\0")
        added = self.added_lines()
        self.assertIn("behind-the-attribute", added)
        self.assertIn("beside-a-nul\0", added)

    def test_stale_base_in_the_event_is_completed_by_the_merge_commit(self):
        stale = self.git("rev-parse", "main")
        self.commit("new.txt", "from-the-pr")
        self.git("checkout", "-q", "main")
        self.commit("later.txt", "merged-from-base")
        self.git("checkout", "-q", "feature")
        self.git("merge", "-q", "--no-edit", "main")
        self.assertEqual(self.added_lines(event_base=stale), ["from-the-pr"])

    def test_token_is_in_no_argv_and_reaches_git_by_environment(self):
        token = "tok" + "-" + "canary"
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        self.commit("new.txt", "from-the-pr")
        calls = []
        run = subprocess.run

        def record(command, **kwargs):
            calls.append((command, kwargs.get("env")))
            return run(command, **kwargs)

        with mock.patch.object(gitleaks_run.subprocess, "run", side_effect=record):
            self.added_lines(token=token)
        for command, _ in calls:
            self.assertNotIn(token, " ".join(command))
            self.assertNotIn(basic, " ".join(command))
        fetch_envs = [env for command, env in calls if command[:2] == ["git", "fetch"] and env]
        self.assertEqual(fetch_envs[0]["GIT_CONFIG_VALUE_1"], f"Authorization: Basic {basic}")
        self.assertNotIn(basic, (self.work / ".git" / "config").read_text())
        fetch = next(command for command, _ in calls if "--unshallow" in command)
        self.assertIn("--no-recurse-submodules", fetch)

    def test_token_header_is_masked_and_only_for_the_github_server(self):
        basic = base64.b64encode(b"x-access-token:t").decode()
        for server, expected in (("", "https://github.com"), ("https://ghe.example", "https://ghe.example")):
            output = io.StringIO()
            with mock.patch.dict(os.environ, {"GITHUB_SERVER_URL": server}), contextlib.redirect_stdout(output):
                env = gitleaks_run.auth_env("t")
            self.assertEqual(output.getvalue(), f"::add-mask::{basic}\n")
            keys = [env["GIT_CONFIG_KEY_0"], env["GIT_CONFIG_KEY_1"]]
            self.assertEqual(keys, [f"http.{expected}/.extraheader"] * 2)
            self.assertEqual(env["GIT_CONFIG_VALUE_0"], "")

    def test_event_selects_the_revisions(self):
        payload = self.tmp / "event.json"
        payload.write_text(json.dumps({"pull_request": {"base": {"sha": "b"}, "head": {"sha": "h"}}}))
        with mock.patch.object(gitleaks_run, "pull_request_range", return_value="range") as pr_range:
            with mock.patch.dict(os.environ, {"GITHUB_EVENT_NAME": "pull_request", "GITHUB_EVENT_PATH": str(payload)}):
                self.assertEqual(gitleaks_run.revisions_to_scan(self.work, "t"), "range")
            pr_range.assert_called_once_with("b", "h", self.work, "t")
            with mock.patch.dict(os.environ, {"GITHUB_EVENT_NAME": "push"}):
                self.assertEqual(gitleaks_run.revisions_to_scan(self.work, "t"), "--all")

    def test_fetch_failure_is_a_scan_error(self):
        self.git("init", "-q", cwd=self.tmp)
        with self.assertRaisesRegex(gitleaks_run.ScanError, "git fetch failed"), \
                contextlib.redirect_stdout(io.StringIO()):
            gitleaks_run.pull_request_range("a" * 40, "b" * 40, self.tmp, "")


if __name__ == "__main__":
    unittest.main()
