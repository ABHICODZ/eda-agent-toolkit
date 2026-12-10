#!/usr/bin/env python3
"""Lint a Verilog/SystemVerilog file against the rtl-lint-guard rules.

Usage:  python3 check.py FILE [--fix] [--json]
Exit status: 0 = no errors (warnings allowed), 1 = errors remain, 2 = bad usage / unreadable file.
--fix applies the safe mechanical fixes in place (line endings and non-UTF-8 bytes are preserved),
then re-checks.
Intentional exception? Add `// rtl-lint-guard: disable=RULE` on that line.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rtllint import lint, repair_loop  # noqa: E402

ENC = ("utf-8", "surrogateescape")  # round-trips arbitrary bytes untouched


def format_violations(path, violations):
    return "\n".join(f"{path}:{v.line}: {v.severity.upper()} [{v.rule}] {v.message}" for v in violations)


def main(argv):
    args = [a for a in argv[1:] if not a.startswith("--")]
    flags = {a for a in argv[1:] if a.startswith("--")}
    if len(args) != 1 or not flags <= {"--fix", "--json"}:
        print(__doc__, file=sys.stderr)
        return 2
    path = args[0]
    try:
        with open(path, "rb") as f:
            source = f.read().decode(*ENC)  # binary read: no newline translation
    except OSError as exc:
        print(f"cannot read {path}: {exc.strerror}", file=sys.stderr)
        return 2
    if "--fix" in flags:
        result = repair_loop(source)
        if result["source"] != source:
            try:
                with open(path, "wb") as f:
                    f.write(result["source"].encode(*ENC))
            except OSError as exc:
                print(f"cannot write {path}: {exc.strerror}", file=sys.stderr)
                return 2
            print(f"applied safe fixes to {path}", file=sys.stderr)
        for r in result["rejections"]:
            print(f"rejected a proposed fix: {r['reason']}", file=sys.stderr)
        source = result["source"]
    violations = lint(source)
    if "--json" in flags:
        print(json.dumps([v.as_dict() for v in violations], indent=2))
    elif violations:
        print(format_violations(path, violations))
    else:
        print(f"{path}: clean")
    return 1 if any(v.severity == "error" for v in violations) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
