import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

version_bump = load("version-bump/version_bump.py")


def completed(stdout="", returncode=0, stderr=""):
    return mock.Mock(stdout=stdout, returncode=returncode, stderr=stderr)


def releases(*tags):
    return completed(json.dumps([{"tagName": tag} for tag in tags]))


class LatestReleasedVersionTests(unittest.TestCase):
    def latest(self, result, prefix="v"):
        with mock.patch.object(version_bump.subprocess, "run", return_value=result):
            return version_bump.latest_released_version(prefix)

    def test_picks_highest_version_numerically(self):
        self.assertEqual(self.latest(releases("v1.2.0", "v1.10.0", "v1.9.9")), (1, 10, 0))

    def test_no_releases_is_zero(self):
        self.assertEqual(self.latest(releases()), (0, 0, 0))

    def test_prefix_and_v_compare_together(self):
        self.assertEqual(self.latest(releases("app-1.0.0", "v2.0.0"), prefix="app-"), (2, 0, 0))

    def test_empty_prefix_accepts_bare_versions(self):
        self.assertEqual(self.latest(releases("3.1.4", "1.0.0"), prefix=""), (3, 1, 4))

    def test_ignores_major_tags_and_snapshots(self):
        result = releases("v9", "v1", "v5.0.0-SNAPSHOT", "v1.0.0-rc1", "v1.2.3")
        self.assertEqual(self.latest(result), (1, 2, 3))

    def test_gh_failure_exits(self):
        with self.assertRaises(SystemExit):
            self.latest(completed(returncode=1, stderr="boom"))


class BumpedTests(unittest.TestCase):
    def test_major(self):
        self.assertEqual(version_bump.bumped((1, 2, 3), "major"), "2.0.0")

    def test_minor(self):
        self.assertEqual(version_bump.bumped((1, 2, 3), "minor"), "1.3.0")

    def test_patch(self):
        self.assertEqual(version_bump.bumped((1, 2, 3), "patch"), "1.2.4")

    def test_from_zero(self):
        self.assertEqual(version_bump.bumped((0, 0, 0), "minor"), "0.1.0")


PYPROJECT = """\
[build-system]
version = "9.9.9"

[project]
name = "demo"
version = "1.0.0"  # keep me

[tool.other]
version = "7.7.7"
"""


class WriteVersionTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "pyproject.toml"
        self.path.write_text(PYPROJECT, encoding="utf-8")
        patcher = mock.patch.object(version_bump, "PYPROJECT", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_only_touches_project_version(self):
        self.assertTrue(version_bump.write_version("1.1.0"))
        expected = PYPROJECT.replace('version = "1.0.0"', 'version = "1.1.0"')
        self.assertEqual(self.path.read_text(encoding="utf-8"), expected)

    def test_idempotent(self):
        self.assertTrue(version_bump.write_version("1.1.0"))
        after_first = self.path.read_text(encoding="utf-8")
        self.assertFalse(version_bump.write_version("1.1.0"))
        self.assertEqual(self.path.read_text(encoding="utf-8"), after_first)

    def test_missing_project_version_exits(self):
        self.path.write_text('[project]\nname = "demo"\n', encoding="utf-8")
        with self.assertRaises(SystemExit):
            version_bump.write_version("1.1.0")


class MainTests(unittest.TestCase):
    def test_invalid_bump_exits(self):
        with mock.patch.dict(os.environ, {"BUMP": "huge"}):
            with self.assertRaises(SystemExit):
                version_bump.main()


if __name__ == "__main__":
    unittest.main()
