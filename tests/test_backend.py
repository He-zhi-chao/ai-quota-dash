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
