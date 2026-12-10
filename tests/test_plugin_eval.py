import os
import unittest
from unittest import mock

from loader import load

plugin_eval = load("plugin-eval/plugin_eval.py")


class PluginEvalTests(unittest.TestCase):
    def test_builds_the_command_with_filters(self):
        args = plugin_eval.command({"EVAL_PLUGIN": "plugins/a", "EVAL_MAX_COST": "2", "EVAL_THRESHOLD": "0.8",
                                    "EVAL_CASE": "smoke-*", "EVAL_TAG": "fast, core", "EVAL_OUTPUT_DIR": "out"})
        self.assertEqual(args, [
            "claude", "plugin", "eval", "plugins/a", "--trust-plugin", "--no-publish", "--keep-temp", "--max-cost-usd", "2",
            "--output-dir", "out", "--report", "out/report.html", "--json", "out/result.json",
            "--ablation", "none", "--runs", "1", "--threshold", "0.8", "--case", "smoke-*", "--tag", "fast", "--tag", "core",
        ])

    def test_defaults_leave_filters_out(self):
        args = plugin_eval.command({"EVAL_MAX_COST": "1.5"})
        self.assertEqual(args[3], ".")
        self.assertNotIn("--threshold", args)
        self.assertNotIn("--tag", args)

    def test_passes_ablation_runs_and_models(self):
        args = plugin_eval.command({"EVAL_MAX_COST": "2", "EVAL_ABLATION": "with-without", "EVAL_RUNS": "3",
                                    "EVAL_MODEL": "sonnet", "EVAL_JUDGE_MODEL": "haiku"})
        self.assertEqual(args[args.index("--ablation") + 1], "with-without")
        self.assertEqual(args[args.index("--runs") + 1], "3")
        self.assertEqual(args[args.index("--model") + 1], "sonnet")
        self.assertEqual(args[args.index("--judge-model") + 1], "haiku")

    def test_empty_models_are_left_out(self):
        args = plugin_eval.command({"EVAL_MAX_COST": "2", "EVAL_MODEL": " "})
        self.assertNotIn("--model", args)
        self.assertNotIn("--judge-model", args)

    def test_rejects_bad_ablation_and_runs(self):
        for env in ({"EVAL_ABLATION": "both"}, {"EVAL_RUNS": "0"}, {"EVAL_RUNS": "x"}):
            with self.subTest(env=env), self.assertRaises(SystemExit), mock.patch("builtins.print"):
                plugin_eval.command({"EVAL_MAX_COST": "2", **env})

    def test_cost_ceiling_is_required(self):
        for cost in ("", "0", "abc"):
            with self.subTest(cost=cost), self.assertRaises(SystemExit), mock.patch("builtins.print"):
                plugin_eval.command({"EVAL_MAX_COST": cost})

    def test_fails_without_credentials_and_never_runs(self):
        with mock.patch.dict(os.environ, {"EVAL_MAX_COST": "2"}, clear=True), \
                mock.patch.object(plugin_eval, "has_suite", return_value=True), \
                mock.patch.object(plugin_eval.subprocess, "run") as run, \
                mock.patch("builtins.print"), self.assertRaises(SystemExit):
            plugin_eval.main()
        run.assert_not_called()

    def test_plugin_without_suite_is_skipped(self):
        with mock.patch.dict(os.environ, {"EVAL_MAX_COST": "2"}, clear=True), \
                mock.patch.object(plugin_eval, "has_suite", return_value=False), \
                mock.patch.object(plugin_eval.subprocess, "run") as run, mock.patch("builtins.print"):
            plugin_eval.main()
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class SuiteTests(unittest.TestCase):
    def test_suite_detection(self):
        import tempfile as _t
        from pathlib import Path as _P
        with _t.TemporaryDirectory() as tmp:
            root = _P(tmp)
            self.assertFalse(plugin_eval.has_suite(tmp))
            (root / "evals" / "a").mkdir(parents=True)
            self.assertFalse(plugin_eval.has_suite(tmp))
            (root / "evals" / "a" / "prompt.md").write_text("x")
            self.assertTrue(plugin_eval.has_suite(tmp))

    def test_manifest_eval_dir(self):
        import json as _j
        import tempfile as _t
        from pathlib import Path as _P
        with _t.TemporaryDirectory() as tmp:
            root = _P(tmp)
            (root / ".claude-plugin").mkdir()
            (root / ".claude-plugin" / "plugin.json").write_text(_j.dumps({"name": "x", "experimental": {"evals": "suite"}}))
            (root / "suite" / "c").mkdir(parents=True)
            (root / "suite" / "c" / "case.yaml").write_text("x")
            self.assertTrue(plugin_eval.has_suite(tmp))
