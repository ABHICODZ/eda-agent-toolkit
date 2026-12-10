---
name: rtl-lint-guard
description: Checks Verilog/SystemVerilog (.v, .sv) for common RTL coding-rule violations (blocking vs nonblocking assignments, case without default, sensitivity lists, missing reset, latch risk). Use whenever you write, edit, or review Verilog or SystemVerilog, and before telling the user an RTL file is finished.
---

# RTL Lint Guard

A small rule checker that keeps AI-written Verilog honest. The model drafts; the checker verifies.

## When to use

Any time you create or modify a `.v`, `.sv`, `.vh` or `.svh` file, and before you report it as done.

## Workflow

(`<skill-dir>` below means the folder that contains this SKILL.md.)

1. Write or edit the Verilog.
2. Run the checker on every changed file:
   ```bash
   python3 <skill-dir>/scripts/check.py path/to/file.v
   ```
   Exit code 0 = no errors (warnings may remain). Exit code 1 = errors remain.
3. If there are errors, fix them and re-run. Never report the file as finished while errors remain.
   `--fix` applies the safe mechanical fixes (`SEQ_BLOCKING`, `COMB_NONBLOCKING`, `SENS_LIST`; compound operators such as `+=` or `<<=` are flagged but left for you):
   ```bash
   python3 <skill-dir>/scripts/check.py path/to/file.v --fix
   ```
   Review the diff afterwards; `--fix` changes text, it does not understand intent.
4. `CASE_NO_DEFAULT` has no safe automatic fix. Add a `default:` branch that assigns every output the
   case drives to a safe value, as the design intends.
5. Treat warnings as review items, not noise: `NO_RESET` may be intentional in a pure datapath pipeline;
   `LATCH_RISK` usually means a missing `else` or a missing default assignment before the `if`.

## Rules

| Rule | Severity | Meaning |
|---|---|---|
| `SEQ_BLOCKING` | error | `=` used inside a clocked always block; use `<=` |
| `COMB_NONBLOCKING` | error | `<=` used inside a combinational always block; use `=` |
| `CASE_NO_DEFAULT` | error | combinational `case` with no `default` |
| `SENS_LIST` | warning | explicit sensitivity list on combinational logic; use `@(*)` or `always_comb` |
| `NO_RESET` | warning | clocked block never references a reset |
| `LATCH_RISK` | warning | `if` without `else` and no earlier default assignment in combinational logic |

## Intentional exceptions

If a flagged line is deliberate, suppress that rule on that line instead of fighting the checker:

```verilog
q = d; // rtl-lint-guard: disable=SEQ_BLOCKING
// rtl-lint-guard: disable-next-line=CASE_NO_DEFAULT
```

Suppress only with a reason a reviewer would accept. `--fix` and any model-proposed fix are rejected if they
rename ports, drop a module, or delete or alter existing assignments.

## Automatic enforcement (optional)

`scripts/hook.py` is a Claude Code `PostToolUse` hook. Registered on `Write|Edit|MultiEdit`, it lints Verilog
files automatically after every write and returns errors to the model so they cannot be skipped. Add to
`.claude/settings.json`:

```json
{
  "hooks": {
    "PostToolUse": [
      {
        "matcher": "Write|Edit|MultiEdit",
        "hooks": [{ "type": "command", "command": "python3 \"<skill-dir>/scripts/hook.py\"" }]
      }
    ]
  }
}
```

## Limits (be honest with the user)

This is a text-level heuristic checker, not a parser. It does not expand macros, understand `generate`
blocks, or analyse across modules, and it cannot tell whether a design is functionally correct. A clean
result means "none of these six patterns found", not "the design is correct". For sign-off use a real tool
such as Verilator or Verible and simulation.
