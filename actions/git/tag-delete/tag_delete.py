import os
import subprocess
import sys


def gh(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(["gh", *args], capture_output=True, text=True)
    if check and result.returncode != 0:
        # Output is captured, so without this the job log shows only the exit status.
        print(f"::error title=gh {args[0]}::{result.stderr.strip() or result.stdout.strip()}")
        raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
    return result


def test_tag_name(version: str, pattern: str) -> str:
    major, minor, patch = (version.split(".") + ["0", "0"])[:3]
    return pattern.format(major=major, minor=minor, patch=patch)


def main() -> None:
    version = sys.argv[1]
    pattern = os.environ.get("TEST_TAG_PATTERN", "")
    if not pattern:
        print("No test tag pattern set, nothing to remove.")
        return

    test_tag = test_tag_name(version, pattern)
    repo = os.environ["GITHUB_REPOSITORY"]

    result = gh("api", "--method", "DELETE", f"repos/{repo}/git/refs/tags/{test_tag}", check=False)
    if result.returncode == 0:
        print(f"Test tag '{test_tag}' removed.")
    else:
        print(f"No test tag '{test_tag}' found, nothing to remove.")


if __name__ == "__main__":
    main()
