import os
import subprocess
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import yaml

from loader import ACTIONS, load

ruff_fix = load("python-ruff-format/ruff_fix.py")


class CommandTests(unittest.TestCase):
    def test_imports_sorts_only_and_never_fails_on_other_rules(self):
        self.assertEqual(ruff_fix.command("ruff", "imports", "src"), ["ruff", "check", "--select", "I", "--fix", "--exit-zero", "src"])

    def test_format_formats_the_path(self):
        self.assertEqual(ruff_fix.command("ruff", "format", "."), ["ruff", "format", "."])


class MainTests(unittest.TestCase):
    def run_main(self, mode, before, after):
        statuses = iter([before, after])
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            if cmd[:2] == ["git", "status"]:
                return subprocess.CompletedProcess(cmd, 0, "".join(f" M {n}\n" for n in next(statuses)), "")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with tempfile.NamedTemporaryFile("r", delete=False) as out:
            env = {"INPUTS_VERSION": "0.17.7", "INPUTS_PATH": ".", "GITHUB_OUTPUT": out.name}
            with unittest.mock.patch.dict(os.environ, env), \
                 unittest.mock.patch.object(ruff_fix, "install", return_value="ruff"), \
                 unittest.mock.patch.object(ruff_fix.subprocess, "run", side_effect=fake_run), \
                 unittest.mock.patch("sys.argv", ["ruff_fix.py", mode]), unittest.mock.patch("builtins.print"):
                ruff_fix.main()
            return Path(out.name).read_text(), calls

    def test_counts_only_files_this_step_changed(self):
        output, _ = self.run_main("format", ["a.py"], ["a.py", "b.py"])
        self.assertIn("count=1", output)
        self.assertIn("changed=true", output)

    def test_nothing_changed(self):
        output, calls = self.run_main("imports", [], [])
        self.assertIn("changed=false", output)
        self.assertIn(["ruff", "check", "--select", "I", "--fix", "--exit-zero", "."], calls)


class ActionTests(unittest.TestCase):
    def test_both_actions_call_the_shared_script_with_their_mode(self):
        for mode in ("imports", "format"):
            with self.subTest(mode=mode):
                action = yaml.safe_load((ACTIONS / f"python-ruff-{mode}" / "action.yml").read_text(encoding="utf-8"))
                step = action["runs"]["steps"][0]
                self.assertTrue(step["run"].endswith(f"ruff_fix.py {mode}"))
                self.assertEqual(action["outputs"]["count"]["value"], "${{ steps.run.outputs.count }}")


if __name__ == "__main__":
    unittest.main()
