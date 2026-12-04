# Release Checklist — claude-mcp-failed-to-connect (Day 6, 2026-12-02)

Status: **Docs done — README rewritten and verified. NOT published. No repo created, no push made. QA checks by other agents still pending (see QA record below).**

## Repo

- **Name:** `claude-mcp-failed-to-connect`
- **Description:** Diagnose why a Claude Code MCP server shows "Failed to connect" — names the failing layer and the exact fix command, including remote HTTP/SSE servers and Claude Code's own status surface.
- **Visibility:** public, MIT license
- **Local dir:** `~/workspace/github-engine/repos/claude-mcp-failed-to-connect/`
- **Local git:** not initialised yet (no git repo in the local dir at Docs time)
- **Live URL:** not created yet — `https://github.com/toukirtasnim/claude-mcp-failed-to-connect` will resolve after approval + publish

## Topics (10)

claude-code, mcp, model-context-protocol, debugging, cli, developer-tools, python, json-rpc, ai-agents, troubleshooting

## What it is

Offline Python-stdlib CLI (Python 3.9+, no dependencies) that diagnoses why a Claude Code MCP server shows "Failed to connect". Auto-discovers servers from project `.mcp.json`, `~/.claude.json` and `~/.claude/settings.json` (all three transports: stdio, SSE, streamable HTTP), then probes each server layer by layer — 1. Config, 2. Spawn, 3. Env, 4. Handshake, 5. Tools, 6. Claude-side status — and prints one line per server: `CONNECTED`, or `FAILED` with the failing layer, the exact error, and the exact fix command. `--json` for scripting; exit codes 0 / 1 / 2. Diagnosis only — it never edits configs and never runs the fix. Secrets are redacted in all output (names only, values never printed). Ships a demo library: 1 good + 5 broken servers.

## Demand evidence + gap

- Search phrase: "MCP server failed to connect Claude Code" / "claude code mcp server failed to connect". Urgency 9/10.
- Existing: `realwigu/mcp-doctor` (4★) reports OK/FAIL per server only — never names the failing layer or gives the fix, does not read Claude Code's own failure surface, requires Node. `vasikmansuri/agentconfig-doctor` (13★) statically lints config only — never runs anything, so it cannot catch a server that is configured correctly but crashes, hangs, or rejects the handshake. MCP Inspector is a manual interactive Node workbench — does not auto-discover Claude Code servers and does not name the fix. `mcpdoctor-py` (PyPI v0.1.1, Nov 29, 2026) is the closest match — zero-dependency, stage-by-stage stdio checks, read-only, secrets redacted, `--json` — but it explicitly does NOT check remote (URL/HTTP) servers in v0.1 and does not read Claude Code's own status surface.
- Gap: Claude Code-native diagnosis — auto-discover its servers, read its own error strings, name the layer, print the fix — with zero dependencies — plus remote HTTP/SSE diagnosis, the two cases mcpdoctor-py v0.1 does not cover.

## Files (34 to push)

```
.gitignore
LICENSE (MIT, © 2026 Toukir Tasnim Chowdhury)
QA/release-checklist.md (this file)
README.md
examples/demo/.mcp.json
examples/demo/servers/crashing.py
examples/demo/servers/good.py
examples/demo/servers/http-auth.py
examples/demo/servers/polluting.py
examples/demo/servers/slow.py
mcp-failed-to-connect (wrapper; invoke via python3 — see note below)
mcp_failed_to_connect/__init__.py
mcp_failed_to_connect/__main__.py
mcp_failed_to_connect/cli.py
mcp_failed_to_connect/config.py
mcp_failed_to_connect/diagnose.py
mcp_failed_to_connect/output.py
mcp_failed_to_connect/probe.py
tests/conftest.py
tests/fixtures/servers/crashing.py
tests/fixtures/servers/echo-env.py
tests/fixtures/servers/good.py
tests/fixtures/servers/http-auth.py
tests/fixtures/servers/leaky-crash.py
tests/fixtures/servers/leaky-polluting.py
tests/fixtures/servers/missing-key.py
tests/fixtures/servers/polluting.py
tests/fixtures/servers/slow.py
tests/fixtures/servers/sse.py
tests/test_cli.py
tests/test_config.py
tests/test_diagnose.py
tests/test_probe_http.py
tests/test_probe_stdio.py
```

Not pushed: `SPEC.md` (internal engine spec, kept local only).

Note (Day 3 lesson applied): tests invoke the `mcp-failed-to-connect` wrapper through the Python interpreter, so they pass even if a checkout loses the executable bit. README tells users to `chmod +x` after cloning or run it as `python3 mcp-failed-to-connect ...`.

## QA record — Docs verification only (other checks pending)

This checklist was written by the Docs Agent. The README work below is verified in writing; the seven QA checks in QA_GATE.md are for the QA agents and are **not** claimed here — do not present this repo as READY until all seven pass.

**Docs — VERIFIED (2026-12-02, fresh copies in /tmp).** Every command in the README was run from a fresh copy of the repo directory:

1. Demo: `python3 mcp-failed-to-connect check examples/demo/.mcp.json` → 1 CONNECTED + 5 FAILED, exit 1, 31.7 s. README demo block is byte-identical to the real run modulo the checkout path (checked programmatically across two fresh copies).
2. `--json` demo → exit 1, valid JSON, all 6 servers with layers Spawn / Handshake. README JSON blocks match the real `--json` output, including the `\u2014` escape in the demo-missing fix string.
3. `--server demo-good` → `✓ demo-good CONNECTED`, exit 0. `--server demo-slow --timeout 2` → Handshake timeout after 2 s, exit 1. `--server demo-slow --timeout 60` → `✓ demo-slow CONNECTED`, exit 0, ~35 s.
4. `--help`, `--version` (0.1.0), `check --help` → exit 0. Auto-discovery from a project dir with no HOME config → demo-good CONNECTED, exit 0. `--verbose` → evidence lines (handshake protocolVersion, tools/list count).
5. Malformed config `{bad json` → exit 2 with the exact JSON error on stderr. Empty config `{"mcpServers": {}}` → exit 2, `no servers found`. No config at all (empty HOME, no project `.mcp.json`) → exit 2. Unknown `--server nope` → exit 2.
6. Tests: `python3 -m unittest discover -s tests` → **85 tests, OK, 31.3 s** (Python 3.12.3), run in the repo and from a fresh clone. Suite includes `test_sse_server_connects`, HTTP 401 with/without auth header, and redaction tests (env value / header value never printed; token printed to stdout and env value echoed to stdout never printed in human or `--json` output; secret in crash stderr never printed) — all passing. Also covers the early-exit env-var scan (`KeyError` naming the missing var → Env layer) and a test pinning the README layer-6 table to the code's exact fix strings.
7. README consistency: H1 carries the exact search phrase; first paragraph answers the search intent; all 6 required FAQ questions present; no paragraph over 3 lines in the quickstart sections (checked programmatically); no invented output — every output block is a real run.
8. Python 3.9+ claim: all package modules use `from __future__ import annotations`, no `match` statements and no 3.10+ runtime syntax found by static check; executed on Python 3.12.3 only. No third-party imports anywhere in `mcp_failed_to_connect/`.

**Fix round (2026-12-02, Builder — one fix + re-score per failing check).** Security: `format_human()` now redacts `error`/`fix` like `--json` already did, plus a bare `sk-…` token pattern; new fixtures/tests prove a token printed to stdout and a configured env value echoed to stdout never appear in human or JSON output. Consistency: FAQ stale-status wording corrected to the mapped layer; layer-6 table now carries the code's exact fix strings plus the missing HTTP 401 → Env row (pinned by a test that reads the README). Usefulness: README + SPEC + checklist now name mcpdoctor-py (PyPI v0.1.1, Nov 29, 2026, verified from its PyPI page) and the two differentiators — remote HTTP/SSE diagnosis and Claude Code's own status surface. Deepening: a stdio server exiting early with a missing-env-var name in stderr is now reported at the Env layer (name only, raw stderr never printed); no name → Spawn as before. Readability: tool-printed self-re-invocation fix commands now use `python3 mcp-failed-to-connect …`. Demo re-run after the fixes: 1 CONNECTED + 5 FAILED, exit 1, 31.7 s; README demo block re-verified byte-identical modulo the checkout path, JSON blocks unchanged.

**Perfection-pass round (2026-12-02, Builder).** Streaming: human verdicts now print as diagnosed (`flush=True`), config problems first; `--json` stays one batched object — proven by a test with a fast + 5 s-slow server (fast verdict arrives >2 s before the slow one). Remote fixes: `_fix_handshake_closed` and `_fix_tools` branch on URL entries — an unreachable HTTP/SSE server's fix names the URL and the `--transport http <name> <url>` re-add form, never a literal `<command>` (proven in human + `--json` output against a closed port, plus unit tests; stdio fixes unchanged). Demo determinism: `good.py` now waits up to 5 s for the demo HTTP server to bind 127.0.0.1:8931 before returning — full demo re-run 3× from a clean port, `demo-needs-auth` = `HTTP 401` every time, 31.7 s each. README: "Try the demo" now says the full demo starts the HTTP server itself and that checking `demo-needs-auth` alone needs `python3 examples/demo/servers/http-auth.py` first (verified: cold port → `CONNECTION_CLOSED`); SSE/HTTP FAQ rewritten without the test-suite citation (facts re-verified live: 401 → Handshake layer, connects with the header set). Demo output block re-verified byte-identical to the README modulo the checkout path; JSON blocks unchanged. Test count 77 → 85, all passing.

## Test output (final fresh copy, 2026-12-02)

```
$ python3 -m unittest discover -s tests
Ran 85 tests in 31.348s
OK
```

## Clean-copy output (final fresh copy)

```
$ python3 mcp-failed-to-connect check examples/demo/.mcp.json
✘ demo-crashing FAILED — Spawn: server exited immediately (exit code 1) before handshake — Fix: run 'python3 <checkout>/examples/demo/servers/crashing.py' in a terminal and read its error output (exit code 1), fix the startup error, then re-run this check
✓ demo-good CONNECTED
✘ demo-missing FAILED — Spawn: ENOENT: command not found: definitely-not-a-real-binary-xyz — Fix: definitely-not-a-real-binary-xyz is not installed or not on PATH — install it (e.g. npm install -g definitely-not-a-real-binary-xyz) or fix PATH, then re-run this check
✘ demo-needs-auth FAILED — Handshake: HTTP 401 Unauthorized: server needs an Authorization header — Fix: claude mcp login demo-needs-auth  # or add an Authorization header: claude mcp add demo-needs-auth --transport http http://127.0.0.1:8931/mcp -H "Authorization: Bearer $TOKEN"
✘ demo-noisy FAILED — Handshake: server printed non-JSON output to stdout before the handshake response: Starting my-server v1.2.3... ready! — Fix: silence the server's stdout logging (redirect logs to stderr, e.g. console.error / logging to stderr) — MCP speaks JSON-RPC on stdout, so any banner or log line there breaks the handshake
✘ demo-slow FAILED — Handshake: timed out after 30s waiting for initialize response — Fix: check what makes the server slow to start, then confirm with a longer timeout: python3 mcp-failed-to-connect check examples/demo/.mcp.json --timeout 60 --server demo-slow
(exit 1, 31.7 s)
```

## Caveats (stated plainly)

- **QA checks 1–7 in QA_GATE.md are NOT done by this Docs pass** — Code QA, Security & Fact, Consistency, Readability, Usefulness, Repo Polish, and UAT still need independent verdicts before this repo is READY. The verification above is Docs-scope only.
- **Python 3.9+ is verified by static analysis only** (future annotations, no 3.10+ runtime syntax); only Python 3.12.3 was available to execute.
- **README install URL does not resolve yet** (`https://github.com/toukirtasnim/claude-mcp-failed-to-connect.git`) — it goes live when the repo is created after approval. Same pre-publish pattern as Days 1–5.
- **No local git repo yet** in the repo dir — initialise on `main` before publishing (Day 3 lesson: push via a real git clone preserves the wrapper's executable bit; README also covers the `python3` fallback).
- **Demo output path in the README** shows the Docs verification checkout (`/tmp/mcp-docs-fresh/...`); a reader's path will differ. The README says so next to the output.

## Publish steps (only on Toukir's explicit approval in this run)

1. Create public repo `claude-mcp-failed-to-connect` (empty, MIT) — GitHub App create may fail 403; create via browser if so, and add the repo to the App installation before pushing.
2. Push the 34 files from `~/workspace/github-engine/repos/claude-mcp-failed-to-connect/` (main branch).
3. Set description + 10 topics above.
4. Verify live URL + clean-clone install (tests 85/85) and log in HISTORY.md.
5. Share on LinkedIn the same day as a SEPARATE post (own approval).
