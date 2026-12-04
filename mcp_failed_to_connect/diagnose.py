"""Layered diagnosis — name the failing layer, not just the failure.

Layers, in order, stopping at the first that fails:

  1. Config     — entry parses; required fields present for its transport
  2. Spawn      — the stdio command actually starts and stays alive
  3. Env        — required env vars from the entry are set and non-empty
  4. Handshake  — JSON-RPC ``initialize`` gets a valid result in time
  5. Tools      — ``tools/list`` returns a valid tool list
  6. Claude-side status — Claude Code's own failure surface (the ``Issue:``
                line from ``claude mcp get <name>`` and the ``~/.claude/debug``
                log) mapped to the layer above

Every FAILED verdict names exactly one failing layer and one exact fix
command. A server that passes all six layers is CONNECTED — verified by a
real handshake and a real ``tools/list``, not by config presence alone.

Claude-side fix commands verified against Claude Code's own docs
(code.claude.com/docs/en/mcp-quickstart and the ``claude mcp`` command
surface, checked 2026-12-02): there is no ``claude mcp approve`` command —
a pending project server is approved by running ``claude`` interactively;
a rejected server is cleared with ``claude mcp reset-project-choices``;
sign-in is ``claude mcp login <name>``.
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field

from .config import ServerEntry, missing_env_names
from .probe import (
    SPAWN_GRACE_SECONDS,
    ProbeResult,
    find_missing_env_var,
    probe_http,
    probe_sse,
    probe_stdio,
    read_bounded_stderr,
    spawn_stdio,
)

LAYERS = ("Config", "Spawn", "Env", "Handshake", "Tools", "Claude-side")


@dataclass
class Verdict:
    """One server's verdict."""

    name: str
    status: str  # "CONNECTED" | "FAILED"
    layer: str | None = None  # failing layer; None when CONNECTED
    error: str | None = None
    fix: str | None = None
    config_source: str = ""
    transport: str = ""
    evidence: list[str] = field(default_factory=list)

    def as_dict(self, verbose: bool = False) -> dict:
        data = {
            "name": self.name,
            "status": self.status,
            "layer": self.layer,
            "error": self.error,
            "fix": self.fix,
            "config_source": self.config_source,
            "transport": self.transport,
        }
        if verbose:
            data["evidence"] = self.evidence
        return data


def _failed(entry: ServerEntry, layer: str, error: str, fix: str,
            evidence: list[str] | None = None) -> Verdict:
    return Verdict(
        name=entry.name, status="FAILED", layer=layer, error=error, fix=fix,
        config_source=entry.config_source, transport=entry.transport,
        evidence=evidence or [],
    )


def _connected(entry: ServerEntry, evidence: list[str] | None = None) -> Verdict:
    return Verdict(
        name=entry.name, status="CONNECTED", config_source=entry.config_source,
        transport=entry.transport, evidence=evidence or [],
    )


# ------------------------------------------------------------ fix builders ---

def _command_display(entry: ServerEntry) -> str:
    parts = [entry.command] if entry.command else []
    parts.extend(entry.args)
    return " ".join(parts) if parts else "<command>"


def _fix_spawn_missing(entry: ServerEntry) -> str:
    binary = (entry.command or "").split("/")[-1]
    return (
        f"{binary} is not installed or not on PATH — install it "
        f"(e.g. npm install -g {binary}) or fix PATH, then re-run this check"
    )


def _fix_spawn_exited(entry: ServerEntry, exit_code) -> str:
    return (
        f"run '{_command_display(entry)}' in a terminal and read its error output "
        f"(exit code {exit_code}), fix the startup error, then re-run this check"
    )


def _fix_env_missing(entry: ServerEntry, var: str) -> str:
    return (
        f"export {var}=<value>  # then re-run this check "
        f"(set {var} in your shell or in the server's env)"
    )


def _fix_handshake_closed(entry: ServerEntry) -> str:
    if entry.url:
        # Remote (SSE / streamable-HTTP) server: there is no local command
        # to run — the fix names the URL and the re-add form for it.
        return (
            f"check the server at {entry.url} is running, then re-run this "
            f"check — if it is not running, start it; if it moved, re-add "
            f"it: claude mcp remove {entry.name} && claude mcp add "
            f"{entry.name} --transport {entry.transport} {entry.url}"
        )
    return (
        f"run '{_command_display(entry)}' in a terminal and read its error output, "
        f"then fix the startup error or re-add the server: "
        f"claude mcp remove {entry.name} && claude mcp add {entry.name} -- {_command_display(entry)}"
    )


def _fix_handshake_timeout(entry: ServerEntry, timeout: float) -> str:
    config = entry.config_source or "<config>"
    return (
        f"check what makes the server slow to start, then confirm with a longer "
        f"timeout: python3 mcp-failed-to-connect check {config} --timeout 60 "
        f"--server {entry.name}"
    )


def _fix_handshake_polluted(entry: ServerEntry) -> str:
    return (
        "silence the server's stdout logging (redirect logs to stderr, "
        "e.g. console.error / logging to stderr) — MCP speaks JSON-RPC on "
        "stdout, so any banner or log line there breaks the handshake"
    )


def _fix_handshake_401(entry: ServerEntry) -> str:
    var = _auth_var_name(entry)
    if var:
        return (
            f"export {var}=<token>  # then make the server entry send it, e.g. "
            f"claude mcp add {entry.name} --transport http {entry.url or '<url>'} "
            f"-H \"Authorization: Bearer ${{{var}}}\""
        )
    return (
        f"claude mcp login {entry.name}  # or add an Authorization header: "
        f"claude mcp add {entry.name} --transport http {entry.url or '<url>'} "
        f"-H \"Authorization: Bearer $TOKEN\""
    )


def _auth_var_name(entry: ServerEntry) -> str | None:
    """The env var name behind the entry's auth, if one is referenced."""
    from .config import ENV_REF_RE

    for value in list(entry.headers.values()) + list(entry.env.values()):
        match = ENV_REF_RE.search(value)
        if match:
            return match.group(1)
        lowered = value.lower()
        if "bearer" in lowered or "authorization" in lowered:
            return None
    return None


def _fix_tools(entry: ServerEntry) -> str:
    if entry.url:
        # Remote server: no local command to run.
        return (
            f"check the server at {entry.url} implements tools/list, then "
            f"update the server package and re-run this check"
        )
    return (
        f"run '{_command_display(entry)}' in a terminal and check the server "
        f"implements tools/list, then update the server package and re-run this check"
    )


# ------------------------------------------------- Claude-side error mapping ---

# Claude Code's own status strings (from `claude mcp list` / `claude mcp get`
# and the ~/.claude/debug log), each mapped to the layer it belongs to and
# the fix Claude Code itself documents. Order matters: the first matching
# pattern wins.
CLAUDE_ERROR_MAP: list[tuple[re.Pattern, str, str]] = [
    (
        re.compile(r"blocked by enterprise managed policy", re.I),
        "Claude-side",
        "ask your workspace admin to allow this server in managed settings "
        "(allowedMcpServers) — an organization policy blocks it, no config "
        "change on your side can fix it",
    ),
    (
        re.compile(r"pending approval", re.I),
        "Claude-side",
        "run `claude` in the project and approve the server when prompted "
        "(project .mcp.json servers need one interactive approval)",
    ),
    (
        re.compile(r"\brejected\b", re.I),
        "Claude-side",
        "claude mcp reset-project-choices  # then restart Claude Code and "
        "approve the server when prompted",
    ),
    (
        re.compile(r"needs authentication|needs you to sign in|not authenticated|invalid.*token|token.*expired", re.I),
        "Env",
        "claude mcp login {name}  # or run /mcp in a session, select {name}, and sign in",
    ),
    (
        re.compile(r"ENOENT|spawn .* ENOENT|command not found|not found.*PATH", re.I),
        "Spawn",
        "install the server binary or fix PATH, then re-run this check "
        "(see the Spawn fix for this server)",
    ),
    (
        re.compile(r"CONNECTION_CLOSED|connection closed|exited.*handshake|server exited", re.I),
        "Handshake",
        "run the server command in a terminal and read its error output",
    ),
    (
        re.compile(r"MCP error -32000|error -32000", re.I),
        "Handshake",
        "check the server's logs for why it rejected the handshake, update "
        "the server package, then re-run this check",
    ),
    (
        re.compile(r"timed? ?out|timeout|30 ?s", re.I),
        "Handshake",
        "check what makes the server slow to start, then confirm with a "
        "longer timeout: python3 mcp-failed-to-connect check {config} --timeout 60",
    ),
    (
        re.compile(r"tools fetch failed|tools/list|no tools", re.I),
        "Tools",
        "check the server implements tools/list, update the server package, "
        "then re-run this check",
    ),
    (
        re.compile(r"HTTP 401|401 Unauthorized", re.I),
        "Env",
        "claude mcp login {name}  # or add an Authorization header to the server entry",
    ),
]


def map_claude_error(text: str, entry: ServerEntry) -> tuple[str, str] | None:
    """Map Claude Code's exact error string to (layer, fix).

    Returns ``None`` when the text matches no known Claude-side error.
    """
    for pattern, layer, fix in CLAUDE_ERROR_MAP:
        if pattern.search(text):
            return layer, fix.format(
                name=entry.name, config=entry.config_source or "<config>")
    return None


def read_claude_status(name: str, home: str | None = None,
                       timeout: float = 5.0) -> str | None:
    """Collect Claude Code's own failure text for one server, if available.

    Reads the ``Issue:`` line from ``claude mcp get <name>`` (when the
    ``claude`` binary exists) and scans ``~/.claude/debug`` log files for
    lines naming the server. Returns the most specific failure text found,
    or ``None`` when Claude Code reports nothing about this server.
    """
    if home is None:
        home = os.path.expanduser("~")
    issue_texts: list[str] = []
    status_texts: list[str] = []

    claude_bin = shutil.which("claude")
    if claude_bin:
        try:
            proc = subprocess.run(
                [claude_bin, "mcp", "get", name],
                capture_output=True, text=True, timeout=timeout,
            )
            output = (proc.stdout or "") + "\n" + (proc.stderr or "")
            for line in output.splitlines():
                stripped = line.strip()
                if stripped.lower().startswith("issue:"):
                    issue_texts.append(stripped[len("issue:"):].strip())
                elif "status:" in stripped.lower():
                    status_texts.append(stripped)
        except (OSError, subprocess.TimeoutExpired):
            pass

    debug_dir = os.path.join(home, ".claude", "debug")
    if os.path.isdir(debug_dir):
        log_files = sorted(
            glob.glob(os.path.join(debug_dir, "*")),
            key=lambda p: os.path.getmtime(p), reverse=True,
        )[:3]
        for path in log_files:
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as handle:
                    handle.seek(0, os.SEEK_END)
                    size = handle.tell()
                    handle.seek(max(0, size - 50_000))
                    tail = handle.read()
            except OSError:
                continue
            for line in tail.splitlines():
                if name in line and map_claude_error(line, _bare_entry(name)):
                    issue_texts.append(line.strip()[:300])
                    break
    # The Issue line is the precise failure; a Status line is the fallback.
    if issue_texts:
        return issue_texts[0]
    if status_texts:
        return status_texts[0]
    return None


def _bare_entry(name: str) -> ServerEntry:
    return ServerEntry(name=name, transport="stdio", config_source="")


def _apply_claude_status(entry: ServerEntry, verdict: Verdict,
                         claude_text: str | None) -> Verdict:
    """Refine a verdict with Claude Code's own failure text, when present.

    - Probe FAILED + Claude names a different layer: Claude's error is the
      one the user actually sees, so its layer + fix win; the probe result
      stays in the evidence.
    - Probe CONNECTED + Claude reports a failure: report FAILED at the
      Claude-side layer — the server works when probed, so the likely cause
      is a stale status or an approval/policy state Claude enforces.
    - No Claude text: the probe verdict stands unchanged.
    """
    if claude_text is None:
        return verdict
    mapped = map_claude_error(claude_text, entry)
    if mapped is None:
        verdict.evidence.append(f"claude status: {claude_text[:200]}")
        return verdict
    layer, fix = mapped
    verdict.evidence.append(f"claude status: {claude_text[:200]}")
    if verdict.status == "CONNECTED":
        return Verdict(
            name=entry.name, status="FAILED", layer=layer,
            error=f"Claude Code reports: {claude_text[:200]} (probe connected — "
                  "likely a stale status, approval, or policy state; restart Claude Code after fixing)",
            fix=fix, config_source=entry.config_source,
            transport=entry.transport, evidence=verdict.evidence,
        )
    if verdict.layer != layer:
        verdict.layer = layer
        verdict.fix = fix
        verdict.error = f"Claude Code reports: {claude_text[:200]}"
    return verdict


# ------------------------------------------------------------- layer checks ---

def _check_config(entry: ServerEntry) -> Verdict | None:
    """Layer 1 — the entry has what its transport needs. None = pass."""
    if entry.transport == "stdio":
        if not entry.command:
            return _failed(
                entry, "Config", "missing 'command' for stdio server",
                f"add a command to the server entry, e.g. "
                f"claude mcp add {entry.name} -- <command> [args...]",
            )
    elif entry.transport in ("sse", "http"):
        if not entry.url:
            return _failed(
                entry, "Config", f"missing 'url' for {entry.transport} server",
                f"add a url to the server entry, e.g. "
                f"claude mcp add {entry.name} --transport {entry.transport} <url>",
            )
    else:
        return _failed(
            entry, "Config",
            f"unknown transport '{entry.transport}' (expected stdio, sse, or http)",
            f"set the server entry's type to stdio, sse, or http, e.g. "
            f"claude mcp remove {entry.name} && claude mcp add {entry.name} -- <command>",
        )
    return None


def _check_spawn(entry: ServerEntry) -> Verdict | None:
    """Layer 2 — the stdio command starts and stays alive briefly. None = pass.

    A server that dies on start naming a missing env var in its stderr is
    reported at the Env layer instead (see find_missing_env_var) — the
    failure is a missing variable, not a broken binary.
    """
    if entry.transport != "stdio":
        return None
    proc, error = spawn_stdio(entry)
    if proc is None:
        if error and error.startswith("ENOENT"):
            return _failed(entry, "Spawn", error, _fix_spawn_missing(entry))
        return _failed(
            entry, "Spawn", error or "failed to start",
            f"run '{_command_display(entry)}' in a terminal and read its error output",
        )
    try:
        started = time.monotonic()
        exited = None
        while time.monotonic() - started < SPAWN_GRACE_SECONDS:
            exited = proc.poll()
            if exited is not None:
                break
            time.sleep(0.02)
        if exited is not None:
            # The server died on start. Its stderr sometimes names the env
            # var it is missing — in that case the failure is Env, not
            # Spawn. Only the variable NAME is ever taken from stderr; the
            # raw text may contain secrets and is never printed.
            var = find_missing_env_var(read_bounded_stderr(proc))
            if var:
                return _failed(
                    entry, "Env",
                    f"missing required environment variable: {var}",
                    _fix_env_missing(entry, var),
                )
            return _failed(
                entry, "Spawn",
                f"server exited immediately (exit code {exited}) before handshake",
                _fix_spawn_exited(entry, exited),
            )
    finally:
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass
    return None


def _check_env(entry: ServerEntry) -> Verdict | None:
    """Layer 3 — required env vars are set and non-empty. None = pass."""
    missing = missing_env_names(entry)
    if not missing:
        return None
    var = missing[0]
    return _failed(
        entry, "Env", f"missing required environment variable: {var}",
        _fix_env_missing(entry, var),
    )


def _probe_result_to_verdict(entry: ServerEntry, result: ProbeResult,
                             timeout: float) -> Verdict:
    """Map a probe failure to its layer + fix; a success is CONNECTED."""
    if result.ok:
        return _connected(entry, result.evidence)
    error = result.error
    if "timed out" in error:
        return _failed(entry, "Handshake", error,
                       _fix_handshake_timeout(entry, timeout), result.evidence)
    if "non-JSON output to stdout" in error:
        return _failed(entry, "Handshake", error,
                       _fix_handshake_polluted(entry), result.evidence)
    if "HTTP 401" in error:
        return _failed(entry, "Handshake", error,
                       _fix_handshake_401(entry), result.evidence)
    if "CONNECTION_CLOSED" in error or "exited during" in error:
        return _failed(entry, "Handshake", error,
                       _fix_handshake_closed(entry), result.evidence)
    if "MCP error -32000" in error:
        return _failed(entry, "Handshake", error,
                       _fix_handshake_closed(entry), result.evidence)
    if "tools/list" in error:
        return _failed(entry, "Tools", error,
                       _fix_tools(entry), result.evidence)
    if "server exited immediately" in error:
        if "missing environment variable:" in error:
            # Same early-exit env-var case as the Spawn layer, caught in the
            # race window between the Spawn check and the handshake probe.
            var = error.rsplit("missing environment variable:", 1)[1].strip()
            return _failed(
                entry, "Env",
                f"missing required environment variable: {var}",
                _fix_env_missing(entry, var), result.evidence,
            )
        return _failed(entry, "Spawn", error,
                       _fix_spawn_exited(entry, "?"), result.evidence)
    return _failed(entry, "Handshake", error,
                   _fix_handshake_closed(entry), result.evidence)


def diagnose_server(entry: ServerEntry, timeout: float = 30.0,
                    check_claude_status: bool = True,
                    home: str | None = None) -> Verdict:
    """Run one server through the six layers, stopping at the first failure."""
    verdict = _check_config(entry)
    if verdict is not None:
        return verdict
    verdict = _check_spawn(entry)
    if verdict is not None:
        return verdict
    verdict = _check_env(entry)
    if verdict is not None:
        return verdict

    if entry.transport == "stdio":
        result = probe_stdio(entry, timeout)
    elif entry.transport == "sse":
        result = probe_sse(entry, timeout)
    else:
        result = probe_http(entry, timeout)
    verdict = _probe_result_to_verdict(entry, result, timeout)

    if check_claude_status:
        claude_text = read_claude_status(entry.name, home=home)
        verdict = _apply_claude_status(entry, verdict, claude_text)
    return verdict
