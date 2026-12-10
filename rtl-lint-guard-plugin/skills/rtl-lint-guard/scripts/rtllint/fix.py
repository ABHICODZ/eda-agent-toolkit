"""Checker-in-the-loop repair: draft -> lint -> feed violations back -> verify -> retry.

`rule_based_fix` is a deterministic reference fixer (NOT an LLM). It repairs the rules that have a
safe mechanical fix and leaves the rest for a model or human. Any callable
fixer(source, violations) -> new_source can be plugged into `repair_loop`, including an LLM.

Every proposal passes through `guard.check_candidate` before it is accepted: a fixer that returns
nothing, mangles a module header or deletes logic is rejected and the previous source is kept.
Fixer exceptions are reported in the result, never raised.
"""
from .lint import lint
from .guard import check_candidate

AUTOFIXABLE = {"SEQ_BLOCKING", "COMB_NONBLOCKING", "SENS_LIST"}


def rule_based_fix(source, violations):
    edits = []  # (start, end, replacement) on the original text
    for v in violations:
        if v.rule == "SEQ_BLOCKING" and v.offset is not None:
            edits.append((v.offset, v.offset + 1, "<="))
        elif v.rule == "COMB_NONBLOCKING" and v.offset is not None:
            edits.append((v.offset, v.offset + 2, "="))
        elif v.rule == "SENS_LIST" and v.span:
            edits.append((v.span[0], v.span[1], "(*)"))
    for start, end, text in sorted(set(edits), reverse=True):
        source = source[:start] + text + source[end:]
    return source


def repair_loop(source, fixer=rule_based_fix, max_rounds=3):
    """Run fixer until lint is clean, no progress, an error, or max_rounds.

    Returns {source, clean, rounds, remaining, rejections, error}. Remaining violations are always
    reported (never hidden) so a human can take over.
    """
    history, rejections, error = [], [], None
    for rnd in range(1, max_rounds + 1):
        violations = lint(source)
        history.append({"round": rnd, "violations": len(violations), "rules": sorted({v.rule for v in violations})})
        if not violations:
            break
        try:
            candidate = fixer(source, violations)
        except Exception as exc:  # a down model server must not crash the caller
            error = repr(exc)
            break
        reason = check_candidate(source, candidate)
        if reason:
            rejections.append({"round": rnd, "reason": reason})
            continue  # keep the old source; a sampling fixer may do better next round
        if candidate == source:  # no progress: stop instead of looping forever
            break
        source = candidate
    remaining = lint(source)
    return {
        "source": source,
        "clean": not remaining,
        "rounds": history,
        "remaining": [v.as_dict() for v in remaining],
        "rejections": rejections,
        "error": error,
    }
