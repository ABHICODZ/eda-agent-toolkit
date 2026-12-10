"""Demo: compare two SCRIPTED stand-in agents on a small suite.

These policies are deterministic functions, not language models. The demo shows
what the harness measures (pass rate, CI, failure categories, regressions);
it says nothing about how any real LLM performs.

Run:  python3 -m agenteval.demo
"""
import json
import re

from toolagent.agent import Agent, Tool
from toolagent.models import FunctionModel
from toolagent.tools import rtl_tools
from .core import Task, run_suite, metrics, compare, report_markdown

ADD = Tool(
    "add", "Add two integers.",
    {"type": "object", "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
     "required": ["a", "b"], "additionalProperties": False},
    lambda a, b: a + b,
)
TOOLS = [ADD] + rtl_tools()

GOOD_V = "module m(input clk, input rst, output reg q);\nalways @(posedge clk) if (rst) q <= 0; else q <= ~q;\nendmodule\n"
BAD_V = "module m(input clk, input rst, output reg q);\nalways @(posedge clk) if (rst) q = 0; else q = ~q;\nendmodule\n"

TASKS = [Task(f"add_{i}", f"What is {a} + {b}? Use the add tool.", {"type": "contains", "value": str(a + b)}, ["math"])
         for i, (a, b) in enumerate([(17, 25), (3, 4), (100, 250), (9, 9), (58, 7), (1, 1)])]
TASKS += [
    Task("lint_bad", "Lint this Verilog and say how many errors it has:\n" + BAD_V,
         {"type": "all", "checks": [{"type": "tool_called", "name": "lint_verilog"}, {"type": "contains", "value": "2"}]}, ["rtl"]),
    Task("lint_good", "Lint this Verilog and say how many errors it has:\n" + GOOD_V,
         {"type": "all", "checks": [{"type": "tool_called", "name": "lint_verilog"}, {"type": "contains", "value": "0"}]}, ["rtl"]),
]


def _last_tool_content(messages):
    tools = [m for m in messages if m["role"] == "tool"]
    return json.loads(tools[-1]["content"]) if tools else None


def careful_policy(messages, specs):
    prompt = messages[0]["content"]
    obs = _last_tool_content(messages)
    if "Verilog" in prompt:
        if obs is None:
            src = prompt.split("errors it has:\n", 1)[1]
            return {"type": "tool_call", "name": "lint_verilog", "arguments": {"source": src}}
        errors = sum(1 for v in obs if v["severity"] == "error")
        return {"type": "final", "content": f"{errors} errors"}
    if obs is None:
        a, b = map(int, re.findall(r"\d+", prompt)[:2])
        return {"type": "tool_call", "name": "add", "arguments": {"a": a, "b": b}}
    return {"type": "final", "content": f"The answer is {obs}"}


def sloppy_policy(messages, specs):
    """Sends numbers as strings; recovers on retry for some tasks only; skips the linter."""
    prompt = messages[0]["content"]
    obs = _last_tool_content(messages)
    if "Verilog" in prompt:
        return {"type": "final", "content": "looks fine, 0 errors"}  # never calls the tool
    nums = re.findall(r"\d+", prompt)[:2]
    errored = isinstance(obs, dict) and "error" in obs
    if obs is None or errored:
        recovers = int(nums[0]) % 2 == 1  # deterministic: odd first operand recovers
        if obs is None or not recovers:
            return {"type": "tool_call", "name": "add", "arguments": {"a": nums[0], "b": nums[1]}}
        return {"type": "tool_call", "name": "add", "arguments": {"a": int(nums[0]), "b": int(nums[1])}}
    return {"type": "final", "content": f"The answer is {obs}"}


def make_agent(policy):
    return lambda: Agent(FunctionModel(policy), TOOLS, max_steps=6, max_invalid_calls=2)


def main():
    base = run_suite(TASKS, make_agent(sloppy_policy))
    new = run_suite(TASKS, make_agent(careful_policy))
    print(report_markdown("sloppy (scripted stand-in)", metrics(base)))
    print()
    print(report_markdown("careful (scripted stand-in)", metrics(new)))
    print()
    print("compare sloppy -> careful:", json.dumps(compare(base, new)))


if __name__ == "__main__":
    main()
