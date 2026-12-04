"""Probes — speak MCP to a server and report what actually happened.

Only ever sends the two read-only JSON-RPC requests the diagnosis needs
(``initialize`` and ``tools/list``). Never calls a tool, never sends a
prompt, never runs remote code. Only stdio servers are spawned, and only
with the exact command the user configured.

Secrets discipline: env values and header values are used to talk to the
server and are never returned in any result — see
:mod:`mcp_failed_to_connect.output` for the redaction applied to evidence.
"""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from .config import ServerEntry, expand_env_refs

CLIENT_INFO = {"name": "mcp-failed-to-connect", "version": "0.1.0"}
PROTOCOL_VERSION = "2024-11-05"

# A process that dies this quickly after starting never got far enough to
# speak: the failure belongs to the Spawn layer, not the Handshake layer.
SPAWN_GRACE_SECONDS = 0.3

# How much of a dead server's stderr is ever read (first 2 KB). Stderr may
# contain secrets, so it is scanned for a variable NAME only — the raw text
# is never returned, printed, or put in a verdict (see find_missing_env_var).
STDERR_CAPTURE_LIMIT = 2048

# Patterns for a missing-env-var NAME in a server's startup stderr. The
# looser patterns only accept UPPER_SNAKE names (the env-var convention),
# so a sentence like "the server is not set up" cannot false-positive.
# Each pattern captures exactly one group: the variable name.
_ENV_VAR_PATTERNS = [
    re.compile(r"KeyError:\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]"),
    re.compile(r"os\.environ\[\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]\s*\]"),
    re.compile(
        r"[Ee]nvironment [Vv]ariable\s+['\"]?([A-Z][A-Z0-9_]{1,})['\"]?"
        r"\s+[Ii]s [Nn]ot [Ss]et",
    ),
    re.compile(
        r"([A-Z][A-Z0-9_]{1,})\s*:\s*[Ee]nvironment [Vv]ariable"
        r"[^.\n]{0,40}?[Nn]ot [Ss]et",
    ),
    re.compile(r"([A-Z][A-Z0-9_]{1,})\s+[Ii]s [Nn]ot [Ss]et"),
    re.compile(
        r"[Mm]issing\s+(?:[Rr]equired\s+)?"
        r"(?:[Ee]nvironment [Vv]ariable|[Ee]nv(?:ironment)? [Vv]ar(?:iable)?)?"
        r"\s*:?\s*['\"]?([A-Z][A-Z0-9_]{1,})['\"]?"
    ),
]


def find_missing_env_var(stderr_text: str) -> str | None:
    """Scan bounded stderr for a missing-env-var NAME (name only).

    Returns the variable name when stderr names one, else ``None``. The
    raw stderr text is never returned — it may contain secrets, and the
    output redactor can only blank values it already knows about.
    """
    if not stderr_text:
        return None
    for pattern in _ENV_VAR_PATTERNS:
        match = pattern.search(stderr_text)
        if match:
            return match.group(1)
    return None


def read_bounded_stderr(proc, limit: int = STDERR_CAPTURE_LIMIT) -> str:
    """Read up to *limit* chars of a (usually already exited) process's stderr."""
    try:
        return proc.stderr.read(limit) or ""
    except (OSError, ValueError):
        return ""


@dataclass
class ProbeResult:
    """What one probe attempt established."""

    ok: bool
    error: str = ""  # the one error line, for FAILED results
    evidence: list[str] = field(default_factory=list)
    tools: list = field(default_factory=list)


def _initialize_request(request_id: int) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "initialize",
        "params": {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": CLIENT_INFO,
        },
    }


def _tools_list_request(request_id: int) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "method": "tools/list", "params": {}}


def _check_rpc_response(payload, what: str) -> ProbeResult | None:
    """Validate one JSON-RPC response; return a failure ProbeResult or None.

    ``None`` means the response is a usable result. A response carrying an
    ``error`` object is a failure of the layer that sent the request.
    """
    if not isinstance(payload, dict):
        return ProbeResult(ok=False, error=f"{what}: server returned non-object JSON")
    if "error" in payload and payload["error"] is not None:
        err = payload["error"]
        code = err.get("code", "") if isinstance(err, dict) else ""
        message = err.get("message", "") if isinstance(err, dict) else str(err)
        return ProbeResult(
            ok=False, error=f"{what}: MCP error {code}: {message}".strip()
        )
    if "result" not in payload:
        return ProbeResult(ok=False, error=f"{what}: server returned no result")
    return None


# ---------------------------------------------------------------- stdio ---

class _LineReader(threading.Thread):
    """Read a process's stdout lines into a queue without blocking the caller."""

    def __init__(self, stream):
        super().__init__(daemon=True)
        self.stream = stream
        self.lines: queue.Queue[str | None] = queue.Queue()

    def run(self):
        try:
            for line in self.stream:
                self.lines.put(line)
        except ValueError:
            pass  # stream closed while reading
        finally:
            self.lines.put(None)  # EOF marker


def _read_rpc_line(reader: _LineReader, timeout: float, proc) -> tuple[dict | None, str | None]:
    """Read one JSON-RPC response line.

    Returns ``(payload, error)`` — exactly one is set. *error* is one of
    ``"timeout"``, ``"closed"`` (EOF — the server exited mid-handshake) or
    ``"polluted:<line>"`` (non-JSON output on stdout before the response).
    """
    try:
        line = reader.lines.get(timeout=timeout)
    except queue.Empty:
        return None, "timeout"
    if line is None:
        return None, "closed"
    stripped = line.strip()
    if not stripped:
        return _read_rpc_line(reader, timeout, proc)  # skip blank lines
    try:
        return json.loads(stripped), None
    except json.JSONDecodeError:
        return None, f"polluted:{stripped[:200]}"


def spawn_stdio(entry: ServerEntry, environ: dict[str, str] | None = None):
    """Start a stdio server. Returns ``(process, error)``.

    *error* is set when the command cannot start at all (missing binary,
    not executable). A process that exits inside the grace window is
    returned alive-or-dead; the caller decides the layer from ``poll()``.
    """
    if environ is None:
        environ = os.environ
    child_env = dict(environ)
    for name, value in entry.env.items():
        expanded, _missing = expand_env_refs(value, environ)
        if _missing or value == "":
            # Unresolvable reference: leave the variable unset so the
            # server sees the truthful state; the Env layer reports it.
            child_env.pop(name, None)
        else:
            child_env[name] = expanded
    try:
        proc = subprocess.Popen(
            [entry.command] + entry.args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=child_env,
        )
    except FileNotFoundError:
        return None, f"ENOENT: command not found: {entry.command}"
    except PermissionError:
        return None, f"EACCES: command not executable: {entry.command}"
    except OSError as exc:
        return None, f"failed to start {entry.command}: {exc}"
    return proc, None


def _kill(proc) -> None:
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=5)
    except (subprocess.TimeoutExpired, OSError):
        pass
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        if stream is not None:
            try:
                stream.close()
            except (OSError, ValueError):
                pass


def probe_stdio(entry: ServerEntry, timeout: float) -> ProbeResult:
    """Run initialize + tools/list against a stdio server.

    Assumes the Spawn and Env layers already passed; reports Handshake or
    Tools failures, or success with the tool list.
    """
    proc, error = spawn_stdio(entry)
    if proc is None:
        return ProbeResult(ok=False, error=error or "failed to start")
    deadline = time.monotonic() + timeout
    try:
        # Spawn grace: a server that dies immediately never spoke.
        started = time.monotonic()
        exited = None
        while time.monotonic() - started < SPAWN_GRACE_SECONDS:
            exited = proc.poll()
            if exited is not None:
                break
            time.sleep(0.02)
        if exited is not None:
            # Never embed raw stderr in the error: it may contain secrets.
            # Only a missing-env-var NAME is ever taken from it.
            var = find_missing_env_var(read_bounded_stderr(proc))
            if var:
                return ProbeResult(
                    ok=False,
                    error=f"server exited immediately (exit code {exited}) "
                          f"before handshake — missing environment variable: {var}",
                )
            return ProbeResult(
                ok=False,
                error=f"server exited immediately (exit code {exited}) before handshake",
            )

        reader = _LineReader(proc.stdout)
        reader.start()

        def remaining() -> float:
            return max(0.0, deadline - time.monotonic())

        try:
            proc.stdin.write(json.dumps(_initialize_request(1)) + "\n")
            proc.stdin.flush()
        except (BrokenPipeError, OSError):
            return ProbeResult(ok=False, error="CONNECTION_CLOSED: server closed stdin during handshake")
        payload, read_error = _read_rpc_line(reader, remaining(), proc)
        if read_error == "timeout":
            return ProbeResult(ok=False, error=f"timed out after {timeout:g}s waiting for initialize response")
        if read_error == "closed":
            code = proc.poll()
            suffix = f" (exit code {code})" if code is not None else ""
            return ProbeResult(ok=False, error=f"CONNECTION_CLOSED: server exited during handshake{suffix}")
        if read_error and read_error.startswith("polluted:"):
            return ProbeResult(
                ok=False,
                error="server printed non-JSON output to stdout before the handshake response: "
                f"{read_error[len('polluted:'):][:120]}",
            )
        failure = _check_rpc_response(payload, "initialize")
        if failure is not None:
            return failure
        result = payload["result"]
        evidence = []
        server_info = result.get("serverInfo") if isinstance(result, dict) else None
        if isinstance(server_info, dict) and server_info.get("name"):
            evidence.append(
                f"handshake: protocolVersion={result.get('protocolVersion')}, "
                f"server={server_info.get('name')} {server_info.get('version', '')}".strip()
            )

        try:
            proc.stdin.write(
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
            )
            proc.stdin.write(json.dumps(_tools_list_request(2)) + "\n")
            proc.stdin.flush()
        except (BrokenPipeError, OSError):
            return ProbeResult(ok=False, error="CONNECTION_CLOSED: server closed stdin during tools/list")
        payload, read_error = _read_rpc_line(reader, remaining(), proc)
        if read_error == "timeout":
            return ProbeResult(ok=False, error=f"timed out after {timeout:g}s waiting for tools/list response")
        if read_error == "closed":
            return ProbeResult(ok=False, error="CONNECTION_CLOSED: server exited during tools/list")
        if read_error and read_error.startswith("polluted:"):
            return ProbeResult(
                ok=False,
                error="server printed non-JSON output to stdout before the tools/list response: "
                f"{read_error[len('polluted:'):][:120]}",
            )
        failure = _check_rpc_response(payload, "tools/list")
        if failure is not None:
            return failure
        tools = payload["result"].get("tools") if isinstance(payload["result"], dict) else None
        if not isinstance(tools, list):
            return ProbeResult(ok=False, error="tools/list: server returned no tool list")
        evidence.append(f"tools/list: {len(tools)} tool(s)")
        return ProbeResult(ok=True, evidence=evidence, tools=tools)
    finally:
        _kill(proc)


# ----------------------------------------------------------------- HTTP ---

def _http_headers(entry: ServerEntry, extra: dict | None = None) -> dict:
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    for name, value in entry.headers.items():
        expanded, _missing = expand_env_refs(value)
        headers[name] = expanded
    if extra:
        headers.update(extra)
    return headers


def _parse_http_rpc_body(body: bytes, content_type: str):
    """Parse a streamable-HTTP JSON-RPC response, plain JSON or SSE."""
    text = body.decode("utf-8", errors="replace")
    if "text/event-stream" in content_type:
        for line in text.splitlines():
            if line.startswith("data:"):
                try:
                    return json.loads(line[len("data:"):].strip())
                except json.JSONDecodeError:
                    continue
        raise ValueError("SSE response contained no JSON-RPC message")
    return json.loads(text)


def _http_post_json(url: str, payload: dict, headers: dict, timeout: float,
                   session_id: str | None = None):
    """POST one JSON-RPC request; returns ``(payload, session_id, status)``.

    Raises :class:`ProbeHttpError` for HTTP-level failures (401, 404, 500,
    connection refused, ...), so the caller can name the layer precisely.
    """
    send_headers = dict(headers)
    if session_id:
        send_headers["Mcp-Session-Id"] = session_id
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=send_headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
            new_session = response.headers.get("Mcp-Session-Id") or session_id
            return (
                _parse_http_rpc_body(body, response.headers.get("Content-Type", "")),
                new_session,
                response.status,
            )
    except urllib.error.HTTPError as exc:
        raise ProbeHttpError(exc.code, exc.reason) from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise ProbeHttpError(None, "timed out") from exc
        raise ProbeHttpError(None, f"connection failed: {exc.reason}") from exc
    except TimeoutError as exc:
        raise ProbeHttpError(None, "timed out") from exc
    except ValueError as exc:
        raise ProbeHttpError(None, f"unparseable response: {exc}") from exc


class ProbeHttpError(Exception):
    """An HTTP-level failure while probing a remote server."""

    def __init__(self, status: int | None, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def probe_http(entry: ServerEntry, timeout: float) -> ProbeResult:
    """Run initialize + tools/list against a streamable-HTTP server."""
    headers = _http_headers(entry)
    try:
        payload, session_id, _status = _http_post_json(
            entry.url, _initialize_request(1), headers, timeout
        )
    except ProbeHttpError as exc:
        if exc.status == 401:
            return ProbeResult(ok=False, error="HTTP 401 Unauthorized: server needs an Authorization header")
        if exc.status is not None:
            return ProbeResult(ok=False, error=f"HTTP {exc.status}: {exc.detail}")
        if "timed out" in exc.detail:
            return ProbeResult(ok=False, error=f"timed out after {timeout:g}s waiting for initialize response")
        return ProbeResult(ok=False, error=f"CONNECTION_CLOSED: {exc.detail}")
    except (TimeoutError, OSError) as exc:
        return ProbeResult(ok=False, error=f"timed out after {timeout:g}s waiting for initialize response"
                           if isinstance(exc, TimeoutError) else f"CONNECTION_CLOSED: {exc}")
    failure = _check_rpc_response(payload, "initialize")
    if failure is not None:
        return failure
    result = payload["result"]
    evidence = []
    server_info = result.get("serverInfo") if isinstance(result, dict) else None
    if isinstance(server_info, dict) and server_info.get("name"):
        evidence.append(
            f"handshake: protocolVersion={result.get('protocolVersion')}, "
            f"server={server_info.get('name')} {server_info.get('version', '')}".strip()
        )
    try:
        payload, _session_id, _status = _http_post_json(
            entry.url, _tools_list_request(2), headers, timeout, session_id
        )
    except ProbeHttpError as exc:
        if exc.status == 401:
            return ProbeResult(ok=False, error="HTTP 401 Unauthorized: server needs an Authorization header")
        if exc.status is not None:
            return ProbeResult(ok=False, error=f"HTTP {exc.status} on tools/list: {exc.detail}")
        return ProbeResult(ok=False, error=f"CONNECTION_CLOSED: {exc.detail}")
    except (TimeoutError, OSError) as exc:
        return ProbeResult(ok=False, error=f"timed out after {timeout:g}s waiting for tools/list response"
                           if isinstance(exc, TimeoutError) else f"CONNECTION_CLOSED: {exc}")
    failure = _check_rpc_response(payload, "tools/list")
    if failure is not None:
        return failure
    tools = payload["result"].get("tools") if isinstance(payload["result"], dict) else None
    if not isinstance(tools, list):
        return ProbeResult(ok=False, error="tools/list: server returned no tool list")
    evidence.append(f"tools/list: {len(tools)} tool(s)")
    return ProbeResult(ok=True, evidence=evidence, tools=tools)


# ------------------------------------------------------------------ SSE ---

def probe_sse(entry: ServerEntry, timeout: float) -> ProbeResult:
    """Run initialize + tools/list against an SSE server.

    Opens the SSE stream, reads the ``endpoint`` event for the POST URL,
    then sends the same two JSON-RPC requests as the HTTP probe.
    """
    headers = _http_headers(entry)
    get_headers = dict(headers)
    get_headers["Accept"] = "text/event-stream"
    endpoint_url = None
    deadline = time.monotonic() + timeout
    try:
        request = urllib.request.Request(entry.url, headers=get_headers, method="GET")
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if response.status == 401:
                return ProbeResult(ok=False, error="HTTP 401 Unauthorized: server needs an Authorization header")
            buffer = b""
            while time.monotonic() < deadline:
                chunk = response.read(1)
                if not chunk:
                    break
                buffer += chunk
                if buffer.endswith(b"\n\n") or buffer.endswith(b"\r\n\r\n"):
                    event_text = buffer.decode("utf-8", errors="replace")
                    buffer = b""
                    endpoint = None
                    data = None
                    for line in event_text.splitlines():
                        if line.startswith("event:"):
                            endpoint = line[len("event:"):].strip()
                        elif line.startswith("data:"):
                            data = line[len("data:"):].strip()
                    if endpoint == "endpoint" and data:
                        endpoint_url = urllib.parse.urljoin(entry.url, data)
                        break
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            return ProbeResult(ok=False, error="HTTP 401 Unauthorized: server needs an Authorization header")
        return ProbeResult(ok=False, error=f"HTTP {exc.code}: {exc.reason}")
    except urllib.error.URLError as exc:
        return ProbeResult(ok=False, error=f"CONNECTION_CLOSED: connection failed: {exc.reason}")
    except (TimeoutError, OSError):
        return ProbeResult(ok=False, error=f"timed out after {timeout:g}s waiting for the SSE endpoint")
    if endpoint_url is None:
        return ProbeResult(ok=False, error="SSE stream closed without an endpoint event")
    remaining = max(0.0, deadline - time.monotonic())
    http_entry = ServerEntry(
        name=entry.name, transport="http", config_source=entry.config_source,
        url=endpoint_url, headers=entry.headers, env=entry.env, raw=entry.raw,
    )
    return probe_http(http_entry, remaining)
