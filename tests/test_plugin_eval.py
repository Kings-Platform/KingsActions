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
            "claude", "plugin", "eval", "plugins/a", "--trust-plugin", "--no-publish", "--max-cost-usd", "2",
            "--output-dir", "out", "--report", "out/report.html", "--json", "out/result.json",
            "--threshold", "0.8", "--case", "smoke-*", "--tag", "fast", "--tag", "core",
        ])

    def test_defaults_leave_filters_out(self):
        args = plugin_eval.command({"EVAL_MAX_COST": "1.5"})
        self.assertEqual(args[3], ".")
        self.assertNotIn("--threshold", args)
        self.assertNotIn("--tag", args)

    def test_cost_ceiling_is_required(self):
        for cost in ("", "0", "abc"):
            with self.subTest(cost=cost), self.assertRaises(SystemExit), mock.patch("builtins.print"):
                plugin_eval.command({"EVAL_MAX_COST": cost})

    def test_fails_without_credentials_and_never_runs(self):
        with mock.patch.dict(os.environ, {"EVAL_MAX_COST": "2"}, clear=True), \
                mock.patch.object(plugin_eval.subprocess, "run") as run, \
                mock.patch("builtins.print"), self.assertRaises(SystemExit):
            plugin_eval.main()
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
