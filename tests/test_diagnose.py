"""Layer-6 mapping tests — Claude Code's exact error strings — plus the
redaction rule: env values and header values never appear in any output."""

import json
import os
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from conftest import run_cli, stdio_server, write_config  # noqa: E402
from mcp_failed_to_connect.config import ServerEntry  # noqa: E402
from mcp_failed_to_connect.diagnose import (  # noqa: E402
    CLAUDE_ERROR_MAP,
    _apply_claude_status,
    _connected,
    _failed,
    _fix_handshake_closed,
    _fix_tools,
    diagnose_server,
    map_claude_error,
    read_claude_status,
)
from mcp_failed_to_connect.output import (  # noqa: E402
    build_redactor,
    format_human,
    format_json,
)

SERVERS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "fixtures", "servers")

CLAUDE_CASES = [
    ("spawn myserver ENOENT", "Spawn"),
    ("ENOENT: no such file or directory", "Spawn"),
    ("CONNECTION_CLOSED", "Handshake"),
    ("MCP error -32000: Connection closed", "Handshake"),
    ("server timed out after 30s", "Handshake"),
    ("Needs authentication", "Env"),
    ("Pending approval (run `claude` to approve)", "Claude-side"),
    ("Rejected", "Claude-side"),
    ("Blocked by enterprise managed policy", "Claude-side"),
    ("HTTP 401 Unauthorized", "Env"),
    ("Connected · tools fetch failed", "Tools"),
]


def _entry(name="srv"):
    return ServerEntry(name=name, transport="stdio", config_source="test",
                       command="some-binary")


class TestClaudeErrorMapping(unittest.TestCase):
    def test_error_strings_map_to_layers(self):
        for text, layer in CLAUDE_CASES:
            with self.subTest(text=text):
                mapped = map_claude_error(text, _entry())
                self.assertIsNotNone(mapped, text)
                self.assertEqual(mapped[0], layer)
                self.assertTrue(mapped[1])  # every mapping carries a fix

    def test_unknown_text_maps_to_nothing(self):
        self.assertIsNone(
            map_claude_error("something totally new happened", _entry()))

    def test_pending_approval_fix_is_run_claude_not_a_fake_command(self):
        _layer, fix = map_claude_error("Pending approval", _entry())
        self.assertIn("run `claude`", fix)
        self.assertNotIn("claude mcp approve", fix)  # no such command exists

    def test_rejected_fix_uses_reset_project_choices(self):
        _layer, fix = map_claude_error("Rejected", _entry())
        self.assertIn("claude mcp reset-project-choices", fix)

    def test_needs_auth_fix_uses_claude_mcp_login(self):
        _layer, fix = map_claude_error("Needs authentication", _entry("myserver"))
        self.assertIn("claude mcp login myserver", fix)

    def test_timeout_fix_carries_the_config_path(self):
        # The printed re-check must be paste-runnable: it needs the config
        # file the check actually used, or it exits 2 ("no MCP config found").
        _layer, fix = map_claude_error("server timed out after 30s", _entry())
        self.assertIn("check test --timeout 60", fix)

    def test_timeout_fix_without_config_source_uses_placeholder(self):
        entry = ServerEntry(name="srv", transport="stdio", config_source="")
        _layer, fix = map_claude_error("server timed out after 30s", entry)
        self.assertIn("check <config> --timeout 60", fix)


class TestClaudeTableMatchesCode(unittest.TestCase):
    """Fix 2b: the README layer-6 table's Fix column must carry the code's
    exact fix strings (and the HTTP 401 row), not paraphrases."""

    def test_readme_table_uses_exact_fix_strings(self):
        readme = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "README.md",
        )
        with open(readme, "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertEqual(len(CLAUDE_ERROR_MAP), 10)  # incl. HTTP 401
        for _pattern, _layer, fix in CLAUDE_ERROR_MAP:
            with self.subTest(fix=fix[:40]):
                self.assertIn(fix.format(name="<name>", config="<config>"), text)


class TestFormatHumanRedaction(unittest.TestCase):
    """Fix 1: format_human() redacts error and fix, not just evidence."""

    def test_error_and_fix_are_redacted(self):
        secret = "sk-LEAKTEST-0123456789abcdef"
        entry = ServerEntry(
            name="leaky", transport="stdio", config_source="test",
            command=sys.executable,
            args=[os.path.join(SERVERS_DIR, "good.py")],
            env={"API_KEY": "env-value-secret-54321"},
        )
        verdict = _failed(
            entry, "Handshake",
            f"server printed non-JSON output to stdout before the handshake "
            f"response: {secret}",
            "export API_KEY=env-value-secret-54321  # then re-run this check",
        )
        redact = build_redactor([entry])
        text = "\n".join(format_human(verdict, redact=redact))
        self.assertNotIn(secret, text)
        self.assertNotIn("env-value-secret-54321", text)
        self.assertIn("[redacted]", text)


class TestApplyClaudeStatus(unittest.TestCase):
    def test_refines_probe_failure_to_a_different_layer(self):
        probe_verdict = _failed(_entry(), "Handshake",
                                "CONNECTION_CLOSED: boom", "run it by hand")
        refined = _apply_claude_status(_entry(), probe_verdict,
                                       "spawn myserver ENOENT")
        self.assertEqual(refined.layer, "Spawn")
        self.assertIn("Claude Code reports", refined.error)

    def test_does_not_override_matching_layer(self):
        probe_verdict = _failed(_entry(), "Spawn",
                                "ENOENT: command not found: x", "install x")
        refined = _apply_claude_status(_entry(), probe_verdict, "ENOENT")
        self.assertEqual(refined.layer, "Spawn")
        self.assertEqual(refined.fix, "install x")  # the specific probe fix wins

    def test_claude_failure_overrides_connected_probe(self):
        probe_verdict = _connected(_entry())
        refined = _apply_claude_status(
            _entry(), probe_verdict, "Blocked by enterprise managed policy")
        self.assertEqual(refined.status, "FAILED")
        self.assertEqual(refined.layer, "Claude-side")
        self.assertTrue("stale status" in refined.error
                        or "policy" in refined.error)


class TestReadClaudeStatus(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._saved_path = os.environ.get("PATH", "")
        self.bin_dir = os.path.join(self.tmp.name, "bin")
        os.mkdir(self.bin_dir)

    def tearDown(self):
        os.environ["PATH"] = self._saved_path

    def _write_stub_claude(self, body):
        stub = os.path.join(self.bin_dir, "claude")
        with open(stub, "w", encoding="utf-8") as handle:
            handle.write(body)
        os.chmod(stub, os.stat(stub).st_mode | stat.S_IXUSR)
        os.environ["PATH"] = f"{self.bin_dir}:{self._saved_path}"

    def test_fake_claude_binary_issue_line_is_read(self):
        self._write_stub_claude(
            "#!/usr/bin/env python3\n"
            "print('myserver:')\n"
            "print('  Status: ✘ Failed to connect')\n"
            "print('  Issue: MCP error -32000: Connection closed')\n"
        )
        home = os.path.join(self.tmp.name, "home")
        os.mkdir(home)
        text = read_claude_status("myserver", home=home)
        self.assertIsNotNone(text)
        self.assertIn("-32000", text)

    def test_returns_none_without_claude(self):
        os.environ["PATH"] = self.tmp.name  # no `claude` on PATH
        self.assertIsNone(
            read_claude_status("srv", home=os.path.join(self.tmp.name, "home")))

    def test_no_claude_status_flag_skips_layer_6(self):
        self._write_stub_claude(
            "#!/usr/bin/env python3\n"
            "print('  Issue: Blocked by enterprise managed policy')\n"
        )
        config = write_config(
            os.path.join(self.tmp.name, "c.json"),
            stdio_server("good", "good.py"),
        )
        env = {"PATH": f"{self.bin_dir}:{self._saved_path}"}
        result = run_cli("check", str(config), "--no-claude-status",
                         env_extra=env)
        self.assertEqual(result.returncode, 0)
        self.assertIn("✓ good CONNECTED", result.stdout)


class TestRedaction(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._saved = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._saved)

    def test_env_value_never_printed(self):
        secret = "sk-demo-secret-12345"
        os.environ["DEMO_SECRET_KEY"] = secret
        entry = ServerEntry(
            name="leaky", transport="stdio", config_source="test",
            command=sys.executable,
            args=[os.path.join(SERVERS_DIR, "good.py")],
            env={"API_KEY": "${DEMO_SECRET_KEY}"},
        )
        verdict = diagnose_server(entry, check_claude_status=False)
        redact = build_redactor([entry])
        text = "\n".join(format_human(verdict, verbose=True, redact=redact))
        self.assertNotIn(secret, text)
        self.assertNotIn(
            secret, format_json([verdict], verbose=True, redact=redact))

    def test_header_value_never_printed_in_json(self):
        secret = "Bearer demo-header-secret-67890"
        config = write_config(
            os.path.join(self.tmp.name, "c.json"),
            {"remote": {"url": "http://127.0.0.1:9/mcp",
                        "headers": {"Authorization": secret}}},
        )
        result = run_cli("check", str(config), "--json", "--no-claude-status")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn(secret, result.stdout)
        self.assertNotIn("demo-header-secret", result.stdout)
        data = json.loads(result.stdout)
        self.assertEqual(data["servers"][0]["layer"], "Handshake")

    def test_missing_var_fix_names_the_var_not_a_value(self):
        os.environ.pop("DEMO_GONE_KEY", None)
        # The command must stay alive past the Spawn layer, or the Env
        # layer is never reached (layers run in order: Spawn before Env).
        good = stdio_server("s", "good.py")["s"]
        good["env"] = {"API_KEY": "${DEMO_GONE_KEY}"}
        config = write_config(os.path.join(self.tmp.name, "c.json"),
                              {"s": good})
        result = run_cli("check", str(config), "--no-claude-status")
        self.assertEqual(result.returncode, 1)
        self.assertIn("DEMO_GONE_KEY", result.stdout)  # the name is fine
        self.assertIn("✘ s FAILED — Env:", result.stdout)


class TestUrlFixesHaveNoCommandPlaceholder(unittest.TestCase):
    """Fix (perfection pass): a remote server's fix must name its URL,
    never a literal ``<command>`` placeholder (there is no local command
    to run for an SSE / streamable-HTTP entry)."""

    def _url_entry(self, transport="http"):
        return ServerEntry(
            name="remote", transport=transport, config_source="test",
            url=f"http://127.0.0.1:9/mcp",
        )

    def test_handshake_closed_fix_names_url(self):
        fix = _fix_handshake_closed(self._url_entry())
        self.assertNotIn("<command>", fix)
        self.assertIn("http://127.0.0.1:9/mcp", fix)
        self.assertIn("claude mcp add remote --transport http "
                      "http://127.0.0.1:9/mcp", fix)

    def test_handshake_closed_fix_names_url_for_sse(self):
        fix = _fix_handshake_closed(self._url_entry("sse"))
        self.assertNotIn("<command>", fix)
        self.assertIn("http://127.0.0.1:9/mcp", fix)
        self.assertIn("--transport sse", fix)

    def test_tools_fix_names_url(self):
        fix = _fix_tools(self._url_entry())
        self.assertNotIn("<command>", fix)
        self.assertIn("http://127.0.0.1:9/mcp", fix)

    def test_stdio_fixes_still_name_the_command(self):
        fix = _fix_handshake_closed(_entry())
        self.assertIn("some-binary", fix)
        self.assertNotIn("<command>", fix)
        self.assertIn("some-binary", _fix_tools(_entry()))


if __name__ == "__main__":
    unittest.main()
