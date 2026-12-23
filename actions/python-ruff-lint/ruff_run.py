import os
import subprocess
import sys
import tempfile
from pathlib import Path


def commands(ruff: str, path: str, check_format: bool) -> list[list[str]]:
    """Lint always; the formatting check only when asked. Both run so one log shows every problem."""
    result = [[ruff, "check", "--output-format=github", path]]
    if check_format:
        result.append([ruff, "format", "--check", "--diff", path])
    return result


def install(version: str) -> Path:
    """Installs the pinned version in a throwaway venv (system pip may be externally managed)."""
    venv = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()) / "ruff-venv"
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
    # A version pinned here: the project's uv.lock must not limit it.
    env = {k: v for k, v in os.environ.items() if k != "PIP_CONSTRAINT"}
    subprocess.run([str(venv / "bin" / "pip"), "install", "--quiet", f"ruff=={version}"], check=True, env=env)
    return venv / "bin" / "ruff"


def main() -> int:
    ruff = install(os.environ["INPUTS_VERSION"])
    check_format = os.environ.get("INPUTS_FORMAT", "false") == "true"
    cmds = commands(str(ruff), os.environ["INPUTS_PATH"], check_format)
    codes = [subprocess.run(cmd, check=False).returncode for cmd in cmds]
    return max(codes)


if __name__ == "__main__":
    sys.exit(main())
