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


def makes_version(branch: str, version_branches: str) -> bool:
    """Whether a merge into `branch` makes a version. An empty list, or no branch (a push), is a yes."""
    patterns = [pattern for pattern in re.split(r"[\s,]+", version_branches) if pattern]
    # A pattern that can never match would let every PR through without a word.
    wrong = [pattern for pattern in patterns if pattern.startswith("refs/") or re.search(r"""[\[\]{}\\?+!'"]""", pattern)]
    if wrong:
        raise ValueError(f"version-branches takes branch names, with * or ** as the only wildcards, not {' '.join(wrong)}")
    if not patterns or not branch:
        return True
    # `*` stops at a slash, `**` does not.
    wildcards = {"**": ".*", "*": "[^/]*"}
    return any(
        re.fullmatch("".join(wildcards.get(part) or re.escape(part) for part in re.split(r"(\*\*|\*)", pattern)), branch)
        for pattern in patterns
    )


def gh_json(path: str):
    result = subprocess.run(["gh", "api", path], capture_output=True, text=True)
    if result.returncode != 0:
        print(f"::error title=pr-title-check::could not read {path}: {result.stderr.strip()}", file=sys.stderr)
        sys.exit(1)
    return json.loads(result.stdout)


def fetch_pull(repository: str, sha: str) -> dict | None:
    """The pull request a commit was merged through; None for a direct push. A commit can sit in
    several PRs, so the one whose merge commit it is wins."""
    pulls = gh_json(f"repos/{repository}/commits/{sha}/pulls")
    return next((pull for pull in pulls if pull.get("merge_commit_sha") == sha), pulls[0] if pulls else None)


def fetch_live(repository: str, pr_number: str) -> tuple[str, str]:
    """Current title of the PR and the branch it points to. The event payload of a re-run is the one it
    started with, so an edit of either only shows up through the API."""
    pull = gh_json(f"repos/{repository}/pulls/{pr_number}")
    return pull["title"], pull["base"]["ref"]


def fetch_labels(repository: str, pr_number: str, sha: str, pull: dict | None = None) -> list[str]:
    """Current label names of the PR (by number, else the PR that holds the commit). Read from the
    API: a re-run reuses the event payload it started with, which may predate a label change."""
    if pr_number:
        labels = gh_json(f"repos/{repository}/issues/{pr_number}/labels")
    elif pull is not None:
        labels = pull["labels"]
    elif sha:
        found = fetch_pull(repository, sha)
        labels = found["labels"] if found else []
    else:
        labels = []
    return [label["name"] for label in labels]


def main() -> None:
    env = os.environ
    title, base = env.get("TITLE", ""), env.get("BASE_REF", "")
    if env.get("LIVE_TITLE", "false").lower() == "true" and env.get("PR_NUMBER"):
        title, base = fetch_live(env.get("REPOSITORY", ""), env["PR_NUMBER"])
    required = env.get("REQUIRED", "true").lower() != "false"
    label = env.get("NO_VERSION_LABEL", "")
    repository, pr_number, sha = env.get("REPOSITORY", ""), env.get("PR_NUMBER", ""), env.get("SHA", "")
    # Only a merge to a branch can lose its type silently: a PR check or a manual run has a title to fix.
    guard = env.get("REQUIRE_TYPE_ON_PUSH", "true").lower() != "false" and env.get("EVENT_NAME") == "push" and bool(sha) and not pr_number
    try:
        found = release_type(title, env.get("PATTERN", ""), env.get("NONE_KEYWORD") or "NONE")
        needed = makes_version(base, env.get("VERSION_BRANCHES", ""))
    except (re.error, ValueError) as error:
        print(f"::error title=pr-title-check::invalid pattern: {error}", file=sys.stderr)
        sys.exit(1)

    # The title wins; the PR is only asked about when the title has no type.
    pull = fetch_pull(repository, sha) if found is None and guard and not required else None
    if not needed:
        print(f"::notice title=pr-title-check::a merge into '{base}' makes no version; the title needs no release type.")
        found = None
    elif found is None and label and label in fetch_labels(repository, pr_number, sha, pull):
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
        if guard and pull is not None:
            # The merged subject is what was released from; the PR's current title may have been fixed
            # afterwards, but accepting it would release a commit nobody typed.
            print(
                f"::error title=pr-title-check::PR #{pull['number']} was merged without a release type (commit subject: "
                f"'{first_line}'), so nothing was released. The subject needs [MAJOR|MINOR|PATCH|NONE]"
                + (f" or the PR needs the '{label}' label (then re-run this job)" if label else "")
                + ". Editing the PR title now does not change the merged commit: to release it, run the workflow "
                "manually with a release type where it takes one, or merge a follow-up PR.",
                file=sys.stderr,
            )
            sys.exit(1)
        if guard:
            print(f"::warning title=pr-title-check::direct push without a release type in '{first_line}'; nothing to release.")
        else:
            print(f"::notice title=pr-title-check::no release type in '{first_line}'; nothing to release.")
    else:
        print(f"Release type: {found}")

    github_output = env.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"type={found or ''}\n")


if __name__ == "__main__":
    main()
