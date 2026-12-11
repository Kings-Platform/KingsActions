import os
import py_compile
import subprocess
import sys
import tempfile
from fnmatch import fnmatch
from pathlib import Path


def lines_of(raw: str) -> list[str]:
    return [item.strip() for item in raw.splitlines() if item.strip()]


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


def compile_all(root: Path, files: list[str]) -> int:
    errors = 0
    # Bytecode goes to a temp dir so the check leaves no __pycache__ behind in the repo.
    with tempfile.TemporaryDirectory() as out:
        for index, rel in enumerate(files):
            try:
                py_compile.compile(str(root / rel), cfile=f"{out}/{index}.pyc", doraise=True)
            except py_compile.PyCompileError as error:
                errors += 1
                line = getattr(error.exc_value, "lineno", None) or 1
                print(f"::error file={rel},line={line}::{error.exc_type_name}: {error.exc_value}")
    print(f"Compiled {len(files)} file(s), {errors} error(s)")
    return errors


def run_tests(root: Path, tests_dir: str, pattern: str) -> int:
    if not (root / tests_dir).is_dir():
        print(f"::error::tests folder {tests_dir} not found")
        return 1
    command = [sys.executable, "-m", "unittest", "discover", "-s", tests_dir, "-p", pattern]
    return subprocess.run(command, cwd=root).returncode


def check(root: Path, env: dict[str, str]) -> int:
    failed = False
    if env.get("COMPILE", "true") == "true":
        paths = lines_of(env.get("PATHS", ".")) or ["."]
        exclude = lines_of(env.get("EXCLUDE", ""))
        files = [r for r in repo_files(root) if r.endswith(".py") and selected(r, paths, exclude)]
        failed = compile_all(root, files) > 0
    if env.get("TESTS_DIR"):
        failed = run_tests(root, env["TESTS_DIR"], env.get("PATTERN") or "test*.py") != 0 or failed
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(check(Path("."), dict(os.environ)))
