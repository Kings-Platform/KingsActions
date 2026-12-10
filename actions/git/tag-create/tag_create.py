import os
import subprocess


def gh(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(["gh", *args], capture_output=True, text=True)
    if check and result.returncode != 0:
        # Output is captured, so without this the job log shows only the exit status.
        print(f"::error title=gh {args[0]}::{result.stderr.strip() or result.stdout.strip()}")
        raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
    return result


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=check)


def main() -> None:
    tag = os.environ["TAG_NAME"]
    message = os.environ.get("TAG_MESSAGE") or f"Tag {tag}"
    repo = os.environ["GITHUB_REPOSITORY"]

    # An annotated tag needs an identity (the tagger).
    git("config", "user.name", "github-actions[bot]")
    git("config", "user.email", "github-actions[bot]@users.noreply.github.com")

    # Deleting first "moves" the tag to the current commit instead of failing on a duplicate.
    gh("api", "--method", "DELETE", f"repos/{repo}/git/refs/tags/{tag}", check=False)

    git("tag", "-a", tag, "-m", message)
    git("push", "origin", tag)
    print(f"Tag '{tag}' created/updated, pointing at the current commit.")


if __name__ == "__main__":
    main()
