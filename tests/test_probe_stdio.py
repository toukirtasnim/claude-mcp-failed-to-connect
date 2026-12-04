"""Stdio probe tests — the five stdio fixtures from the spec."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from conftest import run_cli, stdio_server, write_config  # noqa: E402
from mcp_failed_to_connect.config import ServerEntry  # noqa: E402
from mcp_failed_to_connect.diagnose import diagnose_server  # noqa: E402
from mcp_failed_to_connect.output import (  # noqa: E402
    build_redactor,
    format_human,
    format_json,
)
from mcp_failed_to_connect.probe import find_missing_env_var  # noqa: E402

SERVERS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "fixtures", "servers")


def _entry(name, script, *args):
    return ServerEntry(
        name=name, transport="stdio", config_source="test",
        command=sys.executable,
        args=[os.path.join(SERVERS_DIR, script), *[str(a) for a in args]],
    )


class TestStdioProbe(unittest.TestCase):
    def test_good_server_connected(self):
        verdict = diagnose_server(_entry("good", "good.py"),
                                  check_claude_status=False)
        self.assertEqual(verdict.status, "CONNECTED")
        self.assertIsNone(verdict.layer)

    def test_crashing_server_fails_at_spawn(self):
        # Spec pins this: a server that exits immediately fails at Spawn,
        # not Handshake — it never lived long enough to speak.
        verdict = diagnose_server(_entry("crash", "crashing.py"),
                                  check_claude_status=False)
        self.assertEqual(verdict.status, "FAILED")
        self.assertEqual(verdict.layer, "Spawn")
        self.assertIn("exit code 1", verdict.error)
        self.assertTrue(verdict.fix)  # an exact fix command is always present

    def test_slow_server_times_out_with_short_timeout(self):
        verdict = diagnose_server(_entry("slow", "slow.py", 5), timeout=2,
                                  check_claude_status=False)
        self.assertEqual(verdict.status, "FAILED")
        self.assertEqual(verdict.layer, "Handshake")
        self.assertIn("timed out", verdict.error)
        # The printed re-check must be paste-runnable: it carries the config
        # file the check actually used.
        self.assertIn("check test --timeout 60 --server slow", verdict.fix)

    def test_slow_server_connects_with_long_timeout(self):
        verdict = diagnose_server(_entry("slow", "slow.py", 5), timeout=10,
                                  check_claude_status=False)
        self.assertEqual(verdict.status, "CONNECTED")

    def test_missing_binary_fails_at_spawn_with_enoent(self):
        entry = ServerEntry(name="ghost", transport="stdio",
                            config_source="test",
                            command="definitely-not-a-real-binary-xyz")
        verdict = diagnose_server(entry, check_claude_status=False)
        self.assertEqual(verdict.status, "FAILED")
        self.assertEqual(verdict.layer, "Spawn")
        self.assertIn("ENOENT", verdict.error)
        self.assertIn("definitely-not-a-real-binary-xyz", verdict.fix)

    def test_stdout_polluting_server_fails_at_handshake(self):
        verdict = diagnose_server(_entry("noisy", "polluting.py"),
                                  check_claude_status=False)
        self.assertEqual(verdict.status, "FAILED")
        self.assertEqual(verdict.layer, "Handshake")
        self.assertIn("non-JSON", verdict.error)
        self.assertIn("stdout", verdict.error.lower())
        self.assertIn("stderr", verdict.fix)  # the fix names how to silence it

    def test_missing_command_fails_at_config(self):
        entry = ServerEntry(name="nocmd", transport="stdio",
                            config_source="test")
        verdict = diagnose_server(entry, check_claude_status=False)
        self.assertEqual(verdict.status, "FAILED")
        self.assertEqual(verdict.layer, "Config")
        self.assertIn("command", verdict.error)


class TestEnvLayer(unittest.TestCase):
    def setUp(self):
        self._saved = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._saved)

    def test_missing_env_var_fails_at_env(self):
        os.environ.pop("DEMO_MISSING_KEY", None)
        entry = ServerEntry(
            name="needskey", transport="stdio", config_source="test",
            command=sys.executable,
            args=[os.path.join(SERVERS_DIR, "good.py")],
            env={"API_KEY": "${DEMO_MISSING_KEY}"},
        )
        verdict = diagnose_server(entry, check_claude_status=False)
        self.assertEqual(verdict.status, "FAILED")
        self.assertEqual(verdict.layer, "Env")
        self.assertIn("DEMO_MISSING_KEY", verdict.error)
        self.assertIn("export DEMO_MISSING_KEY", verdict.fix)

    def test_env_var_present_connects(self):
        os.environ["DEMO_PRESENT_KEY"] = "some-value"
        entry = ServerEntry(
            name="haskey", transport="stdio", config_source="test",
            command=sys.executable,
            args=[os.path.join(SERVERS_DIR, "good.py")],
            env={"API_KEY": "${DEMO_PRESENT_KEY}"},
        )
        verdict = diagnose_server(entry, check_claude_status=False)
        self.assertEqual(verdict.status, "CONNECTED")


class TestStdioCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_cli_good_and_crashing_mixed(self):
        config = write_config(
            os.path.join(self.tmp.name, "mixed.json"),
            {
                **stdio_server("good", "good.py"),
                **stdio_server("crash", "crashing.py"),
            },
        )
        result = run_cli("check", str(config), "--no-claude-status")
        self.assertEqual(result.returncode, 1)
        self.assertIn("✓ good CONNECTED", result.stdout)
        self.assertIn("✘ crash FAILED — Spawn:", result.stdout)
        self.assertEqual(result.stderr, "")


class TestFindMissingEnvVar(unittest.TestCase):
    def test_patterns_name_the_var(self):
        cases = [
            ("Traceback (most recent call last):\nKeyError: 'MY_API_KEY'",
             "MY_API_KEY"),
            ("os.environ['MY_API_KEY']", "MY_API_KEY"),
            ('os.environ["MY_API_KEY"]', "MY_API_KEY"),
            ("MY_API_KEY is not set", "MY_API_KEY"),
            ("Missing environment variable: MY_API_KEY", "MY_API_KEY"),
            ("Missing required env var MY_API_KEY", "MY_API_KEY"),
            ("environment variable MY_API_KEY is not set", "MY_API_KEY"),
            ("MY_API_KEY: environment variable not set", "MY_API_KEY"),
        ]
        for stderr, expected in cases:
            with self.subTest(stderr=stderr):
                self.assertEqual(find_missing_env_var(stderr), expected)

    def test_no_var_name_returns_none(self):
        cases = [
            "boom: failed to start\n",
            "the server is not set up correctly\n",
            "FATAL: could not authenticate with sk-LEAKSECRET-0123456789abcdef\n",
            "Missing tools/list support\n",
            "",
        ]
        for stderr in cases:
            with self.subTest(stderr=stderr):
                self.assertIsNone(find_missing_env_var(stderr))


class TestEarlyExitEnvVar(unittest.TestCase):
    def setUp(self):
        self._saved = dict(os.environ)
        os.environ.pop("MY_API_KEY", None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._saved)

    def test_keyerror_in_stderr_fails_at_env(self):
        verdict = diagnose_server(_entry("needskey", "missing-key.py"),
                                  check_claude_status=False)
        self.assertEqual(verdict.status, "FAILED")
        self.assertEqual(verdict.layer, "Env")
        self.assertIn("MY_API_KEY", verdict.error)
        self.assertIn("export MY_API_KEY", verdict.fix)
        # Only the name is taken from stderr — never the raw traceback.
        self.assertNotIn("Traceback", verdict.error)
        self.assertNotIn("KeyError", verdict.error)

    def test_secret_in_stderr_never_printed(self):
        entry = _entry("leakycrash", "leaky-crash.py")
        verdict = diagnose_server(entry, check_claude_status=False)
        self.assertEqual(verdict.layer, "Spawn")  # no var name in stderr
        redact = build_redactor([entry])
        human = "\n".join(format_human(verdict, verbose=True, redact=redact))
        self.assertNotIn("sk-LEAKSECRET-0123456789abcdef", human)
        self.assertNotIn(
            "sk-LEAKSECRET-0123456789abcdef",
            format_json([verdict], verbose=True, redact=redact),
        )

    def test_plain_crash_keeps_spawn_and_hides_stderr(self):
        verdict = diagnose_server(_entry("crash", "crashing.py"),
                                  check_claude_status=False)
        self.assertEqual(verdict.layer, "Spawn")
        self.assertIn("exit code 1", verdict.error)
        self.assertNotIn("boom", verdict.error)  # raw stderr is never shown


if __name__ == "__main__":
    unittest.main()
