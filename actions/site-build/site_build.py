import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

# A version published minutes ago can be missing from the copy of the index that PyPI's CDN still serves (for up to
# 600 s, longer than the waits below add up to). `from versions: none` is a package the index doesn't have at all.
STALE_INDEX = re.compile(r"Could not find a version that satisfies the requirement .*\(from versions: (?!none\))")
INDEX_WAITS = (30, 60, 90, 120)


def fail(message: str) -> None:
    print(f"::error title=site-build::{message}")
    sys.exit(1)


def parse_env(text: str) -> dict[str, str]:
    """`KEY=value` lines; blank lines and lines starting with # are skipped."""
    values: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        key = key.strip()
        if not separator or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            fail(f"env line {number} is not KEY=value: '{line}'")
        values[key] = value
    return values


def write_output(name: str, value: str) -> None:
    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(f"{name}={value}\n")


def folder_size(folder: Path) -> int:
    return sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())


def empty_pages(folder: Path) -> list[str]:
    """HTML files with no content: GitHub Pages serves them as a blank page with status 200."""
    return sorted(
        path.relative_to(folder).as_posix()
        for path in folder.rglob("*.html")
        if path.is_file() and path.stat().st_size == 0
    )


def pip_install(arguments: list[str], root: Path, env: dict[str, str]) -> bool:
    """Runs `pip install`, printing its output as it comes; tries again while the index lists the package but not the version."""
    argv = [sys.executable, "-m", "pip", "install", *arguments]
    # Unbuffered: through a pipe, pip would hold its output and mix up stdout and stderr.
    env = {**env, "PYTHONUNBUFFERED": "1"}
    for wait in (*INDEX_WAITS, None):
        stale = False
        with subprocess.Popen(argv, cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding="utf-8", errors="replace") as pip:
            for line in pip.stdout:
                print(line, end="", flush=True)
                stale = stale or bool(STALE_INDEX.search(line))
        if pip.returncode == 0:
            return True
        if not stale or wait is None:
            break
        print(f"::notice title=site-build::The package index doesn't have the version yet; trying again in {wait} s", flush=True)
        time.sleep(wait)
    return False


def main() -> None:
    root = Path(os.environ.get("WORKING_DIRECTORY") or ".")
    install = os.environ.get("INSTALL", "").strip()
    command = os.environ["COMMAND"].strip()
    site_dir = os.environ["SITE_DIR"].strip()
    if not command or not site_dir:
        fail("`command` and `site-dir` are required")
    if not root.is_dir():
        fail(f"working-directory '{root}' does not exist")

    # PYTHONUTF8: on Windows a Python build would otherwise read and print in the system code page.
    env = {"PYTHONUTF8": "1", **os.environ, **parse_env(os.environ.get("EXTRA_ENV", ""))}
    if os.environ.get("QT", "false") == "true":
        env["QT_QPA_PLATFORM"] = "offscreen"
        if sys.platform == "win32":
            # The offscreen platform doesn't look up the system fonts: text would render as boxes.
            env.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

    if install:
        print(f"::group::pip install {install}", flush=True)
        installed = pip_install(shlex.split(install), root, env)
        print("::endgroup::", flush=True)
        if not installed:
            fail(f"pip install failed: {install}")

    print(f"::group::{command}")
    result = subprocess.run(command, shell=True, cwd=root, env=env)
    print("::endgroup::")
    if result.returncode != 0:
        fail(f"The build command failed with exit code {result.returncode}: {command}")

    site = (root / site_dir).resolve()
    if not site.is_dir() or not any(site.iterdir()):
        fail(f"The build command succeeded but site-dir '{site_dir}' is missing or empty (looked in {site})")

    empty = empty_pages(site)
    if empty:
        listed = ", ".join(empty[:10]) + (", ..." if len(empty) > 10 else "")
        fail(f"The build command succeeded but left {len(empty)} empty HTML page(s): {listed}")

    size = folder_size(site)
    print(f"Built {site} ({size / 1_000_000:.1f} MB)")
    write_output("path", str(site))
    write_output("size", str(size))


if __name__ == "__main__":
    # The console of a Windows runner uses a code page that can't encode everything pip prints.
    sys.stdout.reconfigure(errors="replace")
    main()
