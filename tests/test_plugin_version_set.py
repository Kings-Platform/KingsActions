import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

version_set = load("plugin-version-set/plugin_version_set.py")


class PluginVersionSetTests(unittest.TestCase):
    def run_set(self, text, version="1.2.0"):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".claude-plugin" / "plugin.json"
            path.parent.mkdir()
            path.write_text(text, encoding="utf-8")
            with mock.patch("builtins.print"):
                version_set.set_version(Path(tmp), version)
            return path.read_text(encoding="utf-8")

    def test_replaces_in_place_keeping_order_and_format(self):
        text = self.run_set('{"name": "p", "version": "0.1.0", "description": "Café"}')
        self.assertEqual(text, '{\n  "name": "p",\n  "version": "1.2.0",\n  "description": "Café"\n}\n')

    def test_adds_after_name_when_missing(self):
        text = self.run_set('{"description": "d", "name": "p", "author": {"name": "a"}}')
        self.assertEqual(list(__import__("json").loads(text)), ["description", "name", "version", "author"])

    def test_adds_at_the_end_without_name(self):
        self.assertTrue(self.run_set('{"a": 1}').endswith('"version": "1.2.0"\n}\n'))

    def test_rejects_a_bad_version(self):
        with self.assertRaises(SystemExit), mock.patch("builtins.print"):
            self.run_set('{"name": "p"}', "v1.2")

    def test_missing_manifest_fails(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(SystemExit), mock.patch("builtins.print"):
            version_set.set_version(Path(tmp), "1.0.0")


if __name__ == "__main__":
    unittest.main()
