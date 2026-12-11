import os
import re
import shutil
import subprocess
import sys
from fnmatch import fnmatch
from pathlib import Path

SHELL_EXTENSIONS = {".sh", ".bash"}
SHEBANG_RE = re.compile(r"^#!\s*\S*?(?:/env\s+)?\b(sh|bash|dash|ksh)\b")
# Constructs bash 3.2 (the /bin/bash of macOS) rejects or runs differently.
BASH32_RULES = [
    (r"\b(declare|typeset)\s+-[a-zA-Z]*A", "associative arrays (declare -A) need bash 4"),
    (r"\b(mapfile|readarray)\b", "mapfile/readarray need bash 4"),
    (r"\$\{[#!]?[A-Za-z_][A-Za-z0-9_]*(\[[^]]*\])?(,,?|\^\^?)", "case modification (${x,,} / ${x^^}) needs bash 4"),
    (r"\b(local|declare|typeset)\s+-[a-zA-Z]*n\b", "namerefs (local -n) need bash 4.3"),
    (r"&>>", "&>> needs bash 4"),
]
ECHO_E_RULE = (r"\becho\s+-[a-zA-Z]*e[a-zA-Z]*\s", "echo -e is not portable: use printf")
SHELLCHECK_RE = re.compile(r"^(.+?):(\d+):(\d+): (\w+): (.*)$")
BASH_ERROR_RE = re.compile(r"line (\d+): (.*)$")


class Report:
    def __init__(self):
        self.errors = 0

    def error(self, file: str, line: int, message: str) -> None:
        self.errors += 1
        print(f"::error file={file},line={line}::{message}")


def lines_of(raw: str) -> list[str]:
    return [item.strip() for item in raw.splitlines() if item.strip()]


def selected(rel: str, paths: list[str], exclude: list[str]) -> bool:
    parts = rel.split("/")
    if any(e in parts or fnmatch(rel, e) for e in exclude):
        return False
    for entry in paths:
        entry = entry.rstrip("/")
        if entry in ("", "."):
            return True
        if any(c in entry for c in "*?[") and fnmatch(rel, entry):
            return True
        if rel == entry or rel.startswith(entry + "/"):
            return True
    return False


def repo_files(root: Path) -> list[str]:
    """Tracked files, so build output and ignored files are left alone; every file outside git."""
    result = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True)
    if result.returncode == 0:
        return [n for n in result.stdout.decode("utf-8").split("\0") if n]
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def text_of(path: Path) -> str | None:
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def is_shell(rel: str, text: str) -> bool:
    suffix = Path(rel).suffix
    if suffix in SHELL_EXTENSIONS:
        return True
    return suffix == "" and bool(SHEBANG_RE.match(text.split("\n", 1)[0]))


def check_conflicts(report: Report, rel: str, text: str) -> None:
    # `=======` alone is also a Markdown heading underline, so it counts only inside a conflict.
    inside = False
    for number, line in enumerate(text.splitlines(), start=1):
        if line.startswith("<<<<<<<") and line[7:8] in ("", " "):
            inside = True
            report.error(rel, number, "merge conflict marker")
        elif line.startswith(">>>>>>>") and line[7:8] in ("", " "):
            inside = False
            report.error(rel, number, "merge conflict marker")
        elif inside and line == "=======":
            report.error(rel, number, "merge conflict marker")


def check_forbidden(report: Report, rel: str, text: str, rules: list[tuple[re.Pattern, str]]) -> None:
    for number, line in enumerate(text.splitlines(), start=1):
        if line.lstrip().startswith("#"):
            continue
        for pattern, message in rules:
            if pattern.search(line):
                report.error(rel, number, message)


def check_shebang(report: Report, rel: str, text: str, shebang: re.Pattern) -> None:
    if not shebang.search(text.split("\n", 1)[0]):
        report.error(rel, 1, f"shebang must match {shebang.pattern}")


def interpreters(shell: str) -> list[str]:
    found = [shell] if shutil.which(shell) else []
    # On macOS the runner's bash is a recent one; /bin/bash is the 3.2 the users actually run.
    system = "/bin/bash"
    if shell == "bash" and sys.platform == "darwin" and os.path.exists(system):
        current = shutil.which("bash")
        if not current or os.path.realpath(current) != os.path.realpath(system):
            found.append(system)
    return found


def check_syntax(report: Report, root: Path, files: list[str], shell: str) -> None:
    shells = interpreters(shell)
    if not shells:
        report.error(files[0], 1, f"{shell} not found for the syntax check")
        return
    for interpreter in shells:
        print(f"Syntax check with {interpreter}")
        for rel in files:
            result = subprocess.run([interpreter, "-n", rel], cwd=root, capture_output=True, text=True)
            if result.returncode == 0:
                continue
            for line in result.stderr.splitlines() or [f"exit {result.returncode}"]:
                match = BASH_ERROR_RE.search(line)
                number, message = (int(match.group(1)), match.group(2)) if match else (1, line)
                report.error(rel, number, f"{interpreter} -n: {message}")


def check_shellcheck(report: Report, root: Path, files: list[str], shell: str, severity: str) -> None:
    if not shutil.which("shellcheck"):
        report.error(files[0], 1, "shellcheck not found")
        return
    command = ["shellcheck", "-f", "gcc", "-S", severity, "-x"]
    if shell in ("sh", "bash", "dash", "ksh"):
        command.append(f"--shell={shell}")
    result = subprocess.run(command + files, cwd=root, capture_output=True, text=True)
    for line in result.stdout.splitlines():
        match = SHELLCHECK_RE.match(line)
        if match:
            report.error(match.group(1), int(match.group(2)), f"shellcheck {match.group(4)}: {match.group(5)}")
    if result.returncode not in (0, 1):
        report.error(files[0], 1, f"shellcheck failed: {result.stderr.strip()}")


def build_rules(forbidden: list[str], bash32: bool, echo_e: bool) -> list[tuple[re.Pattern, str]]:
    rules = [(pattern, f"forbidden pattern: {pattern}") for pattern in forbidden]
    if bash32:
        rules += BASH32_RULES
    if echo_e:
        rules.append(ECHO_E_RULE)
    return [(re.compile(pattern), message) for pattern, message in rules]


def lint(root: Path, env: dict[str, str]) -> int:
    report = Report()
    paths = lines_of(env.get("PATHS", ".")) or ["."]
    exclude = lines_of(env.get("EXCLUDE", ""))
    shell = env.get("SHELL_NAME") or "bash"
    rules = build_rules(lines_of(env.get("FORBIDDEN", "")), env.get("BASH32_PORTABLE") == "true",
                        env.get("FORBID_ECHO_E") == "true")
    shebang = re.compile(env["SHEBANG"]) if env.get("SHEBANG") else None
    conflicts = env.get("CONFLICT_MARKERS", "true") == "true"

    shell_files = []
    for rel in repo_files(root):
        if not selected(rel, paths, exclude) or (text := text_of(root / rel)) is None:
            continue
        if conflicts:
            check_conflicts(report, rel, text)
        if not is_shell(rel, text):
            continue
        shell_files.append(rel)
        check_forbidden(report, rel, text, rules)
        if shebang:
            check_shebang(report, rel, text, shebang)

    print(f"{len(shell_files)} shell file(s)")
    if shell_files and env.get("SYNTAX_CHECK", "true") == "true":
        check_syntax(report, root, shell_files, shell)
    if shell_files and env.get("SHELLCHECK_SEVERITY"):
        check_shellcheck(report, root, shell_files, shell, env["SHELLCHECK_SEVERITY"])
    print(f"{report.errors} error(s)")
    return 1 if report.errors else 0


if __name__ == "__main__":
    sys.exit(lint(Path(os.environ.get("ROOT") or "."), dict(os.environ)))
