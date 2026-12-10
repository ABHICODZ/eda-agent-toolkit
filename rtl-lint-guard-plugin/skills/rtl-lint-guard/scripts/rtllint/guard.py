"""Regression guard for proposed fixes (from an LLM or any fixer).

A fix that makes the linter happy by deleting logic, renaming ports or returning nothing is NOT a fix.
`check_candidate` rejects any proposal that:
  - is not a non-empty string,
  - changes, adds or drops a module header (name, parameters, ports) or an `endmodule`,
  - removes or alters any assignment (lhs, rhs) that existed before (operator = vs <= is ignored,
    redundant outer parentheses are ignored; added assignments such as a `default:` branch are fine).
This is a text-level proxy for "logic preserved", not a proof of equivalence.
"""
import re

from .lint import strip_comments, _OP

_HDR = re.compile(r"\bmodule\b[^;]*;")
_LHS = re.compile(r"([A-Za-z_]\w*(?:\s*\[[^\]]*\])*)\s*$")


def headers(src):
    return [re.sub(r"\s+", "", m.group(0)) for m in _HDR.finditer(strip_comments(src))]


def _norm_rhs(rhs):
    r = re.sub(r"\s+", "", rhs)
    while r.startswith("(") and r.endswith(")"):
        depth = 0
        for i, ch in enumerate(r):
            depth += ch == "("
            depth -= ch == ")"
            if depth == 0 and i < len(r) - 1:
                return r  # first '(' closes before the end: not one wrapper
        r = r[1:-1]
    return r


def assignments(src):
    """Set of (lhs, rhs) for every assignment operator at bracket depth 0 (any operator kind)."""
    c = strip_comments(src)
    found, depth = set(), 0
    for m in _OP.finditer(c):
        g = m.lastindex
        if g == 1:
            depth += 1
        elif g == 2:
            depth = max(0, depth - 1)
        elif depth == 0 and g in (3, 4, 6):
            lm = _LHS.search(c, max(0, m.start() - 300), m.start())
            if not lm:
                continue
            semi = c.find(";", m.end())
            rhs = c[m.end(): semi if semi != -1 else len(c)]
            found.add((re.sub(r"\s+", "", lm.group(1)), _norm_rhs(rhs)))
    return found


def check_candidate(old, new):
    """Return None if `new` is an acceptable evolution of `old`, else a human-readable reason."""
    if not isinstance(new, str) or not new.strip():
        return "fixer returned no usable source"
    if headers(old) != headers(new):
        return "module header(s) changed, or a module was added or dropped"
    if len(re.findall(r"\bendmodule\b", strip_comments(old))) != len(re.findall(r"\bendmodule\b", strip_comments(new))):
        return "endmodule count changed"
    lost = assignments(old) - assignments(new)
    if lost:
        return f"{len(lost)} original assignment(s) removed or altered, e.g. {sorted(lost)[0]}"
    return None
