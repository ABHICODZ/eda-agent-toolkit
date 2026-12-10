import io
import json
import unittest

from toolagent.agent import Agent, Tool
from toolagent.models import ScriptedModel, OllamaModel, parse_ollama_response, to_ollama_messages
from toolagent.schema import validate

ADD = Tool("add", "add", {"type": "object", "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
                          "required": ["a", "b"], "additionalProperties": False}, lambda a, b: a + b)


def call(name, **args):
    return {"type": "tool_call", "name": name, "arguments": args}


class SchemaTests(unittest.TestCase):
    def test_valid_and_invalid(self):
        s = ADD.parameters
        self.assertEqual(validate({"a": 1, "b": 2}, s), [])
        self.assertTrue(validate({"a": "1", "b": 2}, s))
        self.assertTrue(validate({"a": 1}, s))
        self.assertTrue(validate({"a": 1, "b": 2, "c": 3}, s))

    def test_bool_is_not_integer(self):
        self.assertTrue(validate(True, {"type": "integer"}))

    def test_enum_range_array(self):
        self.assertTrue(validate("x", {"type": "string", "enum": ["a"]}))
        self.assertTrue(validate(11, {"type": "integer", "maximum": 10}))
        self.assertTrue(validate([1, "x"], {"type": "array", "items": {"type": "integer"}}))


class AgentTests(unittest.TestCase):
    def test_happy_path(self):
        m = ScriptedModel([call("add", a=2, b=3), {"type": "final", "content": "5"}])
        r = Agent(m, [ADD]).run("2+3")
        self.assertEqual((r.status, r.answer, r.steps), ("ok", "5", 2))
        self.assertEqual(r.tools_called(), ["add"])

    def test_invalid_args_are_fed_back_then_recover(self):
        m = ScriptedModel([call("add", a="2", b=3), call("add", a=2, b=3), {"type": "final", "content": "5"}])
        r = Agent(m, [ADD]).run("x")
        self.assertEqual(r.status, "ok")
        self.assertEqual([e["event"] for e in r.trace], ["invalid_call", "tool_ok", "final"])

    def test_invalid_calls_exhausted(self):
        m = ScriptedModel([call("add", a="x", b=1)] * 5)
        r = Agent(m, [ADD], max_invalid_calls=2).run("x")
        self.assertEqual(r.status, "invalid_calls_exhausted")

    def test_unknown_and_disallowed_tool(self):
        m = ScriptedModel([call("nope"), call("add", a=1, b=1), {"type": "final", "content": "ok"}])
        r = Agent(m, [ADD], allowed=[]).run("x")
        self.assertEqual(r.trace[0]["event"], "invalid_call")
        self.assertIn("unknown tool", r.trace[0]["error"])
        r2 = Agent(ScriptedModel([call("add", a=1, b=1)] * 4), [ADD], allowed=[]).run("x")
        self.assertIn("not permitted", r2.trace[0]["error"])

    def test_tool_exception_becomes_observation(self):
        boom = Tool("boom", "b", {"type": "object", "properties": {}}, lambda: 1 / 0)
        m = ScriptedModel([call("boom"), {"type": "final", "content": "handled"}])
        r = Agent(m, [boom]).run("x")
        self.assertEqual(r.status, "ok")
        self.assertEqual(r.trace[0]["event"], "tool_error")

    def test_max_steps(self):
        m = ScriptedModel([call("add", a=1, b=1)] * 10)
        self.assertEqual(Agent(m, [ADD], max_steps=3).run("x").status, "max_steps")


class OllamaTests(unittest.TestCase):
    def test_parse_tool_call_and_final(self):
        tc = {"message": {"tool_calls": [{"function": {"name": "add", "arguments": {"a": 1, "b": 2}}}]}}
        self.assertEqual(parse_ollama_response(tc), {"type": "tool_call", "name": "add", "arguments": {"a": 1, "b": 2}})
        self.assertEqual(parse_ollama_response({"message": {"content": "hi"}}), {"type": "final", "content": "hi"})

    def test_string_arguments_are_decoded(self):
        d = {"message": {"tool_calls": [{"function": {"name": "add", "arguments": '{"a": 1, "b": 2}'}}]}}
        self.assertEqual(parse_ollama_response(d)["arguments"], {"a": 1, "b": 2})

    def test_message_conversion(self):
        msgs = [{"role": "user", "content": "q"}, {"role": "assistant", "tool_call": call("add", a=1, b=2)},
                {"role": "tool", "name": "add", "content": "3"}]
        out = to_ollama_messages(msgs)
        self.assertEqual(out[1]["tool_calls"][0]["function"]["name"], "add")
        self.assertEqual(out[2]["tool_name"], "add")

    def test_complete_with_fake_transport(self):
        seen = {}

        class Resp(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *a): pass

        def fake_open(req, timeout):
            seen["body"] = json.loads(req.data)
            return Resp(json.dumps({"message": {"content": "done"}}).encode())

        out = OllamaModel("m", opener=fake_open).complete([{"role": "user", "content": "q"}], [ADD.spec()])
        self.assertEqual(out, {"type": "final", "content": "done"})
        self.assertFalse(seen["body"]["stream"])
        self.assertEqual(seen["body"]["tools"][0]["function"]["name"], "add")


if __name__ == "__main__":
    unittest.main()
