import os
import re
import shlex
import subprocess
import sys
from pathlib import Path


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
        print(f"::group::pip install {install}")
        result = subprocess.run([sys.executable, "-m", "pip", "install", *shlex.split(install)], cwd=root, env=env)
        print("::endgroup::")
        if result.returncode != 0:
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
    main()
