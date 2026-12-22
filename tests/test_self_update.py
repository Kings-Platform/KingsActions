"""The last job of the PR pipelines, which merges a CI-only pull request."""

import unittest
from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def load(name):
    return yaml.safe_load((WORKFLOWS / f"{name}.yml").read_text(encoding="utf-8"))


class SelfUpdateTests(unittest.TestCase):
    def test_nothing_runs_without_the_bot_key(self):
        job = load("self-update")["jobs"]["merge"]

        self.assertEqual(job["env"]["HAS_KEY"], "${{ secrets.actions-bot-private-key != '' }}")
        for step in job["steps"]:
            with self.subTest(step=step["name"]):
                self.assertEqual(step["if"], "${{ env.HAS_KEY == 'true' }}")

    def test_only_the_kings_agent_is_merged_and_with_the_bot_token(self):
        bot, merge = load("self-update")["jobs"]["merge"]["steps"]

        self.assertEqual(merge["with"]["allowed-authors"], "kings-agent[bot]")
        self.assertEqual(merge["with"]["github-token"], f"${{{{ steps.{bot['id']}.outputs.token }}}}")
        self.assertEqual(bot["with"]["pull-requests"], "write")

    def test_the_pipelines_call_it_only_after_a_green_result_of_a_pull_request(self):
        for name in ("plugin-pipeline", "scripts-pipeline"):
            with self.subTest(pipeline=name):
                workflow = load(name)
                job = workflow["jobs"]["self-update"]
                secret = workflow[True]["workflow_call"]["secrets"]["actions-bot-private-key"]

                self.assertEqual(job["needs"], ["result"])
                self.assertIn("github.event_name == 'pull_request'", job["if"])
                self.assertFalse(secret["required"])
                self.assertEqual(job["permissions"], {})

    def test_a_skipped_eval_does_not_skip_it(self):
        condition = load("plugin-pipeline")["jobs"]["self-update"]["if"]

        self.assertIn("always() && needs.result.result == 'success'", condition)


if __name__ == "__main__":
    unittest.main()
