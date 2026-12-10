import json
import os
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
# Check run summaries are capped at 65535 characters.
SUMMARY_LIMIT = 60000

URL_RE = re.compile(r"https?://[^\s)\]>\"']+")
PAGE_ID_RE = re.compile(r"[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}", re.IGNORECASE)
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")


class HttpError(Exception):
    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body[:200]}")
        self.status = status


def request(method: str, url: str, token: str, body: dict | None = None, headers: dict | None = None):
    """Sends a JSON request and returns the decoded response; retries on rate limiting."""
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
            if error.code == 429 and attempt < 2:
                time.sleep(min(int(error.headers.get("Retry-After", "1")), 30))
                continue
            raise HttpError(error.code, error.read().decode(errors="replace")) from error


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


def page_status(page: dict, status_property: str) -> str | None:
    prop = page.get("properties", {}).get(status_property)
    if not prop:
        return None
    kind = prop.get("type")
    if kind in ("status", "select"):
        return (prop.get(kind) or {}).get("name")
    return None


def pr_references(page: dict, pr_property: str, pr_url: str) -> bool | None:
    """True/False when the property is readable; None when the API does not expose it as text."""
    prop = page.get("properties", {}).get(pr_property)
    if not prop:
        return None
    kind = prop.get("type")
    if kind == "url":
        return (prop.get("url") or "").rstrip("/") == pr_url
    if kind in ("rich_text", "title"):
        items = prop.get(kind, [])
        texts = [plain_text(items)] + [item.get("href") or "" for item in items]
        return any(pr_url in text for text in texts)
    return None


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
                self.pages[page_id] = error
        return self.pages[page_id]

    def evaluate_page(self, page_id: str, pr_url: str) -> dict:
        row = {"id": page_id, "title": page_id, "status": "-", "ok": False, "note": ""}
        page = self.fetch_page(page_id)
        if isinstance(page, HttpError):
            row["note"] = "page not found or not shared with the integration" if page.status in (403, 404) else str(page)
            return row
        row["title"] = page_title(page)
        parent = page.get("parent", {})
        if normalize_id(parent.get("data_source_id") or "") != normalize_id(self.config["data_source_id"]):
            row["note"] = "page is not in the evidence database"
            return row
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
                print(f"::warning title=evidence-check::property '{pr_property}' is not readable through the API; PR link not verified")
            elif not referenced:
                row["note"] = f"'{pr_property}' does not reference this PR"
                return row
        row["ok"] = True
        return row

    def evaluate_pr(self, pr: dict) -> tuple[str, str]:
        """Returns (conclusion, summary) for one pull request payload."""
        labels = [label["name"] for label in pr.get("labels", [])]
        if self.config["skip_label"] and self.config["skip_label"] in labels:
            return "success", "Check skipped by label."
        ids = extract_page_ids(pr.get("body") or "", self.config["section"])
        if not ids:
            return "failure", f"No Notion evidence link found in the '{self.config['section']}' section of the description."
        rows = [self.evaluate_page(page_id, pr["html_url"].rstrip("/")) for page_id in ids]
        return ("success" if all(r["ok"] for r in rows) else "failure"), render_table(rows)


def render_table(rows: list[dict]) -> str:
    def cell(text: str) -> str:
        return text.replace("|", "\\|").replace("\n", " ")

    lines = ["| Evidence | Status | OK |", "|---|---|---|"]
    for row in rows:
        title = cell(row["title"])
        status = cell(row["status"] + (f" ({row['note']})" if row["note"] else ""))
        lines.append(f"| {title} (`{row['id']}`) | {status} | {'yes' if row['ok'] else 'no'} |")
    return "\n".join(lines)


def check_run_payload(name: str, sha: str, conclusion: str, summary: str) -> dict:
    title = "Evidence approved" if conclusion == "success" else "Evidence not approved"
    return {
        "name": name,
        "head_sha": sha,
        "status": "completed",
        "conclusion": conclusion,
        "output": {"title": title, "summary": summary[:SUMMARY_LIMIT]},
    }


def publish(config: dict, pr: dict, conclusion: str, summary: str) -> None:
    payload = check_run_payload(config["check_name"], pr["head"]["sha"], conclusion, summary)
    request(
        "POST",
        f"{GITHUB_API}/repos/{config['repository']}/check-runs",
        config["github_token"],
        payload,
        {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"},
    )


def list_open_prs(config: dict) -> list[dict]:
    prs: list[dict] = []
    page = 1
    while True:
        query = {"state": "open", "per_page": 100, "page": page}
        if config["base"]:
            query["base"] = config["base"]
        batch = request(
            "GET",
            f"{GITHUB_API}/repos/{config['repository']}/pulls?{urllib.parse.urlencode(query)}",
            config["github_token"],
            headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"},
        )
        prs.extend(batch)
        if len(batch) < 100:
            return prs
        page += 1


def run(config: dict, event_name: str, event_path: str) -> int:
    evaluator = Evaluator(config)
    if event_name == "pull_request":
        with open(event_path, encoding="utf-8") as f:
            prs = [json.load(f)["pull_request"]]
    elif event_name in ("schedule", "workflow_dispatch"):
        prs = list_open_prs(config)
    else:
        print(f"::error title=evidence-check::unsupported event '{event_name}'", file=sys.stderr)
        return 1

    failed = 0
    for pr in prs:
        try:
            conclusion, summary = evaluator.evaluate_pr(pr)
            publish(config, pr, conclusion, summary)
            print(f"PR #{pr['number']}: {conclusion}")
        except HttpError as error:
            failed += 1
            print(f"::error title=evidence-check::PR #{pr['number']}: {error}", file=sys.stderr)
    return 1 if failed else 0


def config_from_env() -> dict:
    env = os.environ
    return {
        "notion_token": env["NOTION_TOKEN"],
        "github_token": env["GITHUB_TOKEN"],
        "repository": env["GITHUB_REPOSITORY"],
        "data_source_id": env["DATA_SOURCE_ID"],
        "check_name": env.get("CHECK_NAME") or "evidence-approved",
        "section": env.get("SECTION") or "Evidence",
        "status_property": env.get("STATUS_PROPERTY") or "Status",
        "approved_status": env.get("APPROVED_STATUS") or "Approved",
        "pr_property": env.get("PR_PROPERTY", ""),
        "skip_label": env.get("SKIP_LABEL", ""),
        "base": env.get("BASE", ""),
    }


if __name__ == "__main__":
    sys.exit(run(config_from_env(), os.environ["GITHUB_EVENT_NAME"], os.environ.get("GITHUB_EVENT_PATH", "")))
