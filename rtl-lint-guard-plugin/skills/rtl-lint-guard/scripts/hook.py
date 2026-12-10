#!/usr/bin/env python3
"""Claude Code PostToolUse hook: lint Verilog files right after the agent writes them.

Reads the hook event JSON from stdin. If the tool wrote/edited a .v/.sv/.vh/.svh file:
  - errors   -> exit 2 with the violations on stderr (Claude Code feeds this back to the
                model, which must then fix the file);
  - warnings -> exit 0 with the warnings returned as additional context;
  - clean    -> exit 0, silent.
Anything else (other tools, other file types, unreadable input) is ignored, never blocked.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rtllint import lint  # noqa: E402

VERILOG_EXT = (".v", ".sv", ".vh", ".svh")
WRITE_TOOLS = {"Write", "Edit", "MultiEdit"}


def evaluate(event):
    """Return (exit_code, stderr_text, stdout_json_or_None)."""
    if event.get("tool_name") not in WRITE_TOOLS:
        return 0, "", None
    path = (event.get("tool_input") or {}).get("file_path", "")
    if not path.lower().endswith(VERILOG_EXT) or not os.path.isfile(path):
        return 0, "", None
    with open(path, errors="replace") as f:
        violations = lint(f.read())
    errors = [v for v in violations if v.severity == "error"]
    warnings = [v for v in violations if v.severity != "error"]

    def fmt(vs):
        return "\n".join(f"  line {v.line}: [{v.rule}] {v.message}" for v in vs)

    if errors:
        text = (f"rtl-lint-guard: {len(errors)} error(s) in {path}. Fix them before continuing:\n{fmt(errors)}"
                + (f"\nWarnings:\n{fmt(warnings)}" if warnings else "")
                + f"\nTip: python3 {os.path.abspath(__file__).replace('hook.py', 'check.py')} {path} --fix")
        return 2, text, None
    if warnings:
        ctx = f"rtl-lint-guard warnings in {path} (review, may be intentional):\n{fmt(warnings)}"
        return 0, "", {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": ctx}}
    return 0, "", None


def main():
    try:
        event = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0  # never break the agent on malformed input
    code, err, out = evaluate(event)
    if err:
        print(err, file=sys.stderr)
    if out:
        print(json.dumps(out))
    return code


if __name__ == "__main__":
    sys.exit(main())
