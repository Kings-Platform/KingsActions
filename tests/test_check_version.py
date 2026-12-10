import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

check_version = load("check-version/check_version.py")


def gh_result(*tags, returncode=0):
    payload = json.dumps([{"tagName": tag} for tag in tags])
    return mock.Mock(stdout=payload, returncode=returncode)


def run_main(pyproject: str, result) -> dict[str, str]:
    """Runs main() against a temp pyproject.toml and a mocked `gh`; returns GITHUB_OUTPUT."""
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "pyproject.toml").write_text(pyproject, encoding="utf-8")
        output = Path(tmp) / "output"
        cwd = os.getcwd()
        os.chdir(tmp)
        try:
            with mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(output)}), \
                    mock.patch.object(check_version.subprocess, "run", return_value=result):
                check_version.main()
        finally:
            os.chdir(cwd)
        return dict(line.split("=", 1) for line in output.read_text().splitlines())


class LatestReleasedVersionTests(unittest.TestCase):
    def latest(self, result):
        with mock.patch.object(check_version.subprocess, "run", return_value=result):
            return check_version.latest_released_version()

    def test_with_and_without_v_compare_together(self):
        self.assertEqual(self.latest(gh_result("1.4.0", "v1.3.0", "v1.2.0")), (1, 4, 0))
        self.assertEqual(self.latest(gh_result("1.3.0", "v1.4.0")), (1, 4, 0))

    def test_ignores_non_version_tags(self):
        self.assertEqual(self.latest(gh_result("v1", "v2.0.0-SNAPSHOT", "v1.0.1")), (1, 0, 1))

    def test_none_without_releases(self):
        self.assertIsNone(self.latest(gh_result()))

    def test_gh_failure_exits_instead_of_assuming_no_release(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            self.latest(gh_result("v1.0.0", returncode=1))

    def test_lists_only_published_releases(self):
        with mock.patch.object(check_version.subprocess, "run", return_value=gh_result()) as run:
            check_version.latest_released_version()
        self.assertIn("--exclude-drafts", run.call_args[0][0])
        self.assertIn("--exclude-pre-releases", run.call_args[0][0])


class MainTests(unittest.TestCase):
    PYPROJECT = '[project]\nversion = "1.1.0"\n'

    def test_newer_than_release_changes(self):
        out = run_main(self.PYPROJECT, gh_result("v1.0.0"))
        self.assertEqual(out, {"changed": "true", "version": "1.1.0"})

    def test_same_version_without_v_does_not_change(self):
        out = run_main(self.PYPROJECT, gh_result("1.1.0"))
        self.assertEqual(out["changed"], "false")

    def test_same_version_with_v_does_not_change(self):
        out = run_main(self.PYPROJECT, gh_result("v1.1.0"))
        self.assertEqual(out["changed"], "false")

    def test_no_release_yet_changes(self):
        out = run_main(self.PYPROJECT, gh_result())
        self.assertEqual(out["changed"], "true")

    def test_missing_version_exits(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            run_main("[project]\n", gh_result())

    def test_version_of_another_table_is_not_the_project_version(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            run_main('[tool.x]\nversion = "9.9.9"\n[project]\nname = "d"\n', gh_result())


if __name__ == "__main__":
    unittest.main()
