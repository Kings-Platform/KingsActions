import re
import unittest

import yaml

from loader import ACTIONS, load

ec = load("evidence-check/evidence_check.py")

WORKFLOWS = ACTIONS.parent / ".github" / "workflows"
# Inputs of the action that the reusable workflow does not forward: the token has a default, the other two
# only make sense for the edited helper.
ACTION_ONLY = {"github-token", "pr-number", "wait-seconds"}


def workflow(name):
    return yaml.safe_load((WORKFLOWS / f"{name}.yml").read_text(encoding="utf-8"))


def call_inputs(name):
    return (workflow(name).get("on") or workflow(name)[True])["workflow_call"]["inputs"]


ACTION = yaml.safe_load((ACTIONS / "evidence-check" / "action.yml").read_text(encoding="utf-8"))


def step_using(name, job, action):
    return next(s for s in workflow(name)["jobs"][job]["steps"] if action in s.get("uses", ""))


class ConstantsMatchTheWorkflowsTests(unittest.TestCase):
    """The sweep reads job names and environment variables that the YAML defines."""

    def test_every_variable_the_script_reads_is_set_by_the_action(self):
        source = (ACTIONS / "evidence-check" / "evidence_check.py").read_text(encoding="utf-8")
        read = set(re.findall(r'env(?:\.get)?[\[(]"([A-Z_]+)"', source)) - {"GITHUB_REPOSITORY", "GITHUB_WORKFLOW_REF"}
        env = ACTION["runs"]["steps"][0]["env"]
        self.assertEqual(read - set(env), set())
        for name in ("RERUN_JOB", "PR_NUMBER", "WAIT_SECONDS", "RERUN_WORKFLOW"):
            self.assertIn(name, env)

    def test_the_action_env_comes_from_the_input_of_the_same_name(self):
        for name, value in ACTION["runs"]["steps"][0]["env"].items():
            if name == "GITHUB_TOKEN":
                continue
            with self.subTest(env=name):
                self.assertEqual(value, "${{ inputs.%s }}" % name.lower().replace("_", "-"))

    def test_the_reusable_workflow_forwards_every_input_of_the_action(self):
        forwarded = step_using("evidence-check", "evidence", "actions/evidence-check")["with"]
        self.assertEqual(set(forwarded) - set(ACTION["inputs"]), set())
        self.assertEqual(set(ACTION["inputs"]) - set(forwarded) - ACTION_ONLY, set())
        for name, value in forwarded.items():
            if name not in ("notion-token", "notion-sync-token"):
                self.assertEqual(value, "${{ inputs.%s }}" % name)

    def test_the_reusable_defaults_equal_the_action_defaults(self):
        for name, spec in call_inputs("evidence-check").items():
            with self.subTest(input=name):
                self.assertEqual(spec["default"] if "default" in spec else None, ACTION["inputs"][name].get("default"))

    def test_the_job_name_the_sweep_matches_is_what_a_caller_produces(self):
        # A caller job named `Evidence` that calls the reusable workflow shows as `Evidence / <its job>`,
        # and the old layout (caller job `evidence`) as `evidence / <its job>`; both must be found by `Evidence`.
        called = workflow("evidence-check")["jobs"]
        (job_id, job), = called.items()
        called_name = job.get("name", job_id)
        self.assertEqual(ec.JOB_NAME_SEPARATOR, " / ")
        for caller in ("Evidence", "evidence"):
            shown = [{"id": 1, "name": f"{caller}{ec.JOB_NAME_SEPARATOR}{called_name}"}, {"id": 2, "name": "Tests"}]
            with self.subTest(caller=caller):
                self.assertEqual(ec.find_job(shown, "Evidence")["id"], 1)

    def test_the_reusable_job_can_rerun_and_read(self):
        permissions = workflow("evidence-check")["jobs"]["evidence"]["permissions"]
        self.assertEqual(permissions, {"actions": "write", "pull-requests": "read", "contents": "read"})


class EditedHelperTests(unittest.TestCase):
    """pr-title-recheck also rechecks the evidence: its inputs must stay those of evidence-check."""

    SHARED = ("data-source-id", "rerun-workflow", "rerun-job", "section", "status-property", "approved-status",
              "pr-property", "skip-label", "require-evidence", "skip-drafts")

    def test_shared_inputs_have_the_same_name_and_default_as_evidence_check(self):
        helper, evidence = call_inputs("pr-title-recheck"), call_inputs("evidence-check")
        for name in self.SHARED:
            with self.subTest(input=name):
                self.assertIn(name, helper)
                if name != "data-source-id":  # required there, the switch of the evidence recheck here
                    self.assertEqual(helper[name].get("default"), evidence[name].get("default"))

    def test_the_evidence_step_passes_only_inputs_the_action_has(self):
        step = step_using("pr-title-recheck", "recheck-evidence", "actions/evidence-check")
        self.assertEqual(set(step["with"]) - set(ACTION["inputs"]), set())
        self.assertEqual(step["with"]["pr-number"], "${{ github.event.pull_request.number }}")
        for name in self.SHARED[1:]:
            if name != "rerun-workflow":
                self.assertEqual(step["with"][name], "${{ inputs.%s }}" % name)
        self.assertIn("inputs.workflow", step["with"]["rerun-workflow"])

    def test_the_evidence_job_follows_the_title_job_and_skips_forks_and_the_title_only_setup(self):
        job = workflow("pr-title-recheck")["jobs"]["recheck-evidence"]
        self.assertEqual(job["needs"], "recheck")
        for text in ("!cancelled()", "inputs.data-source-id != ''", "head.repo.full_name == github.repository"):
            self.assertIn(text, job["if"])
        self.assertEqual(job["permissions"], {"actions": "write", "pull-requests": "read"})

    def test_the_title_job_is_unchanged(self):
        job = workflow("pr-title-recheck")["jobs"]["recheck"]
        self.assertEqual(job["permissions"], {"actions": "write", "pull-requests": "read"})
        self.assertIn("github.event.changes.title != null", job["if"])

    def test_the_notion_token_secret_is_optional(self):
        secrets = (workflow("pr-title-recheck").get("on") or workflow("pr-title-recheck")[True])["workflow_call"]["secrets"]
        self.assertFalse(secrets["notion-token"]["required"])

    def test_the_old_callers_keep_working(self):
        # Only `workflow` is required: a caller that passes just that (as before) is still valid.
        required = [n for n, spec in call_inputs("pr-title-recheck").items() if spec.get("required")]
        self.assertEqual(required, ["workflow"])


if __name__ == "__main__":
    unittest.main()
