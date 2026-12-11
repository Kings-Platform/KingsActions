import os
import re
import subprocess
import sys
from pathlib import Path

SUFFIXES = {".js", ".mjs", ".cjs"}
SKIPPED = {"node_modules", ".git"}
# The file names `node --test` picks up by default.
TEST_NAME_RE = re.compile(r"^(test|test-.+|.+[.\-_]test)\.[cm]?js$")


def js_files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*")
                  if p.suffix in SUFFIXES and p.is_file() and not SKIPPED.intersection(p.parts))


def test_files(folder: Path) -> list[Path]:
    return [p for p in js_files(folder)
            if TEST_NAME_RE.match(p.name) or "test" in p.relative_to(folder).parts[:-1]]


def check_syntax(folders: list[str]) -> int:
    errors = 0
    for folder in folders:
        for path in js_files(Path(folder)):
            result = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
            if result.returncode:
                errors += 1
                match = re.search(rf"{re.escape(str(path))}:(\d+)", result.stderr)
                print(f"::error file={path},line={match.group(1) if match else 1}::node --check failed")
                print(result.stderr, file=sys.stderr)
    return errors


def main(env: dict[str, str]) -> int:
    failed = check_syntax([l.strip() for l in env.get("CHECK_PATHS", "").splitlines() if l.strip()]) > 0
    tests_dir = env.get("TESTS_DIR", "")
    if tests_dir:
        files = test_files(Path(tests_dir)) if Path(tests_dir).is_dir() else []
        if files:
            failed = subprocess.run(["node", "--test", *map(str, files)]).returncode != 0 or failed
        else:
            print(f"::notice::no Node test file in {tests_dir}: skipped")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(dict(os.environ)))
