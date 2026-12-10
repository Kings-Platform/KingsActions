import os
import platform
import subprocess
import sys
from pathlib import Path


def find_build_script(root: Path) -> Path | None:
    ext = "bat" if platform.system() == "Windows" else "sh"
    candidates = [root / f"build.{ext}", root / "scripts" / f"build.{ext}"]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def resolve_python(root: Path) -> str:
    """When the build script created its own venv, the next steps must use the Python inside it:
    venv activation does not survive between steps (each `run:` is a new process)."""
    relative = Path("Scripts") / "python.exe" if platform.system() == "Windows" else Path("bin") / "python"
    for folder in ("venv", ".venv"):
        venv_python = root / folder / relative
        if venv_python.is_file():
            return str(venv_python)
    return sys.executable


def main() -> None:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    args = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] else None

    script = find_build_script(root)
    if script is None:
        print(
            "::error title=build::no build script found (build.bat/build.sh at the repo root "
            "or in scripts/); the repo needs one to prepare the environment.",
            file=sys.stderr,
        )
        sys.exit(1)

    cmd = [str(script)] + ([args] if args else [])
    print(f"Running build script: {script.relative_to(root)}" + (f" {args}" if args else ""))
    subprocess.run(cmd, cwd=root, check=True)

    python_path = resolve_python(root)
    print(f"Python for the next steps: {python_path}")

    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"python={python_path}\n")


if __name__ == "__main__":
    main()
