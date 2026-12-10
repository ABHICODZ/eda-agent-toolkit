#!/usr/bin/env python3
"""Claude Code PostToolUse hook: lint Verilog files right after the agent writes them.

Reads the hook event JSON from stdin. If the tool wrote/edited a .v/.sv/.vh/.svh file:
  - errors   -> exit 2 with the violations on stderr (Claude Code feeds this back to the
                model, which must then fix the file);
  - warnings -> exit 0 with the warnings returned as additional context;
  - clean    -> exit 0, silent.
Everything else (other tools, other file types, malformed events, oversized files, internal
errors) is ignored or reported as context. The hook FAILS OPEN: it must never block the agent
because of its own bug.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rtllint import lint  # noqa: E402

VERILOG_EXT = (".v", ".sv", ".vh", ".svh")
WRITE_TOOLS = {"Write", "Edit", "MultiEdit"}
MAX_BYTES = 2_000_000


def _context(text):
    return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}


def _target_path(event):
    """Return an absolute path to a Verilog file this event touched, or None."""
    if not isinstance(event, dict) or not isinstance(event.get("tool_name"), str):
        return None
    if event["tool_name"] not in WRITE_TOOLS:
        return None
    tool_input = event.get("tool_input")
    path = tool_input.get("file_path") if isinstance(tool_input, dict) else None
    if not isinstance(path, str) or not path.lower().endswith(VERILOG_EXT):
        return None
    if not os.path.isabs(path):
        cwd = event.get("cwd")
        path = os.path.join(cwd if isinstance(cwd, str) and cwd else os.getcwd(), path)
    return path if os.path.isfile(path) else None


def evaluate(event):
    """Return (exit_code, stderr_text, stdout_json_or_None). Never raises."""
    try:
        path = _target_path(event)
        if path is None:
            return 0, "", None
        if os.path.getsize(path) > MAX_BYTES:
            return 0, "", _context(f"rtl-lint-guard: skipped {path} (larger than {MAX_BYTES // 1000} KB); lint it manually with check.py.")
        with open(path, "rb") as f:
            source = f.read().decode("utf-8", errors="replace")
        violations = lint(source)
    except Exception as exc:  # fail open: our bug must not block the agent
        return 0, "", _context(f"rtl-lint-guard: internal error, file not checked ({exc!r}).")

    errors = [v for v in violations if v.severity == "error"]
    warnings = [v for v in violations if v.severity != "error"]

    def fmt(vs):
        return "\n".join(f"  line {v.line}: [{v.rule}] {v.message}" for v in vs)

    if errors:
        check = os.path.join(os.path.dirname(os.path.abspath(__file__)), "check.py")
        text = (f"rtl-lint-guard: {len(errors)} error(s) in {path}. Fix them before continuing:\n{fmt(errors)}"
                + (f"\nWarnings:\n{fmt(warnings)}" if warnings else "")
                + f"\nTip: python3 {check} {path} --fix   (intentional exception? add `// rtl-lint-guard: disable=RULE` on that line)")
        return 2, text, None
    if warnings:
        return 0, "", _context(f"rtl-lint-guard warnings in {path} (review, may be intentional):\n{fmt(warnings)}")
    return 0, "", None


def main():
    try:
        event = json.load(sys.stdin)
    except (ValueError, UnicodeDecodeError):
        return 0  # never break the agent on malformed input
    code, err, out = evaluate(event)
    if err:
        print(err, file=sys.stderr)
    if out:
        print(json.dumps(out))
    return code


if __name__ == "__main__":
    sys.exit(main())
