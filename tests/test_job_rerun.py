import unittest
from unittest import mock

from loader import load

job_rerun = load("job-rerun/job_rerun.py")

CONFIG = {"repository": "o/r", "workflow": "pr.yml", "job": "Docs", "sha": "a" * 40, "head_repository": "o/r", "wait_seconds": 60}


def run(id=1, status="completed", conclusion="success", created="2026-01-01T00:00:01Z"):
    return {"id": id, "status": status, "conclusion": conclusion, "created_at": created}


class Api:
    """Stands in for `gh api`: routes by path and records the calls."""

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


def go(api, config=None):
    with mock.patch.object(job_rerun, "gh_api", api):
        return job_rerun.rerun({**CONFIG, **(config or {})}, sleep=lambda s: None)


class RerunTests(unittest.TestCase):
    def test_reruns_the_job_found_by_the_last_name_part(self):
        jobs = [{"id": 5, "name": "pipeline / Tests"}, {"id": 6, "name": "pipeline / Docs"}]
        api = Api(runs=[run()], jobs=jobs)
        self.assertIn("re-ran Docs", go(api))
        self.assertEqual(api.reran(), ["repos/o/r/actions/jobs/6/rerun"])

    def test_takes_the_newest_run_and_skips_cancelled_ones(self):
        runs = [run(1, created="2026-01-01T00:00:01Z"), run(2, conclusion="cancelled", created="2026-01-01T00:00:09Z"),
                run(3, created="2026-01-01T00:00:05Z")]
        api = Api(runs=runs, jobs=[{"id": 6, "name": "Docs"}])
        self.assertIn("run 3", go(api))

    def test_asks_for_the_runs_of_the_head_commit(self):
        api = Api(runs=[])
        go(api)
        self.assertIn("head_sha=" + "a" * 40, api.calls[0][1])
        self.assertIn("workflows/pr.yml/runs", api.calls[0][1])

    def test_fork_pull_request_is_skipped_without_calls(self):
        api = Api(runs=[run()])
        self.assertIn("fork", go(api, {"head_repository": "someone/r"}))
        self.assertEqual(api.calls, [])

    def test_no_run_is_skipped(self):
        api = Api(runs=[run(conclusion="cancelled")])
        self.assertIn("no run", go(api))
        self.assertEqual(api.reran(), [])

    def test_run_without_the_job_is_skipped(self):
        api = Api(runs=[run()], jobs=[{"id": 5, "name": "pipeline / Tests"}])
        self.assertIn("no job named Docs", go(api))
        self.assertEqual(api.reran(), [])

    def test_run_in_progress_is_waited_for(self):
        api = Api(runs=[run(status="in_progress")], jobs=[{"id": 6, "name": "Docs"}],
                  run_by_id=[run(status="in_progress"), run(status="completed")])
        self.assertIn("re-ran", go(api))

    def test_run_that_never_finishes_is_left_alone(self):
        api = Api(runs=[run(status="in_progress")], run_by_id=[run(status="in_progress")] * 10)
        self.assertIn("did not finish", go(api, {"wait_seconds": 30}))
        self.assertEqual(api.reran(), [])

    def test_api_failure_raises(self):
        def api(method, path):
            raise job_rerun.ApiError("HTTP 502")

        with self.assertRaises(job_rerun.ApiError):
            go(api)

    def test_gh_api_failure_carries_the_message(self):
        failed = mock.Mock(returncode=1, stdout="", stderr="HTTP 403")
        with mock.patch.object(job_rerun.subprocess, "run", return_value=failed):
            with self.assertRaisesRegex(job_rerun.ApiError, "HTTP 403"):
                job_rerun.gh_api("POST", "x")


if __name__ == "__main__":
    unittest.main()
