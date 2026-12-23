import json
import os
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

# Set by `enable` for the later steps of the job, so `check` only judges what was measured.
FLAG = "COVERAGE_GATE"
# One line of options for every pytest run of the job; --cov-append so a second run adds to the first.
PYTEST_OPTIONS = "--cov --cov-append --cov-report="
MAX_ANNOTATIONS = 10  # GitHub shows 10 per step; the summary lists them all


def fail(message: str) -> None:
    print(f"::error title=coverage-gate::{message}", file=sys.stderr)
    sys.exit(1)


def notice(message: str) -> None:
    print(f"::notice title=coverage-gate::{message}")


def append(path: str | None, text: str) -> None:
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text)


def pip_install(requirement: str) -> None:
    # Every requirement here is a version pinned by this action: the project's uv.lock must not limit it.
    env = {k: v for k, v in os.environ.items() if k != "PIP_CONSTRAINT"}
    if subprocess.run([sys.executable, "-m", "pip", "install", "-q", requirement], env=env).returncode != 0:
        fail(f"pip install {requirement} failed")


def configures_coverage(coveragerc: str | None, pyproject: str | None) -> bool:
    if coveragerc is not None:
        return True
    return pyproject is not None and "coverage" in tomllib.loads(pyproject).get("tool", {})


def read_local(name: str) -> str | None:
    path = Path(name)
    return path.read_text(encoding="utf-8") if path.is_file() else None


def read_base(base_ref: str, name: str) -> str | None:
    result = subprocess.run(["git", "show", f"origin/{base_ref}:{name}"], capture_output=True, text=True)
    return result.stdout if result.returncode == 0 else None


def base_configures_coverage(base_ref: str) -> bool:
    return bool(base_ref) and configures_coverage(read_base(base_ref, ".coveragerc"), read_base(base_ref, "pyproject.toml"))


def has_data() -> bool:
    """Whether the tests left coverage data; `--no-cov` or `-p no:cov` in the project's addopts leave none."""
    import coverage

    data = coverage.Coverage()
    data.load()
    return bool(data.get_data().measured_files())


def enable(env: dict[str, str]) -> int:
    if not configures_coverage(read_local(".coveragerc"), read_local("pyproject.toml")):
        if base_configures_coverage(env.get("BASE_REF", "")):
            fail(f"origin/{env['BASE_REF']} configures coverage and this branch no longer does: "
                 "removing it would switch the gate off")
        notice("no coverage configuration in the project: coverage is not measured")
        return 0
    pip_install(f"pytest-cov=={env['PYTEST_COV_VERSION']}")
    options = " ".join(filter(None, [env.get("PYTEST_ADDOPTS", ""), PYTEST_OPTIONS]))
    append(env.get("GITHUB_ENV"), f"PYTEST_ADDOPTS={options}\n{FLAG}=on\n")
    return 0


def line_ranges(lines: list[int]) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    for line in sorted(lines):
        if ranges and line == ranges[-1][1] + 1:
            ranges[-1] = (ranges[-1][0], line)
        else:
            ranges.append((line, line))
    return ranges


def omitted() -> list[str]:
    """What the project's coverage configuration leaves out, so a widened omit shows in the summary."""
    import coverage

    config = coverage.Coverage().config
    return [*(config.run_omit or []), *(config.report_omit or [])]


def measure(base_ref: str, version: str) -> tuple[float, dict]:
    """Total coverage of the data file, and diff-cover's report of the lines changed against the base.

    The limits are judged here, never by the project's `fail_under` or a `[tool.diff_cover]` table: coverage is
    never asked for `report --fail-under`, and diff-cover only reads a config file it is handed with
    --config-file, which this command never does."""
    pip_install(f"diff-cover=={version}")
    with tempfile.TemporaryDirectory() as folder:
        xml, total, diff = (str(Path(folder) / name) for name in ("coverage.xml", "total.json", "diff.json"))
        steps = [
            ["coverage", "xml", "-o", xml],
            ["coverage", "json", "-o", total],
            ["diff-cover", xml, f"--compare-branch=origin/{base_ref}", "--format", f"json:{diff}"],
        ]
        for command in steps:
            if subprocess.run(command).returncode != 0:
                fail(f"`{' '.join(command[:2])}` failed")
        return (json.loads(Path(total).read_text())["totals"]["percent_covered"],
                json.loads(Path(diff).read_text()))


def summary(total: float, min_total: float, diff: dict, min_new: float, left_out: list[str]) -> tuple[str, bool]:
    lines = diff["total_num_lines"]
    new = 100.0 if not lines else 100.0 * (lines - diff["total_num_violations"]) / lines
    new_ok, total_ok = new >= min_new, total >= min_total
    word = {True: "passed", False: "FAILED"}
    new_text = f"{new:.0f}% of {lines} lines" if lines else "no changed line is measured"
    out = [
        "## Test coverage", "",
        "| | Result | Minimum | |", "|---|---|---|---|",
        f"| New code | {new_text} | {min_new:g}% | {word[new_ok]} |",
        f"| Total | {total:.1f}% | {min_total:g}% | {word[total_ok]} |", "",
    ]
    if left_out:
        out += ["Left out of the measurement by the project: " + ", ".join(f"`{item}`" for item in left_out), ""]
    missing = {path: stats["violation_lines"] for path, stats in sorted(diff["src_stats"].items())
               if stats["violation_lines"]}
    if missing:
        out += ["### New lines without tests", "", "| File | Lines |", "|---|---|"]
        out += [f"| `{path}` | {', '.join(f'{a}-{b}' if a != b else str(a) for a, b in line_ranges(lines))} |"
                for path, lines in missing.items()]
        out.append("")
    return "\n".join(out), new_ok and total_ok


def annotate(diff: dict) -> None:
    shown = 0
    for path, stats in sorted(diff["src_stats"].items()):
        for first, last in line_ranges(stats["violation_lines"]):
            if shown == MAX_ANNOTATIONS:
                return
            shown += 1
            where = f"Lines {first}-{last} are" if first != last else f"Line {first} is"
            print(f"::error file={path},line={first},endLine={last},title=No test covers these lines::"
                  f"{where} new or changed and no test runs {'them' if first != last else 'it'}")


def check(env: dict[str, str]) -> int:
    base_ref = env.get("BASE_REF", "")
    if env.get(FLAG) != "on":
        notice("coverage was not measured: gate skipped")
        return 0
    if not base_ref:
        notice("not a pull request: gate skipped")
        return 0
    if not has_data():
        fail("the tests left no coverage data (is --no-cov or -p no:cov in addopts?): the gate cannot judge")
    total, diff = measure(base_ref, env["DIFF_COVER_VERSION"])
    text, passed = summary(total, float(env["MIN_TOTAL"]), diff, float(env["MIN_NEW_CODE"]), omitted())
    append(env.get("GITHUB_STEP_SUMMARY"), text)
    print(text)
    if not passed:
        annotate(diff)
        fail("test coverage is below the limit; the job summary has both numbers and the lines")
    return 0


def main(env: dict[str, str]) -> int:
    os.chdir(env.get("WORKING_DIRECTORY") or ".")
    part = env.get("PART", "")
    if part == "enable":
        return enable(env)
    if part == "check":
        return check(env)
    fail(f"part must be enable or check, got '{part}'")
    return 1


if __name__ == "__main__":
    sys.exit(main(dict(os.environ)))
