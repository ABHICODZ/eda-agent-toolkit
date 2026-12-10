"""Minimal MCP server (stdio, newline-delimited JSON-RPC 2.0) exposing the RTL tools.

Implements: initialize, notifications/initialized, ping, tools/list, tools/call.
Run:  python3 -m mcp_server.server
"""
import json
import sys

from toolagent.schema import validate
from toolagent.tools import rtl_tools

PROTOCOL_VERSION = "2024-11-05"
TOOLS = {t.name: t for t in rtl_tools()}


def _tool_listing():
    return [{"name": t.name, "description": t.description, "inputSchema": t.parameters} for t in TOOLS.values()]


def handle(msg):
    """Return a response dict, or None for notifications."""
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:  # notification (e.g. notifications/initialized): no reply
        return None

    def ok(result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def err(code, text):
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": text}}

    if method == "initialize":
        return ok({"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {}},
                   "serverInfo": {"name": "rtl-lint", "version": "0.1.0"}})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": _tool_listing()})
    if method == "tools/call":
        params = msg.get("params") or {}
        tool = TOOLS.get(params.get("name"))
        if tool is None:
            return err(-32602, f"unknown tool: {params.get('name')}")
        args = params.get("arguments") or {}
        problems = validate(args, tool.parameters)
        if problems:
            return ok({"content": [{"type": "text", "text": "; ".join(problems)}], "isError": True})
        try:
            result = tool.fn(**args)
            return ok({"content": [{"type": "text", "text": json.dumps(result)}], "isError": False})
        except Exception as exc:
            return ok({"content": [{"type": "text", "text": repr(exc)}], "isError": True})
    return err(-32601, f"method not found: {method}")


def main(stdin=sys.stdin, stdout=sys.stdout):
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}) + "\n")
            stdout.flush()
            continue
        resp = handle(msg)
        if resp is not None:
            stdout.write(json.dumps(resp) + "\n")
            stdout.flush()


if __name__ == "__main__":
    main()
