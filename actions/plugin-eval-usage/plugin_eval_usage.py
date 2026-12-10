"""Reports the tokens and the cost of a `claude plugin eval` run. Never fails the job.

Cost: the result's top-level `costUsd` (list price, judge calls included). Without it, the sum of the
`costUsd` found deeper in the result; a node without `costUsd` adds its `judgeCostUsd`.

Tokens are not a documented part of the result, so they are searched for:
1. The result JSON, walked recursively. Keys match case-insensitively, camelCase or snake_case, with or
   without a `total` prefix: input_tokens, output_tokens, cache_read_input_tokens,
   cache_creation_input_tokens. Per kind, the highest-level node that carries it wins and its children
   are not walked for that kind, so a parent total and the runs under it are never counted twice; at one
   node, a `total*` key wins over the plain one. Sibling nodes without a common total are summed.
2. When the result has none, the transcript each run wrote at its `tracePath` (named in the result).
3. Failing that, transcript JSONL files under `transcripts-dir` (one directory per line)
   modified at or after `since` (epoch seconds), summing each assistant message's `message.usage` once
   per message id (a transcript repeats the same usage on every content block of a message).
4. None of them: the tokens are reported as unknown, never estimated.
"""
import json
import os
import re
import sys
from pathlib import Path

KINDS = ("input", "output", "cache_read", "cache_write")
KIND_KEYS = {
    "input": "inputtokens",
    "output": "outputtokens",
    "cache_read": "cachereadinputtokens",
    "cache_write": "cachecreationinputtokens",
}
LABELS = {"input": "input", "output": "output", "cache_read": "cache read", "cache_write": "cache write"}


def normalize(key: str) -> str:
    return re.sub(r"[^a-z]", "", key.lower())


def number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def node_value(node: dict, target: str) -> float | None:
    """The value of `target` at this node, a `total*` key winning over the plain one."""
    plain = total = None
    for key, value in node.items():
        name = normalize(key)
        if name == "total" + target:
            total = number(value) if total is None else total
        elif name == target:
            plain = number(value) if plain is None else plain
    return total if total is not None else plain


def sum_highest(node, target: str) -> float | None:
    """Sum of `target` taking, on every branch, only the highest node that carries it."""
    if isinstance(node, dict):
        value = node_value(node, target)
        if value is not None:
            return value
        children = node.values()
    elif isinstance(node, list):
        children = node
    else:
        return None
    found = [v for v in (sum_highest(child, target) for child in children) if v is not None]
    return sum(found) if found else None


def tokens_from_result(result) -> dict | None:
    counts = {kind: sum_highest(result, KIND_KEYS[kind]) for kind in KINDS}
    if all(v is None for v in counts.values()):
        return None
    return {kind: int(v or 0) for kind, v in counts.items()}


def cost_from_result(result) -> float | None:
    if isinstance(result, dict) and (top := number(result.get("costUsd"))) is not None:
        return float(top)
    found = []

    def walk(node):
        if isinstance(node, dict):
            if (cost := number(node.get("costUsd"))) is not None:
                found.append(cost)
                return
            if (judge := number(node.get("judgeCostUsd"))) is not None:
                found.append(judge)
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)

    walk(result)
    return float(sum(found)) if found else None


def usage_of_file(path: Path) -> dict:
    """Usage records of one JSONL transcript, keyed so the same message is counted once.

    A final `result` entry carries the session's total; when present it stands for the whole file,
    so the per-message usages before it are not added on top.
    """
    usages, total = {}, None
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {}
    for index, line in enumerate(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        if entry.get("type") == "result" and isinstance(entry.get("usage"), dict):
            total = entry["usage"]
            continue
        message = entry.get("message")
        usage = message.get("usage") if isinstance(message, dict) else None
        if isinstance(usage, dict):
            usages[message.get("id") or (str(path), index)] = usage
    return {(str(path), "result"): total} if total is not None else usages


def totals_of(usages: dict) -> dict | None:
    if not usages:
        return None
    totals = dict.fromkeys(KINDS, 0)
    for usage in usages.values():
        for kind in KINDS:
            totals[kind] += int(node_value(usage, KIND_KEYS[kind]) or 0)
    return totals


def trace_paths(result) -> list[Path]:
    """Every `tracePath` the result names: each eval run writes its own transcript there."""
    found = []

    def walk(node):
        if isinstance(node, dict):
            value = node.get("tracePath")
            if isinstance(value, str) and value:
                found.append(Path(value))
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)

    walk(result)
    return found


def tokens_from_traces(result) -> dict | None:
    usages = {}
    for path in trace_paths(result):
        if path.is_file():
            usages.update(usage_of_file(path))
    return totals_of(usages)


def tokens_from_transcripts(dirs: list[Path], since: float) -> dict | None:
    usages = {}
    for root in dirs:
        if not root.is_dir():
            continue
        for path in root.rglob("*.jsonl"):
            try:
                if path.stat().st_mtime < since:
                    continue
            except OSError:
                continue
            usages.update(usage_of_file(path))
    return totals_of(usages)


def fmt_int(value: int) -> str:
    return f"{value:,}"


def fmt_cost(cost: float | None) -> str:
    return "unknown" if cost is None else f"{cost:.2f}"


def annotation(tokens: dict | None, cost: float | None, result: dict) -> str:
    if tokens is None:
        text = f"Token count not reported · ≈ US$ {fmt_cost(cost)}"
    else:
        detail = " · ".join(f"{LABELS[k]} {fmt_int(tokens[k])}" for k in KINDS)
        text = f"{fmt_int(sum(tokens.values()))} tokens used ({detail}) ≈ US$ {fmt_cost(cost)}"
    if result.get("partial"):
        text += f" (stopped: {result.get('partialReason') or 'unknown'})"
    return text


def runs_of(case: dict) -> list:
    arms = case.get("arms") if isinstance(case.get("arms"), dict) else {}
    return [run for arm in arms.values() if isinstance(arm, list) for run in arm]


def summary(tokens: dict | None, cost: float | None, result: dict) -> str:
    rows = ["## Plugin eval usage", "", "| Case | Score | Runs | Errors |", "|---|---|---|---|"]
    for case in result.get("cases") or []:
        if not isinstance(case, dict):
            continue
        runs = runs_of(case)
        aggregates = case.get("aggregates") if isinstance(case.get("aggregates"), dict) else {}
        score = number(aggregates.get("score"))
        rows.append(f"| {case.get('name', '?')} | {'' if score is None else f'{score:.2f}'} | {len(runs)} | "
                    f"{sum(1 for run in runs if isinstance(run, dict) and run.get('error'))} |")
    total = "not reported by this Claude Code version" if tokens is None else (
        f"{fmt_int(sum(tokens.values()))} tokens ("
        + ", ".join(f"{LABELS[k]} {fmt_int(tokens[k])}" for k in KINDS) + ")")
    rows.append(f"| **Total** | {total} | ≈ US$ {fmt_cost(cost)} | |")
    aggregates = result.get("aggregates") if isinstance(result.get("aggregates"), dict) else {}
    overall = number(aggregates.get("overallScore"))
    duration = number(result.get("durationSeconds"))
    rows += ["", f"- Overall score: {'unknown' if overall is None else f'{overall:.2f}'}"
             f" ({aggregates.get('casesPassed', '?')}/{aggregates.get('casesTotal', '?')} cases passed)",
             f"- Duration: {'unknown' if duration is None else f'{duration:.0f} s'}"]
    if tokens is None:
        rows.append("- Tokens: not reported by this Claude Code version")
    if result.get("partial"):
        rows.append(f"- Stopped early: {result.get('partialReason') or 'unknown'}")
    return "\n".join(rows) + "\n"


def append(env_name: str, text: str) -> None:
    if path := os.environ.get(env_name):
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text)


def main() -> None:
    result_path = Path(os.environ.get("USAGE_RESULT") or "plugin-eval-report/result.json")
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print(f"::warning title=Eval usage::no eval result to measure ({result_path})")
        return
    if not isinstance(result, dict):
        print("::warning title=Eval usage::no eval result to measure (unexpected JSON shape)")
        return
    tokens = tokens_from_result(result)
    if tokens is None:
        tokens = tokens_from_traces(result)
    if tokens is None:
        dirs = [Path(line.strip()).expanduser() for line in (os.environ.get("USAGE_TRANSCRIPTS_DIR") or "").splitlines()
                if line.strip()]
        try:
            since = float(os.environ.get("USAGE_SINCE") or 0)
        except ValueError:
            since = 0.0
        tokens = tokens_from_transcripts(dirs, since) if dirs else None
    cost = cost_from_result(result)
    print(f"::notice title=Eval usage::{annotation(tokens, cost, result)}")
    append("GITHUB_STEP_SUMMARY", summary(tokens, cost, result))
    append("GITHUB_OUTPUT", f"tokens={'' if tokens is None else sum(tokens.values())}\n"
                            f"cost-usd={'' if cost is None else f'{cost:.4f}'}\n")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # A report must never fail the eval job.
        print(f"::warning title=Eval usage::could not measure the eval: {error}")
