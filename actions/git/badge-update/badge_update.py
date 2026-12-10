import os
import re
import sys
from pathlib import Path


def update_readme(text: str, version: str, color: str, tag_prefix: str) -> tuple[str, int, int]:
    """Rewrites the version badge and the release tag link; returns the text and both counts."""
    # The color is matched loosely so the badge can change color between releases.
    badge_re = re.compile(r"(img\.shields\.io/badge/version-)[\d.]+-[A-Za-z0-9]+")
    link_re = re.compile(rf"(releases/tag/)(?:{re.escape(tag_prefix)})?[\d.]+")

    text, badges = badge_re.subn(rf"\g<1>{version}-{color}", text)
    text, links = link_re.subn(rf"\g<1>{tag_prefix}{version}", text)
    return text, badges, links


def main() -> None:
    version = sys.argv[1]
    color = os.environ.get("BADGE_COLOR") or "orange"
    tag_prefix = os.environ.get("BADGE_TAG_PREFIX", "")
    readme = Path("README.md")

    if not readme.is_file():
        print("README.md not found, nothing to update.")
        return

    text = readme.read_text(encoding="utf-8")
    new_text, badges, links = update_readme(text, version, color, tag_prefix)

    if badges == 0 and links == 0:
        print("::warning title=badge-update::Version badge not found in README.md, nothing to update.")
        return

    readme.write_text(new_text, encoding="utf-8")
    print(f"README.md updated to version {version} ({badges} badge, {links} tag link).")


if __name__ == "__main__":
    main()
