import unittest

from loader import load

badge_update = load("git/badge-update/badge_update.py")

README = (
    "![Version](https://img.shields.io/badge/version-1.0.0-blue)\n"
    "[Release](https://github.com/org/repo/releases/tag/1.0.0)\n"
)


class UpdateReadmeTests(unittest.TestCase):
    def test_rewrites_badge_and_link_with_the_given_color(self):
        text, badges, links = badge_update.update_readme(README, "2.0.0", "orange", "")
        self.assertIn("badge/version-2.0.0-orange)", text)
        self.assertIn("releases/tag/2.0.0)", text)
        self.assertEqual((badges, links), (1, 1))

    def test_matches_any_existing_color(self):
        for color in ("blue", "brightgreen", "ff8800"):
            source = f"img.shields.io/badge/version-1.0.0-{color}"
            text, badges, _ = badge_update.update_readme(source, "1.1.0", "red", "")
            self.assertEqual((text, badges), ("img.shields.io/badge/version-1.1.0-red", 1))

    def test_tag_prefix_is_replaced_not_duplicated(self):
        source = "releases/tag/v1.0.0"
        text, _, links = badge_update.update_readme(source, "1.1.0", "orange", "v")
        self.assertEqual((text, links), ("releases/tag/v1.1.0", 1))

    def test_tag_prefix_is_added_to_a_bare_link(self):
        text, _, _ = badge_update.update_readme("releases/tag/1.0.0", "1.1.0", "orange", "v")
        self.assertEqual(text, "releases/tag/v1.1.0")

    def test_nothing_to_update_returns_zero_counts(self):
        text, badges, links = badge_update.update_readme("# Title", "1.0.0", "orange", "")
        self.assertEqual((text, badges, links), ("# Title", 0, 0))


if __name__ == "__main__":
    unittest.main()
