import json
from pathlib import Path

MARKETPLACE = Path(".claude-plugin") / "marketplace.json"
MANIFEST = Path(".claude-plugin") / "plugin.json"


def find_plugins(root: Path) -> list[tuple[str, Path]]:
    """(name, directory) of every local plugin: the marketplace entries with a relative source,
    plus the repo root when it is a plugin itself. Directories are relative to `root`."""
    plugins: list[tuple[str, Path]] = []
    marketplace = root / MARKETPLACE
    if marketplace.is_file():
        data = json.loads(marketplace.read_text(encoding="utf-8"))
        plugin_root = (data.get("metadata") or {}).get("pluginRoot", "")
        for entry in data.get("plugins", []):
            source = entry.get("source")
            # Object sources (github, git url, npm) live in other repos: nothing to check here.
            if not isinstance(source, str):
                continue
            if not source.startswith("./") and plugin_root:
                source = f"{plugin_root.rstrip('/')}/{source}"
            plugins.append((entry["name"], Path(source)))
    if (root / MANIFEST).is_file() and not any(d == Path(".") for _, d in plugins):
        name = json.loads((root / MANIFEST).read_text(encoding="utf-8")).get("name", root.resolve().name)
        plugins.append((name, Path(".")))
    return plugins


def contains(directory: Path, file: str) -> bool:
    """Whether a repo-relative file path lies inside a repo-relative plugin directory."""
    if directory == Path("."):
        return True
    return Path(file).parts[: len(directory.parts)] == directory.parts
