import unittest
from pathlib import Path

try:
    import yaml
except ImportError:  # PyYAML is not stdlib; CI installs it.
    yaml = None

ACTIONS = Path(__file__).resolve().parent.parent / "actions"
ALIASES = {"shell-unit-test": "bats-run", "node-unit-test": "node-test"}


class UnitTestAliasTests(unittest.TestCase):
    def test_alias_runs_the_script_of_the_original(self):
        for alias, original in ALIASES.items():
            with self.subTest(alias=alias):
                text = (ACTIONS / alias / "action.yml").read_text(encoding="utf-8")
                scripts = [line for line in text.splitlines() if f"../{original}/" in line]
                self.assertEqual(len(scripts), 1)
                script = scripts[0].split("}}\"/")[-1].strip()
                self.assertTrue((ACTIONS / alias / script).resolve().is_file(), script)

    @unittest.skipIf(yaml is None, "PyYAML not installed")
    def test_alias_has_the_same_inputs_and_outputs(self):
        for alias, original in ALIASES.items():
            with self.subTest(alias=alias):
                new = yaml.safe_load((ACTIONS / alias / "action.yml").read_text(encoding="utf-8"))
                old = yaml.safe_load((ACTIONS / original / "action.yml").read_text(encoding="utf-8"))
                self.assertEqual(new["inputs"], old["inputs"])
                self.assertEqual(new.get("outputs"), old.get("outputs"))


if __name__ == "__main__":
    unittest.main()
