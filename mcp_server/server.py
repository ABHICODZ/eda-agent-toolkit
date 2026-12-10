"""Minimal MCP server (stdio, newline-delimited JSON-RPC 2.0) exposing the RTL tools.

Implements: initialize, notifications/initialized, ping, tools/list, tools/call.
Hardened: any malformed message gets a JSON-RPC error instead of killing the server.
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


def _err(mid, code, text):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": text}}


def handle(msg):
    """Return a response dict, or None for notifications. Never raises."""
    try:
        return _handle(msg)
    except Exception as exc:  # last line of defence
        mid = msg.get("id") if isinstance(msg, dict) else None
        return _err(mid, -32603, f"internal error: {exc!r}")


def _handle(msg):
    if isinstance(msg, list):
        return _err(None, -32600, "batch requests are not supported")
    if not isinstance(msg, dict):
        return _err(None, -32600, "invalid request: expected a JSON object")
    method, mid = msg.get("method"), msg.get("id")
    if not isinstance(method, str):
        return _err(mid, -32600, "invalid request: missing method")
    if mid is None:  # notification (e.g. notifications/initialized): no reply
        return None

    def ok(result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    if method == "initialize":
        return ok({"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {}},
                   "serverInfo": {"name": "rtl-lint", "version": "0.1.0"}})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": _tool_listing()})
    if method == "tools/call":
        params = msg.get("params")
        if not isinstance(params, dict):
            return _err(mid, -32602, "invalid params: expected an object")
        name = params.get("name")
        tool = TOOLS.get(name) if isinstance(name, str) else None
        if tool is None:
            return _err(mid, -32602, f"unknown tool: {name!r}")
        args = params.get("arguments")
        args = {} if args is None else args
        problems = validate(args, tool.parameters)
        if problems:
            return ok({"content": [{"type": "text", "text": "; ".join(problems)}], "isError": True})
        try:
            result = tool.fn(**args)
            return ok({"content": [{"type": "text", "text": json.dumps(result)}], "isError": False})
        except Exception as exc:
            return ok({"content": [{"type": "text", "text": repr(exc)}], "isError": True})
    return _err(mid, -32601, f"method not found: {method}")


def main(stdin=None, stdout=None):
    stdin = stdin if stdin is not None else sys.stdin
    stdout = stdout if stdout is not None else sys.stdout
    stream = getattr(stdin, "buffer", stdin)  # read bytes so invalid UTF-8 cannot kill the server
    for raw in stream:
        line = (raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw).strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            resp = _err(None, -32700, "parse error")
        else:
            resp = handle(msg)
        if resp is not None:
            stdout.write(json.dumps(resp) + "\n")
            stdout.flush()


if __name__ == "__main__":
    main()
