import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

pr_title = load("pr-title-check/pr_title.py")


def run_main(title, required="true", pattern="") -> dict[str, str]:
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp) / "output"
        env = {"TITLE": title, "REQUIRED": required, "PATTERN": pattern, "GITHUB_OUTPUT": str(output)}
        with mock.patch.dict(os.environ, env), mock.patch("builtins.print"):
            pr_title.main()
        return dict(line.split("=", 1) for line in output.read_text().splitlines())


class ReleaseTypeTests(unittest.TestCase):
    def test_each_type_with_and_without_card(self):
        for kind in ("major", "minor", "patch", "none"):
            with self.subTest(kind=kind):
                self.assertEqual(pr_title.release_type(f"[KTK-143] {kind}: do it"), kind)
                self.assertEqual(pr_title.release_type(f"{kind}: do it"), kind)

    def test_type_is_case_insensitive_and_lowercased(self):
        self.assertEqual(pr_title.release_type("[KTK-1] Minor: Thing"), "minor")

    def test_card_without_space_is_accepted(self):
        self.assertEqual(pr_title.release_type("[KTK-1]patch: x"), "patch")

    def test_squash_suffix_and_body_are_fine(self):
        self.assertEqual(pr_title.release_type("[KTK-1] minor: thing (#12)\n\nbody"), "minor")

    def test_invalid_titles(self):
        for title in ("", "minor", "minor:", "minor:  ", "fix: thing", "[KTK-1] thing", "huge: x",
                      "Merge pull request #3 from a/b", "thing minor: x"):
            with self.subTest(title=title):
                self.assertIsNone(pr_title.release_type(title))

    def test_custom_pattern_needs_a_type_group(self):
        self.assertEqual(pr_title.release_type("feat! major", r"^\w+! (?P<type>major|minor)$"), "major")
        with self.assertRaises(ValueError):
            pr_title.release_type("x", r"^(major)$")


class MainTests(unittest.TestCase):
    def test_valid_title_writes_the_type(self):
        self.assertEqual(run_main("[KTK-1] major: x"), {"type": "major"})

    def test_invalid_title_fails_by_default(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit) as ctx:
            run_main("no type here")
        self.assertEqual(ctx.exception.code, 1)

    def test_not_required_reports_empty_type(self):
        self.assertEqual(run_main("no type here", required="false"), {"type": ""})

    def test_none_is_a_valid_type(self):
        self.assertEqual(run_main("none: docs", required="false"), {"type": "none"})

    def test_invalid_pattern_exits(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            run_main("x", pattern="(")


if __name__ == "__main__":
    unittest.main()
