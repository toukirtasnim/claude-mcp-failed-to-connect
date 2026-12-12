#!/bin/sh
# Fast demo: 3 of the 6 demo servers, a few seconds, no setup.
# Run from the repo root: sh examples/demo.sh
#
# The full 6-server demo (including demo-slow, which waits out the
# 30-second timeout on purpose) is:
#   python3 mcp-failed-to-connect check examples/demo/.mcp.json
#
# Note: the FAILED steps exit 1 on purpose -- exit 1 means at least one
# server failed, which is the expected demo result.
cd "$(dirname "$0")/.."
echo "== demo-good (expect CONNECTED, exit 0) =="
python3 mcp-failed-to-connect check examples/demo/.mcp.json --server demo-good
echo "exit code: $?"
echo
echo "== demo-missing (expect FAILED at Spawn, exit 1) =="
python3 mcp-failed-to-connect check examples/demo/.mcp.json --server demo-missing
echo "exit code: $?"
echo
echo "== demo-noisy (expect FAILED at Handshake, exit 1) =="
python3 mcp-failed-to-connect check examples/demo/.mcp.json --server demo-noisy
echo "exit code: $?"
