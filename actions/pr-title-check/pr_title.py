import os
import re
import sys

TYPES = ("major", "minor", "patch", "none")
DEFAULT_PATTERN = r"^(\[[A-Z]+-\d+\]\s*)?(?P<type>major|minor|patch|none):\s+\S"
EXAMPLE = "[KTK-1] minor: add the thing"


def release_type(title: str, pattern: str = DEFAULT_PATTERN) -> str | None:
    """The release type in the first line of `title`, or None when it does not match."""
    compiled = re.compile(pattern or DEFAULT_PATTERN, re.IGNORECASE)
    if "type" not in compiled.groupindex:
        raise ValueError("the pattern needs a named group 'type'")
    lines = title.strip().splitlines()
    match = compiled.match(lines[0].strip()) if lines else None
    if not match:
        return None
    found = (match.group("type") or "").lower()
    return found if found in TYPES else None


def main() -> None:
    title = os.environ.get("TITLE", "")
    required = os.environ.get("REQUIRED", "true").lower() != "false"
    try:
        found = release_type(title, os.environ.get("PATTERN", ""))
    except (re.error, ValueError) as error:
        print(f"::error title=pr-title-check::invalid pattern: {error}", file=sys.stderr)
        sys.exit(1)

    if found is None:
        first_line = title.strip().splitlines()[0] if title.strip() else ""
        if required:
            print(
                f"::error title=pr-title-check::'{first_line}' has no release type. "
                f"Start the title with major, minor, patch or none, e.g. '{EXAMPLE}'.",
                file=sys.stderr,
            )
            sys.exit(1)
        print(f"::notice title=pr-title-check::no release type in '{first_line}'; nothing to release.")
    else:
        print(f"Release type: {found}")

    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"type={found or ''}\n")


if __name__ == "__main__":
    main()
