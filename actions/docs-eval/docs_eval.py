import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

ANSWER_PROMPT = (
    "Responda só com base nos documentos desta pasta (use Glob, Grep e Read). "
    "Seja direto e cite o arquivo de onde tirou cada ponto.\n\nPergunta: {question}"
)
JUDGE_PROMPT = (
    "Você é um avaliador. Dada uma pergunta, uma resposta e a lista de pontos que a resposta deve afirmar, "
    "diga, para cada ponto, se a resposta o afirma corretamente. Paráfrase vale; contradição ou ausência "
    "reprova o ponto. Responda APENAS com JSON, sem texto fora dele, neste formato: "
    '{{"points": [true|false, ...], "pass": true|false, "note": "uma frase"}} — um item em "points" por ponto, '
    'na ordem, e "pass" só é true se todos os pontos forem true.\n\n'
    "Pergunta: {question}\n\nPontos esperados:\n{points}\n\nResposta:\n{answer}"
)
# Both calls get the same isolation flags; only the answering call may read the repo.
BASE_FLAGS = [
    "claude", "-p", "--output-format", "json", "--setting-sources", "", "--strict-mcp-config",
    "--no-session-persistence",
]
READ_TOOLS = "Read,Grep,Glob"


def fail(message: str) -> None:
    print(f"::error title=docs-eval::{message}", file=sys.stderr)
    sys.exit(1)


class CeilingReached(Exception):
    pass


class Budget:
    """Shared across the worker threads: calls already in flight can overshoot the ceiling slightly."""

    def __init__(self, ceiling: float):
        self.ceiling = ceiling
        self.spent = 0.0
        self.reached = False
        self._lock = threading.Lock()

    def check(self) -> None:
        with self._lock:
            if self.spent >= self.ceiling:
                self.reached = True
                raise CeilingReached

    def add(self, cost: float) -> None:
        with self._lock:
            self.spent += cost


def run_claude(prompt: str, model: str, tools: str, cwd: str, timeout: int) -> dict:
    """One `claude -p` call; returns its parsed JSON output."""
    args = BASE_FLAGS + ["--model", model, "--tools", tools]
    if tools:
        args += ["--allowedTools", tools]
    proc = subprocess.run(args, input=prompt, capture_output=True, text=True, cwd=cwd, timeout=timeout)
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        raise RuntimeError(f"claude exited {proc.returncode} without JSON: {proc.stderr.strip()[:200]}")
    if proc.returncode != 0 or data.get("is_error"):
        raise RuntimeError(f"claude failed: {str(data.get('result'))[:200]}")
    return data


def load_cases(cases_dir: Path, root: Path) -> list[dict]:
    cases = []
    seen = set()
    for path in sorted(cases_dir.glob("*.yaml")):
        entries = yaml.safe_load(path.read_text(encoding="utf-8")) or []
        if not isinstance(entries, list):
            fail(f"{path}: expected a list of cases")
        for entry in entries:
            where = f"{path}: case {entry.get('id', '?') if isinstance(entry, dict) else '?'}"
            if not isinstance(entry, dict):
                fail(f"{where}: expected a mapping")
            for key in ("id", "question"):
                if not isinstance(entry.get(key), str) or not entry[key].strip():
                    fail(f"{where}: '{key}' must be a non-empty string")
            for key in ("expected", "sources"):
                value = entry.get(key)
                if not isinstance(value, list) or not value or not all(isinstance(v, str) for v in value):
                    fail(f"{where}: '{key}' must be a non-empty list of strings")
            if entry["id"] in seen:
                fail(f"{where}: duplicate id")
            seen.add(entry["id"])
            cases.append({**entry, "area": str(entry.get("area") or ""), "file": path.relative_to(root).as_posix()})
    return cases


def source_files(case: dict, root: str) -> set[str]:
    found = set()
    for pattern in case["sources"]:
        found.update(p for p in glob.glob(pattern, root_dir=root, recursive=True) if (Path(root) / p).is_file())
    return found


def changed_files(base_sha: str, root: str) -> set[str]:
    out = subprocess.run(["git", "diff", "--name-only", f"{base_sha}...HEAD"], capture_output=True, text=True,
                         cwd=root, check=True).stdout
    return {line for line in out.splitlines() if line}


def select(cases: list[dict], root: str, changed: set[str] | None) -> tuple[list[dict], list[dict], list[dict]]:
    """Splits the cases into (to run, skipped for lack of sources, left out as unchanged)."""
    to_run, skipped, unchanged = [], [], []
    for case in cases:
        files = source_files(case, root)
        if not files:
            skipped.append(case)
        elif changed is not None and not (files & changed or case["file"] in changed):
            unchanged.append(case)
        else:
            to_run.append(case)
    return to_run, skipped, unchanged


def parse_judge(text: str) -> dict:
    """First {...} block of the judge's reply; anything unreadable is a failure, never a pass."""
    match = re.search(r"\{.*\}", text or "", re.DOTALL)
    try:
        data = json.loads(match.group(0)) if match else None
        if not isinstance(data, dict) or not isinstance(data.get("points"), list):
            raise ValueError
    except ValueError:
        return {"pass": False, "note": "unreadable judge output"}
    # The verdict is recomputed: a judge that says pass with a false point is contradicting itself.
    passed = bool(data["points"]) and all(p is True for p in data["points"])
    return {"pass": passed, "note": str(data.get("note") or "")}


def usage_of(data: dict) -> dict:
    usage = data.get("usage") or {}
    tokens = sum(int(usage.get(k) or 0) for k in (
        "input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
    return {"cost": float(data.get("total_cost_usd") or 0), "tokens": tokens, "ms": int(data.get("duration_ms") or 0)}


def answer_tree(root: Path, cases_dir: Path, target: Path) -> Path:
    # The answering model reads the repo with file tools; the case files hold the expected points, so
    # it gets a copy without them (and without .git) instead of the checkout itself.
    hidden = {cases_dir.resolve(), (root / ".git").resolve()}
    shutil.copytree(root, target, ignore=lambda folder, names: [
        n for n in names if (Path(folder) / n).resolve() in hidden])
    return target


def evaluate(case: dict, cfg: dict, budget: Budget, runner) -> dict:
    passes, done, notes = 0, 0, []
    cost = tokens = ms = 0
    for _ in range(cfg["runs"]):
        try:
            budget.check()
            answer = runner(ANSWER_PROMPT.format(question=case["question"]), cfg["model"], READ_TOOLS,
                            cfg.get("answer_root", cfg["root"]), cfg["timeout"])
            spent = usage_of(answer)
            budget.add(spent["cost"])
            points = "\n".join(f"- {p}" for p in case["expected"])
            budget.check()
            judged = runner(JUDGE_PROMPT.format(question=case["question"], points=points,
                                                answer=answer.get("result") or ""),
                            cfg["judge_model"], "", cfg["root"], cfg["timeout"])
            judge_spent = usage_of(judged)
            budget.add(judge_spent["cost"])
        except CeilingReached:
            break
        except (RuntimeError, subprocess.TimeoutExpired) as error:
            done += 1
            notes.append(f"error: {error}"[:200])
            continue
        verdict = parse_judge(judged.get("result"))
        done += 1
        passes += verdict["pass"]
        notes.append(verdict["note"])
        cost += spent["cost"] + judge_spent["cost"]
        tokens += spent["tokens"] + judge_spent["tokens"]
        ms += spent["ms"] + judge_spent["ms"]
    if done < cfg["runs"] and budget.reached:
        status = "not-run"
    else:
        status = "pass" if passes >= cfg["min_pass"] else "fail"
    note = next((n for n in reversed(notes) if n and (status != "pass" or n.startswith("error"))), "")
    return {"id": case["id"], "area": case["area"], "status": status, "passes": passes, "runs": done,
            "cost_usd": round(cost, 4), "tokens": tokens, "duration_ms": ms, "note": note}


def run_all(cases: list[dict], cfg: dict, runner=None) -> tuple[list[dict], Budget]:
    runner = runner or run_claude
    budget = Budget(cfg["max_cost"])
    with ThreadPoolExecutor(max_workers=cfg["parallel"]) as pool:
        results = list(pool.map(lambda c: evaluate(c, cfg, budget, runner), cases))
    return results, budget


def summary(results: list[dict], skipped: list[dict], unchanged: list[dict], budget: Budget) -> str:
    rows = [{"id": c["id"], "area": c["area"], "status": "skipped", "passes": 0, "runs": 0, "cost_usd": 0,
             "note": "no source matches"} for c in skipped]
    lines = ["## Docs eval", "", "| Case | Area | Result | Passes | Cost (USD) | Note |", "|---|---|---|---|---|---|"]
    for row in results + rows:
        note = (row["note"] or "").replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {row['id']} | {row['area']} | {row['status']} | {row['passes']}/{row['runs']} "
                     f"| {row['cost_usd']:.4f} | {note} |")
    count = lambda s: sum(r["status"] == s for r in results)
    lines += ["", f"**Passed:** {count('pass')} · **failed:** {count('fail')} · **not run:** {count('not-run')} "
              f"· **skipped:** {len(skipped)} · **unchanged:** {len(unchanged)} "
              f"· **cost:** US$ {budget.spent:.4f} of {budget.ceiling:g}"]
    if budget.reached:
        lines.append(f"\nThe cost ceiling of US$ {budget.ceiling:g} was reached; the cases marked not-run were left out.")
    return "\n".join(lines) + "\n"


def config(env: dict) -> dict:
    def number(key: str, default: str, kind=int):
        try:
            value = kind(env.get(key) or default)
        except ValueError:
            value = 0
        if value <= 0:
            fail(f"{key.removeprefix('EVAL_').lower().replace('_', '-')} must be a positive number")
        return value

    cfg = {
        "runs": number("EVAL_RUNS", "3"), "min_pass": number("EVAL_MIN_PASS", "2"),
        "parallel": number("EVAL_PARALLEL", "4"), "max_cost": number("EVAL_MAX_COST", "2", float),
        "timeout": number("EVAL_TIMEOUT", "300"),
        "model": (env.get("EVAL_MODEL") or "haiku").strip(), "judge_model": (env.get("EVAL_JUDGE_MODEL") or "haiku").strip(),
        "root": os.getcwd(), "cases_dir": (env.get("EVAL_CASES_DIR") or "evals").strip(),
        "changed_only": (env.get("EVAL_CHANGED_ONLY") or "true").strip().lower() == "true",
        "base_sha": (env.get("EVAL_BASE_SHA") or "").strip(),
        "fail_on_error": (env.get("EVAL_FAIL_ON_ERROR") or "false").strip().lower() == "true",
        "output_dir": env.get("EVAL_OUTPUT_DIR") or "docs-eval-report",
    }
    if cfg["min_pass"] > cfg["runs"]:
        fail("min-pass cannot exceed runs")
    return cfg


def main() -> None:
    cfg = config(dict(os.environ))
    root = Path(cfg["root"])
    cases_dir = root / cfg["cases_dir"]
    cases = load_cases(cases_dir, root) if cases_dir.is_dir() else []
    if not cases:
        print(f"::notice title=docs-eval::no cases in {cfg['cases_dir']}; nothing to run")
        return
    changed = changed_files(cfg["base_sha"], cfg["root"]) if cfg["changed_only"] and cfg["base_sha"] else None
    to_run, skipped, unchanged = select(cases, cfg["root"], changed)
    if to_run and not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")):
        fail("set the anthropic-api-key or the claude-code-oauth-token secret")
    with tempfile.TemporaryDirectory() as scratch:
        if to_run:
            cfg["answer_root"] = str(answer_tree(root, cases_dir, Path(scratch) / "docs"))
        results, budget = run_all(to_run, cfg)
    text = summary(results, skipped, unchanged, budget)
    print(text)
    if target := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(text)
    out = Path(cfg["output_dir"])
    out.mkdir(parents=True, exist_ok=True)
    report = {"cost_usd": round(budget.spent, 4), "ceiling_reached": budget.reached, "results": results,
              "skipped": [c["id"] for c in skipped], "unchanged": [c["id"] for c in unchanged]}
    (out / "result.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    problems = budget.reached or any(r["status"] != "pass" for r in results)
    if problems and cfg["fail_on_error"]:
        fail("a case failed or the cost ceiling was reached")
    if problems:
        print("::warning title=docs-eval::a case failed or the cost ceiling was reached (fail-on-error is off)")


if __name__ == "__main__":
    main()
