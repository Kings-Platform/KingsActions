import os
import subprocess
import sys
from pathlib import Path


def command(spec: str, version: str) -> list[str]:
    """npx runs the exact pinned version without a package.json in the caller's repository."""
    return ["npx", "--yes", f"@redocly/cli@{version}", "lint", "--format=github-actions", spec]


def main() -> int:
    spec = os.environ["INPUTS_SPEC"]
    if not Path(spec).is_file():
        print(f"::error title=openapi-lint::{spec} not found")
        return 1
    return subprocess.run(command(spec, os.environ["INPUTS_VERSION"]), check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
