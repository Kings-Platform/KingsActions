import contextlib
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from loader import load

usage = load("plugin-eval-usage/plugin_eval_usage.py")

RESULT = {
    "schemaVersion": 1, "costUsd": 1.234, "durationSeconds": 95.4, "partial": False,
    "aggregates": {"overallScore": 0.75, "casesPassed": 1, "casesTotal": 2, "meanDelta": 0.1},
    "cases": [
        {"name": "smoke", "aggregates": {"score": 1.0},
         "arms": {"with": [{"error": None}, {"error": None}], "without": [{"error": "boom"}]}},
        {"name": "edge", "aggregates": {"score": 0.5}, "arms": {"with": [{"error": "timeout"}]}},
    ],
}


def run_main(env: dict) -> tuple[str, str, str]:
    with tempfile.TemporaryDirectory() as tmp:
        summary, output = Path(tmp, "summary"), Path(tmp, "output")
        env = {"GITHUB_STEP_SUMMARY": str(summary), "GITHUB_OUTPUT": str(output), **env}
        out = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(out):
            usage.main()
        read = lambda p: p.read_text(encoding="utf-8") if p.exists() else ""
        return out.getvalue(), read(summary), read(output)


def write(tmp: str, data) -> str:
    path = Path(tmp, "result.json")
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


class TokenTests(unittest.TestCase):
    def test_no_token_fields_is_unknown(self):
        self.assertIsNone(usage.tokens_from_result(RESULT))

    def test_sums_runs_in_camel_and_snake_case(self):
        result = {"cases": [{"arms": {"with": [
            {"usage": {"inputTokens": 10, "outputTokens": 5}},
            {"usage": {"input_tokens": 20, "output_tokens": 1, "cache_read_input_tokens": 7,
                       "cache_creation_input_tokens": 3}},
        ]}}]}
        self.assertEqual(usage.tokens_from_result(result),
                         {"input": 30, "output": 6, "cache_read": 7, "cache_write": 3})

    def test_parent_total_is_not_double_counted_with_children(self):
        result = {"totalInputTokens": 100, "totalOutputTokens": 40,
                  "cases": [{"inputTokens": 60, "outputTokens": 20}, {"inputTokens": 40, "outputTokens": 20}]}
        self.assertEqual(usage.tokens_from_result(result),
                         {"input": 100, "output": 40, "cache_read": 0, "cache_write": 0})

    def test_highest_level_wins_per_kind(self):
        result = {"totalInputTokens": 100, "runs": [{"inputTokens": 1, "outputTokens": 2}, {"outputTokens": 3}]}
        self.assertEqual(usage.tokens_from_result(result)["output"], 5)
        self.assertEqual(usage.tokens_from_result(result)["input"], 100)

    def test_total_key_wins_over_plain_at_the_same_node(self):
        self.assertEqual(usage.tokens_from_result({"inputTokens": 5, "TotalInputTokens": 9})["input"], 9)

    def test_ignores_booleans_and_strings(self):
        self.assertIsNone(usage.tokens_from_result({"inputTokens": "10", "outputTokens": True}))


class CostTests(unittest.TestCase):
    def test_top_level_cost(self):
        self.assertEqual(usage.cost_from_result(RESULT), 1.234)

    def test_falls_back_to_run_costs_and_judge_costs(self):
        result = {"cases": [{"arms": {"with": [{"costUsd": 0.5, "judgeCostUsd": 0.1}, {"judgeCostUsd": 0.2}]}}]}
        self.assertAlmostEqual(usage.cost_from_result(result), 0.7)

    def test_no_cost_anywhere(self):
        self.assertIsNone(usage.cost_from_result({"cases": []}))


class TranscriptTests(unittest.TestCase):
    def line(self, message_id, **tokens):
        return json.dumps({"type": "assistant", "message": {"id": message_id, "usage": tokens}})

    def test_sums_usage_once_per_message_and_skips_old_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            new = Path(tmp, "p", "new.jsonl")
            new.parent.mkdir()
            new.write_text("\n".join([
                self.line("a", input_tokens=10, output_tokens=2),
                self.line("a", input_tokens=10, output_tokens=2),
                self.line("b", input_tokens=5, output_tokens=1, cache_read_input_tokens=100,
                          cache_creation_input_tokens=50),
                "not json", json.dumps({"type": "user"}),
            ]), encoding="utf-8")
            old = Path(tmp, "old.jsonl")
            old.write_text(self.line("c", input_tokens=999), encoding="utf-8")
            os.utime(old, (1, 1))
            tokens = usage.tokens_from_transcripts([Path(tmp)], since=time.time() - 60)
        self.assertEqual(tokens, {"input": 15, "output": 3, "cache_read": 100, "cache_write": 50})

    def test_missing_or_empty_dirs_give_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(usage.tokens_from_transcripts([Path(tmp, "nope"), Path(tmp)], 0))


class FormatTests(unittest.TestCase):
    def test_annotation_with_tokens(self):
        tokens = {"input": 1234567, "output": 2000, "cache_read": 30000, "cache_write": 400}
        self.assertEqual(usage.annotation(tokens, 1.234, {}),
                         "1,266,967 tokens used (input 1,234,567 · output 2,000 · cache read 30,000 · "
                         "cache write 400) ≈ US$ 1.23")

    def test_annotation_without_tokens_and_partial(self):
        self.assertEqual(usage.annotation(None, 2.0, {"partial": True, "partialReason": "cost_ceiling"}),
                         "Token count not reported · ≈ US$ 2.00 (stopped: cost_ceiling)")

    def test_summary_table(self):
        text = usage.summary(None, 1.234, RESULT)
        self.assertIn("| smoke | 1.00 | 3 | 1 |", text)
        self.assertIn("| edge | 0.50 | 1 | 1 |", text)
        self.assertIn("| **Total** | not reported by this Claude Code version | ≈ US$ 1.23 | |", text)
        self.assertIn("Overall score: 0.75 (1/2 cases passed)", text)
        self.assertIn("Duration: 95 s", text)


class MainTests(unittest.TestCase):
    def test_missing_result_warns_and_does_not_fail(self):
        stdout, summary, output = run_main({"USAGE_RESULT": "/nonexistent/result.json"})
        self.assertIn("::warning title=Eval usage::no eval result to measure", stdout)
        self.assertEqual((summary, output), ("", ""))

    def test_invalid_json_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "result.json")
            path.write_text("{", encoding="utf-8")
            stdout, _, _ = run_main({"USAGE_RESULT": str(path)})
        self.assertIn("no eval result to measure", stdout)

    def test_full_run_without_tokens(self):
        with tempfile.TemporaryDirectory() as tmp:
            stdout, summary, output = run_main({"USAGE_RESULT": write(tmp, RESULT)})
        self.assertIn("::notice title=Eval usage::Token count not reported · ≈ US$ 1.23", stdout)
        self.assertIn("| smoke |", summary)
        self.assertEqual(output, "tokens=\ncost-usd=1.2340\n")

    def test_full_run_with_transcript_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            transcripts = Path(tmp, "t")
            transcripts.mkdir()
            Path(transcripts, "s.jsonl").write_text(
                json.dumps({"message": {"id": "m", "usage": {"input_tokens": 1000, "output_tokens": 500}}}),
                encoding="utf-8")
            stdout, _, output = run_main({"USAGE_RESULT": write(tmp, RESULT), "USAGE_TRANSCRIPTS_DIR": f"\n{transcripts}\n",
                                          "USAGE_SINCE": str(int(time.time()) - 60)})
        self.assertIn("1,500 tokens used (input 1,000 · output 500 · cache read 0 · cache write 0)", stdout)
        self.assertIn("tokens=1500\n", output)

    def test_result_tokens_win_over_transcripts(self):
        with tempfile.TemporaryDirectory() as tmp:
            stdout, _, _ = run_main({"USAGE_RESULT": write(tmp, {**RESULT, "totalInputTokens": 7}),
                                     "USAGE_TRANSCRIPTS_DIR": tmp})
        self.assertIn("7 tokens used", stdout)

    def test_unexpected_shape_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            stdout, _, _ = run_main({"USAGE_RESULT": write(tmp, [1, 2])})
        self.assertIn("::warning", stdout)


if __name__ == "__main__":
    unittest.main()


class TracePathTests(unittest.TestCase):
    def test_tokens_come_from_each_runs_trace(self):
        import json as _json
        import tempfile as _tempfile
        from pathlib import Path as _Path
        with _tempfile.TemporaryDirectory() as tmp:
            first, second = _Path(tmp) / "a.jsonl", _Path(tmp) / "b.jsonl"
            record = {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 1}
            first.write_text("\n".join(_json.dumps(line) for line in [
                {"type": "assistant", "message": {"id": "m1", "usage": record}},
                {"type": "assistant", "message": {"id": "m1", "usage": record}},
                {"type": "assistant", "message": {"id": "m2", "usage": record}},
            ]))
            second.write_text("\n".join(_json.dumps(line) for line in [
                {"type": "assistant", "message": {"id": "x", "usage": record}},
                {"type": "result", "usage": {"input_tokens": 7, "output_tokens": 3}},
            ]))
            result = {"cases": [{"arms": {"with": [{"tracePath": str(first)}, {"tracePath": str(second)}]}}]}
            tokens = usage.tokens_from_traces(result)
        self.assertEqual(tokens["input"], 27)
        self.assertEqual(tokens["output"], 13)

    def test_missing_trace_files_mean_unknown(self):
        self.assertIsNone(usage.tokens_from_traces({"cases": [{"arms": {"with": [{"tracePath": "/nope.jsonl"}]}}]}))
