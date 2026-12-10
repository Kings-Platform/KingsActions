import subprocess
import sys


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True)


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
