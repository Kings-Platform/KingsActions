import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

validate = load("plugin-validate/plugin_validate.py")


class PluginValidateTests(unittest.TestCase):
    def run_main(self, root, returncodes, strict="true"):
        calls = []

        def fake_run(args):
            calls.append(args)
            return mock.Mock(returncode=returncodes.pop(0))

        with mock.patch.dict(os.environ, {"PLUGIN_PATH": str(root), "STRICT": strict}), \
                mock.patch.object(validate.subprocess, "run", side_effect=fake_run), mock.patch("builtins.print"):
            try:
                validate.main()
                code = 0
            except SystemExit as exit_:
                code = exit_.code
        return code, calls

    def make_repo(self, tmp):
        root = Path(tmp)
        (root / ".claude-plugin").mkdir()
        (root / ".claude-plugin/marketplace.json").write_text(json.dumps(
            {"plugins": [{"name": "a", "source": "./plugins/a"}, {"name": "self", "source": "./"}]}))
        return root

    def test_validates_root_then_each_plugin_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_repo(tmp)
            code, calls = self.run_main(root, [0, 0])
            self.assertEqual(code, 0)
            self.assertEqual(calls, [
                ["claude", "plugin", "validate", "--strict", str(root)],
                ["claude", "plugin", "validate", "--strict", str(root / "plugins/a")],
            ])

    def test_any_failure_fails_after_running_all(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_repo(tmp)
            code, calls = self.run_main(root, [1, 0], strict="false")
            self.assertEqual(code, 1)
            self.assertEqual(len(calls), 2)
            self.assertNotIn("--strict", calls[0])

    def test_nothing_to_validate_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.run_main(Path(tmp), [])[0], 1)


if __name__ == "__main__":
    unittest.main()
