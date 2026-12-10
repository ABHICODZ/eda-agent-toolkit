"""Heuristic Verilog/SystemVerilog lint for always blocks (stdlib only).

A text-level checker, not a full parser. Comments and string literals are blanked out with spaces
(newlines kept) so every offset and line number maps 1:1 onto the original source. Matching of
begin/end, case/endcase and parentheses is precomputed in one linear pass, so the cost is O(n)
even for pathological input.

Suppression (for intentional exceptions), in a comment:
    // rtl-lint-guard: disable=RULE[,RULE...]            (applies to that line)
    // rtl-lint-guard: disable-next-line=RULE[,RULE...]  (applies to the following line)
"""
import re
from bisect import bisect_left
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
    offset: Optional[int] = None  # char offset of the offending token (for auto-fix); None = not auto-fixable
    span: Optional[tuple] = None  # (start, end) of a region an auto-fix may replace

    def as_dict(self):
        d = asdict(self)
        d.pop("offset"), d.pop("span")
        return d


# --------------------------------------------------------------------------- preprocessing
_NOISE = re.compile(r'"(?:\\.|[^"\\\n])*"|//[^\n]*|/\*.*?(?:\*/|\Z)', re.S)
_SUPPRESS = re.compile(r"rtl-lint-guard:\s*(disable-next-line|disable)\s*=\s*([A-Za-z_,\s]+)")


def _blank(text):
    return re.sub(r"[^\n]", " ", text)


def strip_comments(src):
    """Blank out comments AND string literals, keeping length and newlines identical."""
    return _NOISE.sub(lambda m: _blank(m.group(0)), src)


def _scan(src):
    """Return (clean_text, suppressions) where suppressions maps line -> set of rule names."""
    nl = [m.start() for m in re.finditer("\n", src)]
    sup = {}

    def handle(m):
        txt = m.group(0)
        if txt[0] != '"':  # a comment, not a string: look for suppression markers
            sm = _SUPPRESS.search(txt)
            if sm:
                rules = {r.upper() for r in re.split(r"[,\s]+", sm.group(2)) if r}
                line = bisect_left(nl, m.start()) + 1
                if sm.group(1) == "disable-next-line":
                    line = bisect_left(nl, m.end() - 1) + 2
                sup.setdefault(line, set()).update(rules)
        return _blank(txt)

    return _NOISE.sub(handle, src), sup, nl


# --------------------------------------------------------------------------- structure
_TOK = re.compile(r"\b(begin|end|case|casex|casez|endcase|fork|join|join_any|join_none|default)\b")
_WS = re.compile(r"\s*")
_KW = re.compile(r"(begin|fork|if|else|casex|casez|case|foreach|forever|for|while|repeat|wait)\b")
_PREFIX = re.compile(r"(?:unique0|unique|priority)\b\s*")
_ELSE = re.compile(r"else\b")
_IF = re.compile(r"if\b")
_IDENT = re.compile(r"[A-Za-z_]\w*")


class _Ctx:
    """Precomputed matching tables for one cleaned source text."""

    def __init__(self, clean):
        self.c = clean
        self.parens = {}  # index of '(' -> index just after its ')'
        st = []
        for m in re.finditer(r"[()]", clean):
            if m.group() == "(":
                st.append(m.start())
            elif st:
                self.parens[st.pop()] = m.end()
        self.pair = {}  # start of begin/fork -> end of matching end/join
        self.case_end = {}  # start of case -> end of endcase
        self.cases = []  # [start, end, has_default] for closed cases, sorted by start
        begins, forks, open_cases = [], [], []
        for m in _TOK.finditer(clean):
            w = m.group(1)
            if w == "begin":
                begins.append(m.start())
            elif w == "end":
                if begins:
                    self.pair[begins.pop()] = m.end()
            elif w == "fork":
                forks.append(m.start())
            elif w.startswith("join"):
                if forks:
                    self.pair[forks.pop()] = m.end()
            elif w == "endcase":
                if open_cases:
                    c = open_cases.pop()
                    c[1] = m.end()
                    self.case_end[c[0]] = c[1]
                    self.cases.append(c)
            elif w == "default":
                if open_cases:
                    open_cases[-1][2] = True
            else:  # case / casex / casez
                open_cases.append([m.start(), None, False])
        self.cases.sort()
        self.case_starts = [c[0] for c in self.cases]

    def ws(self, p):
        return _WS.match(self.c, p).end()

    def _cond_end(self, p):
        """p points just after a keyword that takes '( ... )'; return index after ')' or None."""
        p = self.ws(p)
        return self.parens.get(p) if self.c.startswith("(", p) else None

    def stmt_end(self, pos, depth=0):
        """End index (exclusive) of the statement starting at/after pos, or None if unparseable."""
        c = self.c
        if depth > 200:
            return None
        pos = self.ws(pos)
        if pos >= len(c):
            return None
        pm = _PREFIX.match(c, pos)
        if pm:
            pos = pm.end()
        m = _KW.match(c, pos)
        kw = m.group(1) if m else None
        if kw in ("begin", "fork"):
            return self.pair.get(pos)
        if kw in ("case", "casex", "casez"):
            return self.case_end.get(pos)
        if kw == "forever":
            return self.stmt_end(m.end(), depth + 1)
        if kw in ("for", "foreach", "while", "repeat", "wait"):
            after = self._cond_end(m.end())
            return None if after is None else self.stmt_end(after, depth + 1)
        if kw == "if":
            after = self._cond_end(m.end())
            while after is not None:
                e = self.stmt_end(after, depth + 1)
                if e is None:
                    return None
                q = self.ws(e)
                em = _ELSE.match(c, q)
                if not em:
                    return e
                q = self.ws(em.end())
                im = _IF.match(c, q)
                if not im:
                    return self.stmt_end(q, depth + 1)
                after = self._cond_end(im.end())  # else-if chain handled iteratively
            return None
        if kw == "else":
            return None
        semi = c.find(";", pos)
        return semi + 1 if semi != -1 else None


# --------------------------------------------------------------------------- operators
# groups: 1 open bracket, 2 close bracket, 3 compound assign (+= <<= ...), 4 '<=', 5 comparison/arrow, 6 '='
_OP = re.compile(r"([(\[{])|([)\]}])|((?:<<<|>>>|<<|>>|[-+*/%&|^])=)|(<=)|(===|!==|==|!=|>=|=>)|(=)")


def _assign_ops(c, s, e):
    """Yield (offset, kind) for assignment operators at bracket depth 0 in c[s:e].

    kind: 'blocking' (=), 'nonblocking' (<=), 'compound' (+=, <<= ... : blocking, not auto-fixable).
    Comparisons (==, !=, >=, <= inside parentheses) are ignored.
    """
    depth = 0
    for m in _OP.finditer(c, s, e):
        g = m.lastindex
        if g == 1:
            depth += 1
        elif g == 2:
            depth = max(0, depth - 1)
        elif depth == 0:
            if g == 3:
                yield m.start(), "compound"
            elif g == 4:
                yield m.start(), "nonblocking"
            elif g == 6:
                yield m.start(), "blocking"


_ALWAYS = re.compile(r"\balways(_ff|_comb|_latch)?\b")
_EDGE = re.compile(r"\b(posedge|negedge)\b")
_RESET = re.compile(r"(?<![A-Za-z0-9])(?:a|s)?(?:rst|reset)", re.I)


def _blocks(clean, ctx):
    for m in _ALWAYS.finditer(clean):
        suffix = m.group(1)
        pos, sens_span, sens_txt = ctx.ws(m.end()), None, ""
        if clean.startswith("@", pos):
            p = ctx.ws(pos + 1)
            if clean.startswith("(", p):
                close = ctx.parens.get(p)
                if close is None:
                    continue  # unbalanced: cannot trust anything after it
                sens_span, sens_txt, pos = (p, close), clean[p:close], close
            elif clean.startswith("*", p):
                sens_span, sens_txt, pos = (p, p + 1), "(*)", p + 1
            else:
                im = _IDENT.match(clean, p)
                sens_txt, pos = (im.group(), im.end()) if im else ("", p)
        body_start = ctx.ws(pos)
        body_end = ctx.stmt_end(pos)
        if body_end is None:
            continue
        if suffix == "_ff":
            kind = "seq"
        elif suffix == "_latch":
            kind = "latch"
        elif suffix == "_comb":
            kind = "comb"
        else:
            kind = "seq" if _EDGE.search(sens_txt) else "comb"
        yield {
            "kind": kind, "start": m.start(), "body": (body_start, body_end), "sens": sens_span,
            "explicit_list": suffix is None and sens_span is not None and "*" not in sens_txt and kind == "comb",
        }


# --------------------------------------------------------------------------- the linter
def lint(source):
    clean, suppress, nl = _scan(source)
    ctx = _Ctx(clean)

    def line_of(off):
        return bisect_left(nl, off) + 1

    out = []
    for b in _blocks(clean, ctx):
        s, e = b["body"]
        body = clean[s:e]
        if b["kind"] == "seq":
            for off, kind in _assign_ops(clean, s, e):
                if kind in ("blocking", "compound"):
                    out.append(Violation("SEQ_BLOCKING", "error", line_of(off), RULES["SEQ_BLOCKING"],
                                         offset=off if kind == "blocking" else None))
            if not _RESET.search(body):
                out.append(Violation("NO_RESET", "warning", line_of(b["start"]), RULES["NO_RESET"]))
        elif b["kind"] == "comb":
            for off, kind in _assign_ops(clean, s, e):
                if kind == "nonblocking":
                    out.append(Violation("COMB_NONBLOCKING", "error", line_of(off), RULES["COMB_NONBLOCKING"], offset=off))
            i = bisect_left(ctx.case_starts, s)
            while i < len(ctx.cases) and ctx.cases[i][0] < e:
                cs, ce, has_default = ctx.cases[i]
                if ce <= e and not has_default:
                    out.append(Violation("CASE_NO_DEFAULT", "error", line_of(cs), RULES["CASE_NO_DEFAULT"]))
                i += 1
            if b["explicit_list"]:
                out.append(Violation("SENS_LIST", "warning", line_of(b["start"]), RULES["SENS_LIST"], span=b["sens"]))
            n_if, n_else = len(re.findall(r"\bif\b", body)), len(re.findall(r"\belse\b", body))
            if n_if > n_else:
                first_if = re.search(r"\bif\b", body).start()
                # any assignment (either operator) before the first `if` counts as a default value
                if not any(True for _ in _assign_ops(clean, s, s + first_if)):
                    out.append(Violation("LATCH_RISK", "warning", line_of(s + first_if), RULES["LATCH_RISK"]))
        # kind == "latch": always_latch legitimately uses <= and implicit memory; nothing to flag
    out = [v for v in out if not ({v.rule, "ALL"} & suppress.get(v.line, set()))]
    out.sort(key=lambda v: (v.line, v.rule))
    return out
