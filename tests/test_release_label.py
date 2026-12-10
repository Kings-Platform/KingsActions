import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

release_label = load("release-label/release_label.py")


def run_main(labels) -> dict[str, str]:
    """Runs main() with the given labels and returns what it wrote to GITHUB_OUTPUT."""
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp) / "output"
        env = {"LABELS": json.dumps(labels), "GITHUB_OUTPUT": str(output)}
        with mock.patch.dict(os.environ, env):
            release_label.main()
        return dict(line.split("=", 1) for line in output.read_text().splitlines())


class ReleaseLabelTests(unittest.TestCase):
    def test_defaults_to_patch(self):
        self.assertEqual(run_main([]), {"bump": "patch", "skip": "false"})

    def test_unrelated_labels_default_to_patch(self):
        self.assertEqual(run_main(["ci", "bug"]), {"bump": "patch", "skip": "false"})

    def test_each_release_label(self):
        for bump in ("major", "minor", "patch"):
            with self.subTest(bump=bump):
                self.assertEqual(run_main([f"release:{bump}", "ci"]), {"bump": bump, "skip": "false"})

    def test_no_release_skips(self):
        self.assertEqual(run_main(["no-release"])["skip"], "true")

    def test_two_release_labels_is_an_error(self):
        with self.assertRaises(SystemExit) as ctx:
            run_main(["release:major", "release:minor"])
        self.assertEqual(ctx.exception.code, 1)


if __name__ == "__main__":
    unittest.main()
