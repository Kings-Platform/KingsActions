import json
import os
import re
import subprocess
import sys
from pathlib import Path

PYPROJECT = Path("pyproject.toml")
VERSION_LINE_RE = re.compile(r'^(\s*version\s*=\s*)"[^"]*"(.*)$', re.DOTALL)


def fail(message: str) -> None:
    print(f"::error title=version-bump::{message}", file=sys.stderr)
    sys.exit(1)


def latest_released_version(prefix: str) -> tuple[int, int, int]:
    result = subprocess.run(
        ["gh", "release", "list", "--json", "tagName", "--limit", "100"],
        capture_output=True,
        text=True,
    )
    # An error is not "no releases": falling back to 0.0.0 would publish a wrong version.
    if result.returncode != 0:
        fail(f"could not list releases: {result.stderr.strip()}")

    # Releases made with and without the "v" must compare together.
    tag_re = re.compile(rf"(?:{re.escape(prefix)}|v)?(\d+)\.(\d+)\.(\d+)")
    versions = [
        tuple(int(g) for g in match.groups())
        for release in json.loads(result.stdout)
        if (match := tag_re.fullmatch(release["tagName"]))
    ]
    return max(versions, default=(0, 0, 0))


def bumped(base: tuple[int, int, int], bump: str) -> str:
    major, minor, patch = base
    if bump == "major":
        return f"{major + 1}.0.0"
    if bump == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def write_version(version: str) -> bool:
    lines = PYPROJECT.read_text(encoding="utf-8").splitlines(keepends=True)
    in_project = False
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("["):
            in_project = stripped == "[project]"
        elif in_project and (match := VERSION_LINE_RE.match(line)):
            new_line = f'{match.group(1)}"{version}"{match.group(2)}'
            if new_line == line:
                return False
            lines[i] = new_line
            PYPROJECT.write_text("".join(lines), encoding="utf-8")
            return True
    fail("could not find 'version = \"...\"' under [project] in pyproject.toml")
    return False


def main() -> None:
    bump = os.environ.get("BUMP", "")
    if bump not in ("major", "minor", "patch"):
        fail(f"bump must be major, minor or patch (got '{bump}')")

    base = latest_released_version(os.environ.get("TAG_PREFIX", ""))
    version = bumped(base, bump)
    changed = write_version(version)
    print(f"Base {'.'.join(map(str, base))} + {bump} -> {version} (changed: {changed})")

    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"version={version}\n")
            f.write(f"changed={'true' if changed else 'false'}\n")


if __name__ == "__main__":
    main()
