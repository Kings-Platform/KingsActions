import base64
import os
import subprocess
import sys
import tempfile


def auth_env(token: str) -> dict[str, str]:
    """Hands the token to git through the environment: argv and the remote URL stay free of it."""
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    print(f"::add-mask::{basic}")
    return {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.extraheader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
    }


def git(args: list[str], env: dict[str, str], cwd: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True)


def fail(message: str) -> None:
    print(f"::error::{message}")
    sys.exit(1)


def require(result: subprocess.CompletedProcess, what: str) -> None:
    if result.returncode != 0:
        fail(f"{what} failed: {result.stderr.strip()}")


def main() -> None:
    token = os.environ["WIKI_TOKEN"]
    repository = os.environ["REPOSITORY"]
    branch = f"{os.environ.get('BRANCH_PREFIX', 'pr-')}{os.environ['PR_NUMBER']}"
    server = os.environ.get("GITHUB_SERVER_URL") or "https://github.com"
    url = f"{server}/{repository}.wiki.git"
    env = auth_env(token)

    listing = git(["ls-remote", "--heads", url, f"refs/heads/{branch}"], env)
    require(listing, "Listing the wiki branches")
    if not listing.stdout.strip():
        print(f"::notice::No wiki branch '{branch}': nothing to merge")
        return

    with tempfile.TemporaryDirectory() as work:
        require(git(["clone", url, work], env), "Cloning the wiki")
        merge = git(
            [
                "-c", f"user.name={os.environ['GIT_USER_NAME']}",
                "-c", f"user.email={os.environ['GIT_USER_EMAIL']}",
                "merge", "--no-ff", "-m", f"Merge wiki for #{os.environ['PR_NUMBER']}", f"origin/{branch}",
            ],
            env,
            work,
        )
        if merge.returncode != 0:
            git(["merge", "--abort"], env, work)
            fail(f"Merging wiki branch '{branch}' into the default branch conflicts; nothing was pushed. Resolve it in the wiki repository")
        require(git(["push", "origin", "HEAD"], env, work), "Pushing the wiki")
        require(git(["push", "origin", "--delete", branch], env, work), f"Deleting the wiki branch '{branch}'")
    print(f"Merged wiki branch '{branch}' and deleted it")


if __name__ == "__main__":
    main()
