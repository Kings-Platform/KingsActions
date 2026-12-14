import json
import os
import posixpath
import subprocess
import sys
import time
import urllib.parse

POLL_SECONDS = 15


class ApiError(Exception):
    pass


def gh_api(method: str, path: str):
    result = subprocess.run(["gh", "api", "-X", method, path], capture_output=True, text=True)
    if result.returncode != 0:
        raise ApiError(f"{method} {path}: {(result.stderr or result.stdout).strip()}")
    return json.loads(result.stdout) if result.stdout.strip() else {}


def latest_run(repository: str, workflow: str, sha: str) -> dict | None:
    """Newest pull_request run of the workflow for the commit; cancelled runs are superseded ones."""
    query = urllib.parse.urlencode({"head_sha": sha, "event": "pull_request", "per_page": 30})
    path = f"repos/{repository}/actions/workflows/{urllib.parse.quote(workflow)}/runs?{query}"
    live = [run for run in gh_api("GET", path)["workflow_runs"] if run.get("conclusion") != "cancelled"]
    return max(live, key=lambda run: run["created_at"], default=None)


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


def find_job(repository: str, run_id: int, name: str) -> dict | None:
    """The job of the latest attempt. Inside a called workflow its name is `<caller job> / <job>`."""
    jobs = gh_api("GET", f"repos/{repository}/actions/runs/{run_id}/jobs?filter=latest&per_page=100")["jobs"]
    return next((job for job in jobs if job["name"].split(" / ")[-1] == name), None)


def rerun(config: dict, sleep=time.sleep) -> str:
    """Returns what it did, for the log. Raises ApiError on an API failure."""
    repository, workflow, name = config["repository"], config["workflow"], config["job"]
    if config["head_repository"] != repository:
        return "skipped: fork pull request (its token cannot re-run workflows)"
    run = latest_run(repository, workflow, config["sha"])
    if run is None:
        return f"skipped: no run of {workflow} for {config['sha'][:7]}"
    run = wait_for_run(repository, run, config["wait_seconds"], sleep)
    if run is None:
        return f"skipped: the run did not finish in {config['wait_seconds']}s; it reads the live PR itself"
    job = find_job(repository, run["id"], name)
    if job is None:
        return f"skipped: run {run['id']} has no job named {name}"
    gh_api("POST", f"repos/{repository}/actions/jobs/{job['id']}/rerun")
    return f"re-ran {name} of run {run['id']}"


def main() -> None:
    env = os.environ
    config = {
        "repository": env["REPOSITORY"],
        "workflow": posixpath.basename(env["WORKFLOW"]),
        "job": env["JOB"],
        "sha": env["HEAD_SHA"],
        "head_repository": env["HEAD_REPOSITORY"],
        "wait_seconds": int(env.get("WAIT_SECONDS") or 0),
    }
    try:
        outcome = rerun(config)
    except ApiError as error:
        print(f"::error title=job-rerun::{error}", file=sys.stderr)
        sys.exit(1)
    print(f"::notice title=job-rerun::{outcome}")


if __name__ == "__main__":
    main()
