import os
import subprocess
import sys
import urllib.parse


def main() -> None:
    key = sys.argv[1]
    repo = os.environ["GITHUB_REPOSITORY"]

    result = subprocess.run(
        ["gh", "api", "--method", "DELETE", f"repos/{repo}/actions/caches?key={urllib.parse.quote(key, safe='')}"],
        capture_output=True,
        text=True,
    )
    if result.returncode == 0:
        print(f"Cache '{key}' deleted.")
    elif "HTTP 404" in result.stderr:
        print(f"No cache '{key}' found (or already removed), moving on.")
    else:
        # A missing `actions: write` or an API outage is not "nothing to clear": the build would go on with a stale cache.
        print(f"::error title=cache-clear::could not delete cache '{key}': {result.stderr.strip() or result.stdout.strip()}")
        sys.exit(1)


if __name__ == "__main__":
    main()
