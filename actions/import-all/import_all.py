import importlib
import os
import sys
import traceback
from fnmatch import fnmatch
from pathlib import Path


def fail(message: str) -> None:
    print(f"::error title=import-all::{message}", file=sys.stderr)
    sys.exit(1)


def lines_of(raw: str) -> list[str]:
    return [item.strip() for item in raw.splitlines() if item.strip()]


def module_names(package: str, root: Path) -> list[str]:
    """Every module of the package found on disk, the package itself first."""
    folder = root / package.replace(".", "/")
    if not folder.is_dir():
        fail(f"package folder {folder} not found")
    names = [package]
    for path in sorted(folder.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        parts = path.relative_to(root).with_suffix("").parts
        if parts[-1] == "__init__":
            parts = parts[:-1]
        name = ".".join(parts)
        if name != package:
            names.append(name)
    return names


def is_excluded(name: str, patterns: list[str]) -> bool:
    # A __main__ module starts the app when imported: never part of the check.
    return name.endswith(".__main__") or any(fnmatch(name, pattern) for pattern in patterns)


def import_all(names: list[str]) -> dict[str, str]:
    """Imports each module in-process; returns the traceback of every one that failed."""
    failures: dict[str, str] = {}
    for name in names:
        try:
            importlib.import_module(name)
        # SystemExit and friends at module level are failures too, not reasons to stop the run.
        except BaseException:
            failures[name] = traceback.format_exc()
    return failures


def report(total: int, skipped: int, failures: dict[str, str]) -> None:
    for name, trace in failures.items():
        print(f"::group::FAILED {name}")
        print(trace)
        print("::endgroup::")
        print(f"::error title=import-all::cannot import {name}")
    print(f"Imported {total - len(failures)}/{total} module(s), {skipped} skipped, {len(failures)} failed")
    for name in failures:
        print(f"  - {name}")


def main(env: dict[str, str]) -> int:
    package = env.get("PACKAGE", "").strip()
    if not package:
        fail("package is required")
    if env.get("QT_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = env["QT_PLATFORM"]
    root = Path(env.get("WORKING_DIRECTORY") or ".").resolve()
    # The project is normally installed; this keeps a plain checkout importable too.
    sys.path.insert(0, str(root))

    patterns = lines_of(env.get("EXCLUDE", ""))
    candidates = module_names(package, root)
    names = [name for name in candidates if not is_excluded(name, patterns)]
    failures = import_all(names)
    report(len(names), len(candidates) - len(names), failures)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(dict(os.environ)))
