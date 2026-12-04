"""HTTP + SSE probe tests — the auth fixture and the SSE fixture.

All servers run on 127.0.0.1; no network access is used.
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from conftest import RunningServer, free_port, run_cli, write_config  # noqa: E402
from mcp_failed_to_connect.config import ServerEntry  # noqa: E402
from mcp_failed_to_connect.diagnose import diagnose_server  # noqa: E402


def _http_entry(name, port, headers=None):
    return ServerEntry(
        name=name, transport="http", config_source="test",
        url=f"http://127.0.0.1:{port}/mcp", headers=headers or {},
    )


class TestHttpProbe(unittest.TestCase):
    def test_server_needing_auth_fails_401(self):
        port = free_port()
        with RunningServer("http-auth.py", port):
            verdict = diagnose_server(_http_entry("remote", port),
                                      check_claude_status=False)
        self.assertEqual(verdict.status, "FAILED")
        self.assertEqual(verdict.layer, "Handshake")
        self.assertIn("401", verdict.error)
        self.assertIn("Authorization", verdict.fix)
        self.assertTrue("Bearer $TOKEN" in verdict.fix
                        or "Bearer ${" in verdict.fix)

    def test_server_connects_with_auth_header(self):
        port = free_port()
        with RunningServer("http-auth.py", port):
            verdict = diagnose_server(
                _http_entry("remote", port,
                            {"Authorization": "Bearer test-token"}),
                check_claude_status=False,
            )
        self.assertEqual(verdict.status, "CONNECTED")

    def test_missing_env_var_in_header_fails_at_env(self):
        os.environ.pop("DEMO_HTTP_TOKEN", None)
        port = free_port()
        with RunningServer("http-auth.py", port):
            verdict = diagnose_server(
                _http_entry("remote", port,
                            {"Authorization": "Bearer ${DEMO_HTTP_TOKEN}"}),
                check_claude_status=False,
            )
        self.assertEqual(verdict.status, "FAILED")
        self.assertEqual(verdict.layer, "Env")
        self.assertIn("DEMO_HTTP_TOKEN", verdict.error)

    def test_unreachable_server_is_handshake_failure(self):
        port = free_port()  # nothing listening
        verdict = diagnose_server(_http_entry("down", port),
                                  check_claude_status=False)
        self.assertEqual(verdict.status, "FAILED")
        self.assertEqual(verdict.layer, "Handshake")
        self.assertIn("CONNECTION_CLOSED", verdict.error)

    def test_unreachable_server_fix_names_url_not_command(self):
        """Fix (perfection pass): an unreachable remote server's fix must
        name the URL and the --transport re-add form — never a literal
        ``<command>`` placeholder (there is no local command to run)."""
        port = free_port()  # nothing listening
        url = f"http://127.0.0.1:{port}/mcp"
        verdict = diagnose_server(_http_entry("down", port),
                                  check_claude_status=False)
        self.assertEqual(verdict.layer, "Handshake")
        self.assertNotIn("<command>", verdict.fix)
        self.assertIn(url, verdict.fix)
        self.assertIn(f"claude mcp add down --transport http {url}",
                      verdict.fix)

    def test_unreachable_sse_server_fix_names_url_not_command(self):
        port = free_port()  # nothing listening
        entry = ServerEntry(
            name="sse-down", transport="sse", config_source="test",
            url=f"http://127.0.0.1:{port}/sse",
        )
        verdict = diagnose_server(entry, check_claude_status=False)
        self.assertEqual(verdict.status, "FAILED")
        self.assertEqual(verdict.layer, "Handshake")
        self.assertNotIn("<command>", verdict.fix)
        self.assertIn(f"http://127.0.0.1:{port}/sse", verdict.fix)


class TestSseProbe(unittest.TestCase):
    def test_sse_server_connects(self):
        port = free_port()
        with RunningServer("sse.py", port):
            entry = ServerEntry(
                name="sse", transport="sse", config_source="test",
                url=f"http://127.0.0.1:{port}/sse",
            )
            verdict = diagnose_server(entry, check_claude_status=False)
        self.assertEqual(verdict.status, "CONNECTED")


class TestHttpCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_cli_http_auth_via_json(self):
        port = free_port()
        with RunningServer("http-auth.py", port):
            config = write_config(
                os.path.join(self.tmp.name, "http.json"),
                {"remote": {"url": f"http://127.0.0.1:{port}/mcp"}},
            )
            result = run_cli("check", str(config), "--json",
                             "--no-claude-status")
        self.assertEqual(result.returncode, 1)
        data = json.loads(result.stdout)
        self.assertEqual(len(data["servers"]), 1)
        server = data["servers"][0]
        self.assertEqual(server["status"], "FAILED")
        self.assertEqual(server["layer"], "Handshake")
        self.assertEqual(server["transport"], "http")
        self.assertIn("401", server["error"])

    def test_cli_unreachable_http_fix_names_url_in_human_and_json(self):
        port = free_port()  # nothing listening
        url = f"http://127.0.0.1:{port}/mcp"
        config = write_config(
            os.path.join(self.tmp.name, "down.json"),
            {"down": {"url": url}},
        )
        for extra in ([], ["--json"]):
            with self.subTest(extra=extra):
                result = run_cli("check", str(config), "--no-claude-status",
                                 *extra)
                self.assertEqual(result.returncode, 1)
                self.assertNotIn("<command>", result.stdout)
                self.assertIn(url, result.stdout)
                self.assertIn("CONNECTION_CLOSED", result.stdout)
                if extra:
                    data = json.loads(result.stdout)
                    fix = data["servers"][0]["fix"]
                    self.assertNotIn("<command>", fix)
                    self.assertIn(
                        f"claude mcp add down --transport http {url}", fix)


if __name__ == "__main__":
    unittest.main()
