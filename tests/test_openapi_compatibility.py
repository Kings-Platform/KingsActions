import hashlib
import os
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import yaml

from loader import ACTIONS, load

openapi_compatibility = load("openapi-compatibility/openapi_compatibility.py")


def completed(stdout="", returncode=0):
    return type("R", (), {"stdout": stdout, "stderr": "", "returncode": returncode})()


class TagTests(unittest.TestCase):
    def test_picks_highest_semver_not_lexicographic(self):
        self.assertEqual(openapi_compatibility.latest_release_tag(["1.9.0", "1.10.0", "1.2.3"]), "1.10.0")

    def test_ignores_dev_and_prerelease_tags(self):
        tags = ["1.2.0", "1.3.0-dev.4", "2.0.0-rc.1", "v3.0.0", "latest"]
        self.assertEqual(openapi_compatibility.latest_release_tag(tags), "1.2.0")

    def test_no_release_tag_is_empty(self):
        self.assertEqual(openapi_compatibility.latest_release_tag(["1.0.0-dev.1"]), "")

    def test_explicit_base_skips_git(self):
        with unittest.mock.patch.object(openapi_compatibility.subprocess, "run") as run:
            self.assertEqual(openapi_compatibility.resolve_base("main"), "main")
        run.assert_not_called()

    def test_fetches_tags_before_listing(self):
        with unittest.mock.patch.object(openapi_compatibility.subprocess, "run",
                                        side_effect=[completed(), completed("1.0.0\n1.1.0-dev.2\n0.9.0\n")]) as run:
            self.assertEqual(openapi_compatibility.resolve_base(""), "1.0.0")
        self.assertEqual(run.call_args_list[0].args[0], ["git", "fetch", "--tags", "--quiet"])


class ChecksumTests(unittest.TestCase):
    name = "oasdiff_1.46.0_linux_amd64.tar.gz"

    def test_matching_digest_passes(self):
        data = b"archive"
        checksums = f"{hashlib.sha256(data).hexdigest()}  {self.name}\nabc  other.tar.gz\n"
        openapi_compatibility.verify(data, checksums, self.name)

    def test_mismatch_fails(self):
        with self.assertRaises(ValueError):
            openapi_compatibility.verify(b"archive", f"{'0' * 64}  {self.name}\n", self.name)

    def test_asset_not_listed_fails(self):
        with self.assertRaises(ValueError):
            openapi_compatibility.verify(b"archive", "abc  other.tar.gz\n", self.name)

    def test_asset_names(self):
        self.assertEqual(openapi_compatibility.asset_names("1.46.0"), (self.name, "checksums.txt"))


class CommandTests(unittest.TestCase):
    def test_bundle_pins_redocly(self):
        self.assertEqual(openapi_compatibility.bundle_command("api.yaml", Path("/t/a.yaml"), "2.97.0"),
                         ["npx", "--yes", "@redocly/cli@2.97.0", "bundle", "api.yaml", "-o", "/t/a.yaml"])

    def test_breaking_fails_on_error_level(self):
        self.assertEqual(openapi_compatibility.breaking_command(Path("/t/oasdiff"), Path("/t/b.yaml"), Path("/t/r.yaml"), False),
                         ["/t/oasdiff", "breaking", "--fail-on", "ERR", "--format", "githubactions", "/t/b.yaml", "/t/r.yaml"])

    def test_allow_breaking_drops_fail_on(self):
        command = openapi_compatibility.breaking_command(Path("/t/oasdiff"), Path("/t/b.yaml"), Path("/t/r.yaml"), True)
        self.assertNotIn("--fail-on", command)


class MainTests(unittest.TestCase):
    def run_main(self, allow="false", base="", tags="", cat_file_code=0, breaking_code=1, spec_exists=True):
        calls = []

        def fake_run(command, **kwargs):
            calls.append(command)
            if command[:2] == ["git", "tag"]:
                return completed(tags)
            if command[:2] == ["git", "cat-file"]:
                return completed(returncode=cat_file_code)
            if command[0].endswith("oasdiff"):
                return completed("::error ::removed endpoint\n", breaking_code)
            return completed()

        with tempfile.TemporaryDirectory() as tmp:
            spec = Path(tmp) / "openapi.yaml"
            if spec_exists:
                spec.write_text("openapi: 3.1.0\n", encoding="utf-8")
            env = {"INPUTS_SPEC": str(spec), "INPUTS_BASE": base, "INPUTS_ALLOW_BREAKING": allow,
                   "INPUTS_VERSION": "1.46.0", "INPUTS_REDOCLY_VERSION": "2.97.0", "RUNNER_TEMP": tmp,
                   "GITHUB_STEP_SUMMARY": str(Path(tmp) / "summary.md")}
            with unittest.mock.patch.dict(os.environ, env), \
                 unittest.mock.patch.object(openapi_compatibility.subprocess, "run", side_effect=fake_run), \
                 unittest.mock.patch.object(openapi_compatibility, "install_oasdiff",
                                            return_value=Path(tmp) / "oasdiff") as install, \
                 unittest.mock.patch("builtins.print") as printed:
                code = openapi_compatibility.main()
            summary = Path(env["GITHUB_STEP_SUMMARY"])
            text = summary.read_text(encoding="utf-8") if summary.exists() else ""
        return code, calls, printed, install, text

    def test_no_tag_notices_and_exits_zero(self):
        code, calls, printed, install, _ = self.run_main(tags="1.0.0-dev.1\n")
        self.assertEqual(code, 0)
        self.assertTrue(printed.call_args.args[0].startswith("::notice"))
        install.assert_not_called()

    def test_spec_missing_at_base_notices_and_exits_zero(self):
        code, calls, printed, install, _ = self.run_main(tags="1.0.0\n", cat_file_code=128)
        self.assertEqual(code, 0)
        self.assertTrue(printed.call_args.args[0].startswith("::notice"))
        install.assert_not_called()

    def test_breaking_change_fails_and_writes_summary(self):
        code, calls, _, _, text = self.run_main(tags="1.0.0\n")
        self.assertEqual(code, 1)
        self.assertIn("Breaking changes found", text)
        self.assertTrue(any(call[:2] == ["git", "worktree"] and "remove" in call for call in calls))

    def test_allow_breaking_exits_zero_without_fail_on(self):
        code, calls, _, _, text = self.run_main(allow="true", tags="1.0.0\n")
        self.assertEqual(code, 0)
        oasdiff = next(call for call in calls if call[0].endswith("oasdiff"))
        self.assertNotIn("--fail-on", oasdiff)
        self.assertIn("not failing", text)

    def test_checksum_failure_fails_and_still_removes_worktree(self):
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            spec = Path(tmp) / "openapi.yaml"
            spec.write_text("x", encoding="utf-8")
            env = {"INPUTS_SPEC": str(spec), "INPUTS_BASE": "1.0.0", "INPUTS_ALLOW_BREAKING": "false",
                   "INPUTS_VERSION": "1.46.0", "INPUTS_REDOCLY_VERSION": "2.97.0", "RUNNER_TEMP": tmp}
            with unittest.mock.patch.dict(os.environ, env), \
                 unittest.mock.patch.object(openapi_compatibility.subprocess, "run",
                                            side_effect=lambda c, **k: calls.append(c) or completed()), \
                 unittest.mock.patch.object(openapi_compatibility, "fetch", side_effect=[b"archive", b"0  nope\n"]), \
                 unittest.mock.patch("builtins.print"):
                code = openapi_compatibility.main()
        self.assertEqual(code, 1)
        self.assertTrue(any("remove" in call for call in calls))


class ActionTests(unittest.TestCase):
    def test_inputs_reach_the_script(self):
        action = yaml.safe_load((ACTIONS / "openapi-compatibility" / "action.yml").read_text(encoding="utf-8"))
        inputs = action["inputs"]
        self.assertEqual({name: inputs[name]["default"] for name in inputs},
                         {"spec": "openapi.yaml", "base": "", "allow-breaking": "false",
                          "version": "1.46.0", "redocly-version": "2.97.0"})
        env = action["runs"]["steps"][0]["env"]
        self.assertEqual(env["INPUTS_ALLOW_BREAKING"], "${{ inputs.allow-breaking }}")
        self.assertEqual(env["INPUTS_REDOCLY_VERSION"], "${{ inputs.redocly-version }}")


if __name__ == "__main__":
    unittest.main()
