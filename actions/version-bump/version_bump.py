import json
import os
import re
import subprocess
import sys


def fail(message: str) -> None:
    print(f"::error title=version-bump::{message}", file=sys.stderr)
    sys.exit(1)


def tag_pattern(prefix: str, suffix: str = "") -> re.Pattern:
    # Releases made with and without the "v" must compare together. The suffix keeps one sequence
    # per component in repos that release several things (1.2.0-ab, 0.4.1-cd).
    return re.compile(rf"(?:{re.escape(prefix)}|v)?(\d+)\.(\d+)\.(\d+){re.escape(suffix)}")


def latest_released_version(prefix: str, suffix: str = "") -> tuple[int, int, int]:
    result = subprocess.run(
        [
            "gh", "release", "list", "--json", "tagName", "--limit", "100",
            "--exclude-drafts", "--exclude-pre-releases",
        ],
        capture_output=True,
        text=True,
    )
    # An error is not "no releases": falling back to 0.0.0 would publish a wrong version.
    if result.returncode != 0:
        fail(f"could not list releases: {result.stderr.strip()}")

    tag_re = tag_pattern(prefix, suffix)
    versions = [
        tuple(int(g) for g in match.groups())
        for release in json.loads(result.stdout)
        if (match := tag_re.fullmatch(release["tagName"]))
    ]
    return max(versions, default=(0, 0, 0))


def version_tagged_at(sha: str, prefix: str, suffix: str = "") -> tuple[int, int, int] | None:
    """The highest version tag of the remote that points at `sha`, if any."""
    result = subprocess.run(["git", "ls-remote", "--tags", "origin"], capture_output=True, text=True)
    if result.returncode != 0:
        fail(f"could not list remote tags: {result.stderr.strip()}")

    tag_re = tag_pattern(prefix, suffix)
    found = []
    for line in result.stdout.splitlines():
        commit, _, ref = line.partition("\t")
        # Annotated tags list the tag object first and the commit it points at as `<tag>^{}`.
        name = ref.removeprefix("refs/tags/").removesuffix("^{}")
        if commit == sha and (match := tag_re.fullmatch(name)):
            found.append(tuple(int(g) for g in match.groups()))
    return max(found, default=None)


def bumped(base: tuple[int, int, int], bump: str) -> str:
    major, minor, patch = base
    if bump == "major":
        return f"{major + 1}.0.0"
    if bump == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def main() -> None:
    bump = os.environ.get("BUMP", "")
    if bump not in ("major", "minor", "patch"):
        fail(f"bump must be major, minor or patch (got '{bump}')")

    prefix = os.environ.get("TAG_PREFIX", "")
    suffix = os.environ.get("TAG_SUFFIX", "")
    sha = os.environ.get("SHA", "")

    tagged = version_tagged_at(sha, prefix, suffix) if sha else None
    if tagged:
        version = ".".join(map(str, tagged))
        print(f"Commit {sha[:7]} is already released as {version}; reusing it.")
    else:
        base = latest_released_version(prefix, suffix)
        version = bumped(base, bump)
        print(f"Base {'.'.join(map(str, base))} + {bump} -> {version}")

    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"version={version}\n")
            f.write(f"reused={'true' if tagged else 'false'}\n")


if __name__ == "__main__":
    main()
