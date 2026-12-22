"""The last job of the PR pipelines, which merges a CI-only pull request."""

import unittest
from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def load(name):
    return yaml.safe_load((WORKFLOWS / f"{name}.yml").read_text(encoding="utf-8"))


CONDITION = "${{ !cancelled() && needs.result.result == 'success' && github.event_name == 'pull_request' }}"


class SelfUpdateTests(unittest.TestCase):
    def test_nothing_runs_without_the_bot(self):
        job = load("self-update")["jobs"]["merge"]

        self.assertEqual(
            job["env"]["HAS_BOT"],
            "${{ secrets.actions-bot-private-key != '' && vars.KINGS_ACTIONS_BOT_CLIENT_ID != '' }}",
        )
        for step in job["steps"]:
            with self.subTest(step=step["name"]):
                self.assertEqual(step["if"], "${{ env.HAS_BOT == 'true' }}")

    def test_only_a_pull_request_of_the_kings_agent_is_merged_with_the_bot_token(self):
        bot, merge = load("self-update")["jobs"]["merge"]["steps"]

        self.assertEqual(
            merge["with"],
            {
                "pr-number": "${{ github.event.pull_request.number }}",
                "allowed-authors": "kings-agent[bot]",
                "allowed-paths": "${{ inputs.workflows-only && '.github/workflows/' || '.github/' }}",
                "github-token": "${{ steps.bot.outputs.token }}",
            },
        )
        self.assertEqual(bot["id"], "bot")
        self.assertEqual(bot["with"]["pull-requests"], "write")

    def test_the_whole_github_folder_is_the_default(self):
        option = load("self-update")[True]["workflow_call"]["inputs"]["workflows-only"]

        self.assertFalse(option["required"])
        self.assertIs(option["default"], False)

    def test_the_pipelines_call_it_only_after_a_green_result_of_a_pull_request(self):
        for name in ("plugin-pipeline", "scripts-pipeline"):
            with self.subTest(pipeline=name):
                workflow = load(name)
                secret = workflow[True]["workflow_call"]["secrets"]["actions-bot-private-key"]

                self.assertFalse(secret["required"])
                self.assertEqual(
                    workflow["jobs"]["self-update"],
                    {
                        "name": "Self-update",
                        "needs": ["result"],
                        "if": CONDITION,
                        "permissions": {},
                        "uses": "Kings-Platform/KingsActions/.github/workflows/self-update.yml@v2",
                        "secrets": {"actions-bot-private-key": "${{ secrets.actions-bot-private-key }}"},
                    },
                )


if __name__ == "__main__":
    unittest.main()
