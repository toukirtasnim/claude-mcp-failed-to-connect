"""Shared helpers for the mcp-failed-to-connect test suite.

The CLI is always exercised through the real wrapper script, invoked via
``python`` (the executable bit is lost when the repo is pushed, so tests
must not rely on it — see the Day 3 lesson in the engine HISTORY.md).
"""

import json
import os
import socket
import subprocess
import sys
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WRAPPER = os.path.join(REPO_ROOT, "mcp-failed-to-connect")
FIXTURES = os.path.join(REPO_ROOT, "tests", "fixtures")
SERVERS = os.path.join(FIXTURES, "servers")
CONFIGS = os.path.join(FIXTURES, "configs")


def free_port() -> int:
    """A currently-free localhost port (small race is acceptable for tests)."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def run_cli(*argv, env_extra=None, cwd=None, timeout=60):
    """Run the wrapper as a user would; return the CompletedProcess."""
    env = dict(os.environ)
    env.pop("CLAUDE_CONFIG_DIR", None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, WRAPPER, *argv],
        capture_output=True, text=True, timeout=timeout,
        cwd=cwd or REPO_ROOT, env=env,
    )


def write_config(path, servers):
    """Write a .mcp.json-style config dict to *path*."""
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"mcpServers": servers}, handle, indent=2)
    return path


def stdio_server(name, script, *args):
    """A stdio server entry pointing at a fixture script (absolute path)."""
    return {
        name: {
            "command": sys.executable,
            "args": [os.path.join(SERVERS, script), *[str(a) for a in args]],
        }
    }


class RunningServer:
    """A fixture HTTP/SSE server started as a subprocess for one test."""

    def __init__(self, script, port):
        self.script = script
        self.port = port
        self.proc = None

    def __enter__(self):
        self.proc = subprocess.Popen(
            [sys.executable, os.path.join(SERVERS, self.script), str(self.port)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.5):
                    return self
            except OSError:
                if self.proc.poll() is not None:
                    raise RuntimeError(f"fixture server {self.script} exited early")
                time.sleep(0.1)
        raise RuntimeError(f"fixture server {self.script} did not start in time")

    def __exit__(self, *exc):
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        return False
