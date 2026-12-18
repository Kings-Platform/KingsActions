import unittest
from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "code-standardize.yml"


class CodeStandardizeTests(unittest.TestCase):
    def test_the_commit_never_skips_ci(self):
        # The commit can become a PR head: with [skip ci] no required check is ever created there.
        steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["standardize"]["steps"]
        message = next(s for s in steps if s.get("name") == "commit-bot")["with"]["message"]
        self.assertNotIn("skip ci", message.lower())
        self.assertNotIn("ci skip", message.lower())


if __name__ == "__main__":
    unittest.main()
