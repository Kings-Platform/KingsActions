import os
import re
import subprocess
import sys
from pathlib import Path


# "none" runs only the with-plugin arm, halving the agent runs; "with-without" adds the baseline arm.
ABLATIONS = ("none", "with-without")


def fail(message: str) -> None:
    print(f"::error title=plugin-eval::{message}", file=sys.stderr)
    sys.exit(1)


def command(env: dict) -> list[str]:
    try:
        cost = float(env.get("EVAL_MAX_COST") or "")
    except ValueError:
        cost = 0
    if cost <= 0:
        fail("max-cost-usd must be a positive number")
    out = Path(env.get("EVAL_OUTPUT_DIR") or "plugin-eval-report")
    # --keep-temp leaves each run's trace.jsonl in place so the usage step can count its tokens (the
    # runner is thrown away after the job anyway). --trust-plugin answers the first-run prompt a CI runner cannot; --no-publish keeps the report
    # in the artifact instead of an account page.
    args = [
        "claude", "plugin", "eval", env.get("EVAL_PLUGIN") or ".",
        "--trust-plugin", "--no-publish", "--keep-temp", "--max-cost-usd", str(env["EVAL_MAX_COST"]).strip(),
        "--output-dir", str(out), "--report", str(out / "report.html"), "--json", str(out / "result.json"),
    ]
    ablation = (env.get("EVAL_ABLATION") or "none").strip()
    if ablation not in ABLATIONS:
        fail(f"ablation must be one of: {', '.join(ABLATIONS)}")
    args += ["--ablation", ablation]
    runs = (env.get("EVAL_RUNS") or "1").strip()
    if not runs.isdigit() or int(runs) < 1:
        fail("runs must be a positive integer")
    args += ["--runs", runs]
    for flag, key in (("--model", "EVAL_MODEL"), ("--judge-model", "EVAL_JUDGE_MODEL")):
        if value := (env.get(key) or "").strip():
            args += [flag, value]
    if threshold := (env.get("EVAL_THRESHOLD") or "").strip():
        args += ["--threshold", threshold]
    if case := (env.get("EVAL_CASE") or "").strip():
        args += ["--case", case]
    for tag in (t.strip() for t in re.split(r"[\n,]", env.get("EVAL_TAG") or "")):
        if tag:
            args += ["--tag", tag]
    return args


def main() -> None:
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")):
        fail("set the anthropic-api-key or the claude-code-oauth-token secret")
    args = command(dict(os.environ))
    Path(os.environ.get("EVAL_OUTPUT_DIR") or "plugin-eval-report").mkdir(parents=True, exist_ok=True)
    print("Running: " + " ".join(args))
    sys.exit(subprocess.run(args).returncode)


if __name__ == "__main__":
    main()
