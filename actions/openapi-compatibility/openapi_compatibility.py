import hashlib
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

RELEASE_TAG = re.compile(r"^\d+\.\d+\.\d+$")
RELEASES = "https://github.com/oasdiff/oasdiff/releases/download"


def latest_release_tag(tags: list[str]) -> str:
    """Highest X.Y.Z tag; the anchored pattern drops pre-release and dev tags such as 1.2.3-dev.4."""
    releases = [tag for tag in tags if RELEASE_TAG.match(tag)]
    return max(releases, key=lambda tag: tuple(int(part) for part in tag.split("."))) if releases else ""


def resolve_base(base: str) -> str:
    if base:
        return base
    subprocess.run(["git", "fetch", "--tags", "--quiet"], check=True)
    tags = subprocess.run(["git", "tag", "--list"], check=True, capture_output=True, text=True).stdout
    return latest_release_tag(tags.split())


def asset_names(version: str) -> tuple[str, str]:
    return f"oasdiff_{version}_linux_amd64.tar.gz", "checksums.txt"


def expected_sha256(checksums: str, name: str) -> str:
    for line in checksums.splitlines():
        digest, _, file = line.partition("  ")
        if file.strip() == name:
            return digest
    return ""


def verify(archive: bytes, checksums: str, name: str) -> None:
    expected = expected_sha256(checksums, name)
    actual = hashlib.sha256(archive).hexdigest()
    if not expected or expected != actual:
        raise ValueError(f"checksum mismatch for {name}: expected {expected or 'none listed'}, got {actual}")


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


def install_oasdiff(version: str, directory: Path) -> Path:
    archive_name, checksums_name = asset_names(version)
    base_url = f"{RELEASES}/v{version}"
    archive = fetch(f"{base_url}/{archive_name}")
    verify(archive, fetch(f"{base_url}/{checksums_name}").decode("utf-8"), archive_name)
    archive_path = directory / archive_name
    archive_path.write_bytes(archive)
    with tarfile.open(archive_path) as tar:
        tar.extract("oasdiff", directory, filter="data")
    return directory / "oasdiff"


def bundle_command(spec: str, output: Path, redocly_version: str) -> list[str]:
    """npx runs the exact pinned version without a package.json in the caller's repository."""
    return ["npx", "--yes", f"@redocly/cli@{redocly_version}", "bundle", spec, "-o", str(output)]


def breaking_command(oasdiff: Path, base: Path, revision: Path, allow_breaking: bool) -> list[str]:
    command = [str(oasdiff), "breaking"]
    if not allow_breaking:
        command += ["--fail-on", "ERR"]
    return command + ["--format", "githubactions", str(base), str(revision)]


def summary(base: str, spec: str, allow_breaking: bool, report: str) -> str:
    if not report.strip():
        status = "No breaking changes"
    elif allow_breaking:
        status = "Breaking changes reported, not failing (allow-breaking)"
    else:
        status = "Breaking changes found"
    lines = [f"### openapi-compatibility: {status}", "", f"`{spec}` compared with `{base}`"]
    if report.strip():
        lines += ["", "```", report.strip(), "```"]
    return "\n".join(lines) + "\n"


def write_summary(text: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as file:
            file.write(text)


def main() -> int:
    spec = os.environ["INPUTS_SPEC"]
    allow_breaking = os.environ["INPUTS_ALLOW_BREAKING"].lower() == "true"
    base = resolve_base(os.environ["INPUTS_BASE"])
    if not base:
        print("::notice title=openapi-compatibility::No release tag to compare with, skipping")
        return 0
    if subprocess.run(["git", "cat-file", "-e", f"{base}:{spec}"], check=False, capture_output=True).returncode:
        print(f"::notice title=openapi-compatibility::{spec} does not exist at {base}, skipping")
        return 0
    if not Path(spec).is_file():
        print(f"::error title=openapi-compatibility::{spec} not found")
        return 1

    work = Path(tempfile.mkdtemp(prefix="openapi-compatibility-", dir=os.environ.get("RUNNER_TEMP")))
    worktree = work / "base"
    subprocess.run(["git", "worktree", "add", "--detach", str(worktree), base], check=True)
    try:
        oasdiff = install_oasdiff(os.environ["INPUTS_VERSION"], work)
        redocly = os.environ["INPUTS_REDOCLY_VERSION"]
        base_bundle, revision_bundle = work / "base.yaml", work / "revision.yaml"
        # The base spec is bundled from inside its worktree so its relative $ref files resolve there.
        subprocess.run(bundle_command(str(worktree / spec), base_bundle, redocly), check=True)
        subprocess.run(bundle_command(spec, revision_bundle, redocly), check=True)
        result = subprocess.run(breaking_command(oasdiff, base_bundle, revision_bundle, allow_breaking),
                                check=False, capture_output=True, text=True)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f"::error title=openapi-compatibility::{error}")
        return 1
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(worktree)], check=False)

    print(result.stdout, end="")
    print(result.stderr, end="", file=sys.stderr)
    write_summary(summary(base, spec, allow_breaking, result.stdout))
    return 0 if allow_breaking else result.returncode


if __name__ == "__main__":
    sys.exit(main())
