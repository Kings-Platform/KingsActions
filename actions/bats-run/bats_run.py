import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPOS = {
    "bats-core": "BATS_VERSION",
    "bats-support": "SUPPORT_VERSION",
    "bats-assert": "ASSERT_VERSION",
    "bats-file": "FILE_VERSION",
}
TAP_RE = re.compile(r"^(not ok|ok) \d+ (.*?)(?: # (skip|SKIP|todo|TODO)\b.*)?$")


def install(base: Path, env: dict[str, str]) -> Path:
    """Clones each library at its tag into `base`, which then serves as BATS_LIB_PATH."""
    for repo, key in REPOS.items():
        tag = env[key]
        subprocess.run(["git", "clone", "--quiet", "--depth", "1", "--branch", tag,
                        f"https://github.com/bats-core/{repo}.git", str(base / repo)], check=True)
        print(f"{repo} {tag}")
    return base / "bats-core" / "bin" / "bats"


def parse_tap(text: str) -> dict:
    result = {"passed": 0, "failed": 0, "skipped": 0, "failures": []}
    for line in text.splitlines():
        match = TAP_RE.match(line)
        if not match:
            continue
        status, name, directive = match.groups()
        if status == "not ok":
            result["failed"] += 1
            result["failures"].append(name)
        elif directive and directive.lower() == "skip":
            result["skipped"] += 1
        else:
            result["passed"] += 1
    return result


def summary(result: dict, tests_dir: str) -> str:
    icon = "❌" if result["failed"] else "✅"
    lines = [f"### {icon} bats: {tests_dir}", "", "| Passed | Failed | Skipped |", "|---|---|---|",
             f"| {result['passed']} | {result['failed']} | {result['skipped']} |"]
    if result["failures"]:
        lines += ["", "**Failing tests**", ""] + [f"- {name}" for name in result["failures"]]
    return "\n".join(lines) + "\n"


def append(env_file: str | None, text: str) -> None:
    if env_file:
        with open(env_file, "a", encoding="utf-8") as handle:
            handle.write(text)


def command(bats: Path, tests_dir: str, env: dict[str, str]) -> list[str]:
    args = [str(bats), "--recursive", "--formatter", "tap"]
    jobs = env.get("JOBS") or "1"
    if jobs != "1":
        if shutil.which("parallel"):
            args += ["--jobs", jobs]
        else:
            print("::warning::GNU parallel not found: running bats with one job")
    if env.get("FILTER"):
        args += ["--filter", env["FILTER"]]
    return args + [tests_dir]


def main(env: dict[str, str]) -> int:
    tests_dir = env.get("TESTS_DIR") or "tests"
    if not any(Path(tests_dir).rglob("*.bats")):
        print(f"::notice::no .bats file in {tests_dir}: skipped")
        return 0
    temp = Path(env.get("RUNNER_TEMP") or tempfile.mkdtemp())
    base = temp / "bats"
    shutil.rmtree(base, ignore_errors=True)
    bats = install(base, env)
    append(env.get("GITHUB_ENV"), f"BATS_LIB_PATH={base}\n")
    run = subprocess.run(command(bats, tests_dir, env), capture_output=True, text=True,
                         env={**os.environ, "BATS_LIB_PATH": str(base)})
    print(run.stdout, end="")
    print(run.stderr, end="", file=sys.stderr)
    # Outside the checkout by default, so the report never shows up as an untracked file.
    tap_file = env.get("TAP_FILE") or str(temp / "bats-report.tap")
    Path(tap_file).parent.mkdir(parents=True, exist_ok=True)
    Path(tap_file).write_text(run.stdout, encoding="utf-8")
    result = parse_tap(run.stdout)
    append(env.get("GITHUB_STEP_SUMMARY"), summary(result, tests_dir))
    append(env.get("GITHUB_OUTPUT"), f"passed={result['passed']}\nfailed={result['failed']}\ntap-file={tap_file}\n")
    for name in result["failures"]:
        print(f"::error::bats failed: {name}")
    return run.returncode


if __name__ == "__main__":
    sys.exit(main(dict(os.environ)))
