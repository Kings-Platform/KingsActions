import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

releases_file = load("releases-file/releases_file.py")


class ReleasesFileTests(unittest.TestCase):
    def run_main(self, existing=None, **env):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "RELEASES.md"
            if existing is not None:
                path.write_text(existing)
            base = {"RELEASES_PATH": str(path), "GITHUB_REPOSITORY": "o/r", "RELEASE_DATE": "2026-12-10"}
            with mock.patch.dict(os.environ, {**base, **env}, clear=True), mock.patch("builtins.print"):
                releases_file.main()
            return path.read_text()

    def test_creates_the_file_with_the_table(self):
        text = self.run_main(RELEASE_NAME="beta", RELEASE_VERSION="1.0.0-b")
        self.assertTrue(text.startswith("# Releases\n"))
        self.assertIn("| beta | 1.0.0-b | 2026-12-10 | [1.0.0-b](https://github.com/o/r/releases/tag/1.0.0-b) |", text)

    def test_replaces_the_row_and_keeps_others_sorted(self):
        first = self.run_main(RELEASE_NAME="beta", RELEASE_VERSION="1.0.0-b")
        second = self.run_main(first, RELEASE_NAME="alpha", RELEASE_VERSION="0.1.0-a")
        third = self.run_main(second, RELEASE_NAME="beta", RELEASE_VERSION="1.1.0-b", RELEASE_URL="https://x/y")
        rows = [line for line in third.splitlines() if line.startswith("| ") and "Name" not in line]
        self.assertEqual(rows, [
            "| alpha | 0.1.0-a | 2026-12-10 | [0.1.0-a](https://github.com/o/r/releases/tag/0.1.0-a) |",
            "| beta | 1.1.0-b | 2026-12-10 | [1.1.0-b](https://x/y) |",
        ])

    def test_keeps_text_around_the_table(self):
        existing = "# Releases\n\nIntro.\n\n| Name | Version | Date | Release |\n|---|---|---|---|\n| a | 1 | d | l |\n\n## Notes\n\nKeep me.\n"
        text = self.run_main(existing, RELEASE_NAME="b", RELEASE_VERSION="2.0.0-b")
        self.assertIn("Intro.", text)
        self.assertTrue(text.endswith("## Notes\n\nKeep me.\n"))
        self.assertIn("| a | 1 | d | l |\n| b | 2.0.0-b |", text)

    def test_adds_the_table_to_a_file_without_one(self):
        text = self.run_main("# Changelog\n\nSomething.\n", RELEASE_NAME="a", RELEASE_VERSION="1.0.0")
        self.assertTrue(text.startswith("# Changelog\n\nSomething.\n\n| Name |"))

    def test_pipes_are_escaped(self):
        text = self.run_main(RELEASE_NAME="a|b", RELEASE_VERSION="1.0.0")
        self.assertIn("| a\\|b | 1.0.0 |", text)

    def test_name_and_version_are_required(self):
        with self.assertRaises(SystemExit):
            self.run_main(RELEASE_NAME="", RELEASE_VERSION="1.0.0")


if __name__ == "__main__":
    unittest.main()
