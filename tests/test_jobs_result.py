import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

jobs_result = load("jobs-result/jobs_result.py")


def run_main(needs, allow_skipped="") -> str:
    """Runs main(); returns the summary it wrote. A red gate raises SystemExit."""
    with tempfile.TemporaryDirectory() as tmp:
        summary = Path(tmp) / "summary.md"
        raw = needs if isinstance(needs, str) else json.dumps(needs)
        env = {"NEEDS": raw, "ALLOW_SKIPPED": allow_skipped, "GITHUB_STEP_SUMMARY": str(summary)}
        with mock.patch.dict(os.environ, env), mock.patch("builtins.print"), mock.patch("sys.stderr"):
            try:
                jobs_result.main()
            finally:
                text = summary.read_text() if summary.exists() else ""
        return text


def needs(**results):
    return {job: {"result": result, "outputs": {}} for job, result in results.items()}


class EvaluateTests(unittest.TestCase):
    def test_success_passes(self):
        self.assertEqual(jobs_result.evaluate(needs(a="success"), set()), [("a", "success", True)])

    def test_failure_and_cancelled_never_pass(self):
        for result in ("failure", "cancelled", "", "weird"):
            with self.subTest(result=result):
                self.assertFalse(jobs_result.evaluate(needs(a=result), {"a"})[0][2])

    def test_skipped_fails_unless_listed(self):
        self.assertFalse(jobs_result.evaluate(needs(a="skipped"), set())[0][2])
        self.assertFalse(jobs_result.evaluate(needs(a="skipped"), {"b"})[0][2])
        self.assertTrue(jobs_result.evaluate(needs(a="skipped"), {"a"})[0][2])

    def test_names_split_on_commas_and_newlines(self):
        self.assertEqual(jobs_result.parse_names("a, b\nc\n\n ,"), {"a", "b", "c"})


class MainTests(unittest.TestCase):
    def test_all_green_writes_the_table(self):
        summary = run_main(needs(verify="success", tests="success"))
        self.assertIn("| `verify` |", summary)
        self.assertIn("| `tests` |", summary)

    def test_one_failure_is_red_and_still_writes_the_table(self):
        with self.assertRaises(SystemExit):
            run_main(needs(verify="success", tests="failure"))

    def test_skipped_job_is_red(self):
        with self.assertRaises(SystemExit):
            run_main(needs(verify="failure", tests="skipped"))

    def test_allowed_skipped_job_is_green(self):
        run_main(needs(verify="success", deploy="skipped"), allow_skipped="deploy")

    def test_empty_needs_is_red(self):
        for raw in ("{}", "[]", ""):
            with self.subTest(raw=raw), self.assertRaises(SystemExit):
                run_main(raw)

    def test_invalid_json_is_red(self):
        with self.assertRaises(SystemExit):
            run_main("not json")


if __name__ == "__main__":
    unittest.main()
