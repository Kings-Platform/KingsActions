import unittest
from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"
ACTIONS = WORKFLOWS.parent.parent / "actions"
RELEASE_TYPES = '["major", "minor", "patch"]'


def load(name):
    return yaml.safe_load((WORKFLOWS / f"{name}.yml").read_text(encoding="utf-8"))


def triggers(workflow):
    # PyYAML reads the bare key `on` as the boolean True.
    return workflow.get("on") or workflow[True]


class DeliveryGraphTests(unittest.TestCase):
    """Every delivery workflow shows the same boxes in order: ci, release, deploy.

    A static site is one more deploy box, after the others.
    """

    def test_job_names_and_order(self):
        expected = {
            "main": ["ci", "release", "deploy", "site"],
            "plugin-release": ["ci", "release", "deploy"],
            "python-module-release": ["ci", "release"],
            "python-module-dev-release": ["ci", "dev-release"],
        }
        for name, jobs in expected.items():
            with self.subTest(workflow=name):
                self.assertEqual(list(load(name)["jobs"]), jobs)

    def test_release_needs_ci_and_deploy_needs_release(self):
        for name in ("main", "plugin-release", "python-module-release"):
            jobs = load(name)["jobs"]
            with self.subTest(workflow=name):
                self.assertEqual(jobs["release"]["needs"], "ci")
                if "deploy" in jobs:
                    self.assertEqual(jobs["deploy"]["needs"], "release")
                    self.assertIn("needs.release.outputs.released == 'true'", jobs["deploy"]["if"])

    def test_the_site_waits_for_the_major_tag_and_is_skipped_without_a_release(self):
        site = load("main")["jobs"]["site"]
        self.assertEqual(site["needs"], ["release", "deploy"])
        self.assertIn("needs.release.outputs.released == 'true'", site["if"])

    def test_each_deploy_box_of_main_is_named_after_its_target(self):
        jobs = load("main")["jobs"]
        self.assertEqual(jobs["deploy"]["name"], "deploy / tag")
        self.assertEqual(jobs["site"]["name"], "deploy / site")

    def test_ci_is_read_only(self):
        # main calls pipeline.yml, whose Verify reads the PR title and labels through the API.
        expected = {"main": {"contents": "read", "pull-requests": "read"}}
        for name in ("main", "plugin-release", "python-module-release"):
            with self.subTest(workflow=name):
                self.assertEqual(load(name)["jobs"]["ci"]["permissions"], expected.get(name, {"contents": "read"}))

    def test_release_reads_the_title_first_and_guards_every_later_step(self):
        for name in ("main", "plugin-release", "python-module-release"):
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
        for name in ("main", "plugin-release", "python-module-release"):
            with self.subTest(workflow=name):
                self.assertIn("released", load(name)["jobs"]["release"]["outputs"])

    def test_reusables_expose_released(self):
        for name in ("plugin-release", "python-module-release"):
            with self.subTest(workflow=name):
                self.assertIn("released", triggers(load(name))["workflow_call"]["outputs"])

    def test_main_calls_the_pipeline_workflow(self):
        self.assertIn("workflow_call", triggers(load("pipeline")))
        self.assertEqual(load("main")["jobs"]["ci"]["uses"], "./.github/workflows/pipeline.yml")

    def test_pr_runs_the_pipeline_only_when_ready(self):
        workflow = load("pr")
        self.assertIn("ready_for_review", triggers(workflow)["pull_request"]["types"])
        job = workflow["jobs"]["pipeline"]
        self.assertEqual(job["uses"], "./.github/workflows/pipeline.yml")
        # `!= true`, not `== false`: the condition must also hold when there is no PR payload.
        self.assertEqual(job["if"], "${{ github.event.pull_request.draft != true }}")


class PreMergeGraphTests(unittest.TestCase):
    """The repo's own pre-merge workflow: one file, Verify -> Tests -> Result."""

    def test_job_names_and_order(self):
        jobs = load("pipeline")["jobs"]
        self.assertEqual([job["name"] for job in jobs.values()], ["Verify", "Tests", "Result"])
        self.assertEqual(jobs["tests"]["needs"], "verify")
        self.assertEqual(jobs["result"]["needs"], ["verify", "tests"])
        self.assertEqual(jobs["result"]["if"], "${{ always() }}")

    def test_verify_has_the_step_the_recheck_reads(self):
        steps = load("pipeline")["jobs"]["verify"]["steps"]
        title = next(step for step in steps if step.get("name") == "PR title")
        self.assertEqual(title["with"]["live-title"], "true")

    def test_own_actions_come_from_the_checkout(self):
        for name in ("pipeline", "title-recheck"):
            for job in load(name)["jobs"].values():
                for step in job["steps"]:
                    with self.subTest(workflow=name, step=step.get("name")):
                        self.assertNotIn("Kings-Platform/KingsActions", step.get("uses", ""))

    def test_title_recheck_points_at_the_pr_workflow(self):
        steps = load("title-recheck")["jobs"]["recheck"]["steps"]
        recheck = next(step for step in steps if step.get("uses") == "./actions/pr-title-recheck")
        self.assertEqual(recheck["with"]["workflow"], "pr.yml")

    def test_pipeline_and_recheck_agree_on_the_version_branches(self):
        given = {
            step["uses"].split("/")[-1]: step["with"].get("version-branches")
            for name in ("pipeline", "title-recheck")
            for job in load(name)["jobs"].values()
            for step in job["steps"]
            if "pr-title" in step.get("uses", "")
        }

        self.assertEqual(given, {"pr-title-check": "main", "pr-title-recheck": "main"})

    def test_pipelines_pass_the_version_branches_on(self):
        for name in ("scripts-pipeline", "plugin-pipeline"):
            with self.subTest(name):
                step = next(s for s in load(name)["jobs"]["verify"]["steps"] if "pr-title-check" in s.get("uses", ""))
                self.assertEqual(step["with"]["version-branches"], "${{ inputs.pr-title-version-branches }}")

    def test_no_list_means_every_pr_for_who_does_not_set_it(self):
        inputs = {"scripts-pipeline": "pr-title-version-branches", "plugin-pipeline": "pr-title-version-branches",
                  "pr-title": "version-branches", "pr-title-recheck": "version-branches"}
        for name, field in inputs.items():
            with self.subTest(name):
                self.assertEqual(triggers(load(name))["workflow_call"]["inputs"][field]["default"], "")

    def test_title_workflows_pass_the_version_branches_on(self):
        for name in ("pr-title", "pr-title-recheck"):
            with self.subTest(name):
                steps = [step for job in load(name)["jobs"].values() for step in job["steps"]]
                step = next(s for s in steps if s.get("uses", "").split("@")[0].endswith(("/pr-title-check", "/pr-title-recheck")))
                self.assertEqual(step["with"]["version-branches"], "${{ inputs.version-branches }}")
        step = load("pr-title")["jobs"]["pr-title"]["steps"][0]
        self.assertEqual(step["with"]["live-title"], "${{ inputs.version-branches != '' }}")

    def test_actions_hand_the_branches_to_their_scripts(self):
        for name, expected in (("pr-title-check", {"VERSION_BRANCHES": "${{ inputs.version-branches }}", "BASE_REF": "${{ github.base_ref }}"}),
                               ("pr-title-recheck", {"VERSION_BRANCHES": "${{ inputs.version-branches }}"})):
            with self.subTest(name):
                action = yaml.safe_load((ACTIONS / name / "action.yml").read_text(encoding="utf-8"))
                env = action["runs"]["steps"][0]["env"]
                self.assertEqual({key: env.get(key) for key in expected}, expected)
                self.assertEqual(action["inputs"]["version-branches"]["default"], "")

    def test_a_branch_change_starts_the_recheck_and_a_description_edit_does_not_cancel_it(self):
        changed = "github.event.action != 'edited' || github.event.changes.title != null || github.event.changes.base != null"
        for name in ("title-recheck", "pr-title-recheck"):
            with self.subTest(name):
                workflow = load(name)
                self.assertIn(changed, workflow["jobs"]["recheck"]["if"])
                self.assertEqual(workflow["concurrency"]["cancel-in-progress"], "${{ " + changed + " }}")


if __name__ == "__main__":
    unittest.main()
