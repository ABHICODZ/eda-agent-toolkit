# RTL Lint Guard

A Claude Code plugin that keeps AI-written Verilog and SystemVerilog honest. When the agent writes or edits a
`.v`, `.sv`, `.vh` or `.svh` file, a hook lints it immediately. Errors are returned to the model so it must fix
them before carrying on; warnings are passed along as review notes. A bundled skill teaches the agent the rules
and the fix workflow.

## What it checks

| Rule | Severity | Meaning |
|---|---|---|
| `SEQ_BLOCKING` | error | `=` inside a clocked always block; use `<=` |
| `COMB_NONBLOCKING` | error | `<=` inside a combinational always block; use `=` |
| `CASE_NO_DEFAULT` | error | combinational `case` without `default` |
| `SENS_LIST` | warning | explicit sensitivity list on combinational logic |
| `NO_RESET` | warning | clocked block never references a reset |
| `LATCH_RISK` | warning | `if` without `else` and no earlier default assignment |

## Use without the hook

```bash
python3 skills/rtl-lint-guard/scripts/check.py design.v          # report
python3 skills/rtl-lint-guard/scripts/check.py design.v --fix    # apply safe mechanical fixes
```

## Limits

This is a text-level heuristic checker, not a parser: no macro expansion, no `generate` blocks, no cross-module
analysis, and it cannot judge functional correctness. A clean result means none of these six patterns were
found. Use Verilator or Verible plus simulation for sign-off. Python 3 standard library only, no dependencies.
