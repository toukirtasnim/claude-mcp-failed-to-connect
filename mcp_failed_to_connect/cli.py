"""CLI — mcp-failed-to-connect check [CONFIG]

Exit codes: 0 = every server connected; 1 = at least one server failed;
2 = usage / config error (no config found, config unreadable, bad flag).
Exit code 2 is never used for a server failure.
"""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .config import ConfigError, ConfigProblem, ServerEntry, load_servers
from .diagnose import Verdict, _failed, diagnose_server
from .output import build_redactor, format_human, format_json


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mcp-failed-to-connect",
        description=(
            "Diagnose why a Claude Code MCP server shows 'Failed to connect' — "
            "names the failing layer and the exact fix command."
        ),
    )
    parser.add_argument("--version", action="version",
                        version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command")
    check = sub.add_parser(
        "check",
        help="check the MCP servers in CONFIG (default: auto-discover)",
        description=(
            "Check the MCP servers in CONFIG (default: auto-discover "
            ".mcp.json, ~/.claude.json, ~/.claude/settings.json). "
            "One verdict per server: CONNECTED, or FAILED with the failing "
            "layer and the exact fix command."
        ),
    )
    check.add_argument("config", nargs="?", default=None,
                       help="config file to check (default: auto-discover)")
    check.add_argument("--server", metavar="NAME", default=None,
                       help="check only the server named NAME")
    check.add_argument("--json", action="store_true",
                       help="machine-readable JSON on stdout")
    check.add_argument("--timeout", type=float, default=30.0, metavar="SECONDS",
                       help="per-server probe timeout in seconds (default: 30)")
    check.add_argument("--verbose", action="store_true",
                       help="add evidence lines (handshake response, debug-log excerpt)")
    check.add_argument("--no-claude-status", action="store_true",
                       help="skip layer 6 (Claude-side status mapping); diagnose by probing only")
    return parser


def _config_problem_verdict(problem: ConfigProblem) -> Verdict:
    """A config file that exists but is invalid JSON: a Config-layer failure."""
    entry = ServerEntry(name=problem.path, transport="config",
                        config_source=problem.path)
    return _failed(
        entry, "Config", f"{problem.path}: {problem.error}",
        f"fix the JSON in {problem.path} (run: python3 -m json.tool {problem.path})",
    )


def _error_exit(message: str, as_json: bool) -> int:
    if as_json:
        import json as _json

        print(_json.dumps({"error": message}, indent=2))
    else:
        print(f"Error: {message}", file=sys.stderr)
    return 2


def cmd_check(args) -> int:
    if args.timeout <= 0:
        return _error_exit("--timeout must be greater than 0", args.json)
    try:
        entries, problems = load_servers(args.config)
    except ConfigError as exc:
        return _error_exit(str(exc), args.json)

    if args.server is not None:
        wanted = [e for e in entries if e.name == args.server]
        if not wanted:
            return _error_exit(
                f"server '{args.server}' not found in config", args.json
            )
        entries = wanted

    redact = build_redactor(entries)
    # Human output streams: each verdict is printed the moment it is
    # diagnosed, so a slow server does not hide the fast verdicts behind
    # it. Config problems are cheap and print first, in order. --json
    # stays one batched object at the end (it must parse as valid JSON).
    verdicts: list[Verdict] = []
    if args.json:
        verdicts = [_config_problem_verdict(p) for p in problems]
        for entry in entries:
            verdicts.append(
                diagnose_server(
                    entry, timeout=args.timeout,
                    check_claude_status=not args.no_claude_status,
                )
            )
        print(format_json(verdicts, verbose=args.verbose, redact=redact))
    else:
        for problem in problems:
            verdict = _config_problem_verdict(problem)
            verdicts.append(verdict)
            for line in format_human(verdict, verbose=args.verbose, redact=redact):
                print(line, flush=True)
        for entry in entries:
            verdict = diagnose_server(
                entry, timeout=args.timeout,
                check_claude_status=not args.no_claude_status,
            )
            verdicts.append(verdict)
            for line in format_human(verdict, verbose=args.verbose, redact=redact):
                print(line, flush=True)
    return 0 if all(v.status == "CONNECTED" for v in verdicts) else 1


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "check":
        return cmd_check(args)
    parser.print_help()
    return 2
