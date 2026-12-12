import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")
SOURCES = ("auto", "pyproject", "tags")
BUMPS = ("patch", "minor", "major")


def fail(message: str) -> None:
    print(f"::error title=dev-version::{message}", file=sys.stderr)
    sys.exit(1)


def next_version(base: tuple[int, int, int], bump: str = "patch") -> str:
    major, minor, patch = base
    if bump == "major":
        return f"{major + 1}.0.0"
    if bump == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def pyproject_version() -> tuple[int, int, int] | None:
    """The static project.version of pyproject.toml, or None when there is none (dynamic version)."""
    path = Path("pyproject.toml")
    if not path.is_file():
        return None
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    match = VERSION_RE.fullmatch(str(data.get("project", {}).get("version", "")))
    return tuple(int(g) for g in match.groups()) if match else None


def git_tags() -> list[str]:
    result = subprocess.run(["git", "tag", "--list"], capture_output=True, text=True)
    if result.returncode != 0:
        fail(f"could not list tags: {result.stderr.strip()}")
    tags = result.stdout.split()
    if tags:
        return tags
    # A shallow checkout has no tags; ask the remote before concluding there is no release.
    result = subprocess.run(["git", "ls-remote", "--tags", "origin"], capture_output=True, text=True)
    if result.returncode != 0:
        fail(f"could not list remote tags: {result.stderr.strip()}")
    return [
        line.partition("\t")[2].removeprefix("refs/tags/").removesuffix("^{}")
        for line in result.stdout.splitlines()
    ]


def latest_tagged_version(prefix: str) -> tuple[int, int, int]:
    """Highest <prefix>x.y.z tag; pre-release tags (x.y.z-dev.N) and any other suffix do not count."""
    tag_re = re.compile(rf"{re.escape(prefix)}(\d+)\.(\d+)\.(\d+)")
    versions = [
        tuple(int(g) for g in match.groups())
        for tag in git_tags()
        if (match := tag_re.fullmatch(tag))
    ]
    return max(versions, default=(0, 0, 0))


def base_version(source: str, prefix: str) -> tuple[int, int, int]:
    if source == "pyproject":
        base = pyproject_version()
        if base is None:
            fail('could not find \'version = "x.y.z"\' under [project] in pyproject.toml')
        return base
    if source == "auto":
        base = pyproject_version()
        if base is not None:
            return base
    return latest_tagged_version(prefix)


def dev_versions(base: tuple[int, int, int], run_number: str, bump: str = "patch") -> dict[str, str]:
    # run_number grows per workflow, so the latest dev build is the highest N. X.Y.Z is the next
    # version, so a dev build sorts after the last release and before the next one.
    nxt = next_version(base, bump)
    return {
        "version": ".".join(map(str, base)),
        "next": nxt,
        "tag": f"{nxt}-dev.{run_number}",
        # PEP 440 spelling of the same pre-release.
        "python": f"{nxt}.dev{run_number}",
        # Where only numbers are accepted (Windows file version, CFBundleVersion).
        "numeric": f"{nxt}.{run_number}",
    }


def main() -> None:
    source = os.environ.get("DEV_VERSION_SOURCE", "auto") or "auto"
    if source not in SOURCES:
        fail(f"source must be one of {', '.join(SOURCES)}, got '{source}'")
    bump = os.environ.get("DEV_VERSION_BUMP", "patch") or "patch"
    if bump not in BUMPS:
        fail(f"bump must be one of {', '.join(BUMPS)}, got '{bump}'")
    prefix = os.environ.get("DEV_VERSION_TAG_PREFIX", "")

    outputs = dev_versions(base_version(source, prefix), os.environ["GITHUB_RUN_NUMBER"], bump)
    print(f"Dev version: {outputs['tag']} (python {outputs['python']}, numeric {outputs['numeric']})")

    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            for key, value in outputs.items():
                f.write(f"{key}={value}\n")


if __name__ == "__main__":
    main()
