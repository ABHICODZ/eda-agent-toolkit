"""Model back-ends. All expose complete(messages, tool_specs) -> dict.

ScriptedModel / FunctionModel are deterministic and used for tests and demos.
OllamaModel talks to a local Ollama server over HTTP; its response parsing is
unit-tested against canned payloads, but it has NOT been run against a live
model in this repo's test suite.
"""
import json
import urllib.request


class ScriptedModel:
    """Replays a fixed list of responses, one per call."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def complete(self, messages, tool_specs):
        if self.calls >= len(self.responses):
            raise RuntimeError("ScriptedModel ran out of responses")
        out = self.responses[self.calls]
        self.calls += 1
        return out


class FunctionModel:
    """Wraps a policy function(messages, tool_specs) -> response dict."""

    def __init__(self, fn):
        self.fn = fn

    def complete(self, messages, tool_specs):
        return self.fn(messages, tool_specs)


def to_ollama_messages(messages):
    out = []
    for m in messages:
        if "tool_call" in m:
            tc = m["tool_call"]
            out.append({
                "role": "assistant",
                "content": "",
                "tool_calls": [{"function": {"name": tc.get("name"), "arguments": tc.get("arguments")}}],
            })
        elif m["role"] == "tool":
            out.append({"role": "tool", "content": m["content"], "tool_name": m.get("name")})
        else:
            out.append({"role": m["role"], "content": m["content"]})
    return out


def parse_ollama_response(data):
    """Convert an /api/chat JSON payload into the agent's response dict."""
    msg = data.get("message", {})
    calls = msg.get("tool_calls") or []
    if calls:
        fn = calls[0]["function"]
        args = fn.get("arguments")
        if isinstance(args, str):  # some servers return a JSON string
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                pass  # leave as str; the agent will reject it with a clear error
        return {"type": "tool_call", "name": fn.get("name"), "arguments": args}
    return {"type": "final", "content": msg.get("content", "")}


class OllamaModel:
    def __init__(self, model, host="http://localhost:11434", timeout=120, opener=urllib.request.urlopen):
        self.model, self.host, self.timeout, self._open = model, host, timeout, opener

    def complete(self, messages, tool_specs):
        body = {
            "model": self.model,
            "messages": to_ollama_messages(messages),
            "tools": [{"type": "function", "function": s} for s in tool_specs],
            "stream": False,
        }
        req = urllib.request.Request(
            f"{self.host}/api/chat",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        with self._open(req, timeout=self.timeout) as resp:
            return parse_ollama_response(json.load(resp))
