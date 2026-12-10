"""Benchmark fixers on the synthetic cases.

  python3 -m bench.run_bench                    # rule-based baseline only
  python3 -m bench.run_bench --model phi3       # baseline + local Ollama model
  python3 -m bench.run_bench --model phi3 --hybrid   # model only gets what the rule-based pass can't fix
"""
import argparse
import json
import time

from rtllint import lint, repair_loop, rule_based_fix
from .cases import build_cases, preserved
from .llm_fixer import make_ollama_fixer


def evaluate(name, fixer_factory, cases, rounds):
    rows, t0 = [], time.perf_counter()
    for c in cases:
        stats = {}
        t = time.perf_counter()
        try:
            r = repair_loop(c["broken"], fixer=fixer_factory(stats), max_rounds=rounds)
            err = None
        except Exception as exc:  # e.g. server down: record, don't hide
            r, err = {"source": c["broken"], "clean": False, "rounds": [], "remaining": []}, repr(exc)
        rows.append({
            "case": c["name"], "kind": c["kind"], "clean": r["clean"],
            "preserved": r["clean"] and preserved(c["reference"], r["source"]),
            "rounds": len(r["rounds"]), "llm_calls": stats.get("calls", 0),
            "seconds": round(time.perf_counter() - t, 1),
            "remaining": [x["rule"] for x in r["remaining"]], "error": err,
        })
    n = len(rows)
    return {"fixer": name, "n": n, "lint_clean": sum(r["clean"] for r in rows),
            "clean_and_preserved": sum(r["preserved"] for r in rows),
            "total_seconds": round(time.perf_counter() - t0, 1), "rows": rows}


def hybrid(model):
    def factory(stats):
        llm = make_ollama_fixer(model, stats=stats)

        def fixer(source, violations):
            mech = rule_based_fix(source, violations)
            if mech != source:
                return mech
            return llm(source, violations)  # only ask the model when mechanical fixes are exhausted
        return fixer
    return factory


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model")
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--hybrid", action="store_true")
    ap.add_argument("--json")
    a = ap.parse_args()
    cases = build_cases()
    assert all(not lint(c["reference"]) for c in cases), "every reference must be lint-clean"
    results = [evaluate("rule_based", lambda s: rule_based_fix, cases, a.rounds)]
    if a.model:
        results.append(evaluate(f"{a.model} (LLM only)", lambda s: make_ollama_fixer(a.model, stats=s), cases, a.rounds))
        if a.hybrid:
            results.append(evaluate(f"{a.model} (hybrid)", hybrid(a.model), cases, a.rounds))
    print(f"{'fixer':<26}{'n':>3}{'lint-clean':>12}{'clean+logic kept':>18}{'seconds':>9}")
    for r in results:
        print(f"{r['fixer']:<26}{r['n']:>3}{r['lint_clean']:>12}{r['clean_and_preserved']:>18}{r['total_seconds']:>9}")
    if a.json:
        with open(a.json, "w") as f:
            json.dump(results, f, indent=1)


if __name__ == "__main__":
    main()
