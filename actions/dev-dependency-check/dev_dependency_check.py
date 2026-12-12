import os
import re
import sys
import tomllib
from fnmatch import fnmatchcase
from pathlib import Path


def lines_of(raw: str) -> list[str]:
    return [item.strip() for item in raw.splitlines() if item.strip()]


def base_selected(base_ref: str, base_refs: list[str]) -> bool:
    """An empty base ref means the caller is not a PR (or does not care): always check."""
    return not base_ref or any(fnmatchcase(base_ref, glob) for glob in base_refs)


def collect(project: dict) -> list[tuple[str, str]]:
    """Returns (where, requirement) for [project].dependencies and every optional-dependencies group."""
    found = [("dependencies", req) for req in project.get("dependencies", [])]
    for group, reqs in (project.get("optional-dependencies") or {}).items():
        found += [(f"optional-dependencies.{group}", req) for req in reqs]
    return found


def version_spec(requirement: str) -> str:
    """Drops the name, extras and environment marker, so a name like `devtools` never matches."""
    spec = requirement.split(";", 1)[0]
    return re.sub(r"^\s*[A-Za-z0-9][A-Za-z0-9._-]*\s*(\[[^\]]*\])?", "", spec).strip()


def offenders(deps: list[tuple[str, str]], patterns: list[re.Pattern]) -> list[tuple[str, str]]:
    return [
        (where, req)
        for where, req in deps
        if any(p.search(version_spec(req)) for p in patterns)
    ]


def main() -> None:
    if not base_selected(os.environ.get("BASE_REF", ""), lines_of(os.environ.get("BASE_REFS", ""))):
        print(f"Base branch '{os.environ['BASE_REF']}' is not guarded: skipped")
        return
    path = Path(os.environ.get("PYPROJECT") or "pyproject.toml")
    patterns = [re.compile(p) for p in lines_of(os.environ.get("PATTERNS", ""))]
    patterns += [re.compile(p) for p in lines_of(os.environ.get("EXTRA_PATTERNS", ""))]
    project = tomllib.loads(path.read_text(encoding="utf-8")).get("project", {})
    bad = offenders(collect(project), patterns)
    for where, req in bad:
        print(f"::error file={path}::{where}: '{req}' pins a pre-release version")
    print(f"{len(bad)} pre-release dependenc{'y' if len(bad) == 1 else 'ies'} found")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
