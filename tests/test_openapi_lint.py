import os
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import yaml

from loader import ACTIONS, load

openapi_lint = load("openapi-lint/openapi_lint.py")


class CommandTests(unittest.TestCase):
    def test_pinned_version_with_annotations(self):
        self.assertEqual(openapi_lint.command("api.yaml", "2.97.0"),
                         ["npx", "--yes", "@redocly/cli@2.97.0", "lint", "--format=github-actions", "api.yaml"])


class MainTests(unittest.TestCase):
    def run_main(self, spec, code=0):
        env = {"INPUTS_SPEC": spec, "INPUTS_VERSION": "2.97.0"}
        result = type("R", (), {"returncode": code})()
        with unittest.mock.patch.dict(os.environ, env), \
             unittest.mock.patch.object(openapi_lint.subprocess, "run", return_value=result) as run, \
             unittest.mock.patch("builtins.print"):
            return openapi_lint.main(), run

    def test_missing_spec_fails_without_running(self):
        code, run = self.run_main("/nope/openapi.yaml")
        self.assertEqual(code, 1)
        run.assert_not_called()

    def test_exit_code_of_the_lint_is_returned(self):
        with tempfile.NamedTemporaryFile(suffix=".yaml") as spec:
            for code in (0, 1):
                with self.subTest(code=code):
                    self.assertEqual(self.run_main(spec.name, code)[0], code)


class ActionTests(unittest.TestCase):
    def test_inputs_reach_the_script(self):
        action = yaml.safe_load((ACTIONS / "openapi-lint" / "action.yml").read_text(encoding="utf-8"))
        self.assertEqual(action["inputs"]["spec"]["default"], "openapi.yaml")
        env = action["runs"]["steps"][0]["env"]
        self.assertEqual(env, {"INPUTS_SPEC": "${{ inputs.spec }}", "INPUTS_VERSION": "${{ inputs.version }}"})


if __name__ == "__main__":
    unittest.main()
