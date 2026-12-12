import unittest
from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"
RELEASE_TYPES = '["major", "minor", "patch"]'


def load(name):
    return yaml.safe_load((WORKFLOWS / f"{name}.yml").read_text(encoding="utf-8"))


def triggers(workflow):
    # PyYAML reads the bare key `on` as the boolean True.
    return workflow.get("on") or workflow[True]


class DeliveryGraphTests(unittest.TestCase):
    """Every delivery workflow shows the same boxes in order: ci, release, deploy."""

    def test_job_names_and_order(self):
        expected = {
            "main": ["ci", "release", "deploy"],
            "plugin-release": ["ci", "release", "deploy"],
            "python-module-release": ["ci", "release"],
            "assets-release": ["ci", "release"],
        }
        for name, jobs in expected.items():
            with self.subTest(workflow=name):
                self.assertEqual(list(load(name)["jobs"]), jobs)

    def test_release_needs_ci_and_deploy_needs_release(self):
        for name in ("main", "plugin-release", "python-module-release", "assets-release"):
            jobs = load(name)["jobs"]
            with self.subTest(workflow=name):
                self.assertEqual(jobs["release"]["needs"], "ci")
                if "deploy" in jobs:
                    self.assertEqual(jobs["deploy"]["needs"], "release")
                    self.assertEqual(jobs["deploy"]["if"], "needs.release.outputs.released == 'true'")

    def test_ci_is_read_only(self):
        for name in ("main", "plugin-release", "python-module-release", "assets-release"):
            with self.subTest(workflow=name):
                self.assertEqual(load(name)["jobs"]["ci"]["permissions"], {"contents": "read"})

    def test_release_reads_the_title_first_and_guards_every_later_step(self):
        for name in ("main", "plugin-release", "python-module-release", "assets-release"):
            steps = load(name)["jobs"]["release"]["steps"]
            with self.subTest(workflow=name):
                titles = [s for s in steps if "pr-title-check" in s.get("uses", "")]
                self.assertEqual(len(titles), 1)
                # main.yml needs a checkout before its local action; no other step may precede.
                first = steps[0] if name != "main" else steps[1]
                self.assertIs(first, titles[0])
                self.assertEqual(titles[0]["with"]["required"], "false")
                for step in steps[steps.index(titles[0]) + 1:]:
                    self.assertIn("if", step, f"unguarded step: {step.get('name') or step.get('uses')}")

    def test_release_outputs_released(self):
        for name in ("main", "plugin-release", "python-module-release", "assets-release"):
            with self.subTest(workflow=name):
                self.assertIn("released", load(name)["jobs"]["release"]["outputs"])

    def test_reusables_expose_released(self):
        for name in ("plugin-release", "python-module-release", "assets-release"):
            with self.subTest(workflow=name):
                self.assertIn("released", triggers(load(name))["workflow_call"]["outputs"])

    def test_validate_is_callable_by_main(self):
        self.assertIn("workflow_call", triggers(load("validate")))


if __name__ == "__main__":
    unittest.main()
