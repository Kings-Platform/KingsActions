import os
import re
import subprocess
import sys
from fnmatch import fnmatch
from pathlib import Path


def lines_of(raw: str) -> list[str]:
    return [item.strip() for item in raw.splitlines() if item.strip()]


def parse_names(raw: str) -> list[str]:
    return [n.strip() for n in re.split(r"[\n,]", raw) if n.strip()]


def selected(rel: str, paths: list[str], exclude: list[str]) -> bool:
    parts = rel.split("/")
    if any(e in parts or fnmatch(rel, e) for e in exclude):
        return False
    for entry in paths:
        entry = entry.rstrip("/")
        if entry in ("", ".") or (any(c in entry for c in "*?[") and fnmatch(rel, entry)):
            return True
        if rel == entry or rel.startswith(entry + "/"):
            return True
    return False


def repo_files(root: Path) -> list[str]:
    result = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True)
    if result.returncode == 0:
        return [n for n in result.stdout.decode("utf-8").split("\0") if n]
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def text_of(path: Path) -> str | None:
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def scan(root: Path, names: list[str], paths: list[str], exclude: list[str]) -> int:
    patterns = [re.compile(re.escape(name), re.I) for name in names]
    errors = 0
    for rel in repo_files(root):
        if not selected(rel, paths, exclude) or (text := text_of(root / rel)) is None:
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            if any(p.search(line) for p in patterns):
                errors += 1
                # The name itself never reaches the log: the point is to keep it out of public places.
                print(f"::error file={rel},line={number}::private name found")
    print(f"{errors} error(s)")
    return 1 if errors else 0


def main() -> None:
    names = parse_names(os.environ.get("PRIVATE_NAMES", ""))
    if not names:
        print("No private names given: skipped")
        return
    for name in names:
        print(f"::add-mask::{name}")
    paths = lines_of(os.environ.get("PATHS", ".")) or ["."]
    sys.exit(scan(Path("."), names, paths, lines_of(os.environ.get("EXCLUDE", ""))))


if __name__ == "__main__":
    main()
