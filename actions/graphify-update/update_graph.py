import os
import subprocess
import sys
from pathlib import Path


def changed_files() -> list[str]:
    # --porcelain also lists untracked files (e.g. graphify-out/ on the first run), which a
    # bare `git diff` does not see.
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=True,
    )
    return [line[3:] for line in status.stdout.splitlines() if line]


def force_rebuild(path: Path) -> None:
    """Fallback for when `graphify update` refuses to overwrite the graph (its guard against
    silent shrinkage). The CLI has no --force flag, only the Python API does, hence the patch."""
    import graphify.export as export

    original_to_json = export.to_json
    export.to_json = lambda *a, **kw: original_to_json(*a, **{**kw, "force": True})

    from graphify.watch import _rebuild_code

    ok = _rebuild_code(path)
    if not ok:
        print("::error title=graphify::force fallback failed too", file=sys.stderr)
        sys.exit(1)


def main() -> None:
    target = sys.argv[1] if len(sys.argv) > 1 else "."

    result = subprocess.run(
        [sys.executable, "-m", "graphify", "update", target],
        capture_output=True,
        text=True,
    )
    print(result.stdout)

    forced = False
    if result.returncode != 0:
        print(result.stderr, file=sys.stderr)
        print("::warning title=graphify::update refused, falling back to force")
        forced = True
        force_rebuild(Path(target))

    files = changed_files()
    n = len(files)
    changed = n > 0

    if changed:
        label = f"{n} file(s)" + (" (force)" if forced else "")
        print(f"graphify updated {label} in: {target}")
        for f in files:
            print(f"  - {f}")
    else:
        print("Graph already up to date.")

    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"changed={'true' if changed else 'false'}\n")
            f.write(f"count={n}\n")
            f.write(f"forced={'true' if forced else 'false'}\n")


if __name__ == "__main__":
    main()
