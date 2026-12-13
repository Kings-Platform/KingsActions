import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request


def auth_env(token: str) -> dict[str, str]:
    """Hands the token to git through the environment: argv and the remote URL stay free of it."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        print(f"::add-mask::{basic}")
        env.update(
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0="http.extraheader",
            GIT_CONFIG_VALUE_0=f"Authorization: Basic {basic}",
        )
    return env


def fail(message: str) -> None:
    print(f"::error title=wiki-wait::{message}")
    sys.exit(1)


def merged_pull_request(api: str, repository: str, sha: str, token: str) -> str:
    """The number of the pull request that landed `sha`, or '' for a direct push."""
    request = urllib.request.Request(
        f"{api}/repos/{repository}/commits/{sha}/pulls",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            pulls = json.load(response)
    except (urllib.error.URLError, ValueError) as error:
        fail(f"Reading the pull requests of {sha} failed: {error}. The job needs `pull-requests: read`, or pass `pr-number`")
    merged = [pull for pull in pulls if pull.get("merged_at")]
    return str(merged[0]["number"]) if merged else ""


def branch_exists(url: str, branch: str, env: dict[str, str]) -> bool:
    listing = subprocess.run(
        ["git", "ls-remote", "--heads", url, f"refs/heads/{branch}"], env=env, capture_output=True, text=True
    )
    if listing.returncode != 0:
        fail(f"Listing the wiki branches failed (is the wiki enabled?): {listing.stderr.strip()}")
    return bool(listing.stdout.strip())


def main() -> None:
    repository = os.environ["REPOSITORY"]
    token = os.environ.get("TOKEN", "")
    pr_number = os.environ.get("PR_NUMBER", "").strip()
    if not pr_number:
        api = os.environ.get("GITHUB_API_URL") or "https://api.github.com"
        pr_number = merged_pull_request(api, repository, os.environ["SHA"], token)
        if not pr_number:
            print(f"::notice::No merged pull request for {os.environ['SHA']}: no wiki branch to wait for")
            return
    if not re.fullmatch(r"\d+", pr_number):
        fail(f"pr-number '{pr_number}' is not a number")

    branch = f"{os.environ.get('BRANCH_PREFIX', 'pr-')}{pr_number}"
    timeout = int(os.environ.get("TIMEOUT_SECONDS", "600"))
    interval = int(os.environ.get("INTERVAL_SECONDS", "10"))
    server = os.environ.get("GITHUB_SERVER_URL") or "https://github.com"
    url = f"{server}/{repository}.wiki.git"
    env = auth_env(token)

    # wiki-merge pushes the default branch before it deletes the PR branch, so a missing branch
    # means the texts are already published (or the PR never had a wiki change).
    deadline = time.monotonic() + timeout
    while branch_exists(url, branch, env):
        if time.monotonic() >= deadline:
            fail(
                f"The wiki branch '{branch}' still exists after {timeout}s, so its texts are not published yet. "
                f"The wiki-sync run of PR #{pr_number} has not finished or it failed (a merge conflict keeps the branch): "
                "fix it and re-run this job"
            )
        print(f"Wiki branch '{branch}' still exists: waiting for the wiki sync of PR #{pr_number}")
        time.sleep(interval)
    print(f"Wiki branch '{branch}' is gone or never existed: the published wiki is current")


if __name__ == "__main__":
    main()
