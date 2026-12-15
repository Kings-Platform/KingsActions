import json
import os
import re
import subprocess

METHODS = ("squash", "merge", "rebase")
RELEASE_TYPE = re.compile(r"\[(major|minor|patch)\]", re.IGNORECASE)


def gh(*args: str, check: bool = True) -> str:
    result = subprocess.run(["gh", *args], capture_output=True, text=True)
    if check and result.returncode != 0:
        # Output is captured, so without this the job log shows only the exit status.
        print(f"::error title=gh {args[0]}::{(result.stderr or result.stdout).strip()}")
        raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
    return result.stdout


def split(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def changed_paths(repository: str, number: str) -> list[str]:
    """Every path the PR touches, paginated; a rename lists the old path too, since it leaves that folder."""
    jq = ".[] | .filename, (.previous_filename // empty)"
    out = gh("api", "--paginate", f"repos/{repository}/pulls/{number}/files?per_page=100", "--jq", jq)
    return out.split()


def check_is_green(repository: str, sha: str, name: str) -> bool:
    """True when the latest run of the check named `name` on `sha` finished successfully."""
    jq = f'.check_runs[] | select(.name == "{name}") | "\\(.status) \\(.conclusion)"'
    out = gh("api", "--paginate", f"repos/{repository}/commits/{sha}/check-runs?per_page=100", "--jq", jq)
    states = out.split("\n")
    return states != [""] and all(state.strip() == "completed success" for state in states if state.strip())


def pull_numbers(repository: str, number: str, sha: str) -> list[str]:
    """The PR of the event, or every open PR whose head is `sha` when the event is a finished workflow."""
    if number:
        return [number]
    out = gh("api", "--paginate", f"repos/{repository}/commits/{sha}/pulls?per_page=100",
             "--jq", '.[] | select(.state == "open" and .head.sha == "' + sha + '") | .number')
    return out.split()


def reasons(pull: dict, paths: list[str], allowed: list[str], prefixes: list[str]) -> list[str]:
    """Why the PR is not a CI-only change; empty when it is."""
    found = []
    author = pull["user"]["login"]
    if author not in allowed:
        found.append(f"o autor `{author}` não está entre os permitidos ({', '.join(f'`{a}`' for a in allowed)})")
    outside = sorted(path for path in paths if not path.startswith(tuple(prefixes)))
    if outside:
        shown = ", ".join(f"`{path}`" for path in outside[:5]) + (" e outros" if len(outside) > 5 else "")
        found.append(f"há arquivos fora de {', '.join(f'`{p}`' for p in prefixes)}: {shown}")
    if RELEASE_TYPE.search(pull["title"]):
        found.append("o título pede release (`[MAJOR]`, `[MINOR]` ou `[PATCH]`)")
    return found


def refuse(repository: str, number: str, label: str, why: list[str]) -> None:
    gh("pr", "merge", number, "--disable-auto", "-R", repository, check=False)
    gh("api", "-X", "DELETE", f"repos/{repository}/issues/{number}/labels/{label}", check=False)
    lines = "\n".join(f"- {item}" for item in why)
    body = f"Auto-merge desligado (se havia) e o label `{label}` removido: este PR não é só de CI.\n\n{lines}"
    gh("pr", "comment", number, "-R", repository, "--body", body)
    print(f"::notice title=ci-batch::label removed: {'; '.join(why)}")


def process(repository: str, number: str, label: str, method: str, allowed: list[str], prefixes: list[str], check: str) -> None:
    pull = json.loads(gh("api", f"repos/{repository}/pulls/{number}"))
    if label not in [item["name"] for item in pull["labels"]]:
        print(f"::notice title=ci-batch::PR #{number} has no '{label}' label, nothing to do")
        return
    if pull["draft"]:
        print(f"::notice title=ci-batch::PR #{number} is a draft, it merges once it is ready")
        return

    why = reasons(pull, changed_paths(repository, number), allowed, prefixes)
    if why:
        refuse(repository, number, label, why)
        return
    sha = pull["head"]["sha"]
    if not check_is_green(repository, sha, check):
        print(f"::notice title=ci-batch::PR #{number}: check '{check}' is not green yet, a later run merges it")
        return
    # Merging directly (not --auto) is what honors the App's ruleset bypass; the head pin refuses a push that landed meanwhile.
    gh("pr", "merge", number, f"--{method}", "--match-head-commit", sha, "-R", repository)
    print(f"::notice title=ci-batch::PR #{number} merged ({method})")


def main() -> None:
    repository, label = os.environ["REPOSITORY"], os.environ["LABEL"]
    method = os.environ["MERGE_METHOD"]
    if method not in METHODS:
        raise SystemExit(f"::error title=ci-batch::merge-method must be one of {', '.join(METHODS)}, got '{method}'")
    number, sha = os.environ.get("PR_NUMBER", ""), os.environ.get("HEAD_SHA", "")
    if not number and not sha:
        raise SystemExit("::error title=ci-batch::pr-number or head-sha is required")
    allowed, prefixes = split(os.environ["ALLOWED_AUTHORS"]), split(os.environ["ALLOWED_PATHS"])
    for item in pull_numbers(repository, number, sha):
        process(repository, item, label, method, allowed, prefixes, os.environ["REQUIRED_CHECK"])


if __name__ == "__main__":
    main()
