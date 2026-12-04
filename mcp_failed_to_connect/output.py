"""Output — one line per server, or one JSON object.

Secrets discipline (binding): env var *values* and header values are never
printed, logged, or included in ``--json`` output. Only names may appear.
Evidence lines pass through :func:`redact` with every value the tool knows
about (configured env values and header values) before they reach stdout.
"""

from __future__ import annotations

import json
import re

from .config import ServerEntry, expand_env_refs
from .diagnose import Verdict

# Anything that looks like a credential value in free-form text.
_SECRET_PATTERNS = [
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-~+/=]{8,}"),
    re.compile(r"(?i)(api[_-]?key\s*[:=]\s*['\"]?)[A-Za-z0-9._\-]{8,}"),
    re.compile(r"(?i)(token\s*[:=]\s*['\"]?)[A-Za-z0-9._\-]{8,}"),
    # Bare API-key-style tokens (e.g. sk-...) printed by a server to stdout
    # or stderr: the value itself is secret even with no "token" label.
    re.compile(r"(sk-)[A-Za-z0-9._\-]{8,}"),
]


def build_redactor(entries: list[ServerEntry]):
    """Return a redact function that blanks every secret value in scope.

    Values collected: every configured env value (expanded) and header
    value, plus generic bearer/key/token patterns. Names are never redacted
    — only values.
    """
    values: set[str] = set()
    for entry in entries:
        for value in list(entry.env.values()) + list(entry.headers.values()):
            expanded, _missing = expand_env_refs(value)
            if len(expanded) >= 4:
                values.add(expanded)
            if len(value) >= 4 and "${" not in value:
                values.add(value)
    # Longest first so a value that contains another is blanked whole.
    ordered = sorted(values, key=len, reverse=True)

    def redact(text: str) -> str:
        if not text:
            return text
        for value in ordered:
            if value in text:
                text = text.replace(value, "[redacted]")
        for pattern in _SECRET_PATTERNS:
            text = pattern.sub(r"\1[redacted]", text)
        return text

    return redact


def format_human(verdict: Verdict, verbose: bool = False,
                 redact=None) -> list[str]:
    """One line per server (plus evidence lines with --verbose).

    The FAILED line is redacted exactly like the evidence lines and the
    JSON output: a server's stdout/stderr can echo a secret into ``error``
    or ``fix``, and the default (non-verbose) line must not leak it.
    """
    if verdict.status == "CONNECTED":
        lines = [f"✓ {verdict.name} CONNECTED"]
    else:
        error = redact(verdict.error) if redact and verdict.error else verdict.error
        fix = redact(verdict.fix) if redact and verdict.fix else verdict.fix
        lines = [
            f"✘ {verdict.name} FAILED — {verdict.layer}: {error} "
            f"— Fix: {fix}"
        ]
    if verbose:
        for item in verdict.evidence:
            text = redact(item) if redact else item
            lines.append(f"    evidence: {text}")
    return lines


def format_json(verdicts: list[Verdict], verbose: bool = False,
                redact=None) -> str:
    """One JSON object on stdout, nothing else on stdout."""
    servers = []
    for verdict in verdicts:
        data = verdict.as_dict(verbose=verbose)
        if redact is not None:
            for key in ("error", "fix"):
                if data.get(key):
                    data[key] = redact(data[key])
            if verbose:
                data["evidence"] = [redact(e) for e in data.get("evidence", [])]
        servers.append(data)
    return json.dumps({"servers": servers}, indent=2)
