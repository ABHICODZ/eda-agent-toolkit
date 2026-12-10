"""Tool-calling agent loop with schema validation, retries, and a full trace.

The model never executes anything. It emits a structured request
({"type": "tool_call", "name": ..., "arguments": {...}}) or a final answer
({"type": "final", "content": ...}). This loop validates the request against
the tool's JSON schema, runs the tool in ordinary Python, and feeds the result
(or the validation error) back to the model.
"""
import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from .schema import validate


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict  # JSON schema for the arguments object
    fn: Callable[..., Any]

    def spec(self):
        return {"name": self.name, "description": self.description, "parameters": self.parameters}


@dataclass
class RunResult:
    answer: Optional[str]
    status: str  # ok | max_steps | invalid_calls_exhausted
    steps: int
    trace: list = field(default_factory=list)
    elapsed_s: float = 0.0

    def tools_called(self):
        return [e["tool"] for e in self.trace if e["event"] == "tool_ok"]


class Agent:
    def __init__(self, model, tools, max_steps=8, max_invalid_calls=2, allowed=None):
        self.model = model
        self.tools = {t.name: t for t in tools}
        self.max_steps = max_steps
        self.max_invalid_calls = max_invalid_calls
        self.allowed = set(allowed) if allowed is not None else None

    def _check_call(self, out):
        """Return an error string if the model's tool call is unusable, else None."""
        name, args = out.get("name"), out.get("arguments")
        tool = self.tools.get(name) if isinstance(name, str) else None
        if tool is None:
            return f"unknown tool '{name}'. Available: {sorted(self.tools)}"
        if self.allowed is not None and name not in self.allowed:
            return f"tool '{name}' is not permitted for this task"
        if not isinstance(args, dict):
            return f"arguments must be a JSON object, got {type(args).__name__}"
        errors = validate(args, tool.parameters)
        if errors:
            return "invalid arguments: " + "; ".join(errors)
        return None

    def run(self, task):
        t0 = time.perf_counter()
        messages = [{"role": "user", "content": task}]
        specs = [t.spec() for t in self.tools.values()]
        trace, invalid = [], 0

        def done(answer, status, steps):
            return RunResult(answer, status, steps, trace, time.perf_counter() - t0)

        for step in range(1, self.max_steps + 1):
            out = self.model.complete(messages, specs)
            if not isinstance(out, dict) or out.get("type") not in ("final", "tool_call"):
                invalid += 1
                err = "model output must be a dict with type 'final' or 'tool_call', got " + repr(out)[:80]
                trace.append({"event": "invalid_call", "step": step, "tool": None, "error": err})
                messages.append({"role": "assistant", "content": repr(out)[:200]})
                messages.append({"role": "user", "content": "Invalid reply: " + err})
                if invalid > self.max_invalid_calls:
                    return done(None, "invalid_calls_exhausted", step)
                continue
            if out.get("type") == "final":
                trace.append({"event": "final", "step": step})
                return done(out.get("content"), "ok", step)

            messages.append({"role": "assistant", "tool_call": out})
            err = self._check_call(out)
            if err:
                invalid += 1
                trace.append({"event": "invalid_call", "step": step, "tool": out.get("name"), "error": err})
                messages.append({"role": "tool", "name": out.get("name"), "content": json.dumps({"error": err})})
                if invalid > self.max_invalid_calls:
                    return done(None, "invalid_calls_exhausted", step)
                continue

            tool = self.tools[out["name"]]
            try:
                result = tool.fn(**out["arguments"])
                trace.append({"event": "tool_ok", "step": step, "tool": tool.name, "arguments": out["arguments"]})
                content = json.dumps(result, default=str)
            except Exception as exc:  # tool bugs are observations, not crashes
                trace.append({"event": "tool_error", "step": step, "tool": tool.name, "error": repr(exc)})
                content = json.dumps({"error": repr(exc)})
            messages.append({"role": "tool", "name": tool.name, "content": content})

        return done(None, "max_steps", self.max_steps)
