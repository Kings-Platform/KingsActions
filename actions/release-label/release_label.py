import json
import os
import sys

BUMPS = {"release:major": "major", "release:minor": "minor", "release:patch": "patch"}
SKIP_LABEL = "no-release"


def main() -> None:
    labels = json.loads(os.environ.get("LABELS") or "[]")

    found = [label for label in labels if label in BUMPS]
    if len(found) > 1:
        print(
            f"::error title=release-label::Use only one release label (found: {', '.join(found)}).",
            file=sys.stderr,
        )
        sys.exit(1)

    bump = BUMPS[found[0]] if found else "patch"
    skip = SKIP_LABEL in labels
    print(f"Labels: {labels} -> bump: {bump}, skip: {skip}")

    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"bump={bump}\n")
            f.write(f"skip={'true' if skip else 'false'}\n")


if __name__ == "__main__":
    main()
