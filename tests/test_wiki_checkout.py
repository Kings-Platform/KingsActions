import io
import os
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from subprocess import CompletedProcess
from unittest import mock

from loader import load

checkout = load("wiki-checkout/wiki_checkout.py")

TOKEN = "ghs_secret_token_value"


class FakeGit:
    """Stands in for subprocess.run: records every call and fails the ones whose subcommand is listed."""

    def __init__(self, branches=(), failing=()):
        self.branches = set(branches)
        self.failing = set(failing)
        self.calls = []

    def __call__(self, argv, env=None, **_):
        self.calls.append((argv, env))
        sub = argv[1]
        if sub in self.failing:
            return CompletedProcess(argv, 1, "", f"{sub} boom")
        out = ""
        if sub == "ls-remote":
            branch = argv[-1].removeprefix("refs/heads/")
            out = f"abc\trefs/heads/{branch}\n" if branch in self.branches else ""
        return CompletedProcess(argv, 0, out, "")

    def subcommands(self):
        return [argv[1] for argv, _ in self.calls]


class WikiCheckoutTests(unittest.TestCase):
    def run_main(self, fake, **overrides):
        with tempfile.TemporaryDirectory() as tmp:
            github_env, github_output = Path(tmp, "env"), Path(tmp, "out")
            env = {
                "REPOSITORY": "Kings-Platform/Demo",
                "ENV_NAME": "DOCS_WIKI",
                "DESTINATION": str(Path(tmp, "wiki")),
                "WIKI_TOKEN": TOKEN,
                "GITHUB_SERVER_URL": "https://github.com",
                "GITHUB_ENV": str(github_env),
                "GITHUB_OUTPUT": str(github_output),
                **overrides,
            }
            out = io.StringIO()
            with redirect_stdout(out), mock.patch.dict(os.environ, env), mock.patch.object(checkout.subprocess, "run", fake):
                try:
                    checkout.main()
                    code = 0
                except SystemExit as exit_:
                    code = exit_.code
            read = lambda path: path.read_text() if path.exists() else ""
            return code, out.getvalue(), read(github_env), read(github_output), env["DESTINATION"]

    def test_without_a_pr_number_it_clones_the_published_branch_only(self):
        fake = FakeGit(branches={"pr-7"})
        code, _, github_env, output, destination = self.run_main(fake)
        self.assertEqual(code, 0)
        self.assertEqual(fake.subcommands(), ["clone"])
        self.assertNotIn("--branch", fake.calls[0][0])
        self.assertIn(f"DOCS_WIKI={Path(destination).resolve()}", github_env)
        self.assertIn("branch=\n", output)

    def test_a_pr_with_its_own_wiki_branch_clones_that_branch(self):
        fake = FakeGit(branches={"pr-7"})
        code, out, github_env, output, _ = self.run_main(fake, PR_NUMBER="7")
        self.assertEqual(code, 0)
        self.assertEqual(fake.subcommands(), ["ls-remote", "clone"])
        clone = fake.calls[1][0]
        self.assertEqual(clone[clone.index("--branch") + 1], "pr-7")
        self.assertIn("branch 'pr-7'", out)
        self.assertIn("branch=pr-7", output)
        self.assertIn("DOCS_WIKI=", github_env)

    def test_a_pr_without_a_wiki_branch_falls_back_to_the_published_one(self):
        fake = FakeGit()
        code, _, _, output, _ = self.run_main(fake, PR_NUMBER="7")
        self.assertEqual(code, 0)
        self.assertEqual(fake.subcommands(), ["ls-remote", "clone"])
        self.assertNotIn("--branch", fake.calls[1][0])
        self.assertIn("branch=\n", output)

    def test_the_variable_name_is_configurable_and_validated(self):
        code, _, github_env, _, _ = self.run_main(FakeGit(), ENV_NAME="MY_WIKI")
        self.assertEqual(code, 0)
        self.assertTrue(github_env.startswith("MY_WIKI="))
        code, out, github_env, _, _ = self.run_main(FakeGit(), ENV_NAME="bad name\nX")
        self.assertEqual(code, 1)
        self.assertIn("::error", out)
        self.assertEqual(github_env, "")

    def test_a_failed_clone_is_an_error_naming_the_wiki(self):
        code, out, github_env, _, _ = self.run_main(FakeGit(failing={"clone"}))
        self.assertEqual(code, 1)
        self.assertIn("Cloning the wiki failed", out)
        self.assertEqual(github_env, "")

    def test_a_failed_listing_is_an_error(self):
        code, out, _, _, _ = self.run_main(FakeGit(failing={"ls-remote"}), PR_NUMBER="7")
        self.assertEqual(code, 1)
        self.assertIn("Listing the wiki branches failed", out)

    def test_the_token_reaches_git_only_through_the_environment(self):
        fake = FakeGit()
        _, out, *_ = self.run_main(fake, PR_NUMBER="7")
        for argv, env in fake.calls:
            self.assertNotIn(TOKEN, " ".join(argv))
            self.assertIn("http.extraheader", env["GIT_CONFIG_KEY_0"])
        self.assertNotIn(TOKEN, out)
        self.assertIn("::add-mask::", out)

    def test_without_a_token_no_header_is_set(self):
        fake = FakeGit()
        self.run_main(fake, WIKI_TOKEN="")
        self.assertNotIn("GIT_CONFIG_KEY_0", fake.calls[0][1] or {})


class OlderPythonTests(unittest.TestCase):
    def test_the_script_and_a_z_date_work_without_what_3_11_added(self):
        class Datetime310(datetime):
            @classmethod
            def fromisoformat(cls, text):
                if text.endswith(("Z", "z")):
                    raise ValueError(text)
                return datetime.fromisoformat(text)

        older = types.ModuleType("datetime")
        older.datetime, older.timezone = Datetime310, timezone
        with mock.patch.dict(sys.modules, {"datetime": older}):
            module = load("wiki-checkout/wiki_checkout.py")
        self.assertEqual(module.timestamp("1970-01-02T00:00:00Z"), 86400)


class WikiAtADateTests(unittest.TestCase):
    """Against a real repository: what git does with the dates is the point."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name).resolve()
        self.repo = self.tmp / "Kings-Platform" / "Demo.wiki.git"
        self.repo.mkdir(parents=True)
        self.git("2026-01-01T12:00:00Z", "init", "-q", "-b", "master")
        self.commit("2026-01-10T12:00:00Z", "first")
        self.git("2026-01-15T12:00:00Z", "checkout", "-q", "-b", "pr-7")
        self.commit("2026-01-20T12:00:00Z", "branch text", name="Branch.md")
        self.git("2026-02-10T12:00:00Z", "checkout", "-q", "master")
        self.commit("2026-02-01T12:00:00Z", "second")
        self.git("2026-03-01T12:00:00Z", "merge", "-q", "--no-ff", "-m", "merge", "pr-7")

    def git(self, date, *args):
        env = {
            **os.environ,
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
            "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date,
        }
        subprocess.run(["git", "-C", str(self.repo), *args], env=env, check=True, capture_output=True)

    def commit(self, date, text, name="Home.md"):
        (self.repo / name).write_text(text)
        self.git(date, "add", name)
        self.git(date, "commit", "-q", "-m", text)

    def clone(self, date, **overrides):
        destination = self.tmp / "clone"
        env = {
            "REPOSITORY": "Kings-Platform/Demo",
            "ENV_NAME": "DOCS_WIKI",
            "DESTINATION": str(destination),
            "DATE": date,
            "GITHUB_SERVER_URL": self.tmp.as_uri(),
            "WIKI_TOKEN": "",
            "GITHUB_ENV": "",
            "GITHUB_OUTPUT": "",
            **overrides,
        }
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.dict(os.environ, env):
            try:
                checkout.main()
                code = 0
            except SystemExit as exit_:
                code = exit_.code
        return code, out.getvalue(), destination

    def test_the_wiki_is_the_one_of_that_moment(self):
        code, out, wiki = self.clone("2026-01-31T00:00:00Z")
        self.assertEqual(code, 0, out)
        self.assertEqual((wiki / "Home.md").read_text(), "first")
        self.assertIn("as of 2026-01-31T00:00:00Z", out)

    def test_a_commit_made_at_that_instant_counts_and_offsets_are_read(self):
        code, out, wiki = self.clone("2026-02-01T09:00:00-03:00")
        self.assertEqual(code, 0, out)
        self.assertEqual((wiki / "Home.md").read_text(), "second")

    def test_only_the_line_of_the_published_branch_counts_and_the_pr_is_ignored(self):
        # The branch commit is older than the date, but it was not published until the merge.
        code, out, wiki = self.clone("2026-01-25", PR_NUMBER="7")
        self.assertEqual(code, 0, out)
        self.assertEqual((wiki / "Home.md").read_text(), "first")
        self.assertFalse((wiki / "Branch.md").exists())

    def test_a_date_before_the_first_commit_is_an_error(self):
        code, out, _ = self.clone("2025-12-01T00:00:00Z")
        self.assertEqual(code, 1)
        self.assertIn("no commit at or before 2025-12-01", out)

    def test_a_date_git_would_read_as_now_is_refused(self):
        code, out, wiki = self.clone("last week")
        self.assertEqual(code, 1)
        self.assertIn("is not ISO 8601", out)
        self.assertFalse(wiki.exists())


if __name__ == "__main__":
    unittest.main()
