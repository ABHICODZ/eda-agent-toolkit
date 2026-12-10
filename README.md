# eda-agent-toolkit

Small, dependency-free (Python stdlib only) building blocks for **reliable LLM agents that assist hardware engineers**:
a tool-calling agent loop, an RTL (Verilog) design-rule checker with a checker-in-the-loop repair cycle, an evaluation
harness, and an MCP server that exposes the checker to any MCP client.

```
python3 -m unittest discover -s tests -t .     # 125 tests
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

| Fixer | No guard: lint-clean | No guard: logic kept | With guard (shipped): accepted fixes |
|---|---|---|---|
| Rule-based (no model) | 9 / 12 | 9 / 12 | 9 / 12 |
| phi3 only | 12 / 12 | **4 / 12** | **4 / 12** |
| Hybrid (rule-based first, phi3 when stuck) | 12 / 12 | 9 / 12 | 9 / 12 |

Without the guard, phi3 made all 12 files pass the linter but in 8 of them it mangled a module header or deleted
assignments. "Lint-clean" was being reported as success for broken code. `rtllint.guard` now rejects any proposed
fix that changes a module header or removes/alters an existing assignment, so those 8 are reported as unfixed
instead. phi3 adds nothing beyond the rule-based fixer here: it could not add a safe `default:` branch without
damaging the module. Caveats: one small model, 12 synthetic cases, temperature 0, single run; the "logic kept"
check is a text-level proxy, not a simulation or equivalence proof.

## Adversarial testing ("brutal tests")

`tests/test_adversarial.py` and `tests/test_corpus.py` attack every component. The first run found 38 failures
(of 61 attack tests), all fixed:

- **Linter:** missed `if/else` and `case` written as a single statement after `always`; treated `a <<= 1` as a
  nonblocking assignment; crashed on truncated input (`always @` at end of file); `//` inside a string swallowed the
  rest of the line; keywords inside strings were parsed as code; nested `case` defaults were mixed up; unterminated
  block comments leaked code; `always_latch` falsely flagged; `first` matched as a reset name. Rewritten with
  linear-time precomputed matching (1.3 MB, 9000 violations in well under a second; 20,000 nested `case` tokens
  no longer quadratic).
- **Fixer loop:** an empty or garbage model reply used to count as "clean" (an empty file has no violations!).
  Proposals now pass `rtllint.guard`; fixer exceptions are reported instead of raised.
- **Hook:** crashed on non-dict events, non-string paths, unhashable tool names; now fails open, resolves relative
  paths against the event's `cwd`, and skips files over 2 MB with a notice.
- **CLI:** `--fix` converted CRLF to LF and replaced non-UTF-8 bytes with U+FFFD; now byte-preserving.
- **MCP server:** a bad UTF-8 byte, a JSON array or a non-string tool name killed or crashed it; now every malformed
  message gets a JSON-RPC error.
- **Agent / schema / eval:** a non-dict model reply crashed the loop; `2.0` was rejected as an integer; type lists
  were unsupported; one malformed task check aborted a whole suite; duplicate task ids silently merged.
- **False-positive check:** idiomatic FSM / FIFO / UART / ALU / generate / testbench code lints with zero findings,
  and flipping every `<=` in those designs is caught exactly once, on the right line.
- Seeded fuzzing: every prefix of the sample files, 3,000 random mutations and 300 garbage strings never crash.

False positives remain possible (heuristic checker): use `// rtl-lint-guard: disable=RULE` for intentional cases.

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
