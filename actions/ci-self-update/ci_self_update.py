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
PASSED = ("success", "skipped", "neutral")
CHECK_POLL, CHECK_LIMIT = 10, 300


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


def listed(path: str, key: str, fields: str) -> list[dict]:
    """Every item of a paginated list of the Actions API, with these fields."""
    out = gh("api", "--paginate", f"{path}{'&' if '?' in path else '?'}per_page=100", "--jq", f".{key}[] | {{{fields}}}")
    return [json.loads(line) for line in out.splitlines()]


def other_runs(repository: str, sha: str, this_run: str) -> list[dict]:
    """The runs of the commit that count: the latest one not skipped of each workflow and event, without this run's own."""
    fields = "id, name, path, event, workflow_id, status, conclusion"
    runs = listed(f"repos/{repository}/actions/runs?head_sha={sha}", "workflow_runs", fields)
    this = next((run for run in runs if str(run["id"]) == this_run), None)
    if this is None:
        raise SystemExit(f"::error title=ci-self-update::this run ({this_run}) is not among the runs of `{sha}`, nothing merged")
    latest = {(run["workflow_id"], run["event"]): run for run in sorted(runs, key=lambda run: run["id"]) if run["conclusion"] != "skipped"}
    latest.pop((this["workflow_id"], this["event"]), None)
    return list(latest.values())


def red(item: dict) -> bool:
    return item["status"] == "completed" and item["conclusion"] not in PASSED


def checks_passed(repository: str, number: str, sha: str, this_run: str, this_job: str, not_waited: list[str]) -> bool:
    """Whether the other runs of the commit and the other jobs of this run passed; waits for the ones still running."""
    if not this_run or not this_job:
        # Without them this job would be among the unfinished ones, and wait for itself.
        raise SystemExit("::error title=ci-self-update::GITHUB_RUN_ID and check-run-id are required, nothing merged")
    for attempt in range(CHECK_LIMIT // CHECK_POLL + 1):
        if attempt:
            time.sleep(CHECK_POLL)
        runs = other_runs(repository, sha, this_run)
        jobs = listed(f"repos/{repository}/actions/runs/{this_run}/jobs", "jobs", "id, name, status, conclusion")
        jobs = [job for job in jobs if str(job["id"]) != this_job]
        failed = [item["name"] for item in runs + jobs if red(item)]
        # A path is `.github/workflows/<file>`, sometimes followed by `@<ref>`.
        waited = [run for run in runs if run["path"].split("@")[0].rsplit("/", 1)[-1] not in not_waited]
        pending = [item["name"] for item in waited + jobs if item["status"] != "completed"]
        if failed or not pending:
            break
    if failed:
        print(f"::warning title=ci-self-update::PR #{number} has red runs or jobs, left alone: {annotation(', '.join(failed))}")
    elif pending:
        print(f"::warning title=ci-self-update::PR #{number} still has runs or jobs unfinished after {CHECK_LIMIT} s, left alone: {annotation(', '.join(pending))}")
    return not failed and not pending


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


def process(repository: str, number: str, method: str, allowed: list[str], prefixes: list[str], tested: str = "",
            this_run: str = "", this_job: str = "", not_waited: list[str] | None = None) -> None:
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
    if not checks_passed(repository, number, sha, this_run, this_job, not_waited or []):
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
    tested = os.environ.get("HEAD_SHA", "").strip()
    this_run, this_job = os.environ.get("GITHUB_RUN_ID", "").strip(), os.environ.get("CHECK_RUN_ID", "").strip()
    process(repository, number, method, allowed, prefixes, tested, this_run, this_job, split(os.environ.get("NOT_WAITED", "")))


if __name__ == "__main__":
    main()
