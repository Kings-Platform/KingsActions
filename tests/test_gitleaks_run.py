import contextlib
import hashlib
import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from loader import load

gitleaks_run = load("gitleaks/gitleaks_run.py")


class TempDirTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.out = io.StringIO()
        redirect = contextlib.redirect_stdout(self.out)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)


def release_archive() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        info = tarfile.TarInfo("gitleaks")
        info.size = 4
        tar.addfile(info, io.BytesIO(b"tool"))
    return buffer.getvalue()


class InstallTests(TempDirTest):
    def test_extracts_the_archive_that_matches_the_pinned_hash(self):
        archive = release_archive()
        pinned = {"x64": hashlib.sha256(archive).hexdigest()}
        with mock.patch.object(gitleaks_run, "fetch", return_value=archive), mock.patch.dict(gitleaks_run.SHA256, pinned):
            binary = gitleaks_run.install(self.tmp, "x64")
        self.assertEqual(binary.read_bytes(), b"tool")

    def test_hash_mismatch_fails_before_extracting(self):
        with mock.patch.object(gitleaks_run, "fetch", return_value=release_archive()):
            with self.assertRaisesRegex(gitleaks_run.ScanError, "checksum mismatch"):
                gitleaks_run.install(self.tmp, "x64")
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_supported_platforms(self):
        self.assertEqual(gitleaks_run.release_arch("Linux", "x86_64"), "x64")
        self.assertEqual(gitleaks_run.release_arch("Linux", "aarch64"), "arm64")

    def test_unsupported_platforms(self):
        for system, machine in (("Darwin", "arm64"), ("Windows", "AMD64"), ("Linux", "armv7l")):
            with self.subTest(system=system, machine=machine):
                with self.assertRaisesRegex(gitleaks_run.ScanError, "unsupported platform"):
                    gitleaks_run.release_arch(system, machine)


    def test_archive_member_that_escapes_the_directory_is_rejected(self):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
            link = tarfile.TarInfo("gitleaks")
            link.type, link.linkname = tarfile.SYMTYPE, "/bin/sh"
            tar.addfile(link)
        archive = buffer.getvalue()
        pinned = {"x64": hashlib.sha256(archive).hexdigest()}
        with mock.patch.object(gitleaks_run, "fetch", return_value=archive), mock.patch.dict(gitleaks_run.SHA256, pinned):
            with self.assertRaises(tarfile.TarError):
                gitleaks_run.install(self.tmp, "x64")


class FetchTests(TempDirTest):
    def fetch(self, *outcomes):
        with mock.patch("urllib.request.urlopen", side_effect=outcomes) as urlopen, mock.patch("time.sleep"):
            try:
                return gitleaks_run.fetch("https://example.invalid/a"), urlopen.call_count
            except gitleaks_run.ScanError:
                return None, urlopen.call_count

    def error(self, code):
        return urllib.error.HTTPError("https://example.invalid/a", code, "x", None, None)

    def test_retries_temporary_failures(self):
        ok = contextlib.nullcontext(io.BytesIO(b"data"))
        self.assertEqual(self.fetch(self.error(502), urllib.error.URLError("reset"), ok), (b"data", 3))

    def test_gives_up_after_the_last_wait(self):
        errors = [self.error(503)] * 4
        self.assertEqual(self.fetch(*errors), (None, 4))

    def test_does_not_retry_a_missing_file(self):
        self.assertEqual(self.fetch(self.error(404)), (None, 1))


class AnnotationTests(unittest.TestCase):
    def test_escapes_properties_and_message(self):
        line = gitleaks_run.annotation(
            {"RuleID": "rule", "Commit": "0123456789abcdef", "File": "a,b:c%\nd", "StartLine": 7,
             "Fingerprint": "sha:a%\r\nb:rule:7"}
        )
        self.assertEqual(
            line,
            "::error file=a%2Cb%3Ac%25%0Ad,line=7,title=gitleaks%3A rule"
            "::rule in commit 01234567 (fingerprint sha:a%25%0D%0Ab:rule:7)",
        )


FAKE_GITLEAKS = """#!{python}
import json, os, sys
options = dict(a.split("=", 1) for a in sys.argv[1:] if "=" in a)
json.dump({{"argv": sys.argv[1:], "env": dict(os.environ)}}, open({seen!r}, "w"))
report = {report!r}
if report is not None:
    open(options["--report-path"], "w").write(report)
sys.stderr.write({log!r})
sys.exit({code})
"""

# Built at run time so this file holds nothing that looks like a secret.
CANARY = "canary" + "-" + "value"
FINDING = {
    "RuleID": "generic-api-key", "Commit": "a" * 40, "File": "app.py", "StartLine": 3,
    "Fingerprint": "f", "Secret": CANARY, "Match": CANARY, "Message": CANARY,
}


class ScanTests(TempDirTest):
    def run_main(self, report="[]", log="", code=0):
        fake = self.tmp / "gitleaks"
        seen = self.tmp / "seen.json"
        fake.write_text(FAKE_GITLEAKS.format(python=sys.executable, seen=str(seen), report=report, log=log, code=code))
        fake.chmod(0o755)
        env = {"GITHUB_WORKSPACE": str(self.tmp), "GITHUB_EVENT_NAME": "push", "INPUTS_GITHUB_TOKEN": CANARY + "-token"}
        with mock.patch.dict(os.environ, env), mock.patch.object(gitleaks_run, "install", return_value=fake), \
                mock.patch.object(gitleaks_run, "release_arch", return_value="x64"):
            result = gitleaks_run.main()
        self.seen = json.loads(seen.read_text())
        return result

    def test_clean_scan_passes(self):
        self.assertEqual(self.run_main(), 0)
        self.assertNotIn("::error", self.out.getvalue())

    def test_finding_fails_with_annotation_and_advice_but_no_secret(self):
        self.assertEqual(self.run_main(json.dumps([FINDING]), code=gitleaks_run.LEAKS_EXIT), 1)
        output = self.out.getvalue()
        self.assertIn("::error file=app.py,line=3,", output)
        self.assertIn("revoke", output)
        self.assertIn("gitleaks:allow", output)
        self.assertNotIn(CANARY, output)
        self.assertNotIn("could not scan", output)
        self.assertIn("--redact=100", self.seen["argv"])
        self.assertIn("--log-opts=--text --remerge-diff --all", self.seen["argv"])
        self.assertIn(f"--exit-code={gitleaks_run.LEAKS_EXIT}", self.seen["argv"])

    def test_token_does_not_reach_gitleaks(self):
        self.run_main()
        self.assertNotIn(CANARY, json.dumps(self.seen))

    def test_execution_error_is_not_a_finding(self):
        self.assertEqual(self.run_main(report=None, code=1), 2)
        self.assertIn("could not scan", self.out.getvalue())
        self.assertNotIn("secret(s) found", self.out.getvalue())

    def test_error_exit_with_a_report_does_not_pass(self):
        self.assertEqual(self.run_main(code=1), 2)

    def test_failed_install_does_not_pass_and_its_message_is_escaped(self):
        error = gitleaks_run.ScanError("first\nsecond")
        with mock.patch.object(gitleaks_run, "install", side_effect=error), \
                mock.patch.object(gitleaks_run, "release_arch", return_value="x64"):
            self.assertEqual(gitleaks_run.main(), 2)
        self.assertEqual(self.out.getvalue(), "::error title=gitleaks could not scan::first%0Asecond\n")

    def test_git_failure_that_exits_zero_does_not_pass(self):
        self.assertEqual(self.run_main(log="7:26PM ERR [git] fatal: bad revision\n"), 2)

    def test_missing_report_does_not_pass(self):
        self.assertEqual(self.run_main(report=None), 2)

    def test_leak_exit_code_without_findings_does_not_pass(self):
        self.assertEqual(self.run_main(code=gitleaks_run.LEAKS_EXIT), 2)


if __name__ == "__main__":
    unittest.main()
