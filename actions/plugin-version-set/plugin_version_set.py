import json
import os
import re
import sys
from pathlib import Path


def fail(message: str) -> None:
    print(f"::error title=plugin-version-set::{message}", file=sys.stderr)
    sys.exit(1)


def with_version(manifest: dict, version: str) -> dict:
    """The manifest with `version` set in place, or right after `name` when it is new."""
    if "version" in manifest:
        return {**manifest, "version": version}
    result = {}
    for key, value in manifest.items():
        result[key] = value
        if key == "name":
            result["version"] = version
    result.setdefault("version", version)
    return result


def set_version(plugin_dir: Path, version: str) -> None:
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        fail(f"version must be x.y.z (got '{version}')")
    path = plugin_dir / ".claude-plugin" / "plugin.json"
    if not path.is_file():
        fail(f"{path} not found")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps(with_version(manifest, version), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{path}: version {version}")


def main() -> None:
    set_version(Path(os.environ.get("PLUGIN_DIR") or "."), os.environ.get("PLUGIN_VERSION", "").strip())


if __name__ == "__main__":
    main()
