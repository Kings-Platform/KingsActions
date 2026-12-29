import json
import os
import posixpath
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

# The scripts of the sibling action are in the same checkout of this repository.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pr-title-check"))
import pr_title  # noqa: E402

# What the pipeline calls them. tests/test_pr_title_recheck.py checks both against scripts-pipeline.yml,
# so renaming the job or the step there without renaming it here fails the tests.
VERIFY_JOB = "Verify"
TITLE_STEP = "PR title"

POLL_SECONDS = 15
TIMED_OUT = "timed out"


class ApiError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def gh_api(method: str, path: str):
    result = subprocess.run(["gh", "api", "-X", method, path], capture_output=True, text=True)
    if result.returncode != 0:
        raise ApiError(f"{method} {path}: {(result.stderr or result.stdout).strip()}")
    return json.loads(result.stdout) if result.stdout.strip() else {}


def workflow_file(value: str) -> str:
    """File name of a workflow given as `pr.yml`, `.github/workflows/pr.yml` or a `...@ref` reference."""
    return posixpath.basename(value.split("@")[0])


def latest_run(repository: str, workflow: str, sha: str, number: str = "") -> dict | None:
    """Newest pull_request run of the workflow for the head commit; cancelled runs are superseded ones.
    Two PRs can share the commit, with different verdicts: the runs of PR `number` win when there are any."""
    query = urllib.parse.urlencode({"head_sha": sha, "event": "pull_request", "per_page": 30})
    runs = gh_api("GET", f"repos/{repository}/actions/workflows/{urllib.parse.quote(workflow)}/runs?{query}")["workflow_runs"]
    live = [run for run in runs if run.get("conclusion") != "cancelled"]
    own = [run for run in live if any(str(pull["number"]) == number for pull in run.get("pull_requests") or [])]
    return max(own or live, key=lambda run: run["created_at"], default=None)


def wait_for_run(repository: str, run: dict, wait_seconds: int, sleep=time.sleep) -> dict | None:
    """The run once it has completed; None when it is still going after `wait_seconds`."""
    waited = 0
    while run["status"] != "completed":
        if waited >= wait_seconds:
            return None
        sleep(POLL_SECONDS)
        waited += POLL_SECONDS
        run = gh_api("GET", f"repos/{repository}/actions/runs/{run['id']}")
    return run


def verify_job(repository: str, run_id: int) -> dict | None:
    """The Verify job of the latest attempt. Inside a called workflow its name is `<caller job> / Verify`."""
    jobs = gh_api("GET", f"repos/{repository}/actions/runs/{run_id}/jobs?filter=latest&per_page=100")["jobs"]
    return next((job for job in jobs if job["name"].split(" / ")[-1] == VERIFY_JOB), None)


def title_conclusion(job: dict) -> str | None:
    """What the title step of the job concluded (success, failure, skipped...); None when it has none."""
    return next((step["conclusion"] for step in job.get("steps", []) if step["name"] == TITLE_STEP), None)


def title_is_valid(title: str, labels: list[str], pattern: str, none_keyword: str, label: str) -> bool:
    """Same verdict as pr-title-check for a PR that makes a version: a release type in the title, or the no-version label."""
    return pr_title.release_type(title, pattern, none_keyword) is not None or bool(label and label in labels)


def run_recheck(config: dict, event: dict, sleep=time.sleep) -> str:
    """Returns what it did, for the log. Raises ApiError on an API failure."""
    pull = event["pull_request"]
    repository, number, sha = config["repository"], str(pull["number"]), pull["head"]["sha"]

    if event.get("action") == "edited" and not {"title", "base"} & set(event.get("changes") or {}):
        return "skipped: the edit changed neither the title nor the branch"
    if (pull["head"].get("repo") or {}).get("full_name") != repository:
        return "skipped: fork pull request (its token cannot re-run workflows)"

    run = latest_run(repository, config["workflow"], sha, number)
    if run is None:
        return f"skipped: no run of {config['workflow']} for {sha[:7]}"
    run = wait_for_run(repository, run, config["wait_seconds"], sleep)
    if run is None:
        return (f"{TIMED_OUT}: the run did not finish in {config['wait_seconds']}s. If its {TITLE_STEP} step ran before the "
                f"edit, the verdict is the old one: re-run {VERIFY_JOB} when it ends")

    job = verify_job(repository, run["id"])
    concluded = title_conclusion(job) if job else None
    if concluded not in ("success", "failure"):
        return f"skipped: the {TITLE_STEP} step of the run has no verdict ({concluded or 'no such step'})"

    # Read after the wait: the title can change again while the run is going.
    title, base = pr_title.fetch_live(repository, number)
    labels = pr_title.fetch_labels(repository, number, sha) if config["label"] else []
    valid = not pr_title.makes_version(base, config["version_branches"]) or title_is_valid(
        title, labels, config["pattern"], config["none_keyword"], config["label"])
    if valid == (concluded == "success"):
        return f"nothing to do: the title is still {'valid' if valid else 'invalid'} for run {run['id']}"

    gh_api("POST", f"repos/{repository}/actions/jobs/{job['id']}/rerun")
    return f"re-ran {VERIFY_JOB} of run {run['id']}: the title is now {'valid' if valid else 'invalid'}"


def main() -> None:
    env = os.environ
    config = {
        "repository": env["REPOSITORY"],
        "workflow": workflow_file(env["WORKFLOW"]),
        "pattern": env.get("PATTERN", ""),
        "none_keyword": env.get("NONE_KEYWORD") or "NONE",
        "label": env.get("NO_VERSION_LABEL", ""),
        "version_branches": env.get("VERSION_BRANCHES", ""),
        "wait_seconds": int(env.get("WAIT_SECONDS") or 0),
    }
    with open(env["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
        event = json.load(f)
    try:
        outcome = run_recheck(config, event)
    except ApiError as error:
        print(f"::error title=pr-title-recheck::{error.message}", file=sys.stderr)
        sys.exit(1)
    except ValueError as error:
        print(f"::error title=pr-title-recheck::{error}", file=sys.stderr)
        sys.exit(1)
    level = "warning" if outcome.startswith(TIMED_OUT) else "notice"
    print(f"::{level} title=pr-title-recheck::{outcome}")


if __name__ == "__main__":
    main()
