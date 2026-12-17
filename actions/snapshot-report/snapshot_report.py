"""UI snapshot report: classifies the report a test run wrote, publishes the images and the sticky
PR comment, guards the accept flow and closes it. Knows nothing about the test framework."""
import base64
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

MARKER = "<!-- ui-snapshot -->"
IDS_RE = re.compile(r"<!-- snapshot-ids: ([^>]*?) -->")
CHECKED_RE = re.compile(r"^- \[[xX]\] Aceitar as alterações acima", re.MULTILINE)
UNCHECKED_RE = re.compile(r"^- \[ \] Aceitar as alterações acima", re.MULTILINE)
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-/]*$")
STATUSES = ("same", "new", "changed", "error")
KINDS = ("expected", "obtained", "diff")
PREVIEW_BRANCH = "snapshots-preview"
MAX_STORIES_SHOWN = 40
ACCEPT_ROLES = ("admin", "maintain", "write")
PROTECTED_BRANCHES = ("main", "develop", "epic/*")
ACCEPT_LABEL = "snapshots:accept"
ALL_LABEL = "snapshots:all"
# Fixed offset, not zoneinfo: Windows runners have no time zone database. Brazil has had no DST since 2019.
ROUND_TIMEZONE = timezone(timedelta(hours=-3))
BOT_IDENTITY = ("kings-actions-bot[bot]", "368077650+kings-actions-bot[bot]@users.noreply.github.com")


class ReportError(Exception):
    """The report is missing or does not follow the contract."""


# ---------------------------------------------------------------- report

def _safe_path(value: str, field: str) -> str:
    path = PurePosixPath(value.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts or re.match(r"^[A-Za-z]:", value):
        raise ReportError(f"{field} must be a path relative to the repo root: {value}")
    return str(path)


def load_report(path: str) -> dict:
    """Reads and validates the report; paths are normalized to forward slashes."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ReportError(f"report not found: {path}") from None
    except ValueError as error:
        raise ReportError(f"report is not valid JSON: {error}") from None
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("stories"), list):
        raise ReportError('report must be {"version": 1, "baselines": ..., "stories": [...]}')
    stories = []
    for story in data["stories"]:
        story_id, status = story.get("id", ""), story.get("status")
        if not ID_RE.match(story_id) or ".." in story_id.split("/"):
            raise ReportError(f"invalid story id: {story_id!r}")
        if status not in STATUSES:
            raise ReportError(f"story {story_id}: invalid status {status!r}")
        entry = {"id": story_id, "status": status}
        for kind in KINDS:
            if story.get(kind):
                entry[kind] = _safe_path(story[kind], f"{story_id}.{kind}")
        stories.append(entry)
    return {"baselines": data.get("baselines", ""), "stories": stories}


def classify(report: dict) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {status: [] for status in STATUSES}
    for story in report["stories"]:
        groups[story["status"]].append(story)
    return groups


def outcome(groups: dict[str, list[dict]]) -> str:
    """changed wins over new: an unreviewed change blocks the automatic baselines."""
    if groups["changed"] or groups["error"]:
        return "changed"
    return "new" if groups["new"] else "same"


def ids_of(stories: list[dict]) -> list[str]:
    return [story["id"] for story in stories]


def artifact_paths(groups: dict[str, list[dict]]) -> list[str]:
    paths = {story[kind] for status in ("new", "changed", "error") for story in groups[status] for kind in KINDS if kind in story}
    return sorted(paths)


# ---------------------------------------------------------------- comment

def parse_marker_ids(body: str) -> list[str]:
    match = IDS_RE.search(body or "")
    ids = [item.strip() for item in match.group(1).split(",")] if match else []
    return [item for item in ids if ID_RE.match(item)]


def is_sticky(body: str) -> bool:
    return MARKER in (body or "")


def checkbox_checked(body: str) -> bool:
    return bool(CHECKED_RE.search(body or ""))


def has_pending_checkbox(body: str) -> bool:
    return bool(UNCHECKED_RE.search(body or ""))


def _images(story: dict, urls: dict) -> str:
    return " | ".join(f"![{kind}]({urls[story['id']][kind]})" if kind in urls.get(story["id"], {}) else "-" for kind in KINDS)


def _story_table(stories: list[dict], urls: dict, headers: str) -> list[str]:
    lines = []
    for story in stories[:MAX_STORIES_SHOWN]:
        lines += [f"<details><summary><code>{story['id']}</code> ({story['status']})</summary>", "",
                  f"| {headers} |", "|---|---|---|", f"| {_images(story, urls)} |", "", "</details>", ""]
    if len(stories) > MAX_STORIES_SHOWN:
        lines += [f"... e mais {len(stories) - MAX_STORIES_SHOWN} (veja o artifact da execução).", ""]
    return lines


def render_round(sha: str, commit_url: str, when: datetime) -> str:
    """The comment is edited in place on every push and GitHub shows only its creation date: this line says
    which commit and which run the images come from."""
    return f"Rodada de [`{sha[:7]}`]({commit_url}), {when.astimezone(ROUND_TIMEZONE):%d/%m %H:%M}" if sha else ""


def _header(title: str, round_line: str) -> list[str]:
    return [MARKER, title, ""] + ([round_line, ""] if round_line else [])


def render_changes(groups: dict, urls: dict, run_url: str, round_line: str = "") -> str:
    changed = groups["changed"] + groups["error"]
    lines = _header("## UI snapshots: alterações encontradas", round_line)
    lines += [f"### Alteradas ({len(changed)})", ""] + _story_table(changed, urls, "Antes | Depois | Diff")
    if groups["new"]:
        lines += [f"### Novas ({len(groups['new'])})", ""] + _story_table(groups["new"], urls, "- | Depois | -")
    ids = ",".join(ids_of(changed) + ids_of(groups["new"]))
    lines += [f"[Execução]({run_url})", "", f"- [ ] Aceitar as alterações acima <!-- snapshot-ids: {ids} -->"]
    return "\n".join(lines)


def render_new(groups: dict, urls: dict, run_url: str, round_line: str = "") -> str:
    lines = _header(f"## UI snapshots: Novos ({len(groups['new'])})", round_line) + [
             "As imagens de referência abaixo foram geradas e commitadas automaticamente pelo bot.", ""]
    lines += _story_table(groups["new"], urls, "- | Depois | -")
    return "\n".join(lines + [f"[Execução]({run_url})"])


def render_accepted(ids: list[str], sha: str, changed: bool = True) -> str:
    where = f"✅ Alterações aceitas no commit {sha[:7]}" if changed else "✅ Nenhuma alteração de referência pendente"
    shown = ", ".join(f"`{item}`" for item in ids[:MAX_STORIES_SHOWN]) or "todas as imagens"
    return "\n".join([MARKER, "## UI snapshots", "", where, "", shown])


def render_clean(round_line: str = "") -> str:
    return "\n".join(_header("## UI snapshots", round_line) + ["✅ Sem diferenças."])


def render_summary(groups: dict, state: str) -> str:
    rows = "\n".join(f"| {status} | {len(groups[status])} |" for status in STATUSES)
    lines = [f"## UI snapshots: {state}", "", "| Status | Stories |", "|---|---|", rows, ""]
    for status in ("changed", "error", "new"):
        if groups[status]:
            lines += [f"**{status}**: " + ", ".join(f"`{item}`" for item in ids_of(groups[status])[:100]), ""]
    return "\n".join(lines)


# ---------------------------------------------------------------- accept guard

def branch_protected(branch: str) -> bool:
    return any(fnmatch.fnmatchcase(branch, pattern) for pattern in PROTECTED_BRANCHES)


def decide(*, event_name: str, permission: str, label: str = "", sticky_body: str = "", sticky_is_bot: bool = False,
           previous_body: str = "", head_repo: str, repo: str, head_branch: str) -> dict:
    """Pure decision of the accept flow: {allowed, reason, mode, ids}."""
    def no(reason: str) -> dict:
        return {"allowed": False, "reason": reason, "mode": "", "ids": []}

    if permission not in ACCEPT_ROLES:
        return no(f"the actor has '{permission}' permission; write, maintain or admin is required")
    if head_repo != repo:
        return no("the PR comes from a fork; baselines are never pushed to forks")
    if branch_protected(head_branch):
        return no(f"the PR branch '{head_branch}' is protected from automatic baseline commits")
    if event_name == "pull_request" and label == ALL_LABEL:
        return {"allowed": True, "reason": "", "mode": "all", "ids": []}
    if event_name == "pull_request" and label != ACCEPT_LABEL:
        return no(f"label '{label}' is not an accept label")
    if not (sticky_is_bot and is_sticky(sticky_body)):
        return no("the comment is not the bot's snapshot comment")
    if event_name == "issue_comment":
        if not checkbox_checked(sticky_body):
            return no("the accept checkbox is not checked")
        if not has_pending_checkbox(previous_body):
            return no("the edit did not tick the accept checkbox")
    ids = parse_marker_ids(sticky_body)
    if not ids:
        return no("the snapshot comment lists no ids to accept")
    return {"allowed": True, "reason": "", "mode": "ids", "ids": ids}


# ---------------------------------------------------------------- GitHub

def gh(*args: str, body: dict | None = None):
    # utf-8 explicitly: on Windows text mode decodes as cp1252 and the accented checkbox text stops matching.
    result = subprocess.run(["gh", "api", *args] + (["--input", "-"] if body is not None else []), check=True,
                            capture_output=True, text=True, encoding="utf-8", input=json.dumps(body) if body is not None else None)
    return json.loads(result.stdout) if result.stdout.strip() else {}


def find_sticky(repo: str, number: str) -> dict | None:
    found, page = None, 1
    while True:
        comments = gh(f"repos/{repo}/issues/{number}/comments?per_page=100&page={page}")
        found = next((c for c in reversed(comments) if is_sticky(c["body"]) and c["user"]["type"] == "Bot"), found)
        if found or len(comments) < 100:
            return found
        page += 1


def upsert_comment(repo: str, number: str, body: str) -> None:
    sticky = find_sticky(repo, number)
    if sticky:
        gh("-X", "PATCH", f"repos/{repo}/issues/comments/{sticky['id']}", body={"body": body})
    else:
        gh("-X", "POST", f"repos/{repo}/issues/{number}/comments", body={"body": body})


def add_label(repo: str, number: str, label: str) -> None:
    gh("-X", "POST", f"repos/{repo}/issues/{number}/labels", body={"labels": [label]})


def remove_label(repo: str, number: str, label: str) -> None:
    subprocess.run(["gh", "api", "-X", "DELETE", f"repos/{repo}/issues/{number}/labels/{label}"], capture_output=True)


def _git(cwd: str, *args: str, token: str = "", check: bool = True):
    prefix = ["-c", "http.extraheader=AUTHORIZATION: basic " + base64.b64encode(f"x-access-token:{token}".encode()).decode()] if token else []
    return subprocess.run(["git", "-C", cwd, *prefix, *args], check=check, capture_output=True, text=True)


def publish_images(repo: str, token: str, number: str, run_id: str, stories: list[dict]) -> dict:
    """Commits the images under <pr>/<run>/<id>/ on the orphan preview branch and returns their raw URLs."""
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    urls: dict[str, dict[str, str]] = {}
    files = []
    for story in stories[:MAX_STORIES_SHOWN]:
        for kind in KINDS:
            source = story.get(kind)
            if source and Path(source).is_file():
                target = f"{number}/{run_id}/{story['id']}/{kind}{Path(source).suffix}"
                files.append((Path(source), target))
                urls.setdefault(story["id"], {})[kind] = f"https://raw.githubusercontent.com/{repo}/{PREVIEW_BRANCH}/{target}"
    if not files:
        return urls
    for attempt in range(3):
        work = tempfile.mkdtemp()
        try:
            _git(work, "init", "-q")
            _git(work, "remote", "add", "origin", f"{server}/{repo}.git")
            if _git(work, "fetch", "--depth", "1", "origin", PREVIEW_BRANCH, token=token, check=False).returncode == 0:
                _git(work, "checkout", "-q", "-B", PREVIEW_BRANCH, "FETCH_HEAD")
            else:
                _git(work, "checkout", "-q", "--orphan", PREVIEW_BRANCH)
            for source, target in files:
                destination = Path(work) / target
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, destination)
            _git(work, "add", "-A")
            if _git(work, "diff", "--staged", "--quiet", check=False).returncode != 0:
                _git(work, "-c", f"user.name={BOT_IDENTITY[0]}", "-c", f"user.email={BOT_IDENTITY[1]}",
                     "commit", "-q", "-m", f"Preview of PR {number}, run {run_id}")
                if _git(work, "push", "origin", f"HEAD:refs/heads/{PREVIEW_BRANCH}", token=token, check=False).returncode != 0:
                    if attempt == 2:
                        raise ReportError("could not push the images to the preview branch")
                    continue
            return urls
        finally:
            shutil.rmtree(work, ignore_errors=True)
    return urls


# ---------------------------------------------------------------- outputs

def write_output(name: str, value: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"{name}<<EOF_{name}\n{value}\nEOF_{name}\n")


def write_summary(text: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")


def run_url() -> str:
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    return f"{server}/{os.environ.get('GITHUB_REPOSITORY', '')}/actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}"


# ---------------------------------------------------------------- modes

def mode_classify() -> int:
    groups = classify(_load_or_explain())
    state = outcome(groups)
    write_output("outcome", state)
    write_output("new-ids", ",".join(ids_of(groups["new"])))
    write_output("changed-ids", ",".join(ids_of(groups["changed"] + groups["error"])))
    write_output("artifact-paths", "\n".join([os.environ["REPORT"], *artifact_paths(groups)]))
    write_summary(render_summary(groups, state))
    print(f"outcome={state}")
    return 0


def _load_or_explain() -> dict:
    try:
        return load_report(os.environ["REPORT"])
    except ReportError as error:
        test = os.environ.get("TEST_OUTCOME", "")
        hint = f" (the test command {test})" if test and test != "success" else ""
        print(f"::error::{error}{hint}")
        raise SystemExit(1)


def mode_verify() -> int:
    """Every story must be 'same', and every expected id must have been reported."""
    report = _load_or_explain()
    expected = {item for item in os.environ.get("EXPECTED_IDS", "").split(",") if item}
    reported = set(ids_of(report["stories"]))
    problems = [f"{s['id']} is {s['status']}" for s in report["stories"] if s["status"] != "same"]
    problems += [f"{item} was not reported" for item in sorted(expected - reported)]
    if problems:
        print("::error::The regenerated baselines are not stable: " + "; ".join(problems))
        write_summary("## UI snapshots: regenerated baselines are not stable\n\n" + "\n".join(f"- {p}" for p in problems))
        return 1
    return 0


def mode_pending() -> int:
    """Fails the run: the compare found changes that nobody accepted yet."""
    print("::error::UI snapshots differ from the baselines. See the job summary and the PR comment; "
          "tick the accept checkbox (or add the snapshots:accept label) to accept them.")
    return 1


def current_round(repo: str) -> str:
    """The PR head commit this run tested (pull_request.head.sha, not the merge commit GITHUB_SHA points to)."""
    event_path = os.environ.get("GITHUB_EVENT_PATH", "")
    event = json.loads(Path(event_path).read_text(encoding="utf-8")) if event_path and Path(event_path).is_file() else {}
    sha = ((event.get("pull_request") or {}).get("head") or {}).get("sha", "")
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    return render_round(sha, f"{server}/{repo}/commit/{sha}", datetime.now(ROUND_TIMEZONE))


def mode_publish() -> int:
    """Publishes the images and updates the sticky comment (and label) for the current outcome."""
    repo, number, token = os.environ["GITHUB_REPOSITORY"], os.environ["PR_NUMBER"], os.environ["GH_TOKEN"]
    groups = classify(_load_or_explain())
    state = outcome(groups)
    round_line = current_round(repo)
    if state == "same":
        # Any earlier comment is rewritten with this round, so a passing push never leaves an older round (or an
        # accept request for images that no longer differ) on the PR. Same text → no edit.
        sticky, clean = find_sticky(repo, number), render_clean(round_line)
        if sticky and sticky["body"].strip() != clean:
            gh("-X", "PATCH", f"repos/{repo}/issues/comments/{sticky['id']}", body={"body": clean})
        return 0
    shown = groups["changed"] + groups["error"] + groups["new"]
    urls = publish_images(repo, token, number, os.environ["GITHUB_RUN_ID"], shown)
    if state == "changed":
        upsert_comment(repo, number, render_changes(groups, urls, run_url(), round_line))
    else:
        upsert_comment(repo, number, render_new(groups, urls, run_url(), round_line))
        if os.environ.get("NEW_LABEL"):
            add_label(repo, number, os.environ["NEW_LABEL"])
    return 0


def mode_guard() -> int:
    repo = os.environ["GITHUB_REPOSITORY"]
    event_name = os.environ["GITHUB_EVENT_NAME"]
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    actor = event["sender"]["login"]
    number = str((event.get("issue") or event.get("pull_request"))["number"])
    if event_name == "issue_comment" and "pull_request" not in event["issue"]:
        return _guard_result({"allowed": False, "reason": "the comment is not on a pull request", "mode": "", "ids": []}, number, "")
    access = gh(f"repos/{repo}/collaborators/{actor}/permission")
    pr = gh(f"repos/{repo}/pulls/{number}")
    args = {"event_name": event_name, "permission": access.get("role_name") or access.get("permission", ""),
            "label": (event.get("label") or {}).get("name", ""), "head_repo": (pr["head"].get("repo") or {}).get("full_name", ""),
            "repo": repo, "head_branch": pr["head"]["ref"]}
    if event_name == "issue_comment":
        comment = event["comment"]
        args.update(sticky_body=comment["body"], sticky_is_bot=comment["user"]["type"] == "Bot",
                    previous_body=(event.get("changes") or {}).get("body", {}).get("from", ""))
    elif args["label"] == ACCEPT_LABEL:
        sticky = find_sticky(repo, number)
        args.update(sticky_body=sticky["body"] if sticky else "", sticky_is_bot=bool(sticky))
    return _guard_result(decide(**args), number, args["head_branch"])


def _guard_result(decision: dict, number: str, branch: str) -> int:
    write_output("allowed", "true" if decision["allowed"] else "false")
    write_output("mode", decision["mode"])
    write_output("ids", ",".join(decision["ids"]))
    write_output("branch", branch)
    write_output("pr-number", number)
    if decision["allowed"]:
        write_summary(f"## UI snapshots: accepting ({decision['mode']})\n\n" + (", ".join(decision["ids"]) or "all images"))
    else:
        print(f"::notice::Snapshot accept skipped: {decision['reason']}")
        write_summary(f"## UI snapshots: accept skipped\n\n{decision['reason']}")
    return 0


def mode_accepted() -> int:
    repo, number = os.environ["GITHUB_REPOSITORY"], os.environ["PR_NUMBER"]
    ids = [item for item in os.environ.get("ACCEPTED_IDS", "").split(",") if item]
    upsert_comment(repo, number, render_accepted(ids, os.environ.get("COMMIT_SHA", ""), os.environ.get("COMMIT_CHANGED") == "true"))
    if os.environ.get("ACCEPT_LABEL"):
        remove_label(repo, number, os.environ["ACCEPT_LABEL"])
    return 0


MODES = {"classify": mode_classify, "verify": mode_verify, "pending": mode_pending, "publish": mode_publish, "guard": mode_guard, "accepted": mode_accepted}


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in MODES:
        print(f"usage: snapshot_report.py {{{'|'.join(MODES)}}}", file=sys.stderr)
        return 2
    return MODES[argv[1]]()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
