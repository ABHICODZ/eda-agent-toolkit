import os
import unittest

from rtllint import lint, repair_loop
from rtllint.lint import strip_comments

EX = os.path.join(os.path.dirname(__file__), "..", "examples")


def rules(src):
    return [v.rule for v in lint(src)]


def read(name):
    with open(os.path.join(EX, name)) as f:
        return f.read()


class LintTests(unittest.TestCase):
    def test_clean_file_has_no_violations(self):
        self.assertEqual(lint(read("good_counter.v")), [])

    def test_blocking_in_clocked_block(self):
        src = "module m(input clk, input rst, output reg q);\nalways @(posedge clk) if (rst) q = 0; else q = ~q;\nendmodule"
        self.assertEqual(rules(src), ["SEQ_BLOCKING", "SEQ_BLOCKING"])

    def test_nonblocking_in_comb_block(self):
        src = "module m(input a, output reg y);\nalways @(*) begin\n y <= a;\nend\nendmodule"
        v = lint(src)
        self.assertEqual([x.rule for x in v], ["COMB_NONBLOCKING"])
        self.assertEqual(v[0].line, 3)

    def test_comparison_le_is_not_an_assignment(self):
        src = "module m(input [3:0] a, output reg y);\nalways @(*) begin\n y = 0;\n if (a <= 4'd3) y = 1;\n end\nendmodule"
        self.assertEqual(rules(src), [])

    def test_for_loop_header_in_clocked_block_is_ignored(self):
        src = ("module m(input clk, input rst, output reg [3:0] q);\ninteger i;\n"
               "always @(posedge clk) begin\n if (rst) q <= 0; else\n for (i = 0; i < 4; i = i + 1) q[i] <= 1'b1;\nend\nendmodule")
        self.assertEqual(rules(src), [])

    def test_case_without_default_only_in_comb(self):
        comb = "module m(input [1:0] s, output reg y);\nalways @(*) begin\n case (s)\n 0: y = 0;\n 1: y = 1;\n endcase\nend\nendmodule"
        self.assertIn("CASE_NO_DEFAULT", rules(comb))
        with_default = comb.replace("1: y = 1;", "1: y = 1;\n default: y = 0;")
        self.assertNotIn("CASE_NO_DEFAULT", rules(with_default))

    def test_explicit_sensitivity_list(self):
        src = "module m(input a, b, output reg y);\nalways @(a or b) begin\n y = a & b;\nend\nendmodule"
        self.assertEqual(rules(src), ["SENS_LIST"])
        self.assertNotIn("SENS_LIST", rules(src.replace("@(a or b)", "@(*)")))

    def test_missing_reset_warning(self):
        src = "module m(input clk, input d, output reg q);\nalways @(posedge clk) q <= d;\nendmodule"
        self.assertEqual(rules(src), ["NO_RESET"])

    def test_latch_risk_and_default_assignment_exemption(self):
        latchy = "module m(input a, output reg y);\nalways @(*) begin\n if (a) y = 1;\nend\nendmodule"
        self.assertIn("LATCH_RISK", rules(latchy))
        safe = latchy.replace(" if (a)", " y = 0;\n if (a)")
        self.assertNotIn("LATCH_RISK", rules(safe))

    def test_comments_are_ignored_and_lines_preserved(self):
        src = "// always @(posedge clk) q = 1;\n/* always @(*) y <= 1; */\nmodule m; endmodule"
        self.assertEqual(rules(src), [])
        self.assertEqual(len(strip_comments(src)), len(src))
        self.assertEqual(strip_comments(src).count("\n"), src.count("\n"))

    def test_always_ff_and_always_comb(self):
        ff = "module m(input clk, rst, d, output reg q);\nalways_ff @(posedge clk) if (rst) q = 0; else q <= d;\nendmodule"
        self.assertEqual(rules(ff), ["SEQ_BLOCKING"])
        comb = "module m(input a, output reg y);\nalways_comb y <= a;\nendmodule"
        self.assertEqual(rules(comb), ["COMB_NONBLOCKING"])


class RepairTests(unittest.TestCase):
    def test_bad_example_is_partially_repaired_and_remainder_reported(self):
        before = lint(read("bad_counter.v"))
        self.assertEqual(sorted({v.rule for v in before}),
                         ["CASE_NO_DEFAULT", "COMB_NONBLOCKING", "SENS_LIST", "SEQ_BLOCKING"])
        r = repair_loop(read("bad_counter.v"))
        self.assertFalse(r["clean"])  # case-default needs a human/model: must NOT be hidden
        self.assertEqual([v["rule"] for v in r["remaining"]], ["CASE_NO_DEFAULT"])
        self.assertEqual(r["rounds"][0]["violations"], len(before))

    def test_repair_is_idempotent_and_clean_input_untouched(self):
        good = read("good_counter.v")
        r = repair_loop(good)
        self.assertTrue(r["clean"])
        self.assertEqual(r["source"], good)

    def test_fully_fixable_file_becomes_clean(self):
        src = "module m(input clk, input rst, input d, output reg q);\nalways @(posedge clk) if (rst) q = 0; else q = d;\nendmodule"
        r = repair_loop(src)
        self.assertTrue(r["clean"])
        self.assertIn("q <= d", r["source"])

    def test_no_progress_stops(self):
        calls = []

        def noop(source, violations):
            calls.append(1)
            return source

        r = repair_loop(read("bad_counter.v"), fixer=noop, max_rounds=5)
        self.assertEqual(len(calls), 1)
        self.assertFalse(r["clean"])


if __name__ == "__main__":
    unittest.main()
