# eda-agent-toolkit

Small, dependency-free (Python stdlib only) building blocks for **reliable LLM agents that assist hardware engineers**:
a tool-calling agent loop, an RTL (Verilog) design-rule checker with a checker-in-the-loop repair cycle, an evaluation
harness, and an MCP server that exposes the checker to any MCP client.

```
python3 -m unittest discover -s tests -t .     # 36 tests
python3 -m agenteval.demo                       # eval harness demo
python3 -m mcp_server.server                    # MCP server on stdio
```

## Components

| Package | What it does |
|---|---|
| `toolagent` | Agent loop: the model proposes a tool call, the code validates it against a JSON schema, runs it, and feeds back the result *or the error*. Bounded steps, bounded invalid-call retries, tool allow-list, full trace. Back-ends: scripted/function models (tests) and an Ollama HTTP adapter. |
| `rtllint` | Heuristic Verilog lint for `always` blocks (6 rules: blocking vs nonblocking misuse, case without default, explicit sensitivity list, missing reset, latch risk) plus `repair_loop`: lint -> fix -> re-lint until clean or no progress. Unfixed violations are always reported, never hidden. |
| `agenteval` | Runs a task suite against any agent; checkers (exact / contains / regex / tool_called / all); pass rate with a Wilson 95% interval; failure categories; run-to-run regression diff. |
| `mcp_server` | Minimal MCP server (JSON-RPC 2.0 over stdio): `initialize`, `tools/list`, `tools/call`, `ping`. Exposes `lint_verilog`, `autofix_verilog`, `list_rules`. |

## What is and isn't verified (read this)

- **Verified by the test suite:** schema validation, agent loop behaviour (retry, exhaustion, unknown/disallowed tools,
  tool exceptions, step limit), every lint rule on positive and negative cases, repair idempotence and no-progress
  stopping, Wilson interval against known values, the MCP handlers, and a real subprocess stdio MCP session.
- **Not verified:** behaviour with a live LLM. The Ollama adapter's request building and response parsing are tested
  against canned payloads only. The demo in `agenteval/demo.py` compares two *scripted policies*, not language models,
  so its numbers show what the harness measures, not how any model performs.
- `rule_based_fix` is a deterministic reference fixer, not an LLM. It safely repairs 3 of the 6 rules
  (`SEQ_BLOCKING`, `COMB_NONBLOCKING`, `SENS_LIST`); the rest are left for a model or an engineer.

## Known limitations of the linter

Text-level heuristics, not a parser: no preprocessor/macros, no `generate` blocks, no cross-module analysis;
`LATCH_RISK` is a coarse if/else count; nested `case` default detection is approximate. Treat it as a first-pass
filter for an agent, not a sign-off tool.

## Next steps

Run the eval harness against a real local model (Ollama) with a larger task set and report the measured pass rate
and failure mix; add a parser-backed rule set; let an LLM propose fixes for the remaining rules and measure whether
`repair_loop` clears them.
