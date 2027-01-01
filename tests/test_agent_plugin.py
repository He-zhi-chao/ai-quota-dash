# -*- coding: utf-8 -*-
"""智能体插件 / MCP Stdio Server / CLI / 清单校验测试（零第三方依赖）。"""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN_ALLOWED_KEYS = {
    "name", "displayName", "version", "description", "logo",
    "suggestedPrompts", "author", "homepage", "repository", "disabled",
}


class TestAgentPlugin(unittest.TestCase):
    def test_cli_and_mcp_exclude_tk_and_pil(self):
        code = (
            "import cli, mcp_server, sys; "
            "assert 'tkinter' not in sys.modules, 'tkinter leaked'; "
            "assert 'PIL' not in sys.modules, 'PIL leaked'; "
            "print('CLEAN')"
        )
        proc = subprocess.run([sys.executable, "-c", code], cwd=REPO_ROOT,
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("CLEAN", proc.stdout)

    def test_plugin_manifests_and_skill_structure(self):
        # Antigravity plugin.json 白名单与 logo 校验
        with open(os.path.join(REPO_ROOT, "plugin.json"), "r", encoding="utf-8") as f:
            pj = json.load(f)
        self.assertEqual(pj["name"], "ai-quota-dashboard")
        self.assertTrue(set(pj.keys()).issubset(PLUGIN_ALLOWED_KEYS),
                        "Unexpected keys: %s" % (set(pj.keys()) - PLUGIN_ALLOWED_KEYS))
        logo_path = os.path.join(REPO_ROOT, pj["logo"])
        self.assertTrue(os.path.isfile(logo_path))
        self.assertEqual(len(pj.get("suggestedPrompts", [])), 3)

        # Antigravity mcp_config.json
        with open(os.path.join(REPO_ROOT, "mcp_config.json"), "r", encoding="utf-8") as f:
            mc = json.load(f)
        self.assertIn("ai-quota-dashboard", mc["mcpServers"])

        # Claude Code manifest & .mcp.json
        with open(os.path.join(REPO_ROOT, ".claude-plugin", "plugin.json"), "r", encoding="utf-8") as f:
            cp = json.load(f)
        self.assertEqual(cp["name"], "ai-quota-dashboard")
        import mcp_server
        self.assertEqual(pj["version"], "2.2.1")
        self.assertEqual(cp["version"], pj["version"])
        self.assertEqual(mcp_server.SERVER_VERSION, pj["version"])
        self.assertTrue(os.path.isfile(os.path.join(REPO_ROOT, "安装插件.bat")))
        with open(os.path.join(REPO_ROOT, ".mcp.json"), "r", encoding="utf-8") as f:
            cm = json.load(f)
        self.assertIn("ai-quota-dashboard", cm["mcpServers"])
        self.assertIn("CLAUDE_PLUGIN_ROOT", cm["mcpServers"]["ai-quota-dashboard"]["args"][0])

        # SKILL.md frontmatter
        with open(os.path.join(REPO_ROOT, "skills", "ai-quota-dashboard", "SKILL.md"),
                  "r", encoding="utf-8") as f:
            skill_txt = f.read()
        self.assertTrue(skill_txt.startswith("---\n"))
        m = re.search(r"^name:\s*(\S+)", skill_txt, re.M)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), "ai-quota-dashboard")
        self.assertRegex(skill_txt, r"(?m)^description:")

        # rules/AGENTS.md 不得包含 YAML frontmatter
        with open(os.path.join(REPO_ROOT, "rules", "AGENTS.md"), "r", encoding="utf-8") as f:
            rules_txt = f.read()
        self.assertFalse(rules_txt.startswith("---"))

    def test_mcp_server_stdio_end_to_end(self):
        with tempfile.TemporaryDirectory() as td:
            data_path = os.path.join(td, "data.json")
            requests = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                 "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test"}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "ping"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                 "params": {"name": "get_peak_pricing", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                 "params": {"name": "get_agent_activity", "arguments": {"include_all": True}}},
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
                 "params": {"name": "get_quota_summary", "arguments": {"include_live": False}}},
                {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                 "params": {"name": "add_item", "arguments": {
                     "name": "测试订阅", "type": "deadline", "due": "2027-06-01 00:00"
                 }}},
                {"jsonrpc": "2.0", "id": 8, "method": "tools/call",
                 "params": {"name": "update_or_remove_item", "arguments": {
                     "action": "update", "name": "测试订阅", "fields": {"due": "2027-08-01 00:00"}
                 }}},
                {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                 "params": {"name": "update_or_remove_item", "arguments": {
                     "action": "move", "name": "测试订阅", "target_index": 0
                 }}},
                {"jsonrpc": "2.0", "id": 10, "method": "tools/call",
                 "params": {"name": "list_items", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 11, "method": "tools/call",
                 "params": {"name": "update_or_remove_item", "arguments": {
                     "action": "delete", "name": "测试订阅"
                 }}},
                {"jsonrpc": "2.0", "id": 12, "method": "unknown/method"},
            ]
            stdin_bytes = ("\n".join(json.dumps(r, ensure_ascii=False) for r in requests) + "\n").encode("utf-8")
            proc = subprocess.run(
                [sys.executable, os.path.join(REPO_ROOT, "mcp_server.py"), "--data", data_path],
                input=stdin_bytes,
                capture_output=True,
                cwd=REPO_ROOT,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
            lines = [ln for ln in proc.stdout.decode("utf-8").splitlines() if ln.strip()]
            # 13 条消息里 notifications/initialized 无回包，应返回 12 条响应
            self.assertEqual(len(lines), 12)
            by_id = {json.loads(ln)["id"]: json.loads(ln) for ln in lines}

            self.assertEqual(by_id[1]["result"]["protocolVersion"], "2025-03-26")
            self.assertEqual(by_id[2]["result"], {})
            tool_names = [t["name"] for t in by_id[3]["result"]["tools"]]
            self.assertEqual(tool_names, [
                "get_quota_summary", "get_agent_activity", "get_peak_pricing",
                "list_items", "add_item", "update_or_remove_item", "launch_dashboard",
            ])

            for req_id in (4, 5, 6, 7, 8, 9, 10, 11):
                self.assertFalse(by_id[req_id]["result"]["isError"], by_id[req_id])

            peak = json.loads(by_id[4]["result"]["content"][0]["text"])
            self.assertIn("deepseek", peak)
            self.assertIn("zcode", peak)

            act = json.loads(by_id[5]["result"]["content"][0]["text"])
            self.assertIn("Claude", act["tools"])

            listed = json.loads(by_id[10]["result"]["content"][0]["text"])
            self.assertEqual(listed["items"][0]["name"], "测试订阅")
            self.assertEqual(listed["items"][0]["due"], "2027-08-01 00:00")

            self.assertEqual(by_id[12]["error"]["code"], -32601)

    def test_cli_json_end_to_end(self):
        with tempfile.TemporaryDirectory() as td:
            data_path = os.path.join(td, "data.json")
            base = [sys.executable, os.path.join(REPO_ROOT, "cli.py"), "--data", data_path, "--json"]

            r_peak = subprocess.run(base + ["peak"], capture_output=True, text=True, encoding="utf-8", cwd=REPO_ROOT)
            self.assertEqual(r_peak.returncode, 0, r_peak.stderr)
            self.assertIn("beijing_time", json.loads(r_peak.stdout))

            r_add = subprocess.run(
                base + ["items", "add", "--name", "CLI订阅", "--type", "deadline", "--due", "2027-09-01 12:00"],
                capture_output=True, text=True, encoding="utf-8", cwd=REPO_ROOT)
            self.assertEqual(r_add.returncode, 0, r_add.stderr)
            self.assertTrue(json.loads(r_add.stdout)["ok"])

            r_list = subprocess.run(base + ["items", "list"], capture_output=True, text=True, encoding="utf-8", cwd=REPO_ROOT)
            self.assertEqual(r_list.returncode, 0, r_list.stderr)
            names = [it["name"] for it in json.loads(r_list.stdout)["items"]]
            self.assertIn("CLI订阅", names)

            r_rm = subprocess.run(base + ["items", "remove", "--name", "CLI订阅"],
                                  capture_output=True, text=True, encoding="utf-8", cwd=REPO_ROOT)
            self.assertEqual(r_rm.returncode, 0, r_rm.stderr)
            self.assertTrue(json.loads(r_rm.stdout)["ok"])

    def test_cli_overview_aggregates_all_sections(self):
        with tempfile.TemporaryDirectory() as td:
            data_path = os.path.join(td, "data.json")
            base = [sys.executable, os.path.join(REPO_ROOT, "cli.py"), "--data", data_path]
            r_add = subprocess.run(
                base + ["--json", "items", "add", "--name", "总览订阅", "--type", "deadline", "--due", "2027-10-01 00:00"],
                capture_output=True, text=True, encoding="utf-8", cwd=REPO_ROOT)
            self.assertEqual(r_add.returncode, 0, r_add.stderr)

            r_json = subprocess.run(
                base + ["--json", "overview", "--no-live", "--all"],
                capture_output=True, text=True, encoding="utf-8", cwd=REPO_ROOT)
            self.assertEqual(r_json.returncode, 0, r_json.stderr)
            data = json.loads(r_json.stdout)
            for key in ("peak", "quota", "activity", "items"):
                self.assertIn(key, data)
            self.assertIn("deepseek", data["peak"])
            self.assertIn("zcode", data["peak"])
            self.assertFalse(data["quota"]["include_live"])
            self.assertIn("rings", data["quota"])
            self.assertIn("tools", data["activity"])
            names = [it["name"] for it in data["items"]["items"]]
            self.assertIn("总览订阅", names)

            r_text = subprocess.run(
                base + ["overview", "--no-live"],
                capture_output=True, text=True, encoding="utf-8", cwd=REPO_ROOT)
            self.assertEqual(r_text.returncode, 0, r_text.stderr)
            for section in ("峰谷状态", "实时额度", "智能体活跃状态", "订阅条目"):
                self.assertIn(section, r_text.stdout)
            self.assertIn("总览订阅", r_text.stdout)


if __name__ == "__main__":
    unittest.main()
