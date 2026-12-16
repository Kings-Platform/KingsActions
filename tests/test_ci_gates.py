import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from loader import load as load_action

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"
notes_script = load_action("dev-release-notes/dev_release_notes.py")

ci_inputs_script = load_action("app-ci-inputs/app_ci_inputs.py")

STATUS_FUNCTION = re.compile(r"\b(cancelled|always|failure|success)\(\)")


def load(name):
    return yaml.safe_load((WORKFLOWS / f"{name}.yml").read_text(encoding="utf-8"))


def declared_inputs(name):
    workflow = load(name)
    return (workflow.get("on") or workflow[True])["workflow_call"]["inputs"]


def as_list(value):
    return [] if value is None else [value] if isinstance(value, str) else list(value)


def starts_with(text, prefix):
    return str(text).lower().startswith(str(prefix).lower())


def evaluate(expression, inputs, needs, cancelled, github=None):
    """Evaluates the small subset of the expression language the job conditions use."""
    body = re.sub(r"^\s*\$\{\{\s*|\s*\}\}\s*$", "", str(expression))
    body = re.sub(r"\bcancelled\(\)", "cancelled", body)
    body = body.replace("&&", " and ").replace("||", " or ")
    body = re.sub(r"!(?!=)", " not ", body)
    body = re.sub(r"\bstartsWith\(", "starts_with(", body)
    body = re.sub(r"\bgithub\.(\w+)", r'github["\1"]', body)
    body = re.sub(r"\binputs\.([\w-]+)", r'inputs["\1"]', body)
    body = re.sub(r"\bneeds\.([\w-]+)\.result", r'needs["\1"]["result"]', body)
    body = re.sub(r"\bneeds\.([\w-]+)\.outputs\.(\w+)", r'needs["\1"]["outputs"]["\2"]', body)
    return bool(eval(body, {"__builtins__": {}}, {"inputs": inputs, "needs": needs, "cancelled": cancelled, "github": github or {}, "starts_with": starts_with}))


def run_graph(name, *, inputs=None, outcomes=None, outputs=None, cancelled=False):
    """Runs a workflow's jobs in file order and returns each job's result.

    A job without a status function in its `if` runs only when every ancestor succeeded (GitHub's
    implicit success()). A job that runs succeeds, unless `outcomes` says otherwise (a called ci).
    """
    workflow = load(name)
    jobs = workflow["jobs"]
    values = {key: spec.get("default") for key, spec in declared_inputs(name).items()}
    values.update(inputs or {})
    results = {}

    def ancestors(job_id):
        found = set()
        for need in as_list(jobs[job_id].get("needs")):
            found |= {need} | ancestors(need)
        return found

    for job_id, job in jobs.items():
        direct = as_list(job.get("needs"))
        needs = {n: {"result": results[n], "outputs": (outputs or {}).get(n, {})} for n in direct}
        condition = job.get("if", True)
        explicit = isinstance(condition, str) and STATUS_FUNCTION.search(condition)
        if not explicit and any(results[a] != "success" for a in ancestors(job_id)):
            results[job_id] = "skipped"
            continue
        if cancelled and not explicit:
            results[job_id] = "skipped"
            continue
        if isinstance(condition, str) and not evaluate(condition, values, needs, cancelled):
            results[job_id] = "skipped"
            continue
        results[job_id] = (outcomes or {}).get(job_id, "success")
    return results


class GraphTests(unittest.TestCase):
    def test_job_order(self):
        expected = {
            "python-module-dev-release": ["ci", "dev-release"],
            "app-dev-release": ["dev-version", "ci", "app-build", "installer-test", "release-publish"],
            "app-distribution": ["validation", "app-distribution", "release-publish"],
        }
        for name, jobs in expected.items():
            with self.subTest(workflow=name):
                self.assertEqual(list(load(name)["jobs"]), jobs)

    def test_needs(self):
        self.assertEqual(load("python-module-dev-release")["jobs"]["dev-release"]["needs"], "ci")
        dev = load("app-dev-release")["jobs"]
        self.assertEqual(dev["ci"]["needs"], "dev-version")
        self.assertEqual(dev["app-build"]["needs"], ["dev-version", "ci"])
        self.assertEqual(dev["installer-test"]["needs"], ["dev-version", "app-build"])
        self.assertEqual(dev["release-publish"]["needs"], ["dev-version", "app-build", "installer-test"])
        dist = load("app-distribution")["jobs"]
        self.assertEqual(dist["app-distribution"]["needs"], "validation")
        self.assertEqual(dist["release-publish"]["needs"], ["validation", "app-distribution"])

    def test_ci_calls_the_right_reusable_workflow_read_only(self):
        expected = {
            "python-module-dev-release": "python-module-ci",
            "app-dev-release": "pyqt-app-ci",
        }
        for name, target in expected.items():
            ci = load(name)["jobs"]["ci"]
            with self.subTest(workflow=name):
                self.assertEqual(ci["uses"], f"Kings-Platform/KingsActions/.github/workflows/{target}.yml@v2")
                self.assertEqual(ci["permissions"], {"contents": "read"})

    def test_app_distribution_runs_the_ci_steps_and_only_the_publish_job_writes(self):
        jobs = load("app-distribution")["jobs"]
        ci = [step for step in jobs["app-distribution"]["steps"] if step.get("uses", "").endswith("/actions/pyqt-app-ci@v2")]
        self.assertEqual(len(ci), 1)
        self.assertEqual(ci[0]["if"], "inputs.ci")
        self.assertEqual(ci[0]["with"], {key: f"${{{{ inputs.{key} }}}}" for key in declared_inputs("pyqt-app-ci") if key not in ("runs-on", "timeout")})
        writers = [job for job, spec in jobs.items() if spec["permissions"].get("contents") == "write"]
        self.assertEqual(writers, ["release-publish"])

    def test_every_job_after_ci_has_a_status_function(self):
        # Without one, a skipped ci (or a skipped ancestor) skips the job too.
        for name in ("python-module-dev-release", "app-dev-release"):
            jobs = load(name)["jobs"]
            after = list(jobs)[list(jobs).index("ci") + 1:]
            for job_id in after:
                with self.subTest(workflow=name, job=job_id):
                    self.assertRegex(str(jobs[job_id].get("if", "")), r"!cancelled\(\)")

    def test_app_ci_runs_on_the_runner_the_caller_pins(self):
        self.assertEqual(load("app-dev-release")["jobs"]["ci"]["with"]["runs-on"], "${{ inputs.runs-on }}")
        self.assertIn("inputs.runs-on", load("app-distribution")["jobs"]["app-distribution"]["runs-on"])


class InputTests(unittest.TestCase):
    def test_skip_ci_exists_only_where_it_is_allowed(self):
        for name in ("python-module-dev-release", "app-dev-release", "app-snapshot"):
            with self.subTest(workflow=name):
                spec = declared_inputs(name)["skip-ci"]
                self.assertEqual((spec["type"], spec["default"]), ("boolean", False))
        self.assertNotIn("skip-ci", declared_inputs("app-distribution"))

    def test_app_ci_is_opt_in(self):
        for name in ("app-dev-release", "app-snapshot", "app-distribution"):
            with self.subTest(workflow=name):
                spec = declared_inputs(name)["ci"]
                self.assertEqual((spec["type"], spec["default"]), ("boolean", False))

    def test_app_ci_inputs_keep_the_names_and_defaults_of_pyqt_app_ci(self):
        source = declared_inputs("pyqt-app-ci")
        for name in ("app-dev-release", "app-snapshot", "app-distribution"):
            exposed = declared_inputs(name)
            for key, spec in source.items():
                with self.subTest(workflow=name, input=key):
                    self.assertEqual(exposed[key]["type"], spec["type"])
                    # The two required inputs become optional: only a caller that turns ci on needs them.
                    if not spec.get("required"):
                        self.assertEqual(exposed[key]["default"], spec["default"])

    def test_ci_job_forwards_each_input_unchanged(self):
        source = declared_inputs("pyqt-app-ci")
        forwarded = load("app-dev-release")["jobs"]["ci"]["with"]
        self.assertEqual(forwarded, {key: f"${{{{ inputs.{key} }}}}" for key in source})

    def test_python_module_ci_job_forwards_the_module_inputs(self):
        forwarded = load("python-module-dev-release")["jobs"]["ci"]["with"]
        self.assertEqual(forwarded, {key: f"${{{{ inputs.{key} }}}}" for key in declared_inputs("python-module-ci")})

    def test_app_snapshot_forwards_every_input_of_app_dev_release(self):
        inputs = declared_inputs("app-dev-release")
        self.assertEqual(set(declared_inputs("app-snapshot")), set(inputs))
        forwarded = load("app-snapshot")["jobs"]["dev-release"]["with"]
        self.assertEqual(forwarded, {key: f"${{{{ inputs.{key} }}}}" for key in inputs})

    def test_app_ci_inputs_are_checked_before_any_build(self):
        for name, first in (("app-dev-release", "dev-version"), ("app-distribution", "validation")):
            steps = load(name)["jobs"][first]["steps"]
            with self.subTest(workflow=name):
                self.assertTrue(any("actions/app-ci-inputs@" in step.get("uses", "") for step in steps))


class ModuleDevReleaseScenarios(unittest.TestCase):
    def run_module(self, skip_ci, ci_outcome, cancelled=False):
        return run_graph(
            "python-module-dev-release",
            inputs={"skip-ci": skip_ci},
            outcomes={"ci": ci_outcome},
            cancelled=cancelled,
        )

    def test_green_ci_releases(self):
        self.assertEqual(self.run_module(False, "success"), {"ci": "success", "dev-release": "success"})

    def test_failed_or_cancelled_ci_never_releases(self):
        for outcome in ("failure", "cancelled"):
            with self.subTest(outcome=outcome):
                self.assertEqual(self.run_module(False, outcome)["dev-release"], "skipped")

    def test_skip_ci_skips_the_ci_and_releases_anyway(self):
        results = self.run_module(True, "failure")
        self.assertEqual(results, {"ci": "skipped", "dev-release": "success"})

    def test_a_cancelled_run_never_releases(self):
        for skip_ci in (False, True):
            with self.subTest(skip_ci=skip_ci):
                self.assertEqual(self.run_module(skip_ci, "cancelled", cancelled=True)["dev-release"], "skipped")


class AppDevReleaseScenarios(unittest.TestCase):
    def run_app(self, ci, skip_ci, ci_outcome="success", cancelled=False):
        return run_graph(
            "app-dev-release",
            inputs={"ci": ci, "skip-ci": skip_ci},
            outcomes={"ci": ci_outcome},
            cancelled=cancelled,
        )

    def published(self, results):
        return results["release-publish"] == "success"

    def test_without_ci_nothing_changes(self):
        # A caller that does not opt in builds and publishes as before, whatever skip-ci says.
        for skip_ci in (False, True):
            with self.subTest(skip_ci=skip_ci):
                results = self.run_app(False, skip_ci)
                self.assertEqual(results["ci"], "skipped")
                self.assertTrue(self.published(results))

    def test_green_ci_builds_and_publishes(self):
        results = self.run_app(True, False)
        self.assertEqual(results["ci"], "success")
        self.assertTrue(self.published(results))

    def test_failed_or_cancelled_ci_never_builds(self):
        for outcome in ("failure", "cancelled"):
            with self.subTest(outcome=outcome):
                results = self.run_app(True, False, outcome)
                self.assertEqual((results["app-build"], results["release-publish"]), ("skipped", "skipped"))

    def test_skip_ci_builds_and_publishes_anyway(self):
        results = self.run_app(True, True, "failure")
        self.assertEqual(results["ci"], "skipped")
        self.assertTrue(self.published(results))

    def test_a_cancelled_run_never_publishes(self):
        self.assertFalse(self.published(self.run_app(True, True, "cancelled", cancelled=True)))


class AppDistributionScenarios(unittest.TestCase):
    def run_dist(self, ci, changed, build_outcome="success", cancelled=False):
        return run_graph(
            "app-distribution",
            inputs={"ci": ci},
            outcomes={"app-distribution": build_outcome},
            outputs={"validation": {"changed": changed}},
            cancelled=cancelled,
        )

    def test_unchanged_version_spends_nothing_and_publishes_nothing(self):
        for ci in (False, True):
            with self.subTest(ci=ci):
                results = self.run_dist(ci, "false")
                self.assertEqual((results["app-distribution"], results["release-publish"]), ("skipped", "skipped"))

    def test_changed_version_publishes_with_or_without_ci(self):
        for ci in (False, True):
            with self.subTest(ci=ci):
                self.assertEqual(self.run_dist(ci, "true")["release-publish"], "success")

    def test_a_failed_or_cancelled_job_never_publishes(self):
        # A red CI, build, installer or installer test all end the one job.
        for outcome in ("failure", "cancelled"):
            with self.subTest(outcome=outcome):
                self.assertEqual(self.run_dist(True, "true", outcome)["release-publish"], "skipped")

    def test_a_cancelled_run_never_publishes(self):
        self.assertEqual(self.run_dist(True, "true", cancelled=True)["release-publish"], "skipped")


class InstallerTestScenarios(unittest.TestCase):
    """The installer test sits between the build and the publish: nothing is published without it."""

    def dev(self, *, installer=True, skip_test=False, ci=False, skip_ci=False, outcomes=None, cancelled=False):
        return run_graph(
            "app-dev-release",
            inputs={"installer": installer, "skip-installer-test": skip_test, "ci": ci, "skip-ci": skip_ci},
            outcomes=outcomes,
            cancelled=cancelled,
        )

    def dist(self, *, installer=True, ci=False, changed="true", outcomes=None, cancelled=False):
        return run_graph(
            "app-distribution",
            inputs={"installer": installer, "ci": ci},
            outcomes=outcomes,
            outputs={"validation": {"changed": changed}},
            cancelled=cancelled,
        )

    def test_without_an_installer_the_test_is_skipped_and_publishing_goes_on(self):
        results = self.dev(installer=False)
        self.assertEqual((results["installer-test"], results["release-publish"]), ("skipped", "success"))
        self.assertEqual(self.dist(installer=False)["release-publish"], "success")

    def test_with_an_installer_the_test_runs_and_a_green_one_publishes(self):
        results = self.dev()
        self.assertEqual((results["installer-test"], results["release-publish"]), ("success", "success"))
        self.assertEqual(self.dist()["release-publish"], "success")

    def test_a_failed_or_cancelled_test_never_publishes(self):
        for outcome in ("failure", "cancelled"):
            with self.subTest(outcome=outcome):
                self.assertEqual(self.dev(outcomes={"installer-test": outcome})["release-publish"], "skipped")
                self.assertEqual(self.dist(outcomes={"app-distribution": outcome})["release-publish"], "skipped")

    def test_a_skipped_ci_does_not_skip_the_test(self):
        # ci is skipped when it is off or on a dev version's skip-ci: the test must still run.
        self.assertEqual(self.dev(ci=True, skip_ci=True)["installer-test"], "success")
        self.assertEqual(self.dev(ci=False)["installer-test"], "success")

    def test_skip_ci_does_not_skip_the_test_and_a_failing_test_still_blocks(self):
        results = self.dev(ci=True, skip_ci=True, outcomes={"installer-test": "failure"})
        self.assertEqual((results["ci"], results["release-publish"]), ("skipped", "skipped"))

    def test_only_skip_installer_test_skips_it_and_a_dev_build_publishes(self):
        results = self.dev(skip_test=True, outcomes={"installer-test": "failure"})
        self.assertEqual((results["installer-test"], results["release-publish"]), ("skipped", "success"))

    def test_a_failed_ci_never_reaches_the_test(self):
        results = self.dev(ci=True, outcomes={"ci": "failure"})
        self.assertEqual((results["installer-test"], results["release-publish"]), ("skipped", "skipped"))
        self.assertEqual(self.dist(ci=True, outcomes={"app-distribution": "failure"})["release-publish"], "skipped")

    def test_a_failed_build_never_reaches_the_test(self):
        results = self.dev(outcomes={"app-build": "failure"})
        self.assertEqual((results["installer-test"], results["release-publish"]), ("skipped", "skipped"))
        self.assertEqual(self.dist(outcomes={"app-distribution": "failure"})["release-publish"], "skipped")

    def test_an_unchanged_version_spends_no_test(self):
        results = self.dist(changed="false")
        self.assertEqual((results["app-distribution"], results["release-publish"]), ("skipped", "skipped"))

    def test_a_cancelled_run_never_publishes(self):
        self.assertEqual(self.dev(cancelled=True)["release-publish"], "skipped")
        self.assertEqual(self.dist(cancelled=True)["release-publish"], "skipped")

    def test_the_official_workflow_has_no_way_to_skip_the_test(self):
        self.assertNotIn("skip-installer-test", declared_inputs("app-distribution"))

    def test_the_outputs_come_only_from_the_publish_job_and_only_when_it_created_the_release(self):
        # A skipped release-publish (unchanged version, red CI, failed or skipped installer test) exposes
        # empty outputs; a reused release gives created 'false', so released is never 'true' there.
        workflow = load("app-distribution")
        exposed = (workflow.get("on") or workflow[True])["workflow_call"]["outputs"]
        self.assertEqual(exposed["released"]["value"], "${{ jobs.release-publish.outputs.released }}")
        self.assertEqual(exposed["tag"]["value"], "${{ jobs.release-publish.outputs.tag }}")
        job = workflow["jobs"]["release-publish"]
        self.assertEqual(job["outputs"]["released"], "${{ steps.publish.outputs.created }}")
        self.assertTrue(job["outputs"]["tag"].startswith("${{ steps.publish.outputs.created == 'true' && format('{0}{1}', inputs.tag-prefix, "))
        publish = [step for step in job["steps"] if step.get("id") == "publish"]
        self.assertEqual(len(publish), 1)
        self.assertTrue(publish[0]["uses"].endswith("/actions/git/release-publish@v2"))

    def test_the_distribution_job_tests_the_installer_it_uploads(self):
        steps = load("app-distribution")["jobs"]["app-distribution"]["steps"]
        names = [step.get("name") or step.get("uses") for step in steps]
        self.assertLess(names.index("installer-test"), names.index("actions/upload-artifact@v7"))
        test = steps[names.index("installer-test")]
        self.assertEqual(test["with"]["setup-path"], "${{ steps.installer.outputs.installer-path }}")
        self.assertFalse(any("download-artifact" in step.get("uses", "") for step in steps))

    def test_the_test_downloads_the_artifact_the_publish_job_downloads(self):
        for name in ("app-dev-release",):
            jobs = load(name)["jobs"]
            downloads = {
                job: [step["with"]["name"] for step in jobs[job]["steps"] if "download-artifact" in step.get("uses", "")]
                for job in ("installer-test", "release-publish")
            }
            with self.subTest(workflow=name):
                self.assertEqual(downloads["installer-test"], ["exe"])
                self.assertEqual(downloads["release-publish"], ["exe"])
                self.assertEqual(jobs["installer-test"]["permissions"], {"contents": "read"})

    def test_the_test_gets_the_values_the_installer_was_built_with(self):
        for name, job, build, version, app in (
            ("app-dev-release", "installer-test", "app-build", "dev-version.outputs.tag", "needs.app-build.outputs.app-name"),
            ("app-distribution", "app-distribution", "build", "validation.outputs.version", "steps.build.outputs.app-name"),
        ):
            steps = {step.get("name"): step for step in load(name)["jobs"][job]["steps"]}
            with self.subTest(workflow=name):
                with_ = steps["installer-test"]["with"]
                self.assertEqual(with_["version"], f"${{{{ needs.{version} }}}}")
                self.assertEqual(with_["app-name"], f"${{{{ {app} }}}}")
                self.assertEqual(with_["app-id"], "${{ inputs.app-id }}")
                self.assertEqual(with_["previous-setup"], "${{ steps.previous.outputs.setup-path }}")


class InstallerInputTests(unittest.TestCase):
    NAMES = (
        "installer-test-update",
        "installer-test-seconds",
        "installer-test-window-title",
        "installer-test-allow-dialog",
        "installer-test-error-title",
        "installer-test-user-data-dir",
        "installer-test-app-log",
    )

    def test_the_test_is_on_by_default_and_configured_the_same_everywhere(self):
        for name in ("app-distribution", "app-dev-release", "app-snapshot", "installer-check"):
            exposed = declared_inputs(name)
            for key in self.NAMES:
                with self.subTest(workflow=name, input=key):
                    self.assertEqual(exposed[key]["default"], declared_inputs("app-distribution")[key]["default"])
                    self.assertEqual(exposed[key]["type"], declared_inputs("app-distribution")[key]["type"])
        self.assertIs(declared_inputs("app-distribution")["installer-test-update"]["default"], True)

    def test_skip_installer_test_exists_only_on_dev_versions_and_is_off_by_default(self):
        for name in ("app-dev-release", "app-snapshot"):
            spec = declared_inputs(name)["skip-installer-test"]
            self.assertEqual((spec["type"], spec["default"]), ("boolean", False))
        self.assertNotIn("skip-installer-test", declared_inputs("installer-check"))

    def test_both_dev_workflows_warn_in_the_notes_when_the_test_was_skipped(self):
        steps = {step.get("name"): step for step in load("app-dev-release")["jobs"]["release-publish"]["steps"]}
        # With no installer there was no test to skip, so no warning.
        self.assertEqual(steps["dev-release-notes"]["with"]["installer-test-skipped"], "${{ inputs.installer && inputs.skip-installer-test }}")


class InstallerCheckTests(unittest.TestCase):
    def test_builds_and_tests_without_publishing_or_secrets(self):
        workflow = load("installer-check")
        self.assertEqual(list(workflow["jobs"]), ["installer-check"])
        self.assertNotIn("secrets", (workflow.get("on") or workflow[True])["workflow_call"])
        job = workflow["jobs"]["installer-check"]
        self.assertEqual(job["permissions"], {"contents": "read"})
        uses = [step["uses"].split("@")[0].rsplit("/", 1)[-1] for step in job["steps"] if "uses" in step]
        self.assertEqual(uses, ["checkout", "app-build", "inno-setup", "installer-previous", "installer-test", "upload-artifact"])
        text = (WORKFLOWS / "installer-check.yml").read_text(encoding="utf-8")
        for forbidden in ("release-publish", "release-manifest", "bot-token", "secrets."):
            self.assertNotIn(forbidden, text)

    def test_tests_the_installer_it_just_built_with_the_version_it_carries(self):
        steps = {step.get("name"): step for step in load("installer-check")["jobs"]["installer-check"]["steps"]}
        self.assertEqual(steps["inno-setup"]["with"]["version"], "${{ inputs.version }}")
        self.assertEqual(steps["installer-test"]["with"]["version"], "${{ inputs.version }}")
        self.assertEqual(steps["installer-test"]["with"]["setup-path"], "${{ steps.installer.outputs.installer-path }}")
        self.assertEqual(steps["app-build"]["with"]["mode"], "standalone")

    def test_build_inputs_match_the_release_workflows(self):
        release = declared_inputs("app-distribution")
        for key, spec in declared_inputs("installer-check").items():
            if key in ("app-id", "version", "timeout", "installer-artifact") or key.startswith("installer-test"):
                continue
            with self.subTest(input=key):
                self.assertEqual((spec["type"], spec["default"]), (release[key]["type"], release[key]["default"]))


class InstallerCheckArtifactTests(unittest.TestCase):
    def test_keeps_the_tested_installer_only_when_asked_and_after_the_test(self):
        job = load("installer-check")["jobs"]["installer-check"]
        spec = declared_inputs("installer-check")["installer-artifact"]
        self.assertEqual((spec["type"], spec["default"], spec["required"]), ("string", "", False))
        names = [step.get("name") for step in job["steps"]]
        self.assertLess(names.index("installer-test"), names.index("installer-artifact"))
        step = job["steps"][names.index("installer-artifact")]
        self.assertEqual(step["if"], "inputs.installer-artifact != ''")
        self.assertEqual(step["with"]["name"], "${{ inputs.installer-artifact }}")
        self.assertEqual(step["with"]["path"], "${{ steps.installer.outputs.installer-path }}")

    def test_exposes_the_name_and_sha256_of_the_installer(self):
        workflow = load("installer-check")
        outputs = (workflow.get("on") or workflow[True])["workflow_call"]["outputs"]
        job = workflow["jobs"]["installer-check"]
        for key in ("installer-sha256", "installer-name"):
            with self.subTest(output=key):
                self.assertEqual(outputs[key]["value"], f"${{{{ jobs.installer-check.outputs.{key} }}}}")
                self.assertEqual(job["outputs"][key], f"${{{{ steps.installer.outputs.{key} }}}}")


class PullRequestResultTests(unittest.TestCase):
    """How a consumer's pull request pipeline treats the installer job on and off release branches."""

    readme = (WORKFLOWS.parent.parent / "README.md").read_text(encoding="utf-8")
    condition = re.search(r"^\s+if: (\$\{\{ startsWith\(github\.head_ref.*?\}\})\s*$", readme, re.M).group(1)
    jobs_result = load_action("jobs-result/jobs_result.py")

    def on(self, head, base):
        return evaluate(self.condition, {}, {}, False, {"head_ref": head, "base_ref": base})

    def test_the_condition_in_the_readme_selects_release_branches_into_main(self):
        self.assertTrue(self.on("release/1.2.0", "main"))
        self.assertFalse(self.on("feat/x", "main"))
        self.assertFalse(self.on("release/1.2.0", "develop"))
        self.assertFalse(self.on("hotfix/release/x", "main"))

    def test_a_skipped_installer_job_is_fine_but_a_failed_one_is_not(self):
        def ok(results):
            needs = {job: {"result": result} for job, result in results.items()}
            return all(row[2] for row in self.jobs_result.evaluate(needs, {"installer"}))

        self.assertTrue(ok({"verify": "success", "tests": "success", "installer": "skipped"}))
        self.assertTrue(ok({"verify": "success", "tests": "success", "installer": "success"}))
        self.assertFalse(ok({"verify": "success", "tests": "success", "installer": "failure"}))
        self.assertFalse(ok({"verify": "success", "tests": "success", "installer": "cancelled"}))

    def test_a_skipped_installer_cannot_hide_a_failure_upstream(self):
        # Verify failing skips the installer (its ancestor failed): Result still goes red through Verify.
        needs = {"verify": {"result": "failure"}, "tests": {"result": "skipped"}, "installer": {"result": "skipped"}}
        self.assertFalse(all(row[2] for row in self.jobs_result.evaluate(needs, {"installer"})))


class EvaluatorTests(unittest.TestCase):
    """The simulation is only as good as the evaluator: pin it on the shapes the workflows use."""

    def test_status_function_and_comparison(self):
        needs = {"ci": {"result": "skipped", "outputs": {}}}
        self.assertTrue(evaluate("${{ !cancelled() && (inputs.a || needs.ci.result == 'success') }}", {"a": True}, needs, False))
        self.assertFalse(evaluate("${{ !cancelled() && (inputs.a || needs.ci.result == 'success') }}", {"a": False}, needs, False))
        self.assertFalse(evaluate("${{ !cancelled() }}", {}, needs, True))

    def test_not_equal_is_not_negation(self):
        self.assertTrue(evaluate("${{ inputs.x != 'a' }}", {"x": "b"}, {}, False))


class ReleaseNotesTests(unittest.TestCase):
    base = {"title": "Dev build, not a release.", "actor": "octocat", "branch": "feat/x", "commit": "abc123", "run_url": "https://x/runs/1"}

    def test_normal_notes_have_no_warning(self):
        notes = notes_script.build_notes(ci_skipped=False, **self.base)
        self.assertNotIn("Warning", notes)
        self.assertTrue(notes.startswith("Dev build, not a release."))
        self.assertIn("- Branch: `feat/x`", notes)
        self.assertIn("- Commit: `abc123`", notes)
        self.assertIn("- Run: https://x/runs/1", notes)

    def test_skipped_ci_opens_with_a_warning_naming_who_started_the_run(self):
        notes = notes_script.build_notes(ci_skipped=True, **self.base)
        first = notes.splitlines()[0]
        self.assertTrue(first.startswith("**Warning: CI was skipped for this build.**"))
        self.assertIn("`octocat`", first)
        self.assertNotIn("@octocat", notes)
        self.assertIn("Dev build, not a release.", notes)

    def test_a_skipped_installer_test_opens_with_its_own_warning(self):
        notes = notes_script.build_notes(ci_skipped=False, installer_test_skipped=True, **self.base)
        self.assertTrue(notes.startswith("**Warning: the installer was not tested for this build.**"))
        self.assertIn("`octocat`", notes.splitlines()[0])
        self.assertNotIn("@octocat", notes)
        self.assertNotIn("CI was skipped", notes)

    def test_both_warnings_show_when_both_were_skipped(self):
        notes = notes_script.build_notes(ci_skipped=True, installer_test_skipped=True, **self.base)
        self.assertIn("CI was skipped", notes)
        self.assertIn("the installer was not tested", notes)

    def test_main_reads_the_installer_test_flag(self):
        env = {"NOTES_TITLE": "t", "NOTES_INSTALLER_TEST_SKIPPED": "true", "NOTES_ACTOR": "octocat"}
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "output"
            with mock.patch.dict(os.environ, {**env, "GITHUB_OUTPUT": str(out)}, clear=True), mock.patch("builtins.print"):
                notes_script.main()
            self.assertIn("the installer was not tested", out.read_text(encoding="utf-8"))

    def run_main(self, ci_skipped):
        env = {
            "NOTES_TITLE": "Validation dev release, not a release.",
            "NOTES_CI_SKIPPED": ci_skipped,
            "NOTES_ACTOR": "octocat",
            "NOTES_BRANCH": "main",
            "NOTES_COMMIT": "abc",
            "NOTES_RUN_URL": "https://x/runs/2",
        }
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "output"
            with mock.patch.dict(os.environ, {**env, "GITHUB_OUTPUT": str(out)}, clear=True), mock.patch("builtins.print"):
                notes_script.main()
            return out.read_text(encoding="utf-8")

    def test_main_writes_the_notes_as_a_multiline_output(self):
        written = self.run_main("true")
        header, *_, delimiter_end = written.rstrip("\n").split("\n")
        self.assertTrue(header.startswith("notes<<notes_"))
        self.assertEqual(delimiter_end, header.removeprefix("notes<<"))
        self.assertIn("CI was skipped", written)

    def test_main_accepts_the_string_false(self):
        self.assertNotIn("CI was skipped", self.run_main("false"))

    def test_both_dev_workflows_publish_the_notes_the_action_wrote(self):
        for name, job in (("python-module-dev-release", "dev-release"), ("app-dev-release", "release-publish")):
            steps = {step.get("name"): step for step in load(name)["jobs"][job]["steps"]}
            with self.subTest(workflow=name):
                self.assertEqual(steps["release-publish"]["with"]["notes"], "${{ steps.notes.outputs.notes }}")
                self.assertIn("dev-release-notes@", steps["dev-release-notes"]["uses"])

    def test_the_warning_flag_means_ci_was_on_and_skipped(self):
        module = {step.get("name"): step for step in load("python-module-dev-release")["jobs"]["dev-release"]["steps"]}
        self.assertEqual(module["dev-release-notes"]["with"]["ci-skipped"], "${{ inputs.skip-ci }}")
        app = {step.get("name"): step for step in load("app-dev-release")["jobs"]["release-publish"]["steps"]}
        # With ci off there was no CI to skip, so no warning.
        self.assertEqual(app["dev-release-notes"]["with"]["ci-skipped"], "${{ inputs.ci && inputs.skip-ci }}")


class CiInputsTests(unittest.TestCase):
    def test_off_needs_nothing(self):
        self.assertEqual(ci_inputs_script.missing({"APP_CI": "false"}), [])

    def test_on_needs_the_runner_and_the_package(self):
        self.assertEqual(
            ci_inputs_script.missing({"APP_CI": "true", "APP_CI_RUNS_ON": " ", "APP_CI_PACKAGE": ""}),
            ["the runs-on input", "the package input"],
        )

    def test_on_with_both_is_fine(self):
        self.assertEqual(ci_inputs_script.missing({"APP_CI": "true", "APP_CI_RUNS_ON": "windows-2025", "APP_CI_PACKAGE": "app"}), [])

    def test_main_fails_naming_what_is_missing(self):
        env = {"APP_CI": "true", "APP_CI_RUNS_ON": "windows-2025", "APP_CI_PACKAGE": ""}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch("sys.stderr") as err, self.assertRaises(SystemExit):
            ci_inputs_script.main()
        self.assertIn("::error title=ci::ci needs the package input", "".join(c.args[0] for c in err.write.call_args_list))


if __name__ == "__main__":
    unittest.main()
