import json
import os
import re
import sys

PASSING = "success"
ICONS = {"success": "✅", "failure": "❌", "cancelled": "🚫", "skipped": "⏭️"}


def parse_names(raw: str) -> set[str]:
    """Job ids from a comma- or newline-separated list."""
    return {name.strip() for name in re.split(r"[,\n]", raw) if name.strip()}


def evaluate(needs: dict, allow_skipped: set[str]) -> list[tuple[str, str, bool]]:
    """(job, result, ok) per needed job. Only `success` passes; `skipped` passes only when listed."""
    rows = []
    for job, data in needs.items():
        result = data.get("result", "")
        rows.append((job, result, result == PASSING or (result == "skipped" and job in allow_skipped)))
    return rows


def render(rows: list[tuple[str, str, bool]]) -> str:
    lines = ["| Job | Result |", "|---|---|"]
    lines += [f"| `{job}` | {ICONS.get(result, '❔')} {result or 'unknown'} |" for job, result, _ in rows]
    return "\n".join(lines)


def main() -> None:
    try:
        needs = json.loads(os.environ.get("NEEDS") or "")
    except json.JSONDecodeError as error:
        print(f"::error title=jobs-result::`needs` is not valid JSON: {error}", file=sys.stderr)
        sys.exit(1)
    if not isinstance(needs, dict) or not needs:
        # A gate that checks nothing would pass by accident.
        print("::error title=jobs-result::no needed jobs to check; pass toJSON(needs) from a job that has `needs`.", file=sys.stderr)
        sys.exit(1)

    rows = evaluate(needs, parse_names(os.environ.get("ALLOW_SKIPPED", "")))
    table = render(rows)
    print(table)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(table + "\n")

    failed = [f"{job} ({result or 'unknown'})" for job, result, ok in rows if not ok]
    if failed:
        print(f"::error title=jobs-result::not green: {', '.join(failed)}", file=sys.stderr)
        sys.exit(1)
    print("All needed jobs succeeded.")


if __name__ == "__main__":
    main()
