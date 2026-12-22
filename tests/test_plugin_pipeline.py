import unittest
from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def load(name):
    return yaml.safe_load((WORKFLOWS / f"{name}.yml").read_text(encoding="utf-8"))


def inputs(name):
    return load(name)[True]["workflow_call"]["inputs"]


class PluginPipelineTests(unittest.TestCase):
    def setUp(self):
        self.workflow = load("plugin-pipeline")
        self.jobs = self.workflow["jobs"]

    def test_graph_is_verify_and_python_then_eval_then_result(self):
        self.assertEqual(list(self.jobs), ["verify", "python", "eval", "result", "self-update"])
        self.assertEqual(set(self.jobs["result"]["needs"]), {"verify", "python", "eval"})

    def test_job_names(self):
        self.assertEqual(self.jobs["verify"]["name"], "Verify")
        self.assertEqual(self.jobs["eval"]["name"], "Eval (${{ matrix.plugin }})")
        self.assertEqual(self.jobs["result"]["name"], "Result")

    def test_verify_steps_in_order(self):
        names = [s["name"] for s in self.jobs["verify"]["steps"]]
        self.assertEqual(names, ["Checkout", "PR title", "Setup Node", "Install Claude Code", "Validate plugins",
                                 "Lint plugins", "Workflow audit",
                                 "Secret scan", "Dependency review", "Eval scope"])

    def test_every_step_after_checkout_survives_an_earlier_failure(self):
        steps = self.jobs["verify"]["steps"]
        self.assertEqual(steps[0]["id"], "checkout")
        for step in steps[1:]:
            with self.subTest(step=step["name"]):
                self.assertIn("!cancelled()", step["if"])
        # The dependency review and the eval scope read the API only, so they need no checkout; every other step does.
        for step in steps[1:-2]:
            with self.subTest(step=step["name"]):
                self.assertIn("steps.checkout.outcome == 'success'", step["if"])

    def test_title_step_only_on_pull_requests_and_reads_the_live_title(self):
        step = next(s for s in self.jobs["verify"]["steps"] if s["name"] == "PR title")
        self.assertIn("github.event_name == 'pull_request'", step["if"])
        self.assertIn("inputs.pr-title", step["if"])
        self.assertEqual(step["with"]["live-title"], "true")

    def test_eval_runs_only_on_the_scope_verdict(self):
        scope = self.jobs["verify"]["steps"][-1]
        self.assertEqual(scope["id"], "scope")
        self.assertIn("eval-scope", scope["uses"])
        self.assertIn("github.event_name == 'pull_request'", scope["if"])
        self.assertIn("inputs.eval", scope["if"])
        self.assertEqual(self.jobs["verify"]["outputs"], {"eval": "${{ steps.scope.outputs.run }}"})
        self.assertEqual(self.jobs["eval"]["if"], "${{ needs.verify.outputs.eval == 'true' }}")

    def test_eval_is_a_matrix_over_plugins_that_reuses_plugin_eval(self):
        job = self.jobs["eval"]
        self.assertEqual(job["strategy"]["matrix"]["plugin"], "${{ fromJSON(inputs.plugins) }}")
        self.assertFalse(job["strategy"]["fail-fast"])
        self.assertIn("workflows/plugin-eval.yml@", job["uses"])
        self.assertEqual(job["with"]["plugin"], "${{ matrix.plugin }}")
        self.assertEqual(job["with"]["max-cost-usd"], "${{ inputs.eval-max-cost-usd }}")
        self.assertEqual(set(job["secrets"]), {"anthropic-api-key", "claude-code-oauth-token"})

    def test_eval_inputs_all_reach_plugin_eval(self):
        # Every input of plugin-eval (except the plugin itself) has an eval-* counterpart here.
        passed = set(self.jobs["eval"]["with"])
        self.assertEqual(passed, set(inputs("plugin-eval")))
        for name in passed - {"plugin"}:
            self.assertIn(f"eval-{name}", inputs("plugin-pipeline"))

    def test_python_checks_are_a_python_quality_job_in_parallel_with_verify(self):
        job = self.jobs["python"]
        self.assertEqual(job["uses"], "Kings-Platform/KingsActions/.github/workflows/python-quality.yml@v2")
        self.assertNotIn("needs", job)
        self.assertEqual(job["permissions"], {"contents": "read"})
        self.assertEqual(job["with"], {"tests": "${{ inputs.python-tests }}", "lint": "${{ inputs.python-lint }}",
                                       "format": "${{ inputs.python-format }}"})
        self.assertFalse(inputs("plugin-pipeline")["python-lint"]["default"])
        self.assertFalse(inputs("plugin-pipeline")["python-format"]["default"])

    def test_eval_waits_for_python_too_so_a_broken_pr_spends_no_quota(self):
        self.assertEqual(self.jobs["eval"]["needs"], ["verify", "python"])

    def test_eval_is_off_by_default_because_it_spends_quota(self):
        self.assertFalse(inputs("plugin-pipeline")["eval"]["default"])
        self.assertEqual(inputs("plugin-pipeline")["plugins"]["default"], '["."]')

    def test_result_always_runs_and_calls_the_gate_with_needs(self):
        result = self.jobs["result"]
        self.assertIn("always()", result["if"])
        self.assertEqual(len(result["steps"]), 1)
        self.assertIn("actions/jobs-result@", result["steps"][0]["uses"])
        self.assertEqual(result["steps"][0]["with"]["needs"], "${{ toJSON(needs) }}")

    def test_only_eval_may_be_skipped_in_result(self):
        # Verify failing makes Verify red, and a cancelled Eval is not "skipped", so both end red.
        self.assertEqual(self.jobs["result"]["steps"][0]["with"]["allow-skipped"], "eval")

    def test_permissions_are_minimal(self):
        self.assertEqual(self.workflow["permissions"], {})
        self.assertEqual(self.jobs["verify"]["permissions"], {"contents": "read", "pull-requests": "read"})
        self.assertEqual(self.jobs["eval"]["permissions"], {"contents": "read"})
        self.assertEqual(self.jobs["python"]["permissions"], {"contents": "read"})
        self.assertEqual(self.jobs["result"]["permissions"], {})

    def test_never_asks_for_write_access(self):
        # The labeler needs pull-requests: write, so it stays a job of the consumer's own workflow.
        text = (WORKFLOWS / "plugin-pipeline.yml").read_text(encoding="utf-8")
        self.assertNotIn(": write", text)
        self.assertNotIn("labeler", text)

    def test_a_newer_push_cancels_only_on_pull_requests(self):
        concurrency = self.workflow["concurrency"]
        self.assertIn("github.workflow", concurrency["group"])
        self.assertEqual(concurrency["cancel-in-progress"], "${{ github.event_name == 'pull_request' }}")

    def test_same_ci_inputs_as_plugin_ci_plus_the_new_ones(self):
        old = set(inputs("plugin-ci"))
        new = set(inputs("plugin-pipeline"))
        self.assertEqual(old - new, set())
        self.assertIn("private-names", load("plugin-pipeline")[True]["workflow_call"]["secrets"])
        for name in ("pr-title", "audit", "eval", "eval-paths", "plugins"):
            self.assertIn(name, new)


class PluginReleaseCiTests(unittest.TestCase):
    def test_ci_can_be_turned_off_and_release_still_waits_for_it(self):
        workflow = load("plugin-release")
        jobs = workflow["jobs"]
        self.assertTrue(workflow[True]["workflow_call"]["inputs"]["ci"]["default"])
        self.assertEqual(jobs["ci"]["if"], "${{ inputs.ci }}")
        self.assertEqual(jobs["release"]["needs"], "ci")
        self.assertIn("!cancelled()", jobs["release"]["if"])
        self.assertIn("needs.ci.result", jobs["release"]["if"])
        self.assertNotIn("failure", jobs["release"]["if"])

    def test_a_skipped_ci_does_not_skip_the_deploy(self):
        # Without a status function GitHub adds success(), which is false when any ancestor was skipped.
        condition = load("plugin-release")["jobs"]["deploy"]["if"]
        self.assertIn("!cancelled()", condition)
        self.assertIn("needs.release.result == 'success'", condition)
        self.assertIn("needs.release.outputs.released == 'true'", condition)


if __name__ == "__main__":
    unittest.main()
