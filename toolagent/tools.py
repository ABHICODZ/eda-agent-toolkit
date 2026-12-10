"""Ready-made tools wrapping the RTL linter, for use with Agent or the MCP server."""
from rtllint import lint, repair_loop, RULES
from .agent import Tool

LINT_SCHEMA = {
    "type": "object",
    "properties": {"source": {"type": "string", "minLength": 1}},
    "required": ["source"],
    "additionalProperties": False,
}


def lint_verilog(source):
    return [v.as_dict() for v in lint(source)]


def autofix_verilog(source):
    r = repair_loop(source)
    return {"clean": r["clean"], "source": r["source"], "remaining": r["remaining"], "rounds": r["rounds"],
            "rejections": r["rejections"], "error": r["error"]}


def list_rules():
    return RULES


def rtl_tools():
    return [
        Tool("lint_verilog", "Lint Verilog source; returns a list of rule violations with line numbers.", LINT_SCHEMA, lint_verilog),
        Tool("autofix_verilog", "Mechanically fix safe violations and return the new source plus what remains.", LINT_SCHEMA, autofix_verilog),
        Tool("list_rules", "List the lint rules and what they mean.", {"type": "object", "properties": {}, "additionalProperties": False}, list_rules),
    ]
