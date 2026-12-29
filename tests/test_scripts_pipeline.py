import unittest
from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def load(name):
    return yaml.safe_load((WORKFLOWS / f"{name}.yml").read_text(encoding="utf-8"))


class ScriptsPipelineTests(unittest.TestCase):
    def setUp(self):
        self.jobs = load("scripts-pipeline")["jobs"]

    def test_graph_is_verify_then_tests_then_result(self):
        self.assertEqual(list(self.jobs), ["verify", "tests", "result", "self-update"])
        self.assertEqual(self.jobs["tests"]["needs"], "verify")
        self.assertEqual(set(self.jobs["result"]["needs"]), {"verify", "tests"})

    def test_result_always_runs_and_calls_the_gate_with_needs(self):
        result = self.jobs["result"]
        self.assertIn("always()", result["if"])
        self.assertEqual(len(result["steps"]), 1)
        self.assertIn("actions/jobs-result@", result["steps"][0]["uses"])
        self.assertEqual(result["steps"][0]["with"]["needs"], "${{ toJSON(needs) }}")

    def test_every_step_after_checkout_survives_an_earlier_failure(self):
        for name in ("verify", "tests"):
            steps = self.jobs[name]["steps"]
            self.assertEqual(steps[0]["id"], "checkout")
            for step in steps[1:]:
                with self.subTest(job=name, step=step["name"]):
                    self.assertIn("!cancelled()", step["if"])
                    # The dependency review reads the API only, so it needs no checkout.
                    if step["name"] != "Dependency review":
                        self.assertIn("steps.checkout.outcome == 'success'", step["if"])

    def test_title_step_only_on_pull_requests(self):
        step = next(s for s in self.jobs["verify"]["steps"] if s["name"] == "PR title")
        self.assertIn("github.event_name == 'pull_request'", step["if"])
        self.assertIn("inputs.pr-title", step["if"])
        self.assertEqual(step["with"]["live-title"], "true")

    def test_extra_script_runs_once_per_system(self):
        verify = next(s for s in self.jobs["verify"]["steps"] if s["name"] == "Extra script")
        tests = next(s for s in self.jobs["tests"]["steps"] if s["name"] == "Extra script")
        self.assertNotIn("runner.os", verify["if"])
        self.assertIn("runner.os != 'Linux'", tests["if"])

    def test_permissions_are_minimal(self):
        workflow = load("scripts-pipeline")
        self.assertEqual(workflow["permissions"], {})
        self.assertEqual(self.jobs["verify"]["permissions"], {"contents": "read", "pull-requests": "read"})
        self.assertEqual(self.jobs["tests"]["permissions"], {"contents": "read"})
        self.assertEqual(self.jobs["result"]["permissions"], {})

    def test_same_inputs_as_scripts_ci_plus_the_new_ones(self):
        old = set(load("scripts-ci")[True]["workflow_call"]["inputs"])
        new = set(load("scripts-pipeline")[True]["workflow_call"]["inputs"])
        self.assertEqual(old - new, set())
        self.assertEqual(new - old, {"pr-title", "pr-title-pattern", "pr-title-none-keyword", "pr-title-no-version-label", "pr-title-version-branches",
                                     "audit", "audit-min-severity", "audit-config"})
        self.assertIn("private-names", load("scripts-pipeline")[True]["workflow_call"]["secrets"])


if __name__ == "__main__":
    unittest.main()
