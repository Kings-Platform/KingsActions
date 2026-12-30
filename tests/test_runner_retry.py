import copy
import io
import unittest
import urllib.parse
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from loader import load

try:
    import yaml
except ImportError:  # PyYAML is not stdlib; CI installs it.
    yaml = None

runner_retry = load("runner-retry/runner_retry.py")

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "runner-retry.yml"
ACTION = ROOT / "actions" / "runner-retry" / "action.yml"
DEFAULTS = {"max-retries": 3, "wait-minutes": 10, "consequence-jobs": "Result"}
CONFIG = {"repository": "o/r", "run_id": 100, "max_retries": 3, "wait_minutes": 10, "consequence_jobs": ["Result"]}
SHA = "a" * 40
LOST = "The job was not acquired by Runner of type hosted even after multiple attempts"
STEPS = [{"name": "Set up job", "status": "completed", "conclusion": "success", "number": 1}]


def note(message, level="failure"):
    return {"path": ".github", "start_line": 1, "annotation_level": level, "title": "", "message": message}


def job(id, name, conclusion="success", steps=STEPS):
    return {"id": id, "run_id": 100, "name": name, "status": "completed", "conclusion": conclusion, "steps": list(steps),
            "runner_name": "GitHub Actions 2" if steps else "", "labels": ["ubuntu-latest"]}


# The jobs of a real starved run, trimmed.
STARVED = job(1, "pipeline / Tests (macos-latest)", "cancelled", steps=[])
JOBS = [STARVED, job(2, "pipeline / Verify"), job(3, "pipeline / Tests (ubuntu-latest)"),
        job(4, "pipeline / Result", "failure"), job(5, "pipeline / Self-update", "skipped", steps=[])]
NOTES = {1: [note(LOST), note("Due to capacity constraints, jobs may queue longer.", "notice")]}


def workflow_run(**changes):
    return {"id": 100, "workflow_id": 7, "run_number": 24, "run_attempt": 1, "event": "pull_request", "status": "completed",
            "conclusion": "failure", "head_branch": "ci/x", "head_sha": SHA, "head_repository": {"full_name": "o/r"}, **changes}


def pull(sha=SHA, draft=False, repository="o/r"):
    return {"number": 57, "state": "open", "draft": draft, "head": {"sha": sha, "repo": {"full_name": repository}}}


class Api:
    """Stands in for `gh api`: routes by path and records the calls. `after` changes the world during the wait."""

    def __init__(self, run=None, jobs=JOBS, notes=NOTES, pulls=None, newer=()):
        self.run, self.jobs, self.notes = run or workflow_run(), jobs, notes
        self.pulls, self.newer = [pull()] if pulls is None else pulls, list(newer)
        self.calls, self.slept, self.after = [], [], None

    def __call__(self, method, path):
        self.calls.append((method, path))
        route = urllib.parse.urlsplit(path).path
        if method == "POST":
            return {}
        if "/check-runs/" in route:
            return self.notes.get(int(route.split("/")[-2]), [])
        if route.endswith("/jobs"):
            page = int(urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)["page"][0])
            return {"jobs": self.jobs[(page - 1) * 100 : page * 100]}
        if "/workflows/" in route:
            return {"workflow_runs": [self.run, *self.newer]}
        if route.endswith("/pulls"):
            return self.pulls
        return copy.deepcopy(self.run)

    def sleep(self, seconds):
        self.slept.append(seconds)
        if self.after:
            self.after(self)

    def reran(self):
        return [path for method, path in self.calls if method == "POST"]


def go(api, **config):
    with mock.patch.object(runner_retry, "gh_api", api):
        return runner_retry.retry({**CONFIG, **config}, sleep=api.sleep)


class RetryTests(unittest.TestCase):
    def assert_left_alone(self, api, text, level="notice", **config):
        outcome = go(api, **config)
        self.assertEqual(outcome[0], level)
        self.assertIn(text, outcome[1])
        self.assertEqual(api.reran(), [])

    def test_reruns_the_failed_jobs_after_the_wait(self):
        api = Api()
        level, message = go(api)
        self.assertEqual(level, "notice")
        self.assertIn("pipeline / Tests (macos-latest)", message)
        self.assertEqual(api.slept, [600])
        self.assertEqual(api.reran(), ["repos/o/r/actions/runs/100/rerun-failed-jobs"])

    def test_a_cancelled_run_without_a_gate_is_retried_too(self):
        api = Api(run=workflow_run(conclusion="cancelled"), jobs=[STARVED])
        go(api)
        self.assertEqual(len(api.reran()), 1)

    def test_reads_the_jobs_of_the_attempt_on_every_page(self):
        jobs = [job(n, f"Matrix {n}") for n in range(10, 110)] + [job(200, "Lint", "failure")] + [STARVED]
        self.assert_left_alone(Api(jobs=jobs), "Lint")

    def test_a_real_failure_anywhere_means_no_retry(self):
        for conclusion in ("failure", "timed_out", "cancelled", "action_required"):
            with self.subTest(conclusion=conclusion):
                api = Api(jobs=[*JOBS, job(9, "pipeline / Docs", conclusion)])
                self.assert_left_alone(api, "pipeline / Docs")
                self.assertEqual(api.slept, [])

    def test_a_manual_or_concurrency_cancel_is_never_repeated(self):
        cancelled = note("The operation was canceled.")
        for name, notes in (("no annotation", {}), ("cancel annotation", {1: [cancelled]}),
                            ("higher priority", {1: [note("Canceling since a higher priority waiting request exists")]})):
            with self.subTest(name):
                self.assert_left_alone(Api(jobs=[STARVED], notes=notes), "no job was left without a runner")

    def test_a_cancel_while_one_job_was_starved_is_not_repeated(self):
        api = Api(jobs=[*JOBS, job(9, "pipeline / Docs", "cancelled")])
        self.assert_left_alone(api, "pipeline / Docs")

    def test_a_cancelled_gate_is_not_a_consequence(self):
        api = Api(jobs=[STARVED, job(4, "pipeline / Result", "cancelled")])
        self.assert_left_alone(api, "pipeline / Result")

    def test_the_message_must_be_a_failure_annotation(self):
        api = Api(jobs=[STARVED], notes={1: [note(LOST, "notice")]})
        self.assert_left_alone(api, "no job was left without a runner")

    def test_a_job_that_ran_steps_is_not_starved(self):
        api = Api(jobs=[job(1, "pipeline / Tests", "cancelled")])
        self.assert_left_alone(api, "no job was left without a runner")

    def test_an_annotation_without_message_is_ignored(self):
        api = Api(jobs=[STARVED], notes={1: [note(None), note(LOST)]})
        go(api)
        self.assertEqual(len(api.reran()), 1)

    def test_a_neutral_job_did_not_fail(self):
        api = Api(jobs=[*JOBS, job(9, "pipeline / Scan", "neutral")])
        go(api)
        self.assertEqual(len(api.reran()), 1)

    def test_consequence_jobs_come_from_the_input(self):
        self.assert_left_alone(Api(), "pipeline / Result", consequence_jobs=["Gate"])

    def test_a_green_run_is_left_alone(self):
        api = Api(run=workflow_run(conclusion="success"), jobs=[job(2, "Verify")])
        self.assert_left_alone(api, "no job was left without a runner")

    def test_fork_runs_are_never_touched(self):
        for head in ({"full_name": "someone/r"}, None, {}, {"full_name": None}):
            with self.subTest(head=head):
                api = Api(run=workflow_run(head_repository=head))
                self.assert_left_alone(api, "fork")
                self.assertEqual(len(api.calls), 1)
        api = Api(run={key: value for key, value in workflow_run().items() if key != "head_repository"})
        self.assert_left_alone(api, "fork")

    def test_fork_found_after_the_wait_is_not_touched(self):
        api = Api()
        api.after = lambda api: api.run.update(head_repository=None)
        self.assert_left_alone(api, "fork")

    def test_only_pull_request_and_push_runs_are_touched(self):
        # GitHub names the own repository as head_repository on these, even for a fork's pull request.
        for event in ("pull_request_review", "merge_group", "issue_comment", "pull_request_target"):
            with self.subTest(event=event):
                api = Api(run=workflow_run(event=event))
                self.assert_left_alone(api, f"runs of the {event} event")
                self.assertEqual(len(api.calls), 1)

    def test_a_fork_of_the_same_owner_is_a_fork(self):
        api = Api(run=workflow_run(head_repository={"full_name": "o/r-fork"}))
        self.assert_left_alone(api, "fork")

    def test_a_pull_request_from_another_repository_does_not_count(self):
        foreign = pull(repository="o/other")
        deleted = {**pull(), "head": {"sha": SHA, "repo": None}}
        for name, listed in (("other repository", foreign), ("deleted repository", deleted)):
            with self.subTest(name):
                self.assert_left_alone(Api(pulls=[listed]), "closed, merged")

    def test_reads_the_jobs_of_the_current_attempt(self):
        api = Api(run=workflow_run(run_attempt=2))
        go(api)
        self.assertIn("repos/o/r/actions/runs/100/attempts/2/jobs?per_page=100&page=1", [path for _, path in api.calls])

    def test_max_retries_counts_the_attempts(self):
        api = Api(run=workflow_run(run_attempt=4))
        self.assert_left_alone(api, "retries ran out (3)", level="warning")
        self.assertEqual(api.slept, [])

    def test_the_last_retry_warns(self):
        api = Api(run=workflow_run(run_attempt=3))
        level, message = go(api)
        self.assertEqual(level, "warning")
        self.assertIn("last retry", message)
        self.assertEqual(len(api.reran()), 1)

    def test_stale_runs_are_left_alone_after_the_wait(self):
        newer = workflow_run(id=101, run_number=25)
        cases = {
            "already re-ran": (lambda api: api.run.update(run_attempt=2), "already re-run"),
            "running again": (lambda api: api.run.update(status="queued"), "running again"),
            "newer run": (lambda api: api.newer.append(newer), "newer run"),
            "closed or merged": (lambda api: api.pulls.clear(), "closed, merged"),
            "newer commit": (lambda api: api.pulls.__setitem__(0, pull(sha="b" * 40)), "newer commit"),
            "draft": (lambda api: api.pulls.__setitem__(0, pull(draft=True)), "draft"),
        }
        for name, (change, text) in cases.items():
            with self.subTest(name):
                api = Api()
                api.after = change
                self.assert_left_alone(api, text)
                self.assertEqual(api.slept, [600])

    def test_a_stale_run_is_not_waited_for(self):
        api = Api(pulls=[])
        self.assert_left_alone(api, "closed, merged")
        self.assertEqual(api.slept, [])

    def test_a_newer_run_of_a_forks_same_branch_name_does_not_count(self):
        api = Api(newer=[workflow_run(id=101, run_number=25, head_repository={"full_name": "someone/r"})])
        go(api)
        self.assertEqual(len(api.reran()), 1)

    def test_a_push_run_needs_no_pull_request(self):
        api = Api(run=workflow_run(event="push", head_branch="main"), pulls=[])
        go(api)
        self.assertEqual(len(api.reran()), 1)
        self.assertFalse([path for _, path in api.calls if "/pulls" in path])

    def test_queries_are_scoped_to_the_branch(self):
        api = Api()
        go(api)
        paths = [path for _, path in api.calls]
        self.assertIn("repos/o/r/actions/workflows/7/runs?branch=ci%2Fx&event=pull_request&per_page=100", paths)
        self.assertIn("repos/o/r/pulls?state=open&head=o%3Aci%2Fx&per_page=100", paths)


class MainTests(unittest.TestCase):
    ENV = {"REPOSITORY": "o/r", "RUN_ID": "100", "MAX_RETRIES": "3", "WAIT_MINUTES": "500", "CONSEQUENCE_JOBS": " Result, Gate "}

    def output(self, **patch):
        out = io.StringIO()
        with mock.patch.dict(runner_retry.os.environ, self.ENV), mock.patch.object(runner_retry, "retry", **patch), redirect_stdout(out):
            runner_retry.main()
        return out.getvalue()

    def test_reads_the_inputs_and_caps_the_wait(self):
        seen = {}
        self.output(side_effect=lambda config: seen.update(config) or ("notice", "ok"))
        self.assertEqual((seen["run_id"], seen["wait_minutes"], seen["consequence_jobs"]), (100, 60, ["Result", "Gate"]))

    def test_a_negative_wait_is_no_wait(self):
        seen = {}
        with mock.patch.dict(self.ENV, {"WAIT_MINUTES": "-5"}):
            self.output(side_effect=lambda config: seen.update(config) or ("notice", "ok"))
        self.assertEqual(seen["wait_minutes"], 0)

    def test_api_failure_is_a_warning_on_one_line(self):
        output = self.output(side_effect=runner_retry.ApiError("POST x: HTTP 403\nForbidden"))
        self.assertEqual(output, "::warning title=runner-retry::GitHub API call failed, the run was not re-run: POST x: HTTP 403%0AForbidden\n")

    def test_gh_api_failure_carries_the_message(self):
        failed = mock.Mock(returncode=1, stdout="", stderr="HTTP 403")
        with mock.patch.object(runner_retry.subprocess, "run", return_value=failed):
            with self.assertRaisesRegex(runner_retry.ApiError, "HTTP 403"):
                runner_retry.gh_api("POST", "x")


@unittest.skipIf(yaml is None, "PyYAML not installed")
class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
        self.job = self.workflow["jobs"]["retry"]
        self.action = yaml.safe_load(ACTION.read_text(encoding="utf-8"))

    def test_defaults(self):
        # PyYAML reads the bare key `on` as the boolean True.
        inputs = self.workflow[True]["workflow_call"]["inputs"]
        self.assertEqual({name: spec["default"] for name, spec in inputs.items()}, DEFAULTS)
        for name, value in DEFAULTS.items():
            self.assertEqual(self.action["inputs"][name]["default"], str(value))

    def test_each_input_reaches_its_own_name_in_the_action(self):
        passed = {name: f"${{{{ inputs.{name} }}}}" for name in DEFAULTS}
        self.assertEqual(self.job["steps"][0]["with"], {"run-id": "${{ github.event.workflow_run.id }}", **passed})

    def test_each_input_reaches_its_own_variable_in_the_script(self):
        expected = {name.upper().replace("-", "_"): f"${{{{ inputs.{name} }}}}" for name in ("run-id", *DEFAULTS)}
        expected.update(REPOSITORY="${{ github.repository }}", GH_TOKEN="${{ inputs.github-token }}")
        self.assertEqual(self.action["runs"]["steps"][0]["env"], expected)

    def test_no_runner_starts_for_a_fork_a_green_run_or_one_out_of_retries(self):
        condition = " ".join(self.job["if"].split())
        self.assertEqual(condition, "${{ github.event.workflow_run.head_repository.full_name == github.repository "
                         "&& contains(fromJSON('[\"pull_request\",\"push\"]'), github.event.workflow_run.event) "
                         "&& github.event.workflow_run.conclusion != 'success' "
                         "&& github.event.workflow_run.conclusion != 'skipped' "
                         "&& github.event.workflow_run.run_attempt <= inputs.max-retries }}")

    def test_runs_only_the_action_and_passes_only_the_run_id_of_the_event(self):
        steps = self.job["steps"]
        self.assertEqual([step["uses"] for step in steps], ["Kings-Platform/KingsActions/actions/runner-retry@v2"])
        events = [value for value in steps[0]["with"].values() if "github.event" in str(value)]
        self.assertEqual(events, ["${{ github.event.workflow_run.id }}"])

    def test_the_timeout_is_above_the_longest_wait(self):
        self.assertGreater(self.job["timeout-minutes"], runner_retry.MAX_WAIT_MINUTES)

    def test_permissions_are_minimal(self):
        self.assertEqual(self.workflow["permissions"], {})
        self.assertEqual(self.job["permissions"], {"actions": "write", "checks": "read", "pull-requests": "read"})


if __name__ == "__main__":
    unittest.main()
