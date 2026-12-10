import os
import unittest
from unittest import mock

from loader import load

tag_delete = load("git/tag-delete/tag_delete.py")


class TestTagNameTests(unittest.TestCase):
    def test_default_pattern(self):
        self.assertEqual(tag_delete.test_tag_name("1.1.0", "{major}.{minor}-Test"), "1.1-Test")

    def test_custom_pattern_with_patch(self):
        self.assertEqual(tag_delete.test_tag_name("2.3.4", "v{major}.{minor}.{patch}-rc"), "v2.3.4-rc")

    def test_short_version_defaults_missing_parts_to_zero(self):
        self.assertEqual(tag_delete.test_tag_name("2", "{major}.{minor}.{patch}"), "2.0.0")


class MainTests(unittest.TestCase):
    def run_main(self, pattern, returncode=0):
        env = {"TEST_TAG_PATTERN": pattern, "GITHUB_REPOSITORY": "org/repo"}
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(tag_delete.sys, "argv", ["tag_delete.py", "1.1.0"]), \
                mock.patch.object(tag_delete.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=returncode)
            tag_delete.main()
        return run

    def test_deletes_the_ref_of_the_resolved_tag(self):
        run = self.run_main("{major}.{minor}-Test")
        run.assert_called_once()
        self.assertIn("repos/org/repo/git/refs/tags/1.1-Test", run.call_args.args[0])

    def test_empty_pattern_deletes_nothing(self):
        self.run_main("").assert_not_called()

    def test_missing_tag_is_not_an_error(self):
        self.run_main("{major}.{minor}-Test", returncode=1)


if __name__ == "__main__":
    unittest.main()
