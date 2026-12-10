import importlib.util
from pathlib import Path

ACTIONS = Path(__file__).resolve().parent.parent / "actions"


def load(relative_path: str):
    """Imports an action script by path: the action folders have hyphens, so they are not packages."""
    path = ACTIONS / relative_path
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
