import json
import os
import subprocess
from urllib.parse import quote


def gh(*args: str) -> str:
    result = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8")
    if result.returncode != 0:
        # Output is captured, so without this the job log shows only the exit status.
        print(f"::error title=gh {args[0]}::{(result.stderr or result.stdout).strip()}")
        raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
    return result.stdout


def split(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def unreadable(number: str, what: str) -> SystemExit:
    return SystemExit(f"::error title=gitflow-sync-merge::cannot read {what} of PR #{number}, nothing merged")


def read(pull: dict, number: str) -> dict:
    """The fields the decision needs. A missing one is an error: the PR is never merged on a guess."""
    base, head = pull.get("base") or {}, pull.get("head") or {}
    fields = {
        "state": pull.get("state"),
        "draft": pull.get("draft"),
        "base": base.get("ref"),
        "base_repo": (base.get("repo") or {}).get("full_name"),
        "head_repo": (head.get("repo") or {}).get("full_name"),
        "sha": head.get("sha"),
        "author": (pull.get("user") or {}).get("login"),
        "commits": pull.get("commits"),
    }
    missing = [name for name, value in fields.items() if value is None or value == ""]
    if missing or not isinstance(fields["draft"], bool) or not isinstance(fields["commits"], int):
        raise unreadable(number, ", ".join(missing) or "the fields")
    return fields


def ahead_by(repository: str, source: str, sha: str, number: str) -> int:
    out = gh("api", f"repos/{repository}/compare/{quote(source, safe='')}...{sha}?per_page=1", "--jq", ".ahead_by").strip()
    if not out.isdigit():
        raise unreadable(number, f"how far its head is ahead of `{source}`")
    return int(out)


def refusals(pull: dict, target: str, allowed: list[str]) -> list[str]:
    """Why the PR is not a plain carry-back; empty when every condition holds."""
    found = []
    if pull["state"] != "open":
        found.append(f"the PR is {pull['state']}")
    if pull["draft"]:
        found.append("the PR is a draft")
    if pull["base"] != target:
        found.append(f"it targets `{pull['base']}`, not `{target}`")
    if pull["author"].casefold() not in (login.casefold() for login in allowed):
        found.append(f"the author `{pull['author']}` is not among the allowed ones")
    if pull["head_repo"] != pull["base_repo"]:
        found.append(f"it comes from another repository (`{pull['head_repo']}`)")
    if pull["commits"] < 1:
        found.append("it has no commits")
    return found


def process(repository: str, number: str, source: str, target: str, allowed: list[str]) -> None:
    pull = read(json.loads(gh("api", f"repos/{repository}/pulls/{number}")), number)
    why = refusals(pull, target, allowed)
    if not why:
        # The head SHA, not the branch name: the branch can move between this read and the merge.
        extra = ahead_by(repository, source, pull["sha"], number)
        if extra:
            why.append(f"its head has {extra} commit(s) that are not on `{source}`")
    if why:
        print(f"::notice title=gitflow-sync-merge::PR #{number} left alone: {'; '.join(why)}")
        return
    # gh only applies the App's ruleset bypass with --admin (without it the merge is refused as "base branch policy prohibits");
    # the head pin still refuses a push that landed meanwhile.
    gh("pr", "merge", number, "--merge", "--admin", "--match-head-commit", pull["sha"], "-R", repository)
    print(f"::notice title=gitflow-sync-merge::PR #{number} merged (merge commit)")


def main() -> None:
    number = os.environ.get("PR_NUMBER", "")
    if not number:
        raise SystemExit("::error title=gitflow-sync-merge::pr-number is required")
    allowed = split(os.environ["ALLOWED_AUTHORS"])
    process(os.environ["REPOSITORY"], number, os.environ["SOURCE"], os.environ["TARGET"], allowed)


if __name__ == "__main__":
    main()
