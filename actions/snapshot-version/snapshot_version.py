import os
import re
import sys
import tomllib
from pathlib import Path

VERSION_RE = re.compile(r"\d+\.\d+\.\d+")


def snapshot_tag(version: str, run_number: str) -> str:
    # run_number grows per workflow, so the latest tag is the highest number. The fourth number
    # also fits the Windows file version format (M.m.p.b).
    return f"{version}.{run_number}-SNAPSHOT"


def main() -> None:
    data = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    version = str(data.get("project", {}).get("version", ""))
    if not VERSION_RE.fullmatch(version):
        print(
            '::error title=snapshot-version::could not find \'version = "x.y.z"\' in pyproject.toml',
            file=sys.stderr,
        )
        sys.exit(1)

    tag = snapshot_tag(version, os.environ["GITHUB_RUN_NUMBER"])
    print(f"Snapshot: {tag}")

    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"version={version}\n")
            f.write(f"tag={tag}\n")


if __name__ == "__main__":
    main()
