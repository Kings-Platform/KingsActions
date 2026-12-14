import json
import os
import posixpath
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

GITHUB_API = "https://api.github.com"
NOTION_API = "https://api.notion.com/v1"
NOTION_VERSION = "2025-09-03"
NOTION_HOSTS = ("notion.so", "notion.site", "app.notion.com")
GITHUB_HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}

DRAFT_SUMMARY = "Draft pull requests are not evaluated. The check runs when the PR is marked ready for review."

# Evaluation state -> the conclusion a finished run of the caller workflow must have to be current.
EXPECTED_CONCLUSION = {"pass": "success", "fail": "failure"}

# A job of a called workflow is named `<caller job> / <called job>` by the jobs API.
JOB_NAME_SEPARATOR = " / "
POLL_SECONDS = 15
# One deadline for the whole sweep, shared by every PR still waiting for a run (wait-seconds overrides it).
DEFAULT_WAIT_SECONDS = 1200
IN_PROGRESS = "skipped (run in progress)"

URL_RE = re.compile(r"https?://[^\s)\]>\"']+")
PAGE_ID_RE = re.compile(r"[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}", re.IGNORECASE)
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")


class HttpError(Exception):
    """A failed HTTP call; status 0 means the server could not be reached at all."""

    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body[:200]}")
        self.status = status
        self.body = body


def request(method: str, url: str, token: str, body: dict | None = None, headers: dict | None = None):
    """Sends a JSON request and returns the decoded response; retries on rate limiting, 5xx and network errors."""
    data = json.dumps(body).encode() if body is not None else None
    req_headers = {"Authorization": f"Bearer {token}", "Accept": "application/json", **(headers or {})}
    if data is not None:
        req_headers["Content-Type"] = "application/json"
    for attempt in range(3):
        req = urllib.request.Request(url, data=data, method=method, headers=req_headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                return json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as error:
            if (error.code == 429 or error.code >= 500) and attempt < 2:
                try:
                    wait = int(error.headers.get("Retry-After", attempt + 1))
                except ValueError:
                    wait = attempt + 1
                time.sleep(min(wait, 30))
                continue
            raise HttpError(error.code, error.read().decode(errors="replace")) from error
        except (urllib.error.URLError, TimeoutError) as error:
            if attempt < 2:
                time.sleep(attempt + 1)
                continue
            raise HttpError(0, str(error)) from error


def normalize_id(value: str) -> str:
    return value.replace("-", "").lower()


def extract_section(body: str, section: str) -> str:
    """Text under the heading named `section`, up to the next heading of the same or a higher level."""
    lines = (body or "").splitlines()
    wanted = section.strip().lower()
    collected: list[str] = []
    level = None
    for line in lines:
        heading = HEADING_RE.match(line)
        if level is None:
            if heading and heading.group(2).strip().lower() == wanted:
                level = len(heading.group(1))
            continue
        if heading and len(heading.group(1)) <= level:
            break
        collected.append(line)
    return "\n".join(collected)


def extract_page_ids(body: str, section: str) -> list[str]:
    """Notion page ids linked in the section, in order, without duplicates."""
    ids: list[str] = []
    for url in URL_RE.findall(extract_section(body, section)):
        parsed = urllib.parse.urlparse(url.rstrip(".,;"))
        host = (parsed.hostname or "").lower()
        if not any(host == h or host.endswith("." + h) for h in NOTION_HOSTS):
            continue
        # Only the path: the query may carry a database view id that looks like a page id.
        found = PAGE_ID_RE.findall(parsed.path)
        if found and normalize_id(found[-1]) not in ids:
            ids.append(normalize_id(found[-1]))
    return ids


def plain_text(items: list) -> str:
    return "".join(item.get("plain_text", "") for item in items)


def page_title(page: dict) -> str:
    for prop in page.get("properties", {}).values():
        if prop.get("type") == "title":
            return plain_text(prop.get("title", [])) or "(untitled)"
    return "(untitled)"


def page_label(page: dict) -> str:
    """`EVD-7 — title` when the page has a unique_id property, else the title."""
    title = page_title(page)
    for prop in page.get("properties", {}).values():
        if prop.get("type") == "unique_id" and prop.get("unique_id"):
            unique = prop["unique_id"]
            number = unique.get("number")
            if number is not None:
                prefix = unique.get("prefix")
                return f"{prefix + '-' if prefix else ''}{number} — {title}"
    return title


def page_status(page: dict, status_property: str) -> str | None:
    prop = page.get("properties", {}).get(status_property)
    if not prop:
        return None
    kind = prop.get("type")
    if kind in ("status", "select"):
        return (prop.get(kind) or {}).get("name")
    return None


def pr_references(page: dict, pr_property: str, pr_url: str) -> bool | None:
    """True/False when the property is readable; None when it is missing or not exposed as text."""
    prop = page.get("properties", {}).get(pr_property)
    if not prop:
        return None
    kind = prop.get("type")
    if kind == "url":
        return (prop.get("url") or "").rstrip("/") == pr_url
    if kind in ("rich_text", "title"):
        items = prop.get(kind, [])
        texts = [plain_text(items)] + [item.get("href") or "" for item in items]
        # `(?!\d)`: .../pull/7 must not match .../pull/77.
        url_re = re.compile(re.escape(pr_url) + r"(?!\d)")
        return any(url_re.search(text) for text in texts)
    return None


def workflow_file(workflow_ref: str, override: str = "") -> str:
    """File name of the caller workflow: the override, else `owner/repo/.github/workflows/<file>@ref`."""
    return posixpath.basename((override or workflow_ref).split("@")[0].strip())


def workflow_files(workflow_ref: str, override: str = "") -> list[str]:
    """File names of the caller workflows: the override (comma or newline separated), else the running one."""
    names = [workflow_file(name) for name in re.split(r"[,\n]", override) if name.strip()]
    return names or [workflow_file(workflow_ref)]


def find_job(jobs: list[dict], wanted: str) -> dict | None:
    """The job whose name contains `wanted` as consecutive ` / ` segments, ignoring case.

    The same job shows as `Evidence`, `Evidence / evidence` or, with a workflow name in front,
    `pipeline / Evidence / evidence`, so the name is matched by segments, not by position. When
    several match, the one with the fewest segments (the outermost) wins.
    """
    parts = [part.strip().lower() for part in wanted.split(JOB_NAME_SEPARATOR)]

    def segments(job: dict) -> list[str]:
        return [part.strip().lower() for part in job["name"].split(JOB_NAME_SEPARATOR)]

    def contains(job: dict) -> bool:
        found = segments(job)
        return any(found[i:i + len(parts)] == parts for i in range(len(found) - len(parts) + 1))

    return min((job for job in jobs if contains(job)), key=lambda job: len(segments(job)), default=None)


class Evaluator:
    def __init__(self, config: dict):
        self.config = config
        self.pages: dict[str, dict | HttpError] = {}

    def fetch_page(self, page_id: str):
        if page_id not in self.pages:
            try:
                self.pages[page_id] = request(
                    "GET",
                    f"{NOTION_API}/pages/{page_id}",
                    self.config["notion_token"],
                    headers={"Notion-Version": NOTION_VERSION},
                )
            except HttpError as error:
                # Only "not there for this integration" is an answer about the link; anything else
                # (auth, rate limit, outage) says nothing about the evidence and must fail the run.
                if error.status == 401:
                    raise HttpError(401, "Notion rejected the token; check the notion-token secret") from error
                if error.status not in (403, 404):
                    raise
                self.pages[page_id] = error
        return self.pages[page_id]

    @staticmethod
    def ignore(row: dict, reason: str) -> dict:
        # A link that is not an evidence (a task card, a tracker page) must not fail the check.
        row["ignored"] = True
        row["note"] = reason
        print(f"::warning title=evidence-check::ignoring {row['id']}: {reason}")
        return row

    def evaluate_page(self, page_id: str, pr_url: str) -> dict:
        row = {"id": page_id, "title": page_id, "status": "-", "ok": False, "ignored": False, "note": ""}
        page = self.fetch_page(page_id)
        if isinstance(page, HttpError):
            return self.ignore(row, "page not found or not shared with the integration")
        parent = page.get("parent", {})
        if normalize_id(parent.get("data_source_id") or "") != normalize_id(self.config["data_source_id"]):
            # Ignored rows keep only the id: the title of a page outside the database is not ours to print.
            return self.ignore(row, "page is not in the evidence database")
        row["title"] = page_label(page)
        status = page_status(page, self.config["status_property"])
        if status is None:
            row["note"] = f"property '{self.config['status_property']}' missing or not a status/select"
            return row
        row["status"] = status
        if status != self.config["approved_status"]:
            row["note"] = f"expected '{self.config['approved_status']}'"
            return row
        pr_property = self.config["pr_property"]
        if pr_property:
            referenced = pr_references(page, pr_property, pr_url)
            if referenced is None:
                # Approving without the PR link would defeat the property the caller asked for.
                row["note"] = f"property '{pr_property}' missing or not readable through the API"
                return row
            if not referenced:
                row["note"] = f"'{pr_property}' does not reference this PR"
                return row
        row["ok"] = True
        return row

    def evaluate_pr(self, pr: dict) -> tuple[str, str]:
        """Returns (state, summary) for one pull request; state is pass, fail or draft."""
        if self.config["skip_drafts"] and pr.get("draft"):
            return "draft", DRAFT_SUMMARY
        labels = [label["name"] for label in pr.get("labels", [])]
        if self.config["skip_label"] and self.config["skip_label"] in labels:
            return "pass", "Check skipped by label."
        section = self.config["section"]
        ids = extract_page_ids(pr.get("body") or "", section)
        if not ids:
            if self.config["require_evidence"]:
                return "fail", f"No Notion evidence link found in the '{section}' section of the description."
            return "pass", f"No evidence linked in the '{section}' section; nothing to check."
        rows = [self.evaluate_page(page_id, pr["html_url"].rstrip("/")) for page_id in ids]
        evidences = [r for r in rows if not r["ignored"]]
        ignored = render_ignored([r for r in rows if r["ignored"]])
        if not evidences:
            summary = "No evidence found: every linked page was ignored (not an evidence).\n\n" + ignored
            return ("fail" if self.config["require_evidence"] else "pass"), summary
        summary = render_table(evidences)
        if ignored:
            summary += "\n\n" + ignored
        return ("pass" if all(r["ok"] for r in evidences) else "fail"), summary


def render_table(rows: list[dict]) -> str:
    def cell(text: str) -> str:
        return text.replace("|", "\\|").replace("\n", " ")

    lines = ["| Evidence | Status | OK |", "|---|---|---|"]
    for row in rows:
        title = cell(row["title"])
        status = cell(row["status"] + (f" ({row['note']})" if row["note"] else ""))
        lines.append(f"| {title} (`{row['id']}`) | {status} | {'yes' if row['ok'] else 'no'} |")
    return "\n".join(lines)


def render_ignored(rows: list[dict]) -> str:
    if not rows:
        return ""
    lines = ["Ignored (not an evidence):"]
    lines += [f"- `{row['id']}`: {row['note']}".replace("\n", " ") for row in rows]
    return "\n".join(lines)


def write_summary(text: str) -> None:
    """Appends to the job summary page (no-op outside Actions)."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text + "\n")


def github(config: dict, method: str, path: str, body: dict | None = None):
    return request(method, f"{GITHUB_API}/repos/{config['repository']}{path}", config["github_token"], body, GITHUB_HEADERS)


def list_open_prs(config: dict) -> list[dict]:
    prs: list[dict] = []
    page = 1
    while True:
        query = {"state": "open", "per_page": 100, "page": page}
        if config["base"]:
            query["base"] = config["base"]
        batch = github(config, "GET", f"/pulls?{urllib.parse.urlencode(query)}")
        prs.extend(batch)
        if len(batch) < 100:
            return prs
        page += 1


def head_runs(config: dict, file: str, sha: str, missing_ok: bool = False) -> list[dict]:
    """The pull_request runs of the caller workflow for this head commit, cancelled ones left out.

    Several events can fire at once (push + edit, several labels): more than one run may survive,
    each with its own check on the PR, and runs created in the same second have no reliable order.
    So every surviving run is judged, not just the newest one. `missing_ok`: a workflow file that
    does not exist (404) has no runs, for a list that names the layouts of different branches.
    """
    query = urllib.parse.urlencode({"head_sha": sha, "event": "pull_request", "per_page": 30})
    try:
        runs = github(config, "GET", f"/actions/workflows/{urllib.parse.quote(file)}/runs?{query}")
    except HttpError as error:
        if missing_ok and error.status == 404:
            return []
        raise
    return [r for r in runs.get("workflow_runs", []) if r.get("conclusion") != "cancelled"]


def pr_runs(config: dict, files: list[str], sha: str) -> list[dict]:
    """The runs of every listed workflow for the commit."""
    return [run for file in files for run in head_runs(config, file, sha, missing_ok=len(files) > 1)]


def run_jobs(config: dict, run_id: int) -> list[dict]:
    """The jobs of the latest attempt of a run."""
    jobs: list[dict] = []
    page = 1
    while True:
        batch = github(config, "GET", f"/actions/runs/{run_id}/jobs?filter=latest&per_page=100&page={page}")["jobs"]
        jobs.extend(batch)
        if len(batch) < 100:
            return jobs
        page += 1


def rerun(config: dict, run: dict, job: dict | None = None) -> str:
    """Re-runs a finished run, or only `job` of it (and the jobs that need it); returns a short outcome.

    A run that cannot be re-run is not an error.
    """
    path = f"/actions/jobs/{job['id']}/rerun" if job else f"/actions/runs/{run['id']}/rerun"
    try:
        github(config, "POST", path)
    except HttpError as error:
        # Without actions: write the token is refused outright; that is a setup error, not a skip.
        if error.status == 403 and "not accessible by integration" in error.body:
            raise HttpError(403, "the token cannot re-run workflows; grant `actions: write` to the caller") from error
        if error.status == 409:
            return "skipped (run in progress)"
        if error.status in (403, 422):
            print(f"::warning title=evidence-check::run {run['id']} cannot be re-run (too old?): {error}")
            return "skipped (cannot be re-run)"
        raise
    return "re-run"


def sweep_job(config: dict, state: str, run: dict) -> str:
    """Judges the evidence job of one finished run; re-runs only that job when its conclusion is stale."""
    job = find_job(run_jobs(config, run["id"]), config["rerun_job"])
    if job is None:
        print(f"::warning title=evidence-check::run {run['id']} has no job named '{config['rerun_job']}'")
        return "skipped (no such job)"
    # Skipped because an earlier job failed: there is no verdict to correct until that is fixed.
    if job["conclusion"] == "skipped":
        return "skipped (job skipped)"
    if job["conclusion"] == EXPECTED_CONCLUSION[state]:
        return "up to date"
    return rerun(config, run, job)


def sweep_pr(config: dict, evaluator: Evaluator, files: list[str], pr: dict) -> tuple[str, str]:
    """Returns (result, action) for one open PR of the sweep."""
    if pr["head"]["repo"] is None or pr["head"]["repo"]["full_name"] != config["repository"]:
        return "-", "skipped (fork)"
    state, _ = evaluator.evaluate_pr(pr)
    if state == "draft":
        return "draft", "skipped (draft)"
    runs = pr_runs(config, files, pr["head"]["sha"])
    if not runs:
        print(f"::warning title=evidence-check::PR #{pr['number']}: no pull_request run of {', '.join(files)} for {pr['head']['sha'][:7]}")
        return state, "skipped (no run)"
    if any(run["status"] != "completed" for run in runs):
        return state, IN_PROGRESS
    if config["rerun_job"]:
        return state, ", ".join(sorted({sweep_job(config, state, run) for run in runs}))
    stale = [run for run in runs if run["conclusion"] != EXPECTED_CONCLUSION[state]]
    if not stale:
        return state, "up to date"
    return state, ", ".join(sorted({rerun(config, run) for run in stale}))


def sweep_targets(config: dict) -> list[dict]:
    """The PRs to sweep: the one named by pr_number (if still open), else every open PR."""
    if not config["pr_number"]:
        return list_open_prs(config)
    pr = github(config, "GET", f"/pulls/{config['pr_number']}")
    return [pr] if pr.get("state", "open") == "open" else []


def settle(config: dict, evaluator: Evaluator, files: list[str], pr: dict, outcomes: dict) -> bool:
    """Judges one PR into `outcomes`; False when a run of it is still in progress (nothing recorded)."""
    try:
        result, action = sweep_pr(config, evaluator, files, pr)
    except HttpError as error:
        # One PR failing to evaluate must not hide the others; the job still fails at the end.
        print(f"::error title=evidence-check::PR #{pr['number']}: {error}", file=sys.stderr)
        outcomes[pr["number"]] = ("error", "-")
        return True
    outcomes[pr["number"]] = (result, action)
    return action != IN_PROGRESS


def wait_for_runs(config: dict, evaluator: Evaluator, files: list[str], pending: dict, outcomes: dict) -> None:
    """Polls only the PRs still waiting for a run, together, until they finish or the shared deadline ends.

    The PR is read again at each poll: a push brings new runs to judge, and a closed or draft PR is dropped.
    """
    waited = 0
    while pending and waited < config["wait_seconds"]:
        time.sleep(POLL_SECONDS)
        waited += POLL_SECONDS
        for number in list(pending):
            try:
                pr = github(config, "GET", f"/pulls/{number}")
                if pr.get("state", "open") != "open":
                    outcomes[number] = ("-", "skipped (closed)")
                    del pending[number]
                    continue
                pending[number] = pr
                runs = pr_runs(config, files, pr["head"]["sha"])
                if any(run["status"] != "completed" for run in runs):
                    continue
            except HttpError as error:
                print(f"::error title=evidence-check::PR #{number}: {error}", file=sys.stderr)
                outcomes[number] = ("error", "-")
                del pending[number]
                continue
            if settle(config, evaluator, files, pr, outcomes):
                del pending[number]
    for number in pending:
        print(f"::warning title=evidence-check::PR #{number}: a run is still in progress after {config['wait_seconds']}s; "
              "the evidence verdict was not applied to it")


def run_sweep(config: dict, evaluator: Evaluator) -> int:
    files = workflow_files(config["workflow_ref"], config["rerun_workflow"])
    label = ", ".join(f"`{file}`" for file in files)
    outcomes: dict[int, tuple[str, str]] = {}
    pending: dict[int, dict] = {}
    targets = sweep_targets(config)
    for pr in targets:
        if not settle(config, evaluator, files, pr, outcomes):
            pending[pr["number"]] = pr
    if config["wait_seconds"]:
        wait_for_runs(config, evaluator, files, pending, outcomes)
    rows = [f"| PR | Evidence | Run of {label} |", "|---|---|---|"]
    for pr in targets:
        result, action = outcomes[pr["number"]]
        print(f"PR #{pr['number']}: {result}, {action}")
        rows.append(f"| #{pr['number']} | {result} | {action} |")
    write_summary("\n".join(rows))
    return 1 if any(result == "error" for result, _ in outcomes.values()) else 0


def run_pull_request(config: dict, evaluator: Evaluator, event_path: str) -> int:
    with open(event_path, encoding="utf-8") as f:
        number = json.load(f)["pull_request"]["number"]
    # The event payload is a snapshot: a re-run (the sweep's way of re-evaluating) must see the current PR.
    pr = github(config, "GET", f"/pulls/{number}")
    state, summary = evaluator.evaluate_pr(pr)
    write_summary(f"### Evidence check, PR #{number}\n\n{summary}")
    if state == "draft":
        print("::notice title=evidence-check::draft PR, not evaluated")
    elif state == "fail":
        print(f"::error title=evidence-check::PR #{number}: evidence is missing or not approved; see the job summary", file=sys.stderr)
        return 1
    print(f"PR #{number}: {state}")
    return 0


def run(config: dict, event_name: str, event_path: str) -> int:
    evaluator = Evaluator(config)
    try:
        if config["pr_number"]:
            return run_sweep(config, evaluator)
        if event_name == "pull_request":
            return run_pull_request(config, evaluator, event_path)
        if event_name in ("schedule", "workflow_dispatch"):
            return run_sweep(config, evaluator)
    except HttpError as error:
        # An outage or a bad token says nothing about the evidence: fail as an error, not as "not approved".
        print(f"::error title=evidence-check::service error, the evidence was not evaluated: {error}", file=sys.stderr)
        return 1
    print(f"::error title=evidence-check::unsupported event '{event_name}'", file=sys.stderr)
    return 1


def config_from_env() -> dict:
    env = os.environ
    return {
        "notion_token": env["NOTION_TOKEN"],
        "github_token": env["GITHUB_TOKEN"],
        "repository": env["GITHUB_REPOSITORY"],
        "workflow_ref": env.get("GITHUB_WORKFLOW_REF", ""),
        "data_source_id": env["DATA_SOURCE_ID"],
        "section": env.get("SECTION") or "Evidence",
        "status_property": env.get("STATUS_PROPERTY") or "Status",
        "approved_status": env.get("APPROVED_STATUS") or "Approved",
        "pr_property": env.get("PR_PROPERTY", ""),
        "skip_label": env.get("SKIP_LABEL", ""),
        "base": env.get("BASE", ""),
        "skip_drafts": env.get("SKIP_DRAFTS", "true").lower() != "false",
        "require_evidence": env.get("REQUIRE_EVIDENCE", "false").lower() == "true",
        "rerun_workflow": env.get("RERUN_WORKFLOW", ""),
        "rerun_job": env.get("RERUN_JOB", "").strip(),
        "pr_number": env.get("PR_NUMBER", "").strip(),
        "wait_seconds": int(env.get("WAIT_SECONDS", "").strip() or DEFAULT_WAIT_SECONDS),
    }


if __name__ == "__main__":
    sys.exit(run(config_from_env(), os.environ["GITHUB_EVENT_NAME"], os.environ.get("GITHUB_EVENT_PATH", "")))
