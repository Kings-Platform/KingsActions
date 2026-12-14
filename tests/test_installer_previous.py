import hashlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from loader import load

script = load("installer-previous/installer_previous.py")


def release(tag, assets=("App.1.0.zip", "latest.json"), **kwargs):
    return {"tag_name": tag, "draft": False, "prerelease": False, "assets": [{"name": name} for name in assets], **kwargs}


class ChooseTests(unittest.TestCase):
    def test_takes_the_newest_release_with_an_installer(self):
        releases = [release("v3", assets=("App.exe",)), release("v2"), release("v1")]
        self.assertEqual(script.choose_release(releases, prereleases=False, exclude_tag="")["tag_name"], "v2")

    def test_skips_drafts_prereleases_and_the_excluded_tag(self):
        releases = [release("v4", draft=True), release("v3-dev", prerelease=True), release("v3"), release("v2")]
        self.assertEqual(script.choose_release(releases, prereleases=False, exclude_tag="v3")["tag_name"], "v2")

    def test_dev_versions_may_look_at_prereleases(self):
        releases = [release("v3-dev", prerelease=True), release("v2")]
        self.assertEqual(script.choose_release(releases, prereleases=True, exclude_tag="")["tag_name"], "v3-dev")

    def test_none_when_no_release_ships_an_installer(self):
        self.assertIsNone(script.choose_release([release("v1", assets=("a.whl",))], prereleases=True, exclude_tag=""))
        self.assertIsNone(script.choose_release([], prereleases=False, exclude_tag=""))

    def test_pick_exe_needs_exactly_one(self):
        self.assertEqual(script.pick_exe(["App 1.0.exe"]), "App 1.0.exe")
        self.assertIsNone(script.pick_exe(["a.exe", "b.exe"]))
        self.assertIsNone(script.pick_exe(["readme.txt"]))


class MainTests(unittest.TestCase):
    def run_main(self, releases, archive_bytes=None, manifest=None):
        with tempfile.TemporaryDirectory() as tmp:
            out, github_output = Path(tmp) / "out", Path(tmp) / "output"

            def fake_gh(*args):
                if args[0] == "api":
                    return json.dumps(releases)
                target = Path(args[args.index("--dir") + 1])
                pattern = args[args.index("--pattern") + 1]
                (target / pattern).write_bytes(archive_bytes if pattern.endswith(".zip") else json.dumps(manifest).encode())
                return ""

            env = {"PREVIOUS_REPOSITORY": "o/r", "PREVIOUS_OUTPUT_DIR": str(out), "GITHUB_OUTPUT": str(github_output)}
            with mock.patch.dict(os.environ, env), mock.patch.object(script, "gh", fake_gh), mock.patch("builtins.print"):
                script.main()
            outputs = dict(line.split("=", 1) for line in github_output.read_text().splitlines())
            setup = Path(outputs["setup-path"]) if outputs["setup-path"] else None
            return outputs, out, setup.read_bytes() if setup else None

    def archive(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as zf:
            zf.writestr("App 1.0.0.exe", b"MZ-installer")
        return buffer.getvalue()

    def test_downloads_and_unpacks_the_installer(self):
        data = self.archive()
        outputs, out, content = self.run_main([release("v1")], data, {"version": "1.0.0", "sha256": hashlib.sha256(data).hexdigest()})
        self.assertEqual((outputs["found"], outputs["version"]), ("true", "1.0.0"))
        self.assertEqual(content, b"MZ-installer")
        self.assertEqual(Path(outputs["setup-path"]).parent, out.resolve())

    def test_reports_not_found_without_failing(self):
        outputs, *_ = self.run_main([])
        self.assertEqual((outputs["found"], outputs["setup-path"]), ("false", ""))

    def test_a_wrong_checksum_fails(self):
        with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
            self.run_main([release("v1")], self.archive(), {"version": "1.0.0", "sha256": "0" * 64})


if __name__ == "__main__":
    unittest.main()
