import os
import subprocess


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(["git", *args], capture_output=True, text=True)
    if check and result.returncode != 0:
        # Output is captured, so without this the job log shows only the exit status.
        print(f"::error title=git {args[0]}::{result.stderr.strip() or result.stdout.strip()}")
        raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
    return result


def main() -> None:
    tag = os.environ["TAG_NAME"]
    message = os.environ.get("TAG_MESSAGE") or f"Tag {tag}"

    # An annotated tag needs an identity (the tagger).
    git("config", "user.name", "github-actions[bot]")
    git("config", "user.email", "github-actions[bot]@users.noreply.github.com")

    # Forcing both the local tag and the push moves an existing tag in one step; deleting it first
    # would leave a window where the tag does not exist.
    git("tag", "-fa", tag, "-m", message)
    git("push", "-f", "origin", tag)
    print(f"Tag '{tag}' created/updated, pointing at the current commit.")


if __name__ == "__main__":
    main()
