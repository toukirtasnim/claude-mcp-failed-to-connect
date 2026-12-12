# Changelog

## 0.1.1 — 2026-12-12
- Repo Standard v2 upgrade: hero visual, fast one-command demo
  (`sh examples/demo.sh`, a 3-server subset; the full 6-server demo is unchanged),
  before/after on the first screen, Troubleshooting table, cross-links to sibling
  Claude Code diagnosers, issue templates, CONTRIBUTING, and CI running the test
  suite plus the demo. Install no longer mentions `chmod` — `python3` is the
  documented run path. No tool behaviour changed.

## 0.1.0 — 2026-12-02
- Six-layer MCP diagnosis (Config, Spawn, Env, Handshake, Tools, Claude-side
  status) for stdio, SSE, and streamable-HTTP servers, with the exact fix command
  per failure, `--json`, `--timeout`, `--verbose`, secret redaction, documented
  exit codes, and 85 tests. Python 3.9+ standard library only.
