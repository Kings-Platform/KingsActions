import unittest
from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def load(name):
    return yaml.safe_load((WORKFLOWS / f"{name}.yml").read_text(encoding="utf-8"))


def triggers(workflow):
    # PyYAML reads the bare key `on` as the boolean True.
    return workflow.get("on") or workflow[True]


ACTIONS = WORKFLOWS.parent.parent / "actions"


def action(name):
    return yaml.safe_load((ACTIONS / name / "action.yml").read_text(encoding="utf-8"))


class SitePublishTests(unittest.TestCase):
    def setUp(self):
        self.publish = load("site-publish")
        self.job = self.publish["jobs"]["site"]
        self.action = action("site-publish")
        self.guard, *self.steps = self.action["runs"]["steps"]

    def test_the_workflow_is_one_job_that_uses_the_action(self):
        self.assertEqual(list(self.publish["jobs"]), ["site"])
        self.assertEqual([s["uses"] for s in self.job["steps"]], ["Kings-Platform/KingsActions/actions/site-publish@v2"])

    def test_nothing_runs_unless_the_release_job_released(self):
        self.assertEqual(self.job["if"], "inputs.released == 'true'")
        self.assertTrue(triggers(self.publish)["workflow_call"]["inputs"]["released"]["required"])

    def test_the_job_follows_the_runner_input(self):
        inputs = triggers(self.publish)["workflow_call"]["inputs"]
        self.assertEqual(inputs["runs-on"]["default"], "ubuntu-latest")
        self.assertEqual(self.job["runs-on"], "${{ inputs.runs-on }}")

    def test_every_input_of_the_action_is_passed_by_the_workflow(self):
        # `ref` publishes without a release, and the workflow always has one.
        self.assertEqual(set(self.action["inputs"]) - {"ref"}, set(self.job["steps"][0]["with"]))
        passed = set(triggers(self.publish)["workflow_call"]["inputs"]) - {"released", "runs-on"}
        self.assertEqual(passed, set(self.job["steps"][0]["with"]))

    def test_the_build_is_made_from_the_release_tag_with_the_full_history(self):
        checkout = self.steps[0]
        self.assertTrue(checkout["uses"].startswith("actions/checkout@"))
        self.assertEqual(
            checkout["with"]["ref"], "${{ inputs.tag != '' && format('refs/tags/{0}', inputs.tag) || inputs.ref }}"
        )
        self.assertEqual(checkout["with"]["fetch-depth"], 0)
        self.assertIs(checkout["with"]["persist-credentials"], False)

    def test_neither_a_tag_nor_a_ref_stops_before_the_checkout(self):
        self.assertEqual(self.guard["run"], 'test -n "$TAG$REF"')
        self.assertEqual(self.guard["env"], {"TAG": "${{ inputs.tag }}", "REF": "${{ inputs.ref }}"})
        self.assertFalse(self.action["inputs"]["tag"]["required"] or self.action["inputs"]["ref"]["required"])
        self.assertTrue(triggers(self.publish)["workflow_call"]["inputs"]["tag"]["required"])

    def test_the_check_comes_right_after_the_checkout_and_before_any_build_work(self):
        self.assertTrue(self.steps[1]["uses"].startswith("Kings-Platform/KingsActions/actions/pages-check@"))
        self.assertTrue(self.steps[2]["uses"].startswith("Kings-Platform/KingsActions/actions/site-build@"))

    def test_the_build_uploads_the_pages_artifact_and_waits_for_the_wiki_only_with_a_wiki(self):
        build = self.steps[2]["with"]
        self.assertEqual(build["pages-artifact"], "true")
        self.assertEqual(build["upload"], "false")
        self.assertIn("inputs.wiki == 'true'", build["wiki-wait"])
        self.assertIn("inputs.wiki-wait", build["wiki-wait"])

    def test_the_job_has_the_pages_permissions_and_the_github_pages_environment(self):
        self.assertEqual(
            self.job["permissions"],
            {"contents": "read", "pull-requests": "read", "pages": "write", "id-token": "write"},
        )
        self.assertEqual(self.job["environment"]["name"], "github-pages")
        self.assertEqual(self.job["environment"]["url"], "${{ steps.site.outputs.page-url }}")
        self.assertEqual(self.job["outputs"]["page-url"], "${{ steps.site.outputs.page-url }}")
        self.assertEqual(self.job["concurrency"]["group"], "pages-deploy")
        self.assertIs(self.job["concurrency"]["cancel-in-progress"], False)

    def test_a_repeated_build_gets_its_own_pages_artifact_and_deploy_reads_that_one(self):
        build = action("site-build")
        name = next(s for s in build["runs"]["steps"] if s.get("id") == "pages")
        self.assertIn("$GITHUB_RUN_ATTEMPT", name["run"])
        upload = next(s for s in build["runs"]["steps"] if "upload-pages-artifact" in s.get("uses", ""))
        self.assertEqual(upload["with"]["name"], "${{ steps.pages.outputs.name }}")
        deploy = self.steps[3]
        self.assertEqual(deploy["uses"], "actions/deploy-pages@v5")
        self.assertEqual(deploy["with"]["artifact_name"], "${{ steps.build.outputs.pages-artifact-name }}")
        self.assertEqual(self.action["outputs"]["page-url"]["value"], "${{ steps.deployment.outputs.page_url }}")

    def test_the_published_url_is_announced_after_the_deploy_without_expanding_it_in_the_script(self):
        notice = self.steps[4]
        self.assertEqual(notice["shell"], "bash")
        self.assertEqual(notice["run"], 'echo "::notice title=deploy / site::Published at $PAGE_URL"')
        self.assertEqual(notice["env"], {"PAGE_URL": "${{ steps.deployment.outputs.page_url }}"})

    def test_the_check_runs_on_windows_too(self):
        steps = action("pages-check")["runs"]["steps"]
        commands = {s["if"]: s["run"] for s in steps}
        self.assertIn("python3 ", commands["runner.os != 'Windows'"])
        self.assertTrue(commands["runner.os == 'Windows'"].startswith("python "))

    def test_pages_is_never_enabled_by_a_step(self):
        text = (ACTIONS / "site-publish" / "action.yml").read_text(encoding="utf-8")
        self.assertNotIn("configure-pages", text)
        self.assertNotIn("enablement", text)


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

    def test_the_publish_action_calls_the_build_action(self):
        steps = action("site-publish")["runs"]["steps"]
        self.assertTrue(any(s.get("uses", "").startswith("Kings-Platform/KingsActions/actions/site-build@") for s in steps))


if __name__ == "__main__":
    unittest.main()
