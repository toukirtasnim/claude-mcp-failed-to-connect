#!/usr/bin/env python3
"""Demo server: a streamable-HTTP MCP server that requires authentication.

Usage: http-auth.py [PORT]  (default 8931)

POST /mcp without an Authorization header -> 401.
POST /mcp with any Authorization header -> proper initialize/tools/list
JSON-RPC responses. Binds 127.0.0.1 only; no real credentials are checked
(any non-empty Authorization header is accepted).

Demo-only behaviour: exits on its own after 3 minutes without a request,
so the detached server the demo starts does not linger.
"""

import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULT_PORT = 8931
IDLE_TIMEOUT_SECONDS = 180

_idle_timer = None  # threading.Timer that exits the process when idle


def _reset_idle_timer() -> None:
    global _idle_timer
    if _idle_timer is not None:
        _idle_timer.cancel()
    _idle_timer = threading.Timer(IDLE_TIMEOUT_SECONDS, lambda: os._exit(0))
    _idle_timer.daemon = True
    _idle_timer.start()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # keep test output quiet
        pass

    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        _reset_idle_timer()
        if self.path != "/mcp":
            self._send_json(404, {"error": "not found"})
            return
        if not self.headers.get("Authorization"):
            self._send_json(
                401,
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32001, "message": "Unauthorized"},
                },
            )
            return
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            request = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            self._send_json(400, {"error": "invalid JSON"})
            return
        method = request.get("method")
        request_id = request.get("id")
        if method == "initialize":
            result = {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "demo-http-auth", "version": "1.0.0"},
            }
        elif method == "tools/list":
            result = {
                "tools": [
                    {
                        "name": "echo",
                        "description": "Echoes the input back.",
                        "inputSchema": {"type": "object", "properties": {}},
                    }
                ]
            }
        else:
            self._send_json(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                },
            )
            return
        self._send_json(200, {"jsonrpc": "2.0", "id": request_id, "result": result})


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_PORT
    _reset_idle_timer()
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
