import unittest
from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def load(name):
    return yaml.safe_load((WORKFLOWS / f"{name}.yml").read_text(encoding="utf-8"))


def triggers(workflow):
    # PyYAML reads the bare key `on` as the boolean True.
    return workflow.get("on") or workflow[True]


class SitePublishTests(unittest.TestCase):
    def setUp(self):
        self.publish = load("site-publish")
        self.jobs = self.publish["jobs"]

    def test_the_graph_is_check_build_deploy(self):
        self.assertEqual(list(self.jobs), ["check", "build", "deploy"])
        self.assertEqual(self.jobs["build"]["needs"], "check")
        self.assertEqual(self.jobs["deploy"]["needs"], "build")

    def test_nothing_runs_unless_the_release_job_released(self):
        self.assertEqual(self.jobs["check"]["if"], "inputs.released == 'true'")
        # build and deploy are skipped through `needs`, so they carry no `if` of their own.
        self.assertTrue(triggers(self.publish)["workflow_call"]["inputs"]["released"]["required"])

    def test_only_the_build_follows_the_runner_input(self):
        for name in ("site-build", "site-publish"):
            self.assertEqual(triggers(load(name))["workflow_call"]["inputs"]["runs-on"]["default"], "ubuntu-latest")
        self.assertEqual(load("site-build")["jobs"]["site-build"]["runs-on"], "${{ inputs.runs-on }}")
        self.assertEqual(self.jobs["build"]["with"]["runs-on"], "${{ inputs.runs-on }}")
        self.assertEqual({self.jobs[job]["runs-on"] for job in ("check", "deploy")}, {"ubuntu-latest"})

    def test_the_build_is_made_from_the_release_tag(self):
        self.assertEqual(self.jobs["build"]["with"]["ref"], "refs/tags/${{ inputs.tag }}")
        self.assertTrue(triggers(self.publish)["workflow_call"]["inputs"]["tag"]["required"])

    def test_the_build_uploads_the_pages_artifact_and_waits_for_the_wiki(self):
        build = self.jobs["build"]
        self.assertTrue(build["with"]["pages-artifact"])
        self.assertIs(build["with"]["upload"], False)
        self.assertIn("inputs.wiki-wait", str(build["with"]["wiki-wait"]))

    def test_deploy_has_the_pages_permissions_and_the_github_pages_environment(self):
        deploy = self.jobs["deploy"]
        self.assertEqual(deploy["permissions"], {"pages": "write", "id-token": "write"})
        self.assertEqual(deploy["environment"]["name"], "github-pages")
        self.assertEqual([s["uses"] for s in deploy["steps"]], ["actions/deploy-pages@v5"])

    def test_a_repeated_build_gets_its_own_pages_artifact_and_deploy_reads_that_one(self):
        action = yaml.safe_load((WORKFLOWS.parent.parent / "actions" / "site-build" / "action.yml").read_text(encoding="utf-8"))
        name = next(s for s in action["runs"]["steps"] if s.get("id") == "pages")
        self.assertIn("$GITHUB_RUN_ATTEMPT", name["run"])
        upload = next(s for s in action["runs"]["steps"] if "upload-pages-artifact" in s.get("uses", ""))
        self.assertEqual(upload["with"]["name"], "${{ steps.pages.outputs.name }}")
        self.assertEqual(
            self.jobs["deploy"]["steps"][0]["with"]["artifact_name"], "${{ needs.build.outputs.pages-artifact-name }}"
        )

    def test_the_check_is_read_only_and_runs_before_any_build_work(self):
        check = self.jobs["check"]
        self.assertEqual(check["permissions"], {"pages": "read"})
        self.assertTrue(check["steps"][0]["uses"].startswith("Kings-Platform/KingsActions/actions/pages-check@"))

    def test_pages_is_never_enabled_by_a_step_of_the_workflow(self):
        text = (WORKFLOWS / "site-publish.yml").read_text(encoding="utf-8")
        self.assertNotIn("configure-pages", text)
        self.assertNotIn("enablement", text.replace("never enables", ""))


class SiteBuildTests(unittest.TestCase):
    def test_the_pull_request_build_is_read_only_and_checks_out_full_history(self):
        job = load("site-build")["jobs"]["site-build"]
        self.assertEqual(job["permissions"], {"contents": "read", "pull-requests": "read"})
        checkout = job["steps"][0]
        self.assertEqual(checkout["with"]["fetch-depth"], 0)
        self.assertIs(checkout["with"]["persist-credentials"], False)

    def test_every_input_of_the_action_is_passed_by_the_workflow(self):
        action = yaml.safe_load((WORKFLOWS.parent.parent / "actions" / "site-build" / "action.yml").read_text(encoding="utf-8"))
        passed = set(load("site-build")["jobs"]["site-build"]["steps"][1]["with"])
        # `sha` and `token` keep the action's defaults; `ref` is the checkout's.
        self.assertEqual(set(action["inputs"]) - passed, {"sha", "token"})

    def test_the_publish_workflow_calls_the_build_workflow(self):
        build = load("site-publish")["jobs"]["build"]
        self.assertTrue(build["uses"].startswith("Kings-Platform/KingsActions/.github/workflows/site-build.yml@"))


if __name__ == "__main__":
    unittest.main()
