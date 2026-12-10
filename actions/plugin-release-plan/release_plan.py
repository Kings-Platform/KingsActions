import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin-lint"))
from plugins import contains, find_plugins  # noqa: E402


def fail(message: str) -> None:
    print(f"::error title=plugin-release-plan::{message}", file=sys.stderr)
    sys.exit(1)


def parse_suffixes(raw: str) -> dict[str, str]:
    suffixes = {}
    for line in raw.splitlines():
        if not line.strip():
            continue
        name, sep, suffix = line.partition("=")
        if not sep or not name.strip() or not suffix.strip().lstrip("-"):
            fail(f"suffixes line must be 'plugin-name=suffix' (got '{line.strip()}')")
        suffixes[name.strip()] = suffix.strip().lstrip("-")
    return suffixes


def changed_files(root: Path, before: str, sha: str) -> list[str] | None:
    """Files changed by the push, or None when there is no usable previous commit."""
    if not before or set(before) == {"0"}:
        return None
    if subprocess.run(["git", "cat-file", "-e", f"{before}^{{commit}}"], cwd=root, capture_output=True).returncode != 0:
        print(f"Commit {before[:7]} not found (force push?); releasing every plugin.")
        return None
    result = subprocess.run(["git", "diff", "--name-only", before, sha], cwd=root, capture_output=True, text=True)
    if result.returncode != 0:
        fail(f"git diff failed: {result.stderr.strip()}")
    return result.stdout.splitlines()


def plan(root: Path, suffixes: dict[str, str], before: str, sha: str, only: list[str]) -> list[dict]:
    plugins = find_plugins(root)
    known = {name for name, _ in plugins}
    if unknown := sorted(set(only) - known):
        fail(f"unknown plugins: {', '.join(unknown)}")
    if only:
        selected = [(n, d) for n, d in plugins if n in only]
    elif (files := changed_files(root, before, sha)) is None:
        selected = [(n, d) for n, d in plugins if n in suffixes]
    else:
        selected = [(n, d) for n, d in plugins if any(contains(d, f) for f in files)]
    if missing := [n for n, _ in selected if n not in suffixes]:
        fail(f"no tag suffix for: {', '.join(missing)} (add 'name=suffix' to the suffixes input)")
    return [{"name": n, "dir": d.as_posix(), "suffix": suffixes[n]} for n, d in selected]


def main() -> None:
    root = Path(os.environ.get("PLUGIN_PATH") or ".")
    only = [n.strip() for n in re.split(r"[\n,]", os.environ.get("ONLY", "")) if n.strip()]
    result = plan(root, parse_suffixes(os.environ.get("SUFFIXES", "")), os.environ.get("BEFORE", ""),
                  os.environ.get("SHA", "HEAD"), only)
    print("Plugins to release: " + (", ".join(p["name"] for p in result) or "none"))
    if github_output := os.environ.get("GITHUB_OUTPUT"):
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"plugins={json.dumps(result, separators=(',', ':'))}\n")


if __name__ == "__main__":
    main()
