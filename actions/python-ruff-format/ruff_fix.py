import os
import subprocess
import sys
import tempfile
from pathlib import Path

COMMANDS = {
    "imports": ["check", "--select", "I", "--fix", "--exit-zero"],
    "format": ["format"],
}


def command(ruff: str, mode: str, path: str) -> list[str]:
    return [ruff, *COMMANDS[mode], path]


def install(version: str) -> str:
    """Installs the pinned version in a throwaway venv (system pip may be externally managed)."""
    venv = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()) / "ruff-fix-venv"
    if not (venv / "bin" / "ruff").exists():
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
        # A version pinned here: the project's uv.lock must not limit it.
        env = {k: v for k, v in os.environ.items() if k != "PIP_CONSTRAINT"}
        subprocess.run([str(venv / "bin" / "pip"), "install", "--quiet", f"ruff=={version}"], check=True, env=env)
    return str(venv / "bin" / "ruff")


def changed_files() -> list[str]:
    # --porcelain lists modified and untracked files, unlike a bare `git diff`.
    out = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True, check=True).stdout
    return [line[3:] for line in out.splitlines() if line]


def main() -> None:
    mode = sys.argv[1]
    before = set(changed_files())
    subprocess.run(command(install(os.environ["INPUTS_VERSION"]), mode, os.environ.get("INPUTS_PATH") or "."), check=True)
    files = sorted(set(changed_files()) - before)
    print(f"ruff {mode}: {len(files)} file(s) changed")
    for name in files:
        print(f"  - {name}")
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as handle:
            handle.write(f"changed={'true' if files else 'false'}\ncount={len(files)}\n")


if __name__ == "__main__":
    main()
