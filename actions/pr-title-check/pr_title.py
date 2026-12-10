import os
import re
import sys

BUMPS = ("major", "minor", "patch")
EXAMPLE = "[KTK-1][MINOR] Add the thing"


def default_pattern(none_keyword: str = "NONE") -> str:
    """`[CARD-1][TYPE] title`, the card bracket optional; the no-release keyword is configurable."""
    types = "|".join([*(bump.upper() for bump in BUMPS), re.escape(none_keyword)])
    return rf"^(\[[A-Z][A-Z0-9]*-\d+\])?\[(?P<type>{types})\]\s+\S"


def release_type(title: str, pattern: str = "", none_keyword: str = "NONE") -> str | None:
    """major, minor, patch or none for the first line of `title`; None when it does not match."""
    compiled = re.compile(pattern or default_pattern(none_keyword), re.IGNORECASE)
    if "type" not in compiled.groupindex:
        raise ValueError("the pattern needs a named group 'type'")
    lines = title.strip().splitlines()
    match = compiled.match(lines[0].strip()) if lines else None
    if not match:
        return None
    found = (match.group("type") or "").lower()
    if found == none_keyword.lower():
        return "none"
    return found if found in BUMPS else None


def main() -> None:
    title = os.environ.get("TITLE", "")
    required = os.environ.get("REQUIRED", "true").lower() != "false"
    try:
        found = release_type(title, os.environ.get("PATTERN", ""), os.environ.get("NONE_KEYWORD") or "NONE")
    except (re.error, ValueError) as error:
        print(f"::error title=pr-title-check::invalid pattern: {error}", file=sys.stderr)
        sys.exit(1)

    if found is None:
        first_line = title.strip().splitlines()[0] if title.strip() else ""
        if required:
            print(
                f"::error title=pr-title-check::'{first_line}' has no release type. "
                f"Start the title with the type in brackets (MAJOR, MINOR, PATCH or the no-release keyword), e.g. '{EXAMPLE}'.",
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
