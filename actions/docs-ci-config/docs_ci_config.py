import os
import shlex
import sys
from pathlib import Path

# Files markdownlint-cli2 discovers on its own; any of them in the caller's repo replaces the default
# (the `config` input would be only a base that these merge over, keeping the default's disabled rules).
CALLER_CONFIGS = (
    ".markdownlint-cli2.jsonc",
    ".markdownlint-cli2.yaml",
    ".markdownlint-cli2.cjs",
    ".markdownlint-cli2.mjs",
    ".markdownlint.jsonc",
    ".markdownlint.json",
    ".markdownlint.yaml",
    ".markdownlint.yml",
    ".markdownlint.cjs",
    ".markdownlint.mjs",
)


def lines_of(raw: str) -> list[str]:
    return [item.strip() for item in raw.splitlines() if item.strip()]


def glob_to_regex(glob: str) -> str:
    """lychee takes `--exclude-path` as a regex: `**` crosses folders, `*` and `?` stay in one."""
    parts = []
    i = 0
    while i < len(glob):
        if glob.startswith("**", i):
            parts.append(".*")
            i += 2
        elif glob[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif glob[i] == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(_escape(glob[i]))
            i += 1
    end = "" if glob.endswith("*") else "(/|$)"
    return "(^|/)" + "".join(parts) + end


def _escape(char: str) -> str:
    return "\\" + char if char in ".+()[]{}|^$\\" else char


def lychee_args(paths: list[str], exclude: list[str]) -> str:
    args = ["--offline", "--include-fragments", "--no-progress"]
    for glob in exclude:
        args += ["--exclude-path", glob_to_regex(glob)]
    return " ".join(shlex.quote(a) for a in [*args, *paths])


def markdownlint_globs(paths: list[str], exclude: list[str]) -> str:
    return "\n".join([*paths, *(f"!{glob}" for glob in exclude)])


def markdownlint_config(workspace: Path, default: str) -> str:
    """Empty when the caller has a config of its own, so markdownlint-cli2 finds it by itself."""
    if any((workspace / name).is_file() for name in CALLER_CONFIGS):
        return ""
    return default


def write_output(name: str, value: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"{name}<<EOF_{name}\n{value}\nEOF_{name}\n")


def main() -> int:
    paths = lines_of(os.environ.get("INPUTS_PATHS", "")) or ["**/*.md"]
    exclude = lines_of(os.environ.get("INPUTS_EXCLUDE", ""))
    workspace = Path(os.environ.get("GITHUB_WORKSPACE") or ".")
    config = markdownlint_config(workspace, os.environ["DEFAULT_MARKDOWNLINT_CONFIG"])
    print(f"markdownlint config: {config or 'the caller repo own'}")
    write_output("lychee-args", lychee_args(paths, exclude))
    write_output("globs", markdownlint_globs(paths, exclude))
    write_output("markdownlint-config", config)
    return 0


if __name__ == "__main__":
    sys.exit(main())
