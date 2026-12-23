import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

from plugins import find_plugins

MODEL_ALIASES = {"haiku", "sonnet", "opus", "inherit", "fable"}
LINK_RE = re.compile(r"!?\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+[\"'][^)]*)?\)")
INLINE_CODE_RE = re.compile(r"`[^`]*`")
# A backslash ends the path too: inside JSON the closing quote is escaped (`\"`).
ROOT_VAR_RE = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}(/[^\s\"'`)\]}>;,|&\\]*)")
SKIPPED_DIRS = {".git", "node_modules", "__pycache__"}


class Report:
    def __init__(self, root: Path):
        self.root = root
        self.errors = 0

    def error(self, file: Path, line: int, message: str) -> None:
        self.errors += 1
        rel = os.path.relpath(file, self.root)
        print(f"::error file={rel},line={line}::{message}")


def parse_frontmatter(text: str) -> dict[str, tuple[str, int]] | None:
    """Top-level keys of a YAML frontmatter, as (value, line). Block scalars and lists are joined
    into one string: only presence and simple values are checked, so a full YAML parser is not needed."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    fields: dict[str, tuple[str, int]] = {}
    key = None
    for number, line in enumerate(lines[1:], start=2):
        if line.strip() == "---":
            return {k: (v.strip(), n) for k, (v, n) in fields.items()}
        match = re.match(r"([A-Za-z0-9_-]+):(.*)$", line)
        if match and not line[0].isspace():
            key = match.group(1)
            value = match.group(2).strip()
            if value in (">", "|", ">-", "|-", ">+", "|+"):
                value = ""
            fields[key] = (value.strip("\"'") if len(value) > 1 else value, number)
        elif key and line.strip():
            value, n = fields[key]
            fields[key] = (f"{value} {line.strip().lstrip('- ').strip()}", n)
    return None


def scalar_problem(value: str) -> str | None:
    """Why a YAML parser would reject or cut this one-line value, or None. Only what a description can hit."""
    if value[0] in "\"'":
        body = value[1:]
        closed = re.fullmatch(r"(?:[^\"\\]|\\.)*\"", body) if value[0] == '"' else re.fullmatch(r"(?:[^']|'')*'", body)
        return None if closed else "the quotes do not close at the end of the value"
    if value[0] in "[{":
        return None
    if value[0] in "@`%&*!":
        return f"it starts with '{value[0]}', reserved in YAML"
    if re.search(r":(\s|$)", value):
        return "it has a colon followed by a space"
    if re.search(r"\s#", value):
        return "everything after ' #' is read as a comment"
    return None


def check_yaml(report: Report, md: Path, text: str) -> None:
    """The frontmatter must be valid YAML: Claude Code tolerates a broken one, other tools do not."""
    lines = text.splitlines()
    key, start, value = None, 0, ""

    def close() -> None:
        if value and (problem := scalar_problem(value)):
            report.error(md, start, f"'{key}' is not valid YAML: {problem}. Put the whole value in quotes")

    for number, line in enumerate(lines[1:], start=2):
        match = re.match(r"([A-Za-z0-9_-]+):(?:\s+(.*))?$", line)
        if line.strip() == "---" or match:
            close()
            value = ""
        if line.strip() == "---":
            return
        if match:
            key, start, value = match[1], number, (match[2] or "").strip()
            # A block scalar takes any text, and a list or map on the next lines is not a scalar.
            if re.fullmatch(r"[|>][+-]?\d?[+-]?", value):
                value = ""
        elif value:
            value = f"{value} {line.strip()}".strip()


def check_skill(report: Report, skill_md: Path) -> None:
    text = skill_md.read_text(encoding="utf-8")
    meta = parse_frontmatter(text)
    if meta is None:
        report.error(skill_md, 1, "SKILL.md has no YAML frontmatter")
        return
    check_yaml(report, skill_md, text)
    folder = skill_md.parent.name
    name, line = meta.get("name", ("", 1))
    if name != folder:
        report.error(skill_md, line, f"skill name '{name}' must match its folder '{folder}'")
    if not meta.get("description", ("", 0))[0]:
        report.error(skill_md, 1, "skill has no description")


def check_agent(report: Report, agent_md: Path) -> None:
    text = agent_md.read_text(encoding="utf-8")
    meta = parse_frontmatter(text)
    if meta is None:
        report.error(agent_md, 1, "agent has no YAML frontmatter")
        return
    check_yaml(report, agent_md, text)
    name, line = meta.get("name", ("", 1))
    if name != agent_md.stem:
        report.error(agent_md, line, f"agent name '{name}' must match its file name '{agent_md.stem}'")
    if not meta.get("description", ("", 0))[0]:
        report.error(agent_md, 1, "agent has no description")
    tools, line = meta.get("tools", ("", 1))
    if not tools.strip("[] "):
        report.error(agent_md, line, "agent has no tools")
    if "model" in meta:
        model, line = meta["model"]
        if model not in MODEL_ALIASES and not model.startswith("claude-"):
            report.error(agent_md, line, f"agent model '{model}' must be one of {sorted(MODEL_ALIASES)} or a claude- model id")


def plugin_files(directory: Path):
    for path in sorted(directory.rglob("*")):
        if path.is_file() and not SKIPPED_DIRS.intersection(path.relative_to(directory).parts):
            yield path


def text_of(path: Path) -> str | None:
    data = path.read_bytes()
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def check_links(report: Report, md: Path, text: str) -> None:
    fence = None
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.lstrip()
        marker = stripped[:3]
        if marker in ("```", "~~~"):
            if fence is None:
                fence = marker
            elif marker == fence:
                fence = None
            continue
        if fence:
            continue
        for target in LINK_RE.findall(INLINE_CODE_RE.sub("", line)):
            if re.match(r"[a-z][a-z0-9+.-]*:", target, re.I) or target.startswith("#") or "${" in target:
                continue
            path = unquote(target.split("#", 1)[0].split("?", 1)[0])
            if path and not (md.parent / path).exists():
                report.error(md, number, f"broken link: {target}")


def check_root_paths(report: Report, plugin_dir: Path, file: Path, text: str) -> None:
    for number, line in enumerate(text.splitlines(), start=1):
        for rel in ROOT_VAR_RE.findall(line):
            rel = rel.rstrip(".:")
            # Globs and other variables cannot be resolved statically.
            if any(c in rel for c in "*?$<"):
                continue
            if not (plugin_dir / rel.lstrip("/")).exists():
                report.error(file, number, f"${{CLAUDE_PLUGIN_ROOT}}{rel} does not exist")


def tracked_files(directory: Path) -> list[Path]:
    result = subprocess.run(["git", "ls-files", "-z"], cwd=directory, capture_output=True)
    if result.returncode != 0:
        return list(plugin_files(directory))
    return [directory / name for name in result.stdout.decode("utf-8").split("\0") if name]


def check_private_names(report: Report, directory: Path, names: list[str]) -> None:
    patterns = [re.compile(re.escape(name), re.I) for name in names]
    for file in tracked_files(directory):
        if not file.is_file() or (text := text_of(file)) is None:
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            if any(p.search(line) for p in patterns):
                # The name itself never reaches the log: the point is to keep it out of public places.
                report.error(file, number, "private name found")


def parse_names(raw: str) -> list[str]:
    return [n.strip() for n in re.split(r"[\n,]", raw) if n.strip()]


def lint(root: Path, private_names: list[str]) -> int:
    report = Report(root)
    plugins = find_plugins(root)
    if not plugins:
        print(f"::error::no plugin found in {root} (no .claude-plugin/marketplace.json or plugin.json)")
        return 1
    for name, rel in plugins:
        directory = root / rel
        if not directory.is_dir():
            report.error(root / ".claude-plugin" / "marketplace.json", 1, f"plugin '{name}' source {rel} is not a directory")
            continue
        print(f"Checking plugin {name} ({rel})")
        for skill_md in sorted(directory.glob("skills/*/SKILL.md")):
            check_skill(report, skill_md)
        for agent_md in sorted(directory.glob("agents/*.md")):
            check_agent(report, agent_md)
        for file in plugin_files(directory):
            if (text := text_of(file)) is None:
                continue
            if file.suffix == ".md":
                check_links(report, file, text)
            check_root_paths(report, directory, file, text)
        if private_names:
            check_private_names(report, directory, private_names)
    print(f"{report.errors} error(s)")
    return 1 if report.errors else 0


def main() -> None:
    names = parse_names(os.environ.get("PRIVATE_NAMES", ""))
    for name in names:
        print(f"::add-mask::{name}")
    sys.exit(lint(Path(os.environ.get("PLUGIN_PATH") or "."), names))


if __name__ == "__main__":
    main()
