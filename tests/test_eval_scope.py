import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

scope = load("eval-scope/eval_scope.py")

ENV = {"EVENT_NAME": "pull_request", "DRAFT": "false", "HEAD_REPO": "o/r", "REPOSITORY": "o/r", "PR_NUMBER": "7",
       "EVAL_PATHS": "plugins/**\nevals/*.json"}


def decide(files=("plugins/a/skills/x.md",), **overrides):
    listing = mock.Mock(return_value=list(files))
    return scope.decide({**ENV, **overrides}, listing), listing


class GlobTests(unittest.TestCase):
    def test_double_star_crosses_slashes_and_single_star_does_not(self):
        self.assertTrue(scope.matches(["plugins/a/b/c.md"], ["plugins/**"]))
        self.assertTrue(scope.matches(["evals/one.json"], ["evals/*.json"]))
        self.assertFalse(scope.matches(["evals/deep/one.json"], ["evals/*.json"]))
        self.assertTrue(scope.matches(["a1.md"], ["a?.md"]))
        self.assertFalse(scope.matches(["a/.md"], ["a?.md"]))

    def test_regex_characters_in_a_glob_are_literal(self):
        self.assertTrue(scope.matches([".claude-plugin/plugin.json"], [".claude-plugin/**"]))
        self.assertFalse(scope.matches(["xclaude-plugin/plugin.json"], [".claude-plugin/**"]))

    def test_whole_path_must_match(self):
        self.assertFalse(scope.matches(["docs/plugins/a.md"], ["plugins/**"]))

    def test_empty_globs_accept_any_file_but_not_an_empty_diff(self):
        self.assertTrue(scope.matches(["README.md"], []))
        self.assertFalse(scope.matches([], []))

    def test_parse_paths_drops_blank_lines(self):
        self.assertEqual(scope.parse_paths("a/**\n\n  b/*  \n"), ["a/**", "b/*"])


class DecideTests(unittest.TestCase):
    def test_runs_when_a_file_is_under_the_paths(self):
        (run, reason), _ = decide()
        self.assertTrue(run)
        self.assertIn("under the eval paths", reason)

    def test_skips_when_nothing_is_under_the_paths(self):
        (run, reason), _ = decide(files=("README.md", "docs/x.md"))
        self.assertFalse(run)
        self.assertIn("nothing", reason)

    def test_skips_a_draft_without_reading_the_api(self):
        (run, _), listing = decide(DRAFT="true")
        self.assertFalse(run)
        listing.assert_not_called()

    def test_skips_a_fork_without_reading_the_api(self):
        (run, _), listing = decide(HEAD_REPO="someone/r")
        self.assertFalse(run)
        listing.assert_not_called()

    def test_skips_a_missing_head_repo(self):
        (run, _), _ = decide(HEAD_REPO="")
        self.assertFalse(run)

    def test_skips_events_that_are_not_pull_requests(self):
        for event in ("push", "workflow_dispatch", ""):
            with self.subTest(event=event):
                (run, _), listing = decide(EVENT_NAME=event)
                self.assertFalse(run)
                listing.assert_not_called()

    def test_empty_paths_mean_any_change_counts(self):
        (run, reason), _ = decide(files=("README.md",), EVAL_PATHS="")
        self.assertTrue(run)
        self.assertIn("any change", reason)


class ChangedFilesTests(unittest.TestCase):
    def test_lists_names_through_the_api_with_both_paths_of_a_rename(self):
        done = mock.Mock(returncode=0, stdout="plugins/a.md\nold/b.md\n", stderr="")
        with mock.patch.object(scope.subprocess, "run", return_value=done) as run:
            self.assertEqual(scope.changed_files("o/r", "7"), ["plugins/a.md", "old/b.md"])
        command = run.call_args.args[0]
        self.assertIn("--paginate", command)
        self.assertIn("repos/o/r/pulls/7/files?per_page=100", command)
        self.assertIn("previous_filename", command[-1])

    def test_api_failure_fails_the_step(self):
        failed = mock.Mock(returncode=1, stdout="", stderr="boom")
        with mock.patch.object(scope.subprocess, "run", return_value=failed), self.assertRaises(SystemExit):
            scope.changed_files("o/r", "7")


class OutputTests(unittest.TestCase):
    def test_main_writes_run_as_json_boolean(self):
        for run, expected in ((True, "run=true"), (False, "run=false")):
            with self.subTest(run=run), tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / "output"
                with mock.patch.object(scope, "decide", return_value=(run, "why")), \
                        mock.patch.dict(scope.os.environ, {"GITHUB_OUTPUT": str(out)}):
                    scope.main()
                self.assertEqual(out.read_text(), expected + "\n")
                json.loads(expected.split("=")[1])


if __name__ == "__main__":
    unittest.main()
