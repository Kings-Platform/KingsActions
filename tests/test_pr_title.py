import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

pr_title = load("pr-title-check/pr_title.py")


def run_main(title, required="true", pattern="", none_keyword="") -> dict[str, str]:
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp) / "output"
        env = {"TITLE": title, "REQUIRED": required, "PATTERN": pattern, "NONE_KEYWORD": none_keyword, "GITHUB_OUTPUT": str(output)}
        with mock.patch.dict(os.environ, env), mock.patch("builtins.print"):
            pr_title.main()
        return dict(line.split("=", 1) for line in output.read_text().splitlines())


class ReleaseTypeTests(unittest.TestCase):
    def test_each_type_with_and_without_card(self):
        for kind in ("major", "minor", "patch", "none"):
            with self.subTest(kind=kind):
                self.assertEqual(pr_title.release_type(f"[KTK-143][{kind.upper()}] Do it"), kind)
                self.assertEqual(pr_title.release_type(f"[{kind.upper()}] Do it"), kind)

    def test_match_is_case_insensitive(self):
        self.assertEqual(pr_title.release_type("[ktk-1][Minor] Thing"), "minor")

    def test_squash_suffix_and_body_are_fine(self):
        self.assertEqual(pr_title.release_type("[KTK-1][MINOR] Thing (#12)\n\nbody"), "minor")

    def test_card_with_digits_in_the_prefix(self):
        self.assertEqual(pr_title.release_type("[AB2-10][PATCH] x"), "patch")

    def test_invalid_titles(self):
        for title in ("", "[MINOR]", "[MINOR]  ", "[MINOR]Thing", "minor: thing", "[KTK-1] Thing", "[HUGE] x",
                      "[KTK-1] [MINOR] x", "[MINOR][KTK-1] x", "Merge pull request #3 from a/b", "x [MINOR] y"):
            with self.subTest(title=title):
                self.assertIsNone(pr_title.release_type(title))

    def test_none_keyword_is_configurable(self):
        self.assertEqual(pr_title.release_type("[KTK-1][NO-VER] Docs", none_keyword="NO-VER"), "none")
        self.assertIsNone(pr_title.release_type("[KTK-1][NONE] Docs", none_keyword="NO-VER"))

    def test_none_keyword_is_escaped(self):
        self.assertIsNone(pr_title.release_type("[KTK-1][NOXVER] Docs", none_keyword="NO.VER"))

    def test_custom_pattern_needs_a_type_group(self):
        self.assertEqual(pr_title.release_type("feat! major", r"^\w+! (?P<type>major|minor)$"), "major")
        with self.assertRaises(ValueError):
            pr_title.release_type("x", r"^(major)$")

    def test_custom_pattern_with_the_none_keyword(self):
        self.assertEqual(pr_title.release_type("skip: docs", r"^(?P<type>\w+): \S", "SKIP"), "none")


class MainTests(unittest.TestCase):
    def test_valid_title_writes_the_type(self):
        self.assertEqual(run_main("[KTK-1][MAJOR] x"), {"type": "major"})

    def test_invalid_title_fails_by_default(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit) as ctx:
            run_main("no type here")
        self.assertEqual(ctx.exception.code, 1)

    def test_not_required_reports_empty_type(self):
        self.assertEqual(run_main("no type here", required="false"), {"type": ""})

    def test_none_is_a_valid_type(self):
        self.assertEqual(run_main("[NONE] docs", required="false"), {"type": "none"})

    def test_none_keyword_input(self):
        self.assertEqual(run_main("[KTK-1][NO-VER] docs", none_keyword="NO-VER"), {"type": "none"})

    def test_invalid_pattern_exits(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            run_main("x", pattern="(")


if __name__ == "__main__":
    unittest.main()
