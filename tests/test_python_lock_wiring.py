import os
import re
import unittest
from pathlib import Path
from unittest import mock

try:
    import yaml
except ImportError:  # PyYAML is not stdlib; CI installs it.
    yaml = None

from loader import ACTIONS, load

WORKFLOWS = ACTIONS.parent / ".github" / "workflows"
LOCK = "Kings-Platform/KingsActions/actions/python-lock@v2"
# An install of a version this repo chose: an exact pin, or a hashed requirements file.
PINNED_INSTALL = re.compile(r"\bpip\S* install\b.*(==|--require-hashes)", re.DOTALL)


def steps(path: Path) -> list[dict]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if "runs" in data:
        return data["runs"]["steps"]
    return [step for job in data["jobs"].values() for step in job.get("steps", [])]


@unittest.skipIf(yaml is None, "PyYAML not installed")
class LockStepTests(unittest.TestCase):
    def assert_locked_between(self, job_steps, before, install):
        names = [step.get("uses") or step.get("name") for step in job_steps]
        self.assertIn(LOCK, names)
        self.assertLess(names.index(before), names.index(LOCK))
        self.assertLess(names.index(LOCK), names.index(install))

    def test_app_ci_locks_before_installing_the_project(self):
        self.assert_locked_between(steps(ACTIONS / "pyqt-app-ci" / "action.yml"),
                                   "actions/setup-python@v7", "Install the project")

    def test_app_build_locks_before_the_build_script(self):
        self.assert_locked_between(steps(ACTIONS / "app-build" / "action.yml"),
                                   "actions/setup-python@v7", "Kings-Platform/KingsActions/actions/build@v2")

    def test_snapshot_jobs_lock_before_their_setup(self):
        for workflow, job in (("ui-snapshot", "snapshot"), ("ui-snapshot-accept", "accept")):
            with self.subTest(workflow=workflow):
                data = yaml.safe_load((WORKFLOWS / f"{workflow}.yml").read_text(encoding="utf-8"))
                self.assert_locked_between(data["jobs"][job]["steps"], "actions/setup-python@v7", "Setup")


@unittest.skipIf(yaml is None, "PyYAML not installed")
class PinnedInstallStepTests(unittest.TestCase):
    def test_pinned_installs_ignore_the_project_lock(self):
        found = 0
        for path in sorted([*ACTIONS.rglob("action.yml"), *WORKFLOWS.glob("*.yml")]):
            for step in steps(path):
                if PINNED_INSTALL.search(step.get("run", "")):
                    found += 1
                    with self.subTest(file=str(path.relative_to(ACTIONS.parent)), step=step.get("name")):
                        self.assertEqual(step.get("env", {}).get("PIP_CONSTRAINT"), "")
        self.assertGreaterEqual(found, 7)


class PinnedInstallScriptTests(unittest.TestCase):
    def test_pinned_installs_ignore_the_project_lock(self):
        for script, function in (("python-ruff-lint/ruff_run.py", "install"),
                                 ("python-ruff-format/ruff_fix.py", "install"),
                                 ("zizmor/zizmor_run.py", "install"),
                                 ("coverage-gate/coverage_gate.py", "pip_install")):
            with self.subTest(script=script):
                module = load(script)
                calls = []

                def run(command, **kwargs):
                    calls.append((command, kwargs.get("env")))
                    return mock.Mock(returncode=0)

                # RUNNER_TEMP points nowhere, so no earlier virtual environment skips the install.
                env = {"PIP_CONSTRAINT": "file:///lock.txt", "RUNNER_TEMP": os.path.join("no", "such", "folder")}
                with mock.patch.dict(os.environ, env), mock.patch.object(module.subprocess, "run", run):
                    getattr(module, function)("1.0.0")
                (install,) = [env for command, env in calls if "install" in command]
                self.assertIsNotNone(install)
                self.assertNotIn("PIP_CONSTRAINT", install)
                self.assertIn("RUNNER_TEMP", install)


if __name__ == "__main__":
    unittest.main()
