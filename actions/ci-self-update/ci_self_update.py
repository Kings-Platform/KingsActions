import json
import os
import re
import subprocess
import time

METHODS = ("squash", "merge", "rebase")
RELEASE_TYPE = re.compile(r"\[(major|minor|patch)\]", re.IGNORECASE)
# Failures that pass by themselves: GitHub or the network is down for a moment, or another merge moved the base branch.
TRANSIENT = re.compile(
    # REST says "HTTP 502"; GraphQL, which merges, says "non-200 OK status code: 502 Bad Gateway".
    r"(?:HTTP|status code:) (?:5\d\d|429)|rate limit|timed? ?out|timeout|\bEOF\b|INTERNAL_ERROR|GOAWAY"
    r"|connection (?:reset|refused)|broken pipe|network is unreachable|error connecting to"
    r"|something went wrong|base branch was modified",
    re.IGNORECASE,
)
RETRY_WAITS = (5, 15, 30)


def annotation(text: str) -> str:
    """Text for a workflow command, which ends at the first line break unless it is escaped."""
    return text.strip().replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def gh(*args: str, check: bool = True) -> str:
    result = subprocess.run(["gh", *args], capture_output=True, text=True)
    # Repeating a merge is safe: gh succeeds on a PR that is already merged, and the pinned commit still applies.
    for wait in RETRY_WAITS:
        problem = result.stderr or result.stdout
        if result.returncode == 0 or not TRANSIENT.search(problem):
            break
        print(f"::notice title=gh {args[0]}::{annotation(problem)}; trying again in {wait} s")
        time.sleep(wait)
        result = subprocess.run(["gh", *args], capture_output=True, text=True)
    if check and result.returncode != 0:
        # Output is captured, so without this the job log shows only the exit status.
        print(f"::error title=gh {args[0]}::{annotation(result.stderr or result.stdout)}")
        raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
    return result.stdout


def split(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def changed_paths(repository: str, number: str) -> list[str]:
    """Every path the PR touches, paginated; a rename lists the old path too, since it leaves that folder."""
    jq = ".[] | .filename, (.previous_filename // empty)"
    out = gh("api", "--paginate", f"repos/{repository}/pulls/{number}/files?per_page=100", "--jq", jq)
    return out.split()


def commit_authors(repository: str, number: str) -> list[str]:
    """The GitHub login of every commit's author, paginated; "-" for a commit whose email maps to no account."""
    out = gh("api", "--paginate", f"repos/{repository}/pulls/{number}/commits?per_page=100", "--jq", '.[] | (.author.login // "-")')
    return out.split()


def inside(path: str, prefixes: list[str]) -> bool:
    """Whether the path is one of the prefixes or below it: `.github` never lets `.github-x/a` in."""
    return any(path == prefix or path.startswith(prefix.rstrip("/") + "/") for prefix in prefixes)


def reasons(pull: dict, paths: list[str], allowed: list[str], prefixes: list[str], authors: list[str] | None = None) -> list[str]:
    """Why the PR is not a CI-only change; empty when it is."""
    found = []
    if not paths:
        found.append("the PR changes no files")
    author = pull["user"]["login"]
    if author not in allowed:
        found.append(f"o autor `{author}` não está entre os permitidos ({', '.join(f'`{a}`' for a in allowed)})")
    # The opener alone is not enough: anyone with push access can add a commit to the bot's branch.
    strangers = sorted({login for login in authors or [] if login not in allowed})
    if strangers:
        found.append(f"há commits de outros autores: {', '.join(f'`{s}`' for s in strangers)}")
    outside = sorted(path for path in paths if not inside(path, prefixes))
    if outside:
        shown = ", ".join(f"`{path}`" for path in outside[:5]) + (" e outros" if len(outside) > 5 else "")
        found.append(f"há arquivos fora de {', '.join(f'`{p}`' for p in prefixes)}: {shown}")
    if RELEASE_TYPE.search(pull["title"]):
        found.append("o título pede release (`[MAJOR]`, `[MINOR]` ou `[PATCH]`)")
    return found


def process(repository: str, number: str, method: str, allowed: list[str], prefixes: list[str], tested: str = "") -> None:
    pull = json.loads(gh("api", f"repos/{repository}/pulls/{number}"))
    # Read before anything else: a PR whose base cannot be told apart from the default branch is never merged.
    base = (pull.get("base") or {}).get("ref")
    default = ((pull.get("base") or {}).get("repo") or {}).get("default_branch")
    if not base or not default:
        raise SystemExit(f"::error title=ci-self-update::cannot tell the base branch of PR #{number} or the default branch of {repository}, nothing merged")
    if base != default:
        print(f"::notice title=ci-self-update::PR #{number} targets `{base}`, not the default branch `{default}`, left alone")
        return
    if pull["draft"]:
        print(f"::notice title=ci-self-update::PR #{number} is a draft, it merges once it is ready")
        return

    sha = pull["head"]["sha"]
    # A push after the pipeline ran would otherwise be merged untested; its own run decides about it.
    if not tested or sha != tested:
        print(f"::notice title=ci-self-update::PR #{number} head `{sha}` is not the tested commit `{tested or '?'}`, left alone")
        return

    why = reasons(pull, changed_paths(repository, number), allowed, prefixes, commit_authors(repository, number))
    if why:
        print(f"::notice title=ci-self-update::PR #{number} is not a CI-only change, left alone: {'; '.join(why)}")
        return
    # gh only applies the App's ruleset bypass with --admin (without it the merge is refused as "base branch policy prohibits");
    # pinning the tested commit refuses a push that landed after the checks above.
    gh("pr", "merge", number, f"--{method}", "--admin", "--match-head-commit", sha, "-R", repository)
    print(f"::notice title=ci-self-update::PR #{number} merged ({method})")


def main() -> None:
    repository = os.environ["REPOSITORY"]
    method = os.environ["MERGE_METHOD"]
    if method not in METHODS:
        raise SystemExit(f"::error title=ci-self-update::merge-method must be one of {', '.join(METHODS)}, got '{method}'")
    number = os.environ.get("PR_NUMBER", "")
    if not number:
        raise SystemExit("::error title=ci-self-update::pr-number is required")
    allowed, prefixes = split(os.environ["ALLOWED_AUTHORS"]), split(os.environ["ALLOWED_PATHS"])
    process(repository, number, method, allowed, prefixes, os.environ.get("HEAD_SHA", "").strip())


if __name__ == "__main__":
    main()
