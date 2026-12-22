import unittest
from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "python-quality.yml"


class PythonQualityTests(unittest.TestCase):
    def setUp(self):
        self.workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
        self.inputs = self.workflow[True]["workflow_call"]["inputs"]
        self.steps = self.workflow["jobs"]["python"]["steps"]

    def step(self, name):
        return next(s for s in self.steps if s["name"] == name)

    def test_one_job_checkout_ruff_tests(self):
        self.assertEqual(list(self.workflow["jobs"]), ["python"])
        self.assertEqual([s["name"] for s in self.steps], ["Checkout", "Ruff", "Tests"])

    def test_lint_and_format_are_opt_in_tests_on_by_folder(self):
        self.assertFalse(self.inputs["lint"]["default"])
        self.assertFalse(self.inputs["format"]["default"])
        self.assertEqual(self.inputs["tests"]["default"], "tests")

    def test_ruff_runs_only_with_lint_and_passes_format(self):
        ruff = self.step("Ruff")
        self.assertIn("inputs.lint", ruff["if"])
        self.assertEqual(ruff["uses"], "Kings-Platform/KingsActions/actions/python-ruff-lint@v2")
        self.assertEqual(ruff["with"]["format"], "${{ inputs.format }}")

    def test_tests_skip_when_the_folder_is_empty_or_unset(self):
        condition = self.step("Tests")["if"]
        self.assertIn("inputs.tests != ''", condition)
        self.assertIn("hashFiles(", condition)

    def test_a_ruff_failure_still_lets_the_tests_run(self):
        for name in ("Ruff", "Tests"):
            with self.subTest(step=name):
                self.assertIn("!cancelled()", self.step(name)["if"])
                self.assertIn("steps.checkout.outcome == 'success'", self.step(name)["if"])

    def test_read_only(self):
        self.assertEqual(self.workflow["permissions"], {})
        self.assertEqual(self.workflow["jobs"]["python"]["permissions"], {"contents": "read"})
        self.assertFalse(self.steps[0]["with"]["persist-credentials"])


if __name__ == "__main__":
    unittest.main()
