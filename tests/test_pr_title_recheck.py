import json
import tempfile
import unittest
from unittest import mock

import yaml

from loader import ACTIONS, load

recheck = load("pr-title-recheck/pr_title_recheck.py")

WORKFLOWS = ACTIONS.parent / ".github" / "workflows"
CONFIG = {"repository": "o/r", "workflow": "pr.yml", "pattern": "", "none_keyword": "NONE", "label": "no-version", "version_branches": "", "wait_seconds": 60}
SHA = "a" * 40


def event(action="edited", changes=None, head_repo="o/r"):
    pull = {"number": 7, "head": {"sha": SHA, "repo": {"full_name": head_repo} if head_repo else None}}
    return {"action": action, "pull_request": pull, "changes": {"title": {"from": "old"}} if changes is None else changes}


def run(id=1, status="completed", conclusion="success", created="2026-01-01T00:00:01Z"):
    return {"id": id, "status": status, "conclusion": conclusion, "created_at": created}


def job(conclusion, name="pipeline / Verify", job_id=99):
    return {"id": job_id, "name": name, "steps": [{"name": "Checkout", "conclusion": "success"},
                                                  {"name": recheck.TITLE_STEP, "conclusion": conclusion}]}


class Api:
    """Stands in for `gh api`: routes by path suffix and records the calls."""

    def __init__(self, runs=(), jobs=(), run_by_id=None):
        self.runs, self.jobs, self.run_by_id, self.calls = list(runs), list(jobs), run_by_id or [], []

    def __call__(self, method, path):
        self.calls.append((method, path))
        if "/workflows/" in path:
            return {"workflow_runs": self.runs}
        if path.endswith("/rerun"):
            return {}
        if "/jobs?" in path:
            return {"jobs": self.jobs}
        return self.run_by_id.pop(0)

    def reran(self):
        return [path for method, path in self.calls if method == "POST"]


def go(api, title="[MINOR] Fixed", labels=(), evt=None, config=None, sleep=lambda s: None, base="main"):
    with mock.patch.object(recheck, "gh_api", api), \
            mock.patch.object(recheck.pr_title, "fetch_live", return_value=(title, base)), \
            mock.patch.object(recheck.pr_title, "fetch_labels", return_value=list(labels)):
        return recheck.run_recheck({**CONFIG, **(config or {})}, evt or event(), sleep)


class ConstantsTests(unittest.TestCase):
    def test_pipelines_use_the_job_and_step_names_the_recheck_reads(self):
        for name in ("scripts-pipeline", "plugin-pipeline"):
            with self.subTest(pipeline=name):
                workflow = yaml.safe_load((WORKFLOWS / f"{name}.yml").read_text(encoding="utf-8"))
                verify = workflow["jobs"]["verify"]
                self.assertEqual(verify["name"], recheck.VERIFY_JOB)
                step = next(s for s in verify["steps"] if s.get("name") == recheck.TITLE_STEP)
                self.assertIn("pr-title-check", step["uses"])

    def test_recheck_workflow_asks_only_for_what_it_needs(self):
        workflow = yaml.safe_load((WORKFLOWS / "pr-title-recheck.yml").read_text(encoding="utf-8"))
        self.assertEqual(workflow["jobs"]["recheck"]["permissions"], {"actions": "write", "pull-requests": "read"})


class HelperTests(unittest.TestCase):
    def test_workflow_file(self):
        for value in ("pr.yml", ".github/workflows/pr.yml", "o/r/.github/workflows/pr.yml@refs/pull/7/merge"):
            self.assertEqual(recheck.workflow_file(value), "pr.yml")

    def test_title_conclusion(self):
        self.assertEqual(recheck.title_conclusion(job("failure")), "failure")
        self.assertIsNone(recheck.title_conclusion({"steps": [{"name": "Checkout", "conclusion": "success"}]}))

    def test_title_validity_uses_title_or_label(self):
        valid = lambda title, labels=(): recheck.title_is_valid(title, list(labels), "", "NONE", "no-version")
        self.assertTrue(valid("[KTK-1][MINOR] x"))
        self.assertFalse(valid("plain"))
        self.assertTrue(valid("plain", ["no-version"]))
        self.assertFalse(recheck.title_is_valid("plain", ["no-version"], "", "NONE", ""))

    def test_latest_run_skips_cancelled_and_takes_the_newest(self):
        runs = [run(1, created="2026-01-01T00:00:01Z"), run(2, conclusion="cancelled", created="2026-01-01T00:00:09Z"),
                run(3, created="2026-01-01T00:00:05Z")]
        with mock.patch.object(recheck, "gh_api", Api(runs=runs)):
            self.assertEqual(recheck.latest_run("o/r", "pr.yml", SHA)["id"], 3)
        with mock.patch.object(recheck, "gh_api", Api(runs=[])):
            self.assertIsNone(recheck.latest_run("o/r", "pr.yml", SHA))

    def test_verify_job_is_found_by_the_last_name_part(self):
        jobs = [{"id": 1, "name": "pipeline / Tests (ubuntu-latest)"}, {"id": 2, "name": "pipeline / Verify"}]
        with mock.patch.object(recheck, "gh_api", Api(jobs=jobs)):
            self.assertEqual(recheck.verify_job("o/r", 5)["id"], 2)
        with mock.patch.object(recheck, "gh_api", Api(jobs=jobs[:1])):
            self.assertIsNone(recheck.verify_job("o/r", 5))


class WaitTests(unittest.TestCase):
    def test_completed_run_is_returned_without_sleeping(self):
        sleep = mock.Mock()
        self.assertEqual(recheck.wait_for_run("o/r", run(), 60, sleep)["id"], 1)
        sleep.assert_not_called()

    def test_polls_until_completed(self):
        api = Api(run_by_id=[run(status="in_progress"), run(status="completed")])
        sleep = mock.Mock()
        with mock.patch.object(recheck, "gh_api", api):
            done = recheck.wait_for_run("o/r", run(status="queued"), 120, sleep)
        self.assertEqual(done["status"], "completed")
        self.assertEqual(sleep.call_count, 2)

    def test_gives_up_after_the_bound(self):
        api = Api(run_by_id=[run(status="in_progress")] * 10)
        with mock.patch.object(recheck, "gh_api", api):
            self.assertIsNone(recheck.wait_for_run("o/r", run(status="in_progress"), 30, lambda s: None))
        self.assertEqual(len(api.calls), 2)


class RecheckTests(unittest.TestCase):
    def test_title_fixed_after_a_failed_run_reruns_verify(self):
        api = Api(runs=[run(conclusion="failure")], jobs=[job("failure")])
        self.assertIn("re-ran", go(api))
        self.assertEqual(api.reran(), ["repos/o/r/actions/jobs/99/rerun"])

    def test_title_broken_after_a_green_run_reruns_verify(self):
        api = Api(runs=[run()], jobs=[job("success")])
        self.assertIn("re-ran", go(api, title="no type here"))
        self.assertEqual(len(api.reran()), 1)

    def test_label_added_counts_as_valid(self):
        api = Api(runs=[run(conclusion="failure")], jobs=[job("failure")])
        self.assertIn("re-ran", go(api, title="plain", labels=["no-version"]))

    def test_unchanged_validity_does_nothing(self):
        for conclusion, title in (("success", "[PATCH] still fine"), ("failure", "still broken")):
            with self.subTest(conclusion=conclusion):
                api = Api(runs=[run()], jobs=[job(conclusion)])
                self.assertIn("nothing to do", go(api, title=title))
                self.assertEqual(api.reran(), [])

    def test_body_edit_is_skipped_before_any_call(self):
        api = Api()
        self.assertIn("changed neither the title nor the branch", go(api, evt=event(changes={"body": {"from": "x"}})))
        self.assertEqual(api.calls, [])

    def test_moving_an_untyped_pr_to_a_version_branch_reruns_verify(self):
        api = Api([run()], [job("success")])
        moved = event(changes={"base": {"ref": {"from": "epic/x"}}})

        self.assertIn("re-ran", go(api, title="plain", evt=moved, config={"version_branches": "main"}))

    def test_moving_an_untyped_pr_out_of_a_version_branch_reruns_verify(self):
        api = Api([run(conclusion="failure")], [job("failure")])
        moved = event(changes={"base": {"ref": {"from": "main"}}})

        self.assertIn("re-ran", go(api, title="plain", evt=moved, config={"version_branches": "main"}, base="epic/x"))

    def test_title_edit_outside_the_version_branches_does_nothing(self):
        api = Api([run()], [job("success")])

        self.assertIn("nothing to do", go(api, title="plain", config={"version_branches": "main"}, base="epic/x"))
        self.assertEqual(api.reran(), [])

    def test_the_run_of_this_pr_wins_over_a_newer_one_of_the_same_commit(self):
        own = {**run(1), "pull_requests": [{"number": 7}]}
        other = {**run(2, conclusion="failure", created="2026-01-01T00:00:09Z"), "pull_requests": [{"number": 8}]}
        with mock.patch.object(recheck, "gh_api", Api([own, other])):
            self.assertEqual(recheck.latest_run("o/r", "pr.yml", SHA, "7")["id"], 1)
            self.assertEqual(recheck.latest_run("o/r", "pr.yml", SHA, "9")["id"], 2)
        api = Api([own, other], [job("failure")])
        go(api)
        self.assertIn("repos/o/r/actions/runs/1/jobs", str(api.calls))

    def main_output(self, outcome=None, error=None, env=None):
        with tempfile.NamedTemporaryFile("w", suffix=".json") as f:
            json.dump(event(), f)
            f.flush()
            values = {"REPOSITORY": "o/r", "WORKFLOW": "pr.yml", "GITHUB_EVENT_PATH": f.name, **(env or {})}
            with mock.patch.dict(recheck.os.environ, values), mock.patch("builtins.print") as printed, \
                    mock.patch.object(recheck, "run_recheck", return_value=outcome, side_effect=error) as called:
                try:
                    recheck.main()
                except SystemExit:
                    pass
        return printed.call_args[0][0], called.call_args[0][0]

    def test_a_timeout_is_a_warning(self):
        self.assertTrue(self.main_output(f"{recheck.TIMED_OUT}: x")[0].startswith("::warning"))
        self.assertTrue(self.main_output("nothing to do")[0].startswith("::notice"))

    def test_a_wrong_branch_list_is_an_error(self):
        self.assertTrue(self.main_output(error=ValueError("bad list"))[0].startswith("::error"))

    def test_main_reads_the_version_branches(self):
        self.assertEqual(self.main_output("ok", env={"VERSION_BRANCHES": "main"})[1]["version_branches"], "main")

    def test_other_actions_are_not_filtered_by_changes(self):
        api = Api(runs=[run(conclusion="failure")], jobs=[job("failure")])
        self.assertIn("re-ran", go(api, evt=event(action="labeled", changes={}), title="plain", labels=["no-version"]))

    def test_fork_is_skipped(self):
        api = Api()
        self.assertIn("fork", go(api, evt=event(head_repo="someone/r")))
        self.assertIn("fork", go(api, evt=event(head_repo=None)))
        self.assertEqual(api.calls, [])

    def test_no_run_for_the_head_commit(self):
        api = Api(runs=[])
        self.assertIn("no run", go(api))

    def test_run_that_never_finishes_is_skipped(self):
        api = Api(runs=[run(status="in_progress", conclusion=None)], run_by_id=[run(status="in_progress")] * 10)
        self.assertIn("did not finish", go(api, config={"wait_seconds": 15}))
        self.assertEqual(api.reran(), [])

    def test_waits_for_the_run_then_compares(self):
        api = Api(runs=[run(status="in_progress", conclusion=None)], jobs=[job("failure")],
                  run_by_id=[run(status="completed", conclusion="failure")])
        self.assertIn("re-ran", go(api))

    def test_title_step_without_a_verdict_is_skipped(self):
        for conclusion in ("skipped", "cancelled", None):
            with self.subTest(conclusion=conclusion):
                api = Api(runs=[run()], jobs=[job(conclusion)])
                self.assertIn("no verdict", go(api))
                self.assertEqual(api.reran(), [])

    def test_run_without_a_verify_job_is_skipped(self):
        api = Api(runs=[run()], jobs=[{"id": 1, "name": "pipeline / Tests (ubuntu-latest)", "steps": []}])
        self.assertIn("no such step", go(api))


class MainTests(unittest.TestCase):
    def test_api_failure_is_an_error(self):
        env = {"REPOSITORY": "o/r", "WORKFLOW": "pr.yml", "GITHUB_EVENT_PATH": "event.json", "WAIT_SECONDS": "0"}
        opened = mock.mock_open(read_data=json.dumps(event()))
        with mock.patch.dict("os.environ", env), mock.patch("builtins.open", opened), \
                mock.patch.object(recheck, "run_recheck", side_effect=recheck.ApiError("boom")), \
                mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            recheck.main()

    def test_gh_api_raises_with_the_stderr(self):
        failed = mock.Mock(returncode=1, stdout="", stderr="HTTP 403")
        with mock.patch.object(recheck.subprocess, "run", return_value=failed), self.assertRaisesRegex(recheck.ApiError, "HTTP 403"):
            recheck.gh_api("POST", "repos/o/r/x")


if __name__ == "__main__":
    unittest.main()
