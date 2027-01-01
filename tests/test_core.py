# -*- coding: utf-8 -*-
"""core 包核心规则与回归测试（零外部依赖，兼容 unittest 与 pytest）。"""

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import core
from core import activity, config, fetchers, time_rules


class TestTimeRules(unittest.TestCase):
    def test_next_reset_multi_month_aligned(self):
        # 锚点 2026-01-31，每 3 个月重置一次：应落在 2026-04-30、2026-07-31、2026-10-31
        item = {"type": "cycle", "cycle_value": 3, "cycle_unit": "月",
                "anchor": "2026-01-31 12:00"}
        nxt1 = time_rules.next_reset(item, datetime(2026, 2, 10, 0, 0))
        self.assertEqual(nxt1, datetime(2026, 4, 30, 12, 0))
        nxt2 = time_rules.next_reset(item, datetime(2026, 5, 1, 0, 0))
        self.assertEqual(nxt2, datetime(2026, 7, 31, 12, 0))
        nxt3 = time_rules.next_reset(item, datetime(2026, 11, 1, 0, 0))
        self.assertEqual(nxt3, datetime(2027, 1, 31, 12, 0))

    def test_next_reset_six_months(self):
        item = {"type": "cycle", "cycle_value": 6, "cycle_unit": "月",
                "anchor": "2026-01-15 08:00"}
        nxt = time_rules.next_reset(item, datetime(2026, 8, 1, 0, 0))
        self.assertEqual(nxt, datetime(2027, 1, 15, 8, 0))

    def test_next_reset_before_anchor(self):
        item = {"type": "cycle", "cycle_value": 3, "cycle_unit": "月",
                "anchor": "2026-06-01 09:00"}
        nxt = time_rules.next_reset(item, datetime(2026, 5, 1, 0, 0))
        self.assertEqual(nxt, datetime(2026, 6, 1, 9, 0))

    def test_glm_peak_state_uses_beijing_tz(self):
        # UTC 06:30 = 北京时间 14:30（工作日高峰）
        utc_peak = datetime(2026, 12, 28, 6, 30, tzinfo=timezone.utc)  # 周一
        is_peak, label, _col = time_rules.glm_peak_state(utc_peak)
        self.assertTrue(is_peak)
        self.assertIn("高峰", label)

        # UTC 10:30 = 北京时间 18:30（低谷）
        utc_off = datetime(2026, 12, 28, 10, 30, tzinfo=timezone.utc)
        is_peak2, label2, _col2 = time_rules.glm_peak_state(utc_off)
        self.assertFalse(is_peak2)
        self.assertIn("5 折", label2)

        # 周五晚上北京时间 20:00 -> 下周一 14:00
        utc_fri = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)  # 周五 20:00 CST
        is_peak3, label3, _col3 = time_rules.glm_peak_state(utc_fri)
        self.assertFalse(is_peak3)
        self.assertIn("下周一 14:00", label3)

    def test_deepseek_peak_state_uses_beijing_tz(self):
        utc_morning_peak = datetime(2026, 12, 28, 1, 30, tzinfo=timezone.utc)  # 周一 09:30 CST
        is_peak, badge, _col, _tip = time_rules.deepseek_peak_state(utc_morning_peak)
        self.assertTrue(is_peak)
        self.assertEqual(badge, "高峰")

        utc_sat = datetime(2026, 12, 26, 2, 0, tzinfo=timezone.utc)  # 周六 10:00 CST
        is_peak2, badge2, _col2, tip2 = time_rules.deepseek_peak_state(utc_sat)
        self.assertFalse(is_peak2)
        self.assertEqual(badge2, "5折")
        self.assertIn("周末", tip2)

    def test_bar_rows_and_metrics(self):
        self.assertEqual(time_rules.bar_rows_for(None), [0.0])
        self.assertEqual(time_rules.bar_rows_for(0), [0.0])
        self.assertEqual(time_rules.bar_rows_for(15 * 86400), [0.5])
        self.assertEqual(time_rules.bar_rows_for(45 * 86400), [1.0, 0.5])
        self.assertEqual(time_rules.bar_rows_for(75 * 86400), [1.0, 1.0, 0.5])
        self.assertEqual(time_rules.bar_rows_for(120 * 86400), [1.0, 1.0, 1.0])
        self.assertEqual(time_rules.bar_row_metrics(1), (7, 0))
        self.assertEqual(time_rules.bar_row_metrics(2), (5, 2))
        self.assertEqual(time_rules.bar_row_metrics(3), (3, 2))

    def test_days_bar_color_thresholds(self):
        self.assertEqual(time_rules.days_bar_color(0.5 * 86400), config.RED)
        self.assertEqual(time_rules.days_bar_color(2.5 * 86400), config.ORANGE)
        self.assertEqual(time_rules.days_bar_color(5.0 * 86400), config.YELLOW)
        self.assertEqual(time_rules.days_bar_color(10.0 * 86400), config.SAFE_BAR)


class TestConfigAndAtomicWrite(unittest.TestCase):
    def test_migrate_items_and_clean(self):
        legacy = [
            {"name": "反重力", "type": "cycle", "cycle_value": 5, "cycle_unit": "小时",
             "anchor": "2026-01-01 00:00", "color": "#a371f7"},
            {"name": "Codex 周额度", "type": "cycle", "cycle_value": 1, "cycle_unit": "周",
             "anchor": "2026-01-01 00:00"},
            {"name": "Token Plan", "type": "live", "source": "bailian", "match": "month",
             "start": "stale-field", "due": "stale-field"},
        ]
        migrated, changed = config.migrate_items(legacy)
        self.assertTrue(changed)
        self.assertEqual(len(migrated), 4)
        self.assertEqual(migrated[0]["source"], "antigravity")
        self.assertEqual(migrated[1]["match"], "weekly")
        self.assertEqual(migrated[2]["source"], "codex")
        self.assertEqual(migrated[2]["match"], "secondary")
        self.assertNotIn("start", migrated[3])
        self.assertNotIn("due", migrated[3])

    def test_atomic_write_json_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "sub", "data.json")
            payload = {"hello": "世界", "items": [1, 2, 3]}
            config.atomic_write_json(p, payload)
            self.assertEqual(config.load_json_file(p), payload)
            # 确保未残留临时文件
            leftovers = [fn for fn in os.listdir(os.path.dirname(p)) if ".tmp." in fn]
            self.assertEqual(leftovers, [])


class TestActivityAndFetchers(unittest.TestCase):
    def test_classify_and_match(self):
        self.assertEqual(activity.classify_activity_state(True, False), "working")
        self.assertEqual(activity.classify_activity_state(False, True), "idle")
        self.assertEqual(activity.classify_activity_state(False, False), "offline")
        self.assertEqual(activity.match_activity_processes({"codex.exe", "node.exe"}, "Codex"),
                         ["codex.exe"])
        self.assertEqual(activity.match_activity_windows(["my trae ide", "notepad"], "TRAE，cursor"),
                         ["my trae ide"])

    def test_zcode_cross_midnight_fallback(self):
        # 模拟 00:00:30：当天日志刚创建仅含心跳，前一天 23:59:50 有真实工具调用事件
        with tempfile.TemporaryDirectory() as td:
            log_dir = os.path.join(td, ".zcode", "cli", "log")
            os.makedirs(log_dir)
            today_dt = datetime(2026, 12, 31, 0, 0, 30, tzinfo=timezone.utc)
            prev_dt = datetime(2026, 12, 30, 23, 59, 50, tzinfo=timezone.utc)
            today_file = os.path.join(log_dir, "zcode-%s.jsonl" % datetime.fromtimestamp(today_dt.timestamp()).strftime("%Y-%m-%d"))
            prev_file = os.path.join(log_dir, "zcode-%s.jsonl" % (datetime.fromtimestamp(today_dt.timestamp()) - timedelta(days=1)).strftime("%Y-%m-%d"))
            with open(today_file, "w", encoding="utf-8") as f:
                f.write(json.dumps({"event": "zcode_protocol.process.memory_sample",
                                    "timestamp": today_dt.isoformat()}) + "\n")
            with open(prev_file, "w", encoding="utf-8") as f:
                f.write(json.dumps({"event": "tool.call",
                                    "timestamp": prev_dt.isoformat()}) + "\n")
            with mock.patch.object(activity, "HOME_DIR", td):
                res = activity._probe_zcode_activity(today_dt.timestamp())
            self.assertTrue(res["active"])
            self.assertAlmostEqual(res["age"], 40.0, delta=1.0)

    def test_antigravity_fetcher_tolerates_vanished_hub_file(self):
        with tempfile.TemporaryDirectory() as td:
            ghost = os.path.join(td, "hub_9999.json")
            with open(ghost, "w", encoding="utf-8") as f:
                f.write("{}")
            with mock.patch.object(fetchers, "AGY_DAEMON_DIR", td), \
                 mock.patch.object(os.path, "getmtime", side_effect=FileNotFoundError("gone")):
                with self.assertRaises(RuntimeError):
                    fetchers.fetch_antigravity_usage()

    def test_find_bailian_cli_priority(self):
        # 默认 bailian.mjs + node 存在时优先直连 node（避开 cmd.exe 包装层）
        with mock.patch.object(os.path, "exists", return_value=True), \
             mock.patch.object(fetchers, "find_node_executable", return_value="C:\\node.exe"), \
             mock.patch.object(fetchers.shutil, "which", return_value="C:\\npm\\bl.CMD"):
            self.assertEqual(fetchers.find_bailian_cli(), ["C:\\node.exe", fetchers.BAILIAN_CLI])
        # 默认脚本不存在时回退 PATH（兼容 nvm / fnm / volta / pnpm）
        with mock.patch.object(os.path, "exists", return_value=False), \
             mock.patch.object(fetchers, "find_node_executable", return_value=None), \
             mock.patch.object(fetchers.shutil, "which", side_effect=lambda n: "C:\\nvm\\bl.cmd" if n == "bl" else None):
            self.assertEqual(fetchers.find_bailian_cli(), ["C:\\nvm\\bl.cmd"])

    def test_is_tool_visible_modes(self):
        self.assertTrue(activity.is_tool_visible("auto", True, "offline"))
        self.assertFalse(activity.is_tool_visible("auto", False, "offline"))
        self.assertTrue(activity.is_tool_visible("auto", False, "idle"))
        self.assertTrue(activity.is_tool_visible("auto", False, "working"))
        self.assertTrue(activity.is_tool_visible("show", False, "offline"))
        self.assertFalse(activity.is_tool_visible("hide", True, "working"))

    def test_resolve_activity_rules_visibility_compat(self):
        rules = activity.resolve_activity_rules({
            "Codex": {"process_names": "Codex.exe", "window_keywords": "codex"},
            "TRAE": {"process_names": "Trae.exe", "window_keywords": "trae", "visibility": "invalid"},
            "Claude": {"visibility": "hide"},
        })
        self.assertIn("Claude", rules)
        self.assertEqual(rules["Codex"]["visibility"], "auto")
        self.assertEqual(rules["TRAE"]["visibility"], "auto")
        self.assertEqual(rules["Claude"]["visibility"], "hide")

    def test_probe_claude_activity(self):
        with tempfile.TemporaryDirectory() as td:
            proj = os.path.join(td, ".claude", "projects", "p1")
            os.makedirs(proj)
            sess = os.path.join(proj, "session.jsonl")
            with open(sess, "w", encoding="utf-8") as f:
                f.write("{}\n")
            now = 1800000000.0
            os.utime(sess, (now - 10, now - 10))
            activity.reset_probe_caches()
            with mock.patch.object(activity, "HOME_DIR", td):
                res_active = activity._probe_claude_activity(now, full_scan=True)
            self.assertTrue(res_active["active"])
            os.utime(sess, (now - 300, now - 300))
            activity.reset_probe_caches()
            with mock.patch.object(activity, "HOME_DIR", td):
                res_idle = activity._probe_claude_activity(now, full_scan=True)
            self.assertFalse(res_idle["active"])

    def test_detect_installed_tools_uninstall_trae_and_install_claude(self):
        # 模拟：TRAE 仅残留配置目录但无 exe/命令/注册表；Claude 已装 CLI；Codex 在 MSIX 中
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, "Trae CN", "ModularData", "ai-agent"))
            activity.reset_probe_caches()
            with mock.patch.object(activity, "APPDATA_DIR", td), \
                 mock.patch.object(activity, "LOCALAPPDATA_DIR", td), \
                 mock.patch.object(activity, "HOME_DIR", td), \
                 mock.patch.object(activity, "scan_uninstall_registry", return_value=[]), \
                 mock.patch.object(activity, "scan_appx_registry", return_value=["OpenAI.Codex_1.0.0_x64__abc"]), \
                 mock.patch.object(activity.shutil, "which", side_effect=lambda cmd: r"C:\bin\claude.exe" if cmd == "claude" else None):
                inst = activity.detect_installed_tools(force=True, now=1800000000.0)
            self.assertFalse(inst["TRAE"]["installed"])
            self.assertTrue(inst["Claude"]["installed"])
            self.assertIn("claude", inst["Claude"]["basis"])
            self.assertTrue(inst["Codex"]["installed"])
            self.assertFalse(inst["ZCode"]["installed"])

    def test_codex_weekly_only_detected_as_no_5h(self):
        fake_payload = {
            "rate_limit": {
                "primary_window": {
                    "used_percent": 1,
                    "limit_window_seconds": 604800,
                    "reset_at": 1800000000,
                },
                "secondary_window": None,
            }
        }

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps(fake_payload).encode("utf-8")

        with tempfile.TemporaryDirectory() as td:
            auth_p = os.path.join(td, "auth.json")
            with open(auth_p, "w", encoding="utf-8") as f:
                json.dump({"tokens": {"access_token": "dummy"}}, f)
            with mock.patch.object(fetchers, "CODEX_AUTH", auth_p), \
                 mock.patch.object(fetchers.urllib.request, "urlopen", return_value=_Resp()):
                data = fetchers.fetch_codex_usage()
        self.assertNotIn("primary", data)
        self.assertIn("secondary", data)
        meta = fetchers.summarize_source_windows(data)
        self.assertFalse(meta["has_5h_limit"])
        self.assertEqual(meta["windows"], ["secondary"])

    def test_codex_dual_window_detected_as_has_5h(self):
        fake_payload = {
            "rate_limit": {
                "primary_window": {"used_percent": 20, "limit_window_seconds": 18000, "reset_at": 1800000000},
                "secondary_window": {"used_percent": 50, "limit_window_seconds": 604800, "reset_at": 1800500000},
            }
        }

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps(fake_payload).encode("utf-8")

        with tempfile.TemporaryDirectory() as td:
            auth_p = os.path.join(td, "auth.json")
            with open(auth_p, "w", encoding="utf-8") as f:
                json.dump({"tokens": {"access_token": "dummy"}}, f)
            with mock.patch.object(fetchers, "CODEX_AUTH", auth_p), \
                 mock.patch.object(fetchers.urllib.request, "urlopen", return_value=_Resp()):
                data = fetchers.fetch_codex_usage()
        self.assertIn("primary", data)
        self.assertIn("secondary", data)
        meta = fetchers.summarize_source_windows(data)
        self.assertTrue(meta["has_5h_limit"])

    def test_bailian_detects_optional_5h_and_month(self):
        class _Proc:
            def __init__(self, out):
                self.stdout = out
                self.stderr = ""

        with mock.patch.object(fetchers, "find_bailian_cli", return_value=["node", "bailian.mjs"]):
            with mock.patch.object(fetchers.subprocess, "run",
                                   return_value=_Proc('{"per1MonthPercentage": 0.2, "hasQuotaData": true}')):
                only_month = fetchers.fetch_bailian_usage()
            self.assertFalse(fetchers.summarize_source_windows(only_month)["has_5h_limit"])

            with mock.patch.object(fetchers.subprocess, "run",
                                   return_value=_Proc('{"per5HourPercentage": 0.1, "per1MonthPercentage": 0.2}')):
                with_5h = fetchers.fetch_bailian_usage()
            self.assertTrue(fetchers.summarize_source_windows(with_5h)["has_5h_limit"])
            self.assertIn("5h", with_5h)


if __name__ == "__main__":
    unittest.main()
