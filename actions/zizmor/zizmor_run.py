import os
import subprocess
import sys
import tempfile
from pathlib import Path

CALLER_CONFIGS = ("zizmor.yml", ".github/zizmor.yml")


def resolve_config(explicit: str, workspace: Path, bundled: Path) -> Path:
    """Explicit input, then the caller's own config, then the bundled default."""
    if explicit:
        return Path(explicit)
    for name in CALLER_CONFIGS:
        candidate = workspace / name
        if candidate.is_file():
            return candidate
    return bundled


def install(version: str) -> Path:
    """Installs the pinned version in a throwaway venv (system pip may be externally managed)."""
    venv = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()) / "zizmor-venv"
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
    # A version pinned here: the project's uv.lock must not limit it.
    env = {k: v for k, v in os.environ.items() if k != "PIP_CONSTRAINT"}
    subprocess.run(
        [str(venv / "bin" / "pip"), "install", "--quiet", f"zizmor=={version}"], check=True, env=env
    )
    return venv / "bin" / "zizmor"


def main() -> int:
    workspace = Path(os.environ.get("GITHUB_WORKSPACE") or ".")
    config = resolve_config(
        os.environ.get("INPUTS_CONFIG", ""), workspace, Path(os.environ["BUNDLED_CONFIG"])
    )
    print(f"zizmor config: {config}")
    zizmor = install(os.environ["INPUTS_VERSION"])
    return subprocess.run(
        [
            str(zizmor),
            "--offline",
            "--format=github",
            f"--config={config}",
            f"--min-severity={os.environ['INPUTS_MIN_SEVERITY']}",
            os.environ["INPUTS_PATH"],
        ]
    ).returncode


if __name__ == "__main__":
    sys.exit(main())
