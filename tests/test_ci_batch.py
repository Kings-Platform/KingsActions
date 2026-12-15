import json
import os
import subprocess
import unittest
from unittest import mock

import yaml

from loader import ACTIONS, load

ci_batch = load("ci-batch/ci_batch.py")

WORKFLOW = ACTIONS.parent / ".github" / "workflows" / "ci-batch.yml"
ENV = {"REPOSITORY": "o/r", "PR_NUMBER": "7", "LABEL": "ci-batch", "MERGE_METHOD": "squash",
       "ALLOWED_AUTHORS": "kings-agent[bot]", "ALLOWED_PATHS": ".github/"}


def pull(author="kings-agent[bot]", title="[KTK-1][NONE] CI", labels=("ci-batch",), draft=False):
    return {"user": {"login": author}, "title": title, "labels": [{"name": name} for name in labels], "draft": draft}


class Gh:
    """Stands in for `gh`: answers the two reads and records every call."""

    def __init__(self, pull_data, files):
        self.pull_data, self.files, self.calls = pull_data, files, []

    def __call__(self, *args, check=True):
        self.calls.append(args)
        if args[0] == "api" and args[1] == "--paginate":
            return "\n".join(self.files)
        if args[0] == "api" and len(args) == 2:
            return json.dumps(self.pull_data)
        return ""

    def verbs(self):
        return [call[:2] for call in self.calls[2:]]


def run_main(pull_data, files, **env_extra):
    gh = Gh(pull_data, files)
    with mock.patch.dict(os.environ, {**ENV, **env_extra}), mock.patch.object(ci_batch, "gh", gh), mock.patch("builtins.print"):
        ci_batch.main()
    return gh


class ReasonsTests(unittest.TestCase):
    ALLOWED = ["kings-agent[bot]"]

    def reasons(self, p, paths):
        return ci_batch.reasons(p, paths, self.ALLOWED, [".github/"])

    def test_ci_only_pr_passes(self):
        self.assertEqual(self.reasons(pull(), [".github/workflows/a.yml", ".github/b.md"]), [])

    def test_a_file_outside_the_prefix_fails(self):
        found = self.reasons(pull(), [".github/a.yml", "src/app.py"])
        self.assertEqual(len(found), 1)
        self.assertIn("src/app.py", found[0])

    def test_a_lookalike_folder_fails(self):
        self.assertEqual(len(self.reasons(pull(), [".githubx/a.yml"])), 1)

    def test_several_prefixes(self):
        self.assertEqual(ci_batch.reasons(pull(), ["docs/a.md", ".github/a.yml"], self.ALLOWED, [".github/", "docs/"]), [])
        self.assertEqual(len(ci_batch.reasons(pull(), ["src/a.py"], self.ALLOWED, [".github/", "docs/"])), 1)

    def test_other_author_fails(self):
        self.assertIn("human", self.reasons(pull(author="human"), [".github/a.yml"])[0])

    def test_each_release_type_in_the_title_fails(self):
        for kind in ("MAJOR", "minor", "Patch"):
            with self.subTest(kind=kind):
                self.assertEqual(len(self.reasons(pull(title=f"[KTK-1][{kind}] x"), [".github/a.yml"])), 1)

    def test_none_title_is_fine(self):
        self.assertEqual(self.reasons(pull(title="[NONE] x"), [".github/a.yml"]), [])

    def test_every_reason_is_listed(self):
        self.assertEqual(len(self.reasons(pull(author="h", title="[MINOR] x"), ["a.py"])), 3)

    def test_long_list_of_files_is_cut(self):
        found = self.reasons(pull(), [f"f{i}.py" for i in range(9)])
        self.assertIn("e outros", found[0])


class MainTests(unittest.TestCase):
    def test_eligible_pr_enables_auto_merge(self):
        gh = run_main(pull(), [".github/a.yml"])
        self.assertEqual(gh.calls[-1], ("pr", "merge", "7", "--auto", "--squash", "-R", "o/r"))
        self.assertEqual(len(gh.calls), 3)

    def test_merge_method_is_an_input(self):
        gh = run_main(pull(), [".github/a.yml"], MERGE_METHOD="rebase")
        self.assertIn("--rebase", gh.calls[-1])

    def test_bad_merge_method_fails(self):
        with self.assertRaises(SystemExit):
            run_main(pull(), [], MERGE_METHOD="fast")

    def test_allowed_authors_input(self):
        gh = run_main(pull(author="alice"), [".github/a.yml"], ALLOWED_AUTHORS="kings-agent[bot], alice")
        self.assertIn("--auto", gh.calls[-1])

    def test_no_label_does_nothing(self):
        gh = run_main(pull(labels=("other",)), ["src/a.py"])
        self.assertEqual(len(gh.calls), 1)

    def test_draft_does_nothing(self):
        gh = run_main(pull(draft=True), [".github/a.yml"])
        self.assertEqual(len(gh.calls), 1)

    def test_ineligible_pr_disables_unlabels_and_comments(self):
        gh = run_main(pull(), [".github/a.yml", "src/a.py"])
        self.assertEqual(gh.calls[2], ("pr", "merge", "7", "--disable-auto", "-R", "o/r"))
        self.assertEqual(gh.calls[3], ("api", "-X", "DELETE", "repos/o/r/issues/7/labels/ci-batch"))
        self.assertEqual(gh.calls[4][:3], ("pr", "comment", "7"))
        self.assertIn("src/a.py", gh.calls[4][-1])
        self.assertFalse(any("--auto" in call for call in gh.calls))

    def test_files_are_read_with_pagination(self):
        gh = run_main(pull(), [".github/a.yml"])
        self.assertIn("--paginate", gh.calls[1])
        self.assertIn("previous_filename", gh.calls[1][-1])


class GhTests(unittest.TestCase):
    def test_failure_raises(self):
        done = subprocess.CompletedProcess(["gh"], 1, "", "boom")
        with mock.patch.object(subprocess, "run", return_value=done), mock.patch("builtins.print"):
            with self.assertRaises(subprocess.CalledProcessError):
                ci_batch.gh("pr", "merge")
            self.assertEqual(ci_batch.gh("pr", "merge", check=False), "")


class WorkflowTests(unittest.TestCase):
    def test_workflow_has_only_calls_no_inline_script(self):
        workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
        steps = workflow["jobs"]["ci-batch"]["steps"]
        self.assertTrue(all("run" not in step for step in steps))
        self.assertEqual(workflow["permissions"], {})

    def test_the_bot_comes_from_secrets_and_no_organization_is_named(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        workflow = yaml.safe_load(text)
        call = (workflow.get("on") or workflow[True])["workflow_call"]
        self.assertTrue(call["secrets"]["app-id"]["required"] and call["secrets"]["app-private-key"]["required"])
        self.assertTrue(call["inputs"]["allowed-authors"]["required"])
        self.assertNotIn("default", call["inputs"]["allowed-authors"])
        step = workflow["jobs"]["ci-batch"]["steps"][0]
        self.assertEqual(step["with"]["permission-pull-requests"], "write")
        self.assertNotRegex(text + (ACTIONS / "ci-batch" / "ci_batch.py").read_text(encoding="utf-8"), r"(?i)kings-agent|maria|cacau")


if __name__ == "__main__":
    unittest.main()
