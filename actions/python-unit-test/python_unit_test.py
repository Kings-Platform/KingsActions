import importlib.util
import os
import re
import shlex
import subprocess
import sys
import tempfile
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path


def fail(message: str) -> None:
    print(f"::error title=python-unit-test::{message}", file=sys.stderr)
    sys.exit(1)


def pip(*args: str) -> None:
    command = [sys.executable, "-m", "pip", "install", *args]
    if subprocess.run(command).returncode != 0:
        fail(f"pip install failed: {' '.join(args)}")


def has_pytest_config(root: Path) -> bool:
    if (root / "pytest.ini").is_file():
        return True
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        tool = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("tool", {})
        if "pytest" in tool:
            return True
    for name, marker in (("tox.ini", "[pytest]"), ("setup.cfg", "[tool:pytest]")):
        path = root / name
        if path.is_file() and marker in path.read_text(encoding="utf-8"):
            return True
    return False


def resolve_runner(requested: str, root: Path) -> str:
    if requested in ("pytest", "unittest"):
        return requested
    if requested != "auto":
        fail(f"runner must be auto, pytest or unittest (got '{requested}')")
    if importlib.util.find_spec("pytest") or has_pytest_config(root):
        return "pytest"
    return "unittest"


def run_pytest(tests_dir: str, extra: str, report: Path) -> tuple[int, dict[str, int]]:
    if not importlib.util.find_spec("pytest"):
        pip("pytest")
    command = [sys.executable, "-m", "pytest", tests_dir, f"--junitxml={report}", *shlex.split(extra)]
    code = subprocess.run(command).returncode
    return code, parse_junit(report)


def parse_junit(report: Path) -> dict[str, int]:
    counts = {"total": 0, "failed": 0, "skipped": 0}
    if not report.is_file():
        return counts
    root = ET.parse(report).getroot()
    for suite in [root] if root.tag == "testsuite" else root.iter("testsuite"):
        counts["total"] += int(suite.get("tests", 0))
        counts["failed"] += int(suite.get("failures", 0)) + int(suite.get("errors", 0))
        counts["skipped"] += int(suite.get("skipped", 0))
    return counts


def run_unittest(tests_dir: str, pattern: str) -> tuple[int, dict[str, int]]:
    command = [sys.executable, "-m", "unittest", "discover", "-s", tests_dir, "-p", pattern]
    result = subprocess.run(command, stderr=subprocess.PIPE, text=True)
    print(result.stderr, end="", file=sys.stderr)
    return result.returncode, parse_unittest(result.stderr)


def parse_unittest(stderr: str) -> dict[str, int]:
    ran = re.search(r"^Ran (\d+) tests?", stderr, re.MULTILINE)
    counts = {"total": int(ran.group(1)) if ran else 0, "failed": 0, "skipped": 0}
    # `OK (skipped=1)` or `FAILED (failures=2, errors=1, skipped=3)`
    for key, number in re.findall(r"(failures|errors|skipped)=(\d+)", stderr):
        counts["skipped" if key == "skipped" else "failed"] += int(number)
    return counts


def summary(runner: str, counts: dict[str, int]) -> str:
    passed = counts["total"] - counts["failed"] - counts["skipped"]
    return (
        f"### Python tests ({runner})\n\n| Passed | Failed | Skipped |\n|---|---|---|\n"
        f"| {passed} | {counts['failed']} | {counts['skipped']} |\n"
    )


def append(path: str | None, text: str) -> None:
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)


def main(env: dict[str, str]) -> int:
    os.chdir(env.get("WORKING_DIRECTORY") or ".")
    if env.get("REQUIREMENTS"):
        pip("-r", env["REQUIREMENTS"])
    if env.get("INSTALL"):
        pip(*shlex.split(env["INSTALL"]))
    if env.get("QT") == "true":
        # Qt needs a platform plugin; offscreen renders without a display.
        os.environ["QT_QPA_PLATFORM"] = "offscreen"

    tests_dir = env.get("TESTS_DIR") or "tests"
    if not Path(tests_dir).is_dir():
        fail(f"tests folder {tests_dir} not found")
    runner = resolve_runner(env.get("RUNNER") or "auto", Path("."))
    print(f"Runner: {runner}")

    if runner == "pytest":
        with tempfile.TemporaryDirectory() as temp:
            code, counts = run_pytest(tests_dir, env.get("PYTEST_ARGS", ""), Path(temp) / "junit.xml")
    else:
        code, counts = run_unittest(tests_dir, env.get("PATTERN") or "test*.py")

    append(env.get("GITHUB_STEP_SUMMARY"), summary(runner, counts))
    append(env.get("GITHUB_OUTPUT"), f"runner={runner}\nfailed={counts['failed']}\n")
    return code


if __name__ == "__main__":
    sys.exit(main(dict(os.environ)))
