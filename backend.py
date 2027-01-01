# -*- coding: utf-8 -*-
"""仪表盘 v2 后端服务（无 tkinter / Pillow 依赖）。

核心能力统一复用无 GUI 的 `core` 包：
  · 实时额度并发抓取（Codex / Antigravity / ZCode / Token Plan，单源完成即增量推送）
  · DeepSeek / ZCode 峰谷 5 折规则（统一北京时间 UTC+8）
  · Win32 ctypes 三态在线检测（热缓存 + 低频全量兜底，进程名 + 窗口标题关键词）
  · data.json 原子读写（100% 兼容 v1.2.0 已有数据）
"""

import copy
import os
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import core

LIVE_RETRY_BACKOFF = (15, 30, 60)


def _should_fast_retry(err_msg):
    """临时网络/代理/限流失败走短退避重试；登录失效或缺少凭证不高频重试。"""
    if not err_msg or err_msg.startswith("AUTH:"):
        return False
    for hint in ("未找到", "未登录", "未知数据来源"):
        if hint in err_msg:
            return False
    return True


def _clamp_int(value, lo, hi, default):
    try:
        n = int(round(float(value)))
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _safe_int(value, default=None):
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return default


class QuotaBackend:
    """线程安全的后端状态机：数据 / 实时额度并发拉取 / 活跃态 / 视图快照。"""

    def __init__(self, data_path=None):
        self.data_path = data_path or core.DATA_FILE
        self._lock = threading.RLock()
        self._live_executor = ThreadPoolExecutor(
            max_workers=4, thread_name_prefix="qt-live")
        self._init_state()

    def shutdown(self):
        try:
            self._live_executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass

    @property
    def live_busy(self):
        with self._lock:
            return bool(self._live_in_flight)

    # ------------------------------------------------------------------
    # 初始化 / 数据兼容
    # ------------------------------------------------------------------
    def _read_data_file(self):
        return core.load_json_file(self.data_path)

    def _init_state(self):
        file_existed = os.path.isfile(self.data_path)
        self.data = self._read_data_file()
        raw_items = self.data.get("items") or core.default_items()
        try:
            self.items, self._items_migrated = core.migrate_items(raw_items)
        except Exception:
            self.items = [core.clean_item(it) for it in raw_items if isinstance(it, dict)]
            self._items_migrated = False

        win = self.data.get("window")
        win = win if isinstance(win, dict) else {}
        self.card_x = _safe_int(win.get("x"))
        self.card_y = _safe_int(win.get("y"))
        self.win_w = _clamp_int(win.get("width", core.WIN_W),
                                core.WIN_MIN_W, core.WIN_MAX_W, core.WIN_W)
        self.win_h = _clamp_int(win.get("height", core.WIN_DEFAULT_H),
                                core.WIN_MIN_H, core.WIN_MAX_H, core.WIN_DEFAULT_H)
        self.collapsed = bool(win.get("collapsed", False))
        self.hide_taskbar = bool(win.get("hide_taskbar", False))

        edge0 = win.get("dock_edge", "none")
        self.dock_edge = edge0 if edge0 in core.DOCK_EDGES else "none"
        self.dock_auto_snap = bool(win.get("dock_auto_snap", True))
        mode0 = win.get("dock_mode", core.DOCK_MODE_ISLAND)
        self.dock_display_mode = (mode0 if mode0 in core.DOCK_DISPLAY_MODES
                                  else core.DOCK_MODE_ISLAND)
        self.dock_offset = max(0, _safe_int(win.get("dock_offset"), 0) or 0)
        top0 = bool(win.get("topmost", False))
        if self.dock_edge != "none":
            self.user_topmost = bool(win.get("dock_prev_topmost", top0))
        else:
            self.user_topmost = top0

        app_cfg = self.data.get("appearance")
        app_cfg = app_cfg if isinstance(app_cfg, dict) else {}
        mat0 = app_cfg.get("material", core.MATERIAL_DEFAULT)
        self.material_mode = mat0 if mat0 in core.MATERIAL_MODES else core.MATERIAL_DEFAULT
        op0 = _safe_int(app_cfg.get("glass_opacity", core.GLASS_OPACITY_DEFAULT),
                        core.GLASS_OPACITY_DEFAULT)
        if op0 is None:
            op0 = core.GLASS_OPACITY_DEFAULT
        ver0 = _safe_int(app_cfg.get("v", 1), 1) or 1
        if ver0 < core.GLASS_APPEARANCE_VERSION and op0 == 82:
            op0 = core.GLASS_OPACITY_DEFAULT
        self.glass_opacity = _clamp_int(op0, core.GLASS_OPACITY_MIN,
                                        core.GLASS_OPACITY_MAX, core.GLASS_OPACITY_DEFAULT)

        # 实时额度缓存（按源并发拉取）
        self.live_data = {}
        self.live_errors = {}
        self.live_last_errors = {}
        self.live_stale = {}
        self.live_ok_time = {}
        self._live_in_flight = set()
        self._live_fail_count = {}
        self._live_retry_at = {}
        self.live_queue = queue.Queue()
        self.live_updated = None
        self._live_updated_ts = None
        self._live_refresh_pending = False
        self._reset_refreshed = {}  # (src, next_reset) -> unix_ts

        # 活跃态与本机安装状态缓存（首帧即可准确隐藏未安装工具）
        self._installed = core.detect_installed_tools()
        self._activity = {name: "offline" for name in core.ACTIVITY_NAMES}
        self._activity_detail = {}
        self._activity_ts = 0.0
        self._activity_busy = False
        self._activity_rerun_pending = False
        self.activity_queue = queue.Queue()

        # 若旧 data.json 触发了条目迁移，立即原子落盘固化
        if self._items_migrated and file_existed:
            self.persist_locked()

    # ------------------------------------------------------------------
    # 活跃态探测（Win32 ctypes，后台线程；支持 force 排队重跑）
    # ------------------------------------------------------------------
    def activity_rules(self):
        with self._lock:
            return core.resolve_activity_rules(self.data.get("activity_rules"))

    def _request_activity_locked(self, force=False):
        if self._activity_busy:
            if force:
                self._activity_rerun_pending = True
            return False
        self._activity_busy = True
        self._activity_ts = time.time()
        rules = core.resolve_activity_rules(self.data.get("activity_rules"))

        def worker():
            try:
                res = core.collect_activity(rules=rules, full_scan=bool(force))
            except Exception as exc:
                res = {name: {"state": "offline", "active": False, "age": None,
                              "basis": "探测异常：%s" % exc, "detail": "探测异常"}
                       for name in core.ACTIVITY_NAMES}
            self.activity_queue.put(res)

        threading.Thread(target=worker, daemon=True, name="qt-activity").start()
        return True

    def _drain_activity_locked(self):
        latest = None
        while True:
            try:
                latest = self.activity_queue.get_nowait()
            except queue.Empty:
                break
        if latest is None:
            return False
        self._activity_busy = False
        self._activity_detail = latest
        for name in core.ACTIVITY_NAMES:
            rec = latest.get(name) or {}
            st = rec.get("state")
            if st not in core.ACTIVITY_STATES:
                st = "working" if rec.get("active") else "offline"
            self._activity[name] = st
            if "installed" in rec:
                self._installed[name] = {
                    "installed": bool(rec.get("installed")),
                    "basis": rec.get("install_basis") or "未检测到安装",
                }
        if self._activity_rerun_pending:
            self._activity_rerun_pending = False
            self._activity_ts = 0.0
            self._request_activity_locked(force=True)
        return True

    def request_activity_now(self):
        with self._lock:
            self._activity_ts = 0.0
            return self._request_activity_locked(force=True)

    # ------------------------------------------------------------------
    # 实时额度并发抓取（按源独立线程 + 单源完成即增量推送）
    # ------------------------------------------------------------------
    def _active_sources_locked(self):
        out = []
        for it in self.items:
            if it.get("type") == "live":
                src = it.get("source") or "bigmodel"
                if src not in out:
                    out.append(src)
        return out

    def _has_live_items_locked(self):
        return any(it.get("type") == "live" for it in self.items)

    def _fetch_one_source(self, src):
        fetcher = core.LIVE_FETCHERS.get(src)
        if fetcher is None:
            self.live_queue.put((src, None, "未知数据来源"))
            return
        data, err = None, None
        for attempt in range(2):
            try:
                data = fetcher()
                err = None
                break
            except Exception as exc:
                msg = str(exc)[:100]
                if attempt == 0 and core.is_transient_error(msg):
                    time.sleep(1.2)
                    continue
                err = msg
                break
        self.live_queue.put((src, data, err))

    def _request_live_locked(self, sources=None):
        if sources is None:
            if not self._has_live_items_locked():
                return False
            sources = self._active_sources_locked()
        submitted = False
        for src in sources:
            if src in self._live_in_flight:
                continue
            self._live_in_flight.add(src)
            try:
                self._live_executor.submit(self._fetch_one_source, src)
                submitted = True
            except Exception as exc:
                self._live_in_flight.discard(src)
                self.live_queue.put((src, None, str(exc)[:100]))
                submitted = True
        return submitted

    def request_live_now(self):
        with self._lock:
            self._live_fail_count.clear()
            self._live_retry_at.clear()
            self._live_updated_ts = time.time()
            started = self._request_live_locked()
            if not started and self._live_in_flight:
                self._live_refresh_pending = True
            return started

    def _drain_live_locked(self):
        got = False
        while True:
            try:
                src, data, err = self.live_queue.get_nowait()
            except queue.Empty:
                break
            got = True
            now = datetime.now()
            self._live_in_flight.discard(src)
            if err is None and data is not None:
                self.live_data[src] = data
                self.live_errors[src] = None
                self.live_last_errors[src] = None
                self.live_stale[src] = False
                self.live_ok_time[src] = now
                self._live_fail_count.pop(src, None)
                self._live_retry_at.pop(src, None)
            else:
                msg = err or "获取失败"
                self.live_last_errors[src] = msg
                # 有旧数据时保留并标记「待更新」，同时保留最近错误原因供悬停提示
                if self.live_data.get(src):
                    self.live_errors[src] = None
                    self.live_stale[src] = True
                else:
                    self.live_errors[src] = msg
                if _should_fast_retry(msg):
                    cnt = self._live_fail_count.get(src, 0) + 1
                    self._live_fail_count[src] = cnt
                    delay = LIVE_RETRY_BACKOFF[min(cnt - 1, len(LIVE_RETRY_BACKOFF) - 1)]
                    self._live_retry_at[src] = time.time() + delay
                else:
                    self._live_fail_count.pop(src, None)
                    self._live_retry_at.pop(src, None)
            self.live_updated = now
            self._live_updated_ts = time.time()
        if not self._live_in_flight and self._live_refresh_pending:
            self._live_refresh_pending = False
            self._request_live_locked()
        return got

    def _check_reset_due_locked(self, now):
        if not self.live_data:
            return
        now_ts = time.time()
        # 清理超过 24h 的旧键，防止长期运行内存无限增长
        if len(self._reset_refreshed) > 64:
            expired = [k for k, ts in self._reset_refreshed.items() if now_ts - ts > 86400]
            for k in expired:
                self._reset_refreshed.pop(k, None)
            if len(self._reset_refreshed) > 100:
                oldest = sorted(self._reset_refreshed.items(), key=lambda kv: kv[1])
                for k, _ts in oldest[:len(self._reset_refreshed) - 100]:
                    self._reset_refreshed.pop(k, None)
        due_sources = []
        for src in self._active_sources_locked():
            if src in self._live_in_flight:
                continue
            for entry in (self.live_data.get(src) or {}).values():
                nxt = core.parse_reset(entry.get("next_reset"))
                if nxt is None or nxt > now:
                    continue
                key = (src, entry.get("next_reset"))
                if key not in self._reset_refreshed:
                    self._reset_refreshed[key] = now_ts
                    if src not in due_sources:
                        due_sources.append(src)
        if due_sources:
            self._request_live_locked(due_sources)

    def tick(self):
        """由主循环周期调用：排空后台队列、触发周期刷新。返回是否有新数据到达。"""
        changed = False
        with self._lock:
            changed |= self._drain_activity_locked()
            changed |= self._drain_live_locked()
            now_ts = time.time()
            if not self._activity_busy and now_ts - self._activity_ts >= core.ACTIVITY_CACHE_SEC:
                self._request_activity_locked()
            if self._has_live_items_locked():
                if (self._live_updated_ts is None
                        or (not self._live_in_flight and now_ts - self._live_updated_ts >= core.LIVE_REFRESH_SEC)):
                    self._live_refresh_pending = False
                    self._request_live_locked()
                elif self._live_retry_at:
                    retry_due = [
                        src for src in self._active_sources_locked()
                        if src not in self._live_in_flight
                        and (self._live_retry_at.get(src) or 0) > 0
                        and now_ts >= self._live_retry_at[src]
                    ]
                    if retry_due:
                        for src in retry_due:
                            self._live_retry_at.pop(src, None)
                        self._request_live_locked(retry_due)
            self._check_reset_due_locked(datetime.now())
        return changed

    # ------------------------------------------------------------------
    # 额度计算（完整复用 core 规则）
    # ------------------------------------------------------------------
    @staticmethod
    def _pct_text(ratio):
        if not isinstance(ratio, (int, float)):
            return "—"
        return "%d%%" % round(max(0.0, min(1.0, float(ratio))) * 100)

    def _source_error_tip(self, src):
        err = self.live_errors.get(src)
        if err:
            return "获取失败：%s" % err
        if self.live_stale.get(src):
            last_err = self.live_last_errors.get(src)
            return ("数据待更新：%s" % last_err) if last_err else "数据待更新（保留上次结果）"
        return ""

    def _live_parts(self, item, now):
        """返回 (ok, ratio, 右上倒计时/文字, 左下重置文字, 右下剩余量, 颜色)。

        ok=None 表示尚未首次拉取（读取中）；ok="na" 表示接口已返回成功但无该限制窗口（无限制）；
        ok=False 表示请求失败。
        """
        src = item.get("source") or "bigmodel"
        if self.live_errors.get(src):
            return (False, None, "获取失败", "", "", core.RED_TEXT)
        if src not in self.live_data:
            return (None, None, "读取中", "", "", core.TEXT_DIM)
        entry = (self.live_data.get(src) or {}).get(item.get("match"))
        if not entry:
            return ("na", None, "无限制", "", "", core.TEXT_DIM)
        ratio = entry.get("ratio")
        if not isinstance(ratio, (int, float)):
            return (False, None, "获取失败", "", "", core.RED_TEXT)
        ratio = max(0.0, min(1.0, float(ratio)))
        detail = entry.get("detail") or ("剩余 %d%%" % round(ratio * 100))
        col = core.status_text_color(ratio)
        nxt = core.parse_reset(entry.get("next_reset"))
        if nxt is not None:
            sec = (nxt - now).total_seconds()
            return (True, ratio, core.fmt_remaining(sec),
                    "%s 重置" % core.fmt_day(nxt), detail, col)
        return (True, ratio, detail, "滚动窗口", "", col)

    def _is_token_plan_item(self, item):
        if item.get("type") == "live" and (item.get("source") or "") == "bailian":
            return True
        return "token plan" in (item.get("name") or "").lower()

    def _split_items(self):
        ring_groups = {k: [] for k in core.RING_ORDER}
        token_rows, deadline_rows = [], []
        other_cards, other_map = [], {}
        for i, item in enumerate(self.items):
            if item.get("type") == "deadline":
                deadline_rows.append(i)
                continue
            key = core.activity_key_for(item, (item.get("group") or "").strip())
            if key in ring_groups:
                ring_groups[key].append(i)
                continue
            if self._is_token_plan_item(item):
                token_rows.append(i)
                continue
            g = (item.get("group") or "").strip().lower()
            if g and g in other_map:
                other_cards[other_map[g]].append(i)
            else:
                if g:
                    other_map[g] = len(other_cards)
                other_cards.append([i])
        return ring_groups, other_cards, token_rows + deadline_rows

    @staticmethod
    def _is_short_quota_item(item):
        name = item.get("name") or ""
        if "5小时" in name or "5 小时" in name:
            return True
        match = item.get("match") if item.get("type") == "live" else ""
        return match in ("primary", "3/5", "5h")

    def _ring_items(self, indices):
        short = long_ = None
        for i in indices:
            it = self.items[i]
            if self._is_short_quota_item(it):
                if short is None:
                    short = it
            elif long_ is None:
                long_ = it
        return short, long_

    def _ring_is_monthly(self, item):
        if item.get("type") == "live":
            if item.get("match") == "6/1":
                return True
            if "月" in core.live_match_label(item.get("source"), item.get("match")):
                return True
        return "月" in (item.get("name") or "")

    def _ring_slot(self, item, now):
        if item is None:
            return None
        if item.get("type") == "live":
            ok, ratio, right, extra, detail, col = self._live_parts(item, now)
            src = item.get("source") or "bigmodel"
            entry = (self.live_data.get(src) or {}).get(item.get("match"))
            when = core.parse_reset(entry.get("next_reset")) if entry else None
            rem = (when - now).total_seconds() if when is not None else None
            return {"ok": ok, "ratio": ratio, "remaining": rem, "when": when,
                    "right": right, "extra": extra, "detail": detail, "col": col,
                    "stale": bool(self.live_stale.get(src)),
                    "error": self._source_error_tip(src)}
        st = core.item_status(item, now)
        if st is None:
            return {"ok": False, "ratio": None, "remaining": None, "when": None,
                    "right": "待设置", "extra": "", "detail": "", "col": core.RED,
                    "stale": False, "error": "请设置有效的周期 / 锚点时间"}
        return {"ok": True, "ratio": st["ratio"], "remaining": st["remaining"],
                "when": st["next"], "right": core.fmt_remaining(st["remaining"]),
                "extra": st["label"], "detail": "",
                "col": core.status_color(st["ratio"], st["remaining"]),
                "stale": False, "error": ""}

    def _outer_text(self, slot):
        if slot is None:
            return "—"
        if slot["ok"] is None:
            return "读取中"
        if slot["ok"] == "na":
            return "无限制"
        if not slot["ok"]:
            return "获取失败"
        if slot["when"] is not None and slot["remaining"] is not None:
            rem = max(0.0, slot["remaining"])
            if rem >= 3600:
                return "%02d:%02d" % (int(rem // 3600), int((rem % 3600) // 60))
            return "%02d:%02d" % (int(rem // 60), int(rem % 60))
        detail = (slot.get("detail") or "").strip()
        right = (slot.get("right") or "").strip()
        for text in (detail, right):
            if text and "/" in text:
                return text.replace(" ", "")
        ratio = slot.get("ratio")
        if isinstance(ratio, (int, float)) and ratio >= 0.999:
            return "满额"
        if right and right not in ("读取中", "获取失败"):
            return right.replace(" ", "")
        return detail or self._pct_text(ratio)

    def _inner_text(self, slot):
        if slot is None:
            return "—"
        if slot["ok"] is None:
            return "读取中"
        if slot["ok"] == "na":
            return "无限制"
        if not slot["ok"]:
            return "获取失败"
        if slot["when"] is not None and slot["remaining"] is not None:
            rem = max(0.0, slot["remaining"])
            if rem >= 86400:
                return "%d天%02dh" % (int(rem // 86400), int((rem % 86400) // 3600))
            if rem >= 3600:
                return "%dh%02dm" % (int(rem // 3600), int((rem % 3600) // 60))
            return "%02d:%02d" % (int(rem // 60), int(rem % 60))
        detail = (slot.get("detail") or "").strip()
        if detail:
            return detail.replace(" ", "")
        right = (slot.get("right") or "").strip()
        if right and right not in ("读取中", "获取失败"):
            return right.replace(" ", "")
        return self._pct_text(slot.get("ratio"))

    def _tool_outer_ratio(self, key, ring_groups, now):
        indices = ring_groups.get(key) or []
        if not indices:
            return None
        short, long_ = self._ring_items(indices)
        # 优先使用 5h 外环；无 5h 限制或无数据时自动回退周/月额度
        for cand in (short, long_):
            if cand is None:
                continue
            slot = self._ring_slot(cand, now)
            ratio = slot.get("ratio") if slot else None
            if isinstance(ratio, (int, float)):
                return max(0.0, min(1.0, float(ratio)))
        return None

    def _row_parts(self, item, now):
        if item.get("type") == "live":
            ok, ratio, right, extra, detail, col = self._live_parts(item, now)
            if ok is None:
                return (False, None, "读取中", "", core.TEXT_DIM)
            if ok == "na":
                return (False, None, "无限制", "", core.TEXT_DIM)
            if not ok:
                return (False, None, "获取失败", "", core.RED)
            left = " · ".join(p for p in (detail, extra) if p)
            return (True, ratio, right, left, col)
        st = core.item_status(item, now)
        if st is None:
            return (False, None, "待设置", "", core.RED)
        ratio, rem = st["ratio"], st["remaining"]
        col = core.status_text_color(ratio, rem)
        return (True, ratio, core.fmt_remaining(st["remaining"]), st["label"], col)

    @staticmethod
    def _sub_label(item):
        name = (item.get("name") or "未命名").strip()
        g = (item.get("group") or "").strip()
        if g and name.lower().startswith(g.lower()):
            rest = name[len(g):].lstrip(" ·-—")
            if rest:
                name = rest
        if len(name) > 13:
            name = name[:12] + "…"
        return name

    def _bar_info(self, item, now):
        brand = item.get("color") or core.PALETTE[0]
        if item.get("type") == "deadline":
            st = core.item_status(item, now)
            if st is None:
                return {"ok": False, "remaining": None, "when": None, "kind": "deadline",
                        "quota": "", "quota_col": core.TEXT_DIM, "stale": False,
                        "extra": "", "col": brand, "error": "待设置", "error_tip": "请设置有效的到期时间"}
            return {"ok": True, "remaining": st["remaining"], "when": st["next"],
                    "kind": "deadline", "quota": "", "quota_col": core.TEXT_DIM,
                    "stale": False, "extra": "", "col": brand, "error": "", "error_tip": ""}
        if item.get("type") == "live":
            src = item.get("source") or "bigmodel"
            ok, ratio, rtext, extra, detail, _col = self._live_parts(item, now)
            entry = (self.live_data.get(src) or {}).get(item.get("match"))
            when = core.parse_reset(entry.get("next_reset")) if entry else None
            rem = (when - now).total_seconds() if when is not None else None
            stale = bool(self.live_stale.get(src))
            tip = self._source_error_tip(src)
            if ok is None:
                return {"ok": None, "remaining": None, "when": None, "kind": "live",
                        "quota": "读取中", "quota_col": core.TEXT_DIM, "stale": False,
                        "extra": "", "col": brand, "error": "", "error_tip": ""}
            if ok == "na":
                return {"ok": "na", "remaining": None, "when": None, "kind": "live",
                        "quota": "无限制", "quota_col": core.TEXT_DIM, "stale": False,
                        "extra": "无限制", "col": brand, "error": "", "error_tip": ""}
            if not ok:
                return {"ok": False, "remaining": None, "when": None, "kind": "live",
                        "quota": "获取失败", "quota_col": core.RED_TEXT, "stale": False,
                        "extra": "", "col": brand, "error": "", "error_tip": tip}
            quota_txt = detail or (rtext if when is None else "")
            return {"ok": True, "remaining": rem, "when": when, "kind": "live",
                    "quota": quota_txt, "quota_col": core.status_text_color(ratio),
                    "stale": stale, "extra": extra or (rtext if when is None else ""),
                    "col": brand, "error": "", "error_tip": tip}
        st = core.item_status(item, now)
        if st is None:
            return {"ok": False, "remaining": None, "when": None, "kind": "cycle",
                    "quota": "", "quota_col": core.TEXT_DIM, "stale": False,
                    "extra": "", "col": brand, "error": "待设置", "error_tip": "请设置有效的周期 / 锚点时间"}
        return {"ok": True, "remaining": st["remaining"], "when": st["next"],
                "kind": "cycle", "quota": "", "quota_col": core.TEXT_DIM,
                "stale": False, "extra": "", "col": brand, "error": "", "error_tip": ""}

    def _bar_days_text(self, info, is_token=False):
        when = info.get("when")
        kind = info.get("kind")
        if when is not None:
            if kind == "deadline":
                target = when.strftime("%Y-%m-%d")
            else:
                target = when.strftime("%m-%d") + (" 到期" if is_token else " 重置")
        else:
            target = (info.get("extra") or "").strip() or "—"
        rem = info.get("remaining")
        if rem is None:
            return target
        if rem <= 0:
            return ("已到期 · %s" % target) if kind == "deadline" else ("已过期 · %s" % target)
        return "%d天 · %s" % (int(rem // 86400), target)

    def _peek_token_summary(self, now):
        item = None
        for it in self.items:
            if it.get("type") != "deadline" and self._is_token_plan_item(it):
                item = it
                break
        if item is None:
            return "—", core.TEXT_DIM, None, core.BAR_TRACK
        info = self._bar_info(item, now)
        ratio = None
        if info.get("ok") is True:
            if item.get("type") == "live":
                ok, r, _right, _extra, _detail, _col = self._live_parts(item, now)
                if ok and isinstance(r, (int, float)):
                    ratio = max(0.0, min(1.0, float(r)))
            else:
                st = core.item_status(item, now)
                if st is not None:
                    ratio = max(0.0, min(1.0, float(st["ratio"])))
        if ratio is None:
            if info.get("ok") is None:
                return "…", core.TEXT_DIM, None, core.BAR_TRACK
            if info.get("ok") is False:
                return "—", core.RED_TEXT, None, core.RED
            return "—", core.TEXT_DIM, None, core.BAR_TRACK
        return ("%d%%" % round(ratio * 100), core.status_text_color(ratio),
                ratio, getattr(core, "SAFE_BAR", "#3cb8f5"))

    def _peek_deadline_summaries(self, now):
        out = []
        for it in self.items:
            if it.get("type") != "deadline":
                continue
            info = self._bar_info(it, now)
            dot = info.get("col") or it.get("color") or core.PALETTE[0]
            rem = info.get("remaining")
            if info.get("ok") is True and isinstance(rem, (int, float)):
                rem = max(0.0, float(rem))
                days = int(rem // 86400)
                text = "%dd" % days
                text_col = core.days_text_color(rem)
                bar_ratio = 0.0 if rem <= 0 else round(min(1.0, (rem / 86400.0) / 30.0), 3)
                bar_col = core.days_bar_color(rem)
            else:
                text = "—"
                err = info.get("error") or ""
                text_col = (core.RED_TEXT if (info.get("ok") is False and err and err != "待设置")
                            else core.TEXT_DIM)
                bar_ratio = 0.0
                bar_col = core.RED if text_col == core.RED_TEXT else core.BAR_TRACK
            name = (it.get("name") or "未命名").strip()
            ring_ratio = 0.0
            if info.get("ok") is True:
                st = core.item_status(it, now)
                if st is not None:
                    ring_ratio = round(max(0.0, min(1.0, float(st["ratio"]))), 3)
            tip = "%s · %s" % (name, self._bar_days_text(info))
            out.append({"text": text, "text_col": text_col, "dot": dot,
                        "bar_ratio": bar_ratio, "bar_col": bar_col,
                        "name": name, "ring_ratio": ring_ratio, "tip": tip})
        return out

    # ------------------------------------------------------------------
    # 状态快照（供前端渲染）
    # ------------------------------------------------------------------
    @staticmethod
    def _mix_hl(color_hex, t=0.25):
        try:
            r, g, b = core._mix_white(color_hex, t)
            return "#%02x%02x%02x" % (r, g, b)
        except Exception:
            return color_hex

    def snapshot(self, now=None):
        with self._lock:
            now = now or datetime.now()
            rules = core.resolve_activity_rules(self.data.get("activity_rules"))
            states = {}
            activity = {}
            visible_names = []
            for name in core.ACTIVITY_NAMES:
                st = self._activity.get(name, "offline")
                if st not in core.ACTIVITY_STATES:
                    st = "offline"
                states[name] = st
                rec = self._activity_detail.get(name) or {}
                inst = self._installed.get(name) or {"installed": False, "basis": "未检测到安装"}
                effective_installed = bool(inst.get("installed") or st in ("working", "idle"))
                install_basis = rec.get("install_basis") or inst.get("basis") or "未检测到安装"
                if not inst.get("installed") and st in ("working", "idle"):
                    install_basis = "运行中检测"
                vis_mode = (rules.get(name) or {}).get("visibility", "auto")
                visible = core.is_tool_visible(vis_mode, effective_installed, st)
                if visible:
                    visible_names.append(name)
                activity[name] = {
                    "state": st,
                    "detail": rec.get("detail") or ("" if effective_installed else "未检测到本机安装"),
                    "basis": rec.get("basis") or "",
                    "age": rec.get("age"),
                    "installed": effective_installed,
                    "install_basis": install_basis,
                    "visibility": vis_mode,
                    "visible": visible,
                }
            _dsh_peak, dsh_badge, dsh_col, dsh_tip = core.deepseek_peak_state(now)
            glm_peak, glm_tip, glm_col = core.glm_peak_state(now)
            ring_groups, other_cards, bar_indices = self._split_items()

            rings = []
            for key in core.RING_ORDER:
                indices = ring_groups.get(key) or []
                if not indices:
                    continue
                short, long_ = self._ring_items(indices)
                short_slot = self._ring_slot(short, now) if short is not None else None
                long_slot = self._ring_slot(long_, now) if long_ is not None else None
                outer_ratio = short_slot["ratio"] if short_slot else None
                inner_ratio = long_slot["ratio"] if long_slot else None
                outer_col = (core.status_color(outer_ratio) if outer_ratio is not None
                             else core.TEXT_DIM)
                inner_col = (core.status_color(inner_ratio) if inner_ratio is not None
                             else core.TEXT_DIM)
                outer_txt = (core.status_text_color(outer_ratio) if outer_ratio is not None
                             else core.TEXT_DIM)
                inner_txt = (core.status_text_color(inner_ratio) if inner_ratio is not None
                             else core.TEXT_DIM)
                first = self.items[indices[0]]
                dot = first.get("color") or core.PALETTE[indices[0] % len(core.PALETTE)]
                ilabel = ("月" if (long_ is not None and self._ring_is_monthly(long_))
                          else "周")
                working = False
                for i in indices:
                    it = self.items[i]
                    act_key = core.activity_key_for(it, (it.get("group") or "").strip())
                    if act_key and states.get(act_key) == "working":
                        working = True
                        break
                card_err = (short_slot.get("error") if short_slot else "") or \
                           (long_slot.get("error") if long_slot else "")
                card_src = None
                for i in indices:
                    it = self.items[i]
                    if it.get("type") == "live" and it.get("source"):
                        card_src = it.get("source")
                        break
                src_meta = (core.summarize_source_windows(self.live_data.get(card_src))
                            if card_src else {"has_5h_limit": None, "windows": [], "window_labels": []})
                outer_avail = (short_slot is not None and short_slot["ok"] != "na")
                inner_avail = (long_slot is not None and long_slot["ok"] != "na")
                single_ring = (not outer_avail and inner_avail and long_slot["ok"] is True)
                rings.append({
                    "key": key,
                    "state": states.get(key, "offline"),
                    "working": working,
                    "show_activity": key in visible_names,
                    "activity_detail": (activity.get(key) or {}).get("detail") or "",
                    "indices": list(indices),
                    "first_index": indices[0],
                    "dot": dot,
                    "error": card_err,
                    "has_5h_limit": src_meta["has_5h_limit"],
                    "detected_windows": src_meta["windows"],
                    "single_ring": single_ring,
                    "outer": {
                        "available": outer_avail,
                        "ratio": outer_ratio,
                        "pct": self._pct_text(outer_ratio),
                        "pct_col": outer_txt,
                        "arc_col": outer_col,
                        "hl_col": self._mix_hl(outer_col, 0.25),
                        "num": self._outer_text(short_slot),
                        "label": "5h",
                        "text_col": outer_txt,
                        "error": short_slot.get("error") if short_slot else "",
                    },
                    "inner": {
                        "available": inner_avail,
                        "ratio": inner_ratio,
                        "pct": self._pct_text(inner_ratio),
                        "pct_col": core.dim_brightness(inner_txt, 0.88),
                        "arc_col": inner_col,
                        "hl_col": self._mix_hl(inner_col, 0.25),
                        "num": self._inner_text(long_slot),
                        "label": ilabel,
                        "text_col": inner_txt,
                        "error": long_slot.get("error") if long_slot else "",
                    },
                    "badge": ({"text": ("高峰" if glm_peak else "5折"),
                               "col": glm_col, "tip": glm_tip,
                               "peak": bool(glm_peak)} if key == "ZCode" else None),
                })

            others = []
            for indices in other_cards:
                if len(indices) == 1:
                    idx = indices[0]
                    item = self.items[idx]
                    dot = item.get("color") or core.PALETTE[idx % len(core.PALETTE)]
                    name = item.get("name") or "未命名"
                    if len(name) > 14:
                        name = name[:13] + "…"
                    if item.get("type") == "live":
                        ok, ratio, right, extra, detail, col = self._live_parts(item, now)
                        src = item.get("source") or "bigmodel"
                        stale = bool(ok) and bool(self.live_stale.get(src))
                        err_tip = self._source_error_tip(src)
                        bottom = detail
                        if stale:
                            bottom = (bottom + " · 待更新") if bottom else "待更新"
                        if ok is None:
                            right, col = "读取中", core.TEXT_DIM
                        elif ok == "na":
                            right, col, bottom = "无限制", core.TEXT_DIM, ""
                        elif not ok:
                            right, col, bottom = "获取失败", core.RED_TEXT, ""
                        others.append({
                            "kind": "single", "index": idx, "name": name, "dot": dot,
                            "ok": ok, "ratio": ratio, "right": right,
                            "bottom_left": extra, "bottom_right": bottom,
                            "col": col, "stale": stale, "error": err_tip,
                            "bottom_right_col": core.YELLOW if stale else core.TEXT_DIM,
                        })
                    else:
                        st = core.item_status(item, now)
                        if st is None:
                            others.append({
                                "kind": "single", "index": idx, "name": name, "dot": dot,
                                "ok": False, "ratio": None, "right": "待设置",
                                "bottom_left": "点击卡片设置周期 / 到期时间",
                                "bottom_right": "", "col": core.RED, "stale": False,
                                "error": "请设置有效的周期 / 到期时间",
                                "bottom_right_col": core.TEXT_DIM,
                            })
                        else:
                            ratio = st["ratio"]
                            col = core.status_text_color(ratio, st["remaining"])
                            others.append({
                                "kind": "single", "index": idx, "name": name, "dot": dot,
                                "ok": True, "ratio": ratio,
                                "right": core.fmt_remaining(st["remaining"]),
                                "bottom_left": st["label"],
                                "bottom_right": "剩余 %d%%" % round(ratio * 100),
                                "col": col, "stale": False, "error": "",
                                "bottom_right_col": core.TEXT_DIM,
                            })
                else:
                    first = self.items[indices[0]]
                    dot = first.get("color") or core.PALETTE[indices[0] % len(core.PALETTE)]
                    rows = []
                    for idx in indices:
                        item = self.items[idx]
                        ok, ratio, right, extra, col = self._row_parts(item, now)
                        src = item.get("source") or "bigmodel"
                        stale = bool(item.get("type") == "live" and ok
                                     and self.live_stale.get(src))
                        err_tip = self._source_error_tip(src) if item.get("type") == "live" else ""
                        rows.append({
                            "index": idx, "label": self._sub_label(item),
                            "ok": ok, "ratio": ratio, "right": right,
                            "extra": extra, "col": col, "stale": stale, "error": err_tip,
                        })
                    others.append({
                        "kind": "group",
                        "name": (first.get("group") or "").strip() or "编组",
                        "dot": dot, "indices": list(indices), "rows": rows,
                    })

            bars = []
            for idx in bar_indices:
                item = self.items[idx]
                info = self._bar_info(item, now)
                rows = core.bar_rows_for(info.get("remaining"))
                bar_h, bar_gap = core.bar_row_metrics(len(rows))
                dot = info.get("col") or core.PALETTE[idx % len(core.PALETTE)]
                name = item.get("name") or "未命名"
                if len(name) > 14:
                    name = name[:13] + "…"
                is_token = self._is_token_plan_item(item)
                days_col = core.days_text_color(info.get("remaining"))
                right_txt = self._bar_days_text(info, is_token=is_token)
                if info.get("ok") is None:
                    right_txt, days_col = "—", core.TEXT_DIM
                elif info.get("ok") == "na":
                    right_txt, days_col = "无限制", core.TEXT_DIM
                elif info.get("ok") is False and info.get("error"):
                    right_txt, days_col = info["error"], core.RED_TEXT
                suffix = ""
                if right_txt.endswith(" 重置"):
                    right_txt = right_txt[:-3]
                    suffix = "重置"
                elif right_txt.endswith(" 到期"):
                    right_txt = right_txt[:-3]
                    suffix = "到期"
                bar_col = core.days_bar_color(info.get("remaining"))
                if info.get("ok") is None:
                    bar_col = core.TEXT_DIM
                elif info.get("ok") is False:
                    bar_col = core.RED
                kind = info.get("kind") or ""
                ok_val = info.get("ok")
                when = info.get("when")
                rem_val = info.get("remaining")
                live_ratio = None
                st_bar = None
                if item.get("type") == "live":
                    lp_ok, lp_ratio, _lp_r, _lp_e, _lp_d, _lp_c = self._live_parts(item, now)
                    if lp_ok is True and isinstance(lp_ratio, (int, float)):
                        live_ratio = max(0.0, min(1.0, float(lp_ratio)))
                else:
                    st_bar = core.item_status(item, now)
                    if st_bar is not None and rem_val is None:
                        rem_val = st_bar["remaining"]
                ring_foot_top_k = ""
                ring_foot_top_v = ""
                ring_foot_top_col = ""
                if kind == "live":
                    ring_ratio = (round(live_ratio, 4)
                                  if isinstance(live_ratio, (int, float)) else None)
                    ring_col = (core.status_color(live_ratio)
                                if (ok_val is True and live_ratio is not None)
                                else (core.RED if ok_val is False else core.TEXT_DIM))
                    ring_center = self._pct_text(live_ratio) if ok_val is True else "—"
                    ring_center_col = info.get("quota_col") or core.TEXT_DIM
                    if ok_val is None:
                        ring_sub = "读取中"
                    elif ok_val == "na":
                        ring_sub = "无限制"
                    elif ok_val is False:
                        ring_sub = "获取失败"
                    elif info.get("stale"):
                        ring_sub = "待更新"
                    else:
                        mk = str(item.get("match") or "").lower()
                        if mk in ("month", "6/1"):
                            ring_sub = "月额度"
                        elif mk in ("week", "weekly", "secondary"):
                            ring_sub = "周额度"
                        elif mk in ("5h", "primary", "3/5"):
                            ring_sub = "5h额度"
                        else:
                            ring_sub = "余量"
                    if when is not None:
                        if is_token:
                            ring_foot_k = "到期"
                            ring_foot_v = when.strftime("%Y-%m-%d")
                            ring_foot_top_k = "剩余"
                            ring_foot_top_col = days_col
                            if rem_val is not None and rem_val <= 0:
                                ring_foot_top_v = "已到期"
                            elif rem_val is not None and rem_val >= 86400:
                                ring_foot_top_v = "%d天" % int(rem_val // 86400)
                            elif rem_val is not None and rem_val >= 3600:
                                ring_foot_top_v = "%dh" % int(rem_val // 3600)
                            elif rem_val is not None:
                                ring_foot_top_v = "%dm" % max(1, int(rem_val // 60))
                            else:
                                ring_foot_top_v = ""
                        else:
                            ring_foot_k = "重置"
                            ring_foot_v = (("%d天 · %s" % (int(rem_val // 86400), when.strftime("%m-%d")))
                                           if (rem_val is not None and rem_val >= 86400)
                                           else when.strftime("%m-%d %H:%M"))
                    else:
                        ring_foot_k = "窗口"
                        ring_foot_v = info.get("extra") or "滚动"
                else:
                    ring_ratio = (round(max(0.0, min(1.0, float(st_bar["ratio"]))), 4)
                                  if st_bar is not None else None)
                    ring_col = bar_col
                    if ok_val is True and rem_val is not None:
                        if rem_val <= 0:
                            ring_center = "到期"
                        elif rem_val >= 86400:
                            ring_center = "%d天" % int(rem_val // 86400)
                        elif rem_val >= 3600:
                            ring_center = "%dh" % int(rem_val // 3600)
                        else:
                            ring_center = "%dm" % max(1, int(rem_val // 60))
                    elif ok_val is False:
                        ring_center = "待设"
                    else:
                        ring_center = "—"
                    ring_center_col = days_col
                    if kind == "deadline":
                        if ok_val is True and rem_val is not None and rem_val <= 0:
                            ring_sub = "已到期"
                        elif ok_val is True:
                            ring_sub = "剩余"
                        else:
                            ring_sub = "待设置"
                        ring_foot_k = "到期"
                        ring_foot_v = when.strftime("%Y-%m-%d") if when is not None else "待设置"
                    else:
                        ring_sub = "剩余" if ok_val is True else "待设置"
                        ring_foot_k = "到期" if is_token else "重置"
                        if when is not None:
                            ring_foot_v = when.strftime("%Y-%m-%d" if is_token else "%m-%d")
                        else:
                            ring_foot_v = "待设置"
                bars.append({
                    "index": idx, "name": name, "dot": dot,
                    "kind": kind,
                    "ok": ok_val,
                    "is_token": is_token,
                    "quota": info.get("quota") or "",
                    "quota_col": info.get("quota_col") or core.TEXT_DIM,
                    "stale": bool(info.get("stale")),
                    "error": info.get("error_tip") or "",
                    "days_main": right_txt, "days_suffix": suffix,
                    "days_col": days_col,
                    "rows": [round(max(0.0, min(1.0, float(r))), 4) for r in rows],
                    "bar_h": int(bar_h), "bar_gap": int(bar_gap),
                    "bar_col": bar_col,
                    "ring_ratio": ring_ratio,
                    "ring_col": ring_col,
                    "ring_center": ring_center,
                    "ring_center_col": ring_center_col,
                    "ring_sub": ring_sub,
                    "ring_foot_k": ring_foot_k,
                    "ring_foot_v": ring_foot_v,
                    "ring_foot_top_k": ring_foot_top_k,
                    "ring_foot_top_v": ring_foot_top_v,
                    "ring_foot_top_col": ring_foot_top_col,
                })

            ring_by_key = {r["key"]: r for r in rings}
            peek_rings = {}
            for key in core.RING_ORDER:
                ratio = self._tool_outer_ratio(key, ring_groups, now)
                col = core.status_color(ratio) if ratio is not None else None
                r_obj = ring_by_key.get(key)
                r_err = bool(r_obj and r_obj.get("error") and ratio is None)
                r_err_tip = (r_obj.get("error") or "") if r_obj else ""
                peek_rings[key] = {
                    "ratio": round(ratio, 3) if ratio is not None else None,
                    "col": col or core.RING_TRACK,
                    "hl_col": self._mix_hl(col, 0.25) if col else core.RING_TRACK,
                    "working": states.get(key) == "working",
                    "error": r_err,
                    "error_tip": r_err_tip,
                }
            token_txt, token_col, token_ratio, token_bar_col = self._peek_token_summary(now)
            tok_bar = next((b for b in bars if b.get("is_token")), None)
            tok_err = bool(tok_bar and tok_bar.get("ok") is False)
            tok_err_tip = (tok_bar.get("error") or "") if tok_bar else ""
            deadlines = self._peek_deadline_summaries(now)

            sources_meta = {}
            for src in self._active_sources_locked():
                meta = core.summarize_source_windows(self.live_data.get(src))
                sources_meta[src] = {
                    "ok": bool(src in self.live_data and not self.live_errors.get(src)),
                    "has_5h_limit": meta["has_5h_limit"],
                    "windows": meta["windows"],
                    "window_labels": meta["window_labels"],
                }

            return {
                "ok": True,
                "now": now.isoformat(timespec="seconds"),
                "activity": {
                    "names": list(core.ACTIVITY_NAMES),
                    "visible": visible_names,
                    "states": states,
                    "detail": activity,
                    "dsh": {"badge": dsh_badge, "col": dsh_col, "tip": dsh_tip},
                    "zcode": {"badge": "高峰" if glm_peak else "5折",
                              "col": glm_col, "tip": glm_tip, "peak": bool(glm_peak)},
                },
                "rings": rings,
                "others": others,
                "bars": bars,
                "peek": {
                    "visible": visible_names,
                    "states": states,
                    "rings": peek_rings,
                    "dsh_badge": dsh_badge,
                    "dsh_col": dsh_col,
                    "dsh_tip": dsh_tip,
                    "zcode_badge": "高峰" if glm_peak else "5折",
                    "zcode_peak": bool(glm_peak),
                    "zcode_col": glm_col,
                    "zcode_tip": glm_tip,
                    "token": {"txt": token_txt, "col": token_col,
                              "ratio": token_ratio, "bar_col": token_bar_col,
                              "error": tok_err, "error_tip": tok_err_tip,
                              "ring_col": (core.status_color(token_ratio)
                                           if token_ratio is not None
                                           else (core.RED if token_col == core.RED_TEXT
                                                 else core.RING_TRACK))},
                    "deadlines": deadlines,
                },
                "live": {
                    "busy": bool(self._live_in_flight),
                    "updated": self.live_updated.isoformat(timespec="seconds")
                    if self.live_updated else None,
                    "errors": {k: v for k, v in self.live_errors.items() if v},
                    "last_errors": {k: v for k, v in self.live_last_errors.items() if v},
                    "stale": [k for k, v in self.live_stale.items() if v],
                    "sources_meta": sources_meta,
                },
            }

    # ------------------------------------------------------------------
    # 设置读写 / 持久化（原子写入）
    # ------------------------------------------------------------------
    def topmost_effective(self):
        return True if self.dock_edge in core.DOCK_EDGES else bool(self.user_topmost)

    def get_settings(self):
        with self._lock:
            return {
                "appearance": {
                    "material": self.material_mode,
                    "glass_opacity": int(self.glass_opacity),
                },
                "dock": {
                    "edge": self.dock_edge,
                    "auto_snap": bool(self.dock_auto_snap),
                    "mode": self.dock_display_mode,
                    "topmost": bool(self.user_topmost),
                },
                "window": {
                    "hide_taskbar": bool(self.hide_taskbar),
                    "autostart": bool(core.get_autostart_enabled()),
                },
                "activity_rules": self.activity_rules(),
                "items": copy.deepcopy(self.items),
                "sources": [
                    {"key": src, "label": info.get("label") or src,
                     "matches": [{"key": mk, "label": ml}
                                 for mk, ml in (info.get("matches") or [])]}
                    for src, info in core.LIVE_SOURCES.items()
                ],
                "palette": list(core.PALETTE),
                "units": list(core.UNITS),
                "activity_names": list(core.ACTIVITY_NAMES),
                "materials": list(core.MATERIAL_MODES),
            }

    def preview_appearance(self, material=None, glass_opacity=None):
        """实时预览外观（不落盘）：返回 (changed, material, opacity)。"""
        changed = False
        with self._lock:
            if material in core.MATERIAL_MODES and material != self.material_mode:
                self.material_mode = material
                changed = True
            if glass_opacity is not None:
                op = _clamp_int(glass_opacity, core.GLASS_OPACITY_MIN,
                                core.GLASS_OPACITY_MAX, self.glass_opacity)
                if op != self.glass_opacity:
                    self.glass_opacity = op
                    changed = True
            return changed, self.material_mode, int(self.glass_opacity)

    def update_settings(self, payload):
        """应用设置弹窗保存：appearance / dock / window / activity_rules / items。"""
        if not isinstance(payload, dict):
            return
        with self._lock:
            app = payload.get("appearance")
            if isinstance(app, dict):
                mat = app.get("material")
                if mat in core.MATERIAL_MODES:
                    self.material_mode = mat
                if "glass_opacity" in app:
                    self.glass_opacity = _clamp_int(
                        app.get("glass_opacity"), core.GLASS_OPACITY_MIN,
                        core.GLASS_OPACITY_MAX, self.glass_opacity)
            dock = payload.get("dock")
            if isinstance(dock, dict):
                edge = dock.get("edge")
                if edge == "none" or edge in core.DOCK_EDGES:
                    self.dock_edge = edge
                if "auto_snap" in dock:
                    self.dock_auto_snap = bool(dock.get("auto_snap"))
                mode = dock.get("mode")
                if mode in core.DOCK_DISPLAY_MODES:
                    self.dock_display_mode = mode
                if "topmost" in dock:
                    self.user_topmost = bool(dock.get("topmost"))
            win_cfg = payload.get("window")
            if isinstance(win_cfg, dict):
                if "hide_taskbar" in win_cfg:
                    self.hide_taskbar = bool(win_cfg.get("hide_taskbar"))
                if "autostart" in win_cfg:
                    try:
                        core.set_autostart_enabled(bool(win_cfg.get("autostart")))
                    except Exception:
                        pass
            rules = payload.get("activity_rules")
            if isinstance(rules, dict):
                out = {}
                for name in core.ACTIVITY_NAMES:
                    src = rules.get(name)
                    src = src if isinstance(src, dict) else {}
                    vis = str(src.get("visibility", "auto") or "auto").strip().lower()
                    if vis not in core.ACTIVITY_VISIBILITY_MODES:
                        vis = "auto"
                    out[name] = {
                        "process_names": str(src.get("process_names", "") or "").strip(),
                        "window_keywords": str(src.get("window_keywords", "") or "").strip(),
                        "visibility": vis,
                    }
                self.data["activity_rules"] = out
                self._activity_ts = 0.0
            items = payload.get("items")
            if isinstance(items, list):
                cleaned = []
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    try:
                        cleaned.append(core.clean_item(copy.deepcopy(it)))
                    except Exception:
                        continue
                self.items = cleaned
                if self._live_in_flight:
                    self._live_refresh_pending = True
                else:
                    self._live_updated_ts = None
            self.persist_locked()

    def persist(self):
        with self._lock:
            self.persist_locked()

    def persist_locked(self):
        self.data["items"] = self.items
        win = self.data.get("window")
        win = win if isinstance(win, dict) else {}
        self.data["window"] = win
        if self.card_x is not None:
            win["x"] = int(self.card_x)
        if self.card_y is not None:
            win["y"] = int(self.card_y)
        win["width"] = int(self.win_w)
        win["height"] = int(self.win_h)
        win["collapsed"] = bool(self.collapsed)
        win["hide_taskbar"] = bool(self.hide_taskbar)
        win["topmost"] = bool(self.topmost_effective())
        win["dock_edge"] = self.dock_edge if self.dock_edge in core.DOCK_EDGES else "none"
        win["dock_offset"] = int(self.dock_offset)
        win["dock_auto_snap"] = bool(self.dock_auto_snap)
        win["dock_mode"] = self.dock_display_mode
        if self.dock_edge in core.DOCK_EDGES:
            win["dock_prev_topmost"] = bool(self.user_topmost)
        else:
            win.pop("dock_prev_topmost", None)
        win.pop("view", None)
        self.data["appearance"] = {
            "material": self.material_mode,
            "glass_opacity": int(self.glass_opacity),
            "v": core.GLASS_APPEARANCE_VERSION,
        }
        try:
            core.atomic_write_json(self.data_path, self.data)
        except OSError:
            pass
