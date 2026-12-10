import json
import os
import subprocess


def gh(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(["gh", *args], capture_output=True, text=True)
    if check and result.returncode != 0:
        # Output is captured, so without this the job log shows only the exit status.
        print(f"::error title=gh {args[0]}::{result.stderr.strip() or result.stdout.strip()}")
        raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
    return result


def main() -> None:
    target = os.environ["PR_TARGET"]
    branch = os.environ["PR_BRANCH"]
    title = os.environ["PR_TITLE"]

    pr_view = gh("pr", "view", branch, "--json", "state", check=False)
    if pr_view.returncode != 0:
        print(f"Creating PR from {branch} into {target}...")
        gh("pr", "create", "--base", target, "--head", branch, "--title", title, "--body", "")
        return

    state = json.loads(pr_view.stdout)["state"]
    if state == "OPEN":
        print(f"PR for {branch} already exists and is open, skipping creation.")
    elif state == "CLOSED":
        print(f"PR for {branch} exists but is closed. Reopening...")
        gh("pr", "reopen", branch)
    elif state == "MERGED":
        print(f"::warning title=pr-ensure::PR for {branch} was already merged. Nothing to do.")


if __name__ == "__main__":
    main()
