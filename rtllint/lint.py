"""Heuristic Verilog/SystemVerilog lint for always blocks (stdlib only).

This is a text-level checker, not a full parser. Known limits are listed in
the README. Offsets are into the ORIGINAL source (comments are blanked out with
spaces so every offset and line number is preserved).
"""
import re
from dataclasses import dataclass, asdict
from typing import Optional

RULES = {
    "SEQ_BLOCKING": "Blocking assignment (=) inside a clocked always block; use <=.",
    "COMB_NONBLOCKING": "Nonblocking assignment (<=) inside a combinational always block; use =.",
    "CASE_NO_DEFAULT": "case statement in a combinational block has no default branch.",
    "SENS_LIST": "Explicit sensitivity list on a combinational block; use @(*) or always_comb.",
    "NO_RESET": "Clocked block never references a reset signal.",
    "LATCH_RISK": "if without else in a combinational block with no preceding default assignment.",
}


@dataclass
class Violation:
    rule: str
    severity: str  # error | warning
    line: int
    message: str
    offset: Optional[int] = None  # char offset of the offending token (for auto-fix)
    span: Optional[tuple] = None  # (start, end) of a region an auto-fix may replace

    def as_dict(self):
        d = asdict(self)
        d.pop("offset"), d.pop("span")
        return d


def strip_comments(src):
    """Blank out // and /* */ comments, keeping newlines so positions are stable."""
    def blank(m):
        return re.sub(r"[^\n]", " ", m.group(0))
    return re.sub(r"//[^\n]*|/\*.*?\*/", blank, src, flags=re.S)


def _line_of(src, offset):
    return src.count("\n", 0, offset) + 1


_ALWAYS = re.compile(r"\balways(_ff|_comb|_latch)?\b")


def _find_blocks(clean):
    """Yield dicts: kind ('seq'|'comb'), body span, sensitivity span (or None)."""
    for m in _ALWAYS.finditer(clean):
        suffix, pos, sens_span, sens_txt = m.group(1), m.end(), None, ""
        while pos < len(clean) and clean[pos].isspace():
            pos += 1
        if clean.startswith("@", pos):
            p = pos + 1
            while clean[p].isspace():
                p += 1
            if clean[p] == "(":
                depth, q = 0, p
                while q < len(clean):
                    depth += clean[q] == "("
                    depth -= clean[q] == ")"
                    q += 1
                    if depth == 0:
                        break
                sens_span, sens_txt, pos = (p, q), clean[p:q], q
            else:  # always @* style
                sens_span, sens_txt, pos = (p, p + 1), "(*)", p + 1
        if suffix == "_ff":
            kind = "seq"
        elif suffix in ("_comb", "_latch"):
            kind = "comb"
        else:
            kind = "seq" if re.search(r"\b(posedge|negedge)\b", sens_txt) else "comb"
        while pos < len(clean) and clean[pos].isspace():
            pos += 1
        body = _body_span(clean, pos)
        if body:
            yield {"kind": kind, "start": m.start(), "body": body, "sens": sens_span, "sens_txt": sens_txt,
                   "explicit_list": suffix is None and sens_span is not None and "*" not in sens_txt}


def _body_span(clean, pos):
    if re.match(r"begin\b", clean[pos:]):
        depth = 0
        for t in re.finditer(r"\b(begin|end)\b", clean[pos:]):
            depth += 1 if t.group(1) == "begin" else -1
            if depth == 0:
                return (pos, pos + t.end())
        return None
    # single statement: up to ';', continuing through any trailing else-branch
    end = clean.find(";", pos)
    if end == -1:
        return None
    end += 1
    while True:
        nxt = re.match(r"\s*else\b", clean[end:])
        if not nxt:
            return (pos, end)
        semi = clean.find(";", end + nxt.end())
        if semi == -1:
            return (pos, end)
        end = semi + 1


def _depth0_assigns(clean, start, end):
    """Yield (offset, kind) for assignment operators at paren depth 0.

    kind is 'blocking' for '=' and 'nonblocking' for '<='. Comparisons
    (==, !=, >=, <= inside parentheses, =>) are ignored.
    """
    depth, i = 0, start
    while i < end:
        c = clean[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif depth == 0 and c == "<" and clean[i + 1:i + 2] == "=":
            yield i, "nonblocking"
            i += 1
        elif depth == 0 and c == "=":
            prev, nxt = clean[i - 1], clean[i + 1:i + 2]
            if prev not in "<>=!" and nxt not in "=>":
                yield i, "blocking"
        i += 1


def lint(source):
    clean = strip_comments(source)
    out = []
    for b in _find_blocks(clean):
        s, e = b["body"]
        body = clean[s:e]
        if b["kind"] == "seq":
            for off, kind in _depth0_assigns(clean, s, e):
                if kind == "blocking":
                    out.append(Violation("SEQ_BLOCKING", "error", _line_of(clean, off), RULES["SEQ_BLOCKING"], offset=off))
            if not re.search(r"\b(rst|reset|rstn|rst_n|resetn|reset_n|areset)\w*", body, re.I):
                out.append(Violation("NO_RESET", "warning", _line_of(clean, b["start"]), RULES["NO_RESET"]))
        else:
            for off, kind in _depth0_assigns(clean, s, e):
                if kind == "nonblocking":
                    out.append(Violation("COMB_NONBLOCKING", "error", _line_of(clean, off), RULES["COMB_NONBLOCKING"], offset=off))
            for cm in re.finditer(r"\bcase[xz]?\b.*?\bendcase\b", body, flags=re.S):
                if not re.search(r"\bdefault\b", cm.group(0)):
                    out.append(Violation("CASE_NO_DEFAULT", "error", _line_of(clean, s + cm.start()), RULES["CASE_NO_DEFAULT"]))
            if b["explicit_list"]:
                out.append(Violation("SENS_LIST", "warning", _line_of(clean, b["start"]), RULES["SENS_LIST"], span=b["sens"]))
            n_if, n_else = len(re.findall(r"\bif\b", body)), len(re.findall(r"\belse\b", body))
            if n_if > n_else:
                first_if = re.search(r"\bif\b", body).start()
                # any assignment (either operator) before the first `if` counts as a default value
                has_default = any(True for _ in _depth0_assigns(body, 0, first_if))
                if not has_default:
                    out.append(Violation("LATCH_RISK", "warning", _line_of(clean, s + first_if), RULES["LATCH_RISK"]))
    out.sort(key=lambda v: (v.line, v.rule))
    return out
