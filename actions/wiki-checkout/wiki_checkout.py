import base64
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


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


def git(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], env=env, check=False, capture_output=True, text=True)


def fail(message: str) -> None:
    print(f"::error title=wiki-checkout::{message}")
    sys.exit(1)


def write_line(variable: str, line: str) -> None:
    target = os.environ.get(variable)
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")


def timestamp(date: str) -> int:
    # Checked here because git reads a text it doesn't understand as "now".
    try:
        # Before 3.11, fromisoformat doesn't read a trailing Z.
        moment = datetime.fromisoformat(re.sub(r"[Zz]$", "+00:00", date))
    except ValueError:
        fail(f"date '{date}' is not ISO 8601, e.g. 2026-03-01T12:00:00Z")
    return int((moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).timestamp())  # noqa: UP017 (datetime.UTC needs 3.11)


def check_out_at(folder: str, date: str, moment: int, env: dict[str, str]) -> None:
    found = git(["-C", folder, "rev-list", "-1", "--first-parent", f"--before=@{moment} +0000", "HEAD"], env)
    commit = found.stdout.strip()
    if found.returncode != 0 or not commit:
        fail(f"The wiki has no commit at or before {date} {found.stderr.strip()}".rstrip())
    switched = git(["-C", folder, "checkout", "--quiet", "--detach", commit], env)
    if switched.returncode != 0:
        fail(f"Checking out the wiki of {date} failed: {switched.stderr.strip()}")


def main() -> None:
    repository = os.environ["REPOSITORY"]
    pr_number = os.environ.get("PR_NUMBER", "").strip()
    prefix = os.environ.get("BRANCH_PREFIX", "pr-")
    env_name = os.environ["ENV_NAME"]
    destination = os.environ["DESTINATION"]
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", env_name):
        fail(f"env-name '{env_name}' is not a valid environment variable name")

    server = os.environ.get("GITHUB_SERVER_URL") or "https://github.com"
    url = f"{server}/{repository}.wiki.git"
    env = auth_env(os.environ.get("WIKI_TOKEN", ""))
    date = os.environ.get("DATE", "").strip()
    moment = timestamp(date) if date else None

    branch = ""
    if pr_number and not date:
        candidate = f"{prefix}{pr_number}"
        listing = git(["ls-remote", "--heads", url, f"refs/heads/{candidate}"], env)
        if listing.returncode != 0:
            fail(f"Listing the wiki branches failed (is the wiki enabled?): {listing.stderr.strip()}")
        if listing.stdout.strip():
            branch = candidate

    command = ["clone", "--single-branch"] if date else ["clone", "--depth", "1"]
    if branch:
        command += ["--branch", branch]
    clone = git([*command, url, destination], env)
    if clone.returncode != 0:
        fail(f"Cloning the wiki failed (is it enabled and does it have a page?): {clone.stderr.strip()}")

    if date:
        check_out_at(destination, date, moment, env)

    path = str(Path(destination).resolve())
    source = f"branch '{branch}'" if branch else "the published branch"
    if date:
        source += f" as of {date}"
    print(f"Wiki of {repository}: using {source} at {path}")
    write_line("GITHUB_ENV", f"{env_name}={path}")
    write_line("GITHUB_OUTPUT", f"path={path}")
    write_line("GITHUB_OUTPUT", f"branch={branch}")


if __name__ == "__main__":
    main()
