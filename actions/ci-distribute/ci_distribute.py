import base64
import json
import os
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import quote

# Last line of every commit this action makes: the only proof that a commit on the branch is ours.
TRAILER = "Distributed-By: ci-distribute"
POLL_SECONDS = 30
NAME = re.compile(r"^[A-Za-z0-9._-]+$")
MODES = ("100644", "100755")
ZERO = "0" * 40


class RepoFailure(Exception):
    """A reason this repository cannot be processed; the others carry on."""


@dataclass
class Job:
    cwd: str
    repository: str
    sha: str
    owner: str
    branch: str
    title: str
    labels: list[str]
    allowed: list[str]
    notify: str
    server: str
    central_pr: str = ""


@dataclass
class Result:
    repository: str
    default: str = ""
    drift: list[str] = field(default_factory=list)
    blocked: bool = False
    error: str = ""
    number: str = ""
    state: str = ""


def gh(*args: str, check: bool = True, body: object = None) -> str:
    """Runs gh. A `body` goes through stdin as JSON, which is how lists and objects reach the API."""
    command = ["gh", *args] + (["--input", "-"] if body is not None else [])
    result = subprocess.run(command, input=None if body is None else json.dumps(body), capture_output=True, text=True, encoding="utf-8")
    if result.returncode != 0:
        if check:
            # Output is captured, so without this the job log shows only the exit status.
            print(f"::error title=gh {args[0]}::{(result.stderr or result.stdout).strip()}")
            raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
        # On failure stdout can hold the error body; a caller that tolerates failure wants "nothing".
        return ""
    return result.stdout


def api(path: str, body: object = None, method: str = "") -> dict:
    return json.loads(gh("api", *(["--method", method] if method else []), path, body=body))


def git(cwd: str, *args: str) -> bytes:
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True)
    if result.returncode != 0:
        print(f"::error title=git {args[0]}::{result.stderr.decode(errors='replace').strip()}")
        raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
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


def stop(message: str) -> SystemExit:
    return SystemExit(f"::error title=ci-distribute::{message}")


# ---- central repository -------------------------------------------------------------------------

def desired_files(job: Job, source_dir: str) -> dict[str, dict[str, tuple[str, str]]]:
    """repo -> {path in that repo: (file mode, blob sha)}, read from the central commit."""
    out = git(job.cwd, "ls-tree", "-r", "-z", job.sha, "--", f"{source_dir}/").decode()
    repos: dict[str, dict[str, tuple[str, str]]] = {}
    for entry in filter(None, out.split("\0")):
        meta, path = entry.split("\t", 1)
        mode, _, blob = meta.split()
        name, _, rel = path[len(source_dir) + 1:].partition("/")
        if rel:  # a file straight under source-dir belongs to no repository
            repos.setdefault(name, {})[rel] = (mode, blob)
    return repos


def history(job: Job, source_dir: str) -> dict[str, dict[str, set[str]]]:
    """repo -> {path: every blob sha the path ever had in the central history, deleted paths included}."""
    out = git(job.cwd, "log", job.sha, "-z", "--raw", "--no-abbrev", "--no-renames", "--root", "--format=", "--", f"{source_dir}/").decode()
    tokens = [token for token in out.split("\0") if token]
    versions: dict[str, dict[str, set[str]]] = {}
    for meta, path in zip(tokens[0::2], tokens[1::2]):
        _, _, old, new, _ = meta.split()
        name, _, rel = path[len(source_dir) + 1:].partition("/")
        versions.setdefault(name, {}).setdefault(rel, set()).update(blob for blob in (old, new) if blob != ZERO)
    return versions


def validate(files: dict[str, dict[str, tuple[str, str]]], allowed: list[str]) -> None:
    problems = []
    for name, paths in files.items():
        if not NAME.fullmatch(name) or name in (".", ".."):
            problems.append(f"`{name}` is not a valid repository name")
        for path, (mode, _) in paths.items():
            if not any(path.startswith(prefix) for prefix in allowed):
                problems.append(f"{name}/{path} is outside allowed-paths ({', '.join(allowed)})")
            if mode not in MODES:
                problems.append(f"{name}/{path} has mode {mode}; only regular files are distributed")
    if problems:
        raise stop("nothing was changed: " + "; ".join(problems))


def plan(desired: dict[str, tuple[str, str]], versions: dict[str, set[str]], current: dict[str, str], allowed: list[str],
         ever_had: Callable[[str], bool]) -> tuple[list[tuple[str, str, str | None]], list[str]]:
    """Returns the changes (path, mode, blob; blob None deletes) and the drifted paths."""
    changes, drift = [], []
    for path in sorted(desired.keys() | versions.keys()):
        if not any(path.startswith(prefix) for prefix in allowed):
            continue
        mode, blob = desired.get(path, ("100644", None))
        have = current.get(path)
        if have == blob:
            continue
        # The target's content is ours to replace only when it is a version distributed before. A missing file is ours
        # to add only when the target never had it, else someone deleted it; the central history cannot tell, since an
        # earlier version may never have been merged there.
        if have in versions.get(path, set()) or (have is None and not ever_had(path)):
            changes.append((path, mode, blob))
        else:
            drift.append(path)
    return changes, drift


# ---- target repository ----------------------------------------------------------------------------

def branch_sha(repository: str, branch: str) -> str:
    """Tip of a branch; empty when it does not exist."""
    out = gh("api", f"repos/{repository}/branches/{enc(branch)}", "--jq", ".commit.sha", check=False)
    return out.strip()


def ever_had(repository: str, default: str, path: str) -> bool:
    """True when a commit of the default branch ever touched the path."""
    return bool(json.loads(gh("api", f"repos/{repository}/commits?sha={enc(default)}&path={enc(path)}&per_page=1")))


def made_by_us(repository: str, default: str, branch: str) -> bool:
    """True when every commit the branch has ahead of the default branch carries our trailer."""
    compare = api(f"repos/{repository}/compare/{enc(default)}...{enc(branch)}")
    if compare["total_commits"] > len(compare["commits"]):
        return False  # the list is cut short, so the rest cannot be vouched for
    return all(TRAILER in commit["commit"]["message"].splitlines() for commit in compare["commits"])


def write_tree(job: Job, repository: str, base_tree: str, changes: list[tuple[str, str, str | None]]) -> str:
    entries = []
    for path, mode, blob in changes:
        if blob is None:
            entries.append({"path": path, "mode": "100644", "type": "blob", "sha": None})
            continue
        content = base64.b64encode(git(job.cwd, "cat-file", "blob", blob)).decode()
        created = api(f"repos/{repository}/git/blobs", {"content": content, "encoding": "base64"})
        entries.append({"path": path, "mode": mode, "type": "blob", "sha": created["sha"]})
    return api(f"repos/{repository}/git/trees", {"base_tree": base_tree, "tree": entries})["sha"]


def commit_message(job: Job) -> str:
    return f"{job.title}\n\nSource: {job.server}/{job.repository}/commit/{job.sha}\n\n{TRAILER}"


def publish_branch(job: Job, repository: str, tip: str, tree: str, existing: str) -> None:
    if existing:
        head = api(f"repos/{repository}/git/commits/{existing}")
        if head["tree"]["sha"] == tree and [parent["sha"] for parent in head["parents"]] == [tip]:
            return
    commit = api(f"repos/{repository}/git/commits", {"message": commit_message(job), "tree": tree, "parents": [tip]})["sha"]
    if existing:
        api(f"repos/{repository}/git/refs/heads/{quote(job.branch, safe='/')}", {"sha": commit, "force": True}, method="PATCH")
    else:
        api(f"repos/{repository}/git/refs", {"ref": f"refs/heads/{job.branch}", "sha": commit})


def find_pull(repository: str, head: str, base: str) -> str:
    """The open PR of the branch, matched here: the API's own `head` filter can answer empty for a PR that is open."""
    out = gh("api", "--paginate", f"repos/{repository}/pulls?state=open&base={enc(base)}&per_page=100",
             "--jq", '.[] | [(.number | tostring), .head.ref, (.head.repo.full_name // "")] | @tsv')
    rows = (line.split("\t") for line in out.splitlines() if line)
    return next((number for number, ref, repo in rows if ref == head and repo == repository), "")


def pull_body(job: Job, changes: list[tuple[str, str, str | None]], current: dict[str, str]) -> str:
    files = "\n".join(
        f"- `{path}` ({'removido' if blob is None else 'atualizado' if path in current else 'novo'})" for path, _, blob in changes
    )
    origin = f"PR #{job.central_pr}: {job.server}/{job.repository}/pull/{job.central_pr}" if job.central_pr else f"commit {job.sha[:7]}: {job.server}/{job.repository}/commit/{job.sha}"
    return (
        f"Atualiza arquivos de CI a partir da cópia oficial mantida em `{job.repository}`.\n\n"
        f"Arquivos:\n{files}\n\n"
        f"Origem: {origin}\n\n"
        f"A cópia oficial vive em `{job.repository}`: edições feitas aqui se perdem ou viram divergência. "
        "Mudanças nesses arquivos devem ser feitas lá."
    )


def ensure_pull(job: Job, repository: str, default: str, body: str) -> str:
    number = find_pull(repository, job.branch, default)
    if number:
        # The branch may carry a newer change than the one the PR was opened for.
        api(f"repos/{repository}/pulls/{number}", {"title": job.title, "body": body}, method="PATCH")
        print(f"::notice title=ci-distribute::{repository}: reusing PR #{number}")
    else:
        number = str(api(f"repos/{repository}/pulls", {"title": job.title, "head": job.branch, "base": default, "body": body, "draft": False})["number"])
        print(f"::notice title=ci-distribute::{repository}: opened PR #{number}")
    if job.labels:
        gh("api", f"repos/{repository}/issues/{number}/labels", body={"labels": job.labels})
    return number


def check_labels(repository: str, labels: list[str]) -> None:
    existing = {name.casefold() for name in gh("api", "--paginate", f"repos/{repository}/labels?per_page=100", "--jq", ".[].name").split("\n")}
    missing = [label for label in labels if label.casefold() not in existing]
    if missing:
        raise RepoFailure(f"label not found: {', '.join(missing)}")


def distribute(job: Job, name: str, desired: dict[str, tuple[str, str]], versions: dict[str, set[str]], result: Result) -> None:
    repository = f"{job.owner}/{name}"
    result.default = api(f"repos/{repository}")["default_branch"]
    tip = branch_sha(repository, result.default)
    if not tip:
        raise RepoFailure(f"cannot read the tip of `{result.default}`")
    commit = api(f"repos/{repository}/git/commits/{tip}")
    tree = api(f"repos/{repository}/git/trees/{commit['tree']['sha']}?recursive=1")
    if tree.get("truncated"):
        raise RepoFailure("the file tree is too large to read through the API")
    current = {entry["path"]: entry["sha"] for entry in tree["tree"] if entry["type"] == "blob"}

    changes, result.drift = plan(desired, versions, current, job.allowed, lambda path: ever_had(repository, result.default, path))
    if not changes:
        if find_pull(repository, job.branch, result.default):
            print(f"::notice title=ci-distribute::{repository}: nothing to change, but an open PR of `{job.branch}` is left as it is")
        return
    if job.labels:
        check_labels(repository, job.labels)
    existing = branch_sha(repository, job.branch)
    if existing and not made_by_us(repository, result.default, job.branch):
        result.blocked = True
        return
    new_tree = write_tree(job, repository, commit["tree"]["sha"], changes)
    publish_branch(job, repository, tip, new_tree, existing)
    result.number = ensure_pull(job, repository, result.default, pull_body(job, changes, current))
    result.state = "open"


# ---- waiting and reporting ------------------------------------------------------------------------

def pull_state(repository: str, number: str) -> str:
    """open, closed or merged; an unreadable answer counts as still open."""
    out = gh("api", f"repos/{repository}/pulls/{number}", "--jq", 'if .merged then "merged" else .state end', check=False).strip()
    return out or "open"


def wait(results: list[Result], minutes: int) -> None:
    deadline = time.monotonic() + minutes * 60
    pending = [result for result in results if result.number]
    while pending:
        for result in pending:
            result.state = pull_state(result.repository, result.number)
        pending = [result for result in pending if result.state == "open"]
        if not pending or time.monotonic() >= deadline:
            return
        time.sleep(POLL_SECONDS)


def rows(job: Job, results: list[Result], waited: bool) -> list[tuple[str, str, str, bool]]:
    """(repository, what happened, link, needs attention) in Portuguese, for the comment and the summary."""
    out = []
    for result in results:
        repo_url = f"{job.server}/{result.repository}"
        if result.error:
            out.append((result.repository, f"Falhou: {result.error}", repo_url, True))
        if result.blocked:
            out.append((result.repository, f"A branch `{job.branch}` tem commits que não são desta automação; nada foi alterado", f"{repo_url}/tree/{enc(job.branch)}", True))
        if result.drift:
            paths = ", ".join(f"`{path}`" for path in result.drift)
            out.append((result.repository, f"Divergência (alterado direto no repositório, não foi sobrescrito): {paths}", repo_url, True))
        if result.number:
            link = f"{repo_url}/pull/{result.number}"
            if result.state == "merged":
                out.append((result.repository, "PR integrado", link, False))
            elif result.state == "closed":
                out.append((result.repository, "PR fechado sem merge", link, True))
            else:
                out.append((result.repository, "PR não integrado no tempo de espera" if waited else "PR aberto", link, waited))
        elif not (result.error or result.blocked or result.drift):
            out.append((result.repository, "Já está em dia", repo_url, False))
    return out


def cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def table(lines: list[tuple[str, str, str, bool]]) -> str:
    body = "\n".join(f"| {cell(repo)} | {cell(what)} | {link} |" for repo, what, link, _ in lines)
    return f"| Repositório | O que aconteceu | Link |\n|---|---|---|\n{body}"


def central_pull(repository: str, sha: str) -> str:
    out = gh("api", f"repos/{repository}/commits/{sha}/pulls", "--jq", ".[] | select(.merged_at != null) | .number", check=False)
    return out.split()[0] if out.split() else ""


def comment(job: Job, problems: list[tuple[str, str, str, bool]]) -> None:
    marker = f"<!-- ci-distribute:{job.sha} -->"
    mention = f"@{job.notify.lstrip('@')} " if job.notify else ""
    text = f"{marker}\n{mention}A distribuição dos arquivos de CI deste commit (`{job.sha[:7]}`) deixou pendências:\n\n{table(problems)}"
    path = f"repos/{job.repository}/issues/{job.central_pr}/comments"
    found = gh("api", "--paginate", f"{path}?per_page=100", "--jq", f'.[] | select(.body | contains("{marker}")) | .id').split()
    if found:
        gh("api", "--method", "PATCH", f"repos/{job.repository}/issues/comments/{found[0]}", body={"body": text})
    else:
        gh("api", path, body={"body": text})


def main() -> None:
    env = os.environ
    source_dir = env["SOURCE_DIR"].strip().strip("/")
    wait_minutes = env.get("WAIT_MINUTES", "30").strip()
    if not wait_minutes.isdigit():
        raise stop(f"wait-minutes must be a number of minutes, got `{wait_minutes}`")
    job = Job(
        cwd=env.get("GITHUB_WORKSPACE", "."), repository=env["REPOSITORY"], sha=env["SHA"], owner=env["OWNER"],
        branch=env["BRANCH"], title=env["PR_TITLE"], labels=split(env.get("LABELS", "")), allowed=split(env["ALLOWED_PATHS"]),
        notify=env.get("NOTIFY", "").strip(), server=env.get("GITHUB_SERVER_URL", "https://github.com"),
    )
    if git(job.cwd, "rev-parse", "--is-shallow-repository").strip() == b"true":
        raise stop("the central repository is a shallow clone; check it out with `fetch-depth: 0`, drift detection reads the whole history")
    files = desired_files(job, source_dir)
    validate(files, job.allowed)
    versions = history(job, source_dir)
    job.central_pr = central_pull(job.repository, job.sha)

    results = []
    for name in sorted(files):
        result = Result(f"{job.owner}/{name}")
        try:
            distribute(job, name, files[name], versions.get(name, {}), result)
        except (subprocess.CalledProcessError, RepoFailure) as error:
            detail = (getattr(error, "stderr", "") or str(error)).strip()
            result.error = detail.splitlines()[0] if detail else "unknown error"
        results.append(result)

    waited = int(wait_minutes) > 0
    if waited:
        wait(results, int(wait_minutes))
    write_output("pull-requests", json.dumps([
        {"repository": r.repository, "number": int(r.number), "url": f"{job.server}/{r.repository}/pull/{r.number}", "state": r.state}
        for r in results if r.number
    ]))

    lines = rows(job, results, waited)
    problems = [line for line in lines if line[3]]
    summary = env.get("GITHUB_STEP_SUMMARY")
    if summary and lines:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(f"## ci-distribute\n\n{table(lines)}\n")
    if not problems:
        return
    for repo, what, _, _ in problems:
        print(f"::warning title=ci-distribute::{repo}: {what}")
    if job.central_pr:
        try:
            comment(job, problems)
        except subprocess.CalledProcessError:
            print("::warning title=ci-distribute::could not write the report comment on the central pull request")
    else:
        print(f"::warning title=ci-distribute::no merged pull request is associated with {job.sha[:7]}, report comment skipped")
    raise stop(f"{len(problems)} item(s) need attention, see the run summary")


if __name__ == "__main__":
    main()
