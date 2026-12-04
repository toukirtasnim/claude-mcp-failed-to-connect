"""CLI tests — exit codes, --json validity, --server, --help, --version,
and the config-error paths (malformed JSON, empty config, no config)."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from conftest import REPO_ROOT, WRAPPER, run_cli, stdio_server, write_config  # noqa: E402


class TestHelpVersion(unittest.TestCase):
    def test_help_and_version(self):
        result = run_cli("--help")
        self.assertEqual(result.returncode, 0)
        self.assertIn("check", result.stdout)
        result = run_cli("--version")
        self.assertEqual(result.returncode, 0)
        self.assertIn("0.1.0", result.stdout)
        result = run_cli("check", "--help")
        self.assertEqual(result.returncode, 0)
        for flag in ("--timeout", "--json", "--server", "--verbose",
                     "--no-claude-status"):
            self.assertIn(flag, result.stdout)

    def test_no_command_exits_2(self):
        self.assertEqual(run_cli().returncode, 2)

    def test_bad_flag_exits_2(self):
        self.assertEqual(run_cli("check", "--not-a-flag").returncode, 2)


class TestExitCodes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _config(self, name, servers):
        return write_config(os.path.join(self.tmp.name, name), servers)

    def test_all_connected_exits_0(self):
        config = self._config("c.json", stdio_server("good", "good.py"))
        result = run_cli("check", str(config), "--no-claude-status")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), "✓ good CONNECTED")

    def test_one_failed_exits_1(self):
        config = self._config("c.json", stdio_server("crash", "crashing.py"))
        result = run_cli("check", str(config), "--no-claude-status")
        self.assertEqual(result.returncode, 1)
        self.assertIn("✘ crash FAILED — Spawn:", result.stdout)
        self.assertIn("Fix:", result.stdout)

    def test_json_output_is_valid_and_complete(self):
        config = self._config(
            "c.json",
            {
                **stdio_server("good", "good.py"),
                **stdio_server("crash", "crashing.py"),
            },
        )
        result = run_cli("check", str(config), "--json", "--no-claude-status")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "")
        data = json.loads(result.stdout)  # nothing else on stdout
        self.assertEqual(set(data), {"servers"})
        self.assertEqual(len(data["servers"]), 2)
        by_name = {s["name"]: s for s in data["servers"]}
        self.assertEqual(by_name["good"]["status"], "CONNECTED")
        self.assertIsNone(by_name["good"]["layer"])
        self.assertIsNone(by_name["good"]["error"])
        self.assertIsNone(by_name["good"]["fix"])
        self.assertEqual(by_name["good"]["transport"], "stdio")
        self.assertEqual(by_name["good"]["config_source"], str(config))
        self.assertEqual(by_name["crash"]["status"], "FAILED")
        self.assertEqual(by_name["crash"]["layer"], "Spawn")
        self.assertTrue(by_name["crash"]["error"])
        self.assertTrue(by_name["crash"]["fix"])

    def test_json_error_output_for_config_error(self):
        path = os.path.join(self.tmp.name, "bad.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        result = run_cli("check", str(path), "--json")
        self.assertEqual(result.returncode, 2)
        data = json.loads(result.stdout)
        self.assertIn("error", data)

    def test_malformed_json_config_exits_2(self):
        path = os.path.join(self.tmp.name, "bad.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write('{"mcpServers": {"a": ')
        result = run_cli("check", str(path))
        self.assertEqual(result.returncode, 2)
        self.assertIn("Expecting", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_empty_config_exits_2(self):
        config = self._config("empty.json", {})
        result = run_cli("check", str(config))
        self.assertEqual(result.returncode, 2)
        self.assertIn("no servers found", result.stderr)

    def test_missing_config_file_exits_2(self):
        result = run_cli("check", os.path.join(self.tmp.name, "nope.json"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("not found", result.stderr)

    def test_server_flag_checks_one_server_only(self):
        config = self._config(
            "c.json",
            {
                **stdio_server("good", "good.py"),
                **stdio_server("crash", "crashing.py"),
            },
        )
        result = run_cli("check", str(config), "--server", "good",
                         "--no-claude-status")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), "✓ good CONNECTED")
        self.assertNotIn("crash", result.stdout)

    def test_server_flag_unknown_name_exits_2(self):
        config = self._config("c.json", stdio_server("good", "good.py"))
        result = run_cli("check", str(config), "--server", "nope")
        self.assertEqual(result.returncode, 2)
        self.assertIn("not found", result.stderr)

    def test_verbose_adds_evidence_lines(self):
        config = self._config("c.json", stdio_server("good", "good.py"))
        result = run_cli("check", str(config), "--verbose", "--no-claude-status")
        self.assertEqual(result.returncode, 0)
        self.assertIn("evidence:", result.stdout)
        self.assertIn("fixture-good", result.stdout)

    def test_nonverbose_output_is_one_line_per_server(self):
        config = self._config(
            "c.json",
            {
                **stdio_server("good", "good.py"),
                **stdio_server("crash", "crashing.py"),
            },
        )
        result = run_cli("check", str(config), "--no-claude-status")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(result.stdout.strip().splitlines()), 2)

    def test_timeout_flag_accepted_and_honoured(self):
        config = self._config("c.json", stdio_server("slow", "slow.py", 5))
        result = run_cli("check", str(config), "--timeout", "2",
                         "--no-claude-status")
        self.assertEqual(result.returncode, 1)
        self.assertIn("timed out", result.stdout)
        # The printed re-check must be paste-runnable: it carries the config
        # file the check actually used.
        self.assertIn(f"check {config} --timeout 60 --server slow",
                      result.stdout)

    def test_bad_timeout_exits_2(self):
        config = self._config("c.json", stdio_server("good", "good.py"))
        result = run_cli("check", str(config), "--timeout", "0")
        self.assertEqual(result.returncode, 2)


class TestStreamingOutput(unittest.TestCase):
    """Fix (perfection pass): human verdicts stream as they are diagnosed —
    a fast server's line must arrive while a slow server is still being
    probed, instead of all lines appearing only at the end."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_fast_verdict_prints_before_slow_verdict(self):
        config = write_config(
            os.path.join(self.tmp.name, "stream.json"),
            {
                **stdio_server("fast", "good.py"),
                **stdio_server("slow", "slow.py", 5),
            },
        )
        proc = subprocess.Popen(
            [sys.executable, WRAPPER, "check", str(config),
             "--no-claude-status"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            cwd=REPO_ROOT,
        )
        arrivals = []  # (monotonic timestamp, line)
        try:
            while True:
                line = proc.stdout.readline()
                if not line:
                    break
                arrivals.append((time.monotonic(), line))
            proc.wait(timeout=60)
        finally:
            if proc.poll() is None:
                proc.kill()
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(len(arrivals), 2)
        self.assertIn("✓ fast CONNECTED", arrivals[0][1])
        self.assertIn("✓ slow CONNECTED", arrivals[1][1])
        # The fast verdict must arrive well before the slow one finishes.
        self.assertLess(arrivals[0][0] + 2.0, arrivals[1][0])


class TestSecretLeakInHumanOutput(unittest.TestCase):
    """Fix 1: the default human FAILED line must redact secrets too."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._saved = dict(os.environ)
        os.environ.pop("MY_API_KEY", None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._saved)

    def test_token_printed_to_stdout_not_in_human_output(self):
        token = "sk-LEAKTEST-0123456789abcdef"
        config = self._config("c.json", stdio_server("leaky", "leaky-polluting.py"))
        result = run_cli("check", str(config), "--no-claude-status")
        self.assertEqual(result.returncode, 1)
        self.assertIn("✘ leaky FAILED — Handshake:", result.stdout)
        self.assertNotIn(token, result.stdout)
        self.assertNotIn(token, result.stderr)
        self.assertIn("[redacted]", result.stdout)

    def test_configured_env_value_echoed_to_stdout_not_in_output(self):
        secret = "leaktest-env-value-98765"
        os.environ["TEST_LEAK_VALUE"] = secret
        entry = stdio_server("echoer", "echo-env.py")["echoer"]
        entry["env"] = {"ECHO_ME": "${TEST_LEAK_VALUE}"}
        config = self._config("c.json", {"echoer": entry})
        for extra in ([], ["--json"]):
            with self.subTest(extra=extra):
                result = run_cli("check", str(config), "--no-claude-status",
                                 *extra)
                self.assertEqual(result.returncode, 1)
                self.assertNotIn(secret, result.stdout)
                self.assertNotIn(secret, result.stderr)

    def test_keyerror_crash_fails_at_env_via_cli(self):
        config = self._config("c.json", stdio_server("needskey", "missing-key.py"))
        result = run_cli("check", str(config), "--no-claude-status")
        self.assertEqual(result.returncode, 1)
        self.assertIn("✘ needskey FAILED — Env:", result.stdout)
        self.assertIn("MY_API_KEY", result.stdout)
        self.assertNotIn("Traceback", result.stdout)

    def test_secret_in_crash_stderr_not_in_cli_output(self):
        secret = "sk-LEAKSECRET-0123456789abcdef"
        config = self._config("c.json", stdio_server("leakycrash", "leaky-crash.py"))
        for extra in ([], ["--json"]):
            with self.subTest(extra=extra):
                result = run_cli("check", str(config), "--no-claude-status",
                                 *extra)
                self.assertEqual(result.returncode, 1)
                self.assertNotIn(secret, result.stdout)
                self.assertNotIn(secret, result.stderr)

    def _config(self, name, servers):
        return write_config(os.path.join(self.tmp.name, name), servers)


class TestAutoDiscover(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "home")
        os.makedirs(os.path.join(self.home, ".claude"))
        self.project = os.path.join(self.tmp.name, "proj")
        os.mkdir(self.project)
        self.env = {"HOME": self.home}

    def test_discover_project_config(self):
        write_config(os.path.join(self.project, ".mcp.json"),
                     stdio_server("good", "good.py"))
        result = run_cli("check", "--no-claude-status", cwd=self.project,
                         env_extra=self.env)
        self.assertEqual(result.returncode, 0)
        self.assertIn("✓ good CONNECTED", result.stdout)

    def test_discover_no_config_exits_2(self):
        result = run_cli("check", "--no-claude-status", cwd=self.project,
                         env_extra=self.env)
        self.assertEqual(result.returncode, 2)
        self.assertIn("no MCP config found", result.stderr)

    def test_discover_malformed_file_is_config_failure(self):
        with open(os.path.join(self.project, ".mcp.json"), "w",
                  encoding="utf-8") as handle:
            handle.write("{not json")
        write_config(os.path.join(self.home, ".claude.json"),
                     stdio_server("good", "good.py"))
        result = run_cli("check", "--no-claude-status", cwd=self.project,
                         env_extra=self.env)
        # The good server connects; the bad file fails at the Config layer.
        self.assertEqual(result.returncode, 1)
        self.assertIn("✓ good CONNECTED", result.stdout)
        self.assertIn("FAILED — Config:", result.stdout)
        self.assertIn("Expecting property name", result.stdout)


if __name__ == "__main__":
    unittest.main()
