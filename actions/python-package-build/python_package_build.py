import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

# Backends that read the version from git tags.
VCS_BACKENDS = re.compile(r"hatch[-_]vcs|setuptools[-_]scm|versioningit|dunamai", re.IGNORECASE)


def fail(message: str) -> None:
    print(f"::error title=python-package-build::{message}", file=sys.stderr)
    sys.exit(1)


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True, text=True)


def uses_vcs_version(root: Path) -> bool:
    pyproject = root / "pyproject.toml"
    return pyproject.is_file() and bool(VCS_BACKENDS.search(pyproject.read_text(encoding="utf-8")))


def check_history(root: Path) -> None:
    if not uses_vcs_version(root):
        return
    if git("rev-parse", "--is-shallow-repository").stdout.strip() == "true":
        fail("the checkout is shallow, but the build backend reads the version from git. "
             "Use actions/checkout with fetch-depth: 0 so the history and tags are present")
    if git("describe", "--tags", "--abbrev=0").returncode != 0:
        # A repository with no release tag has not had its first release yet: a check build gets the
        # 0.1.dev fallback, which is expected. The release build tags first, so it never lands here.
        # Pre-release tags (1.0.0-dev.1) do not count: they sit on branches that a squash leaves behind.
        if not any("-" not in tag for tag in git("tag", "--list").stdout.split()):
            print("::warning title=python-package-build::no release tag yet (before the first release); "
                  "the build uses the backend's development version")
            return
        fail("no git tag is reachable from this commit, so the version would be a 0.1.dev fallback. "
             "Fetch the tags (fetch-depth: 0) or tag the release first")


def build(dist: Path) -> None:
    shutil.rmtree(dist, ignore_errors=True)
    if subprocess.run([sys.executable, "-m", "build", "--outdir", str(dist)]).returncode != 0:
        fail("python -m build failed")


def version_of(filename: str) -> str:
    """Version from a wheel (name-version-tags.whl) or sdist (name-version.tar.gz) filename."""
    if filename.endswith(".whl"):
        return filename.split("-")[1]
    if filename.endswith(".tar.gz"):
        return filename.removesuffix(".tar.gz").rsplit("-", 1)[1]
    fail(f"unexpected file in the dist folder: {filename}")


def same_version(built: str, expected: str) -> bool:
    built, expected = built.lstrip("v"), expected.lstrip("v")
    if built == expected:
        return True
    # 1.0 and 1.0.0 are the same version.
    if all(re.fullmatch(r"\d+(\.\d+)*", v) for v in (built, expected)):
        a, b = [tuple(int(n) for n in v.split(".")) for v in (built, expected)]
        size = max(len(a), len(b))
        return a + (0,) * (size - len(a)) == b + (0,) * (size - len(b))
    return False


def check_versions(files: list[str], expected: str) -> str:
    versions = {version_of(name) for name in files}
    if len(versions) != 1:
        fail(f"the built files disagree on the version: {sorted(versions)}")
    version = versions.pop()
    if expected and not same_version(version, expected):
        fail(f"the build produced version {version}, expected {expected}. "
             "The backend probably read another tag: check that the release tag points at this commit")
    return version


def append(path: str | None, text: str) -> None:
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)


def main(env: dict[str, str]) -> int:
    root = Path(env.get("WORKING_DIRECTORY") or ".").resolve()
    os.chdir(root)
    if env.get("FETCH_CHECK", "true") == "true":
        check_history(root)

    dist = root / "dist"
    build(dist)
    files = sorted(p.name for p in dist.iterdir() if p.is_file())
    if not files:
        fail("the build produced no files")
    version = check_versions(files, env.get("EXPECTED_VERSION", ""))

    print(f"Built {version}: {', '.join(files)}")
    append(env.get("GITHUB_STEP_SUMMARY"), "### Package build\n\n" + f"Version `{version}`\n\n"
           + "".join(f"- `{name}`\n" for name in files))
    append(env.get("GITHUB_OUTPUT"),
           f"dist-dir={dist}\nversion={version}\nfiles={json.dumps(files)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(dict(os.environ)))
