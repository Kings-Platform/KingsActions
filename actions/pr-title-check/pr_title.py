import os
import json
import re
import subprocess
import sys

BUMPS = ("major", "minor", "patch")
EXAMPLE = "[KTK-1][MINOR] Add the thing"


def default_pattern(none_keyword: str = "NONE") -> str:
    """`[CARD-1][TYPE] title`, the card bracket optional; the no-release keyword is configurable."""
    types = "|".join([*(bump.upper() for bump in BUMPS), re.escape(none_keyword)])
    return rf"^(\[[A-Z][A-Z0-9]*-\d+\])?\[(?P<type>{types})\]\s+\S"


def release_type(title: str, pattern: str = "", none_keyword: str = "NONE") -> str | None:
    """major, minor, patch or none for the first line of `title`; None when it does not match."""
    compiled = re.compile(pattern or default_pattern(none_keyword), re.IGNORECASE)
    if "type" not in compiled.groupindex:
        raise ValueError("the pattern needs a named group 'type'")
    lines = title.strip().splitlines()
    match = compiled.match(lines[0].strip()) if lines else None
    if not match:
        return None
    found = (match.group("type") or "").lower()
    if found == none_keyword.lower():
        return "none"
    return found if found in BUMPS else None


def gh_json(path: str):
    result = subprocess.run(["gh", "api", path], capture_output=True, text=True)
    if result.returncode != 0:
        print(f"::error title=pr-title-check::could not read {path}: {result.stderr.strip()}", file=sys.stderr)
        sys.exit(1)
    return json.loads(result.stdout)


def fetch_labels(repository: str, pr_number: str, sha: str) -> list[str]:
    """Current label names of the PR (by number, else the PR that holds the commit). Read from the
    API: a re-run reuses the event payload it started with, which may predate a label change."""
    if pr_number:
        labels = gh_json(f"repos/{repository}/issues/{pr_number}/labels")
    elif sha:
        pulls = gh_json(f"repos/{repository}/commits/{sha}/pulls")
        labels = pulls[0]["labels"] if pulls else []
    else:
        labels = []
    return [label["name"] for label in labels]


def main() -> None:
    env = os.environ
    title = env.get("TITLE", "")
    required = env.get("REQUIRED", "true").lower() != "false"
    label = env.get("NO_VERSION_LABEL", "")
    try:
        found = release_type(title, env.get("PATTERN", ""), env.get("NONE_KEYWORD") or "NONE")
    except (re.error, ValueError) as error:
        print(f"::error title=pr-title-check::invalid pattern: {error}", file=sys.stderr)
        sys.exit(1)

    # The title wins; the label is only asked about when the title has no type.
    if found is None and label and label in fetch_labels(env.get("REPOSITORY", ""), env.get("PR_NUMBER", ""), env.get("SHA", "")):
        found = "none"
        print(f"::notice title=pr-title-check::label '{label}': no release.")
    elif found is None:
        first_line = title.strip().splitlines()[0] if title.strip() else ""
        if required:
            print(
                f"::error title=pr-title-check::'{first_line}' has no release type. Set the version in the title "
                f"(MAJOR, MINOR, PATCH or the no-release keyword in brackets, e.g. '{EXAMPLE}')"
                + (f" or add the '{label}' label." if label else "."),
                file=sys.stderr,
            )
            sys.exit(1)
        print(f"::notice title=pr-title-check::no release type in '{first_line}'; nothing to release.")
    else:
        print(f"Release type: {found}")

    github_output = env.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"type={found or ''}\n")


if __name__ == "__main__":
    main()
