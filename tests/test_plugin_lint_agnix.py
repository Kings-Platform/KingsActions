import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import venv
from contextlib import redirect_stdout
from pathlib import Path

from loader import ACTIONS, load

agnix = load("plugin-lint/agnix_check.py")


class AgnixCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.tool = self.root / "agnix"

    def tearDown(self):
        self.tmp.cleanup()

    def marketplace(self, *sources):
        for source in sources:
            if isinstance(source, str):
                (self.root / source).mkdir(parents=True)
        (self.root / ".claude-plugin").mkdir()
        (self.root / ".claude-plugin/marketplace.json").write_text(json.dumps({
            "name": "m", "plugins": [{"name": f"p{i}", "source": s} for i, s in enumerate(sources)]}))

    def run_with(self, script):
        self.tool.write_text(f"#!/bin/sh\n{script}\n")
        self.tool.chmod(0o755)
        out = io.StringIO()
        with redirect_stdout(out):
            code = agnix.run(self.root, str(self.tool))
        return code, out.getvalue().splitlines()

    def test_only_the_local_plugins_are_checked(self):
        self.marketplace("./plugins/core", {"source": "github", "repo": "o/r"}, "./plugins/swift")
        self.assertEqual(self.run_with('echo "$@"'), (
            0, ["--target claude-code --format github plugins/core plugins/swift"]))

    def test_a_plugin_at_the_root_is_checked_whole(self):
        (self.root / ".claude-plugin").mkdir()
        (self.root / ".claude-plugin/plugin.json").write_text('{"name": "p"}')
        self.assertEqual(self.run_with('echo "$@"')[1], ["--target claude-code --format github ."])

    def test_errors_fail_and_warnings_only_show(self):
        self.marketplace("./plugins/core")
        self.assertEqual(self.run_with("echo '::warning file=a::w'; echo '::notice file=a::n'"), (
            0, ["::warning file=a::w"]))
        self.assertEqual(self.run_with("echo '::error file=a::e'; exit 1"), (1, ["::error file=a::e"]))

    def test_a_crash_fails(self):
        self.marketplace("./plugins/core")
        self.assertEqual(self.run_with("exit 101"), (101, []))

    def test_it_runs_from_the_root_of_the_repo(self):
        self.marketplace("./plugins/core")
        self.assertEqual(self.run_with("pwd -P")[1], [str(self.root.resolve())])

    def test_a_plugin_whose_folder_is_missing_is_left_out(self):
        self.marketplace("./plugins/core", "./plugins/gone")
        (self.root / "plugins/gone").rmdir()
        self.assertEqual(self.run_with('echo "$@"')[1], ["--target claude-code --format github plugins/core"])

    def test_the_script_uses_the_agnix_next_to_its_python(self):
        self.marketplace("./plugins/core")
        venv.create(self.root / "venv")
        tool = self.root / "venv/bin/agnix"
        tool.write_text("#!/bin/sh\necho '::error file=a::e'\nexit 1\n")
        tool.chmod(0o755)
        python = self.root / "venv/bin/python"
        result = subprocess.run([python, ACTIONS / "plugin-lint/agnix_check.py"], text=True, capture_output=True,
                                env={**os.environ, "PLUGIN_PATH": str(self.root)})
        self.assertEqual((result.returncode, result.stdout), (1, "::error file=a::e\n"), result.stderr)

    def test_nothing_runs_without_a_local_plugin(self):
        self.marketplace({"source": "github", "repo": "o/r"})
        self.assertEqual(self.run_with("exit 1"), (0, []))

    def test_the_locked_versions_are_the_requested_ones(self):
        folder = ACTIONS / "plugin-lint"
        asked = (folder / "requirements.in").read_text().split()
        locked = re.findall(r"^(\S+==\S+)", (folder / "requirements.txt").read_text(), re.M)
        self.assertEqual(sorted(asked), sorted(locked))


if __name__ == "__main__":
    unittest.main()
