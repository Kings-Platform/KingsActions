import json
import os
import re
import subprocess
import sys


def glob_to_regex(glob: str) -> re.Pattern:
    """A path filter as GitHub reads it: `**` crosses a `/`, `*` and `?` do not."""
    out, i = [], 0
    while i < len(glob):
        if glob.startswith("**", i):
            out.append(".*")
            i += 2
            continue
        char = glob[i]
        out.append("[^/]*" if char == "*" else "[^/]" if char == "?" else re.escape(char))
        i += 1
    return re.compile("".join(out) + r"\Z")


def parse_paths(raw: str) -> list[str]:
    return [line.strip() for line in raw.splitlines() if line.strip()]


def matches(files: list[str], globs: list[str]) -> bool:
    """Empty globs = any file counts."""
    patterns = [glob_to_regex(glob) for glob in globs]
    return any(not patterns or any(p.match(f) for p in patterns) for f in files)


def changed_files(repository: str, number: str) -> list[str]:
    """Names of the files the PR touches, a rename counting both its old and new path."""
    jq = ".[] | .filename, (.previous_filename // empty)"
    result = subprocess.run(["gh", "api", "--paginate", f"repos/{repository}/pulls/{number}/files?per_page=100", "--jq", jq],
                            capture_output=True, text=True)
    if result.returncode != 0:
        print(f"::error title=eval-scope::could not list the PR files: {(result.stderr or result.stdout).strip()}", file=sys.stderr)
        sys.exit(1)
    return result.stdout.splitlines()


def decide(env: dict, list_files=changed_files) -> tuple[bool, str]:
    """(run, reason). The cheap checks come first; the API is read only when they pass."""
    if env.get("EVENT_NAME") != "pull_request":
        return False, "not a pull request"
    if env.get("DRAFT") == "true":
        return False, "the PR is a draft"
    if env.get("HEAD_REPO") != env.get("REPOSITORY"):
        return False, "the PR comes from a fork (no secrets)"
    globs = parse_paths(env.get("EVAL_PATHS", ""))
    if not matches(list_files(env["REPOSITORY"], env["PR_NUMBER"]), globs):
        return False, "the PR changes nothing under the eval paths"
    return True, "the PR changes files under the eval paths" if globs else "eval paths not set: any change counts"


def write_output(name: str, value: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"{name}={value}\n")


def main() -> None:
    run, reason = decide(os.environ)
    print(f"::notice title=eval-scope::eval {'runs' if run else 'skipped'}: {reason}")
    write_output("run", json.dumps(run))


if __name__ == "__main__":
    main()
