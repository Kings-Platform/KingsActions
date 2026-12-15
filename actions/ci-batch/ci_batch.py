import json
import os
import re
import subprocess

METHODS = ("squash", "merge", "rebase")
RELEASE_TYPE = re.compile(r"\[(major|minor|patch)\]", re.IGNORECASE)


def gh(*args: str, check: bool = True) -> str:
    result = subprocess.run(["gh", *args], capture_output=True, text=True)
    if check and result.returncode != 0:
        # Output is captured, so without this the job log shows only the exit status.
        print(f"::error title=gh {args[0]}::{(result.stderr or result.stdout).strip()}")
        raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
    return result.stdout


def split(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def changed_paths(repository: str, number: str) -> list[str]:
    """Every path the PR touches, paginated; a rename lists the old path too, since it leaves that folder."""
    jq = ".[] | .filename, (.previous_filename // empty)"
    out = gh("api", "--paginate", f"repos/{repository}/pulls/{number}/files?per_page=100", "--jq", jq)
    return out.split()


def reasons(pull: dict, paths: list[str], allowed: list[str], prefixes: list[str]) -> list[str]:
    """Why the PR is not a CI-only change; empty when it is."""
    found = []
    author = pull["user"]["login"]
    if author not in allowed:
        found.append(f"o autor `{author}` não está entre os permitidos ({', '.join(f'`{a}`' for a in allowed)})")
    outside = sorted(path for path in paths if not path.startswith(tuple(prefixes)))
    if outside:
        shown = ", ".join(f"`{path}`" for path in outside[:5]) + (" e outros" if len(outside) > 5 else "")
        found.append(f"há arquivos fora de {', '.join(f'`{p}`' for p in prefixes)}: {shown}")
    if RELEASE_TYPE.search(pull["title"]):
        found.append("o título pede release (`[MAJOR]`, `[MINOR]` ou `[PATCH]`)")
    return found


def refuse(repository: str, number: str, label: str, why: list[str]) -> None:
    gh("pr", "merge", number, "--disable-auto", "-R", repository, check=False)
    gh("api", "-X", "DELETE", f"repos/{repository}/issues/{number}/labels/{label}", check=False)
    lines = "\n".join(f"- {item}" for item in why)
    body = f"Auto-merge desligado e o label `{label}` removido: este PR não é só de CI.\n\n{lines}"
    gh("pr", "comment", number, "-R", repository, "--body", body)
    print(f"::notice title=ci-batch::label removed: {'; '.join(why)}")


def main() -> None:
    repository, number, label = os.environ["REPOSITORY"], os.environ["PR_NUMBER"], os.environ["LABEL"]
    method = os.environ["MERGE_METHOD"]
    if method not in METHODS:
        raise SystemExit(f"::error title=ci-batch::merge-method must be one of {', '.join(METHODS)}, got '{method}'")
    allowed = split(os.environ["ALLOWED_AUTHORS"])

    pull = json.loads(gh("api", f"repos/{repository}/pulls/{number}"))
    if label not in [item["name"] for item in pull["labels"]]:
        print(f"::notice title=ci-batch::PR #{number} has no '{label}' label, nothing to do")
        return
    if pull["draft"]:
        print(f"::notice title=ci-batch::PR #{number} is a draft, auto-merge waits for it to be ready")
        return

    why = reasons(pull, changed_paths(repository, number), allowed, split(os.environ["ALLOWED_PATHS"]))
    if why:
        refuse(repository, number, label, why)
        return
    gh("pr", "merge", number, "--auto", f"--{method}", "-R", repository)
    print(f"::notice title=ci-batch::auto-merge ({method}) enabled on PR #{number}")


if __name__ == "__main__":
    main()
