"""Config reader tests — the three Claude Code sources, precedence,
dedupe, and malformed/empty configs."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from conftest import write_config  # noqa: E402
from mcp_failed_to_connect.config import (  # noqa: E402
    ConfigError,
    expand_env_refs,
    load_config_file,
    load_servers,
    missing_env_names,
    ServerEntry,
)


class TestLoadConfigFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def _path(self, name):
        return os.path.join(self.dir, name)

    def test_stdio_entry(self):
        path = write_config(
            self._path(".mcp.json"),
            {"good": {"command": "npx", "args": ["-y", "pkg"], "env": {"A": "1"}}},
        )
        entries, problem = load_config_file(str(path))
        self.assertIsNone(problem)
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry.name, "good")
        self.assertEqual(entry.transport, "stdio")
        self.assertEqual(entry.command, "npx")
        self.assertEqual(entry.args, ["-y", "pkg"])
        self.assertEqual(entry.env, {"A": "1"})
        self.assertEqual(entry.config_source, str(path))

    def test_http_and_sse_entries(self):
        path = write_config(
            self._path(".mcp.json"),
            {
                "remote": {"url": "https://example.com/mcp",
                           "headers": {"X-A": "b"}},
                "stream": {"type": "sse", "url": "https://example.com/sse"},
            },
        )
        entries, _ = load_config_file(str(path))
        by_name = {e.name: e for e in entries}
        self.assertEqual(by_name["remote"].transport, "http")
        self.assertEqual(by_name["remote"].url, "https://example.com/mcp")
        self.assertEqual(by_name["remote"].headers, {"X-A": "b"})
        self.assertEqual(by_name["stream"].transport, "sse")

    def test_bare_url_defaults_to_http(self):
        path = write_config(self._path(".mcp.json"),
                            {"h": {"url": "http://x/mcp"}})
        entries, _ = load_config_file(str(path))
        self.assertEqual(entries[0].transport, "http")

    def test_entry_missing_command_and_url_is_unknown_transport(self):
        path = write_config(self._path(".mcp.json"), {"bad": {"env": {}}})
        entries, _ = load_config_file(str(path))
        self.assertEqual(entries[0].transport, "unknown")

    def test_malformed_json_reports_exact_error(self):
        path = self._path(".mcp.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write('{"mcpServers": {"a": ')
        entries, problem = load_config_file(str(path))
        self.assertEqual(entries, [])
        self.assertIsNotNone(problem)
        self.assertIn("Expecting", problem.error)  # the exact JSON parser message
        self.assertEqual(problem.path, str(path))

    def test_missing_file_raises_config_error(self):
        with self.assertRaisesRegex(ConfigError, "not found"):
            load_config_file(self._path("nope.json"))

    def test_empty_config_has_no_servers(self):
        path = write_config(self._path(".mcp.json"), {})
        entries, problem = load_config_file(str(path))
        self.assertEqual(entries, [])
        self.assertIsNone(problem)

    def test_claude_json_projects_servers(self):
        path = self._path("claude.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "mcpServers": {"top": {"command": "top-cmd"}},
                    "projects": {
                        "/some/project": {
                            "mcpServers": {"proj": {"command": "proj-cmd"}}
                        }
                    },
                },
                handle,
            )
        entries, _ = load_config_file(str(path))
        self.assertEqual({e.name for e in entries}, {"top", "proj"})

    def test_relative_script_arg_resolves_against_config_dir(self):
        config_dir = os.path.join(self.dir, "demo")
        os.mkdir(config_dir)
        with open(os.path.join(config_dir, "good.py"), "w",
                  encoding="utf-8") as handle:
            handle.write("# fixture\n")
        path = write_config(
            os.path.join(config_dir, ".mcp.json"),
            {"good": {"command": "python3", "args": ["good.py"]}},
        )
        entries, _ = load_config_file(str(path))
        self.assertEqual(entries[0].args,
                         [os.path.join(config_dir, "good.py")])


class TestDiscovery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.home = os.path.join(self.dir, "home")
        os.makedirs(os.path.join(self.home, ".claude"))
        self.project = os.path.join(self.dir, "proj")
        os.mkdir(self.project)

    def test_precedence_and_dedupe(self):
        # Same server in all three places: the project one wins, reported once.
        write_config(os.path.join(self.project, ".mcp.json"),
                     {"dup": {"command": "from-project"}})
        with open(os.path.join(self.home, ".claude.json"), "w",
                  encoding="utf-8") as handle:
            json.dump({"mcpServers": {
                "dup": {"command": "from-claude-json"},
                "only-user": {"command": "user-cmd"}}}, handle)
        write_config(os.path.join(self.home, ".claude", "settings.json"),
                     {"dup": {"command": "from-settings"}})
        entries, problems = load_servers(cwd=self.project, home=self.home)
        self.assertEqual(problems, [])
        by_name = {e.name: e for e in entries}
        self.assertEqual(set(by_name), {"dup", "only-user"})
        self.assertEqual(by_name["dup"].command, "from-project")
        self.assertEqual(by_name["dup"].config_source,
                         os.path.join(self.project, ".mcp.json"))
        self.assertEqual(by_name["only-user"].config_source,
                         os.path.join(self.home, ".claude.json"))

    def test_no_config_at_all(self):
        with self.assertRaisesRegex(ConfigError, "no MCP config found"):
            load_servers(cwd=self.dir,
                         home=os.path.join(self.dir, "empty-home"))

    def test_empty_configs(self):
        write_config(os.path.join(self.dir, ".mcp.json"), {})
        with self.assertRaisesRegex(ConfigError, "no servers found"):
            load_servers(cwd=self.dir, home=self.home)

    def test_malformed_file_becomes_problem_not_crash(self):
        with open(os.path.join(self.project, ".mcp.json"), "w",
                  encoding="utf-8") as handle:
            handle.write("{not json")
        write_config(os.path.join(self.home, ".claude.json"),
                     {"ok": {"command": "ok-cmd"}})
        entries, problems = load_servers(cwd=self.project, home=self.home)
        self.assertEqual([e.name for e in entries], ["ok"])
        self.assertEqual(len(problems), 1)
        self.assertIn("Expecting property name", problems[0].error)


class TestEnvRefs(unittest.TestCase):
    def test_expand_env_refs(self):
        expanded, missing = expand_env_refs("Bearer ${MY_TOKEN}",
                                            {"MY_TOKEN": "abc"})
        self.assertEqual(expanded, "Bearer abc")
        self.assertEqual(missing, [])
        expanded, missing = expand_env_refs("Bearer ${MY_TOKEN}", {})
        self.assertEqual(missing, ["MY_TOKEN"])
        expanded, missing = expand_env_refs("${VAR:-fallback}", {})
        self.assertEqual(expanded, "fallback")
        self.assertEqual(missing, [])

    def test_missing_env_names(self):
        entry = ServerEntry(name="x", transport="stdio", config_source="",
                            env={"API_KEY": "${MISSING_KEY}", "EMPTY": ""})
        self.assertEqual(missing_env_names(entry, {}),
                         ["MISSING_KEY", "EMPTY"])


if __name__ == "__main__":
    unittest.main()
