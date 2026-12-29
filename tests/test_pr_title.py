import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

pr_title = load("pr-title-check/pr_title.py")


def run_main(title, required="true", pattern="", none_keyword="", labels=None, pull=None, **env_extra) -> dict[str, str]:
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp) / "output"
        env = {**env_extra, "TITLE": title, "REQUIRED": required, "PATTERN": pattern, "NONE_KEYWORD": none_keyword, "GITHUB_OUTPUT": str(output)}
        with mock.patch.dict(os.environ, env), mock.patch("builtins.print"), \
                mock.patch.object(pr_title, "fetch_labels", return_value=labels or []) as fetch, \
                mock.patch.object(pr_title, "fetch_pull", return_value=pull) as fetch_pull:
            run_main.fetch = fetch
            run_main.fetch_pull = fetch_pull
            pr_title.main()
        return dict(line.split("=", 1) for line in output.read_text().splitlines())


class ReleaseTypeTests(unittest.TestCase):
    def test_each_type_with_and_without_card(self):
        for kind in ("major", "minor", "patch", "none"):
            with self.subTest(kind=kind):
                self.assertEqual(pr_title.release_type(f"[KTK-143][{kind.upper()}] Do it"), kind)
                self.assertEqual(pr_title.release_type(f"[{kind.upper()}] Do it"), kind)

    def test_match_is_case_insensitive(self):
        self.assertEqual(pr_title.release_type("[ktk-1][Minor] Thing"), "minor")

    def test_squash_suffix_and_body_are_fine(self):
        self.assertEqual(pr_title.release_type("[KTK-1][MINOR] Thing (#12)\n\nbody"), "minor")

    def test_card_with_digits_in_the_prefix(self):
        self.assertEqual(pr_title.release_type("[AB2-10][PATCH] x"), "patch")

    def test_invalid_titles(self):
        for title in ("", "[MINOR]", "[MINOR]  ", "[MINOR]Thing", "minor: thing", "[KTK-1] Thing", "[HUGE] x",
                      "[KTK-1] [MINOR] x", "[MINOR][KTK-1] x", "Merge pull request #3 from a/b", "x [MINOR] y"):
            with self.subTest(title=title):
                self.assertIsNone(pr_title.release_type(title))

    def test_none_keyword_is_configurable(self):
        self.assertEqual(pr_title.release_type("[KTK-1][NO-VER] Docs", none_keyword="NO-VER"), "none")
        self.assertIsNone(pr_title.release_type("[KTK-1][NONE] Docs", none_keyword="NO-VER"))

    def test_none_keyword_is_escaped(self):
        self.assertIsNone(pr_title.release_type("[KTK-1][NOXVER] Docs", none_keyword="NO.VER"))

    def test_custom_pattern_needs_a_type_group(self):
        self.assertEqual(pr_title.release_type("feat! major", r"^\w+! (?P<type>major|minor)$"), "major")
        with self.assertRaises(ValueError):
            pr_title.release_type("x", r"^(major)$")

    def test_custom_pattern_with_the_none_keyword(self):
        self.assertEqual(pr_title.release_type("skip: docs", r"^(?P<type>\w+): \S", "SKIP"), "none")


class FetchLabelsTests(unittest.TestCase):
    def fetch(self, stdout, **kwargs):
        result = mock.Mock(returncode=0, stdout=json.dumps(stdout), stderr="")
        with mock.patch.object(pr_title.subprocess, "run", return_value=result) as run:
            names = pr_title.fetch_labels("o/r", kwargs.get("pr", ""), kwargs.get("sha", ""))
        return names, run

    def test_by_pr_number_reads_the_issue_labels(self):
        names, run = self.fetch([{"name": "no-version"}, {"name": "ci"}], pr="7")
        self.assertEqual(names, ["no-version", "ci"])
        self.assertEqual(run.call_args[0][0], ["gh", "api", "repos/o/r/issues/7/labels"])

    def test_by_sha_reads_the_labels_of_the_commit_pr(self):
        names, run = self.fetch([{"labels": [{"name": "no-version"}]}], sha="abc")
        self.assertEqual(names, ["no-version"])
        self.assertEqual(run.call_args[0][0], ["gh", "api", "repos/o/r/commits/abc/pulls"])

    def test_commit_without_a_pr_has_no_labels(self):
        self.assertEqual(self.fetch([], sha="abc")[0], [])

    def test_by_sha_prefers_the_pr_whose_merge_commit_it_is(self):
        pulls = [{"number": 1, "merge_commit_sha": "other", "labels": []},
                 {"number": 2, "merge_commit_sha": "abc", "labels": [{"name": "x"}]}]
        names, _ = self.fetch(pulls, sha="abc")
        self.assertEqual(names, ["x"])

    def test_api_failure_exits(self):
        failed = mock.Mock(returncode=1, stdout="", stderr="boom")
        with mock.patch.object(pr_title.subprocess, "run", return_value=failed), \
                mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            pr_title.fetch_labels("o/r", "7", "")


class LiveTitleTests(unittest.TestCase):
    def test_fetch_live_reads_title_and_branch_of_the_pull_request(self):
        pull = {"title": "[MINOR] Now fixed", "base": {"ref": "epic/x"}}
        result = mock.Mock(returncode=0, stdout=json.dumps(pull), stderr="")
        with mock.patch.object(pr_title.subprocess, "run", return_value=result) as run:
            self.assertEqual(pr_title.fetch_live("o/r", "7"), ("[MINOR] Now fixed", "epic/x"))
        self.assertEqual(run.call_args[0][0], ["gh", "api", "repos/o/r/pulls/7"])

    def test_live_title_replaces_the_stale_event_title(self):
        with mock.patch.object(pr_title, "fetch_live", return_value=("[PATCH] Fixed", "main")) as fetch:
            out = run_main("Stale title", LIVE_TITLE="true", PR_NUMBER="7", REPOSITORY="o/r")
        self.assertEqual(out, {"type": "patch"})
        fetch.assert_called_once_with("o/r", "7")

    def test_live_title_can_turn_a_valid_event_title_invalid(self):
        with mock.patch.object(pr_title, "fetch_live", return_value=("Broken now", "main")), \
                mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            run_main("[MINOR] Was fine", LIVE_TITLE="true", PR_NUMBER="7")

    def test_off_by_default_and_without_pr_number(self):
        with mock.patch.object(pr_title, "fetch_live") as fetch:
            run_main("[MINOR] x", PR_NUMBER="7")
            run_main("[MINOR] x", LIVE_TITLE="true")
        self.assertFalse(fetch.called)


class VersionBranchesTests(unittest.TestCase):
    def test_which_branches_make_a_version(self):
        cases = (
            ("main", "main", True), ("develop", "main", False), ("epic/x", "main", False),
            ("release/1.0", "main, release/*", True), ("release/1.0", "main\nrelease/*\n", True),
            ("release/a/b", "release/*", False), ("release/a/b", "release/**", True),
            ("main-old", "main", False), ("old/main", "main", False), ("v1x0", "v1.0", False),
            ("epic/x", "", True), ("epic/x", " \n", True), ("epic/x", ",", True), ("", "main", True),
        )
        for branch, branches, expected in cases:
            with self.subTest(branch=branch, branches=branches):
                self.assertEqual(pr_title.makes_version(branch, branches), expected)

    def test_other_branch_needs_no_type_and_ignores_the_one_given(self):
        for title in ("Just a title", "[KTK-1][MINOR] Title"):
            with self.subTest(title):
                self.assertEqual(run_main(title, VERSION_BRANCHES="main", BASE_REF="epic/x"), {"type": ""})
        self.assertFalse(run_main.fetch.called)

    def test_a_list_that_can_never_match_is_refused(self):
        for branches in ('["main"]', "'main'", "refs/heads/main", "ma?n", "{main,dev}", "v[0-9]+", "main, !dev"):
            with self.subTest(branches), self.assertRaises(ValueError):
                pr_title.makes_version("main", branches)
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            run_main("[MINOR] x", VERSION_BRANCHES='["main"]', BASE_REF="main")

    def test_other_branch_reports_no_type_when_it_is_not_required(self):
        self.assertEqual(run_main("[MINOR] x", required="false", VERSION_BRANCHES="main", BASE_REF="epic/x"), {"type": ""})

    def test_version_branch_still_needs_a_type(self):
        self.assertEqual(run_main("[PATCH] x", VERSION_BRANCHES="main", BASE_REF="main"), {"type": "patch"})
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            run_main("Just a title", VERSION_BRANCHES="main", BASE_REF="main")

    def test_every_branch_needs_a_type_when_none_is_listed(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            run_main("Just a title", BASE_REF="epic/x")

    def test_live_branch_replaces_the_stale_event_branch(self):
        with mock.patch.object(pr_title, "fetch_live", return_value=("Just a title", "main")), \
                mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            run_main("Just a title", VERSION_BRANCHES="main", BASE_REF="epic/x", LIVE_TITLE="true", PR_NUMBER="7")

    def test_push_is_not_affected(self):
        pull = {"number": 3, "labels": []}
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            run_main("Merge", required="false", pull=pull, VERSION_BRANCHES="main", EVENT_NAME="push", SHA="abc")


class LabelTests(unittest.TestCase):
    LABEL = {"NO_VERSION_LABEL": "no-version"}

    def test_label_alone_passes_as_no_release(self):
        self.assertEqual(run_main("Just a title", labels=["no-version"], **self.LABEL), {"type": "none"})

    def test_neither_title_nor_label_fails_with_both_options_in_the_message(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            run_main("Just a title", labels=["ci"], **self.LABEL)

    def test_failure_message_asks_for_title_or_label(self):
        printed = []
        with mock.patch.dict(os.environ, {"TITLE": "x", "NO_VERSION_LABEL": "no-version", "GITHUB_OUTPUT": ""}), \
                mock.patch.object(pr_title, "fetch_labels", return_value=[]), \
                mock.patch("builtins.print", side_effect=lambda *a, **k: printed.append(a[0])), self.assertRaises(SystemExit):
            pr_title.main()
        self.assertIn("Set the version in the title", printed[0])
        self.assertIn("'no-version' label", printed[0])

    def test_title_wins_over_the_label(self):
        self.assertEqual(run_main("[KTK-1][MAJOR] x", labels=["no-version"], **self.LABEL), {"type": "major"})
        self.assertFalse(run_main.fetch.called)

    def test_empty_label_input_ignores_labels(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            run_main("Just a title", labels=["no-version"], NO_VERSION_LABEL="")

    def test_post_merge_without_type_or_label_reports_empty_type(self):
        out = run_main("Merge pull request #3", required="false", labels=[], SHA="abc", **self.LABEL)
        self.assertEqual(out, {"type": ""})

    def test_post_merge_label_means_no_release(self):
        out = run_main("Plain squash subject (#3)", required="false", labels=["no-version"], SHA="abc", **self.LABEL)
        self.assertEqual(out, {"type": "none"})

    def test_labels_are_looked_up_by_the_commit_post_merge(self):
        run_main("Plain (#3)", required="false", labels=[], SHA="abc", REPOSITORY="o/r", **self.LABEL)
        run_main.fetch.assert_called_once_with("o/r", "", "abc", None)


class PushGuardTests(unittest.TestCase):
    PUSH = {"EVENT_NAME": "push", "SHA": "abc", "REPOSITORY": "o/r", "NO_VERSION_LABEL": "no-version"}
    PULL = {"number": 7, "labels": [], "title": "[MINOR] Fixed later"}

    def run_push(self, title="Plain squash subject (#7)", pull=PULL, labels=None, **extra):
        return run_main(title, required="false", labels=labels, pull=pull, **{**self.PUSH, **extra})

    def error_message(self, **kwargs):
        printed = []
        with mock.patch("sys.stderr"), mock.patch("builtins.print", side_effect=lambda *a, **k: printed.append(a[0])), \
                self.assertRaises(SystemExit) as ctx:
            with mock.patch.object(pr_title, "fetch_labels", return_value=[]), \
                    mock.patch.object(pr_title, "fetch_pull", return_value=self.PULL), \
                    mock.patch.dict(os.environ, {"TITLE": "Plain (#7)", "REQUIRED": "false", "GITHUB_OUTPUT": "", **self.PUSH, **kwargs}):
                pr_title.main()
        self.assertEqual(ctx.exception.code, 1)
        return printed[0]

    def test_merged_pr_without_type_or_label_fails(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit) as ctx:
            self.run_push()
        self.assertEqual(ctx.exception.code, 1)

    def test_error_names_the_pr_and_both_ways_out(self):
        message = self.error_message()
        self.assertIn("::error", message)
        self.assertIn("PR #7", message)
        self.assertIn("[MAJOR|MINOR|PATCH|NONE]", message)
        self.assertIn("'no-version' label", message)

    def test_error_without_a_label_input_only_asks_for_the_title(self):
        self.assertNotIn("label", self.error_message(NO_VERSION_LABEL=""))

    def test_the_prs_current_title_is_not_trusted(self):
        # The squash subject is what was merged: a type added to the PR title afterwards fails too.
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            self.run_push(pull={**self.PULL, "title": "[MAJOR] Looks fine now"})

    def test_label_on_the_merged_pr_means_no_release(self):
        pull = {**self.PULL, "labels": [{"name": "no-version"}]}
        self.assertEqual(self.run_push(pull=pull, labels=["no-version"]), {"type": "none"})
        self.assertEqual(run_main.fetch.call_args[0][3], pull)

    def test_subject_type_wins_without_any_lookup(self):
        self.assertEqual(self.run_push(title="[PATCH] Fix (#7)"), {"type": "patch"})
        self.assertFalse(run_main.fetch_pull.called)

    def test_explicit_none_in_the_subject_is_unchanged(self):
        self.assertEqual(self.run_push(title="[NONE] Docs (#7)"), {"type": "none"})
        self.assertFalse(run_main.fetch_pull.called)

    def test_direct_push_only_warns_and_reports_an_empty_type(self):
        printed = []
        with mock.patch.dict(os.environ, {"TITLE": "wip", "REQUIRED": "false", "GITHUB_OUTPUT": "", **self.PUSH}), \
                mock.patch.object(pr_title, "fetch_pull", return_value=None), \
                mock.patch.object(pr_title, "fetch_labels", return_value=[]), \
                mock.patch("builtins.print", side_effect=lambda *a, **k: printed.append(a[0])):
            pr_title.main()
        self.assertIn("::warning", printed[0])
        self.assertEqual(self.run_push(pull=None), {"type": ""})

    def test_guard_can_be_turned_off(self):
        self.assertEqual(self.run_push(REQUIRE_TYPE_ON_PUSH="false"), {"type": ""})
        self.assertFalse(run_main.fetch_pull.called)

    def test_other_events_keep_reporting_an_empty_type(self):
        for event in ("workflow_dispatch", "pull_request", ""):
            with self.subTest(event=event):
                self.assertEqual(self.run_push(EVENT_NAME=event), {"type": ""})
                self.assertFalse(run_main.fetch_pull.called)

    def test_required_true_fails_on_its_own_without_a_lookup(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            run_main("Plain (#7)", required="true", **self.PUSH)
        self.assertFalse(run_main.fetch_pull.called)


class MainTests(unittest.TestCase):
    def test_valid_title_writes_the_type(self):
        self.assertEqual(run_main("[KTK-1][MAJOR] x"), {"type": "major"})

    def test_invalid_title_fails_by_default(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit) as ctx:
            run_main("no type here")
        self.assertEqual(ctx.exception.code, 1)

    def test_not_required_reports_empty_type(self):
        self.assertEqual(run_main("no type here", required="false"), {"type": ""})

    def test_none_is_a_valid_type(self):
        self.assertEqual(run_main("[NONE] docs", required="false"), {"type": "none"})

    def test_none_keyword_input(self):
        self.assertEqual(run_main("[KTK-1][NO-VER] docs", none_keyword="NO-VER"), {"type": "none"})

    def test_invalid_pattern_exits(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            run_main("x", pattern="(")


if __name__ == "__main__":
    unittest.main()
