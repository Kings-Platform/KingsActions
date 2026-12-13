import json
import os
import sys
import urllib.error
import urllib.request


def fail(message: str) -> None:
    print(f"::error title=pages-check::{message}")
    sys.exit(1)


def pages_site(api: str, repository: str, token: str) -> dict | None:
    """The repository's Pages site, or None when Pages is not enabled."""
    request = urllib.request.Request(
        f"{api}/repos/{repository}/pages",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        fail(f"Reading the Pages settings of {repository} failed (HTTP {error.code}); the job needs `pages: write`")
    except (urllib.error.URLError, ValueError) as error:
        fail(f"Reading the Pages settings of {repository} failed: {error}")


def main() -> None:
    repository = os.environ["REPOSITORY"]
    api = os.environ.get("GITHUB_API_URL") or "https://api.github.com"
    settings_url = f"{os.environ.get('GITHUB_SERVER_URL') or 'https://github.com'}/{repository}/settings/pages"

    site = pages_site(api, repository, os.environ["TOKEN"])
    if site is None:
        fail(
            f"GitHub Pages is not enabled for {repository}, and this workflow never enables it. "
            f"An owner must open {settings_url} and set Build and deployment > Source to 'GitHub Actions'"
        )
    if site.get("build_type") != "workflow":
        fail(
            f"GitHub Pages of {repository} is published from a branch, not from a workflow. "
            f"An owner must open {settings_url} and set Build and deployment > Source to 'GitHub Actions'"
        )
    print(f"GitHub Pages is enabled for {repository} with the GitHub Actions source: {site.get('html_url', '')}")


if __name__ == "__main__":
    main()
