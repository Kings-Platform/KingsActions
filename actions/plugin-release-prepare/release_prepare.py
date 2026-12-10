import datetime
import json
import os
import subprocess
import sys
from pathlib import Path

ACTIONS = Path(__file__).resolve().parent.parent
for folder in ("version-bump", "releases-file", "plugin-version-set"):
    sys.path.insert(0, str(ACTIONS / folder))
import plugin_version_set  # noqa: E402
import releases_file  # noqa: E402
import version_bump  # noqa: E402

SUBJECT_PREFIX = "chore(release): "


def fail(message: str) -> None:
    print(f"::error title=plugin-release-prepare::{message}", file=sys.stderr)
    sys.exit(1)


def git(root: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    if result.returncode != 0:
        fail(f"git {args[0]} failed: {result.stderr.strip()}")
    return result.stdout


def existing_release_commit(root: Path, sha: str, branch: str) -> str | None:
    """The bot commit a previous attempt pushed right on top of `sha`, if any. The tags point at it,
    not at `sha`, so this is what makes a re-run reuse the versions instead of bumping again."""
    git(root, "fetch", "--quiet", "origin", branch)
    log = git(root, "log", "--format=%H %P%x09%s", "--reverse", "--ancestry-path", f"{sha}..FETCH_HEAD")
    for line in log.splitlines():
        hashes, _, subject = line.partition("\t")
        commit, *parents = hashes.split()
        if parents[:1] == [sha] and subject.startswith(SUBJECT_PREFIX):
            return commit
    return None


def message(matrix: list[dict]) -> str:
    return SUBJECT_PREFIX + ", ".join(f"{p['name']} {p['tag']}" for p in matrix) + " [skip ci]"


def releases_row(name: str, tag: str) -> str:
    url = (f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/"
           f"{os.environ.get('GITHUB_REPOSITORY', '')}/releases/tag/{tag}")
    date = datetime.datetime.now(datetime.UTC).date().isoformat()
    cell = releases_file.cell
    return f"| {cell(name)} | {cell(tag)} | {date} | [{cell(tag)}]({url}) |"


def prepare(root: Path, plugins: list[dict], bump: str, sha: str, branch: str, releases_path: str) -> dict:
    if bump not in ("major", "minor", "patch"):
        fail(f"bump must be major, minor or patch (got '{bump}')")
    if release_sha := existing_release_commit(root, sha, branch):
        print(f"Commit {release_sha[:7]} already releases {sha[:7]}; reusing its versions.")
        matrix = []
        for p in plugins:
            manifest = json.loads(git(root, "show", f"{release_sha}:{p['dir']}/.claude-plugin/plugin.json"))
            matrix.append({**p, "version": manifest["version"], "tag": f"{manifest['version']}-{p['suffix']}"})
        return {"matrix": matrix, "message": message(matrix), "release-sha": release_sha}

    matrix = []
    for p in plugins:
        base = version_bump.latest_released_version("", f"-{p['suffix']}")
        version = version_bump.bumped(base, bump)
        tag = f"{version}-{p['suffix']}"
        print(f"{p['name']}: {'.'.join(map(str, base))} + {bump} -> {tag}")
        plugin_version_set.set_version(root / p["dir"], version)
        if releases_path:
            path = root / releases_path
            current = path.read_text(encoding="utf-8") if path.exists() else ""
            path.write_text(releases_file.updated(current, p["name"], releases_row(p["name"], tag)), encoding="utf-8")
        matrix.append({**p, "version": version, "tag": tag})
    return {"matrix": matrix, "message": message(matrix), "release-sha": ""}


def main() -> None:
    plugins = json.loads(os.environ.get("PLUGINS") or "[]")
    if not plugins:
        fail("no plugins to release")
    result = prepare(Path(os.environ.get("PLUGIN_PATH") or "."), plugins, os.environ.get("BUMP", ""),
                     os.environ["SHA"], os.environ["BRANCH"], os.environ.get("RELEASES_PATH", ""))
    if github_output := os.environ.get("GITHUB_OUTPUT"):
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"matrix={json.dumps(result['matrix'], separators=(',', ':'))}\n")
            f.write(f"message={result['message']}\n")
            f.write(f"release-sha={result['release-sha']}\n")


if __name__ == "__main__":
    main()
