"""The diagram of the changed workflows never fails a run that is not a pull request."""

import unittest
from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "actions-flow-diff.yml"


class ActionsFlowDiffTest(unittest.TestCase):
    def test_the_job_runs_only_on_a_pull_request(self):
        workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))

        self.assertEqual(
            workflow["jobs"]["comment"]["if"], "${{ github.event_name == 'pull_request' }}"
        )


if __name__ == "__main__":
    unittest.main()
