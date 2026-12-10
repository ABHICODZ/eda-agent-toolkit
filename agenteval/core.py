"""Evaluation harness for agents: task suites, checkers, metrics, run comparison.

Any agent object with .run(prompt) -> RunResult-like (answer, status, steps,
trace, elapsed_s) can be evaluated.
"""
import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field


@dataclass
class Task:
    id: str
    prompt: str
    check: dict
    tags: list = field(default_factory=list)


@dataclass
class Result:
    task_id: str
    passed: bool
    failure_type: str  # "" when passed
    steps: int
    elapsed_s: float
    answer: object
    tags: list = field(default_factory=list)


def load_tasks(path):
    with open(path) as f:
        return [Task(t["id"], t["prompt"], t["check"], t.get("tags", [])) for t in json.load(f)]


def check_answer(check, run):
    """Return True if the run satisfies the check spec."""
    kind, answer = check["type"], ("" if run.answer is None else str(run.answer))
    called = [e["tool"] for e in run.trace if e["event"] == "tool_ok"]
    if kind == "exact":
        return answer.strip().casefold() == check["value"].strip().casefold()
    if kind == "contains":
        return check["value"].casefold() in answer.casefold()
    if kind == "regex":
        return re.search(check["value"], answer) is not None
    if kind == "tool_called":
        return check["name"] in called
    if kind == "tool_not_called":
        return check["name"] not in called
    if kind == "all":
        return all(check_answer(c, run) for c in check["checks"])
    raise ValueError(f"unknown check type: {kind}")


def run_suite(tasks, agent_factory):
    """Run each task on a fresh agent. Crashes and malformed checks are recorded as failures, not raised."""
    ids = [t.id for t in tasks]
    if len(set(ids)) != len(ids):
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        raise ValueError(f"duplicate task ids: {dupes}")
    results = []
    for t in tasks:
        try:
            run = agent_factory().run(t.prompt)
        except Exception as exc:
            results.append(Result(t.id, False, "agent_crash:" + type(exc).__name__, 0, 0.0, None, t.tags))
            continue
        if run.status != "ok":
            ftype = run.status
        else:
            try:
                ftype = "" if check_answer(t.check, run) else "wrong_answer"
            except Exception as exc:  # a malformed task must not abort the whole suite
                ftype = "check_error:" + type(exc).__name__
        results.append(Result(t.id, ftype == "", ftype, run.steps, run.elapsed_s, run.answer, t.tags))
    return results


def wilson_interval(passes, n, z=1.96):
    """95% Wilson score interval for a pass rate. Honest about small n: it is wide."""
    if n == 0:
        return (0.0, 1.0)
    p = passes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def metrics(results):
    n = len(results)
    passes = sum(r.passed for r in results)
    lo, hi = wilson_interval(passes, n)
    by_tag = {}
    for tag in sorted({t for r in results for t in r.tags}):
        sub = [r for r in results if tag in r.tags]
        by_tag[tag] = {"n": len(sub), "pass_rate": sum(r.passed for r in sub) / len(sub)}
    return {
        "n": n,
        "passes": passes,
        "pass_rate": passes / n if n else 0.0,
        "ci95": [round(lo, 3), round(hi, 3)],
        "mean_steps": sum(r.steps for r in results) / n if n else 0.0,
        "failures": dict(Counter(r.failure_type for r in results if not r.passed)),
        "by_tag": by_tag,
    }


def compare(base, new):
    """Per-task diff of two runs over the same suite."""
    b, n = {r.task_id: r for r in base}, {r.task_id: r for r in new}
    shared = sorted(set(b) & set(n))
    return {
        "regressions": [t for t in shared if b[t].passed and not n[t].passed],
        "fixes": [t for t in shared if not b[t].passed and n[t].passed],
        "unchanged": len([t for t in shared if b[t].passed == n[t].passed]),
        "only_in_one": sorted(set(b) ^ set(n)),
    }


def report_markdown(name, m):
    lo, hi = m["ci95"]
    lines = [
        f"### {name}",
        f"- tasks: {m['n']}   passed: {m['passes']}   pass rate: {m['pass_rate']:.0%} (95% CI {lo:.0%}-{hi:.0%})",
        f"- mean steps: {m['mean_steps']:.2f}",
        f"- failures: {m['failures'] or 'none'}",
    ]
    for tag, s in m["by_tag"].items():
        lines.append(f"- tag `{tag}`: {s['pass_rate']:.0%} of {s['n']}")
    return "\n".join(lines)
