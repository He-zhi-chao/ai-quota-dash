# -*- coding: utf-8 -*-
"""仪表盘 v2.0 黑曜石液态玻璃版 — 程序入口（无 tkinter / Pillow 依赖）。

架构：
  · core 包：配置 / 时间规则 / 并发抓取 / 活跃探测 / Win32 原生能力
  · backend.py：线程安全状态机与并发额度拉取
  · pywebview（Windows 原生 WebView2，frameless + transparent）
  · ui/index.html：单文件增量渲染 HTML/CSS/JS 前端

本版升级要点：
  · 统一高 DPI 换算体系（逻辑 dip 与显示器物理像素精确隔离）
  · WinForms UI 线程安全封送（无跨线程 SetWindowPos / 合并拖拽/缩放帧）
  · 原生系统托盘 NotifyIcon + 任务栏显隐（GWL_EXSTYLE，不触发 RecreateHandle）
  · 单实例互斥锁（CreateMutexW）+ 开机自启（HKCU Run）+ 日志自动轮转
  · 精简秒级推送（移除冗余 settings，缩放期不刷全量 JS）
"""

import json
import os
import sys
import threading
import time
from datetime import datetime

# 必须在导入 webview / 创建 WebView2 前设置，消除 Chromium 初始白色缓冲
os.environ.setdefault("WEBVIEW2_DEFAULT_BACKGROUND_COLOR", "00000000")

import webview

import backend as backend_mod
import core

APP_TITLE = core.APP_TITLE
HEADER_H = core.HEADER_H
WIN_MIN_W, WIN_MAX_W = core.WIN_MIN_W, core.WIN_MAX_W
WIN_MIN_H, WIN_MAX_H = core.WIN_MIN_H, core.WIN_MAX_H

DOCK_EDGES = core.DOCK_EDGES
DOCK_MODE_ISLAND = core.DOCK_MODE_ISLAND
DOCK_MODE_PROBE = core.DOCK_MODE_PROBE

PEEK_TOP_H = core.PEEK_TOP_H
PEEK_TOP_DEFAULT_W = core.PEEK_TOP_MAX_W
PEEK_SIDE_W = core.PEEK_SIDE_W
PEEK_SIDE_DEFAULT_H = core.PEEK_SIDE_DEFAULT_H
PEEK_PROBE_THICK = core.PEEK_PROBE_THICK
PEEK_RADIUS = core.PEEK_RADIUS

DOCK_SNAP_DIST = core.DOCK_SNAP_DIST
DOCK_UNDOCK_DIST = core.DOCK_UNDOCK_DIST
DOCK_EXPAND_DELAY_MS = core.DOCK_EXPAND_DELAY_MS
DOCK_PROBE_WAKE_MS = core.DOCK_PROBE_WAKE_MS
DOCK_PEEK_EXPAND_MS = core.DOCK_PEEK_EXPAND_MS
DOCK_COLLAPSE_DELAY_MS = core.DOCK_COLLAPSE_DELAY_MS
DOCK_POLL_MS = 40
LOG_MAX_BYTES = 512 * 1024

UI_FILE = os.path.join(core.RESOURCE_DIR, "ui", "index.html")
ICON_FILE = core.ICON_FILE


# ---------------- JS API 桥接 ----------------
class JsApi:
    """暴露给前端 window.pywebview.api.* 的桥接方法（在独立线程调用）。"""

    def __init__(self, app):
        self._app = app

    def ready(self):
        return self._app.api_ready()

    def get_state(self):
        return self._app.state_payload(include_settings=False)

    def get_settings(self):
        return self._app.backend.get_settings()

    def refresh_live(self):
        return self._app.refresh_live_now()

    def begin_drag(self):
        self._app.begin_drag()
        return True

    def begin_resize(self, zone):
        return bool(self._app.begin_resize(str(zone)))

    def reset_height(self):
        self._app.reset_height()
        return True

    def reset_position(self):
        return self._app.reset_position()

    def toggle_collapse(self):
        self._app.toggle_collapse()
        return True

    def toggle_topmost(self):
        return self._app.toggle_topmost()

    def quit_app(self):
        self._app.request_close()
        return True

    def preview_appearance(self, material, opacity):
        return self._app.preview_appearance(material, opacity)

    def save_settings(self, payload):
        return self._app.save_settings(payload)

    def set_modal_open(self, opened):
        self._app.set_modal_open(bool(opened))
        return True

    def report_dock_size(self, w, h):
        self._app.report_dock_size(w, h)
        return True

    def expand_dock(self):
        self._app.expand_to_card()
        return True

    def collapse_dock(self):
        self._app.collapse_to_resting()
        return True

    def log_error(self, msg):
        self._app.log_client_error(str(msg))
        return True


class LiquidGlassApp:
    def __init__(self, data_file=None, ui_file=None):
        self.backend = backend_mod.QuotaBackend(data_file)
        self.ui_file = ui_file or UI_FILE
        self._lock = threading.RLock()
        self.closing = False
        self.form = None
        self.hwnd = None
        self.wv_hwnd = None
        self._dwm_inited_hwnd = None
        self.window = None
        self._page_ready = False
        self._dirty = True
        self._ticker_started = False
        self._acrylic_ok = False
        self._is_topmost = None
        self._rect = None  # 当前物理像素矩形 (x, y, w, h)
        self._modal_override_h = None
        self._startup_refreshed = False

        # 托盘组件引用（避免 GC）
        self._tray_icon = None
        self._tray_menu = None
        self._tray_items = {}

        # 合并待应用的实时矩形（防止 BeginInvoke 队列堆积）
        self._live_rect_lock = threading.Lock()
        self._pending_live_rect = None
        self._live_rect_scheduled = False

        # 交互状态
        self.dragging = False
        self.resizing = None
        self.modal_open = False
        self.magnet_edge = None

        # 吸附 / 形态状态（_peek_size_dip 始终存储逻辑像素 dip）
        edge = self.backend.dock_edge
        self._is_docked = edge in DOCK_EDGES
        if self._is_docked:
            base = "probe" if self.backend.dock_display_mode == DOCK_MODE_PROBE else "peek"
            self.stage = base
            self._peek_size_dip = ((PEEK_TOP_DEFAULT_W, PEEK_TOP_H) if edge == "top"
                                   else (PEEK_SIDE_W, PEEK_SIDE_DEFAULT_H))
        else:
            self.stage = "card"
            self._peek_size_dip = (PEEK_TOP_DEFAULT_W, PEEK_TOP_H)

        # 悬停计时状态
        self._expand_since = None
        self._collapse_since = None
        self._wake_since = None
        self._hover_lock = threading.Lock()

        self._log_path = os.path.join(core.APP_DIR, "debug.log")
        self._clamp_initial_card()
        self._create_window()

    # ------------------------------------------------------------------
    # 日志（带 512KB 自动轮转）
    # ------------------------------------------------------------------
    def _log(self, msg):
        try:
            if os.path.isfile(self._log_path) and os.path.getsize(self._log_path) > LOG_MAX_BYTES:
                bak = self._log_path + ".1"
                try:
                    os.replace(self._log_path, bak)
                except OSError:
                    pass
            with open(self._log_path, "a", encoding="utf-8") as f:
                f.write("[%s] %s\n" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg))
        except Exception:
            pass

    def _log_exc(self, where):
        try:
            import traceback
            self._log("%s: %s" % (where, traceback.format_exc()))
        except Exception:
            pass

    def log_client_error(self, msg):
        self._log("JS: %s" % msg)

    # ------------------------------------------------------------------
    # UI 线程安全封送（严禁在持有 self._lock 时调用！）
    # ------------------------------------------------------------------
    def _run_on_ui(self, fn, sync=False, allow_closing=False):
        form = self.form
        if (not allow_closing and self.closing) or form is None:
            return False

        def _safe():
            try:
                fn()
            except Exception:
                self._log_exc("ui_dispatch")

        try:
            if form.IsDisposed or not form.IsHandleCreated:
                return False
            if not form.InvokeRequired:
                _safe()
                return True
            from System import Action
            if sync:
                form.Invoke(Action(_safe))
            else:
                form.BeginInvoke(Action(_safe))
            return True
        except Exception:
            return False

    def _eval_js_async(self, js):
        """在后台线程执行 evaluate_js，杜绝 WinForms UI 线程同步等待导致的死锁。"""
        if not self._page_ready or self.window is None or self.closing:
            return

        def _run():
            try:
                if self._page_ready and self.window is not None and not self.closing:
                    self.window.evaluate_js(js)
            except Exception:
                pass

        threading.Thread(target=_run, daemon=True, name="qt-eval-js").start()

    # ------------------------------------------------------------------
    # 高 DPI 换算 & 物理像素几何
    # ------------------------------------------------------------------
    def _dpi_scale(self, pt=None):
        if pt is not None:
            s = core.dpi_scale_for_point(pt[0], pt[1])
            if s >= 0.5:
                return float(s)
        if self.hwnd:
            s = core.dpi_scale_for_hwnd(self.hwnd)
            if s >= 0.5:
                return float(s)
        if self.backend.card_x is not None and self.backend.card_y is not None:
            return float(core.dpi_scale_for_point(self.backend.card_x, self.backend.card_y))
        return 1.0

    def _card_size_dip(self):
        if self.backend.collapsed:
            h = HEADER_H
        elif self.modal_open and self._modal_override_h is not None:
            h = max(int(self.backend.win_h), int(self._modal_override_h))
        else:
            h = int(self.backend.win_h)
        return (int(self.backend.win_w), int(h))

    def _card_size_phys(self, scale=None):
        s = self._dpi_scale() if scale is None else float(scale)
        cw_d, ch_d = self._card_size_dip()
        return max(1, int(round(cw_d * s))), max(1, int(round(ch_d * s)))

    def _peek_size_phys(self, scale=None):
        s = self._dpi_scale() if scale is None else float(scale)
        pw_d, ph_d = self._peek_size_dip
        return max(1, int(round(pw_d * s))), max(1, int(round(ph_d * s)))

    def _clamp_card_pos(self, x, y, scale=None):
        s = self._dpi_scale((x, y)) if scale is None else float(scale)
        w, h = self._card_size_phys(s)
        vx, vy, vw, vh = core.virtual_screen_bounds(None)
        x, y = int(round(x)), int(round(y))
        if not (vx - w + 60 <= x <= vx + vw - 60 and vy <= y <= vy + vh - 40):
            x = vx + vw - w - int(round(48 * s))
            y = vy + int(round(72 * s))
        x = max(vx, min(x, max(vx, vx + vw - w)))
        y = max(vy, min(y, max(vy, vy + vh - h)))
        return int(x), int(y)

    def _clamp_initial_card(self):
        vx, vy, vw, vh = core.virtual_screen_bounds(None)
        if self.backend.card_x is None or self.backend.card_y is None:
            s0 = core.dpi_scale_for_point(vx + vw - 80, vy + 80)
            w, _h = self._card_size_phys(s0)
            x = vx + vw - w - int(round(48 * s0))
            y = vy + int(round(72 * s0))
        else:
            x, y = self.backend.card_x, self.backend.card_y
            s0 = core.dpi_scale_for_point(x, y)
        self.backend.card_x, self.backend.card_y = self._clamp_card_pos(x, y, s0)

    def _monitor_for_card(self):
        s = self._dpi_scale((self.backend.card_x, self.backend.card_y))
        w, h = self._card_size_phys(s)
        return core.monitor_rects_at(self.backend.card_x + w / 2.0,
                                     self.backend.card_y + h / 2.0, None)

    def _monitor_scale(self, mon):
        l, t, r, b = mon["work"]
        return core.dpi_scale_for_point((l + r) / 2.0, (t + b) / 2.0)

    def _normalize_offset(self, offset=None, mon=None):
        edge = self.backend.dock_edge
        if edge not in DOCK_EDGES:
            return 0
        if offset is None:
            offset = self.backend.dock_offset
        if mon is None:
            mon = self._monitor_for_card()
        s = self._monitor_scale(mon)
        l, t, r, b = mon["work"]
        cw, ch = self._card_size_phys(s)
        if edge == "top":
            max_off = max(0, (r - l) - cw)
        else:
            max_off = max(0, (b - t) - ch)
        return max(0, min(int(round(offset)), max_off))

    def _docked_card_rect(self):
        edge = self.backend.dock_edge
        mon = self._monitor_for_card()
        s = self._monitor_scale(mon)
        l, t, r, b = mon["work"]
        cw, ch = self._card_size_phys(s)
        off = self._normalize_offset(self.backend.dock_offset, mon)
        if edge == "top":
            x, y = l + off, t
        elif edge == "left":
            x, y = l, t + off
        else:
            x, y = r - cw, t + off
        x = max(l, min(x, max(l, r - cw)))
        y = max(t, min(y, max(t, b - ch)))
        return int(x), int(y), int(cw), int(ch)

    def _peek_rect(self, mon=None):
        edge = self.backend.dock_edge
        if edge not in DOCK_EDGES:
            return self._docked_card_rect()
        if mon is None:
            mon = self._monitor_for_card()
        s = self._monitor_scale(mon)
        l, t, r, b = mon["work"]
        pw, ph = self._peek_size_phys(s)
        cw, ch = self._card_size_phys(s)
        off = self._normalize_offset(self.backend.dock_offset, mon)
        if edge == "top":
            x = (l + off + cw / 2.0) - pw / 2.0
            x = min(max(x, l), max(l, r - pw))
            y = t
        elif edge == "left":
            y = (t + off + ch / 2.0) - ph / 2.0
            y = min(max(y, t), max(t, b - ph))
            x = l
        else:
            y = (t + off + ch / 2.0) - ph / 2.0
            y = min(max(y, t), max(t, b - ph))
            x = r - pw
        return int(round(x)), int(round(y)), int(pw), int(ph)

    def _probe_rect(self, mon=None):
        edge = self.backend.dock_edge
        if mon is None:
            mon = self._monitor_for_card()
        s = self._monitor_scale(mon)
        px, py, pw, ph = self._peek_rect(mon)
        thick = max(6, int(round(PEEK_PROBE_THICK * s)))
        if edge == "top":
            return px, py, int(pw), thick
        if edge == "left":
            return px, py, thick, int(ph)
        return px + int(pw) - thick, py, thick, int(ph)

    def _stage_rect(self):
        if self.backend.dock_edge not in DOCK_EDGES:
            s = self._dpi_scale((self.backend.card_x, self.backend.card_y))
            cw, ch = self._card_size_phys(s)
            return int(self.backend.card_x), int(self.backend.card_y), int(cw), int(ch)
        if self.stage == "card":
            return self._docked_card_rect()
        if self.stage == "probe":
            return self._probe_rect()
        return self._peek_rect()

    def _want_topmost(self):
        return True if self.backend.dock_edge in DOCK_EDGES else bool(self.backend.user_topmost)

    def _apply_stage_region_ui(self, w, h):
        edge = self.backend.dock_edge
        s = self._dpi_scale()
        if edge in DOCK_EDGES and self.stage == "peek":
            pts = core._peek_shape_points(w, h, edge, PEEK_RADIUS * s, steps=12)
            core.set_window_region_poly(self.hwnd, pts)
            core.set_dwm_corner(self.hwnd, 1)
        elif edge in DOCK_EDGES and self.stage == "probe":
            r = max(4.0, min(6.0, PEEK_PROBE_THICK / 2.0)) * s
            pts = core._peek_shape_points(w, h, edge, r, steps=8)
            core.set_window_region_poly(self.hwnd, pts)
            core.set_dwm_corner(self.hwnd, 1)
        else:
            core.clear_window_region(self.hwnd)
            core.set_dwm_corner(self.hwnd, 2)
        core.dwm_set_int(self.hwnd, core.DWMWA_SYSTEMBACKDROP_TYPE, core.DWMSBT_NONE)
        core.dwm_set_int(self.hwnd, core.DWMWA_USE_IMMERSIVE_DARK_MODE, 1)

    def _sync_child_bounds_ui(self, w, h):
        if self.wv_hwnd:
            core.move_window_child(self.wv_hwnd, 0, 0, int(w), int(h))

    def _apply_geometry(self, save=False):
        if not self.hwnd:
            return
        with self._lock:
            x, y, w, h = self._stage_rect()
            want_top = self._want_topmost()
            self._rect = (int(x), int(y), int(w), int(h))

        def _do():
            if not self.hwnd:
                return
            if self._is_topmost is None or bool(self._is_topmost) != bool(want_top):
                core.set_window_rect(self.hwnd, x, y, w, h, insert_after=bool(want_top), frame_changed=True)
                self._is_topmost = bool(want_top)
            else:
                core.set_window_rect(self.hwnd, x, y, w, h, insert_after=None, frame_changed=True)
            self._sync_child_bounds_ui(w, h)
            self._apply_stage_region_ui(w, h)
            self._apply_native_material_ui()
            core.invalidate_hwnd(self.hwnd)
            core.invalidate_hwnd(self.wv_hwnd)

        self._run_on_ui(_do, sync=False)
        self._dirty = True
        if save:
            self.backend.persist()

    def _strip_stage(self):
        return self.backend.dock_edge in DOCK_EDGES and self.stage in ("peek", "probe")

    def _apply_native_material_ui(self):
        if not self.hwnd:
            return
        corner = 1 if self._strip_stage() else 2
        if self.hwnd != self._dwm_inited_hwnd:
            core.init_dwm_attrs(self.hwnd, corner)
            self._dwm_inited_hwnd = self.hwnd
        if self.backend.material_mode == core.MATERIAL_LIQUID:
            self._acrylic_ok = bool(core.apply_dwm_glass(self.hwnd, True, corner))
        else:
            core.apply_dwm_glass(self.hwnd, False, corner)
            self._acrylic_ok = False

    def _apply_native_material(self):
        self._run_on_ui(self._apply_native_material_ui, sync=False)

    def _apply_taskbar_style(self):
        hide = bool(self.backend.hide_taskbar)

        def _do():
            core.set_toolwindow_style(self.hwnd, hide)
            self._apply_native_material_ui()

        self._run_on_ui(_do, sync=False)

    # ------------------------------------------------------------------
    # 创建 pywebview 窗口（frameless + transparent）
    # ------------------------------------------------------------------
    def _initial_rect(self):
        if self.backend.dock_edge in DOCK_EDGES:
            self.backend.dock_offset = self._normalize_offset(self.backend.dock_offset)
            if self.stage == "probe":
                return self._probe_rect()
            if self.stage == "peek":
                return self._peek_rect()
        return self._docked_card_rect() if self.backend.dock_edge in DOCK_EDGES \
            else self._stage_rect()

    def _create_window(self):
        x_phys, y_phys, w_phys, h_phys = self._initial_rect()
        self._rect = (int(x_phys), int(y_phys), int(w_phys), int(h_phys))
        s = self._dpi_scale((x_phys, y_phys))
        # pywebview WinForms create_window 会对传入坐标和宽高再乘以 _scale，此处传逻辑像素
        x_dip = int(round(x_phys / s))
        y_dip = int(round(y_phys / s))
        w_dip = max(1, int(round(w_phys / s)))
        h_dip = max(1, int(round(h_phys / s)))
        icon = ICON_FILE if os.path.isfile(ICON_FILE) else None
        self.window = webview.create_window(
            APP_TITLE,
            url=self.ui_file,
            js_api=JsApi(self),
            width=w_dip, height=h_dip, x=x_dip, y=y_dip,
            frameless=True, transparent=True, resizable=False,
            shadow=False,
            background_color="#000000",
            on_top=bool(self._want_topmost()),
            text_select=False, zoomable=False, draggable=False,
            min_size=(1, 1),
        )
        self.window.events.before_show += self._on_before_show
        self.window.events.shown += self._on_shown
        self.window.events.loaded += self._on_loaded
        self.window.events.closing += self._on_closing
        self.window.events.closed += self._on_closed
        self._icon_path = icon

    # ------------------------------------------------------------------
    # 系统托盘图标（WinForms NotifyIcon，UI 线程创建与释放）
    # ------------------------------------------------------------------
    def _setup_tray_ui(self, form):
        if self._tray_icon is not None:
            return
        try:
            from System.Windows.Forms import ContextMenuStrip, NotifyIcon, ToolStripMenuItem, ToolStripSeparator
            from System.Drawing import Icon
            menu = ContextMenuStrip()

            def _safe_tray(cb):
                try:
                    cb()
                except Exception:
                    self._log_exc("tray")

            def _add(text, cb, checkable=False):
                mi = ToolStripMenuItem(text)
                mi.CheckOnClick = False
                if checkable:
                    mi.CheckState = mi.CheckState
                mi.Click += lambda _s, _e: _safe_tray(cb)
                menu.Items.Add(mi)
                return mi

            self._tray_items["show"] = _add("显示 / 展开仪表盘", self._tray_show_dashboard)
            self._tray_items["refresh"] = _add("立即刷新额度", self.refresh_live_now)
            self._tray_items["collapse"] = _add("折叠 / 展开", self.toggle_collapse)
            menu.Items.Add(ToolStripSeparator())
            self._tray_items["hide_taskbar"] = _add("隐藏任务栏图标", self._tray_toggle_taskbar)
            self._tray_items["autostart"] = _add("开机自动启动", self._tray_toggle_autostart)
            menu.Items.Add(ToolStripSeparator())
            self._tray_items["settings"] = _add("设置…", self._tray_open_settings)
            self._tray_items["quit"] = _add("退出", self.request_close)

            def _on_menu_opening(_s, _e):
                try:
                    self._tray_items["hide_taskbar"].Checked = bool(self.backend.hide_taskbar)
                    self._tray_items["autostart"].Checked = bool(core.get_autostart_enabled())
                except Exception:
                    pass

            menu.Opening += _on_menu_opening

            ni = NotifyIcon()
            ni.Text = APP_TITLE
            if self._icon_path and os.path.isfile(self._icon_path):
                ni.Icon = Icon(self._icon_path)
            elif form.Icon is not None:
                ni.Icon = form.Icon
            ni.ContextMenuStrip = menu

            def _on_mouse_up(_s, e):
                try:
                    from System.Windows.Forms import MouseButtons
                    if e.Button == MouseButtons.Left:
                        _safe_tray(self._tray_show_dashboard)
                except Exception:
                    self._log_exc("tray")

            ni.MouseUp += _on_mouse_up
            ni.DoubleClick += lambda _s, _e: _safe_tray(self._tray_show_dashboard)
            ni.Visible = True
            self._tray_menu = menu
            self._tray_icon = ni
        except Exception:
            self._log_exc("setup_tray")

    def _dispose_tray_ui(self):
        ni = self._tray_icon
        menu = self._tray_menu
        self._tray_icon = None
        self._tray_menu = None
        self._tray_items.clear()
        if ni is not None:
            try:
                ni.Visible = False
                ni.Dispose()
            except Exception:
                pass
        if menu is not None:
            try:
                menu.Dispose()
            except Exception:
                pass

    def _tray_show_dashboard(self):
        if self.backend.dock_edge in DOCK_EDGES:
            self.expand_to_card()
        elif self.backend.collapsed:
            self.toggle_collapse()

        def _focus():
            if not self.hwnd:
                return
            try:
                import ctypes
                ctypes.windll.user32.ShowWindow(ctypes.c_void_p(int(self.hwnd)), core.SW_SHOW)
                ctypes.windll.user32.SetForegroundWindow(ctypes.c_void_p(int(self.hwnd)))
            except Exception:
                pass

        self._run_on_ui(_focus, sync=False)

    def _tray_toggle_taskbar(self):
        with self._lock:
            self.backend.hide_taskbar = not self.backend.hide_taskbar
            self.backend.persist_locked()
        self._apply_taskbar_style()
        threading.Thread(target=self._push_settings, daemon=True, name="qt-push-set").start()

    def _tray_toggle_autostart(self):
        cur = core.get_autostart_enabled()
        core.set_autostart_enabled(not cur)
        threading.Thread(target=self._push_settings, daemon=True, name="qt-push-set").start()

    def _tray_open_settings(self):
        self._tray_show_dashboard()
        self._eval_js_async("window.__qtOpenSettings && window.__qtOpenSettings('appearance')")

    def _on_before_show(self, window):
        """GUI 线程同步回调：透明 WebView2 + 黑色窗体底 + DWM Acrylic + 托盘 + 任务栏风格。"""
        try:
            from System.Drawing import Color, Size
            from System.Windows.Forms import ControlStyles, DockStyle, FormBorderStyle
            from System.Reflection import BindingFlags
            form = window.native
            self.form = form
            self.hwnd = form.Handle.ToInt32()
            try:
                form.FormBorderStyle = getattr(FormBorderStyle, "None")
            except Exception:
                pass
            try:
                form.webview.Dock = DockStyle.Fill
            except Exception:
                pass
            try:
                self.wv_hwnd = form.webview.Handle.ToInt32()
            except Exception:
                self.wv_hwnd = None
            try:
                form.MinimumSize = Size(1, 1)
            except Exception:
                pass
            try:
                mi = form.GetType().GetMethod(
                    "SetStyle", BindingFlags.Instance | BindingFlags.NonPublic)
                if mi is not None:
                    mi.Invoke(form, [ControlStyles.SupportsTransparentBackColor, True])
            except Exception:
                pass
            form.BackColor = Color.FromArgb(0, 0, 0)
            form.webview.DefaultBackgroundColor = Color.FromArgb(0, 0, 0, 0)
            try:
                from Microsoft.Win32 import SystemEvents
                SystemEvents.UserPreferenceChanged -= form.on_system_theme_changed
            except Exception:
                pass
            want_top = bool(self._want_topmost())
            form.TopMost = want_top
            self._is_topmost = want_top
            x, y, w, h = self._rect
            core.set_window_rect(self.hwnd, x, y, w, h, insert_after=want_top,
                                 show=False, frame_changed=True)
            self._sync_child_bounds_ui(w, h)
            self._apply_stage_region_ui(w, h)
            self._apply_native_material_ui()
            if self.backend.hide_taskbar:
                core.set_toolwindow_style(self.hwnd, True)
            self._setup_tray_ui(form)
        except Exception:
            self._log_exc("before_show")

    def _ensure_transparent_host(self):
        def apply():
            form = self.form
            if form is None:
                return
            try:
                from System.Drawing import Color
                from System.Windows.Forms import DockStyle, FormBorderStyle
                form.FormBorderStyle = getattr(FormBorderStyle, "None")
                form.webview.Dock = DockStyle.Fill
                form.BackColor = Color.FromArgb(0, 0, 0)
                form.webview.DefaultBackgroundColor = Color.FromArgb(0, 0, 0, 0)
                self.wv_hwnd = form.webview.Handle.ToInt32()
            except Exception:
                pass

        self._run_on_ui(apply, sync=True)

    def _refresh_composition_ui(self, force_nudge=False):
        """在 UI 线程强制刷新透明底色、DWM Acrylic 与 WebView2 子窗口合成层。"""
        if self.closing or self.dragging or self.resizing is not None:
            return
        form = self.form
        if form is None or not self.hwnd:
            return
        try:
            if form.IsDisposed or not form.IsHandleCreated:
                return
            from System.Drawing import Color
            self.hwnd = form.Handle.ToInt32()
            form.BackColor = Color.FromArgb(0, 0, 0)
            form.webview.DefaultBackgroundColor = Color.FromArgb(0, 0, 0, 0)
            self.wv_hwnd = form.webview.Handle.ToInt32()
        except Exception:
            pass
        rect = self._rect
        if not rect:
            return
        x, y, w, h = rect
        if force_nudge and w > 1 and h > 1:
            core.set_window_rect(self.hwnd, x, y, w + 1, h, insert_after=None, show=True)
            self._sync_child_bounds_ui(w + 1, h)
            core.set_window_rect(self.hwnd, x, y, w, h, insert_after=None,
                                 show=True, frame_changed=True)
            self._sync_child_bounds_ui(w, h)
        self._apply_stage_region_ui(w, h)
        self._apply_native_material_ui()
        core.invalidate_hwnd(self.hwnd)
        core.invalidate_hwnd(self.wv_hwnd)
        try:
            form.webview.Invalidate(True)
            form.webview.Update()
        except Exception:
            pass

    def _schedule_startup_composition_refresh(self):
        with self._lock:
            if self._startup_refreshed:
                return
            self._startup_refreshed = True

        def _worker():
            for delay in (0.18, 0.37):
                time.sleep(delay)
                if self.closing:
                    return
                if not self.dragging and self.resizing is None:
                    self._run_on_ui(lambda: self._refresh_composition_ui(force_nudge=True),
                                    sync=False)

        threading.Thread(target=_worker, daemon=True, name="qt-dwm-refresh").start()

    def _on_shown(self, *_args):
        try:
            self._run_on_ui(lambda: self._refresh_composition_ui(force_nudge=True),
                            sync=False)
        except Exception:
            self._log_exc("shown")

    def _on_loaded(self, window):
        try:
            if self.form is None and getattr(window, "native", None) is not None:
                self.form = window.native
            if self.hwnd is None and self.form is not None:
                self.hwnd = self.form.Handle.ToInt32()
            self._ensure_transparent_host()
            self._apply_geometry()
            self._run_on_ui(lambda: self._refresh_composition_ui(force_nudge=True),
                            sync=False)
            self._start_ticker()
        except Exception:
            self._log_exc("loaded")

    def _on_closing(self):
        self.closing = True
        self._run_on_ui(self._dispose_tray_ui, sync=False, allow_closing=True)
        self.backend.shutdown()
        try:
            self.backend.persist()
        except Exception:
            pass
        return True

    def _on_closed(self):
        self.closing = True
        self._dispose_tray_ui()
        self.backend.shutdown()

    # ------------------------------------------------------------------
    # 状态推送 / 主循环（精简秒级负载）
    # ------------------------------------------------------------------
    def _window_state(self):
        rect = self._rect or self._initial_rect()
        docked = self.backend.dock_edge in DOCK_EDGES
        return {
            "stage": self.stage,
            "edge": self.backend.dock_edge if docked else "none",
            "docked": bool(docked),
            "mode": self.backend.dock_display_mode,
            "magnet": self.magnet_edge or None,
            "material": self.backend.material_mode,
            "glass_opacity": int(self.backend.glass_opacity),
            "width": int(rect[2]),
            "height": int(rect[3]),
            "card_width": int(self.backend.win_w),
            "card_height": int(self.backend.win_h),
            "collapsed": bool(self.backend.collapsed),
            "topmost": bool(self.backend.topmost_effective()),
            "hide_taskbar": bool(self.backend.hide_taskbar),
            "acrylic": bool(self._acrylic_ok),
            "dragging": bool(self.dragging),
            "resizing": bool(self.resizing),
            "modal": bool(self.modal_open),
            "dock_size": [int(self._peek_size_dip[0]), int(self._peek_size_dip[1])],
        }

    def state_payload(self, include_settings=False):
        snap = self.backend.snapshot()
        snap["window_state"] = self._window_state()
        if include_settings:
            snap["settings"] = self.backend.get_settings()
        return snap

    def api_ready(self):
        self._page_ready = True
        self._dirty = False
        self._schedule_startup_composition_refresh()
        return self.state_payload(include_settings=True)

    def _push_state(self):
        if not self._page_ready or self.window is None or self.closing:
            return
        try:
            payload = self.state_payload(include_settings=False)
            js = "window.__qtApply && window.__qtApply(%s)" % json.dumps(
                payload, ensure_ascii=True)
            self.window.evaluate_js(js)
        except Exception:
            pass

    def _push_settings(self):
        if not self._page_ready or self.window is None or self.closing:
            return
        try:
            settings = self.backend.get_settings()
            js = "window.__qtApplySettings && window.__qtApplySettings(%s)" % json.dumps(
                settings, ensure_ascii=True)
            if self.form is not None and not self.form.InvokeRequired:
                self._eval_js_async(js)
            else:
                self.window.evaluate_js(js)
        except Exception:
            pass

    def _start_ticker(self):
        if self._ticker_started:
            return
        self._ticker_started = True
        threading.Thread(target=self._ticker_loop, daemon=True, name="qt-ticker").start()

    def _ticker_loop(self):
        last_push = 0.0
        while not self.closing:
            try:
                changed = self.backend.tick()
                now = time.time()
                self._dock_hover_tick(now)
                if self._page_ready:
                    if changed or self._dirty or (now - last_push >= 1.0):
                        self._dirty = False
                        self._push_state()
                        last_push = now
                time.sleep(DOCK_POLL_MS / 1000.0)
            except Exception:
                self._log_exc("ticker")
                time.sleep(0.2)

    # ------------------------------------------------------------------
    # 手动刷新 / 置顶 / 重置位置
    # ------------------------------------------------------------------
    def refresh_live_now(self):
        self.backend.request_live_now()
        self.backend.request_activity_now()
        self._dirty = True
        return True

    def toggle_topmost(self):
        with self._lock:
            self.backend.user_topmost = not self.backend.user_topmost
            self.backend.persist_locked()
        self._apply_geometry()
        self._push_settings()
        return bool(self.backend.topmost_effective())

    def reset_position(self):
        vx, vy, vw, vh = core.virtual_screen_bounds(None)
        s = core.dpi_scale_for_point(vx + vw - 80, vy + 80)
        with self._lock:
            self.backend.dock_edge = "none"
            self.backend.dock_offset = 0
            self.backend.collapsed = False
            self.backend.win_w = core.WIN_W
            self.backend.win_h = core.WIN_DEFAULT_H
            cw, _ch = self._card_size_phys(s)
            self.backend.card_x = vx + vw - cw - int(round(48 * s))
            self.backend.card_y = vy + int(round(72 * s))
            self.stage = "card"
            self.magnet_edge = None
            self.backend.persist_locked()
        self._reset_hover_timers()
        self._apply_geometry()
        self._push_settings()
        return True

    # ------------------------------------------------------------------
    # 三向边缘吸附：悬停展开 / 收起状态机
    # ------------------------------------------------------------------
    def _reset_hover_timers(self):
        with self._hover_lock:
            self._expand_since = None
            self._collapse_since = None
            self._wake_since = None

    def _pointer_inside(self, rect):
        pos = core.get_cursor_pos()
        if not pos or not rect:
            return False
        x, y, w, h = rect
        return x <= pos[0] < x + w and y <= pos[1] < y + h

    def _pointer_inside_hover_zone(self):
        cur = core.get_window_rect(self.hwnd) if self.hwnd else self._rect
        if self._pointer_inside(cur):
            return True
        if self.stage == "card" and self.backend.dock_edge in DOCK_EDGES:
            try:
                return self._pointer_inside(self._peek_rect())
            except Exception:
                return False
        return False

    def _dock_hover_tick(self, now):
        if self.backend.dock_edge not in DOCK_EDGES:
            self._reset_hover_timers()
            return
        if self.dragging or self.resizing is not None or self.modal_open:
            self._reset_hover_timers()
            return
        inside = self._pointer_inside_hover_zone()
        stage = self.stage
        if stage == "card":
            with self._hover_lock:
                self._expand_since = None
                self._wake_since = None
                if inside:
                    self._collapse_since = None
                elif self._collapse_since is None:
                    self._collapse_since = now
            if not inside and self._collapse_since is not None:
                if now - self._collapse_since >= DOCK_COLLAPSE_DELAY_MS / 1000.0:
                    self.collapse_to_resting()
            return
        if stage == "probe":
            with self._hover_lock:
                self._collapse_since = None
                self._expand_since = None
                if not inside:
                    self._wake_since = None
                elif self._wake_since is None:
                    self._wake_since = now
            if inside and self._wake_since is not None:
                if now - self._wake_since >= DOCK_PROBE_WAKE_MS / 1000.0:
                    with self._hover_lock:
                        self._wake_since = None
                    self._enter_dock_stage("peek")
            return
        with self._hover_lock:
            self._wake_since = None
            if not inside:
                self._expand_since = None
                if self.backend.dock_display_mode == DOCK_MODE_PROBE:
                    if self._collapse_since is None:
                        self._collapse_since = now
                else:
                    self._collapse_since = None
            else:
                self._collapse_since = None
                if self._expand_since is None:
                    self._expand_since = now
        if not inside:
            if self.backend.dock_display_mode == DOCK_MODE_PROBE and self._collapse_since is not None:
                if now - self._collapse_since >= DOCK_COLLAPSE_DELAY_MS / 1000.0:
                    self._enter_dock_stage("probe")
            return
        delay_ms = (DOCK_PEEK_EXPAND_MS if self.backend.dock_display_mode == DOCK_MODE_PROBE
                    else DOCK_EXPAND_DELAY_MS)
        if self._expand_since is not None and now - self._expand_since >= delay_ms / 1000.0:
            self.expand_to_card()

    def _enter_dock_stage(self, stage):
        with self._lock:
            self.stage = stage
            self._reset_hover_timers()
        self._apply_geometry()
        self._dirty = True

    def expand_to_card(self):
        if self.backend.dock_edge not in DOCK_EDGES:
            return
        with self._lock:
            self.backend.dock_offset = self._normalize_offset(self.backend.dock_offset)
            self.stage = "card"
            self._reset_hover_timers()
        self._apply_geometry()
        self._dirty = True

    def collapse_to_resting(self):
        if self.backend.dock_edge not in DOCK_EDGES:
            return
        if self.modal_open:
            return
        target = ("probe" if self.backend.dock_display_mode == DOCK_MODE_PROBE else "peek")
        with self._lock:
            self.stage = target
            self._reset_hover_timers()
        self._apply_geometry()
        self._dirty = True

    def set_modal_open(self, opened):
        opened = bool(opened)
        need_geom = False
        with self._lock:
            self.modal_open = opened
            if opened:
                self._reset_hover_timers()
                if self.backend.dock_edge in DOCK_EDGES and self.stage != "card":
                    self.stage = "card"
                    need_geom = True
                # 仅设置临时覆盖高度，绝不修改 backend.win_h 以免保存设置时污染 data.json
                if not self.backend.collapsed and self.backend.win_h < 440:
                    mon = self._monitor_for_card()
                    s = self._monitor_scale(mon)
                    work_h_dip = max(440, int((mon["work"][3] - mon["work"][1]) / s) - 24)
                    self._modal_override_h = min(max(int(self.backend.win_h), 460), work_h_dip)
                    need_geom = True
                else:
                    self._modal_override_h = None
            else:
                self._reset_hover_timers()
                if self._modal_override_h is not None:
                    self._modal_override_h = None
                    need_geom = True
        if need_geom:
            self._apply_geometry()
        self._dirty = True

    def report_dock_size(self, w, h):
        if self.backend.dock_edge not in DOCK_EDGES:
            return
        try:
            w = float(w)
            h = float(h)
        except (TypeError, ValueError):
            return
        if w <= 0 or h <= 0:
            return
        edge = self.backend.dock_edge
        if edge == "top":
            nw = max(240, min(1600, int(round(w))))
            nh = PEEK_TOP_H
        else:
            nw = PEEK_SIDE_W
            nh = max(120, min(1000, int(round(h))))
        with self._lock:
            if (nw, nh) == self._peek_size_dip:
                return
            self._peek_size_dip = (nw, nh)
        if self.stage in ("peek", "probe") and not self.dragging:
            self._apply_geometry()
        self._dirty = True

    # ------------------------------------------------------------------
    # 合并实时窗口矩形更新（UI 线程安全，避免 BeginInvoke 堆积）
    # ------------------------------------------------------------------
    def _set_rect_live(self, x, y, w, h, topmost):
        with self._live_rect_lock:
            self._pending_live_rect = (int(x), int(y), int(w), int(h), bool(topmost))
            if self._live_rect_scheduled:
                return
            self._live_rect_scheduled = True
        self._rect = (int(x), int(y), int(w), int(h))

        def _flush():
            with self._live_rect_lock:
                req = self._pending_live_rect
                self._pending_live_rect = None
                self._live_rect_scheduled = False
            if req is None or not self.hwnd:
                return
            rx, ry, rw, rh, want_top = req
            if self._is_topmost is None or bool(self._is_topmost) != want_top:
                core.set_window_rect(self.hwnd, rx, ry, rw, rh, insert_after=want_top)
                self._is_topmost = want_top
            else:
                core.set_window_rect(self.hwnd, rx, ry, rw, rh, insert_after=None)
            self._sync_child_bounds_ui(rw, rh)

        self._run_on_ui(_flush, sync=False)

    # ------------------------------------------------------------------
    # 标题栏拖拽 / 预览条直接拖动（Win32 全局鼠标跟随 + 高 DPI + 挣脱抑制）
    # ------------------------------------------------------------------
    def begin_drag(self):
        if self.dragging or self.resizing is not None or self.hwnd is None:
            return
        self.dragging = True
        self._reset_hover_timers()
        threading.Thread(target=self._drag_loop, daemon=True, name="qt-drag").start()

    def _store_dock_offset_from_window(self, wx, wy, ww, wh, edge, mon):
        s = self._monitor_scale(mon)
        l, t, r, b = mon["work"]
        cw, ch = self._card_size_phys(s)
        if edge == "top":
            card_x = (wx + ww / 2.0) - cw / 2.0
            max_off = max(0, (r - l) - cw)
            off = max(0, min(int(round(card_x - l)), max_off))
            self.backend.dock_offset = off
            self.backend.card_x, self.backend.card_y = int(l + off), int(t)
        elif edge == "left":
            card_y = (wy + wh / 2.0) - ch / 2.0
            max_off = max(0, (b - t) - ch)
            off = max(0, min(int(round(card_y - t)), max_off))
            self.backend.dock_offset = off
            self.backend.card_x, self.backend.card_y = int(l), int(t + off)
        else:
            card_y = (wy + wh / 2.0) - ch / 2.0
            max_off = max(0, (b - t) - ch)
            off = max(0, min(int(round(card_y - t)), max_off))
            self.backend.dock_offset = off
            self.backend.card_x, self.backend.card_y = int(r - cw), int(t + off)

    def _drag_loop(self):
        hwnd = self.hwnd
        session_docked = self.backend.dock_edge in DOCK_EDGES
        edge0 = self.backend.dock_edge
        stage0 = self.stage
        try:
            start_pt = core.get_cursor_pos()
            rect = core.get_window_rect(hwnd)
            if not start_pt or not rect:
                return
            cx0, cy0 = start_pt
            x0, y0, w0, h0 = rect
            wx, wy = x0, y0
            moved = False
            docked = session_docked
            detached = False
            snapped = None
            snap_work = None
            snap_cx = snap_cy = 0
            suppressed_edge = None
            orig_mon = core.monitor_rects_at(
                x0 + w0 / 2.0, y0 + h0 / 2.0, None) if docked else None

            while core.mouse_down():
                pt = core.get_cursor_pos()
                if pt is None:
                    break
                cx, cy = pt
                dx, dy = cx - cx0, cy - cy0
                if not moved and (abs(dx) > 3 or abs(dy) > 3):
                    moved = True
                if not moved:
                    time.sleep(0.008)
                    continue

                if docked and not detached and stage0 in ("peek", "probe"):
                    edge = edge0
                    mon = core.monitor_rects_at(wx + w0 / 2.0, wy + h0 / 2.0, None)
                    s = self._monitor_scale(mon)
                    l, t, r, b = mon["work"]
                    inward = dy if edge == "top" else (dx if edge == "left" else -dx)
                    if inward > DOCK_UNDOCK_DIST * s:
                        cw, ch = self._card_size_phys(s)
                        nxp = int(cx - cw / 2.0)
                        nyp = int(cy - int(round(18 * s)))
                        nxp = max(l, min(nxp, max(l, r - cw)))
                        nyp = max(t, min(nyp, max(t, b - ch)))
                        with self._lock:
                            self.backend.dock_edge = "none"
                            self.backend.card_x, self.backend.card_y = nxp, nyp
                            self.stage = "card"
                            self.magnet_edge = None
                        docked = False
                        detached = True
                        suppressed_edge = edge
                        x0, y0, w0, h0 = nxp, nyp, cw, ch
                        wx, wy = nxp, nyp
                        cx0, cy0 = cx, cy
                        self._set_rect_live(nxp, nyp, cw, ch, self.backend.topmost_effective())
                        self._run_on_ui(lambda: self._apply_stage_region_ui(cw, ch), sync=False)
                        self._dirty = True
                        continue
                    if edge == "top":
                        nx = max(l, min(int(round(x0 + dx)), max(l, r - w0)))
                        ny = t
                    elif edge == "left":
                        nx = l
                        ny = max(t, min(int(round(y0 + dy)), max(t, b - h0)))
                    else:
                        nx = r - w0
                        ny = max(t, min(int(round(y0 + dy)), max(t, b - h0)))
                    if nx != wx or ny != wy:
                        wx, wy = nx, ny
                        self._set_rect_live(nx, ny, w0, h0, True)
                        self._store_dock_offset_from_window(nx, ny, w0, h0, edge, mon)
                    time.sleep(0.008)
                    continue

                if docked and not detached and stage0 == "card":
                    edge = edge0
                    mon = orig_mon
                    s = self._monitor_scale(mon)
                    cw, ch = self._card_size_phys(s)
                    l, t, r, b = mon["work"]
                    cand_x = x0 + dx
                    cand_y = y0 + dy
                    inward = ((cand_y - t) if edge == "top" else
                              ((cand_x - l) if edge == "left" else (r - (cand_x + cw))))
                    if inward > DOCK_UNDOCK_DIST * s:
                        nxp = max(l, min(int(round(cand_x)), max(l, r - cw)))
                        nyp = max(t, min(int(round(cand_y)), max(t, b - ch)))
                        with self._lock:
                            self.backend.dock_edge = "none"
                            self.backend.card_x, self.backend.card_y = nxp, nyp
                            self.stage = "card"
                            self.magnet_edge = None
                        docked = False
                        detached = True
                        suppressed_edge = edge
                        x0, y0, w0, h0 = nxp, nyp, cw, ch
                        wx, wy = nxp, nyp
                        cx0, cy0 = cx, cy
                        self._set_rect_live(nxp, nyp, cw, ch, self.backend.topmost_effective())
                        self._run_on_ui(lambda: self._apply_stage_region_ui(cw, ch), sync=False)
                        self._dirty = True
                        continue
                    if edge == "top":
                        nx = max(l, min(int(round(x0 + dx)), max(l, r - w0)))
                        ny = t
                    elif edge == "left":
                        nx = l
                        ny = max(t, min(int(round(y0 + dy)), max(t, b - h0)))
                    else:
                        nx = r - w0
                        ny = max(t, min(int(round(y0 + dy)), max(t, b - h0)))
                    if nx != wx or ny != wy:
                        wx, wy = nx, ny
                        self._set_rect_live(nx, ny, w0, h0, True)
                        self._store_dock_offset_from_window(nx, ny, w0, h0, edge, orig_mon)
                    time.sleep(0.008)
                    continue

                # 自由拖动（含普通卡片 / 已挣脱吸附）
                cand_x = x0 + dx
                cand_y = y0 + dy
                mon = core.monitor_rects_at(cand_x + w0 / 2.0, cand_y + h0 / 2.0, None)
                s = self._monitor_scale(mon)
                l, t, r, b = mon["work"]
                snap_px = DOCK_SNAP_DIST * s
                undock_px = DOCK_UNDOCK_DIST * s
                if bool(self.backend.dock_auto_snap):
                    if snapped is not None:
                        esc = (cy - snap_cy) if snapped == "top" else (
                            (cx - snap_cx) if snapped == "left" else (snap_cx - cx))
                        if esc > undock_px:
                            suppressed_edge = snapped
                            snapped = None
                            snap_work = None
                            if self.magnet_edge is not None:
                                self.magnet_edge = None
                                self._dirty = True
                    else:
                        cands = (("top", abs(cand_y - t)),
                                 ("left", abs(cand_x - l)),
                                 ("right", abs((cand_x + w0) - r)))
                        e_near, d_near = min(cands, key=lambda kv: kv[1])
                        if suppressed_edge is not None:
                            sup_d = dict(cands).get(suppressed_edge, 9999)
                            if sup_d > undock_px:
                                suppressed_edge = None
                        if d_near <= snap_px and e_near != suppressed_edge:
                            snapped = e_near
                            snap_work = mon
                            snap_cx, snap_cy = cx, cy
                            if self.magnet_edge != snapped:
                                self.magnet_edge = snapped
                                self._dirty = True
                if snapped is not None:
                    sl, st, sr, sb = snap_work["work"]
                    if snapped == "top":
                        nx = max(sl, min(int(round(cand_x)), max(sl, sr - w0)))
                        ny = st
                    elif snapped == "left":
                        nx = sl
                        ny = max(st, min(int(round(cand_y)), max(st, sb - h0)))
                    else:
                        nx = sr - w0
                        ny = max(st, min(int(round(cand_y)), max(st, sb - h0)))
                else:
                    nx, ny = int(round(cand_x)), int(round(cand_y))
                    if self.magnet_edge is not None:
                        self.magnet_edge = None
                        self._dirty = True
                if nx != wx or ny != wy:
                    wx, wy = nx, ny
                    self._set_rect_live(nx, ny, w0, h0, self.backend.topmost_effective())
                time.sleep(0.008)

            # 松手结算
            if not moved:
                if docked and stage0 in ("peek", "probe"):
                    self.expand_to_card()
                return
            if snapped is not None and snap_work is not None:
                edge = snapped
                s = self._monitor_scale(snap_work)
                sl, st, sr, sb = snap_work["work"]
                cw, ch = self._card_size_phys(s)
                if edge == "top":
                    off = wx - sl
                    max_off = max(0, (sr - sl) - cw)
                else:
                    off = wy - st
                    max_off = max(0, (sb - st) - ch)
                off = max(0, min(int(round(off)), max_off))
                with self._lock:
                    self.backend.dock_edge = edge
                    self.backend.dock_offset = off
                    self.backend.card_x, self.backend.card_y = wx, wy
                    self.stage = ("probe" if self.backend.dock_display_mode == DOCK_MODE_PROBE
                                  else "peek")
                    self.magnet_edge = None
                self._apply_geometry()
                self.backend.persist()
            elif docked and not detached:
                self._store_dock_offset_from_window(wx, wy, w0, h0, edge0, orig_mon)
                with self._lock:
                    self.stage = stage0
                self._apply_geometry()
                self.backend.persist()
            else:
                with self._lock:
                    self.backend.card_x, self.backend.card_y = wx, wy
                    if not docked:
                        self.backend.dock_edge = "none"
                    self.stage = "card"
                    self.magnet_edge = None
                self.backend.persist()
                self._apply_geometry()
        except Exception:
            self._log_exc("drag")
        finally:
            self.magnet_edge = None
            self.dragging = False
            self._dirty = True
            try:
                if self._page_ready and self.window is not None and not self.closing:
                    self.window.evaluate_js("window.__qtDragEnd && window.__qtDragEnd()")
            except Exception:
                pass

    # ------------------------------------------------------------------
    # 八方向缩放（高 DPI + 可见工作区钳制 + 零冗余 JS 推送）
    # ------------------------------------------------------------------
    def begin_resize(self, zone):
        if zone not in ("n", "s", "e", "w", "nw", "ne", "sw", "se"):
            return False
        if self.dragging or self.resizing is not None or self.hwnd is None:
            return False
        if self.stage != "card" or self.backend.collapsed:
            return False
        if self.backend.dock_edge in DOCK_EDGES:
            return False
        self.resizing = zone
        self._reset_hover_timers()
        self._dirty = True
        threading.Thread(target=self._resize_loop, args=(zone,), daemon=True,
                         name="qt-resize").start()
        return True

    def _resize_loop(self, zone):
        hwnd = self.hwnd
        try:
            start_pt = core.get_cursor_pos()
            rect = core.get_window_rect(hwnd)
            if not start_pt or not rect:
                return
            cx0, cy0 = start_pt
            x0, y0, w0, h0 = rect
            nx, ny, nw, nh = x0, y0, w0, h0
            mon = core.monitor_rects_at(x0 + w0 / 2.0, y0 + h0 / 2.0, None)
            s = self._monitor_scale(mon)
            l, t, r, b = mon["work"]
            min_w = int(round(WIN_MIN_W * s))
            max_w = min(int(round(WIN_MAX_W * s)), max(min_w, r - l))
            min_h = int(round(WIN_MIN_H * s))
            max_h = min(int(round(WIN_MAX_H * s)), max(min_h, b - t))
            right_edge = x0 + w0
            bottom_edge = y0 + h0

            while core.mouse_down():
                pt = core.get_cursor_pos()
                if pt is not None:
                    dx = pt[0] - cx0
                    dy = pt[1] - cy0
                    if "w" in zone:
                        nx = min(max(x0 + dx, max(l, right_edge - max_w)), right_edge - min_w)
                        nw = right_edge - nx
                    elif "e" in zone:
                        nx = x0
                        nw = min(max(w0 + dx, min_w), min(max_w, r - x0))
                    else:
                        nx, nw = x0, w0
                    if "n" in zone:
                        ny = min(max(y0 + dy, max(t, bottom_edge - max_h)), bottom_edge - min_h)
                        nh = bottom_edge - ny
                    elif "s" in zone:
                        ny = y0
                        nh = min(max(h0 + dy, min_h), min(max_h, b - y0))
                    else:
                        ny, nh = y0, h0
                    if (nx, ny, nw, nh) != (self._rect or (x0, y0, w0, h0)):
                        self._set_rect_live(nx, ny, nw, nh, self.backend.user_topmost)
                time.sleep(0.008)

            # 逻辑像素落盘
            with self._lock:
                self.backend.win_w = max(WIN_MIN_W, min(WIN_MAX_W, int(round(nw / s))))
                self.backend.win_h = max(WIN_MIN_H, min(WIN_MAX_H, int(round(nh / s))))
                self.backend.card_x = int(nx)
                self.backend.card_y = int(ny)
            self.backend.persist()
            self._run_on_ui(lambda: self._apply_stage_region_ui(nw, nh), sync=False)
        except Exception:
            self._log_exc("resize")
        finally:
            self.resizing = None
            self._dirty = True

    def reset_height(self):
        if self.stage != "card" or self.backend.collapsed:
            return
        if self.backend.dock_edge in DOCK_EDGES:
            return
        with self._lock:
            self.backend.win_h = core.WIN_DEFAULT_H
            x, y = self._clamp_card_pos(self.backend.card_x, self.backend.card_y)
            self.backend.card_x, self.backend.card_y = x, y
        self.backend.persist()
        self._apply_geometry()
        self._dirty = True

    def toggle_collapse(self):
        if self.backend.dock_edge in DOCK_EDGES and self.stage in ("peek", "probe"):
            self.expand_to_card()
            return
        with self._lock:
            self.backend.collapsed = not self.backend.collapsed
            if self.backend.dock_edge not in DOCK_EDGES:
                self.backend.card_x, self.backend.card_y = self._clamp_card_pos(
                    self.backend.card_x, self.backend.card_y)
        self.backend.persist()
        self._apply_geometry()
        self._dirty = True

    # ------------------------------------------------------------------
    # 外观 / 设置保存
    # ------------------------------------------------------------------
    def preview_appearance(self, material=None, opacity=None):
        changed, mat, op = self.backend.preview_appearance(material, opacity)
        if changed:
            self._apply_native_material()
            self._dirty = True
        return {"material": mat, "glass_opacity": op, "acrylic": bool(self._acrylic_ok)}

    def save_settings(self, payload):
        try:
            payload = payload if isinstance(payload, dict) else {}
            old_edge = self.backend.dock_edge
            old_mode = self.backend.dock_display_mode
            old_material = self.backend.material_mode
            old_hide_tb = self.backend.hide_taskbar
            if self.stage == "card" and old_edge not in DOCK_EDGES and self._rect:
                self.backend.card_x, self.backend.card_y = self._rect[0], self._rect[1]
            self.backend.update_settings(payload)
            new_edge = self.backend.dock_edge
            with self._lock:
                if new_edge in DOCK_EDGES:
                    if old_edge not in DOCK_EDGES:
                        s = self._dpi_scale((self.backend.card_x, self.backend.card_y))
                        cw, ch = self._card_size_phys(s)
                        mon = core.monitor_rects_at(
                            self.backend.card_x + cw / 2.0,
                            self.backend.card_y + ch / 2.0, None)
                        l, t, r, b = mon["work"]
                        if new_edge == "top":
                            max_off = max(0, (r - l) - cw)
                            off = self.backend.card_x - l
                        else:
                            max_off = max(0, (b - t) - ch)
                            off = self.backend.card_y - t
                        self.backend.dock_offset = max(0, min(int(off), max_off))
                        self.stage = ("probe" if self.backend.dock_display_mode == DOCK_MODE_PROBE
                                      else "peek")
                    elif self.stage in ("peek", "probe"):
                        if old_mode != self.backend.dock_display_mode:
                            self.stage = ("probe" if self.backend.dock_display_mode == DOCK_MODE_PROBE
                                          else "peek")
                    self.backend.dock_offset = self._normalize_offset(self.backend.dock_offset)
                else:
                    if old_edge in DOCK_EDGES:
                        self.backend.card_x, self.backend.card_y = self._clamp_card_pos(
                            self.backend.card_x, self.backend.card_y)
                    self.stage = "card"
            self._reset_hover_timers()
            if self.backend.material_mode != old_material:
                self._apply_native_material()
            if self.backend.hide_taskbar != old_hide_tb:
                self._apply_taskbar_style()
            self._apply_geometry()
            self.backend.persist()
            self._dirty = True
            return self.state_payload(include_settings=True)
        except Exception:
            self._log_exc("save_settings")
            return self.state_payload(include_settings=True)

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def request_close(self):
        def _close():
            self.closing = True
            self._run_on_ui(self._dispose_tray_ui, sync=True, allow_closing=True)
            self.backend.shutdown()
            try:
                self.backend.persist()
            except Exception:
                pass
            time.sleep(0.05)
            try:
                if self.window is not None:
                    self.window.destroy()
            except Exception:
                pass

        threading.Thread(target=_close, daemon=True, name="qt-close").start()

    def start(self, func=None):
        kwargs = {"gui": "edgechromium", "private_mode": True}
        if getattr(self, "_icon_path", None):
            kwargs["icon"] = self._icon_path
        webview.start(func, **kwargs)


def main():
    allow_multi = "--allow-multi" in sys.argv[1:]
    guard = None
    if not allow_multi:
        guard = core.SingleInstanceGuard()
        if not guard.acquired:
            core.focus_existing_window(APP_TITLE)
            return
    try:
        app = LiquidGlassApp()
        app.start()
    finally:
        if guard is not None:
            guard.release()


if __name__ == "__main__":
    main()
