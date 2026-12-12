import importlib.util
import os
import shlex
import subprocess
import sys
from pathlib import Path

# pytest's exit code when it collected no test at all.
NO_TESTS = 5


def fail(message: str) -> None:
    print(f"::error title=optional-pytest::{message}", file=sys.stderr)
    sys.exit(1)


def notice(message: str) -> None:
    print(f"::notice title=optional-pytest::{message}")


def lines_of(raw: str) -> list[str]:
    return [item.strip() for item in raw.splitlines() if item.strip()]


def build_command(path: str, ignore: list[str], extra: str) -> list[str]:
    command = [sys.executable, "-m", "pytest", path]
    command += [f"--ignore={item}" for item in ignore]
    return command + shlex.split(extra)


def child_env(platform: str) -> dict[str, str]:
    env = dict(os.environ)
    if platform:
        env["QT_QPA_PLATFORM"] = platform
    else:
        # A real platform is the point of a smoke test: an inherited offscreen would hide its bugs.
        env.pop("QT_QPA_PLATFORM", None)
    return env


def main(env: dict[str, str]) -> int:
    os.chdir(env.get("WORKING_DIRECTORY") or ".")
    path = env.get("TEST_PATH", "")
    if not path:
        fail("path is required")
    if not Path(path).exists():
        notice(f"{path} not found: skipped (no tests yet)")
        return 0

    if not importlib.util.find_spec("pytest"):
        if subprocess.run([sys.executable, "-m", "pip", "install", "pytest"]).returncode != 0:
            fail("pip install pytest failed")

    ignore = lines_of(env.get("IGNORE", ""))
    seconds = int(env.get("TIMEOUT") or 0)
    command = build_command(path, ignore, env.get("PYTEST_ARGS", ""))
    try:
        code = subprocess.run(command, env=child_env(env.get("QT_PLATFORM", "")), timeout=seconds or None).returncode
    except subprocess.TimeoutExpired:
        fail(f"{path} did not finish in {seconds}s (killed)")
    if code == NO_TESTS:
        notice(f"no tests found in {path}: skipped")
        return 0
    return code


if __name__ == "__main__":
    sys.exit(main(dict(os.environ)))
