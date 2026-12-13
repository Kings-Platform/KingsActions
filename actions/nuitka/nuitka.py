import importlib
import os
import shlex
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

MODES = ("onefile", "standalone")

REQUIRED_ATTRS = [
    "__app_name__",
    "__version__",
    "__icon_win__",
    "__company__",
    "__description__",
    "__copyright__",
]


def entry_module_name(pyproject: Path) -> str:
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    return data["project"]["name"].replace("-", "_")


def check_required_attrs(module) -> None:
    missing = [attr for attr in REQUIRED_ATTRS if not hasattr(module, attr)]
    if missing:
        print(
            f"::error title=nuitka::missing attributes in {module.__name__}: "
            f"{', '.join(missing)}. Every module using the 'nuitka' action must expose: "
            f"{', '.join(REQUIRED_ATTRS)}.",
            file=sys.stderr,
        )
        sys.exit(1)


def build_command(
    python: str,
    entry: str,
    module,
    output_dir: Path,
    *,
    plugins: str = "",
    console_mode: str = "disable",
    include_data_dir: str = "",
    include_package_data: str = "",
    extra_args: str = "",
    mode: str = "onefile",
) -> list[str]:
    app_name = module.__app_name__
    win_version = f"{module.__version__}.0"
    return [
        python,
        "-m",
        "nuitka",
        f"--{mode}",
        "--assume-yes-for-downloads",
        "--show-progress",
        *(f"--enable-plugin={plugin}" for plugin in plugins.split()),
        f"--windows-console-mode={console_mode}",
        f"--windows-icon-from-ico={module.__icon_win__}",
        f"--windows-product-name={app_name}",
        f"--windows-product-version={win_version}",
        f"--windows-file-version={win_version}",
        f"--windows-company-name={module.__company__}",
        f"--windows-file-description={module.__description__}",
        f"--copyright={module.__copyright__}",
        *(f"--include-data-dir={pair.replace('{entry}', entry)}" for pair in include_data_dir.split()),
        "--include-data-files=pyproject.toml=pyproject.toml",
        *(f"--include-package-data={package}" for package in include_package_data.split()),
        # POSIX quoting on every OS: quote values with spaces and use forward slashes in paths.
        *shlex.split(extra_args),
        f"--output-filename={app_name}",
        f"--output-dir={output_dir}",
        entry,
    ]


def locate_dist(output_dir: Path, entry: str, app_name: str, mode: str) -> tuple[Path, Path]:
    """Returns (dist folder, exe). Standalone's <entry>.dist folder is renamed to the app name."""
    if mode == "onefile":
        return output_dir, output_dir / f"{app_name}.exe"
    built = output_dir / f"{entry}.dist"
    if not built.is_dir():
        print(
            f"::error title=nuitka::standalone build folder not found: expected {built}. "
            "Check that 'extra-args' does not change the output (--output-dir, --onefile, --standalone).",
            file=sys.stderr,
        )
        sys.exit(1)
    final = output_dir / app_name
    if final.exists():
        shutil.rmtree(final)
    built.rename(final)
    return final, final / f"{app_name}.exe"


def main() -> None:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    entry = entry_module_name(root / "pyproject.toml")

    # Defensive fallback: when the interpreter has no editable install of the package (no venv,
    # global environment), the module in `root` must still be importable.
    sys.path.insert(0, str(root))

    print(f"Importing entry module: {entry}")
    module = importlib.import_module(entry)
    check_required_attrs(module)

    mode = os.environ.get("NUITKA_MODE") or "onefile"
    if mode not in MODES:
        print(f"::error title=nuitka::invalid mode '{mode}' (use {' or '.join(MODES)}).", file=sys.stderr)
        sys.exit(1)

    app_name = module.__app_name__
    output_dir = root / "dist"

    # A fixed NUITKA_CACHE_DIR (instead of the appdirs default) lets actions/cache persist the
    # folder between runs; the runner is a fresh VM every time, so otherwise each run starts cold.
    cache_dir = root / ".nuitka-cache"
    env = {**os.environ, "PYTHONUNBUFFERED": "1", "NUITKA_CACHE_DIR": str(cache_dir)}

    print(f"Building the .exe with Nuitka ({app_name} {module.__version__})...")
    cmd = build_command(
        sys.executable,
        entry,
        module,
        output_dir,
        plugins=os.environ.get("NUITKA_PLUGINS", ""),
        console_mode=os.environ.get("NUITKA_CONSOLE_MODE") or "disable",
        include_data_dir=os.environ.get("NUITKA_INCLUDE_DATA_DIR", ""),
        include_package_data=os.environ.get("NUITKA_INCLUDE_PACKAGE_DATA", ""),
        extra_args=os.environ.get("NUITKA_EXTRA_ARGS", ""),
        mode=mode,
    )
    subprocess.run(cmd, cwd=root, env=env, check=True)

    dist_path, exe_path = locate_dist(output_dir, entry, app_name, mode)
    print(f"Built at: {exe_path}")

    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"app-name={app_name}\n")
            f.write(f"company={module.__company__}\n")
            f.write(f"exe-path={exe_path}\n")
            f.write(f"dist-path={dist_path}\n")


if __name__ == "__main__":
    main()
