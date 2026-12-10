import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

snapshot_version = load("snapshot-version/snapshot_version.py")


class SnapshotTagTests(unittest.TestCase):
    def test_four_numbers_and_suffix(self):
        self.assertEqual(snapshot_version.snapshot_tag("5.2.0", "17"), "5.2.0.17-SNAPSHOT")


class MainTests(unittest.TestCase):
    def run_main(self, pyproject: str) -> dict[str, str]:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "pyproject.toml").write_text(pyproject, encoding="utf-8")
            output = Path(tmp) / "output"
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                with mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(output), "GITHUB_RUN_NUMBER": "9"}):
                    snapshot_version.main()
            finally:
                os.chdir(cwd)
            lines = output.read_text(encoding="utf-8").splitlines()
        return dict(line.split("=", 1) for line in lines)

    def test_outputs_version_and_tag(self):
        out = self.run_main('[project]\nversion = "3.4.5"\n')
        self.assertEqual(out, {"version": "3.4.5", "tag": "3.4.5.9-SNAPSHOT"})

    def test_version_of_another_table_is_not_the_project_version(self):
        with self.assertRaises(SystemExit):
            self.run_main('[tool.x]\nversion = "9.9.9"\n[project]\nname = "d"\n')

    def test_missing_version_exits(self):
        with self.assertRaises(SystemExit):
            self.run_main('[project]\nname = "demo"\n')


if __name__ == "__main__":
    unittest.main()
