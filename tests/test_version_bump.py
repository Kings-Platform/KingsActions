import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

version_bump = load("version-bump/version_bump.py")


def completed(stdout="", returncode=0, stderr=""):
    return mock.Mock(stdout=stdout, returncode=returncode, stderr=stderr)


def releases(*tags):
    return completed(json.dumps([{"tagName": tag} for tag in tags]))


class LatestReleasedVersionTests(unittest.TestCase):
    def latest(self, result, prefix="v"):
        with mock.patch.object(version_bump.subprocess, "run", return_value=result):
            return version_bump.latest_released_version(prefix)

    def test_picks_highest_version_numerically(self):
        self.assertEqual(self.latest(releases("v1.2.0", "v1.10.0", "v1.9.9")), (1, 10, 0))

    def test_no_releases_is_zero(self):
        self.assertEqual(self.latest(releases()), (0, 0, 0))

    def test_prefix_and_v_compare_together(self):
        self.assertEqual(self.latest(releases("app-1.0.0", "v2.0.0"), prefix="app-"), (2, 0, 0))

    def test_empty_prefix_accepts_bare_versions(self):
        self.assertEqual(self.latest(releases("3.1.4", "1.0.0"), prefix=""), (3, 1, 4))

    def test_ignores_major_tags_and_dev_pre_releases(self):
        result = releases("v9", "v1", "v5.0.1-dev.12", "v1.0.0-rc1", "v1.2.3")
        self.assertEqual(self.latest(result), (1, 2, 3))

    def test_gh_failure_exits(self):
        with self.assertRaises(SystemExit):
            self.latest(completed(returncode=1, stderr="boom"))


class BumpedTests(unittest.TestCase):
    def test_major(self):
        self.assertEqual(version_bump.bumped((1, 2, 3), "major"), "2.0.0")

    def test_minor(self):
        self.assertEqual(version_bump.bumped((1, 2, 3), "minor"), "1.3.0")

    def test_patch(self):
        self.assertEqual(version_bump.bumped((1, 2, 3), "patch"), "1.2.4")

    def test_from_zero(self):
        self.assertEqual(version_bump.bumped((0, 0, 0), "minor"), "0.1.0")


LS_REMOTE = "\n".join([
    "aaa111\trefs/tags/v1.4.0",
    "bbb222\trefs/tags/v1.5.0",
    "bbb222\trefs/tags/v1.5.1",
    "ccc333\trefs/tags/v1",
    "ddd444\trefs/tags/v2",
    "ccc333\trefs/tags/v1^{}",
    "eee555\trefs/tags/v2.0.0",
    "eee555\trefs/tags/v2.0.1-dev.7",
])


class VersionTaggedAtTests(unittest.TestCase):
    def tagged(self, sha, stdout=LS_REMOTE, prefix="v", returncode=0):
        result = completed(stdout, returncode=returncode, stderr="boom")
        with mock.patch.object(version_bump.subprocess, "run", return_value=result):
            return version_bump.version_tagged_at(sha, prefix)

    def test_finds_the_version_tag_of_the_commit(self):
        self.assertEqual(self.tagged("eee555"), (2, 0, 0))

    def test_highest_when_a_commit_has_two_version_tags(self):
        self.assertEqual(self.tagged("bbb222"), (1, 5, 1))

    def test_major_tags_do_not_count(self):
        self.assertIsNone(self.tagged("ccc333"))
        self.assertIsNone(self.tagged("ddd444"))

    def test_untagged_commit(self):
        self.assertIsNone(self.tagged("fff666"))

    def test_annotated_tag_is_matched_by_its_peeled_commit(self):
        self.assertEqual(self.tagged("abc", "tagobj\trefs/tags/v3.0.0\nabc\trefs/tags/v3.0.0^{}"), (3, 0, 0))

    def test_ls_remote_failure_exits(self):
        with self.assertRaises(SystemExit):
            self.tagged("eee555", returncode=1)


class MainTests(unittest.TestCase):
    def run_main(self, env, result_tags=("v1.5.1", "v1.5.0"), tagged=None):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "output"
            with mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(output), **env}, clear=True), \
                    mock.patch.object(version_bump.subprocess, "run", return_value=releases(*result_tags)), \
                    mock.patch.object(version_bump, "version_tagged_at", return_value=tagged), \
                    mock.patch("builtins.print"):
                version_bump.main()
            return dict(line.split("=", 1) for line in output.read_text().splitlines())

    def test_invalid_bump_exits(self):
        with mock.patch.dict(os.environ, {"BUMP": "huge"}), self.assertRaises(SystemExit):
            version_bump.main()

    def test_major_from_the_latest_tag(self):
        self.assertEqual(self.run_main({"BUMP": "major", "TAG_PREFIX": "v"}), {"version": "2.0.0", "reused": "false"})

    def test_reuses_the_version_already_on_the_commit(self):
        out = self.run_main({"BUMP": "major", "TAG_PREFIX": "v", "SHA": "abc"}, tagged=(1, 5, 2))
        self.assertEqual(out, {"version": "1.5.2", "reused": "true"})

    def test_suffix_keeps_its_own_sequence(self):
        tags = ("v3.0.0", "1.4.0-ab", "1.4.1-ab", "7.0.0-cd", "2.0.0-abc")
        self.assertEqual(self.run_main({"BUMP": "minor", "TAG_SUFFIX": "-ab"}, result_tags=tags)["version"], "1.5.0")

    def test_without_suffix_suffixed_tags_are_ignored(self):
        self.assertEqual(self.run_main({"BUMP": "patch", "TAG_PREFIX": "v"}, result_tags=("v1.0.0", "9.0.0-ab"))["version"], "1.0.1")

    def test_first_release_of_a_suffix_starts_from_zero(self):
        self.assertEqual(self.run_main({"BUMP": "minor", "TAG_SUFFIX": "-ab"}, result_tags=("v1.0.0",))["version"], "0.1.0")

    def test_tag_on_the_commit_only_counts_with_the_same_suffix(self):
        pattern = version_bump.tag_pattern("", "-ab")
        self.assertIsNotNone(pattern.fullmatch("1.2.3-ab"))
        self.assertIsNone(pattern.fullmatch("1.2.3-cd"))
        self.assertIsNone(pattern.fullmatch("1.2.3"))

    def test_lists_only_published_releases(self):
        with mock.patch.object(version_bump.subprocess, "run", return_value=releases("v1.0.0")) as run:
            version_bump.latest_released_version("v")
        self.assertIn("--exclude-drafts", run.call_args[0][0])
        self.assertIn("--exclude-pre-releases", run.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
