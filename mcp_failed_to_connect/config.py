"""Config reader — find every MCP server Claude Code knows about.

Reads, never writes:
  * project ``.mcp.json`` (current directory)
  * ``~/.claude.json`` (top-level ``mcpServers`` and per-project ``mcpServers``)
  * ``~/.claude/settings.json``

Precedence: project ``.mcp.json`` first, then ``~/.claude.json``, then
``~/.claude/settings.json``. A server defined in more than one place is
reported once, from the highest-precedence source.

Transports: stdio (``command`` + ``args`` + ``env``), SSE (``url`` +
``headers``, ``"type": "sse"``), streamable HTTP (``url`` + ``headers``,
``"type": "http"`` or a bare ``url``).
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field

# Matches ${VAR} and ${VAR:-default} references in env values and headers.
ENV_REF_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")

# File extensions that mark a relative argument as a path to a script file.
SCRIPT_EXTENSIONS = (".py", ".js", ".mjs", ".cjs", ".ts", ".sh", ".exe")


@dataclass
class ServerEntry:
    """One MCP server as configured, before any probing."""

    name: str
    transport: str  # "stdio" | "sse" | "http"
    config_source: str  # path of the config file it came from
    command: str | None = None
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    url: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    raw: dict = field(default_factory=dict)


@dataclass
class ConfigProblem:
    """A config file that exists but cannot be parsed at all."""

    path: str
    error: str  # the exact JSON error from the parser


class ConfigError(Exception):
    """Raised when no usable config could be found at all (exit code 2)."""


def expand_env_refs(value: str, environ: dict[str, str] | None = None):
    """Expand ``${VAR}`` / ``${VAR:-default}`` in *value*.

    Returns ``(expanded, missing)`` where *missing* is the list of variable
    names referenced with no value in the environment and no default.
    The expanded text is only ever used to *run* the server; values are
    never printed (see :mod:`mcp_failed_to_connect.output`).
    """
    if environ is None:
        environ = os.environ
    missing: list[str] = []

    def _replace(match: "re.Match[str]") -> str:
        name = match.group(1)
        default = match.group(2)
        if name in environ and environ[name] != "":
            return environ[name]
        if default is not None:
            return default
        if name not in missing:
            missing.append(name)
        return ""

    return ENV_REF_RE.sub(_replace, value), missing


def missing_env_names(entry: ServerEntry, environ: dict[str, str] | None = None):
    """Names of env vars the entry needs but the environment does not supply.

    Covers ``${VAR}`` references in ``env`` values and header values, plus
    env values that are empty strings. Names only — values are never
    returned or printed.
    """
    if environ is None:
        environ = os.environ
    missing: list[str] = []
    for name, value in entry.env.items():
        if value == "":
            if name not in missing:
                missing.append(name)
            continue
        _, unresolvable = expand_env_refs(value, environ)
        for var in unresolvable:
            if var not in missing:
                missing.append(var)
    for value in entry.headers.values():
        _, unresolvable = expand_env_refs(value, environ)
        for var in unresolvable:
            if var not in missing:
                missing.append(var)
    return missing


def _resolve_relative_path(value: str, config_dir: str) -> str:
    """Resolve a relative script path against the config file's directory.

    Only touches values that look like a path to a script file (ending in
    a known script extension) and that actually exist next to the config
    file. Plain commands (``npx``, ``python3``) and flags are left alone.
    This is what makes the shipped demo library work from any working
    directory.
    """
    if not value or os.path.isabs(value):
        return value
    if not value.lower().endswith(SCRIPT_EXTENSIONS):
        return value
    candidate = os.path.join(config_dir, value)
    if os.path.isfile(candidate):
        return os.path.abspath(candidate)
    return value


def entry_from_dict(name: str, raw: dict, source: str) -> ServerEntry | None:
    """Build a ServerEntry from one ``mcpServers`` value.

    Returns ``None`` when the entry is not a JSON object (the caller then
    reports it as a Config-layer failure instead of crashing).
    """
    if not isinstance(raw, dict):
        return None
    config_dir = os.path.dirname(os.path.abspath(source))
    entry = ServerEntry(name=name, transport="stdio", config_source=source, raw=raw)
    entry_type = str(raw.get("type", "")).lower()
    command = raw.get("command")
    url = raw.get("url")
    if command is not None:
        entry.command = _resolve_relative_path(str(command), config_dir)
        entry.transport = "stdio"
    elif url is not None:
        entry.url = str(url)
        entry.transport = "sse" if entry_type == "sse" else "http"
    else:
        # No command and no URL: transport is unknown. Keep the entry so the
        # diagnosis can report it as a Config-layer failure with the fix.
        entry.transport = entry_type if entry_type else "unknown"
    args = raw.get("args") or []
    if isinstance(args, list):
        entry.args = [
            _resolve_relative_path(str(a), config_dir) if isinstance(a, str) else str(a)
            for a in args
        ]
    env = raw.get("env") or {}
    if isinstance(env, dict):
        entry.env = {str(k): str(v) for k, v in env.items()}
    headers = raw.get("headers") or {}
    if isinstance(headers, dict):
        entry.headers = {str(k): str(v) for k, v in headers.items()}
    return entry


def _servers_from_data(data, source: str):
    """Extract ServerEntry objects from one parsed config file.

    Understands the shapes Claude Code actually writes: a top-level
    ``mcpServers`` object, and (in ``~/.claude.json``) per-project
    ``mcpServers`` under ``projects``.
    """
    entries: list[ServerEntry] = []
    if not isinstance(data, dict):
        return entries
    servers = data.get("mcpServers")
    if isinstance(servers, dict):
        for name, raw in servers.items():
            entry = entry_from_dict(str(name), raw, source)
            if entry is not None:
                entries.append(entry)
    projects = data.get("projects")
    if isinstance(projects, dict):
        for project in projects.values():
            if not isinstance(project, dict):
                continue
            project_servers = project.get("mcpServers")
            if isinstance(project_servers, dict):
                for name, raw in project_servers.items():
                    entry = entry_from_dict(str(name), raw, source)
                    if entry is not None:
                        entries.append(entry)
    return entries


def load_config_file(path: str):
    """Load one config file.

    Returns ``(entries, problem)``: *entries* is the list of servers found
    (empty when the file has none), *problem* is a :class:`ConfigProblem`
    when the file exists but is not valid JSON, else ``None``.
    Raises :class:`ConfigError` when the file does not exist.
    """
    if not os.path.isfile(path):
        raise ConfigError(f"config file not found: {path}")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except json.JSONDecodeError as exc:
        return [], ConfigProblem(path=path, error=str(exc))
    except OSError as exc:
        return [], ConfigProblem(path=path, error=str(exc))
    return _servers_from_data(data, path), None


def discover_config_paths(cwd: str | None = None, home: str | None = None):
    """The three Claude Code config sources, in precedence order."""
    if cwd is None:
        cwd = os.getcwd()
    if home is None:
        home = os.path.expanduser("~")
    return [
        os.path.join(cwd, ".mcp.json"),
        os.path.join(home, ".claude.json"),
        os.path.join(home, ".claude", "settings.json"),
    ]


def load_servers(config_path: str | None = None, cwd: str | None = None,
                 home: str | None = None):
    """Load servers from one explicit config or by auto-discovery.

    Returns ``(entries, problems)``. *problems* holds one
    :class:`ConfigProblem` per unreadable config file found during
    auto-discovery; the caller reports each as a Config-layer failure.

    Raises :class:`ConfigError` (exit code 2) when an explicit config is
    unreadable, when no config file exists at all, or when no servers
    were found anywhere.
    """
    if config_path is not None:
        entries, problem = load_config_file(config_path)
        if problem is not None:
            raise ConfigError(f"{config_path}: {problem.error}")
        if not entries:
            raise ConfigError(f"no servers found in {config_path}")
        return entries, []

    entries: list[ServerEntry] = []
    problems: list[ConfigProblem] = []
    seen: set[str] = set()
    found_any_file = False
    for path in discover_config_paths(cwd=cwd, home=home):
        if not os.path.isfile(path):
            continue
        found_any_file = True
        file_entries, problem = load_config_file(path)
        if problem is not None:
            problems.append(problem)
            continue
        for entry in file_entries:
            if entry.name in seen:
                continue  # same server in two places: first source wins
            seen.add(entry.name)
            entries.append(entry)
    if not found_any_file and not problems:
        raise ConfigError(
            "no MCP config found — looked for .mcp.json, ~/.claude.json "
            "and ~/.claude/settings.json"
        )
    if not entries and not problems:
        raise ConfigError("no servers found in any MCP config")
    return entries, problems
