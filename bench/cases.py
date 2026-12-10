"""Deterministic benchmark: clean Verilog templates + injected rule violations.

Each case has a known-clean reference, so we can check not only that the lint passes
but that the fixer kept the original assignments (a proxy for "didn't change the logic").
This is a small synthetic benchmark (templates x mutations), not a real-world corpus.
"""
import re

COUNTER = """module counter (input clk, input rst_n, input en, output reg [7:0] q);
    always @(posedge clk) begin
        if (!rst_n) q {SEQ} 8'd0;
        else if (en) q {SEQ} q + 8'd1;
    end
endmodule
"""

SHIFT = """module shreg (input clk, input rst_n, input d, output reg [3:0] sr);
    always @(posedge clk) begin
        if (!rst_n) sr {SEQ} 4'd0;
        else sr {SEQ} {{sr[2:0], d}};
    end
endmodule
"""

ADDER = """module radd (input clk, input rst_n, input [7:0] a, input [7:0] b, output reg [8:0] s);
    always @(posedge clk) begin
        if (!rst_n) s {SEQ} 9'd0;
        else s {SEQ} a + b;
    end
endmodule
"""

MUX = """module mux4 (input [1:0] sel, input [7:0] a, input [7:0] b, input [7:0] c, input [7:0] d, output reg [7:0] y);
    always {SENS} begin
        case (sel)
            2'd0: y {COMB} a;
            2'd1: y {COMB} b;
            2'd2: y {COMB} c;
            {LAST}
        endcase
    end
endmodule
"""

CMP = """module cmp (input [7:0] a, input [7:0] b, output reg lt, output reg eq);
    always {SENS} begin
        lt {COMB} 1'b0;
        eq {COMB} 1'b0;
        if (a < b) lt {COMB} 1'b1;
        else if (a == b) eq {COMB} 1'b1;
    end
endmodule
"""

GOOD = {"SEQ": "<=", "COMB": "=", "SENS": "@(*)", "LAST": "default: y = d;"}


def render(template, **over):
    vals = {**GOOD, **over}
    return template.format(**{k: vals.get(k, "") for k in ("SEQ", "COMB", "SENS", "LAST")})


def build_cases():
    cases = []

    def add(name, template, **bad):
        cases.append({"name": name, "broken": render(template, **bad), "reference": render(template),
                      "kind": "+".join(sorted(bad))})

    add("counter_seq_blocking", COUNTER, SEQ="=")
    add("shreg_seq_blocking", SHIFT, SEQ="=")
    add("adder_seq_blocking", ADDER, SEQ="=")
    add("mux_comb_nonblocking", MUX, COMB="<=")
    add("cmp_comb_nonblocking", CMP, COMB="<=")
    add("mux_sens_list", MUX, SENS="@(sel or a or b or c or d)")
    add("cmp_sens_list", CMP, SENS="@(a or b)")
    add("mux_no_default", MUX, LAST="2'd3: y = d;")
    add("mux_no_default_nba", MUX, LAST="2'd3: y <= d;", COMB="<=")
    add("mux_sens_and_nba", MUX, SENS="@(sel or a or b or c or d)", COMB="<=")
    add("cmp_sens_and_nba", CMP, SENS="@(a or b)", COMB="<=")
    add("mux_three_faults", MUX, SENS="@(sel or a or b or c or d)", COMB="<=", LAST="2'd3: y <= d;")
    return cases


ASSIGN = re.compile(r"([A-Za-z_]\w*(?:\[[^\]]*\])?)\s*<?=\s*([^;]+);")


def _norm_rhs(rhs):
    r = re.sub(r"\s+", "", rhs)
    while r.startswith("(") and r.endswith(")"):  # drop redundant outer parentheses
        depth = 0
        for i, ch in enumerate(r):
            depth += ch == "("
            depth -= ch == ")"
            if depth == 0 and i < len(r) - 1:
                return r  # the first '(' closes before the end: not a single wrapper
        r = r[1:-1]
    return r


def assignments(src):
    """Set of (lhs, rhs) pairs, whitespace-normalised, ignoring = vs <=."""
    code = re.sub(r"//[^\n]*", "", src)
    return {(l.strip(), _norm_rhs(r)) for l, r in ASSIGN.findall(code)}


def header(src):
    """Module header text up to the first ');' (name + ports), whitespace-normalised."""
    m = re.search(r"module\b.*?\)\s*;", src, flags=re.S)
    return re.sub(r"\s+", "", m.group(0)) if m else None


def preserved(reference, fixed):
    """Same module header and every original assignment is still present."""
    return header(reference) == header(fixed) and assignments(reference) <= assignments(fixed)
