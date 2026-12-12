import re
import unittest
from pathlib import Path

try:
    import yaml
except ImportError:  # PyYAML is not stdlib; CI installs it.
    yaml = None

ACTIONS = Path(__file__).resolve().parent.parent / "actions"


@unittest.skipIf(yaml is None, "PyYAML not installed")
class ActionYamlTests(unittest.TestCase):
    def test_every_action_yml_parses_as_a_composite_action(self):
        files = sorted(ACTIONS.rglob("action.yml"))
        self.assertTrue(files)
        for path in files:
            with self.subTest(action=str(path.relative_to(ACTIONS))):
                data = yaml.safe_load(path.read_text(encoding="utf-8"))
                self.assertIn("name", data)
                self.assertEqual(data["runs"]["using"], "composite")

    def test_every_output_a_script_writes_is_declared(self):
        # An output the script writes but action.yml does not declare reaches the caller empty.
        written = re.compile(r"""write_output\(\s*["']([\w-]+)["']""")
        for path in sorted(ACTIONS.rglob("action.yml")):
            declared = set((yaml.safe_load(path.read_text(encoding="utf-8")).get("outputs") or {}))
            for script in path.parent.glob("*.py"):
                names = set(written.findall(script.read_text(encoding="utf-8")))
                with self.subTest(script=str(script.relative_to(ACTIONS))):
                    self.assertEqual(names - declared, set())


if __name__ == "__main__":
    unittest.main()
