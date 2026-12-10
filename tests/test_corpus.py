"""False-positive / false-negative check on realistic, idiomatic RTL (written independently of the linter)."""
import re
import unittest

from rtllint import lint

FSM = """
module fsm #(parameter W = 8) (
    input  wire clk, input wire rst_n, input wire start, input wire done,
    output reg  busy, output reg [W-1:0] cnt
);
    localparam IDLE = 2'd0, RUN = 2'd1, FIN = 2'd2;
    reg [1:0] state, next;

    always @(posedge clk or negedge rst_n) begin : seq
        if (!rst_n) state <= IDLE;
        else        state <= next;
    end

    always @(*) begin : comb
        next = state;
        busy = 1'b0;
        case (state)
            IDLE: if (start) next = RUN;
            RUN:  begin busy = 1'b1; if (done) next = FIN; end
            FIN:  next = IDLE;
            default: next = IDLE;
        endcase
    end

    always @(posedge clk) begin
        if (!rst_n) cnt <= {W{1'b0}};
        else if (busy) cnt <= cnt + 1'b1;
    end
endmodule
"""

FIFO = """
module fifo #(parameter DEPTH = 16, parameter AW = 4) (
    input  wire clk, input wire rst, input wire wr, input wire rd,
    input  wire [7:0] din, output wire [7:0] dout, output wire full, output wire empty
);
    reg [7:0] mem [0:DEPTH-1];
    reg [AW:0] wptr, rptr;
    integer i;
    assign full  = (wptr[AW] != rptr[AW]) && (wptr[AW-1:0] == rptr[AW-1:0]);
    assign empty = (wptr == rptr);
    assign dout  = mem[rptr[AW-1:0]];

    always @(posedge clk) begin
        if (rst) begin
            wptr <= 0;
            rptr <= 0;
            for (i = 0; i < DEPTH; i = i + 1) mem[i] <= 8'd0;
        end else begin
            if (wr && !full) begin
                mem[wptr[AW-1:0]] <= din;
                wptr <= wptr + 1;
            end
            if (rd && !empty) rptr <= rptr + 1;
        end
    end
endmodule
"""

UART_TX = """
module uart_tx (input clk, input reset, input [7:0] data, input send, output reg tx, output reg ready);
    reg [3:0] bit_idx;
    reg [9:0] shreg;
    always_ff @(posedge clk) begin
        if (reset) begin
            tx <= 1'b1; ready <= 1'b1; bit_idx <= 4'd0; shreg <= 10'h3FF;
        end else if (ready && send) begin
            shreg <= {1'b1, data, 1'b0};
            ready <= 1'b0;
            bit_idx <= 4'd0;
        end else if (!ready) begin
            tx <= shreg[0];
            shreg <= {1'b1, shreg[9:1]};
            bit_idx <= bit_idx + 4'd1;
            if (bit_idx == 4'd9) ready <= 1'b1;
        end
    end
endmodule
"""

ALU = """
module alu (input [3:0] op, input signed [15:0] a, input signed [15:0] b, output reg signed [15:0] y, output reg zero);
    always_comb begin
        y = 16'sd0;
        casez (op)
            4'b0000: y = a + b;
            4'b0001: y = a - b;
            4'b0010: y = a & b;
            4'b0011: y = a | b;
            4'b01??: y = a <<< b[3:0];
            4'b1000: y = (a <= b) ? 16'sd1 : 16'sd0;
            default: y = 16'sd0;
        endcase
        zero = (y == 16'sd0);
    end
endmodule
"""

PIPE_NO_RESET = """
module pipe (input clk, input [7:0] d, output reg [7:0] q1, q2);
    always @(posedge clk) begin
        q1 <= d;
        q2 <= q1;
    end
endmodule
"""

GENERATE = """
module gen #(parameter N = 4) (input clk, input rst_n, input [N-1:0] d, output reg [N-1:0] q);
    genvar g;
    generate
        for (g = 0; g < N; g = g + 1) begin : bits
            always @(posedge clk or negedge rst_n)
                if (!rst_n) q[g] <= 1'b0;
                else        q[g] <= d[g];
        end
    endgenerate
    function [3:0] popcount (input [N-1:0] v);
        integer k;
        begin
            popcount = 4'd0;
            for (k = 0; k < N; k = k + 1) popcount = popcount + v[k];
        end
    endfunction
    initial begin q = 0; end
endmodule
"""

TESTBENCH = """
`timescale 1ns/1ps
module tb;
    reg clk = 0, rst = 1;
    wire [7:0] dout;
    always #5 clk = ~clk;
    initial begin
        $display("start: a = b <= c // not code");
        #20 rst = 0;
        repeat (10) @(posedge clk);
        $finish;
    end
endmodule
"""

CLEAN = {"fsm": FSM, "fifo": FIFO, "uart_tx": UART_TX, "alu": ALU, "generate": GENERATE, "testbench": TESTBENCH}


def rules(src):
    return [(v.rule) for v in lint(src)]


class RealisticCleanCode(unittest.TestCase):
    def test_idiomatic_designs_have_no_errors(self):
        for name, src in CLEAN.items():
            errs = [v for v in lint(src) if v.severity == "error"]
            self.assertEqual(errs, [], f"{name}: {[(v.line, v.rule) for v in errs]}")

    def test_idiomatic_designs_have_no_warnings_either(self):
        for name, src in CLEAN.items():
            self.assertEqual(rules(src), [], name)

    def test_pipeline_without_reset_gets_only_the_intentional_warning(self):
        self.assertEqual(rules(PIPE_NO_RESET), ["NO_RESET"])


def inject(src, old, new, count=1):
    assert src.count(old) >= count, (old, src.count(old))
    return src.replace(old, new, count)


class RealisticBugs(unittest.TestCase):
    """One injected bug per design; the linter must find exactly it, on the right line."""

    def line_of(self, src, needle):
        return src[: src.index(needle)].count("\n") + 1

    def check(self, src, expect_rule, needle, expect_count=1):
        v = [x for x in lint(src) if x.severity == "error" or x.rule == expect_rule]
        self.assertEqual([x.rule for x in v], [expect_rule] * expect_count, [(x.line, x.rule) for x in v])
        self.assertEqual(v[0].line, self.line_of(src, needle))

    def test_fsm_state_register_blocking(self):
        bad = inject(FSM, "else        state <= next;", "else        state = next;")
        self.check(bad, "SEQ_BLOCKING", "state = next")

    def test_fsm_next_state_nonblocking_in_comb(self):
        bad = inject(FSM, "FIN:  next = IDLE;", "FIN:  next <= IDLE;")
        self.check(bad, "COMB_NONBLOCKING", "next <= IDLE")

    def test_fsm_missing_default(self):
        bad = inject(FSM, "            default: next = IDLE;\n", "")
        self.check(bad, "CASE_NO_DEFAULT", "case (state)")

    def test_fifo_pointer_blocking_in_nested_if(self):
        bad = inject(FIFO, "if (rd && !empty) rptr <= rptr + 1;", "if (rd && !empty) rptr = rptr + 1;")
        self.check(bad, "SEQ_BLOCKING", "rptr = rptr + 1")

    def test_uart_shift_register_blocking_in_else_if_chain(self):
        bad = inject(UART_TX, "shreg <= {1'b1, shreg[9:1]};", "shreg = {1'b1, shreg[9:1]};")
        self.check(bad, "SEQ_BLOCKING", "shreg = {1'b1")

    def test_alu_nonblocking_assign_inside_casez(self):
        bad = inject(ALU, "4'b0011: y = a | b;", "4'b0011: y <= a | b;")
        self.check(bad, "COMB_NONBLOCKING", "y <= a | b")

    def test_alu_missing_default_in_casez(self):
        bad = inject(ALU, "            default: y = 16'sd0;\n", "")
        self.check(bad, "CASE_NO_DEFAULT", "casez (op)")

    def test_generate_loop_blocking(self):
        bad = inject(GENERATE, "else        q[g] <= d[g];", "else        q[g] = d[g];")
        self.check(bad, "SEQ_BLOCKING", "q[g] = d[g]")

    def test_mutation_every_nonblocking_flipped_is_caught_exactly_once(self):
        """Flip each `<=` to `=` one at a time in designs whose only `<=` are clocked assignments."""
        total = 0
        for name, src in (("uart_tx", UART_TX), ("fifo", FIFO), ("generate", GENERATE), ("fsm_seq_only", FSM)):
            for m in re.finditer(r"<=", src):
                line = src[src.rfind("\n", 0, m.start()) + 1: src.find("\n", m.start())]
                if "next" in line or "busy" in line:
                    continue  # those live in the combinational block of the FSM; a different rule applies
                mutated = src[: m.start()] + "=" + src[m.end():]
                errs = [v for v in lint(mutated) if v.severity == "error"]
                self.assertEqual([v.rule for v in errs], ["SEQ_BLOCKING"], f"{name}: {line.strip()}")
                self.assertEqual(errs[0].line, src[: m.start()].count("\n") + 1)
                total += 1
        self.assertGreaterEqual(total, 15)


if __name__ == "__main__":
    unittest.main()
