import datetime
import os
import sys
from pathlib import Path

HEADER = "| Name | Version | Date | Release |"
DIVIDER = "|---|---|---|---|"
INTRO = (
    "# Releases\n\n"
    "Current release of each component. Full history: the repository's GitHub Releases.\n\n"
)


def fail(message: str) -> None:
    print(f"::error title=releases-file::{message}", file=sys.stderr)
    sys.exit(1)


def cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def row_name(line: str) -> str:
    return line.strip().strip("|").split("|")[0].strip()


def updated(text: str, name: str, row: str) -> str:
    """Returns `text` with the component's row replaced or added; the table is created if absent."""
    if HEADER not in text:
        text = (text.rstrip() + "\n\n" if text.strip() else INTRO) + HEADER + "\n" + DIVIDER + "\n"
    lines = text.splitlines()
    start = lines.index(HEADER) + 2
    end = start
    while end < len(lines) and lines[end].startswith("|"):
        end += 1
    rows = [line for line in lines[start:end] if row_name(line) != cell(name)] + [row]
    rows.sort(key=lambda line: row_name(line).lower())
    return "\n".join(lines[:start] + rows + lines[end:]) + "\n"


def main() -> None:
    name = os.environ.get("RELEASE_NAME", "").strip()
    version = os.environ.get("RELEASE_VERSION", "").strip()
    if not name or not version:
        fail("name and version are required")
    url = os.environ.get("RELEASE_URL", "").strip() or (
        f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/"
        f"{os.environ.get('GITHUB_REPOSITORY', '')}/releases/tag/{version}"
    )
    date = os.environ.get("RELEASE_DATE", "").strip() or datetime.datetime.now(datetime.UTC).date().isoformat()
    path = Path(os.environ.get("RELEASES_PATH", "") or "RELEASES.md")

    row = f"| {cell(name)} | {cell(version)} | {cell(date)} | [{cell(version)}]({url}) |"
    current = path.read_text(encoding="utf-8") if path.exists() else ""
    path.write_text(updated(current, name, row), encoding="utf-8")
    print(f"{path}: {name} -> {version}")


if __name__ == "__main__":
    main()
