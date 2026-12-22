import os
import tempfile
import unittest
from unittest import mock

from loader import load

release = load("git/release-publish/release.py")


class AssetListTests(unittest.TestCase):
    def test_empty_means_no_asset(self):
        self.assertEqual(release.asset_list(""), [])

    def test_single_path_is_a_list_of_one(self):
        self.assertEqual(release.asset_list("dist/App.zip"), ["dist/App.zip"])

    def test_newline_list_skips_blank_lines_and_whitespace(self):
        self.assertEqual(release.asset_list("a.zip\n\n  latest.json \n"), ["a.zip", "latest.json"])


class MainUploadTests(unittest.TestCase):
    def run_main(self, asset_path: str) -> list:
        env = {"RELEASE_VERSION": "1.0.0", "RELEASE_ASSET_PATH": asset_path, "RELEASE_NOTES": "notes"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(release, "release_exists", return_value=True), \
                mock.patch.object(release, "gh") as gh:
            release.main()
        return [call.args for call in gh.call_args_list]

    def test_all_assets_go_in_one_upload(self):
        calls = self.run_main("a.zip\nlatest.json")
        self.assertIn(("release", "upload", "1.0.0", "a.zip", "latest.json", "--clobber"), calls)

    def test_single_asset_unchanged(self):
        calls = self.run_main("a.zip")
        self.assertIn(("release", "upload", "1.0.0", "a.zip", "--clobber"), calls)

    def test_no_asset_no_upload(self):
        self.assertFalse([c for c in self.run_main("") if c[:2] == ("release", "upload")])


class CreatedOutputTests(unittest.TestCase):
    def created_output(self, exists: bool) -> str:
        with tempfile.NamedTemporaryFile("r+") as out:
            env = {"RELEASE_VERSION": "1.0.0", "RELEASE_NOTES": "notes", "GITHUB_OUTPUT": out.name}
            with mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(release, "release_exists", return_value=exists), \
                    mock.patch.object(release, "gh"):
                release.main()
            return out.read()

    def test_a_new_release_is_reported_as_created(self):
        self.assertEqual(self.created_output(False), "created=true\n")

    def test_a_reused_release_is_not_reported_as_created(self):
        self.assertEqual(self.created_output(True), "created=false\n")


class FooterTests(unittest.TestCase):
    def written_notes(self, *, notes: str = "", body: str | None = None, footer: str = "[Docs](u)") -> list[str]:
        """The notes this run leaves on a new release, in the order they are written."""
        env = {"RELEASE_VERSION": "1.0.0", "RELEASE_NOTES": notes, "RELEASE_FOOTER": footer}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(release, "release_exists", return_value=False), \
                mock.patch.object(release, "current_notes", return_value=notes), \
                mock.patch.object(release, "pr_body_for_current_commit", return_value=body), \
                mock.patch.object(release, "gh") as gh:
            release.main()
        return [call.args[call.args.index("--notes") + 1] for call in gh.call_args_list if "--notes" in call.args]

    def test_it_follows_the_given_notes(self):
        self.assertEqual(self.written_notes(notes="Fixes\n"), ["Fixes\n\n[Docs](u)"])

    def test_it_follows_the_pull_request_body(self):
        self.assertEqual(self.written_notes(body="Body"), ["", "Body\n\n[Docs](u)"])

    def test_it_stands_alone_without_a_pull_request(self):
        self.assertEqual(self.written_notes(), ["", "[Docs](u)"])

    def test_without_a_footer_the_notes_are_unchanged(self):
        self.assertEqual(self.written_notes(body="Body\n", footer=""), ["", "Body\n"])
        self.assertEqual(self.written_notes(footer=""), [""])


if __name__ == "__main__":
    unittest.main()
