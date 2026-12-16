import json
import os
import subprocess
import unittest
from unittest import mock

import yaml

from loader import ACTIONS, load

merge = load("gitflow-sync-merge/gitflow_sync_merge.py")

ACTION = ACTIONS / "gitflow-sync-merge" / "action.yml"
ENV = {"REPOSITORY": "o/r", "PR_NUMBER": "7", "SOURCE": "main", "TARGET": "develop", "ALLOWED_AUTHORS": "sync-bot[bot]"}


def pull(**overrides):
    data = {"state": "open", "draft": False, "user": {"login": "sync-bot[bot]"}, "commits": 3,
            "base": {"ref": "develop", "repo": {"full_name": "o/r"}},
            "head": {"sha": "abc", "ref": "sync/main-to-develop", "repo": {"full_name": "o/r"}}}
    data.update(overrides)
    return data


class Gh:
    """Stands in for `gh`: answers the PR read and the compare, and records every call."""

    def __init__(self, pull_data, ahead="0"):
        self.pull_data, self.ahead, self.calls = pull_data, ahead, []

    def __call__(self, *args):
        self.calls.append(args)
        if args[0] == "api" and "/compare/" in args[1]:
            return self.ahead
        if args[0] == "api":
            return json.dumps(self.pull_data)
        return ""

    def merged(self):
        return [call for call in self.calls if call[:2] == ("pr", "merge")]


def run_main(pull_data, ahead="0", **env_extra):
    gh = Gh(pull_data, ahead)
    with mock.patch.dict(os.environ, {**ENV, **env_extra}), mock.patch.object(merge, "gh", gh), mock.patch("builtins.print") as out:
        merge.main()
    gh.printed = " ".join(str(call.args[0]) for call in out.call_args_list)
    return gh


class MergeTests(unittest.TestCase):
    def test_eligible_pr_merges_with_a_merge_commit_pinned_to_the_head(self):
        gh = run_main(pull())
        self.assertEqual(gh.merged(), [("pr", "merge", "7", "--merge", "--admin", "--match-head-commit", "abc", "-R", "o/r")])

    def test_commits_not_on_the_source_are_never_merged(self):
        gh = run_main(pull(), ahead="2")
        self.assertEqual(gh.merged(), [])
        self.assertIn("::notice", gh.printed)
        self.assertIn("not on `main`", gh.printed)

    def test_the_compare_uses_the_head_sha_and_the_source(self):
        gh = run_main(pull(), SOURCE="release/1")
        compare = next(call[1] for call in gh.calls if "/compare/" in call[1])
        self.assertTrue(compare.startswith("repos/o/r/compare/release%2F1...abc"))
        self.assertNotIn("sync/main-to-develop", compare)

    def test_unreadable_compare_is_an_error_and_merges_nothing(self):
        for answer in ("", "null", "oops"):
            with self.subTest(answer=answer):
                gh = Gh(pull(), ahead=answer)
                with mock.patch.dict(os.environ, ENV), mock.patch.object(merge, "gh", gh), mock.patch("builtins.print"):
                    with self.assertRaises(SystemExit) as caught:
                        merge.main()
                self.assertIn("::error", str(caught.exception))
                self.assertEqual(gh.merged(), [])

    def test_author_not_allowed_is_left_alone(self):
        gh = run_main(pull(user={"login": "human"}))
        self.assertEqual(gh.merged(), [])
        self.assertIn("human", gh.printed)

    def test_author_list_and_case(self):
        self.assertEqual(len(run_main(pull(user={"login": "Alice"}), ALLOWED_AUTHORS="x, alice").merged()), 1)

    def test_closed_pr_is_left_alone(self):
        self.assertEqual(run_main(pull(state="closed")).merged(), [])

    def test_draft_is_left_alone(self):
        self.assertEqual(run_main(pull(draft=True)).merged(), [])

    def test_other_base_is_left_alone(self):
        self.assertEqual(run_main(pull(base={"ref": "main", "repo": {"full_name": "o/r"}})).merged(), [])

    def test_fork_is_left_alone(self):
        fork = {"sha": "abc", "ref": "x", "repo": {"full_name": "someone/r"}}
        gh = run_main(pull(head=fork))
        self.assertEqual(gh.merged(), [])
        self.assertIn("another repository", gh.printed)

    def test_pr_without_commits_is_left_alone(self):
        self.assertEqual(run_main(pull(commits=0)).merged(), [])

    def test_a_refusal_is_a_notice_and_does_not_compare(self):
        gh = run_main(pull(draft=True))
        self.assertFalse(any("/compare/" in call[1] for call in gh.calls))
        self.assertNotIn("::error", gh.printed)

    def test_every_refusal_is_listed(self):
        found = merge.refusals(merge.read(pull(draft=True, state="closed", commits=0, user={"login": "h"}), "7"), "develop", ["a"])
        self.assertEqual(len(found), 4)

    def test_missing_fields_are_an_error_and_merge_nothing(self):
        broken = {"state": None, "draft": None, "user": None, "commits": None, "head": {"sha": None}, "base": {"ref": None}}
        cases = {key: {**pull(), key: broken[key]} for key in broken}
        cases["head repo"] = pull(head={"sha": "abc", "repo": None})
        cases["base repo"] = pull(base={"ref": "develop"})
        cases["login"] = pull(user={})
        cases["empty sha"] = pull(head={"sha": "", "repo": {"full_name": "o/r"}})
        for name, data in cases.items():
            with self.subTest(missing=name):
                gh = Gh(data)
                with mock.patch.dict(os.environ, ENV), mock.patch.object(merge, "gh", gh), mock.patch("builtins.print"):
                    with self.assertRaises(SystemExit) as caught:
                        merge.main()
                self.assertIn("::error", str(caught.exception))
                self.assertEqual(gh.merged(), [])

    def test_needs_a_number(self):
        with self.assertRaises(SystemExit):
            run_main(pull(), PR_NUMBER="")


class GhTests(unittest.TestCase):
    def test_failure_raises(self):
        done = subprocess.CompletedProcess(["gh"], 1, "", "boom")
        with mock.patch.object(subprocess, "run", return_value=done), mock.patch("builtins.print"):
            with self.assertRaises(subprocess.CalledProcessError):
                merge.gh("pr", "merge")


class ActionTests(unittest.TestCase):
    def test_inputs(self):
        action = yaml.safe_load(ACTION.read_text(encoding="utf-8"))
        for name in ("pr-number", "allowed-authors", "github-token"):
            self.assertTrue(action["inputs"][name]["required"], name)
        self.assertNotIn("default", action["inputs"]["allowed-authors"])

    def test_no_organization_is_named(self):
        text = ACTION.read_text(encoding="utf-8") + (ACTIONS / "gitflow-sync-merge" / "gitflow_sync_merge.py").read_text(encoding="utf-8")
        self.assertNotRegex(text, r"(?i)kings|maria|cacau")


if __name__ == "__main__":
    unittest.main()
