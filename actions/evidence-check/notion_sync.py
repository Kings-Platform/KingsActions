import json
import os
import sys

from evidence_check import (
    GITHUB_API,
    GITHUB_HEADERS,
    NOTION_API,
    NOTION_VERSION,
    HttpError,
    extract_page_ids,
    normalize_id,
    page_title,
    request,
    write_summary,
)

PR_NUMBER_PROPERTY = "PR Number"
NOTION_HEADERS = {"Notion-Version": NOTION_VERSION}


def notion(config: dict, method: str, path: str, body: dict | None = None):
    return request(method, f"{NOTION_API}{path}", config["notion_sync_token"], body, NOTION_HEADERS)


def warn(message: str) -> None:
    print(f"::warning title=evidence-check sync::{message}")


def find_pr_page(config: dict, relation_property: str, evidence_page: dict, pr: dict) -> str | None:
    """Id of the page, in the data source the relation points to, that stands for this PR."""
    prop = evidence_page.get("properties", {}).get(relation_property)
    if not prop or prop.get("type") != "relation":
        raise HttpError(0, f"property '{relation_property}' is not a relation of the evidence database")
    schema = notion(config, "GET", f"/data_sources/{config['data_source_id']}")
    target = schema.get("properties", {}).get(relation_property, {}).get("relation", {}).get("data_source_id")
    if not target:
        raise HttpError(0, f"cannot find the data source behind '{relation_property}'")
    query = {"filter": {"property": PR_NUMBER_PROPERTY, "number": {"equals": pr["number"]}}}
    results = notion(config, "POST", f"/data_sources/{target}/query", query).get("results", [])
    if len(results) > 1:
        # The synced table can hold several repositories: the title tells them apart.
        results = [r for r in results if page_title(r).strip() == pr.get("title", "").strip()] or results
    return results[0]["id"] if len(results) == 1 else None


def relation_ids(page: dict, relation_property: str) -> list[str]:
    prop = page.get("properties", {}).get(relation_property, {})
    return [item["id"] for item in prop.get("relation", [])]


def sync_page(config: dict, page_id: str, pr: dict) -> str:
    """Writes the PR on one evidence page; returns a short outcome for the summary."""
    page = notion(config, "GET", f"/pages/{page_id}")
    parent = page.get("parent", {})
    if normalize_id(parent.get("data_source_id") or "") != normalize_id(config["data_source_id"]):
        return "skipped (not in the evidence database)"
    properties: dict = {}
    url_property = config["pr_url_property"]
    current_url = (page.get("properties", {}).get(url_property) or {}).get("url")
    # The first PR owns the evidence: a later one that only cites it (an epic merged to its base) must not take it.
    if not current_url:
        properties[url_property] = {"url": pr["html_url"]}
    outcome = f"PR url kept ({current_url})" if current_url else "PR url set"
    relation_property = config["pr_relation_property"]
    if relation_property:
        target = find_pr_page(config, relation_property, page, pr)
        if target is None:
            warn(f"PR #{pr['number']} not in the synced table; no relation was set on {page_id}")
            outcome += ", PR not in the synced table"
        else:
            current = relation_ids(page, relation_property)
            if normalize_id(target) not in [normalize_id(i) for i in current]:
                properties[relation_property] = {"relation": [{"id": i} for i in current] + [{"id": target}]}
            outcome += ", PR relation set"
    if properties:
        notion(config, "PATCH", f"/pages/{page_id}", {"properties": properties})
    elif current_url == pr["html_url"]:
        outcome = "already up to date"
    return outcome


def run(config: dict, event_name: str, event_path: str) -> int:
    """Always returns 0: the link is a convenience and the verification step decides pass or fail."""
    if event_name != "pull_request":
        print("::notice title=evidence-check sync::only runs on pull_request events")
        return 0
    if not config["notion_sync_token"]:
        warn("notion-sync is on but notion-sync-token is empty; nothing was written")
        return 0
    rows = ["| Evidence | Result |", "|---|---|"]
    try:
        with open(event_path, encoding="utf-8") as f:
            number = json.load(f)["pull_request"]["number"]
        pr = request("GET", f"{GITHUB_API}/repos/{config['repository']}/pulls/{number}", config["github_token"], None, GITHUB_HEADERS)
        ids = extract_page_ids(pr.get("body") or "", config["section"])
    except (HttpError, OSError, KeyError, ValueError) as error:
        warn(f"could not read the PR: {error}")
        write_summary(f"Notion sync skipped: could not read the PR ({error}).")
        return 0
    for page_id in ids:
        try:
            outcome = sync_page(config, page_id, pr)
        except HttpError as error:
            warn(f"{page_id}: {error}")
            outcome = "failed (see warning)"
        rows.append(f"| `{page_id}` | {outcome} |")
    if ids:
        write_summary("### Notion sync\n\n" + "\n".join(rows))
    else:
        print("no evidence linked; nothing to sync")
    return 0


def config_from_env() -> dict:
    env = os.environ
    return {
        "notion_sync_token": env.get("NOTION_SYNC_TOKEN", ""),
        "github_token": env["GITHUB_TOKEN"],
        "repository": env["GITHUB_REPOSITORY"],
        "data_source_id": env["DATA_SOURCE_ID"],
        "section": env.get("SECTION") or "Evidence",
        "pr_url_property": env.get("PR_URL_PROPERTY") or "PR",
        "pr_relation_property": env.get("PR_RELATION_PROPERTY", ""),
    }


if __name__ == "__main__":
    sys.exit(run(config_from_env(), os.environ["GITHUB_EVENT_NAME"], os.environ.get("GITHUB_EVENT_PATH", "")))
