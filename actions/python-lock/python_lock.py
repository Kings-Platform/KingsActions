import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

# A lock records a commit, so pip refuses it as a second URL for a dependency declared with a branch
# or a tag: these lines cannot be constraints.
VCS_LINE = re.compile(r"^(\S+) @ (?:git|hg|svn|bzr)\+")
# Part of the message of the pinned uv for an out of date lock; its exit code is shared with others.
STALE = "needs to be updated, but `--locked` was provided"
# uv's warning when the project sets none: it then takes the one of the running Python, and a lock made
# with another version is reported as out of date.
NO_REQUIRES_PYTHON = "No `requires-python` value found"
EXPORT = (
    "export", "--locked", "--all-extras", "--all-groups",
    # Local paths, workspace members and the project itself are not valid constraints.
    "--no-emit-project", "--no-emit-local",
    "--no-hashes", "--no-annotate", "--no-header",
)


def fail(message: str) -> None:
    print(f"::error title=python-lock::{message}")
    sys.exit(1)


def append(path: str | None, text: str) -> None:
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)


def write_output(name: str, value: str) -> None:
    append(os.environ.get("GITHUB_OUTPUT"), f"{name}={value}\n")


def install_uv(folder: Path, version: str) -> Path:
    """uv in a virtual environment of its own, so the job's Python gets no package from it."""
    venv = folder / "uv"
    windows = os.name == "nt"
    python = venv / ("Scripts/python.exe" if windows else "bin/python")
    # A constraint the job already has must not pick the uv version.
    env = {k: v for k, v in os.environ.items() if k != "PIP_CONSTRAINT"}
    for command in (
        [sys.executable, "-m", "venv", str(venv)],
        [str(python), "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
         "--only-binary=:all:", f"uv=={version}"],
    ):
        if subprocess.run(command, env=env).returncode != 0:
            fail(f"could not install uv {version}: see the output above")
    return venv / ("Scripts/uv.exe" if windows else "bin/uv")


def export(uv: Path, project: Path) -> str:
    # UV_FROZEN would skip the check that --locked asks for, UV_NO_DEV would leave the dev group out.
    env = {k: v for k, v in os.environ.items() if k not in ("UV_FROZEN", "UV_NO_DEV")}
    command = [str(uv), *EXPORT, "--python", sys.executable, "--no-python-downloads", "--color", "never"]
    result = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, encoding="utf-8")
    print(result.stderr, end="")
    unpinned = NO_REQUIRES_PYTHON in result.stderr
    if result.returncode == 0:
        if unpinned:
            print("::warning title=python-lock::pyproject.toml has no requires-python: another Python version "
                  "can make uv.lock look out of date. Set it and run `uv lock`")
        return result.stdout
    if unpinned:
        fail("uv could not export uv.lock and pyproject.toml has no requires-python: set it, run `uv lock` "
             "and commit uv.lock")
    if STALE in result.stderr:
        fail("uv.lock is out of date: run `uv lock` and commit uv.lock")
    fail(f"uv could not export uv.lock (exit {result.returncode}), and did not report it as out of date: "
         "see the uv output above (broken file, network or index, Python version, conflicting extras)")


def constraints(exported: str) -> tuple[str, list[str]]:
    """The exported lines pip accepts as constraints, and the packages left without a limit."""
    lines, skipped = [], []
    for line in exported.splitlines():
        vcs = VCS_LINE.match(line)
        if vcs:
            skipped.append(vcs.group(1))
        else:
            lines.append(line)
    return "".join(f"{line}\n" for line in lines), skipped


def pip_constraint(current: str, file: Path) -> str:
    # pip splits the variable on white space; a file URI has none, whatever the path holds.
    return " ".join([*current.split(), file.as_uri()])


def main(env: dict[str, str]) -> int:
    directory = env.get("WORKING_DIRECTORY") or "."
    project = Path(directory).resolve()
    if not project.is_dir():
        fail(f"working-directory {directory} not found")
    if not (project / "uv.lock").is_file():
        print(f"No uv.lock in {directory}: pip installs are not limited")
        write_output("locked", "false")
        return 0

    # A folder per call: a second call in the same job must not overwrite the first one's file.
    folder = Path(tempfile.mkdtemp(prefix="python-lock-", dir=env.get("RUNNER_TEMP") or None)).resolve()
    uv = install_uv(folder, env.get("UV_VERSION") or "0.14.0")
    text, skipped = constraints(export(uv, project))
    file = folder / "constraints.txt"
    file.write_text(text, encoding="utf-8")
    if skipped:
        print(f"::notice title=python-lock::installed without limit (version control source): {', '.join(skipped)}")
    value = pip_constraint(env.get("PIP_CONSTRAINT", ""), file)
    append(env.get("GITHUB_ENV"), f"PIP_CONSTRAINT={value}\n")
    write_output("locked", "true")
    print(f"PIP_CONSTRAINT={value}")
    return 0


if __name__ == "__main__":
    sys.exit(main(dict(os.environ)))
