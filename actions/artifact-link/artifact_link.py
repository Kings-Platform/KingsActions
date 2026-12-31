"""Publishes the link of a browsable artifact to the run summary, to an annotation of the run and to one
sticky PR comment that lists every round, newest first."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

KEY_RE = re.compile(r"^[a-z0-9-]+$")
# Text and status are stored escaped, so they are read back as written; only the URL is parsed strictly.
ROW_RE = re.compile(r"^\| \[((?:\\.|[^\\\]])*)\]\((https://[^)\s]+)\) \| `([0-9a-f]{1,40})` \| ((?:\\.|[^\\|\n])*) \|$", re.MULTILINE)
MAX_ROWS = 30
STATUS_LABELS = {"success": "✅ Sucesso", "failure": "❌ Falha", "cancelled": "⚪ Cancelado", "skipped": "⚪ Ignorado"}
SHA_LENGTH = 7


def marker(key: str) -> str:
    # The closing `-->` keeps key `a` from matching the marker of key `a-b`.
    return f"<!-- artifact-link: {key} -->"


def escape(value: str) -> str:
    """One line of inert Markdown: nothing in it can close the link, split a cell or open HTML."""
    one_line = " ".join(value.split())
    out = re.sub(r"([\\|\[\]`*_~])", r"\\\1", one_line)
    return out.replace("<", "&lt;").replace(">", "&gt;")


def clean_url(url: str) -> str:
    if not url.startswith("https://") or re.search(r"\s", url):
        raise ValueError(f"the artifact URL must be an https:// URL without spaces, got {url!r}")
    # Parentheses would close the Markdown link and a pipe would split the table cell.
    return quote(url, safe=":/?#[]@!$&'*+,;=%-._~")


def status_label(status: str) -> str:
    if not status:
        return "-"
    return STATUS_LABELS.get(status, escape(status))


def make_row(url: str, text: str, sha: str, status: str) -> dict:
    return {"url": clean_url(url), "text": escape(text), "sha": sha[:SHA_LENGTH].lower(), "status": status_label(status)}


def parse_rows(body: str) -> list[dict]:
    return [{"text": text, "url": url, "sha": sha, "status": status.strip()} for text, url, sha, status in ROW_RE.findall(body or "")]


def merge_rows(new: dict, earlier: list[dict]) -> list[dict]:
    """Newest first; the same URL replaces its earlier row instead of repeating it."""
    return ([new] + [row for row in earlier if row["url"] != new["url"]])[:MAX_ROWS]


def render_row(row: dict) -> str:
    return f"| [{row['text']}]({row['url']}) | `{row['sha']}` | {row['status']} |"


def render_comment(key: str, title: str, note: str, rows: list[dict]) -> str:
    lines = [marker(key), f"## {escape(title)}", ""]
    if note:
        lines += [escape(note), ""]
    lines += ["| Link | Commit | Resultado |", "|---|---|---|", *map(render_row, rows)]
    return "\n".join(lines)


def render_summary(title: str, note: str, row: dict) -> str:
    lines = [f"## {escape(title)}", ""]
    if note:
        lines += [escape(note), ""]
    lines.append(f"[{row['text']}]({row['url']})" + ("" if row["status"] == "-" else f" - {row['status']}"))
    return "\n".join(lines) + "\n"


def render_notice(title: str, text: str, url: str) -> str:
    """The link as an annotation of the run, where GitHub makes a bare URL clickable."""
    def data(value: str) -> str:
        return " ".join(value.split()).replace("%", "%25")
    name = data(title).replace(":", "%3A").replace(",", "%2C")
    return f"::notice title={name}::{data(text)}: {data(url)}"


def head_sha(event_path: str, fallback: str) -> str:
    """The pull request head: on pull_request events GITHUB_SHA is a merge commit nobody can check out from the PR."""
    if event_path and Path(event_path).is_file():
        event = json.loads(Path(event_path).read_text(encoding="utf-8"))
        sha = ((event.get("pull_request") or {}).get("head") or {}).get("sha")
        if sha:
            return sha
    return fallback


def is_ours(comment: dict, key: str) -> bool:
    """A person can paste the marker into their own comment; only a bot's comment is ever edited."""
    return (comment.get("user") or {}).get("type") == "Bot" and marker(key) in (comment.get("body") or "")


def gh(*args: str, body: dict | None = None):
    result = subprocess.run(["gh", "api", *args] + (["--input", "-"] if body is not None else []), capture_output=True,
                            text=True, encoding="utf-8", input=json.dumps(body) if body is not None else None)
    if result.returncode != 0:
        raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
    return json.loads(result.stdout) if result.stdout.strip() else {}


def find_comment(repo: str, number: str, key: str) -> dict | None:
    found, page = None, 1
    while True:
        comments = gh(f"repos/{repo}/issues/{number}/comments?per_page=100&page={page}")
        found = next((c for c in reversed(comments) if is_ours(c, key)), found)
        if found or len(comments) < 100:
            return found
        page += 1


def upsert_comment(repo: str, number: str, key: str, title: str, note: str, new: dict) -> None:
    existing = find_comment(repo, number, key)
    body = render_comment(key, title, note, merge_rows(new, parse_rows(existing["body"]) if existing else []))
    if existing:
        gh("-X", "PATCH", f"repos/{repo}/issues/comments/{existing['id']}", body={"body": body})
    else:
        gh("-X", "POST", f"repos/{repo}/issues/{number}/comments", body={"body": body})


def write_summary(text: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")


def main() -> int:
    # Windows consoles default to a legacy code page that cannot print the status symbols.
    sys.stdout.reconfigure(encoding="utf-8")
    url = os.environ.get("ARTIFACT_URL", "").strip()
    if not url:
        print("::notice title=artifact-link::no artifact URL (the upload found no file), nothing to link")
        return 0
    key, number = os.environ["LINK_KEY"], os.environ.get("PR_NUMBER", "").strip()
    if not KEY_RE.match(key):
        print(f"::error title=artifact-link::key must match ^[a-z0-9-]+$, got {key!r}")
        return 1
    if number and not number.isdigit():
        print(f"::error title=artifact-link::pr-number must be a number, got {number!r}")
        return 1
    title, note = os.environ["LINK_TITLE"], os.environ.get("LINK_NOTE", "")
    try:
        row = make_row(url, os.environ["LINK_TEXT"], head_sha(os.environ.get("GITHUB_EVENT_PATH", ""), os.environ.get("GITHUB_SHA", "")),
                       os.environ.get("LINK_STATUS", ""))
    except ValueError as error:
        print(f"::error title=artifact-link::{error}")
        return 1
    # Before the comment: if GitHub refuses it, the link is still in the run.
    write_summary(render_summary(title, note, row))
    print(render_notice(title, os.environ["LINK_TEXT"], row["url"]))
    if not number:
        return 0
    try:
        upsert_comment(os.environ["GITHUB_REPOSITORY"], number, key, title, note, row)
    except subprocess.CalledProcessError as error:
        print(f"::error title=artifact-link::could not write the comment on PR #{number}; the job needs "
              f"`pull-requests: write`: {(error.stderr or error.stdout or '').strip()}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
