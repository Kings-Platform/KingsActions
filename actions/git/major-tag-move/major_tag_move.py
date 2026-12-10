import subprocess
import sys


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(["git", *args], capture_output=True, text=True)
    if check and result.returncode != 0:
        # Output is captured, so without this the job log shows only the exit status.
        print(f"::error title=git {args[0]}::{result.stderr.strip() or result.stdout.strip()}")
        raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
    return result


def main() -> None:
    version = sys.argv[1].lstrip("v")
    tag = f"v{version.split('.')[0]}"

    git("config", "user.name", "github-actions[bot]")
    git("config", "user.email", "github-actions[bot]@users.noreply.github.com")

    # A single forced push swaps the ref atomically; delete + recreate would leave a window
    # where consumers pinned to the major tag break.
    git("tag", "-fa", tag, "-m", f"{tag} - {version}")
    git("push", "-f", "origin", tag)
    print(f"Tag '{tag}' now points to version {version}.")


if __name__ == "__main__":
    main()
