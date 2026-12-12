import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

dev_version = load("dev-version/dev_version.py")


def completed(stdout="", returncode=0, stderr=""):
    return mock.Mock(stdout=stdout, returncode=returncode, stderr=stderr)


class DevVersionsTests(unittest.TestCase):
    def test_all_forms_from_the_next_version(self):
        self.assertEqual(
            dev_version.dev_versions((5, 2, 0), "17"),
            {
                "version": "5.2.0",
                "next": "5.2.1",
                "tag": "5.2.1-dev.17",
                "python": "5.2.1.dev17",
                "numeric": "5.2.1.17",
            },
        )

    def test_no_release_starts_at_0_0_1(self):
        self.assertEqual(dev_version.dev_versions((0, 0, 0), "1")["tag"], "0.0.1-dev.1")

    def test_dev_build_sorts_between_last_release_and_next(self):
        # SemVer: a pre-release is lower than its own release and higher than the previous one.
        self.assertTrue((1, 2, 3) < (1, 2, 4))
        self.assertEqual(dev_version.dev_versions((1, 2, 3), "9")["next"], "1.2.4")

    def test_bump_minor_resets_patch(self):
        self.assertEqual(dev_version.dev_versions((1, 2, 3), "4", "minor")["tag"], "1.3.0-dev.4")

    def test_bump_major_resets_minor_and_patch(self):
        out = dev_version.dev_versions((1, 2, 3), "4", "major")
        self.assertEqual((out["tag"], out["python"], out["numeric"]), ("2.0.0-dev.4", "2.0.0.dev4", "2.0.0.4"))

    def test_bump_major_without_release_is_1_0_0(self):
        self.assertEqual(dev_version.dev_versions((0, 0, 0), "1", "major")["tag"], "1.0.0-dev.1")


class LatestTaggedVersionTests(unittest.TestCase):
    def latest(self, *tags, prefix=""):
        with mock.patch.object(dev_version.subprocess, "run", return_value=completed("\n".join(tags))):
            return dev_version.latest_tagged_version(prefix)

    def test_picks_highest_numerically(self):
        self.assertEqual(self.latest("1.2.0", "1.10.0", "1.9.9"), (1, 10, 0))

    def test_ignores_pre_release_and_suffixed_tags(self):
        self.assertEqual(self.latest("1.2.3", "1.2.4-dev.7", "1.3.0-rc1", "v9", "1.2.4.5-SNAPSHOT"), (1, 2, 3))

    def test_prefix_is_literal(self):
        self.assertEqual(self.latest("v2.0.0", "1.0.0", "2.5.0", prefix="v"), (2, 0, 0))

    def test_no_tags_is_zero(self):
        # No local tags: the remote is asked, and it has none either.
        self.assertEqual(self.latest(), (0, 0, 0))

    def test_remote_is_used_when_there_are_no_local_tags(self):
        results = [
            completed(""),
            completed("aaa\trefs/tags/1.4.0\nbbb\trefs/tags/1.4.0^{}\nccc\trefs/tags/1.5.0-dev.3\n"),
        ]
        with mock.patch.object(dev_version.subprocess, "run", side_effect=results):
            self.assertEqual(dev_version.latest_tagged_version(""), (1, 4, 0))

    def test_git_failure_exits_instead_of_assuming_no_release(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            self.latest_failing()

    def latest_failing(self):
        with mock.patch.object(dev_version.subprocess, "run", return_value=completed(returncode=1)):
            dev_version.latest_tagged_version("")


class MainTests(unittest.TestCase):
    def run_main(self, pyproject: str | None, *, source="auto", bump="", tags: tuple[str, ...] = ()) -> dict[str, str]:
        with tempfile.TemporaryDirectory() as tmp:
            if pyproject is not None:
                (Path(tmp) / "pyproject.toml").write_text(pyproject, encoding="utf-8")
            output = Path(tmp) / "output"
            env = {"GITHUB_OUTPUT": str(output), "GITHUB_RUN_NUMBER": "9", "DEV_VERSION_SOURCE": source, "DEV_VERSION_BUMP": bump}
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                with mock.patch.dict(os.environ, env), \
                        mock.patch.object(dev_version.subprocess, "run", return_value=completed("\n".join(tags))):
                    dev_version.main()
            finally:
                os.chdir(cwd)
            lines = output.read_text(encoding="utf-8").splitlines()
        return dict(line.split("=", 1) for line in lines)

    def test_pyproject_source(self):
        out = self.run_main('[project]\nversion = "3.4.5"\n', source="pyproject")
        self.assertEqual(out["version"], "3.4.5")
        self.assertEqual(out["tag"], "3.4.6-dev.9")
        self.assertEqual(out["python"], "3.4.6.dev9")
        self.assertEqual(out["numeric"], "3.4.6.9")

    def test_pyproject_source_without_static_version_exits(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            self.run_main('[project]\nname = "demo"\ndynamic = ["version"]\n', source="pyproject")

    def test_version_of_another_table_is_not_the_project_version(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            self.run_main('[tool.x]\nversion = "9.9.9"\n[project]\nname = "d"\n', source="pyproject")

    def test_tags_source_ignores_pyproject(self):
        out = self.run_main('[project]\nversion = "3.4.5"\n', source="tags", tags=("1.0.0", "1.1.0"))
        self.assertEqual(out["tag"], "1.1.1-dev.9")

    def test_auto_prefers_static_pyproject(self):
        out = self.run_main('[project]\nversion = "3.4.5"\n', tags=("1.0.0",))
        self.assertEqual(out["tag"], "3.4.6-dev.9")

    def test_auto_falls_back_to_tags_when_version_is_dynamic(self):
        out = self.run_main('[project]\nname = "d"\ndynamic = ["version"]\n', tags=("2.0.0", "2.0.1-dev.4"))
        self.assertEqual(out["tag"], "2.0.1-dev.9")

    def test_auto_without_pyproject_uses_tags(self):
        out = self.run_main(None, tags=("0.3.0",))
        self.assertEqual(out["version"], "0.3.0")

    def test_no_release_at_all(self):
        out = self.run_main(None, source="tags")
        self.assertEqual(out, {
            "version": "0.0.0", "next": "0.0.1", "tag": "0.0.1-dev.9",
            "python": "0.0.1.dev9", "numeric": "0.0.1.9",
        })

    def test_bump_input_reaches_the_outputs(self):
        self.assertEqual(self.run_main(None, source="tags", tags=("1.4.2",), bump="major")["tag"], "2.0.0-dev.9")
        self.assertEqual(self.run_main(None, source="tags", tags=("1.4.2",), bump="minor")["tag"], "1.5.0-dev.9")

    def test_empty_bump_is_patch(self):
        self.assertEqual(self.run_main(None, source="tags", tags=("1.4.2",))["tag"], "1.4.3-dev.9")

    def test_unknown_bump_exits(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            self.run_main(None, source="tags", bump="huge")

    def test_unknown_source_exits(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            self.run_main(None, source="nope")


if __name__ == "__main__":
    unittest.main()
