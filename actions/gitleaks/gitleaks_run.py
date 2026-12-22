import base64
import hashlib
import http.client
import json
import os
import platform
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

# The version and its hashes change together, from the release's checksums file.
VERSION = "8.30.1"
SHA256 = {
    "x64": "551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb",
    "arm64": "e4a487ee7ccd7d3a7f7ec08657610aa3606637dab924210b3aee62570fb4b080",
}
ARCHITECTURES = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}
RELEASES = "https://github.com/gitleaks/gitleaks/releases/download"
RETRY_WAITS = (5, 15, 30)
# --text: a file marked binary or holding a NUL has no diff otherwise. --remerge-diff: neither does a
# line typed while resolving a merge.
DIFF_OPTS = "--text --remerge-diff"
# gitleaks exits 1 on its own errors, so findings need a code of their own.
LEAKS_EXIT = 42
# A failed `git log` only shows up in the log: gitleaks reports "no leaks found" and exits 0.
ERROR_LINE = re.compile(r"^\S+ (?:ERR|FTL) ", re.MULTILINE)
ADVICE = (
    "Real secret: revoke it and issue a new one, removing the commit is not enough. "
    "Fake value: add `gitleaks:allow` in a comment on its line, or its fingerprint to .gitleaksignore "
    "when an earlier commit already has the line."
)


class ScanError(Exception):
    """The scan did not happen or is incomplete; says nothing about secrets."""


def escape(text: str) -> str:
    """Message of a workflow command, which ends at the first line break unless it is escaped."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def escape_property(text: str) -> str:
    return escape(text).replace(":", "%3A").replace(",", "%2C")


def release_arch(system: str, machine: str) -> str:
    arch = ARCHITECTURES.get(machine.lower())
    if system != "Linux" or not arch:
        raise ScanError(f"unsupported platform {system} {machine}: only Linux x64 and arm64 are supported")
    return arch


def fetch(url: str) -> bytes:
    for wait in (*RETRY_WAITS, None):
        try:
            with urllib.request.urlopen(url, timeout=60) as response:
                return response.read()
        except (OSError, http.client.HTTPException) as error:
            permanent = isinstance(error, urllib.error.HTTPError) and error.code < 500 and error.code != 429
            if permanent or wait is None:
                raise ScanError(f"downloading {url} failed: {error}") from error
            print(f"::notice title=gitleaks::{escape(str(error))}; trying again in {wait} s")
            time.sleep(wait)


def install(directory: Path, arch: str) -> Path:
    name = f"gitleaks_{VERSION}_linux_{arch}.tar.gz"
    archive = fetch(f"{RELEASES}/v{VERSION}/{name}")
    digest = hashlib.sha256(archive).hexdigest()
    if digest != SHA256[arch]:
        raise ScanError(f"checksum mismatch for {name}: expected {SHA256[arch]}, got {digest}")
    path = directory / name
    path.write_bytes(archive)
    with tarfile.open(path) as tar:
        tar.extract("gitleaks", directory, filter="data")
    return directory / "gitleaks"


def auth_env(token: str) -> dict[str, str]:
    """Hands the token to git through the environment: argv and the remote URL stay free of it."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        print(f"::add-mask::{basic}")
        key = f"http.{os.environ.get('GITHUB_SERVER_URL') or 'https://github.com'}/.extraheader"
        # The empty value drops a header a checkout persisted: GitHub rejects a second Authorization.
        env.update(
            GIT_CONFIG_COUNT="2",
            GIT_CONFIG_KEY_0=key,
            GIT_CONFIG_VALUE_0="",
            GIT_CONFIG_KEY_1=key,
            GIT_CONFIG_VALUE_1=f"Authorization: Basic {basic}",
        )
    return env


def git(args: list[str], workspace: Path, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(["git", *args], cwd=workspace, env=env, capture_output=True, text=True)
    if result.returncode != 0:
        raise ScanError(f"git {args[0]} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def pull_request_range(base: str, head: str, workspace: Path, token: str) -> str:
    """Fetches what a shallow checkout lacks and returns the revisions that only the PR has."""
    shallow = git(["rev-parse", "--is-shallow-repository"], workspace) == "true"
    # The whole history: with a cut-off one, commits of the base look like commits of the PR.
    command = ["fetch", "--no-tags", "--no-recurse-submodules", "--quiet", *(["--unshallow"] if shallow else [])]
    command += ["origin", base, head]
    git(command, workspace, auth_env(token))
    revisions = [head, f"^{base}"]
    # The base in the event can be older than the one the checked out merge commit was built on.
    parents = git(["rev-list", "--parents", "-n", "1", "HEAD"], workspace).split()[1:]
    if len(parents) == 2 and parents[1] == head:
        revisions.append(f"^{parents[0]}")
    return " ".join(revisions)


def revisions_to_scan(workspace: Path, token: str) -> str:
    if os.environ.get("GITHUB_EVENT_NAME") != "pull_request":
        return "--all"
    pull = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))["pull_request"]
    return pull_request_range(pull["base"]["sha"], pull["head"]["sha"], workspace, token)


def scan(gitleaks: Path, revisions: str, workspace: Path, report: Path) -> tuple[list[dict], bool]:
    """The findings, and whether the scan failed (the findings are then partial)."""
    env = {key: value for key, value in os.environ.items() if key != "INPUTS_GITHUB_TOKEN"}
    result = subprocess.run(
        [
            str(gitleaks),
            "git",
            "--no-banner",
            "--no-color",
            "--redact=100",
            f"--exit-code={LEAKS_EXIT}",
            "--report-format=json",
            f"--report-path={report}",
            f"--log-opts={DIFF_OPTS} {revisions}",
            ".",
        ],
        cwd=workspace,
        env=env,
        capture_output=True,
        text=True,
    )
    log = result.stdout + result.stderr
    print(log, end="")
    failed = result.returncode not in (0, LEAKS_EXIT) or bool(ERROR_LINE.search(log))
    try:
        findings = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        findings, failed = [], True
    return findings, failed or (result.returncode == LEAKS_EXIT and not findings)


def annotation(finding: dict) -> str:
    """Only location fields: nothing that could carry the secret goes to the log."""
    rule, commit = finding["RuleID"], finding["Commit"][:8]
    message = f"{rule} in commit {commit} (fingerprint {finding['Fingerprint']})"
    return (
        f"::error file={escape_property(finding['File'])},line={finding['StartLine']},"
        f"title={escape_property(f'gitleaks: {rule}')}::{escape(message)}"
    )


def main() -> int:
    workspace = Path(os.environ.get("GITHUB_WORKSPACE") or ".")
    try:
        arch = release_arch(platform.system(), platform.machine())
        with tempfile.TemporaryDirectory(prefix="gitleaks-", dir=os.environ.get("RUNNER_TEMP")) as work:
            gitleaks = install(Path(work), arch)
            revisions = revisions_to_scan(workspace, os.environ.get("INPUTS_GITHUB_TOKEN", ""))
            findings, failed = scan(gitleaks, revisions, workspace, Path(work) / "report.json")
    except (ScanError, OSError, tarfile.TarError, ValueError, KeyError) as error:
        print(f"::error title=gitleaks could not scan::{escape(str(error))}")
        return 2
    for finding in findings:
        print(annotation(finding))
    if findings:
        print(f"::error title=gitleaks::{len(findings)} secret(s) found. {ADVICE}")
    if failed:
        print("::error title=gitleaks could not scan::gitleaks failed, so the scan is incomplete; see the log above")
        return 2
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
