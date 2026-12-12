import base64
import io
import os
import unittest
from contextlib import redirect_stdout
from subprocess import CompletedProcess
from unittest import mock

from loader import load

wiki = load("wiki-merge/wiki_merge.py")

TOKEN = "ghs_secret_token_value"
ENV = {
    "WIKI_TOKEN": TOKEN,
    "REPOSITORY": "Kings-Platform/Demo",
    "PR_NUMBER": "7",
    "GIT_USER_NAME": "bot",
    "GIT_USER_EMAIL": "bot@example.com",
    "GITHUB_SERVER_URL": "https://github.com",
}


class FakeGit:
    """Stands in for subprocess.run: records every call and fails the ones whose subcommand is listed."""

    def __init__(self, branch_exists=True, failing=()):
        self.branch_exists = branch_exists
        self.failing = set(failing)
        self.calls = []

    def __call__(self, argv, cwd=None, env=None, capture_output=None, text=None):
        self.calls.append((argv, env))
        sub = next(a for a in argv[1:] if a in {"ls-remote", "clone", "merge", "push"})
        if sub == "push" and "--delete" in argv:
            sub = "delete"
        if sub in self.failing:
            return CompletedProcess(argv, 1, "", f"{sub} boom")
        out = "abc\trefs/heads/pr-7\n" if sub == "ls-remote" and self.branch_exists else ""
        return CompletedProcess(argv, 0, out, "")

    def subcommands(self):
        found = []
        for argv, _ in self.calls:
            sub = next(a for a in argv[1:] if a in {"ls-remote", "clone", "merge", "push"})
            found.append("delete" if sub == "push" and "--delete" in argv else sub)
        return found


class WikiMergeTests(unittest.TestCase):
    def run_main(self, fake, **env):
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.dict(os.environ, {**ENV, **env}), mock.patch.object(wiki.subprocess, "run", fake):
            try:
                wiki.main()
                code = 0
            except SystemExit as exit_:
                code = exit_.code
        return code, out.getvalue()

    def test_no_branch_is_a_notice_and_does_nothing_else(self):
        fake = FakeGit(branch_exists=False)
        code, out = self.run_main(fake)
        self.assertEqual(code, 0)
        self.assertIn("::notice::", out)
        self.assertEqual(fake.subcommands(), ["ls-remote"])

    def test_branch_is_merged_without_fast_forward_pushed_and_deleted(self):
        fake = FakeGit()
        code, _ = self.run_main(fake)
        self.assertEqual(code, 0)
        self.assertEqual(fake.subcommands(), ["ls-remote", "clone", "merge", "push", "delete"])
        merge = fake.calls[2][0]
        self.assertIn("--no-ff", merge)
        self.assertIn("Merge wiki for #7", merge)
        self.assertEqual(merge[-1], "origin/pr-7")
        self.assertIn("user.name=bot", merge)
        self.assertEqual(fake.calls[3][0][-2:], ["origin", "HEAD"])
        self.assertEqual(fake.calls[4][0][-3:], ["origin", "--delete", "pr-7"])

    def test_custom_prefix_names_the_branch(self):
        fake = FakeGit()
        self.run_main(fake, BRANCH_PREFIX="wiki/")
        self.assertEqual(fake.calls[0][0][-1], "refs/heads/wiki/7")

    def test_conflict_fails_names_the_branch_and_never_pushes(self):
        fake = FakeGit(failing={"merge"})
        code, out = self.run_main(fake)
        self.assertEqual(code, 1)
        self.assertIn("::error::", out)
        self.assertIn("'pr-7'", out)
        self.assertNotIn("push", fake.subcommands())
        self.assertIn(["git", "merge", "--abort"], [argv for argv, _ in fake.calls])

    def test_push_failure_keeps_the_branch(self):
        fake = FakeGit(failing={"push"})
        code, out = self.run_main(fake)
        self.assertEqual(code, 1)
        self.assertNotIn("delete", fake.subcommands())

    def test_token_travels_only_in_the_environment(self):
        fake = FakeGit(failing={"merge"})
        _, out = self.run_main(fake)
        basic = base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()
        for argv, env in fake.calls:
            self.assertFalse(any(TOKEN in part or basic in part for part in argv))
            self.assertEqual(env["GIT_CONFIG_KEY_0"], "http.extraheader")
            self.assertIn(basic, env["GIT_CONFIG_VALUE_0"])
        self.assertNotIn(TOKEN, out)
        self.assertIn(f"::add-mask::{basic}", out)


if __name__ == "__main__":
    unittest.main()
