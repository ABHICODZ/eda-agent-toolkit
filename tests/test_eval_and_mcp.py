import json
import os
import subprocess
import sys
import unittest

from agenteval.core import Task, run_suite, metrics, compare, wilson_interval, check_answer
from agenteval import demo
from toolagent.agent import Agent, Tool
from toolagent.models import ScriptedModel
from toolagent.tools import rtl_tools
from mcp_server.server import handle

ROOT = os.path.join(os.path.dirname(__file__), "..")


class FakeRun:
    def __init__(self, answer, trace=()):
        self.answer, self.trace = answer, list(trace)


class CheckTests(unittest.TestCase):
    def test_check_types(self):
        r = FakeRun("The Answer is 42", [{"event": "tool_ok", "tool": "add"}])
        self.assertTrue(check_answer({"type": "contains", "value": "answer is 42"}, r))
        self.assertTrue(check_answer({"type": "regex", "value": r"\d{2}"}, r))
        self.assertTrue(check_answer({"type": "tool_called", "name": "add"}, r))
        self.assertTrue(check_answer({"type": "tool_not_called", "name": "lint"}, r))
        self.assertFalse(check_answer({"type": "exact", "value": "42"}, r))
        self.assertTrue(check_answer({"type": "all", "checks": [{"type": "contains", "value": "42"}, {"type": "tool_called", "name": "add"}]}, r))
        with self.assertRaises(ValueError):
            check_answer({"type": "bogus"}, r)


class MetricsTests(unittest.TestCase):
    def test_wilson_matches_known_values(self):
        lo, hi = wilson_interval(8, 10)
        self.assertAlmostEqual(lo, 0.490, places=2)
        self.assertAlmostEqual(hi, 0.943, places=2)
        self.assertEqual(wilson_interval(0, 0), (0.0, 1.0))

    def test_crash_is_recorded_not_raised(self):
        class Boom:
            def run(self, p): raise RuntimeError("x")
        res = run_suite([Task("t", "p", {"type": "contains", "value": "a"})], lambda: Boom())
        self.assertEqual(res[0].failure_type, "agent_crash:RuntimeError")

    def test_failure_categories(self):
        add = Tool("add", "a", {"type": "object", "properties": {}}, lambda: 1)
        tasks = [Task("wrong", "p", {"type": "contains", "value": "zzz"}), Task("right", "p", {"type": "contains", "value": "ok"})]
        res = run_suite(tasks, lambda: Agent(ScriptedModel([{"type": "final", "content": "ok"}]), [add]))
        self.assertEqual(metrics(res)["failures"], {"wrong_answer": 1})


class DemoTests(unittest.TestCase):
    def test_careful_beats_sloppy_with_expected_failure_mix(self):
        sloppy = run_suite(demo.TASKS, demo.make_agent(demo.sloppy_policy))
        careful = run_suite(demo.TASKS, demo.make_agent(demo.careful_policy))
        ms, mc = metrics(sloppy), metrics(careful)
        self.assertEqual(mc["pass_rate"], 1.0)
        self.assertLess(ms["pass_rate"], 1.0)
        self.assertIn("invalid_calls_exhausted", ms["failures"])
        self.assertIn("wrong_answer", ms["failures"])  # skipped the linter tool
        diff = compare(sloppy, careful)
        self.assertEqual(diff["regressions"], [])
        self.assertTrue(diff["fixes"])


class AgentWithRtlToolsTests(unittest.TestCase):
    def test_agent_uses_lint_tool(self):
        src = "module m(input clk, input rst, output reg q);\nalways @(posedge clk) if (rst) q = 0; else q = ~q;\nendmodule"
        m = ScriptedModel([{"type": "tool_call", "name": "lint_verilog", "arguments": {"source": src}},
                           {"type": "final", "content": "2 errors"}])
        r = Agent(m, rtl_tools()).run("lint")
        self.assertEqual(r.status, "ok")
        self.assertEqual(r.tools_called(), ["lint_verilog"])


class McpTests(unittest.TestCase):
    def test_handlers(self):
        init = handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init["result"]["serverInfo"]["name"], "rtl-lint")
        self.assertIsNone(handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        names = [t["name"] for t in handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]]
        self.assertEqual(names, ["lint_verilog", "autofix_verilog", "list_rules"])
        bad = handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "lint_verilog", "arguments": {}}})
        self.assertTrue(bad["result"]["isError"])
        self.assertEqual(handle({"jsonrpc": "2.0", "id": 4, "method": "nope"})["error"]["code"], -32601)
        self.assertEqual(handle({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "x"}})["error"]["code"], -32602)

    def test_real_stdio_session(self):
        src = "module m(input clk, input rst, output reg q);\nalways @(posedge clk) if (rst) q = 0; else q = ~q;\nendmodule"
        lines = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "lint_verilog", "arguments": {"source": src}}},
        ]
        p = subprocess.run([sys.executable, "-m", "mcp_server.server"], input="\n".join(map(json.dumps, lines)) + "\n",
                           capture_output=True, text=True, cwd=ROOT, timeout=30)
        replies = [json.loads(x) for x in p.stdout.strip().splitlines()]
        self.assertEqual([r["id"] for r in replies], [1, 2])  # notification got no reply
        payload = json.loads(replies[1]["result"]["content"][0]["text"])
        self.assertEqual([v["rule"] for v in payload], ["SEQ_BLOCKING", "SEQ_BLOCKING"])


if __name__ == "__main__":
    unittest.main()
