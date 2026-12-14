import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from loader import load

cg = load("coverage-gate/coverage_gate.py")

DIFF = {
    "total_num_lines": 10,
    "total_num_violations": 4,
    "src_stats": {
        "app/a.py": {"violation_lines": [3, 4, 5, 9]},
        "app/b.py": {"violation_lines": []},
    },
}
NO_CHANGE = {"total_num_lines": 0, "total_num_violations": 0, "src_stats": {}}


class CoverageGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cwd = os.getcwd()
        self.env_file = self.root / "env"
        self.summary_file = self.root / "summary"
        patcher = mock.patch.object(cg, "has_data", return_value=True)
        self.has_data = patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def run_main(self, **env):
        env = {"WORKING_DIRECTORY": str(self.root), "GITHUB_ENV": str(self.env_file),
               "GITHUB_STEP_SUMMARY": str(self.summary_file), "MIN_NEW_CODE": "80", "MIN_TOTAL": "80",
               "PYTEST_COV_VERSION": "1", "DIFF_COVER_VERSION": "1", **env}
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = cg.main(env)
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def test_line_ranges_join_consecutive_lines(self):
        self.assertEqual(cg.line_ranges([9, 3, 4, 5, 7]), [(3, 5), (7, 7), (9, 9)])

    def test_enable_skips_a_project_without_coverage_configuration(self):
        (self.root / "pyproject.toml").write_text("[tool.ruff]\n")
        with mock.patch.object(cg, "pip_install") as pip:
            code, out, _ = self.run_main(PART="enable")
        self.assertEqual(code, 0)
        self.assertIn("not measured", out)
        pip.assert_not_called()
        self.assertFalse(self.env_file.exists())

    def test_enable_turns_pytest_cov_on_for_a_pyproject_table(self):
        (self.root / "pyproject.toml").write_text("[tool.coverage.run]\nsource = ['app']\n")
        with mock.patch.object(cg, "pip_install") as pip:
            code, _, _ = self.run_main(PART="enable", PYTEST_ADDOPTS="-q")
        self.assertEqual(code, 0)
        pip.assert_called_once_with("pytest-cov==1")
        written = self.env_file.read_text()
        self.assertIn("PYTEST_ADDOPTS=-q --cov --cov-append", written)
        self.assertIn("COVERAGE_GATE=on", written)

    def test_enable_accepts_a_coveragerc(self):
        (self.root / ".coveragerc").write_text("[run]\n")
        with mock.patch.object(cg, "pip_install"):
            self.run_main(PART="enable")
        self.assertIn("COVERAGE_GATE=on", self.env_file.read_text())

    def enable_on_a_pull_request(self, base_files, local_pyproject="[tool.ruff]\n"):
        (self.root / "pyproject.toml").write_text(local_pyproject)
        with mock.patch.object(cg, "pip_install"), \
                mock.patch.object(cg, "read_base", side_effect=lambda ref, name: base_files.get(name)):
            code, out, err = self.run_main(PART="enable", BASE_REF="develop")
        return code, out, err

    def test_enable_fails_when_the_pr_removes_the_coverage_configuration_of_its_base(self):
        code, _, err = self.enable_on_a_pull_request({"pyproject.toml": "[tool.coverage.run]\nsource = ['app']\n"})
        self.assertEqual(code, 1)
        self.assertIn("origin/develop configures coverage", err)
        self.assertFalse(self.env_file.exists())

    def test_enable_fails_when_the_base_has_a_coveragerc_and_the_pr_does_not(self):
        code, _, err = self.enable_on_a_pull_request({".coveragerc": "[run]\n"})
        self.assertEqual(code, 1)
        self.assertIn("no longer does", err)

    def test_enable_skips_when_neither_the_base_nor_the_pr_configures_coverage(self):
        code, out, _ = self.enable_on_a_pull_request({"pyproject.toml": "[tool.ruff]\n"})
        self.assertEqual(code, 0)
        self.assertIn("not measured", out)

    def test_enable_still_turns_coverage_on_when_both_configure_it(self):
        base = {"pyproject.toml": "[tool.coverage.run]\n"}
        code, _, _ = self.enable_on_a_pull_request(base, local_pyproject="[tool.coverage.run]\nsource = ['x']\n")
        self.assertEqual(code, 0)
        self.assertIn("COVERAGE_GATE=on", self.env_file.read_text())

    def test_check_fails_when_the_tests_left_no_coverage_data(self):
        self.has_data.return_value = False
        with mock.patch.object(cg, "measure") as measure:
            code, _, err = self.run_main(PART="check", COVERAGE_GATE="on", BASE_REF="develop")
        self.assertEqual(code, 1)
        self.assertIn("no coverage data", err)
        measure.assert_not_called()

    def test_check_skips_when_coverage_was_not_enabled(self):
        with mock.patch.object(cg, "measure") as measure:
            code, out, _ = self.run_main(PART="check", BASE_REF="develop")
        self.assertEqual(code, 0)
        self.assertIn("gate skipped", out)
        measure.assert_not_called()

    def test_check_skips_outside_a_pull_request(self):
        with mock.patch.object(cg, "measure") as measure:
            code, out, _ = self.run_main(PART="check", COVERAGE_GATE="on")
        self.assertEqual(code, 0)
        self.assertIn("not a pull request", out)
        measure.assert_not_called()

    def test_check_passes_when_both_numbers_are_above_the_limits(self):
        diff = {**DIFF, "total_num_violations": 1}
        with mock.patch.object(cg, "omitted", return_value=[]), mock.patch.object(cg, "measure", return_value=(90.5, diff)) as measure:
            code, out, err = self.run_main(PART="check", COVERAGE_GATE="on", BASE_REF="develop")
        self.assertEqual(code, 0)
        measure.assert_called_once_with("develop", "1")
        self.assertIn("90% of 10 lines", out)
        self.assertIn("90.5%", self.summary_file.read_text())
        self.assertNotIn("::error", out + err)

    def test_check_fails_on_new_code_and_annotates_each_range(self):
        with mock.patch.object(cg, "omitted", return_value=[]), mock.patch.object(cg, "measure", return_value=(95.0, DIFF)):
            code, out, err = self.run_main(PART="check", COVERAGE_GATE="on", BASE_REF="develop")
        self.assertEqual(code, 1)
        self.assertIn("60% of 10 lines", out)
        self.assertIn("| `app/a.py` | 3-5, 9 |", self.summary_file.read_text())
        self.assertIn("::error file=app/a.py,line=3,endLine=5", out)
        self.assertIn("Lines 3-5 are new or changed and no test runs them", out)
        self.assertIn("::error file=app/a.py,line=9,endLine=9", out)
        self.assertIn("Line 9 is new or changed and no test runs it", out)
        self.assertIn("below the limit", err)

    def test_check_fails_on_total_even_when_the_new_code_is_covered(self):
        with mock.patch.object(cg, "omitted", return_value=[]), mock.patch.object(cg, "measure", return_value=(79.9, {**DIFF, "total_num_violations": 0})):
            code, out, _ = self.run_main(PART="check", COVERAGE_GATE="on", BASE_REF="develop")
        self.assertEqual(code, 1)
        self.assertIn("79.9%", out)

    def test_a_pull_request_with_no_measured_changes_passes_the_new_code_limit(self):
        with mock.patch.object(cg, "omitted", return_value=[]), mock.patch.object(cg, "measure", return_value=(85.0, NO_CHANGE)):
            code, out, _ = self.run_main(PART="check", COVERAGE_GATE="on", BASE_REF="develop")
        self.assertEqual(code, 0)
        self.assertIn("no changed line is measured", out)

    def test_annotations_are_capped(self):
        lines = list(range(1, 60, 2))
        diff = {"total_num_lines": 30, "total_num_violations": 30, "src_stats": {"a.py": {"violation_lines": lines}}}
        with mock.patch.object(cg, "omitted", return_value=[]), mock.patch.object(cg, "measure", return_value=(95.0, diff)):
            _, out, _ = self.run_main(PART="check", COVERAGE_GATE="on", BASE_REF="develop")
        self.assertEqual(out.count("::error file="), cg.MAX_ANNOTATIONS)

    def test_the_summary_lists_what_the_project_leaves_out(self):
        with mock.patch.object(cg, "omitted", return_value=["app/testing/*"]), \
                mock.patch.object(cg, "measure", return_value=(95.0, NO_CHANGE)):
            code, out, _ = self.run_main(PART="check", COVERAGE_GATE="on", BASE_REF="develop")
        self.assertIn("Left out of the measurement by the project: `app/testing/*`", out)

    def test_limits_come_from_the_command_not_from_project_files(self):
        # A project's fail_under or diff-cover table must not move the limit: no --fail-under, no --config-file.
        calls = []
        (self.root / "pyproject.toml").write_text("[tool.coverage.report]\nfail_under = 0\n[tool.diff_cover]\nfail_under = 0\n")
        report = self.root / "x.json"

        def fake_run(command, **_):
            calls.append(command)
            for index, part in enumerate(command):
                if part == "-o" or part.startswith("json:"):
                    path = command[index + 1] if part == "-o" else part[5:]
                    Path(path).write_text('{"totals": {"percent_covered": 50.0}}' if "total" in path else "{}")
            return mock.Mock(returncode=0)

        with mock.patch.object(cg, "pip_install"), mock.patch.object(cg.subprocess, "run", side_effect=fake_run):
            os.chdir(self.root)
            cg.measure("develop", "1")
        flat = " ".join(" ".join(command) for command in calls)
        self.assertNotIn("fail-under", flat)
        self.assertNotIn("config-file", flat)
        self.assertNotIn("report", [command[1] for command in calls])

    def test_unknown_part_fails(self):
        code, _, err = self.run_main(PART="other")
        self.assertEqual(code, 1)
        self.assertIn("enable or check", err)


if __name__ == "__main__":
    unittest.main()
