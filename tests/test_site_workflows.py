import re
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


def evaluate(expression, inputs, outputs=None):
    """A GitHub expression of the kind the publish action writes; `&&` and `||` return operands, as in Python."""
    code = expression.removeprefix("${{").removesuffix("}}").strip().replace("&&", " and ").replace("||", " or ")
    code = re.sub(r"inputs\.([\w-]+)", r'inputs["\1"]', code)
    code = re.sub(r"steps\.(\w+)\.outputs\.([\w-]+)", r'outputs.get("\1.\2", "")', code)
    return eval(code, {"format": lambda text, *values: text.format(*values)}, {"inputs": inputs, "outputs": outputs or {}})


def label(step):
    """What a step is: the action it uses, with the mode of site-versions, or its name."""
    used = step.get("uses", "").removeprefix("Kings-Platform/KingsActions/actions/").split("@")[0]
    if used == "site-versions":
        return f"{used} {step['with']['mode']}"
    return used or step["name"]


class SitePublishTests(unittest.TestCase):
    def setUp(self):
        self.publish = load("site-publish")
        self.job = self.publish["jobs"]["site"]
        self.action = action("site-publish")
        self.steps = self.action["runs"]["steps"]

    def step(self, name):
        return next(s for s in self.steps if label(s) == name)

    def inputs(self, **given):
        return {**{name: spec.get("default", "") for name, spec in self.action["inputs"].items()}, **given}

    def run_steps(self, **given):
        return [label(s) for s in self.steps if "if" not in s or evaluate(s["if"], self.inputs(**given))]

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
        # `ref` publishes without a release, and the workflow always has one. Publishing by version needs
        # `contents: write`, which a called job only has when every caller grants it.
        action_only = {"ref", "versions", "pinned-versions", "wiki-date", "token"}
        self.assertEqual(set(self.action["inputs"]) - action_only, set(self.job["steps"][0]["with"]))
        passed = set(triggers(self.publish)["workflow_call"]["inputs"]) - {"released", "runs-on"}
        self.assertEqual(passed, set(self.job["steps"][0]["with"]))

    def test_the_build_is_made_from_the_release_tag_with_the_full_history(self):
        checkout = self.step("actions/checkout")
        ref = checkout["with"]["ref"]
        self.assertEqual(evaluate(ref, self.inputs(tag="v1", ref="main")), "refs/tags/v1")
        self.assertEqual(evaluate(ref, self.inputs(ref="main")), "main")
        self.assertEqual(checkout["with"]["fetch-depth"], 0)
        self.assertIs(checkout["with"]["persist-credentials"], False)

    def test_neither_a_tag_nor_a_ref_stops_before_the_checkout(self):
        guard = self.steps[0]
        self.assertEqual(guard["run"], 'test -n "$TAG$REF"')
        self.assertEqual(guard["env"], {"TAG": "${{ inputs.tag }}", "REF": "${{ inputs.ref }}"})
        self.assertFalse(self.action["inputs"]["tag"]["required"] or self.action["inputs"]["ref"]["required"])
        self.assertTrue(triggers(self.publish)["workflow_call"]["inputs"]["tag"]["required"])

    def test_without_versions_the_steps_are_the_single_site_ones(self):
        self.assertEqual(self.action["inputs"]["versions"]["default"], "")
        expected = [
            "Require a tag or a ref", "actions/checkout", "pages-check", "site-build", "actions/deploy-pages",
            "Announce the published URL",
        ]
        for given in ({"tag": "v1.0.0"}, {"ref": "main"}, {"tag": "v1.0.0", "ref": "main"}):
            with self.subTest(given=given):
                self.assertEqual(self.run_steps(**given), expected)
        build = self.step("site-build")["with"]
        self.assertIs(evaluate(build["pages-artifact"], self.inputs(tag="v1")), True)
        name = self.step("actions/deploy-pages")["with"]["artifact_name"]
        self.assertEqual(evaluate(name, self.inputs(), {"build.pages-artifact-name": "built"}), "built")

    def test_with_versions_and_a_tag_the_build_goes_to_the_release_and_the_site_is_assembled(self):
        self.assertEqual(
            self.run_steps(versions="3", tag="v1.0.0"),
            [
                "actions/checkout", "pages-check", "site-versions prepare", "site-build", "site-versions attach",
                "site-versions assemble", "Name the Pages artifact", "actions/upload-pages-artifact",
                "actions/deploy-pages", "Announce the published URL",
            ],
        )
        build = self.step("site-build")["with"]
        self.assertIs(evaluate(build["pages-artifact"], self.inputs(versions="3")), False)
        self.assertEqual(self.step("site-versions attach")["with"]["site-path"], "${{ steps.build.outputs.path }}")
        upload = self.step("actions/upload-pages-artifact")["with"]
        self.assertEqual(upload["path"], "${{ steps.assemble.outputs.path }}")
        self.assertEqual(upload["name"], "${{ steps.pages.outputs.name }}")
        self.assertIn("$GITHUB_RUN_ATTEMPT", self.step("Name the Pages artifact")["run"])
        name = self.step("actions/deploy-pages")["with"]["artifact_name"]
        self.assertEqual(evaluate(name, self.inputs(), {"pages.name": "versioned"}), "versioned")

    def test_with_versions_a_ref_is_built_for_the_release_of_the_tag(self):
        ref = self.step("actions/checkout")["with"]["ref"]
        self.assertEqual(evaluate(ref, self.inputs(versions="3", tag="v1", ref="fix")), "fix")
        self.assertEqual(evaluate(ref, self.inputs(versions="3", tag="v1")), "refs/tags/v1")
        self.assertEqual(self.step("site-versions attach")["with"]["tag"], "${{ inputs.tag }}")

    def test_without_tag_and_ref_the_versions_are_only_published_again(self):
        self.assertEqual(
            self.run_steps(versions="3"),
            [
                "pages-check", "site-versions assemble", "Name the Pages artifact", "actions/upload-pages-artifact",
                "actions/deploy-pages", "Announce the published URL",
            ],
        )

    def test_a_ref_without_a_tag_is_an_error_only_with_versions(self):
        self.assertEqual(self.run_steps(versions="3", ref="main")[0], "Require a tag for the ref")
        guard = self.step("Require a tag for the ref")
        self.assertIn("::error", guard["run"])
        self.assertTrue(guard["run"].endswith("&& exit 1"))

    def test_the_versions_inputs_reach_the_action_that_assembles(self):
        given = self.step("site-versions assemble")["with"]
        self.assertEqual(given["versions"], "${{ inputs.versions }}")
        self.assertEqual(given["pinned-versions"], "${{ inputs.pinned-versions }}")
        for mode in ("prepare", "attach", "assemble"):
            self.assertEqual(self.step(f"site-versions {mode}")["with"]["token"], "${{ inputs.token }}")
        self.assertEqual(self.action["inputs"]["token"]["default"], "${{ github.token }}")

    def test_the_check_comes_right_after_the_checkout_and_before_any_build_work(self):
        labels = [label(s) for s in self.steps]
        checkout = labels.index("actions/checkout")
        self.assertEqual(labels[checkout + 1], "pages-check")
        self.assertLess(labels.index("pages-check"), labels.index("site-build"))

    def test_the_build_uploads_nothing_else_and_waits_for_the_wiki_only_with_a_wiki(self):
        build = self.step("site-build")["with"]
        self.assertEqual(build["upload"], "false")
        self.assertIn("inputs.wiki == 'true'", build["wiki-wait"])
        self.assertIn("inputs.wiki-wait", build["wiki-wait"])
        self.assertEqual(build["wiki-date"], "${{ inputs.wiki-date }}")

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
        deploy = self.step("actions/deploy-pages")
        self.assertEqual(deploy["uses"], "actions/deploy-pages@v5")
        self.assertIn("steps.build.outputs.pages-artifact-name", deploy["with"]["artifact_name"])
        self.assertEqual(self.action["outputs"]["page-url"]["value"], "${{ steps.deployment.outputs.page_url }}")

    def test_the_published_url_is_announced_after_the_deploy_without_expanding_it_in_the_script(self):
        notice = self.steps[-1]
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

    def test_with_a_wiki_date_the_build_reads_that_wiki_and_waits_for_no_sync(self):
        steps = action("site-build")["runs"]["steps"]
        wait = next(s for s in steps if "wiki-wait@" in s.get("uses", ""))
        self.assertTrue(evaluate(wait["if"], {"wiki-wait": "true", "wiki-date": ""}))
        self.assertFalse(evaluate(wait["if"], {"wiki-wait": "true", "wiki-date": "2026-01-01"}))
        clone = next(s for s in steps if "wiki-checkout@" in s.get("uses", ""))
        self.assertEqual(clone["with"]["date"], "${{ inputs.wiki-date }}")
        passed = load("site-build")["jobs"]["site-build"]["steps"][1]["with"]
        self.assertEqual(passed["wiki-date"], "${{ inputs.wiki-date }}")

    def test_the_publish_action_calls_the_build_action(self):
        steps = action("site-publish")["runs"]["steps"]
        self.assertTrue(any(s.get("uses", "").startswith("Kings-Platform/KingsActions/actions/site-build@") for s in steps))


if __name__ == "__main__":
    unittest.main()
