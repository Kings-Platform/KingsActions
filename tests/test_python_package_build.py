import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from loader import load

pkg = load("python-package-build/python_package_build.py")


def git_result(returncode=0, stdout=""):
    return mock.Mock(returncode=returncode, stdout=stdout)


class PythonPackageBuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.cwd = os.getcwd()

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def pyproject(self, text: str) -> None:
        (self.root / "pyproject.toml").write_text(text, encoding="utf-8")

    def test_version_from_filenames(self):
        self.assertEqual(pkg.version_of("my_pkg-1.2.3-py3-none-any.whl"), "1.2.3")
        self.assertEqual(pkg.version_of("my_pkg-1.2.3.tar.gz"), "1.2.3")
        self.assertEqual(pkg.version_of("my_pkg-1.2.3rc1.tar.gz"), "1.2.3rc1")
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            pkg.version_of("notes.txt")

    def test_same_version_ignores_prefix_and_trailing_zeros(self):
        self.assertTrue(pkg.same_version("1.0.0", "1.0.0"))
        self.assertTrue(pkg.same_version("1.0", "1.0.0"))
        self.assertTrue(pkg.same_version("1.0.0", "v1.0.0"))
        self.assertFalse(pkg.same_version("1.0.1", "1.0.0"))
        self.assertFalse(pkg.same_version("0.1.dev3", "1.0.0"))

    def test_check_versions_mismatch_fails(self):
        files = ["p-0.1.dev1-py3-none-any.whl", "p-0.1.dev1.tar.gz"]
        with redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
            pkg.check_versions(files, "1.0.0")
        self.assertIn("expected 1.0.0", err.getvalue())
        self.assertEqual(pkg.check_versions(files, ""), "0.1.dev1")

    def test_files_that_disagree_fail(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            pkg.check_versions(["p-1.0.0-py3-none-any.whl", "p-1.0.1.tar.gz"], "")

    def test_vcs_backend_detection(self):
        self.pyproject('[build-system]\nrequires = ["hatchling", "hatch-vcs"]\n')
        self.assertTrue(pkg.uses_vcs_version(self.root))
        self.pyproject('[build-system]\nrequires = ["setuptools_scm"]\n')
        self.assertTrue(pkg.uses_vcs_version(self.root))
        self.pyproject('[build-system]\nrequires = ["hatchling"]\n')
        self.assertFalse(pkg.uses_vcs_version(self.root))

    def test_shallow_checkout_fails_only_for_vcs_projects(self):
        self.pyproject('requires = ["hatch-vcs"]\n')
        with mock.patch.object(pkg, "git", return_value=git_result(stdout="true\n")), \
                redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
            pkg.check_history(self.root)
        self.assertIn("fetch-depth: 0", err.getvalue())
        self.pyproject('requires = ["hatchling"]\n')
        with mock.patch.object(pkg, "git", return_value=git_result(stdout="true\n")):
            pkg.check_history(self.root)

    def test_missing_tags_fail(self):
        self.pyproject('requires = ["hatch-vcs"]\n')
        answers = [git_result(stdout="false\n"), git_result(returncode=128), git_result(stdout="1.0.0\n")]
        with mock.patch.object(pkg, "git", side_effect=answers), \
                redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
            pkg.check_history(self.root)
        self.assertIn("no git tag", err.getvalue())

    def test_repository_without_any_tag_passes_with_warning(self):
        self.pyproject('requires = ["hatch-vcs"]\n')
        answers = [git_result(stdout="false\n"), git_result(returncode=128), git_result(stdout="")]
        with mock.patch.object(pkg, "git", side_effect=answers), redirect_stdout(io.StringIO()) as out:
            pkg.check_history(self.root)
        self.assertIn("before the first release", out.getvalue())

    def test_only_unreachable_pre_release_tags_pass_with_warning(self):
        self.pyproject('requires = ["hatch-vcs"]\n')
        answers = [git_result(stdout="false\n"), git_result(returncode=128), git_result(stdout="1.0.0-dev.1\n1.0.0-dev.2\n")]
        with mock.patch.object(pkg, "git", side_effect=answers), redirect_stdout(io.StringIO()) as out:
            pkg.check_history(self.root)
        self.assertIn("before the first release", out.getvalue())

    def test_unreachable_release_tag_beside_pre_release_fails(self):
        self.pyproject('requires = ["hatch-vcs"]\n')
        answers = [git_result(stdout="false\n"), git_result(returncode=128), git_result(stdout="1.0.0-dev.1\n1.0.0\n")]
        with mock.patch.object(pkg, "git", side_effect=answers), \
                redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            pkg.check_history(self.root)

    def test_full_history_with_tags_passes(self):
        self.pyproject('requires = ["hatch-vcs"]\n')
        answers = [git_result(stdout="false\n"), git_result(stdout="1.0.0\n")]
        with mock.patch.object(pkg, "git", side_effect=answers):
            pkg.check_history(self.root)

    def test_main_builds_and_reports_outputs(self):
        def fake_build(dist):
            dist.mkdir()
            (dist / "p-1.0.0-py3-none-any.whl").write_text("")
            (dist / "p-1.0.0.tar.gz").write_text("")

        output = self.root / "output.txt"
        env = {"WORKING_DIRECTORY": str(self.root), "EXPECTED_VERSION": "1.0.0",
               "GITHUB_OUTPUT": str(output), "GITHUB_STEP_SUMMARY": str(self.root / "summary.md")}
        with mock.patch.object(pkg, "build", side_effect=fake_build), redirect_stdout(io.StringIO()):
            self.assertEqual(pkg.main(env), 0)
        text = output.read_text()
        self.assertIn(f"dist-dir={self.root / 'dist'}", text)
        self.assertIn("version=1.0.0", text)
        self.assertIn('files=["p-1.0.0-py3-none-any.whl", "p-1.0.0.tar.gz"]', text)

    def test_build_failure_fails(self):
        with mock.patch.object(pkg.subprocess, "run", return_value=mock.Mock(returncode=1)), \
                redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            pkg.build(self.root / "dist")

    def test_empty_dist_fails(self):
        env = {"WORKING_DIRECTORY": str(self.root), "FETCH_CHECK": "false"}
        with mock.patch.object(pkg, "build", side_effect=lambda dist: dist.mkdir()), \
                redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            pkg.main(env)


if __name__ == "__main__":
    unittest.main()
