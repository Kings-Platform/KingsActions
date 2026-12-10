import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

pr_title = load("pr-title-check/pr_title.py")


def run_main(title, required="true", pattern="", none_keyword="", labels=None, **env_extra) -> dict[str, str]:
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp) / "output"
        env = {**env_extra, "TITLE": title, "REQUIRED": required, "PATTERN": pattern, "NONE_KEYWORD": none_keyword, "GITHUB_OUTPUT": str(output)}
        with mock.patch.dict(os.environ, env), mock.patch("builtins.print"), \
                mock.patch.object(pr_title, "fetch_labels", return_value=labels or []) as fetch:
            run_main.fetch = fetch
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

    def test_api_failure_exits(self):
        failed = mock.Mock(returncode=1, stdout="", stderr="boom")
        with mock.patch.object(pr_title.subprocess, "run", return_value=failed), \
                mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            pr_title.fetch_labels("o/r", "7", "")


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
        run_main.fetch.assert_called_once_with("o/r", "", "abc")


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
