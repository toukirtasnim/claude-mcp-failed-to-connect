# MCP server failed to connect in Claude Code? Find the layer and the fix in one command

You added an MCP server, `claude mcp list` says **✘ Failed to connect**, and nothing tells you which part broke or what to type to fix it.

This tool checks each of your MCP servers layer by layer and prints one line per server: `CONNECTED`, or `FAILED` with the failing layer and the exact fix command. One command, no setup — you get the answer in under 5 minutes.

[![tests](https://github.com/toukirtasnim/claude-mcp-failed-to-connect/actions/workflows/test.yml/badge.svg)](https://github.com/toukirtasnim/claude-mcp-failed-to-connect/actions/workflows/test.yml)

![mcp-failed-to-connect demo output: demo-good CONNECTED, demo-missing FAILED at Spawn with ENOENT, demo-noisy FAILED at Handshake for stdout pollution, demo-needs-auth HTTP 401, demo-slow timed out after 30 seconds](assets/claude-mcp-failed-to-connect.svg)

**Before:** `claude mcp list` says ✘ Failed to connect, and you guess which part broke.
**After:** one line per server naming the failing layer — Config, Spawn, Env, Handshake, Tools, or Claude-side status — with the exact fix command.

```text
$ python3 mcp-failed-to-connect check examples/demo/.mcp.json
✘ demo-crashing FAILED — Spawn: server exited immediately (exit code 1) before handshake — Fix: run 'python3 /tmp/mcp-verify/claude-mcp-failed-to-connect/examples/demo/servers/crashing.py' in a terminal and read its error output (exit code 1), fix the startup error, then re-run this check
✓ demo-good CONNECTED
✘ demo-missing FAILED — Spawn: ENOENT: command not found: definitely-not-a-real-binary-xyz — Fix: definitely-not-a-real-binary-xyz is not installed or not on PATH — install it (e.g. npm install -g definitely-not-a-real-binary-xyz) or fix PATH, then re-run this check
✘ demo-needs-auth FAILED — Handshake: HTTP 401 Unauthorized: server needs an Authorization header — Fix: claude mcp login demo-needs-auth  # or add an Authorization header: claude mcp add demo-needs-auth --transport http http://127.0.0.1:8931/mcp -H "Authorization: Bearer $TOKEN"
✘ demo-noisy FAILED — Handshake: server printed non-JSON output to stdout before the handshake response: Starting my-server v1.2.3... ready! — Fix: silence the server's stdout logging (redirect logs to stderr, e.g. console.error / logging to stderr) — MCP speaks JSON-RPC on stdout, so any banner or log line there breaks the handshake
✘ demo-slow FAILED — Handshake: timed out after 30s waiting for initialize response — Fix: check what makes the server slow to start, then confirm with a longer timeout: python3 mcp-failed-to-connect check examples/demo/.mcp.json --timeout 60 --server demo-slow
```

That output is real: it is the demo library shipped in `examples/demo/` (see [Try the demo](#try-the-demo)). Exit code is `1` because five servers failed. The path in the first line shows the checkout location on the machine that ran it; yours will differ.

## Install

Nothing to install. Python 3.9 or newer, standard library only — no `npm`, no `npx`, no third-party packages — so it runs on a machine where the MCP server's own runtime is the thing that's broken.

```bash
git clone https://github.com/toukirtasnim/claude-mcp-failed-to-connect.git
cd claude-mcp-failed-to-connect
python3 mcp-failed-to-connect check examples/demo/.mcp.json --server demo-good
```

## Try the demo

Fast version first — 3 of the 6 demo servers in a few seconds:

```bash
sh examples/demo.sh
```

Expected: `demo-good` CONNECTED (exit 0), `demo-missing` FAILED at Spawn (exit 1), `demo-noisy` FAILED at Handshake (exit 1).

The full demo library has one good server and five broken ones, each broken in a different way. The full one-command demo starts its own HTTP server (via `demo-good`) so the auth demo works:

```bash
python3 mcp-failed-to-connect check examples/demo/.mcp.json
```

Expected: 1 `CONNECTED`, 5 `FAILED`, each naming its own layer and fix. Exit code `1`, 31.7 seconds — `demo-slow` sleeps 35 seconds, past the 30-second timeout, and that wait is the point.

That HTTP server listens on 127.0.0.1:8931, on localhost only, and exits on its own after 3 minutes idle.

Checking `demo-needs-auth` on its own needs the server running first — start `python3 examples/demo/servers/http-auth.py` in a second terminal.

Without it, `demo-needs-auth` reports `CONNECTION_CLOSED` (connection refused) instead of the `HTTP 401` shown above.

Re-run it as JSON:

```bash
python3 mcp-failed-to-connect check examples/demo/.mcp.json --json
```

Exit code is `1`, and stdout parses as valid JSON with all six servers.

## Check your own servers

```bash
python3 mcp-failed-to-connect check            # auto-discover your configs
python3 mcp-failed-to-connect check .mcp.json  # or one config file
python3 mcp-failed-to-connect check --server my-server
python3 mcp-failed-to-connect check --json
python3 mcp-failed-to-connect check --timeout 60
python3 mcp-failed-to-connect check --verbose  # adds evidence lines
```

Auto-discovery reads, in precedence order: project `.mcp.json`, `~/.claude.json` (including per-project servers), `~/.claude/settings.json`.

A server defined in more than one place is reported once, from the highest-precedence source, with its source named. Config files are only ever read — never written, edited, or reordered.

## The six layers

Each server is probed in order, and diagnosis stops at the first layer that fails:

| # | Layer | What it checks | Typical failure it catches |
|---|-------|----------------|----------------------------|
| 1 | **Config** | Entry parses; required fields present (`command` for stdio, `url` for SSE/HTTP) | Missing `command`, malformed JSON, unknown transport |
| 2 | **Spawn** | The stdio command starts and stays alive long enough to speak | `ENOENT` — binary not found / not on PATH |
| 3 | **Env** | Required env vars from the entry are set and non-empty (names only — values never printed); a server that crashes on start naming a missing var is reported here too | Missing `API_KEY` / token the server needs |
| 4 | **Handshake** | JSON-RPC `initialize` gets a valid result within the timeout | `CONNECTION_CLOSED`, `MCP error -32000`, 30s timeout, HTTP 401 |
| 5 | **Tools** | `tools/list` returns a valid tool list | Server handshakes but serves no tools |
| 6 | **Claude-side status** | Claude Code's own failure surface: the `Issue:` line from `claude mcp get <name>` and the `~/.claude/debug` log | A server Claude already reports as failed is matched to its layer |

A server is `CONNECTED` only after a real handshake **and** a real `tools/list` — config presence alone is never enough. `--no-claude-status` skips layer 6 and diagnoses by probing only.

### Claude Code's own error strings

Layer 6 maps the exact strings Claude Code reports to a layer and a fix:

| Claude Code says | Layer | Fix |
|---|---|---|
| `ENOENT` | Spawn | install the server binary or fix PATH, then re-run this check (see the Spawn fix for this server) |
| `CONNECTION_CLOSED` | Handshake | run the server command in a terminal and read its error output |
| `MCP error -32000` | Handshake | check the server's logs for why it rejected the handshake, update the server package, then re-run this check |
| 30-second timeout | Handshake | check what makes the server slow to start, then confirm with a longer timeout: python3 mcp-failed-to-connect check <config> --timeout 60 |
| `Needs authentication` | Env | claude mcp login <name>  # or run /mcp in a session, select <name>, and sign in |
| `HTTP 401` / `401 Unauthorized` | Env | claude mcp login <name>  # or add an Authorization header to the server entry |
| `Pending approval` | Claude-side | run `claude` in the project and approve the server when prompted (project .mcp.json servers need one interactive approval) |
| `Rejected` | Claude-side | claude mcp reset-project-choices  # then restart Claude Code and approve the server when prompted |
| `Blocked by enterprise managed policy` | Claude-side | ask your workspace admin to allow this server in managed settings (allowedMcpServers) — an organization policy blocks it, no config change on your side can fix it |
| `Connected · tools fetch failed` | Tools | check the server implements tools/list, update the server package, then re-run this check |

## How this differs from mcpdoctor-py

[mcpdoctor-py](https://pypi.org/project/mcpdoctor-py/) (v0.1.1, released Nov 29, 2026) is a good zero-dependency Python tool for the stdio case: it finds client configs, checks every stdio server entry stage by stage, and prints which step failed, why, and the exact fix — read-only, with secrets redacted and `--json` output. This tool covers the two cases it does not:

- **Remote servers.** mcpdoctor-py v0.1 does not check remote (URL/HTTP) servers — it reports them as skipped. This tool probes SSE and streamable-HTTP servers with a real `initialize` + `tools/list`: an HTTP 401 without an `Authorization` header, for example, is a Handshake failure with the fix to log in or add the header.
- **Claude Code's own status surface.** This tool reads the `Issue:` line from `claude mcp get <name>` and the `~/.claude/debug` log, and maps Claude Code's exact error strings to a layer (see the table above) — so a failure Claude already reports is matched to its layer instead of re-diagnosed blindly.

If every server you run is a local stdio server, either tool will find the fault. Pick this one when you have remote servers, or want the diagnosis in Claude Code's own terms.

## Output and exit codes

Human output is one line per server. `--json` prints one JSON object and nothing else on stdout. A connected server looks like this (real output):

```json
{
  "servers": [
    {
      "name": "demo-good",
      "status": "CONNECTED",
      "layer": null,
      "error": null,
      "fix": null,
      "config_source": "examples/demo/.mcp.json",
      "transport": "stdio"
    }
  ]
}
```

A failed server adds the layer, the exact error, and the fix (real output from the demo run):

```json
{
  "name": "demo-missing",
  "status": "FAILED",
  "layer": "Spawn",
  "error": "ENOENT: command not found: definitely-not-a-real-binary-xyz",
  "fix": "definitely-not-a-real-binary-xyz is not installed or not on PATH \u2014 install it (e.g. npm install -g definitely-not-a-real-binary-xyz) or fix PATH, then re-run this check",
  "config_source": "examples/demo/.mcp.json",
  "transport": "stdio"
}
```

| Exit code | Meaning |
|---|---|
| `0` | Every server connected |
| `1` | At least one server failed |
| `2` | Usage / config error — no config found, config unreadable, bad flag, unknown `--server` name. Never used for a server failure. |

## What it does NOT do

- **No auto-fixing.** Diagnosis only — it prints the fix command, never runs it, and never edits `.mcp.json`, `~/.claude.json`, or `~/.claude/settings.json`. There is no `--fix` / `--apply` mode.
- **No secrets in output.** Env var *names* may be printed; env var *values* and header values are never printed, logged, or included in `--json`. Fix commands show placeholders (`export VAR=<value>`), never a real value.
- **No remote execution beyond the handshake probe.** For SSE / streamable-HTTP servers it sends only `initialize` + `tools/list` and stops. It never calls a tool, never sends a prompt, never runs remote code. Stdio servers are spawned only with the exact command you configured.
- No MCP server implementation, no MCP Inspector-style interactive UI, no server management (`claude mcp add` already does that), no monitoring daemon, no Node dependency.

## Troubleshooting

Problems with the tool itself, not your servers:

| Symptom | Cause | Fix |
|---|---|---|
| Exit 2, no config found / `no servers found` | Auto-discovery found no servers in `.mcp.json`, `~/.claude.json`, or `~/.claude/settings.json` | Pass a config explicitly: `python3 mcp-failed-to-connect check .mcp.json` |
| Exit 2, config is not valid JSON | The file you named has a JSON syntax error | Fix the JSON at the position the error names, then re-run |
| Exit 2, unknown `--server` name | The name is not in the config being checked | Check the spelling against the config, or drop `--server` to check every server |
| Demo `demo-needs-auth` reports `CONNECTION_CLOSED` instead of HTTP 401 | Its HTTP server isn't running — checking it on its own needs the server up first | Start `python3 examples/demo/servers/http-auth.py` in a second terminal, or run the full demo, which starts it via `demo-good` |
| The full demo takes ~30 seconds | `demo-slow` sleeps 35 seconds, past the 30-second timeout — the wait is the test | Use `sh examples/demo.sh` for the fast 3-server subset, or `--timeout 2` to fail slow servers sooner |
| It says CONNECTED but Claude Code still shows Failed to connect | Claude's own status is likely stale (layer 6 reports it when present) | Fix the cause layer 6 names, then restart Claude Code so it re-reads the server |

## FAQ

**What does "Failed to connect" mean?**
Claude Code tried to start your MCP server and establish an MCP session with it, and the session never came up. It does not say which step failed — the command, the environment, the handshake, or the tool list. This tool runs those steps one by one and names the first one that fails, with the exact error Claude Code reports and the command that fixes it.

**Does it fix the server for me?**
No. Diagnosis only. It prints the exact fix command — for example `npm install -g <package>` or `export <VAR>=<value>` — and you run it. It never edits your config files and never runs the fix itself.

**Does it work with SSE / streamable HTTP servers?**
Yes — remote servers get a real handshake, not a skip: stdio, SSE, and streamable HTTP are all probed with `initialize` + `tools/list` (SSE reads the `endpoint` event first). An HTTP server that answers 401 without an `Authorization` header comes back as a Handshake failure telling you to log in or add the header — and connects once the header is set.

**Do I need Node?**
No — not for this tool. It is pure Python 3 standard library. Your MCP server itself may still need Node (for example an `npx`-based server), and if that runtime is missing you will see a `Spawn: ENOENT` failure naming the binary to install.

**Is my API key / secret safe?**
Yes. Only env var and header *names* are ever printed. Values are replaced with `[redacted]` in all output, including `--json` and `--verbose` evidence lines. The test suite checks that a real env value and a real header value never appear in any output.

**What if my server is slow to start?**
Use `--timeout` to give it longer than Claude Code's 30-second default. Verified: `demo-slow` fails at the default timeout, fails in 2 seconds with `--timeout 2`, and connects with `python3 mcp-failed-to-connect check examples/demo/.mcp.json --timeout 60 --server demo-slow` (it takes about 35 seconds). If your server needs more than 30 seconds every time, Claude Code itself will still time out — a longer `--timeout` here confirms the server works, it does not change Claude Code's limit.

**Why does the demo take ~30 seconds?**
`demo-slow` sleeps 35 seconds before answering, past Claude Code's 30-second timeout. The wait is the test. Your own servers are checked with the same default 30-second per-server timeout; use `--timeout` to change it.

**It says CONNECTED but Claude Code still shows Failed to connect.**
Layer 6 reports Claude's own status when it has one. If the probe connects and Claude still reports a failure, the verdict is `FAILED` at the layer Claude's error maps to — `Needs authentication` → Env, `HTTP 401` → Env, `ENOENT` → Spawn, `CONNECTION_CLOSED` / `MCP error -32000` / a timeout → Handshake, `tools fetch failed` → Tools, and only `Pending approval`, `Rejected`, or `Blocked by enterprise managed policy` → Claude-side — with a note that the status is likely stale. Fix the cause, then restart Claude Code so it re-reads the server.

**A config file is malformed — what happens?**
An explicit config that is not valid JSON exits `2` with the exact JSON error on stderr. During auto-discovery, a malformed file is reported as a `FAILED — Config` line (with the exact JSON error) and the other config sources are still checked. An empty config (no servers) exits `2` with `no servers found`.

## Tests

Python standard library `unittest` only — no test dependencies:

```bash
python3 -m unittest discover -s tests
```

85 tests, all passing (verified in a fresh copy, 31 seconds, Python 3.12.3). The suite covers all six fixtures from the spec (good, crashing, slow with a reduced `--timeout` so the suite stays fast, missing binary, stdout-polluting, HTTP-needing-auth with and without the header, plus an SSE server), malformed/empty configs, `--json` validity, exit codes, redaction of secrets (including a token printed to stdout and a configured env value echoed to stdout, in both human and `--json` output), the early-exit env-var scan (`KeyError` naming the missing var → Env layer; a secret in crash stderr never printed), and the layer-6 table carrying the code's exact fix strings.

## Files

```text
mcp-failed-to-connect          # wrapper script (run as: python3 mcp-failed-to-connect ...)
mcp_failed_to_connect/
  __init__.py                  # version (0.1.0)
  __main__.py
  cli.py                       # argument parsing, exit codes
  config.py                    # config reader (3 sources, 3 transports)
  probe.py                     # stdio / streamable-HTTP / SSE probes
  diagnose.py                  # six layers + Claude-side error mapping
  output.py                    # human + JSON output, secret redaction
tests/                         # 85 tests (unittest) + fixtures
examples/demo/                 # demo library: 1 good + 5 broken servers
```

## More from this series

Other Claude Code diagnosers by the same author — each takes one exact error
message and returns the failing layer and the fix:

- [claude-hook-doctor](https://github.com/toukirtasnim/claude-hook-doctor) — a hook that doesn't fire: Loaded, Event, Matcher, or Handler — which layer failed, and the fix.
- [claude-prompt-too-long](https://github.com/toukirtasnim/claude-prompt-too-long) — "Prompt is too long": which of the 8 variants you hit, and what filled the context window.
- [claude-skill-doctor](https://github.com/toukirtasnim/claude-skill-doctor) — a Claude skill that won't trigger or load, diagnosed layer by layer.
- [claude-unknown-skill](https://github.com/toukirtasnim/claude-unknown-skill) — "Unknown skill" errors: why Claude Code can't see the skill you installed.

## License

MIT — see [LICENSE](LICENSE).
