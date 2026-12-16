import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from loader import ACTIONS, load

opener = load("gitflow-sync-open/gitflow_sync_open.py")

ACTION = ACTIONS / "gitflow-sync-open" / "action.yml"
ENV = {"REPOSITORY": "o/r", "SOURCE": "main", "TARGET": "develop", "BRANCH": "", "PR_TITLE": "", "LABELS": "", "NOTIFY": ""}
BRANCH = "sync/main-to-develop"


class Gh:
    """Stands in for `gh` over a small repository: branch tips, compare counts, one PR, labels and comments."""

    def __init__(self, tips=None, ahead=None, pr=None, labels=("sync",), mergeable=("true",), comments=""):
        self.tips = {"main": "m1", "develop": "d1", **(tips or {})}
        self.ahead = {("develop", "main"): "2", **(ahead or {})}
        self.pr, self.labels, self.mergeable, self.comments = pr, list(labels), list(mergeable), comments
        self.calls = []

    def __call__(self, *args, check=True):
        self.calls.append(args)
        path = args[1] if args[0] == "api" and not args[1].startswith("-") else args[3] if args[:2] == ("api", "--method") else args[2]
        if "/compare/" in path:
            base, head = path.split("/compare/")[1].split("?")[0].replace("%2F", "/").split("...")
            return self.ahead.get((base, head), "0")
        if "/branches/" in path:
            return self.tips.get(path.split("/branches/")[1].replace("%2F", "/"), "")
        if path.endswith("/labels?per_page=100"):
            return "\n".join(self.labels)
        if "/pulls?" in path:
            return "\n".join(["3\tfeature/x\to/r", f"4\t{BRANCH}\tfork/r"] + ([f"{self.pr}\t{BRANCH}\to/r"] if self.pr else []))
        if path.endswith("/pulls"):
            return "9"
        if path.endswith("/pulls/9") or path.endswith(f"/pulls/{self.pr}"):
            return self.mergeable.pop(0) if len(self.mergeable) > 1 else self.mergeable[0]
        if "/comments?" in path:
            return self.comments
        return ""

    def writes(self, fragment):
        return [call for call in self.calls if any(fragment in part for part in call)]


def run_main(gh, **env_extra):
    with tempfile.TemporaryDirectory() as folder:
        output = Path(folder) / "out"
        env = {**ENV, "GITHUB_OUTPUT": str(output), **env_extra}
        with mock.patch.dict(os.environ, env), mock.patch.object(opener, "gh", gh), \
                mock.patch.object(opener.time, "sleep"), mock.patch("builtins.print") as out:
            opener.main()
        text = output.read_text(encoding="utf-8") if output.exists() else ""
    gh.outputs = dict(line.split("=", 1) for line in text.splitlines())
    gh.printed = "\n".join(str(call.args[0]) for call in out.call_args_list)
    return gh


class NothingToSyncTests(unittest.TestCase):
    def test_target_already_containing_the_source_does_nothing(self):
        gh = run_main(Gh(ahead={("develop", "main"): "0"}))
        self.assertEqual(len(gh.calls), 1)
        self.assertIn("already contains", gh.printed)
        self.assertEqual(gh.outputs, {"pr-number": "", "conflict": "false"})

    def test_an_unreadable_compare_is_an_error_and_changes_nothing(self):
        for answer in ("", "null"):
            with self.subTest(answer=answer):
                gh = Gh(ahead={("develop", "main"): answer})
                with self.assertRaises(SystemExit):
                    run_main(gh)
                self.assertEqual(len(gh.calls), 1)


class BranchTests(unittest.TestCase):
    def test_missing_branch_is_created_at_the_source_tip(self):
        gh = run_main(Gh())
        create = gh.writes("git/refs")
        self.assertEqual(len(create), 1)
        self.assertIn(f"ref=refs/heads/{BRANCH}", create[0])
        self.assertIn("sha=m1", create[0])

    def test_branch_behind_the_source_moves_to_its_tip(self):
        gh = run_main(Gh(tips={BRANCH: "old"}))
        move = gh.writes("git/refs/heads/")
        self.assertEqual(len(move), 1)
        self.assertIn("PATCH", move[0])
        self.assertIn("sha=m1", move[0])
        self.assertIn(f"repos/o/r/git/refs/heads/{BRANCH}", move[0])
        self.assertNotIn("force=true", move[0])

    def test_branch_with_a_commit_outside_the_source_is_never_overwritten(self):
        gh = run_main(Gh(tips={BRANCH: "resolved"}, ahead={("develop", "main"): "2", ("main", BRANCH): "1", ("develop", BRANCH): "1"}, pr=5))
        self.assertEqual(gh.writes("git/refs"), [])
        self.assertIn("left as it is", gh.printed)

    def test_a_leftover_branch_whose_commits_the_target_already_has_is_reused(self):
        gh = run_main(Gh(tips={BRANCH: "resolved"}, ahead={("main", BRANCH): "1", ("develop", BRANCH): "0"}))
        move = gh.writes("git/refs")
        self.assertEqual(len(move), 1)
        self.assertIn("force=true", move[0])

    def test_branch_already_at_the_tip_is_left_alone(self):
        gh = run_main(Gh(tips={BRANCH: "m1"}))
        self.assertEqual(gh.writes("git/refs"), [])

    def test_names_are_encoded_in_api_paths(self):
        gh = run_main(Gh(tips={"rel/1": "m1"}, ahead={("dev/x", "rel/1"): "1"}), SOURCE="rel/1", TARGET="dev/x")
        paths = [call[1] for call in gh.calls if "/compare/" in call[1] or "/branches/" in call[1]]
        self.assertTrue(paths)
        self.assertTrue(all("rel%2F1" in path or "sync%2Frel%2F1-to-dev%2Fx" in path or "dev%2Fx" in path for path in paths), paths)
        self.assertTrue(gh.writes("sync/rel/1-to-dev/x"))

    def test_the_branch_and_title_are_inputs(self):
        gh = run_main(Gh(), BRANCH="my/branch", PR_TITLE="Back to develop")
        create = gh.writes("title=")[0]
        self.assertIn("title=Back to develop", create)
        self.assertIn("head=my/branch", create)


class PullRequestTests(unittest.TestCase):
    def test_opens_a_ready_pr_in_portuguese_with_a_merge_commit_note(self):
        gh = run_main(Gh())
        create = gh.writes("title=")[0]
        self.assertIn("title=Sync main → develop", create)
        self.assertIn("draft=false", create)
        body = next(part for part in create if part.startswith("body="))
        self.assertIn("merge commit", body)
        self.assertIn("Traz de volta", body)
        self.assertEqual(gh.outputs["pr-number"], "9")

    def test_reuses_the_open_pr(self):
        gh = run_main(Gh(pr=5))
        self.assertEqual(gh.writes("title="), [])
        self.assertEqual(gh.outputs["pr-number"], "5")
        lookup = gh.writes("state=open")[0]
        self.assertIn("base=develop", lookup[2])

    def test_the_pr_is_matched_here_and_not_by_the_api_head_filter(self):
        gh = run_main(Gh())  # other branch and a fork's branch of the same name are open
        self.assertEqual(len(gh.writes("title=")), 1)
        self.assertNotIn("head=", gh.writes("state=open")[0][2])

    def test_labels_are_applied(self):
        gh = run_main(Gh(labels=("sync", "bot")), LABELS="sync, bot")
        apply = gh.writes("labels[]=")[0]
        self.assertIn("labels[]=sync", apply)
        self.assertIn("labels[]=bot", apply)

    def test_a_missing_label_is_a_clear_error_before_anything_is_written(self):
        gh = Gh(labels=("other",))
        with self.assertRaises(SystemExit) as caught:
            run_main(gh, LABELS="sync")
        self.assertIn("sync", str(caught.exception))
        self.assertEqual(gh.writes("git/refs"), [])
        self.assertEqual(gh.writes("title="), [])

    def test_no_labels_means_no_label_call(self):
        self.assertEqual(run_main(Gh()).writes("/labels"), [])


class ConflictTests(unittest.TestCase):
    def test_clean_pr_says_nothing(self):
        gh = run_main(Gh())
        self.assertEqual(gh.outputs["conflict"], "false")
        self.assertEqual([c for c in gh.calls if c[1].endswith("/comments")], [])
        self.assertNotIn("::warning", gh.printed)

    def test_polls_while_mergeable_is_not_computed_yet(self):
        gh = run_main(Gh(mergeable=("null", "null", "true")))
        self.assertEqual(len([c for c in gh.calls if c[1].endswith("/pulls/9")]), 3)
        self.assertEqual(gh.outputs["conflict"], "false")

    def test_polling_is_bounded(self):
        gh = run_main(Gh(mergeable=("null",)))
        self.assertEqual(len([c for c in gh.calls if c[1].endswith("/pulls/9")]), opener.POLLS)
        self.assertIn("conflict not checked", gh.printed)
        self.assertEqual(gh.outputs["conflict"], "false")

    def test_conflict_comments_once_mentions_and_warns(self):
        gh = run_main(Gh(mergeable=("false",)), NOTIFY="@maintainer")
        comment = [c for c in gh.writes(opener.MARKER) if c[-2] == "-f"]
        self.assertEqual(len(comment), 1)
        self.assertIn("@maintainer", comment[0][-1])
        self.assertIn("conflito", comment[0][-1])
        self.assertIn("::warning", gh.printed)
        self.assertEqual(gh.outputs["conflict"], "true")
        self.assertEqual(gh.outputs["pr-number"], "9")

    def test_conflict_without_notify_mentions_nobody(self):
        gh = run_main(Gh(mergeable=("false",)))
        self.assertNotIn("@", [c for c in gh.writes(opener.MARKER) if c[-2] == "-f"][0][-1])

    def test_a_later_run_does_not_comment_again(self):
        gh = run_main(Gh(mergeable=("false",), comments="123"))
        self.assertEqual([c for c in gh.calls if c[1].endswith("/comments")], [])
        self.assertIn("::warning", gh.printed)
        self.assertEqual(gh.outputs["conflict"], "true")


class GhTests(unittest.TestCase):
    def test_failure_raises_or_returns_nothing(self):
        done = subprocess.CompletedProcess(["gh"], 1, "error body", "boom")
        with mock.patch.object(subprocess, "run", return_value=done), mock.patch("builtins.print"):
            with self.assertRaises(subprocess.CalledProcessError):
                opener.gh("api", "x")
            self.assertEqual(opener.gh("api", "x", check=False), "")


class ActionTests(unittest.TestCase):
    def setUp(self):
        self.action = yaml.safe_load(ACTION.read_text(encoding="utf-8"))

    def test_inputs_and_outputs(self):
        self.assertTrue(self.action["inputs"]["github-token"]["required"])
        self.assertEqual(self.action["inputs"]["source"]["default"], "main")
        self.assertEqual(self.action["inputs"]["target"]["default"], "develop")
        self.assertEqual(self.action["inputs"]["labels"]["default"], "")
        self.assertEqual(set(self.action["outputs"]), {"pr-number", "conflict"})

    def test_no_organization_is_named(self):
        text = ACTION.read_text(encoding="utf-8") + (ACTIONS / "gitflow-sync-open" / "gitflow_sync_open.py").read_text(encoding="utf-8")
        self.assertNotRegex(text, r"(?i)kings|maria|cacau")


if __name__ == "__main__":
    unittest.main()
