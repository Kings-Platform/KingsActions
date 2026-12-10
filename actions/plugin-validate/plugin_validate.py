import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin-lint"))
from plugins import find_plugins  # noqa: E402


def targets(root: Path) -> list[Path]:
    """The root first (its marketplace or manifest), then each plugin directory once."""
    found = [root] if (root / ".claude-plugin").is_dir() else []
    for _, rel in find_plugins(root):
        directory = root / rel
        if directory not in found:
            found.append(directory)
    return found


def main() -> None:
    root = Path(os.environ.get("PLUGIN_PATH") or ".")
    strict = os.environ.get("STRICT", "true").lower() == "true"
    paths = targets(root)
    if not paths:
        print(f"::error title=plugin-validate::no .claude-plugin found in {root}")
        sys.exit(1)
    failed = []
    for path in paths:
        print(f"::group::claude plugin validate {path}")
        result = subprocess.run(["claude", "plugin", "validate", *(["--strict"] if strict else []), str(path)])
        print("::endgroup::")
        if result.returncode != 0:
            failed.append(str(path))
    if failed:
        print(f"::error title=plugin-validate::validation failed: {', '.join(failed)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
