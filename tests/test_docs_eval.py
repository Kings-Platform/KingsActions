import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

docs_eval = load("docs-eval/docs_eval.py")


def make_case(**extra):
    return {"id": "c1", "area": "a", "question": "q?", "expected": ["p1", "p2"], "sources": ["docs/**/*.md"],
            "file": "evals/a.yaml", **extra}


def cfg(**extra):
    return {"runs": 3, "min_pass": 2, "parallel": 2, "max_cost": 2.0, "timeout": 5, "model": "haiku",
            "judge_model": "haiku", "root": ".", **extra}


def fake_runner(verdicts, cost=0.01):
    """Answers with fixed text; the judge replies with the next verdict of the list."""
    calls = []
    queue = list(verdicts)

    def runner(prompt, model, tools, cwd, timeout):
        calls.append((model, tools))
        if tools:
            return {"result": "answer", "total_cost_usd": cost, "usage": {"input_tokens": 10, "output_tokens": 5},
                    "duration_ms": 100}
        ok = queue.pop(0)
        return {"result": json.dumps({"points": [ok, ok], "pass": ok, "note": "n"}), "total_cost_usd": cost,
                "usage": {"input_tokens": 3}, "duration_ms": 50}

    runner.calls = calls
    return runner


class RepoTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def write(self, relative, text=""):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


class LoadCasesTests(RepoTests):
    def test_loads_and_validates(self):
        self.write("evals/a.yaml", "- id: x\n  area: f\n  question: q\n  expected: [p]\n  sources: ['d/*.md']\n")
        cases = docs_eval.load_cases(self.root / "evals", self.root)
        self.assertEqual([(c["id"], c["file"]) for c in cases], [("x", "evals/a.yaml")])

    def test_rejects_invalid_cases(self):
        bad = ["- id: x\n  question: q\n  expected: []\n  sources: [a]\n",
               "- id: x\n  question: q\n  expected: [p]\n",
               "- question: q\n  expected: [p]\n  sources: [a]\n",
               "id: x\n"]
        for text in bad:
            with self.subTest(text=text):
                self.write("evals/a.yaml", text)
                with self.assertRaises(SystemExit), mock.patch("builtins.print"):
                    docs_eval.load_cases(self.root / "evals", self.root)

    def test_rejects_duplicate_ids_across_files(self):
        entry = "- id: x\n  question: q\n  expected: [p]\n  sources: [a]\n"
        self.write("evals/a.yaml", entry)
        self.write("evals/b.yaml", entry)
        with self.assertRaises(SystemExit), mock.patch("builtins.print"):
            docs_eval.load_cases(self.root / "evals", self.root)


class SelectTests(RepoTests):
    def test_skips_cases_without_matching_sources(self):
        self.write("docs/a.md")
        run, skipped, unchanged = docs_eval.select(
            [make_case(), make_case(id="c2", sources=["missing/**/*.md"])], str(self.root), None)
        self.assertEqual(([c["id"] for c in run], [c["id"] for c in skipped], unchanged), (["c1"], ["c2"], []))

    def test_changed_only_keeps_cases_with_changed_sources_or_case_file(self):
        self.write("docs/sub/a.md")
        self.write("other/b.md")
        cases = [make_case(), make_case(id="c2", sources=["other/*.md"], file="evals/b.yaml"),
                 make_case(id="c3", sources=["other/*.md"], file="evals/c.yaml")]
        run, _, unchanged = docs_eval.select(cases, str(self.root), {"docs/sub/a.md", "evals/c.yaml"})
        self.assertEqual(([c["id"] for c in run], [c["id"] for c in unchanged]), (["c1", "c3"], ["c2"]))

    def test_without_changed_set_runs_everything(self):
        self.write("docs/a.md")
        run, _, unchanged = docs_eval.select([make_case()], str(self.root), None)
        self.assertEqual((len(run), unchanged), (1, []))


class JudgeTests(unittest.TestCase):
    def test_parses_the_first_json_block(self):
        text = 'Sure:\n```json\n{"points":[true,true],"pass":true,"note":"ok"}\n```'
        self.assertEqual(docs_eval.parse_judge(text), {"pass": True, "note": "ok"})

    def test_a_false_point_fails_even_if_the_judge_says_pass(self):
        self.assertFalse(docs_eval.parse_judge('{"points":[true,false],"pass":true}')["pass"])

    def test_unreadable_output_fails_with_a_note(self):
        for text in ("no json", "{broken", '{"pass": true}', "", None):
            with self.subTest(text=text):
                verdict = docs_eval.parse_judge(text)
                self.assertFalse(verdict["pass"])
                self.assertIn("unreadable", verdict["note"])


class EvaluateTests(unittest.TestCase):
    def test_passes_at_the_threshold_and_sums_cost(self):
        runner = fake_runner([True, False, True])
        result = docs_eval.evaluate(make_case(), cfg(), docs_eval.Budget(2), runner)
        self.assertEqual((result["status"], result["passes"], result["runs"]), ("pass", 2, 3))
        self.assertAlmostEqual(result["cost_usd"], 0.06)
        self.assertEqual(result["tokens"], 3 * (15 + 3))

    def test_fails_below_the_threshold(self):
        result = docs_eval.evaluate(make_case(), cfg(), docs_eval.Budget(2), fake_runner([True, False, False]))
        self.assertEqual((result["status"], result["passes"]), ("fail", 1))

    def test_answer_gets_read_tools_and_judge_gets_none(self):
        runner = fake_runner([True])
        docs_eval.evaluate(make_case(), cfg(runs=1, min_pass=1, model="sonnet", judge_model="haiku"),
                           docs_eval.Budget(2), runner)
        self.assertEqual(runner.calls, [("sonnet", "Read,Grep,Glob"), ("haiku", "")])

    def test_a_failing_call_counts_as_a_failed_run(self):
        def runner(*args):
            raise RuntimeError("boom")

        result = docs_eval.evaluate(make_case(), cfg(), docs_eval.Budget(2), runner)
        self.assertEqual((result["status"], result["passes"], result["runs"]), ("fail", 0, 3))
        self.assertIn("boom", result["note"])

    def test_cost_ceiling_stops_new_calls_and_marks_not_run(self):
        runner = fake_runner([True] * 3, cost=0.5)
        budget = docs_eval.Budget(0.5)
        result = docs_eval.evaluate(make_case(), cfg(), budget, runner)
        self.assertEqual(result["status"], "not-run")
        self.assertTrue(budget.reached)
        self.assertEqual(len(runner.calls), 1)

    def test_run_all_reports_the_ceiling_for_the_remaining_cases(self):
        cases = [make_case(id=f"c{i}") for i in range(3)]
        results, budget = docs_eval.run_all(cases, cfg(parallel=1, runs=1, min_pass=1, max_cost=0.015),
                                            fake_runner([True] * 3, cost=0.01))
        self.assertEqual([r["status"] for r in results], ["pass", "not-run", "not-run"])
        self.assertTrue(budget.reached)


class OutputTests(unittest.TestCase):
    def test_summary_lists_cases_totals_and_ceiling(self):
        budget = docs_eval.Budget(2)
        budget.add(0.5)
        results = [{"id": "a", "area": "x", "status": "pass", "passes": 3, "runs": 3, "cost_usd": 0.5, "note": ""}]
        text = docs_eval.summary(results, [make_case(id="s")], [make_case(id="u")], budget)
        for expected in ("| a | x | pass | 3/3 |", "| s | a | skipped |", "**skipped:** 1", "**unchanged:** 1", "US$ 0.5000"):
            self.assertIn(expected, text)

    def test_config_defaults_and_validation(self):
        values = docs_eval.config({})
        self.assertEqual((values["runs"], values["min_pass"], values["model"], values["max_cost"], values["fail_on_error"]),
                         (3, 2, "haiku", 2.0, False))
        for env in ({"EVAL_RUNS": "0"}, {"EVAL_MAX_COST": "x"}, {"EVAL_RUNS": "1", "EVAL_MIN_PASS": "2"}):
            with self.subTest(env=env), self.assertRaises(SystemExit), mock.patch("builtins.print"):
                docs_eval.config(env)


class MainTests(RepoTests):
    def run_main(self, fail_on_error, verdicts):
        self.write("docs/a.md")
        self.write("evals/a.yaml", "- id: x\n  question: q\n  expected: [p]\n  sources: ['docs/*.md']\n")
        env = {"EVAL_RUNS": "1", "EVAL_MIN_PASS": "1", "EVAL_FAIL_ON_ERROR": fail_on_error,
               "EVAL_OUTPUT_DIR": str(self.root / "out"), "ANTHROPIC_API_KEY": "k"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(docs_eval.os, "getcwd",
                                                                           return_value=str(self.root)), \
                mock.patch.object(docs_eval, "run_claude", fake_runner(verdicts)), mock.patch("builtins.print"):
            docs_eval.main()

    def test_failure_is_informative_without_the_flag(self):
        self.run_main("false", [False])
        report = json.loads((self.root / "out" / "result.json").read_text())
        self.assertEqual(report["results"][0]["status"], "fail")

    def test_failure_exits_non_zero_with_the_flag(self):
        with self.assertRaises(SystemExit):
            self.run_main("true", [False])

    def test_no_cases_directory_is_not_a_failure(self):
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
                docs_eval.os, "getcwd", return_value=str(self.root)), mock.patch("builtins.print"):
            docs_eval.main()


class AnswerTreeTests(unittest.TestCase):
    def test_copy_hides_cases_and_git(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            for rel in ("docs/a.md", "evals/x.yaml", ".git/HEAD", "README.md"):
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text("x", encoding="utf-8")
            tree = docs_eval.answer_tree(root, root / "evals", Path(tmp) / "copy")
            self.assertTrue((tree / "docs/a.md").is_file())
            self.assertTrue((tree / "README.md").is_file())
            self.assertFalse((tree / "evals").exists())
            self.assertFalse((tree / ".git").exists())


if __name__ == "__main__":
    unittest.main()
