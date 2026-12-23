"""Runs agnix on the repo's local plugins. Errors fail the step; warnings are only shown."""
import os
import subprocess
import sys
from pathlib import Path

from plugins import find_plugins


def command(root: Path, agnix: str) -> list[str]:
    """Only the plugins' folders. A plugin at the root of the repo means the whole repo."""
    folders = [str(rel) for _, rel in find_plugins(root) if (root / rel).is_dir()]
    return [agnix, "--target", "claude-code", "--format", "github", *folders] if folders else []


def run(root: Path, agnix: str) -> int:
    args = command(root, agnix)
    if not args:
        return 0  # plugin_lint.py already reports a repo without plugins
    result = subprocess.run(args, cwd=root, text=True, stdout=subprocess.PIPE)
    # Notices are suggestions, and they would crowd the warnings out of the run's annotations.
    for line in result.stdout.splitlines():
        if not line.startswith("::notice"):
            print(line)
    return result.returncode


if __name__ == "__main__":
    # agnix is installed next to this environment's Python.
    sys.exit(run(Path(os.environ.get("PLUGIN_PATH") or "."), str(Path(sys.executable).with_name("agnix"))))
