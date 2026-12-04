#!/usr/bin/env python3
"""Demo server: a good stdio MCP server — answers initialize + tools/list.

Reads newline-delimited JSON-RPC on stdin, writes responses on stdout.
Exits when stdin closes.

Demo-only side effect: on startup it also makes sure the demo HTTP
server (``servers/http-auth.py``) is listening on 127.0.0.1:8931, so the
one-command demo (``mcp-failed-to-connect check examples/demo/.mcp.json``)
works with no setup. The HTTP server is started detached, only if the
port is not already listening, and exits on its own after 3 minutes
without a request.
"""

import json
import os
import socket
import subprocess
import sys
import time

HTTP_PORT = 8931


def _ensure_demo_http_server() -> None:
    try:
        with socket.create_connection(("127.0.0.1", HTTP_PORT), timeout=0.5):
            return  # already running
    except OSError:
        pass
    http_server = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "http-auth.py")
    try:
        subprocess.Popen(
            [sys.executable, http_server, str(HTTP_PORT)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return  # the demo-needs-auth check will report the failure instead
    # Wait until the server is actually listening (bounded: 5 s, polled
    # every 50 ms) — without this the demo-needs-auth probe can race the
    # spawn and report CONNECTION_CLOSED instead of HTTP 401.
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", HTTP_PORT),
                                          timeout=0.5):
                return
        except OSError:
            time.sleep(0.05)
    # Never came up; proceed anyway — the needs-auth check reports it.


def main() -> None:
    _ensure_demo_http_server()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            continue
        method = request.get("method")
        request_id = request.get("id")
        if method == "initialize":
            response = {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "demo-good", "version": "1.0.0"},
                },
            }
        elif method == "tools/list":
            response = {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "tools": [
                        {
                            "name": "echo",
                            "description": "Echoes the input back.",
                            "inputSchema": {"type": "object", "properties": {}},
                        }
                    ]
                },
            }
        elif method == "notifications/initialized":
            continue
        else:
            response = {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        sys.stdout.write(json.dumps(response) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
