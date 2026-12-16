import json
import os
import subprocess
import time
from urllib.parse import quote

MARKER = "<!-- gitflow-sync-conflict -->"
POLLS = 12
POLL_SECONDS = 5


def gh(*args: str, check: bool = True) -> str:
    result = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8")
    if result.returncode != 0:
        if check:
            # Output is captured, so without this the job log shows only the exit status.
            print(f"::error title=gh {args[0]}::{(result.stderr or result.stdout).strip()}")
            raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
        # On failure stdout can hold the error body; a caller that tolerates failure wants "nothing".
        return ""
    return result.stdout


def write_output(name: str, value: str) -> None:
    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(f"{name}={value}\n")


def split(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def enc(name: str) -> str:
    """A branch name inside one path segment: its slashes must not split the path."""
    return quote(name, safe="")


def ahead_by(repository: str, base: str, head: str) -> int:
    """Commits in `head` that `base` lacks. An unreadable answer is an error, never zero."""
    out = gh("api", f"repos/{repository}/compare/{enc(base)}...{enc(head)}?per_page=1", "--jq", ".ahead_by").strip()
    if not out.isdigit():
        raise SystemExit(f"::error title=gitflow-sync-open::cannot read how far `{head}` is ahead of `{base}`, nothing changed")
    return int(out)


def branch_sha(repository: str, branch: str) -> str:
    """Tip of a branch; empty when it does not exist."""
    return gh("api", f"repos/{repository}/branches/{enc(branch)}", "--jq", ".commit.sha", check=False).strip()


def sync_branch(repository: str, source: str, target: str, branch: str) -> None:
    tip = branch_sha(repository, source)
    if not tip:
        raise SystemExit(f"::error title=gitflow-sync-open::cannot read the tip of `{source}`, nothing changed")
    current = branch_sha(repository, branch)
    if not current:
        gh("api", f"repos/{repository}/git/refs", "-f", f"ref=refs/heads/{branch}", "-f", f"sha={tip}")
        print(f"::notice title=gitflow-sync-open::created `{branch}` at {tip[:7]}")
        return
    if current == tip:
        return
    diverged = ahead_by(repository, source, branch) > 0
    # Commits the target already has were merged by a person in an earlier sync; only those make the branch disposable.
    if diverged and ahead_by(repository, target, branch) > 0:
        print(f"::notice title=gitflow-sync-open::`{branch}` has commits that are not on `{source}` (a conflict resolved there?), left as it is")
        return
    # Without divergence this is a fast-forward, so force stays off and GitHub refuses anything unexpected.
    gh("api", "--method", "PATCH", f"repos/{repository}/git/refs/heads/{quote(branch, safe='/')}", "-f", f"sha={tip}", "-F", f"force={str(diverged).lower()}")
    print(f"::notice title=gitflow-sync-open::moved `{branch}` to the tip of `{source}` ({tip[:7]})")


def check_labels(repository: str, labels: list[str]) -> None:
    existing = {name.casefold() for name in gh("api", "--paginate", f"repos/{repository}/labels?per_page=100", "--jq", ".[].name").split("\n")}
    missing = [label for label in labels if label.casefold() not in existing]
    if missing:
        raise SystemExit(f"::error title=gitflow-sync-open::label not found in {repository}: {', '.join(missing)}. Create it, or remove it from `labels`")


def pull_body(source: str, target: str) -> str:
    return (
        f"Traz de volta para `{target}` o que já está em `{source}`.\n\n"
        f"Não há código novo aqui: todos os commits deste PR já estão em `{source}`. "
        f"Entra com **merge commit** (não use squash nem rebase), para que `{target}` passe a conter o histórico de `{source}`."
    )


def find_pull(repository: str, source_branch: str, target: str) -> str:
    """The open PR of the sync branch, matched here: the API's own `head` filter can answer empty for a PR that is open."""
    out = gh("api", "--paginate", f"repos/{repository}/pulls?state=open&base={enc(target)}&per_page=100",
             "--jq", '.[] | [(.number | tostring), .head.ref, (.head.repo.full_name // "")] | @tsv')
    rows = (line.split("\t") for line in out.splitlines() if line)
    return next((number for number, ref, repo in rows if ref == source_branch and repo == repository), "")


def ensure_pull(repository: str, source: str, target: str, branch: str, title: str, labels: list[str]) -> str:
    number = find_pull(repository, branch, target)
    if number:
        print(f"::notice title=gitflow-sync-open::reusing PR #{number}")
    else:
        number = gh("api", f"repos/{repository}/pulls", "-f", f"title={title}", "-f", f"head={branch}", "-f", f"base={target}",
                    "-f", f"body={pull_body(source, target)}", "-F", "draft=false", "--jq", ".number").strip()
        print(f"::notice title=gitflow-sync-open::opened PR #{number}")
    if labels:
        gh("api", f"repos/{repository}/issues/{number}/labels", *(arg for label in labels for arg in ("-f", f"labels[]={label}")))
    return number


def mergeable(repository: str, number: str) -> bool | None:
    """False when GitHub says there is a conflict; None when it never finished computing."""
    for attempt in range(POLLS):
        out = gh("api", f"repos/{repository}/pulls/{number}", "--jq", ".mergeable").strip()
        if out in ("true", "false"):
            return out == "true"
        if attempt < POLLS - 1:
            time.sleep(POLL_SECONDS)
    return None


def conflict_body(source: str, target: str, branch: str, notify: str) -> str:
    mention = f"@{notify.lstrip('@')} " if notify else ""
    return (
        f"{MARKER}\n{mention}Este PR tem **conflito** e não vai entrar sozinho: `{target}` mudou em algo que `{source}` também mudou.\n\n"
        f"Resolva o conflito na branch `{branch}` (por exemplo, faça merge de `{target}` nela e corrija os arquivos). "
        f"Como ela passa a ter um commit que não está em `{source}`, o merge automático não vai mais acontecer: "
        "depois que os checks passarem, o merge fica com uma pessoa."
    )


def announce_conflict(repository: str, number: str, source: str, target: str, branch: str, notify: str) -> None:
    jq = f'.[] | select(.body | contains("{MARKER}")) | .id'
    if not gh("api", "--paginate", f"repos/{repository}/issues/{number}/comments?per_page=100", "--jq", jq).strip():
        gh("api", f"repos/{repository}/issues/{number}/comments", "-f", f"body={conflict_body(source, target, branch, notify)}")
    print(f"::warning title=gitflow-sync-open::PR #{number} (`{branch}` into `{target}`) has a conflict and needs a person")


def run(repository: str, source: str, target: str, branch: str, title: str, labels: list[str], notify: str) -> tuple[str, bool]:
    """Returns the sync PR number (empty when there is nothing to sync) and whether it conflicts."""
    if ahead_by(repository, target, source) == 0:
        print(f"::notice title=gitflow-sync-open::`{target}` already contains `{source}`, nothing to sync")
        return "", False
    if labels:
        check_labels(repository, labels)
    sync_branch(repository, source, target, branch)
    number = ensure_pull(repository, source, target, branch, title, labels)

    state = mergeable(repository, number)
    if state is None:
        print(f"::notice title=gitflow-sync-open::GitHub did not finish computing the mergeability of PR #{number}, conflict not checked")
    elif not state:
        announce_conflict(repository, number, source, target, branch, notify)
    return number, state is False


def main() -> None:
    repository, source, target = os.environ["REPOSITORY"], os.environ["SOURCE"], os.environ["TARGET"]
    branch = os.environ.get("BRANCH") or f"sync/{source}-to-{target}"
    title = os.environ.get("PR_TITLE") or f"Sync {source} \u2192 {target}"
    labels, notify = split(os.environ.get("LABELS", "")), os.environ.get("NOTIFY", "").strip()
    number, conflict = run(repository, source, target, branch, title, labels, notify)
    write_output("pr-number", number)
    write_output("conflict", "true" if conflict else "false")


if __name__ == "__main__":
    main()
