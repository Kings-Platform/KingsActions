import io
import json
import os
import unittest
import urllib.error
from contextlib import redirect_stdout
from subprocess import CompletedProcess
from unittest import mock

from loader import load

wait = load("wiki-wait/wiki_wait.py")

ENV = {
    "REPOSITORY": "Kings-Platform/Demo",
    "SHA": "abc123",
    "TOKEN": "ghs_secret_token_value",
    "TIMEOUT_SECONDS": "30",
    "INTERVAL_SECONDS": "10",
    "GITHUB_SERVER_URL": "https://github.com",
    "GITHUB_API_URL": "https://api.github.com",
}


class Listing:
    """A wiki that reports the branch for the first `present` listings and then not."""

    def __init__(self, present=0, failing=False):
        self.present = present
        self.failing = failing
        self.calls = 0

    def __call__(self, argv, env=None, capture_output=None, text=None):
        self.calls += 1
        if self.failing:
            return CompletedProcess(argv, 1, "", "no wiki")
        here = self.calls <= self.present
        return CompletedProcess(argv, 0, f"abc\t{argv[-1]}\n" if here else "", "")


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def pulls(*items):
    return lambda request, timeout=None: Response(json.dumps(list(items)).encode())


class Clock:
    """A monotonic clock that only moves when the code sleeps."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class WikiWaitTests(unittest.TestCase):
    def run_main(self, listing, urlopen=None, **overrides):
        clock = Clock()
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.dict(os.environ, {**ENV, **overrides}), \
                mock.patch.object(wait.subprocess, "run", listing), \
                mock.patch.object(wait.urllib.request, "urlopen", urlopen or pulls()), \
                mock.patch.object(wait.time, "monotonic", clock.monotonic), \
                mock.patch.object(wait.time, "sleep", clock.sleep):
            try:
                wait.main()
                code = 0
            except SystemExit as exit_:
                code = exit_.code
        return code, out.getvalue(), clock

    def test_a_missing_branch_returns_at_once(self):
        listing = Listing(present=0)
        code, out, clock = self.run_main(listing, PR_NUMBER="7")
        self.assertEqual(code, 0)
        self.assertEqual(listing.calls, 1)
        self.assertEqual(clock.sleeps, [])
        self.assertIn("pr-7", out)

    def test_it_polls_until_the_branch_is_gone(self):
        listing = Listing(present=2)
        code, out, clock = self.run_main(listing, PR_NUMBER="7")
        self.assertEqual(code, 0)
        self.assertEqual(listing.calls, 3)
        self.assertEqual(clock.sleeps, [10, 10])
        self.assertIn("waiting for the wiki sync of PR #7", out)

    def test_it_fails_with_a_clear_message_when_the_branch_never_goes(self):
        listing = Listing(present=1000)
        code, out, clock = self.run_main(listing, PR_NUMBER="7")
        self.assertEqual(code, 1)
        self.assertEqual(sum(clock.sleeps), 30)
        self.assertIn("::error", out)
        self.assertIn("'pr-7' still exists after 30s", out)
        self.assertIn("wiki-sync run of PR #7", out)

    def test_the_pr_is_found_from_the_commit_when_not_given(self):
        listing = Listing(present=0)
        urlopen = mock.Mock(side_effect=pulls({"number": 5, "merged_at": None}, {"number": 9, "merged_at": "2026-01-01T00:00:00Z"}))
        code, out, _ = self.run_main(listing, urlopen)
        self.assertEqual(code, 0)
        request = urlopen.call_args[0][0]
        self.assertEqual(request.full_url, "https://api.github.com/repos/Kings-Platform/Demo/commits/abc123/pulls")
        self.assertIn("pr-9", out)
        self.assertEqual(listing.calls, 1)

    def test_a_commit_without_a_merged_pr_is_a_notice_and_checks_nothing(self):
        listing = Listing()
        code, out, _ = self.run_main(listing, pulls())
        self.assertEqual(code, 0)
        self.assertIn("::notice::", out)
        self.assertEqual(listing.calls, 0)

    def test_an_unreadable_pull_request_lookup_is_an_error(self):
        def broken(request, timeout=None):
            raise urllib.error.URLError("offline")

        code, out, _ = self.run_main(Listing(), broken)
        self.assertEqual(code, 1)
        self.assertIn("pull-requests: read", out)

    def test_a_failed_wiki_listing_is_an_error(self):
        code, out, _ = self.run_main(Listing(failing=True), PR_NUMBER="7")
        self.assertEqual(code, 1)
        self.assertIn("Listing the wiki branches failed", out)

    def test_a_non_numeric_pr_number_is_rejected(self):
        code, out, _ = self.run_main(Listing(), PR_NUMBER="7; rm")
        self.assertEqual(code, 1)
        self.assertIn("not a number", out)

    def test_the_branch_prefix_is_configurable(self):
        listing = Listing()
        self.run_main(listing, PR_NUMBER="7", BRANCH_PREFIX="docs-")
        self.assertEqual(listing.calls, 1)

    def test_the_token_never_appears_in_the_output(self):
        _, out, _ = self.run_main(Listing(present=1), PR_NUMBER="7")
        self.assertNotIn(ENV["TOKEN"], out)


if __name__ == "__main__":
    unittest.main()
