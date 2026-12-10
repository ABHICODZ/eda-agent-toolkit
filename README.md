# eda-agent-toolkit

Small, dependency-free (Python stdlib only) building blocks for **reliable LLM agents that assist hardware engineers**:
a tool-calling agent loop, an RTL (Verilog) design-rule checker with a checker-in-the-loop repair cycle, an evaluation
harness, and an MCP server that exposes the checker to any MCP client.

```
python3 -m unittest discover -s tests -t .     # 52 tests
python3 -m agenteval.demo                       # eval harness demo
python3 -m mcp_server.server                    # MCP server on stdio
python3 -m bench.run_bench --model phi3 --hybrid   # needs a local Ollama model
```

## Components

| Package | What it does |
|---|---|
| `toolagent` | Agent loop: the model proposes a tool call, the code validates it against a JSON schema, runs it, and feeds back the result *or the error*. Bounded steps, bounded invalid-call retries, tool allow-list, full trace. Back-ends: scripted/function models (tests) and an Ollama HTTP adapter. |
| `rtllint` | Heuristic Verilog lint for `always` blocks (6 rules: blocking vs nonblocking misuse, case without default, explicit sensitivity list, missing reset, latch risk) plus `repair_loop`: lint -> fix -> re-lint until clean or no progress. Unfixed violations are always reported, never hidden. |
| `agenteval` | Runs a task suite against any agent; checkers (exact / contains / regex / tool_called / all); pass rate with a Wilson 95% interval; failure categories; run-to-run regression diff. |
| `rtl-lint-guard-plugin` | A Claude Code **plugin**: a skill (`SKILL.md` + CLI) plus a `PostToolUse` **hook** that lints every Verilog file the agent writes and returns errors to the model so they can't be skipped. `claude plugin validate --strict` passes. |
| `bench` | Synthetic benchmark (5 clean templates x injected faults = 12 cases, each with a known-clean reference) and an Ollama-backed fixer where the model proposes a fix and the linter verifies it. |
| `mcp_server` | Minimal MCP server (JSON-RPC 2.0 over stdio): `initialize`, `tools/list`, `tools/call`, `ping`. Exposes `lint_verilog`, `autofix_verilog`, `list_rules`. |

## Measured result: a local 3.8B model (phi3 via Ollama), 12 synthetic cases, up to 3 rounds

| Fixer | Lint-clean | Lint-clean **and** original logic kept |
|---|---|---|
| Rule-based (no model) | 9 / 12 | 9 / 12 |
| phi3 only | 12 / 12 | **4 / 12** |
| Hybrid (rule-based first, phi3 only when it gets stuck) | 12 / 12 | 9 / 12 |

The headline is the gap in the middle column: the model made every file pass the linter, but in 8 of 12 it
corrupted the module header or deleted assignments (checked by comparing the header and the set of
original assignments against the known-clean reference; a proxy, not a simulation). Passing lint is not
correctness, so a model's fix needs a second check (parse, simulate, or formal equivalence). Caveats: one
small model, 12 synthetic cases, temperature 0, single run; this shows the failure mode, not a ranking of models.

## What is and isn't verified (read this)

- **Verified by the test suite:** schema validation, agent loop behaviour (retry, exhaustion, unknown/disallowed tools,
  tool exceptions, step limit), every lint rule on positive and negative cases, repair idempotence and no-progress
  stopping, Wilson interval against known values, the MCP handlers, and a real subprocess stdio MCP session.
- **Live model:** only the benchmark above, with phi3 through Ollama's `/api/generate`. phi3 has no native tool-calling,
  so the `OllamaModel` tool-calling adapter in `toolagent` is tested against canned payloads only.
- **Not verified:** the hook inside a live Claude Code session beyond the unit tests that feed it hook-style events. The demo in `agenteval/demo.py` compares two *scripted policies*, not language models,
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
