import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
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

    def __call__(self, argv, env=None, capture_output=None, text=None):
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


if __name__ == "__main__":
    unittest.main()
