"""Adversarial / 'brutal' tests: hostile input, odd Verilog, fuzzing, model garbage, protocol abuse."""
import importlib.util
import io
import json
import os
import random
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from rtllint import lint, repair_loop, rule_based_fix
from toolagent.agent import Agent, Tool
from toolagent.models import ScriptedModel, parse_ollama_response
from toolagent.schema import validate
from agenteval.core import Task, run_suite, check_answer
from mcp_server.server import handle

ROOT = os.path.join(os.path.dirname(__file__), "..")
PLUGIN = os.path.join(ROOT, "rtl-lint-guard-plugin", "skills", "rtl-lint-guard", "scripts")
HOOK = os.path.join(PLUGIN, "hook.py")
CHECK = os.path.join(PLUGIN, "check.py")
EX = os.path.join(ROOT, "examples")


def rules(src):
    return [v.rule for v in lint(src)]


def run(script, *args, stdin=None, cwd=None):
    return subprocess.run([sys.executable, script, *args], input=stdin, capture_output=True, text=True, timeout=60, cwd=cwd)


def read(p):
    with open(p) as f:
        return f.read()


def write(path, data, mode="w"):
    with open(path, mode) as f:
        f.write(data)


def hook_event(path, tool="Write", **extra):
    return json.dumps({"tool_name": tool, "tool_input": {"file_path": path}, **extra})


# ---------------------------------------------------------------- linter: odd Verilog
class OddVerilog(unittest.TestCase):
    def test_single_statement_if_else_with_begin_end_blocks(self):
        src = "module m(input clk, rst, d, output reg q);\nalways @(posedge clk) if (rst) begin q = 0; end else begin q = d; end\nendmodule"
        self.assertEqual(rules(src).count("SEQ_BLOCKING"), 2)

    def test_single_statement_case_in_clocked_block(self):
        src = ("module m(input clk, input [1:0] s, output reg q, r);\nalways @(posedge clk) case (s)\n"
               " 0: q = 1;\n 1: r = 1;\n default: q = 0;\nendcase\nendmodule")
        self.assertEqual(rules(src).count("SEQ_BLOCKING"), 3)

    def test_shift_assign_is_blocking_not_nonblocking(self):
        seq = "module m(input clk, rst, output reg [3:0] q);\nalways @(posedge clk) begin\n if (rst) q <= 0;\n else q <<= 1;\nend\nendmodule"
        self.assertEqual(rules(seq), ["SEQ_BLOCKING"])
        comb = "module m(input [3:0] a, output reg [3:0] y);\nalways @(*) begin\n y = a;\n y <<= 1;\nend\nendmodule"
        self.assertEqual(rules(comb), [])
        arith = comb.replace("<<=", ">>>=")
        self.assertEqual(rules(arith), [])

    def test_compound_assign_in_clocked_block_flagged_and_never_mangled_by_fix(self):
        src = "module m(input clk, rst, output reg [3:0] q);\nalways @(posedge clk) begin\n if (rst) q <= 0;\n else q += 1;\nend\nendmodule"
        self.assertEqual(rules(src), ["SEQ_BLOCKING"])
        fixed = rule_based_fix(src, lint(src))
        self.assertNotIn("+<=", fixed)
        self.assertIn("q += 1", fixed)  # left alone for a human

    def test_always_latch_nonblocking_is_not_flagged(self):
        src = "module m(input en, d, output reg q);\nalways_latch if (en) q <= d;\nendmodule"
        self.assertEqual(rules(src), [])

    def test_nested_case_defaults_are_tracked_separately(self):
        outer_missing = ("module m(input [1:0] a, b, output reg y);\nalways @(*) begin\n y = 0;\n case (a)\n"
                         " 0: case (b)\n 0: y = 1;\n default: y = 0;\n endcase\n 1: y = 1;\n endcase\nend\nendmodule")
        self.assertEqual(rules(outer_missing), ["CASE_NO_DEFAULT"])
        inner_missing = ("module m(input [1:0] a, b, output reg y);\nalways @(*) begin\n y = 0;\n case (a)\n"
                         " 0: case (b)\n 0: y = 1;\n endcase\n default: y = 0;\n endcase\nend\nendmodule")
        self.assertEqual(rules(inner_missing), ["CASE_NO_DEFAULT"])

    def test_keywords_inside_strings_are_ignored(self):
        src = 'module m(input clk, output reg q);\ninitial $display("always @(posedge clk) q = 1; // x");\nendmodule'
        self.assertEqual(rules(src), [])

    def test_slash_slash_inside_string_does_not_swallow_code(self):
        src = 'module m(input clk, rst, d, output reg q);\nalways @(posedge clk) begin $display("http://x"); if (rst) q <= 0; else q = d; end\nendmodule'
        self.assertEqual(rules(src), ["SEQ_BLOCKING"])

    def test_unterminated_block_comment_hides_the_rest(self):
        src = "module m(input clk, d, output reg q);\n/* never closed\nalways @(posedge clk) q = d;\nendmodule"
        self.assertEqual(rules(src), [])

    def test_crlf_line_numbers(self):
        bad = read(os.path.join(EX, "bad_counter.v"))
        self.assertEqual([(v.line, v.rule) for v in lint(bad.replace("\n", "\r\n"))], [(v.line, v.rule) for v in lint(bad)])

    def test_async_and_synchronous_reset_name_variants(self):
        for name in ("arst", "srst", "arst_n", "RST", "Reset", "rstn"):
            src = f"module m(input clk, input {name}, d, output reg q);\nalways @(posedge clk) if ({name}) q <= 0; else q <= d;\nendmodule"
            self.assertNotIn("NO_RESET", rules(src), name)
        src = "module m(input clk, input first, d, output reg q);\nalways @(posedge clk) if (first) q <= 0; else q <= d;\nendmodule"
        self.assertIn("NO_RESET", rules(src))  # 'first' contains 'rst' but is not a reset

    def test_edge_sensitive_with_async_reset_is_clocked(self):
        src = "module m(input clk, rst_n, d, output reg q);\nalways @(posedge clk or negedge rst_n) if (!rst_n) q = 0; else q <= d;\nendmodule"
        self.assertEqual(rules(src), ["SEQ_BLOCKING"])

    def test_comparison_and_ternary_and_concat_are_not_assignments(self):
        src = ("module m(input [3:0] a, b, output reg y, output reg [7:0] z);\nalways @(*) begin\n"
               " y = (a <= b) ? 1'b1 : 1'b0;\n z = {a, b};\n if (a >= b && a != b && a === b) y = 0;\nend\nendmodule")
        self.assertEqual(rules(src), [])

    def test_intra_assignment_delay(self):
        src = "module m(input clk, rst, d, output reg q);\nalways @(posedge clk) if (rst) q <= #1 0; else q <= #1 d;\nendmodule"
        self.assertEqual(rules(src), [])

    def test_unicode_and_tabs(self):
        src = "module m(input clk, rst, d, output reg q); // résumé ✓\n\talways @(posedge clk)\tif (rst) q <= 0; else q = d; // naïve\nendmodule"
        self.assertEqual(rules(src), ["SEQ_BLOCKING"])

    def test_multiple_modules_each_checked(self):
        one = "module a(input clk, rst, d, output reg q);\nalways @(posedge clk) if (rst) q = 0; else q <= d;\nendmodule\n"
        self.assertEqual(rules(one + one.replace("module a", "module b")), ["SEQ_BLOCKING", "SEQ_BLOCKING"])


# ---------------------------------------------------------------- linter: suppression
class Suppression(unittest.TestCase):
    base = "module m(input clk, rst, d, output reg q);\nalways @(posedge clk) begin\n if (rst) q <= 0;\n else q = d;{c}\nend\nendmodule"

    def test_same_line_disable(self):
        self.assertEqual(rules(self.base.format(c=" // rtl-lint-guard: disable=SEQ_BLOCKING")), [])

    def test_wrong_rule_name_does_not_suppress(self):
        self.assertEqual(rules(self.base.format(c=" // rtl-lint-guard: disable=NO_RESET")), ["SEQ_BLOCKING"])

    def test_disable_next_line(self):
        src = "module m(input clk, rst, d, output reg q);\nalways @(posedge clk) begin\n if (rst) q <= 0;\n // rtl-lint-guard: disable-next-line=SEQ_BLOCKING\n else q = d;\nend\nendmodule"
        self.assertEqual(rules(src), [])

    def test_marker_inside_string_does_not_suppress(self):
        src = 'module m(input clk, rst, d, output reg q);\nalways @(posedge clk) begin\n if (rst) q <= 0;\n else q = d; $display("rtl-lint-guard: disable=SEQ_BLOCKING");\nend\nendmodule'
        self.assertEqual(rules(src), ["SEQ_BLOCKING"])


# ---------------------------------------------------------------- linter: fuzz + performance
class FuzzAndPerf(unittest.TestCase):
    def test_every_prefix_of_real_files_lints_without_crashing(self):
        for name in ("bad_counter.v", "good_counter.v"):
            src = read(os.path.join(EX, name))
            for i in range(len(src) + 1):
                lint(src[:i])

    def test_random_mutations_never_crash_or_hang(self):
        rnd = random.Random(1234)
        base = read(os.path.join(EX, "bad_counter.v"))
        junk = ["always @(", "begin", "end", "case (", "endcase", "<=", "=", "((", "))", "/*", "//", '"', "@", "module", "default", "if", "else", "\r", "\x00", "é"]
        t0 = time.perf_counter()
        for _ in range(3000):
            s = list(base)
            for _ in range(rnd.randint(1, 12)):
                pos = rnd.randrange(len(s) + 1)
                if rnd.random() < 0.5:
                    s.insert(pos, rnd.choice(junk))
                elif s:
                    del s[min(pos, len(s) - 1): min(pos, len(s) - 1) + rnd.randint(1, 20)]
            lint("".join(s))
        self.assertLess(time.perf_counter() - t0, 30)

    def test_pure_garbage(self):
        rnd = random.Random(7)
        for _ in range(300):
            lint("".join(chr(rnd.randrange(0, 600)) for _ in range(rnd.randint(0, 400))))
        for s in ("", "\n", "always", "always @", "always @(", "always @(*", "always @(posedge clk) begin", "begin end", "case", "((((", "/*", '"'):
            lint(s)

    def test_large_file_is_fast(self):
        mod = read(os.path.join(EX, "bad_counter.v"))
        big = "\n".join(mod.replace("counter_mux", f"m{i}") for i in range(1500))  # ~1.3 MB, ~9000 violations
        t0 = time.perf_counter()
        n = len(lint(big))
        self.assertGreater(n, 5000)
        self.assertLess(time.perf_counter() - t0, 10)

    def test_pathological_repetition_is_not_quadratic(self):
        for src in ("case " * 20000, "always @(" * 5000, "begin " * 20000, "module m; always @(*) begin " + "case (a) " * 3000):
            t0 = time.perf_counter()
            lint(src)
            self.assertLess(time.perf_counter() - t0, 5, src[:20])


# ---------------------------------------------------------------- repair loop guards
class RepairGuards(unittest.TestCase):
    bad = read(os.path.join(EX, "bad_counter.v"))

    def attempt(self, candidate):
        r = repair_loop(self.bad, fixer=lambda s, v: candidate, max_rounds=3)
        return r

    def test_empty_output_is_not_success(self):
        r = self.attempt("")
        self.assertFalse(r["clean"])
        self.assertEqual(r["source"], self.bad)
        self.assertTrue(r["rejections"])

    def test_non_string_and_garbage_output_rejected(self):
        for cand in (None, 42, ["x"], "I cannot help with that.", "module only_a_header"):
            r = self.attempt(cand)
            self.assertFalse(r["clean"], repr(cand))
            self.assertEqual(r["source"], self.bad, repr(cand))

    def test_dropping_a_module_is_rejected(self):
        r = self.attempt("module other(input a, output b);\nassign b = a;\nendmodule\n")
        self.assertFalse(r["clean"])

    def test_changed_header_is_rejected(self):
        broken_header = self.bad.replace("input  wire       clk,", "input  wire       clk_renamed,")
        r = self.attempt(rule_based_fix(broken_header, lint(broken_header)))
        self.assertFalse(r["clean"])
        self.assertEqual(r["source"], self.bad)

    def test_deleting_logic_is_rejected(self):
        gutted = ("module counter_mux (input wire clk, input wire rst_n, input wire [1:0] sel, input wire [3:0] a, b, c,\n"
                  " output reg [3:0] count, output reg [3:0] y);\nendmodule\n")
        r = self.attempt(gutted)
        self.assertFalse(r["clean"])
        self.assertEqual(r["source"], self.bad)

    def test_legit_mechanical_fix_still_accepted(self):
        r = repair_loop(self.bad)
        self.assertEqual([x["rule"] for x in r["remaining"]], ["CASE_NO_DEFAULT"])
        self.assertEqual(r["rejections"], [])

    def test_fixer_exception_is_reported_not_raised(self):
        def boom(s, v):
            raise RuntimeError("model server down")
        r = repair_loop(self.bad, fixer=boom)
        self.assertFalse(r["clean"])
        self.assertIn("model server down", r["error"])
        self.assertEqual(r["source"], self.bad)

    def test_adding_a_default_branch_is_accepted(self):
        src = "module m(input [1:0] s, input a, b, c, output reg y);\nalways @(*) begin\n case (s)\n 0: y = a;\n 1: y = b;\n 2: y = c;\n endcase\nend\nendmodule\n"
        fixed = src.replace("endcase", "default: y = 1'b0;\n endcase")
        r = repair_loop(src, fixer=lambda s, v: fixed)
        self.assertTrue(r["clean"])
        self.assertEqual(r["source"], fixed)


# ---------------------------------------------------------------- hook
class HookAbuse(unittest.TestCase):
    def ok(self, stdin, **kw):
        r = run(HOOK, stdin=stdin, **kw)
        self.assertNotIn("Traceback", r.stderr, r.stderr)
        return r

    def test_malformed_events_fail_open(self):
        for ev in ('[]', '"x"', '123', 'null', '{}', '{"tool_name": "Write"}', '{"tool_name": "Write", "tool_input": []}',
                   '{"tool_name": "Write", "tool_input": {"file_path": 5}}', '{"tool_name": "Write", "tool_input": {"file_path": null}}',
                   '{"tool_name": ["Write"]}', '{"tool_name": "Write", "tool_input": {"file_path": ["a.v"]}}'):
            self.assertEqual(self.ok(ev).returncode, 0, ev)

    def test_directory_named_like_verilog(self):
        with tempfile.TemporaryDirectory() as d:
            os.mkdir(os.path.join(d, "x.v"))
            self.assertEqual(self.ok(hook_event(os.path.join(d, "x.v"))).returncode, 0)

    def test_binary_garbage_with_verilog_extension(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "g.v")
            write(p, os.urandom(50000), "wb")
            self.assertIn(self.ok(hook_event(p)).returncode, (0, 2))

    def test_unicode_and_space_paths(self):
        with tempfile.TemporaryDirectory() as d:
            sub = os.path.join(d, "my designs é")
            os.mkdir(sub)
            p = os.path.join(sub, "bad file.sv")
            write(p, "module m(input clk, rst, d, output reg q);\nalways @(posedge clk) if (rst) q = 0; else q = d;\nendmodule\n")
            r = self.ok(hook_event(p, "MultiEdit"))
            self.assertEqual(r.returncode, 2)
            self.assertIn("SEQ_BLOCKING", r.stderr)

    def test_relative_path_resolved_against_event_cwd(self):
        with tempfile.TemporaryDirectory() as d:
            write(os.path.join(d, "r.v"), "module m(input clk, rst, d, output reg q);\nalways @(posedge clk) if (rst) q = 0; else q = d;\nendmodule\n")
            r = self.ok(hook_event("r.v", cwd=d), cwd=tempfile.gettempdir())
            self.assertEqual(r.returncode, 2)

    def test_huge_file_is_skipped_quickly_and_does_not_block(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "huge.v")
            write(p, "// pad\n" * 600000 + "module m(input clk, d, output reg q);\nalways @(posedge clk) q = d;\nendmodule\n")
            t0 = time.perf_counter()
            r = self.ok(hook_event(p))
            self.assertLess(time.perf_counter() - t0, 10)
            self.assertEqual(r.returncode, 0)
            self.assertIn("skipp", r.stdout.lower())

    def test_empty_and_whitespace_files_are_clean(self):
        with tempfile.TemporaryDirectory() as d:
            for i, body in enumerate(["", "\n\n  \t\n"]):
                p = os.path.join(d, f"e{i}.v")
                write(p, body)
                r = self.ok(hook_event(p))
                self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))

    def test_internal_linter_crash_fails_open(self):
        spec = importlib.util.spec_from_file_location("hook_under_test", HOOK)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.v")
            write(p, "module m; endmodule\n")
            with mock.patch.object(mod, "lint", side_effect=RuntimeError("boom")):
                code, err, out = mod.evaluate({"tool_name": "Write", "tool_input": {"file_path": p}})
        self.assertEqual(code, 0)
        self.assertIn("boom", json.dumps(out) + err)

    def test_suppression_works_through_hook(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.v")
            write(p, "module m(input clk, rst, d, output reg q);\nalways @(posedge clk) if (rst) q <= 0; else q = d; // rtl-lint-guard: disable=SEQ_BLOCKING\nendmodule\n")
            self.assertEqual(self.ok(hook_event(p)).returncode, 0)


# ---------------------------------------------------------------- check.py CLI
class CheckCliAbuse(unittest.TestCase):
    def test_fix_preserves_crlf_and_foreign_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.v")
            raw = ("// caf\xe9 \r\nmodule m(input clk, rst, d, output reg q);\r\nalways @(posedge clk) if (rst) q = 0; else q = d;\r\nendmodule\r\n").encode("latin-1")
            write(p, raw, "wb")
            r = run(CHECK, p, "--fix")
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(p, "rb") as f:
                out = f.read()
            self.assertIn(b"caf\xe9 \r\n", out)  # non-UTF8 byte untouched, CRLF kept
            self.assertEqual(out.count(b"\r\n"), 4)
            self.assertIn(b"q <= 0", out)

    def test_bad_arguments_and_paths(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(run(CHECK, d).returncode, 2)
            self.assertEqual(run(CHECK, os.path.join(d, "nope.v")).returncode, 2)
            self.assertEqual(run(CHECK, "a.v", "b.v").returncode, 2)
            self.assertEqual(run(CHECK, "--bogus").returncode, 2)
            e = os.path.join(d, "e.v")
            write(e, "")
            self.assertEqual(run(CHECK, e).returncode, 0)
            g = os.path.join(d, "g.v")
            write(g, os.urandom(20000), "wb")
            r = run(CHECK, g)
            self.assertNotIn("Traceback", r.stderr)

    def test_json_output_is_valid_json_with_no_noise(self):
        r = run(CHECK, os.path.join(EX, "bad_counter.v"), "--json")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(len(json.loads(r.stdout)), 6)

    def test_fix_is_idempotent_on_disk(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.v")
            write(p, read(os.path.join(EX, "bad_counter.v")))
            run(CHECK, p, "--fix")
            once = read(p)
            run(CHECK, p, "--fix")
            self.assertEqual(read(p), once)


# ---------------------------------------------------------------- MCP server abuse
class McpAbuse(unittest.TestCase):
    def test_non_object_messages_never_raise(self):
        for msg in (123, "x", None, [], [{"jsonrpc": "2.0", "id": 1, "method": "ping"}], True, 1.5):
            resp = handle(msg)
            self.assertTrue(resp is None or "error" in resp, msg)

    def test_hostile_params(self):
        for params in ("str", 5, [], {"name": ["lint_verilog"]}, {"name": {"a": 1}}, {"name": "lint_verilog", "arguments": []},
                       {"name": "lint_verilog", "arguments": "x"}, {"name": "lint_verilog", "arguments": {"source": 5}},
                       {"name": "lint_verilog", "arguments": {"source": ""}}, {"name": None}):
            resp = handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params})
            self.assertIsNotNone(resp, params)
            self.assertTrue("error" in resp or resp["result"]["isError"], params)

    def test_id_zero_and_string_ids(self):
        self.assertEqual(handle({"jsonrpc": "2.0", "id": 0, "method": "ping"})["id"], 0)
        self.assertEqual(handle({"jsonrpc": "2.0", "id": "abc", "method": "ping"})["id"], "abc")

    def test_large_source_roundtrip(self):
        src = ("module m(input clk, rst, d, output reg q);\nalways @(posedge clk) if (rst) q <= 0; else q = d;\nendmodule\n") * 4000
        resp = handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "lint_verilog", "arguments": {"source": src}}})
        self.assertFalse(resp["result"]["isError"])
        self.assertEqual(len(json.loads(resp["result"]["content"][0]["text"])), 4000)

    def test_stdio_survives_garbage_between_requests(self):
        lines = ['{"jsonrpc":"2.0","id":1,"method":"ping"}', "not json", "123", "[]", '{"jsonrpc":"2.0","id":2,"method":"tools/list"}', "", '{"id":3,"method":"nope"}', '{"jsonrpc":"2.0","id":4,"method":"ping"}']
        p = subprocess.run([sys.executable, "-m", "mcp_server.server"], input="\n".join(lines) + "\n", capture_output=True, text=True, cwd=ROOT, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("Traceback", p.stderr)
        ids = [json.loads(x).get("id") for x in p.stdout.strip().splitlines()]
        self.assertIn(1, ids)
        self.assertIn(2, ids)
        self.assertIn(3, ids)
        self.assertIn(4, ids)

    def test_invalid_utf8_on_stdin_does_not_kill_server(self):
        data = b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n\xff\xfe\x00bad\n{"jsonrpc":"2.0","id":2,"method":"ping"}\n'
        p = subprocess.run([sys.executable, "-m", "mcp_server.server"], input=data, capture_output=True, cwd=ROOT, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr.decode(errors="replace"))
        self.assertIn(b'"id": 2', p.stdout)


# ---------------------------------------------------------------- agent / schema / model garbage
ADD = Tool("add", "add", {"type": "object", "properties": {"a": {"type": "integer"}}, "required": ["a"]}, lambda a: a)


class AgentGarbage(unittest.TestCase):
    def test_garbage_model_outputs_do_not_crash(self):
        for junk in (None, 5, "text", [], {}, {"type": "weird"}, {"type": "tool_call"}, {"type": "tool_call", "name": ["x"], "arguments": {}},
                     {"type": "tool_call", "name": "add", "arguments": "{'a': 1}"}, {"type": "tool_call", "name": "add", "arguments": None}):
            r = Agent(ScriptedModel([junk] * 6), [ADD], max_invalid_calls=2).run("x")
            self.assertEqual(r.status, "invalid_calls_exhausted", repr(junk))

    def test_float_integers_accepted_like_json_schema(self):
        self.assertEqual(validate(2.0, {"type": "integer"}), [])
        self.assertTrue(validate(2.5, {"type": "integer"}))
        self.assertTrue(validate(True, {"type": "number"}))

    def test_schema_type_lists_and_missing_type(self):
        self.assertEqual(validate(None, {"type": ["string", "null"]}), [])
        self.assertEqual(validate("a", {"type": ["string", "null"]}), [])
        self.assertTrue(validate(3, {"type": ["string", "null"]}))
        self.assertEqual(validate(5, {"required": ["a"], "properties": {"a": {"type": "string"}}}), [])
        with self.assertRaises(ValueError):
            validate(1, {"type": "integr"})

    def test_ollama_parse_malformed_payloads(self):
        for data in ({}, {"message": None}, {"message": {"tool_calls": [{}]}}, {"message": {"tool_calls": [{"function": None}]}},
                     {"message": {"tool_calls": []}}, {"message": {"tool_calls": [{"function": {"name": "add", "arguments": "{bad"}}]}}, []):
            out = parse_ollama_response(data) if isinstance(data, dict) else None
            if out is not None:
                self.assertIn(out["type"], ("tool_call", "final"), data)

    def test_tool_returning_unserialisable_object(self):
        weird = Tool("w", "w", {"type": "object", "properties": {}}, lambda: object())
        r = Agent(ScriptedModel([{"type": "tool_call", "name": "w", "arguments": {}}, {"type": "final", "content": "ok"}]), [weird]).run("x")
        self.assertEqual(r.status, "ok")


# ---------------------------------------------------------------- eval harness abuse
class EvalAbuse(unittest.TestCase):
    def factory(self):
        return Agent(ScriptedModel([{"type": "final", "content": "ok"}]), [ADD])

    def test_malformed_check_is_a_failure_not_a_crash(self):
        tasks = [Task("bad", "p", {"type": "contains"}), Task("bad2", "p", {}), Task("good", "p", {"type": "contains", "value": "ok"})]
        res = run_suite(tasks, self.factory)
        self.assertEqual([r.passed for r in res], [False, False, True])
        self.assertTrue(res[0].failure_type.startswith("check_error"))

    def test_invalid_regex_is_a_failure_not_a_crash(self):
        res = run_suite([Task("r", "p", {"type": "regex", "value": "("})], self.factory)
        self.assertTrue(res[0].failure_type.startswith("check_error"))

    def test_duplicate_task_ids_rejected(self):
        with self.assertRaises(ValueError):
            run_suite([Task("a", "p", {"type": "contains", "value": "o"}), Task("a", "q", {"type": "contains", "value": "o"})], self.factory)

    def test_none_answer_with_contains_check(self):
        class R:
            answer, trace = None, []
        self.assertFalse(check_answer({"type": "contains", "value": "x"}, R()))


if __name__ == "__main__":
    unittest.main()
