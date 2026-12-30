import json
import os
import subprocess
import time
import urllib.parse

# The annotation GitHub leaves on a job no hosted runner ever picked up. The conclusion alone (`cancelled`)
# can't tell it from a run cancelled by a person or by concurrency.
NOT_ACQUIRED = "The job was not acquired by Runner of type hosted"
PASSED = ("success", "skipped", "neutral")
# For other events (pull_request_review, merge_group, issue_comment…) GitHub fills head_repository with the
# base repository even when the code is a fork's, so the fork check can only be trusted for these.
ALLOWED_EVENTS = ("pull_request", "push")
MAX_WAIT_MINUTES = 60
PAGE = 100


class ApiError(Exception):
    pass


def gh_api(method: str, path: str):
    result = subprocess.run(["gh", "api", "-X", method, path], capture_output=True, text=True)
    if result.returncode != 0:
        raise ApiError(f"{method} {path}: {(result.stderr or result.stdout).strip()}")
    return json.loads(result.stdout) if result.stdout.strip() else {}


def from_repository(item: dict | None, repository: str) -> bool:
    """A missing or null repository means a deleted fork or an unknown origin: not ours."""
    return ((item or {}).get("full_name")) == repository


def replaced(repository: str, run: dict) -> bool:
    """Whether the workflow has a later run for the same branch and event: re-running the older one would
    repeat old code and could cancel the newer one through the concurrency group."""
    query = urllib.parse.urlencode({"branch": run["head_branch"], "event": run["event"], "per_page": PAGE})
    runs = gh_api("GET", f"repos/{repository}/actions/workflows/{run['workflow_id']}/runs?{query}")["workflow_runs"]
    return any(
        other["run_number"] > run["run_number"] and from_repository(other.get("head_repository"), repository)
        for other in runs
    )


def has_open_pull_request(repository: str, run: dict) -> bool:
    """A ready PR of the branch still on the run's commit (a commit with `[skip ci]` starts no newer run)."""
    head = f"{repository.split('/')[0]}:{run['head_branch']}"
    query = urllib.parse.urlencode({"state": "open", "head": head, "per_page": PAGE})
    return any(
        pr["head"]["sha"] == run["head_sha"] and not pr["draft"] and from_repository(pr["head"]["repo"], repository)
        for pr in gh_api("GET", f"repos/{repository}/pulls?{query}")
    )


def blocker(repository: str, run: dict) -> str | None:
    """Why this run must not be re-run, whatever its jobs say; None when nothing forbids it."""
    if not from_repository(run.get("head_repository"), repository):
        return "the run does not come from this repository (fork)"
    if run.get("event") not in ALLOWED_EVENTS:
        return f"runs of the {run.get('event')} event are never re-run"
    if run["status"] != "completed":
        return "the run is already running again"
    if replaced(repository, run):
        return "a newer run of the workflow replaced it"
    if run["event"] == "pull_request" and not has_open_pull_request(repository, run):
        return "its pull request is closed, merged, a draft or on a newer commit"
    return None


def jobs_of(repository: str, run: dict) -> list[dict]:
    path = f"repos/{repository}/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs?per_page={PAGE}"
    jobs, page = [], 1
    while True:
        batch = gh_api("GET", f"{path}&page={page}")["jobs"]
        jobs += batch
        if len(batch) < PAGE:
            return jobs
        page += 1


def not_acquired(repository: str, job: dict) -> bool:
    if job.get("steps"):
        return False
    annotations = gh_api("GET", f"repos/{repository}/check-runs/{job['id']}/annotations?per_page={PAGE}")
    return any(
        note.get("annotation_level") == "failure" and NOT_ACQUIRED in (note.get("message") or "")
        for note in annotations
    )


def classify(repository: str, run: dict, consequence_jobs: list[str]) -> tuple[list[str], list[str]]:
    """Names of the jobs that got no runner, and of those that really did not pass."""
    starved, failed = [], []
    for job in jobs_of(repository, run):
        if job["conclusion"] in PASSED:
            continue
        if not_acquired(repository, job):
            starved.append(job["name"])
        # Only a failure can be a consequence: a cancelled gate means somebody cancelled the run.
        elif not (job["conclusion"] == "failure" and job["name"].split(" / ")[-1] in consequence_jobs):
            failed.append(job["name"])
    return starved, failed


def retry(config: dict, sleep=time.sleep) -> tuple[str, str]:
    """Returns the annotation level and what it did. Raises ApiError on an API failure."""
    repository, max_retries = config["repository"], config["max_retries"]
    path = f"repos/{repository}/actions/runs/{config['run_id']}"
    run = gh_api("GET", path)
    reason = blocker(repository, run)
    if reason:
        return "notice", f"nothing to do: {reason}"
    starved, failed = classify(repository, run, config["consequence_jobs"])
    if not starved:
        return "notice", "nothing to do: no job was left without a runner"
    if failed:
        return "notice", f"nothing to do: these jobs failed for another reason: {', '.join(failed)}"
    names, attempt = ", ".join(starved), run["run_attempt"]
    if attempt > max_retries:
        return "warning", f"retries ran out ({max_retries}): {names} got no runner, re-run it by hand"

    sleep(config["wait_minutes"] * 60)
    run = gh_api("GET", path)
    if run["run_attempt"] != attempt:
        return "notice", "nothing to do: the run was already re-run"
    reason = blocker(repository, run)
    if reason:
        return "notice", f"nothing to do: {reason}"
    gh_api("POST", f"{path}/rerun-failed-jobs")
    done = f"re-ran the failed jobs of run {run['id']} (retry {attempt} of {max_retries}): {names} got no runner"
    if attempt == max_retries:
        return "warning", f"{done}. This was the last retry: if it happens again, re-run it by hand"
    return "notice", done


def report(level: str, message: str) -> None:
    text = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::{level} title=runner-retry::{text}")


def main() -> None:
    env = os.environ
    config = {
        "repository": env["REPOSITORY"],
        "run_id": int(env["RUN_ID"]),
        "max_retries": int(env["MAX_RETRIES"]),
        "wait_minutes": min(max(int(env["WAIT_MINUTES"]), 0), MAX_WAIT_MINUTES),
        "consequence_jobs": [name.strip() for name in env["CONSEQUENCE_JOBS"].split(",") if name.strip()],
    }
    try:
        report(*retry(config))
    except ApiError as error:
        report("warning", f"GitHub API call failed, the run was not re-run: {error}")


if __name__ == "__main__":
    main()
