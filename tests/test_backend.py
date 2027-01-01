# -*- coding: utf-8 -*-
"""backend 与解耦约束测试（验证并发增量返回、stale 错误保留、无 Tk/PIL 导入）。"""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import backend
import core


class TestBackend(unittest.TestCase):
    def test_v2_imports_exclude_tk_and_pil(self):
        code = (
            "import backend, main, sys; "
            "assert 'tkinter' not in sys.modules, 'tkinter leaked'; "
            "assert 'PIL' not in sys.modules, 'PIL leaked'; "
            "print('CLEAN')"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("CLEAN", proc.stdout)

    def test_migration_persists_on_init(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "data.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({
                    "items": [{"name": "反重力", "type": "cycle", "cycle_value": 5,
                               "cycle_unit": "小时", "anchor": "2026-01-01 00:00"}]
                }, f, ensure_ascii=False)
            be = backend.QuotaBackend(path)
            try:
                self.assertEqual(len(be.items), 2)
                saved = core.load_json_file(path)
                self.assertEqual(saved["items"][0]["source"], "antigravity")
            finally:
                be.shutdown()

    def test_concurrent_fetch_streams_fast_source_first(self):
        release_slow = threading.Event()
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "data.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({
                    "items": [
                        {"name": "Codex · 5h", "group": "Codex", "type": "live",
                         "source": "codex", "match": "primary"},
                        {"name": "Token Plan", "type": "live",
                         "source": "bailian", "match": "month"},
                    ]
                }, f, ensure_ascii=False)

            def fast_codex():
                return {"primary": {"ratio": 0.8, "next_reset": None, "detail": "剩余 80%"}}

            def slow_bailian():
                release_slow.wait(timeout=2.0)
                return {"month": {"ratio": 0.5, "next_reset": None, "detail": "剩余 50%"}}

            be = backend.QuotaBackend(path)
            try:
                with mock.patch.dict(core.LIVE_FETCHERS, {"codex": fast_codex, "bailian": slow_bailian}):
                    be.request_live_now()
                    deadline = time.time() + 1.5
                    while time.time() < deadline:
                        be._drain_live_locked()
                        if "codex" in be.live_data:
                            break
                        time.sleep(0.02)
                    self.assertIn("codex", be.live_data)
                    # slow_bailian 尚未释放，codex 已先一步更新
                    self.assertNotIn("bailian", be.live_data)
                    self.assertTrue(be.live_busy)
                    release_slow.set()
                    deadline2 = time.time() + 1.5
                    while time.time() < deadline2:
                        be._drain_live_locked()
                        if "bailian" in be.live_data:
                            break
                        time.sleep(0.02)
                    self.assertIn("bailian", be.live_data)
                    self.assertFalse(be.live_busy)
            finally:
                release_slow.set()
                be.shutdown()

    def test_stale_preserves_last_error_tip(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "data.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({
                    "items": [
                        {"name": "Codex · 5h", "group": "Codex", "type": "live",
                         "source": "codex", "match": "primary"},
                    ]
                }, f, ensure_ascii=False)
            be = backend.QuotaBackend(path)
            try:
                be.live_data["codex"] = {"primary": {"ratio": 0.6, "next_reset": None, "detail": "剩余 60%"}}
                be.live_queue.put(("codex", None, "Codex 未登录"))
                be._drain_live_locked()
                self.assertTrue(be.live_stale.get("codex"))
                self.assertIsNone(be.live_errors.get("codex"))
                self.assertEqual(be.live_last_errors.get("codex"), "Codex 未登录")
                snap = be.snapshot()
                self.assertIn("Codex 未登录", snap["rings"][0]["outer"]["error"])
            finally:
                be.shutdown()

    def test_snapshot_visible_tools_auto_and_override(self):
        fake_inst = {
            name: {"installed": name in ("Codex", "Claude"), "basis": "测试"}
            for name in core.ACTIVITY_NAMES
        }
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "data.json")
            with mock.patch.object(core, "detect_installed_tools", return_value=fake_inst):
                be = backend.QuotaBackend(path)
            try:
                snap0 = be.snapshot()
                self.assertEqual(snap0["activity"]["visible"], ["Codex", "Claude"])
                self.assertEqual(snap0["peek"]["visible"], ["Codex", "Claude"])
                # 强制隐藏 Claude，强制显示 TRAE
                be.update_settings({
                    "activity_rules": {
                        "Claude": {"process_names": "claude.exe", "window_keywords": "claude", "visibility": "hide"},
                        "TRAE": {"process_names": "Trae.exe", "window_keywords": "trae", "visibility": "show"},
                    }
                })
                snap1 = be.snapshot()
                self.assertEqual(snap1["activity"]["visible"], ["Codex", "TRAE"])
                self.assertEqual(snap1["peek"]["visible"], ["Codex", "TRAE"])
                # 验证持久化
                saved = core.load_json_file(path)
                self.assertEqual(saved["activity_rules"]["Claude"]["visibility"], "hide")
                self.assertEqual(saved["activity_rules"]["TRAE"]["visibility"], "show")
            finally:
                be.shutdown()

    def test_ring_card_single_ring_mode_when_no_5h_limit(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "data.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({
                    "items": [
                        {"name": "Codex · 5小时窗口", "group": "Codex", "type": "live",
                         "source": "codex", "match": "primary"},
                        {"name": "Codex · 每周额度", "group": "Codex", "type": "live",
                         "source": "codex", "match": "secondary"},
                    ]
                }, f, ensure_ascii=False)
            be = backend.QuotaBackend(path)
            try:
                be.live_data["codex"] = {
                    "secondary": {
                        "ratio": 0.99,
                        "next_reset": None,
                        "detail": "剩余 99%",
                        "window_seconds": 604800,
                        "window_label": "周",
                    }
                }
                snap = be.snapshot()
                ring = snap["rings"][0]
                self.assertFalse(ring["has_5h_limit"])
                self.assertTrue(ring["single_ring"])
                self.assertFalse(ring["outer"]["available"])
                self.assertEqual(ring["outer"]["num"], "无限制")
                self.assertAlmostEqual(snap["peek"]["rings"]["Codex"]["ratio"], 0.99, places=2)
                self.assertFalse(snap["live"]["sources_meta"]["codex"]["has_5h_limit"])
            finally:
                be.shutdown()

    def test_snapshot_additive_ring_metadata(self):
        from datetime import datetime, timedelta
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "data.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({
                    "items": [
                        {"name": "Codex · 5h", "group": "Codex", "type": "live",
                         "source": "codex", "match": "primary"},
                        {"name": "Token Plan", "type": "live",
                         "source": "bailian", "match": "month"},
                        {"name": "TAG", "type": "deadline",
                         "start": "2026-12-01 00:00", "due": "2027-01-31 00:00"},
                        {"name": "ShortSub", "type": "deadline",
                         "start": "2026-12-01 00:00", "due": "2027-01-20 00:00"},
                    ],
                    "activity_rules": {
                        "Codex": {"process_names": "Codex.exe", "window_keywords": "codex", "visibility": "hide"},
                    },
                }, f, ensure_ascii=False)
            be = backend.QuotaBackend(path)
            try:
                now = datetime(2027, 1, 1, 0, 0, 0)
                be.live_data["bailian"] = {
                    "month": {"ratio": 0.72, "next_reset": None, "detail": "剩余 72%"}
                }
                snap = be.snapshot(now=now)
                self.assertFalse(snap["rings"][0]["show_activity"])
                self.assertIn("activity_detail", snap["rings"][0])

                # 启用显示后 show_activity 应为 True
                be.update_settings({
                    "activity_rules": {
                        "Codex": {"process_names": "Codex.exe", "window_keywords": "codex", "visibility": "show"},
                    },
                })
                snap2 = be.snapshot(now=now)
                self.assertTrue(snap2["rings"][0]["show_activity"])

                by_name = {b["name"]: b for b in snap2["bars"]}
                tok = by_name["Token Plan"]
                self.assertAlmostEqual(tok["ring_ratio"], 0.72, places=3)
                self.assertEqual(tok["ring_col"], core.status_color(0.72))
                self.assertEqual(tok["ring_center"], "72%")
                self.assertEqual(tok["ring_sub"], "月额度")
                self.assertEqual(tok["ring_foot_k"], "窗口")
                self.assertTrue(bool(tok["ring_foot_v"]))

                tag = by_name["TAG"]
                self.assertAlmostEqual(tag["ring_ratio"], 30.0 / 61.0, places=3)
                self.assertEqual(tag["ring_col"], tag["bar_col"])
                self.assertEqual(tag["ring_center"], "30天")
                self.assertEqual(tag["ring_sub"], "剩余")
                self.assertEqual(tag["ring_foot_k"], "到期")
                self.assertEqual(tag["ring_foot_v"], "2027-01-31")
                self.assertEqual(tag["ring_foot_top_k"], "")
                self.assertEqual(tag["ring_foot_top_v"], "")

                self.assertEqual(snap2["peek"]["token"]["ring_col"], core.status_color(0.72))
                self.assertFalse(snap2["peek"]["token"]["error"])
                self.assertIn(snap2["peek"]["zcode_badge"], ("5折", "高峰"))
                self.assertEqual(snap2["peek"]["zcode_badge"], snap2["activity"]["zcode"]["badge"])
                self.assertTrue(bool(snap2["peek"]["zcode_tip"]))
                dl = snap2["peek"]["deadlines"][0]
                self.assertEqual(dl["name"], "TAG")
                self.assertAlmostEqual(dl["ring_ratio"], 30.0 / 61.0, places=3)
                self.assertIn("TAG", dl["tip"])
                self.assertIn("2027-01-31", dl["tip"])

                # <30 天订阅在 1 秒 tick 前后 peek.deadlines.bar_ratio 必须稳定，防止灵动岛重绘重置动画
                snap_next = be.snapshot(now=now + timedelta(seconds=1))
                self.assertEqual(
                    [d["bar_ratio"] for d in snap2["peek"]["deadlines"]],
                    [d["bar_ratio"] for d in snap_next["peek"]["deadlines"]],
                )

                # Token Plan 有明确重置时间戳时，底部标签显示“到期”
                be.live_data["bailian"] = {
                    "month": {
                        "ratio": 0.72,
                        "next_reset": int(datetime(2027, 1, 28, 0, 0, 0).timestamp()),
                        "detail": "剩余 72%",
                    }
                }
                snap_tok_due = be.snapshot(now=now)
                tok_due = {b["name"]: b for b in snap_tok_due["bars"]}["Token Plan"]
                self.assertEqual(tok_due["ring_foot_k"], "到期")
                self.assertEqual(tok_due["ring_foot_v"], "2027-01-28")
                self.assertEqual(tok_due["ring_foot_top_k"], "剩余")
                self.assertEqual(tok_due["ring_foot_top_v"], "27天")
                self.assertEqual(tok_due["days_suffix"], "到期")
                self.assertNotIn("重置", tok_due["days_main"])

                # bailian 获取失败时 peek.token 应携带 error 标志与非空提示
                be.live_data.pop("bailian", None)
                be.live_errors["bailian"] = "AUTH:登录已过期"
                snap3 = be.snapshot(now=now)
                self.assertTrue(snap3["peek"]["token"]["error"])
                self.assertTrue(bool(snap3["peek"]["token"]["error_tip"]))
            finally:
                be.shutdown()

    def test_live_retry_backoff_skips_auth_and_retries_on_tick(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "data.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({
                    "items": [
                        {"name": "Codex · 每周", "group": "Codex", "type": "live",
                         "source": "codex", "match": "secondary"},
                        {"name": "Token Plan", "type": "live",
                         "source": "bailian", "match": "month"},
                    ]
                }, f, ensure_ascii=False)
            be = backend.QuotaBackend(path)
            try:
                # 首次临时失败 -> 15s 退避
                t0 = time.time()
                be.live_queue.put(("codex", None, "HTTP Error 403: Forbidden"))
                be._drain_live_locked()
                self.assertEqual(be._live_fail_count.get("codex"), 1)
                self.assertGreaterEqual(be._live_retry_at.get("codex", 0), t0 + 14.0)
                self.assertLessEqual(be._live_retry_at.get("codex", 0), t0 + 16.5)

                # 第二次临时失败 -> 30s 退避
                t1 = time.time()
                be.live_queue.put(("codex", None, "timed out"))
                be._drain_live_locked()
                self.assertEqual(be._live_fail_count.get("codex"), 2)
                self.assertGreaterEqual(be._live_retry_at.get("codex", 0), t1 + 29.0)
                self.assertLessEqual(be._live_retry_at.get("codex", 0), t1 + 31.5)

                # AUTH 错误不走短退避重试
                be.live_queue.put(("bailian", None, "AUTH:登录已过期"))
                be._drain_live_locked()
                self.assertNotIn("bailian", be._live_retry_at)
                self.assertNotIn("bailian", be._live_fail_count)

                # 到期后 tick() 应重新触发该源抓取
                be._live_retry_at["codex"] = time.time() - 1.0
                be._activity_ts = time.time()
                with mock.patch.object(be, "_request_live_locked", return_value=True) as mocked:
                    be.tick()
                    mocked.assert_called_once_with(["codex"])
                self.assertNotIn("codex", be._live_retry_at)

                # 成功后清零计数与退避时间
                be._live_retry_at["codex"] = time.time() + 60.0
                be.live_queue.put(("codex", {"secondary": {"ratio": 0.9, "next_reset": None, "detail": "剩余 90%"}}, None))
                be._drain_live_locked()
                self.assertNotIn("codex", be._live_fail_count)
                self.assertNotIn("codex", be._live_retry_at)
            finally:
                be.shutdown()

    def test_startup_transparent_env_and_set_window_rect_flags(self):
        code = (
            "import os, main, core; "
            "assert os.environ.get('WEBVIEW2_DEFAULT_BACKGROUND_COLOR') == '00000000', "
            "repr(os.environ.get('WEBVIEW2_DEFAULT_BACKGROUND_COLOR')); "
            "core.set_window_rect(0, 0, 0, 100, 100, show=False, frame_changed=True); "
            "print('OK_STARTUP_BG')"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("OK_STARTUP_BG", proc.stdout)

    def test_all_core_symbol_references_exist(self):
        import re
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        missing = []
        for fname in ("main.py", "backend.py", "cli.py", "mcp_server.py"):
            path = os.path.join(repo_root, fname)
            with open(path, encoding="utf-8") as f:
                txt = f.read()
            for sym in sorted(set(re.findall(r"\bcore\.([A-Za-z0-9_]+)", txt))):
                if not hasattr(core, sym):
                    missing.append((fname, sym))
        self.assertEqual(missing, [], "Missing core exports: %s" % (missing,))


if __name__ == "__main__":
    unittest.main()
