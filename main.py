# -*- coding: utf-8 -*-
"""仪表盘 v2.0 黑曜石液态玻璃版 — 程序入口。

架构：
  · Python 后端（backend.py 复用 quota_timer.py 的全部核心能力）
  · pywebview（Windows 原生 WebView2，frameless + transparent）
  · 单文件 HTML/CSS/JS 前端（ui/index.html）

窗口特效：
  · WebView2 逐像素透明（DefaultBackgroundColor = ARGB(0,0,0,0) 透明黑 + 黑色窗体底）
  · 真实毛玻璃：Win32 WCA `ACCENT_ENABLE_ACRYLICBLURBEHIND` + 纯黑低透 tint
    ARGB 0x3005070c（RGB #05070c / α 0x30，AccentFlags=0），不再启用会叠加灰底的
    Win11 DWMSBT_TRANSIENTWINDOW；始终强制 DWMWA_USE_IMMERSIVE_DARK_MODE=1 与圆角；
    经典哑光模式以 ACCENT_DISABLED 彻底关闭毛玻璃
  · CSS 液态玻璃光学层次（主体 0.15~0.75 动态通透度、卡片顶部内高光、外框对角折射棱边、OLED 发光）
  · 原生 Win32 丝滑拖拽 / 八方向缩放 / 三向边缘磁吸（顶部灵动岛、左右侧 HUD、半隐藏探头）
"""

import ctypes
import json
import os
import sys
import threading
import time
from ctypes import wintypes
from datetime import datetime

import webview

import backend as backend_mod
import quota_timer as core

APP_TITLE = "仪表盘"
HEADER_H = 42
WIN_MIN_W, WIN_MAX_W = core.WIN_MIN_W, core.WIN_MAX_W
WIN_MIN_H, WIN_MAX_H = core.WIN_MIN_H, core.WIN_MAX_H

DOCK_EDGES = core.DOCK_EDGES
DOCK_MODE_ISLAND = core.DOCK_MODE_ISLAND
DOCK_MODE_PROBE = core.DOCK_MODE_PROBE

PEEK_TOP_H = core.PEEK_TOP_H
PEEK_TOP_DEFAULT_W = core.PEEK_TOP_MAX_W
PEEK_SIDE_W = core.PEEK_SIDE_W
PEEK_SIDE_DEFAULT_H = 338
PEEK_PROBE_THICK = core.PEEK_PROBE_THICK
PEEK_RADIUS = core.PEEK_RADIUS

DOCK_SNAP_DIST = core.DOCK_SNAP_DIST
DOCK_UNDOCK_DIST = core.DOCK_UNDOCK_DIST
DOCK_EXPAND_DELAY_MS = core.DOCK_EXPAND_DELAY_MS
DOCK_PROBE_WAKE_MS = core.DOCK_PROBE_WAKE_MS
DOCK_PEEK_EXPAND_MS = core.DOCK_PEEK_EXPAND_MS
DOCK_COLLAPSE_DELAY_MS = core.DOCK_COLLAPSE_DELAY_MS
DOCK_POLL_MS = 40

# Windows 真·液态玻璃：纯黑低透 tint ARGB 0x3005070c（RGB #05070c / α 0x30 → WCA 内部按 ABGR 编码）
ACRYLIC_TINT_RGB = (0x05, 0x07, 0x0C)
ACRYLIC_TINT_ALPHA = 0x30
ACRYLIC_ACCENT_FLAGS = 0  # 0 保持真正通透，避免 AccentFlags=2 在 Win11 上强行压暗泛灰
CARD_RADIUS = 14

# Win11 DWM 系统 backdrop / 深色模式 / 圆角属性
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_SYSTEMBACKDROP_TYPE = 38
DWMSBT_NONE = 1  # 显式关闭 Win11 系统 backdrop，毛玻璃统一由 WCA Acrylic 提供


def _resource_dir():
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


UI_FILE = os.path.join(_resource_dir(), "ui", "index.html")
ICON_FILE = os.path.join(_resource_dir(), "app.ico")


# ---------------- Win32 原生窗口控制 ----------------
class _ACCENTPOLICY(ctypes.Structure):
    _fields_ = [("AccentState", ctypes.c_int), ("AccentFlags", ctypes.c_int),
                ("GradientColor", ctypes.c_uint32), ("AnimationId", ctypes.c_int)]


class _WINCOMPATTRDATA(ctypes.Structure):
    _fields_ = [("Attribute", ctypes.c_int), ("Data", ctypes.c_void_p),
                ("SizeOfData", ctypes.c_size_t)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _MARGINS(ctypes.Structure):
    _fields_ = [("cxLeftWidth", ctypes.c_int), ("cxRightWidth", ctypes.c_int),
                ("cyTopHeight", ctypes.c_int), ("cyBottomHeight", ctypes.c_int)]


def _dwm_set_int(hwnd, attr, value):
    """DwmSetWindowAttribute 整型属性封装；成功返回 True（S_OK == 0）。"""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        val = ctypes.c_int(int(value))
        fn = ctypes.windll.dwmapi.DwmSetWindowAttribute
        fn.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        fn.restype = ctypes.c_long
        hr = fn(ctypes.c_void_p(int(hwnd)), ctypes.c_uint(int(attr)),
                ctypes.byref(val), ctypes.c_uint(ctypes.sizeof(val)))
        return int(hr) == 0
    except Exception:
        return False


def _init_dwm_attrs(hwnd, corner=2):
    """一次性初始化 DWM 属性：强制深色、圆角，并彻底关闭 Win11 系统 backdrop。

    不再使用 DWMSBT_TRANSIENTWINDOW（会强行叠加微软灰底并在重绘时产生浅色 Caption 块），
    也不重复调用 DwmExtendFrameIntoClientArea，毛玻璃统一交给 WCA Acrylic 实现。
    """
    if sys.platform != "win32" or not hwnd:
        return
    try:
        _dwm_set_int(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_NONE)
        _dwm_set_int(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, 1)
        _dwm_set_int(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, int(corner))
    except Exception:
        pass


def _apply_dwm_glass(hwnd, enabled, corner=2):
    """按材质开关真实毛玻璃：液态玻璃 = 纯黑低透 WCA Acrylic；哑光 = ACCENT_DISABLED。"""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        # 始终强制深色属性，避免 DWM 非客户区回落到浅色主题
        _dwm_set_int(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, 1)
        _dwm_set_int(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, int(corner))
        if not enabled:
            _set_acrylic(hwnd, False)
            return False
        ok = _set_acrylic(hwnd, True, ACRYLIC_TINT_ALPHA, ACRYLIC_TINT_RGB,
                          flags=ACRYLIC_ACCENT_FLAGS)
        return bool(ok)
    except Exception:
        return False


def _move_window_child(hwnd, x, y, w, h):
    """显式把 WebView2 子窗口铺满到当前窗口精确尺寸，杜绝尺寸切换后的旧宽度残影/黑缝。"""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        fn = ctypes.windll.user32.MoveWindow
        fn.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                       ctypes.c_int, ctypes.c_int, wintypes.BOOL]
        fn.restype = wintypes.BOOL
        fn(ctypes.c_void_p(int(hwnd)), int(x), int(y), int(w), int(h), True)
    except Exception:
        pass


def _invalidate_hwnd(hwnd):
    if sys.platform != "win32" or not hwnd:
        return
    try:
        fn = ctypes.windll.user32.InvalidateRect
        fn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL]
        fn(ctypes.c_void_p(int(hwnd)), None, True)
    except Exception:
        pass


def _set_acrylic(hwnd, enabled, alpha=ACRYLIC_TINT_ALPHA, rgb=ACRYLIC_TINT_RGB, flags=0):
    """Win32 WCA Acrylic 回退开关（ACCENT_ENABLE_ACRYLICBLURBEHIND）。GradientColor 编码为 ABGR。"""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        r, g, b = rgb
        color = ((int(alpha) & 0xFF) << 24) | ((int(b) & 0xFF) << 16) | \
                ((int(g) & 0xFF) << 8) | (int(r) & 0xFF)
        policy = (_ACCENTPOLICY(4, int(flags), color, 0) if enabled
                  else _ACCENTPOLICY(0, 0, 0, 0))
        data = _WINCOMPATTRDATA(19, ctypes.addressof(policy), ctypes.sizeof(policy))
        fn = ctypes.windll.user32.SetWindowCompositionAttribute
        fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(_WINCOMPATTRDATA)]
        fn.restype = ctypes.c_int
        return bool(fn(ctypes.c_void_p(int(hwnd)), ctypes.byref(data)))
    except Exception:
        return False


def _set_dwm_corner(hwnd, pref=2):
    """DWMWA_WINDOW_CORNER_PREFERENCE：2=ROUND，1=DONOTROUND。"""
    _dwm_set_int(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, int(pref))


def _set_window_region_poly(hwnd, pts):
    if sys.platform != "win32" or not hwnd or not pts:
        return
    try:
        flat = []
        for x, y in pts:
            flat.append(int(round(x)))
            flat.append(int(round(y)))
        arr = (ctypes.c_int * len(flat))(*flat)
        gdi32 = ctypes.windll.gdi32
        user32 = ctypes.windll.user32
        gdi32.CreatePolygonRgn.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.c_int, ctypes.c_int]
        gdi32.CreatePolygonRgn.restype = ctypes.c_void_p
        user32.SetWindowRgn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL]
        user32.SetWindowRgn.restype = ctypes.c_int
        hrgn = gdi32.CreatePolygonRgn(arr, len(pts), 2)  # WINDING
        if hrgn:
            user32.SetWindowRgn(ctypes.c_void_p(int(hwnd)), ctypes.c_void_p(hrgn), True)
    except Exception:
        pass


def _set_window_region_round(hwnd, w, h, radius=CARD_RADIUS):
    if sys.platform != "win32" or not hwnd:
        return
    try:
        gdi32 = ctypes.windll.gdi32
        user32 = ctypes.windll.user32
        gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                             ctypes.c_int, ctypes.c_int, ctypes.c_int]
        gdi32.CreateRoundRectRgn.restype = ctypes.c_void_p
        user32.SetWindowRgn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL]
        user32.SetWindowRgn.restype = ctypes.c_int
        d = int(radius * 2)
        hrgn = gdi32.CreateRoundRectRgn(0, 0, int(w) + 1, int(h) + 1, d, d)
        if hrgn:
            user32.SetWindowRgn(ctypes.c_void_p(int(hwnd)), ctypes.c_void_p(hrgn), True)
    except Exception:
        pass


def _clear_window_region(hwnd):
    if sys.platform != "win32" or not hwnd:
        return
    try:
        user32 = ctypes.windll.user32
        user32.SetWindowRgn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL]
        user32.SetWindowRgn(ctypes.c_void_p(int(hwnd)), None, True)
    except Exception:
        pass


def _get_cursor_pos():
    if sys.platform != "win32":
        return None
    try:
        pt = _POINT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
    except Exception:
        pass
    return None


def _get_window_rect(hwnd):
    if sys.platform != "win32" or not hwnd:
        return None
    try:
        r = _RECT()
        if ctypes.windll.user32.GetWindowRect(ctypes.c_void_p(int(hwnd)), ctypes.byref(r)):
            return int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top)
    except Exception:
        pass
    return None


def _mouse_down():
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)
    except Exception:
        return False


def _set_window_rect(hwnd, x, y, w, h, insert_after=None):
    """SetWindowPos 封装：insert_after 为 None 保持 Z 序，True/-1 置顶，False/-2 取消置顶。"""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        user32 = ctypes.windll.user32
        SWP_NOSIZE = 0x0001
        SWP_NOMOVE = 0x0002
        SWP_NOZORDER = 0x0004
        SWP_NOACTIVATE = 0x0010
        SWP_SHOWWINDOW = 0x0040
        user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_uint]
        user32.SetWindowPos.restype = wintypes.BOOL
        flags = SWP_NOACTIVATE | SWP_SHOWWINDOW
        if insert_after is None:
            flags |= SWP_NOZORDER
            after = None
        elif insert_after is True or insert_after == -1:
            after = ctypes.c_void_p(-1)
        else:
            after = ctypes.c_void_p(-2)
        user32.SetWindowPos(ctypes.c_void_p(int(hwnd)), after, int(x), int(y),
                            int(w), int(h), flags)
    except Exception:
        pass


# ---------------- JS API 桥接 ----------------
class JsApi:
    """暴露给前端 window.pywebview.api.* 的桥接方法（在独立线程调用）。"""

    def __init__(self, app):
        self._app = app

    def ready(self):
        return self._app.api_ready()

    def get_state(self):
        return self._app.state_payload()

    def begin_drag(self):
        self._app.begin_drag()
        return True

    def begin_resize(self, zone):
        return bool(self._app.begin_resize(str(zone)))

    def reset_height(self):
        self._app.reset_height()
        return True

    def toggle_collapse(self):
        self._app.toggle_collapse()
        return True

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
        self._rect = None

        # 交互状态
        self.dragging = False
        self.resizing = None
        self.modal_open = False
        self.magnet_edge = None

        # 吸附 / 形态状态
        edge = self.backend.dock_edge
        self._is_docked = edge in DOCK_EDGES
        if self._is_docked:
            base = "probe" if self.backend.dock_display_mode == DOCK_MODE_PROBE else "peek"
            self.stage = base
            self._peek_size = ((PEEK_TOP_DEFAULT_W, PEEK_TOP_H) if edge == "top"
                               else (PEEK_SIDE_W, PEEK_SIDE_DEFAULT_H))
        else:
            self.stage = "card"
            self._peek_size = (PEEK_TOP_DEFAULT_W, PEEK_TOP_H)

        # 悬停计时状态
        self._inside_since = None
        self._expand_since = None
        self._collapse_since = None
        self._wake_since = None
        self._hover_lock = threading.Lock()

        self._log_path = os.path.join(core.APP_DIR, "debug.log")
        self._clamp_initial_card()
        self._create_window()

    # ------------------------------------------------------------------
    # 日志
    # ------------------------------------------------------------------
    def _log(self, msg):
        try:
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
    # 初始位置 / 几何
    # ------------------------------------------------------------------
    def _card_size(self):
        return int(self.backend.win_w), (HEADER_H if self.backend.collapsed
                                         else int(self.backend.win_h))

    def _clamp_card_pos(self, x, y):
        w, h = self._card_size()
        vx, vy, vw, vh = core.virtual_screen_bounds(None)
        x = int(x)
        y = int(y)
        if not (vx - w + 60 <= x <= vx + vw - 60 and vy <= y <= vy + vh - 40):
            x = vx + vw - w - 48
            y = vy + 72
        x = max(vx, min(x, max(vx, vx + vw - w)))
        y = max(vy, min(y, max(vy, vy + vh - h)))
        return int(x), int(y)

    def _clamp_initial_card(self):
        if self.backend.card_x is None or self.backend.card_y is None:
            vx, vy, vw, vh = core.virtual_screen_bounds(None)
            x, y = vx + vw - self.backend.win_w - 48, vy + 72
        else:
            x, y = self.backend.card_x, self.backend.card_y
        self.backend.card_x, self.backend.card_y = self._clamp_card_pos(x, y)

    def _monitor_for_card(self):
        w, h = self._card_size()
        return core.monitor_rects_at(self.backend.card_x + w / 2.0,
                                     self.backend.card_y + h / 2.0, None)

    def _normalize_offset(self, offset=None, mon=None):
        edge = self.backend.dock_edge
        if edge not in DOCK_EDGES:
            return 0
        if offset is None:
            offset = self.backend.dock_offset
        if mon is None:
            mon = self._monitor_for_card()
        l, t, r, b = mon["work"]
        cw, ch = self._card_size()
        if edge == "top":
            max_off = max(0, (r - l) - cw)
        else:
            max_off = max(0, (b - t) - ch)
        return max(0, min(int(round(offset)), max_off))

    def _docked_card_rect(self):
        edge = self.backend.dock_edge
        mon = self._monitor_for_card()
        l, t, r, b = mon["work"]
        cw, ch = self._card_size()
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
        l, t, r, b = mon["work"]
        pw, ph = self._peek_size
        cw, ch = self._card_size()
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
        pw, ph = self._peek_size
        px, py, _pw, _ph = self._peek_rect(mon)
        if edge == "top":
            return px, py, int(pw), PEEK_PROBE_THICK
        if edge == "left":
            return px, py, PEEK_PROBE_THICK, int(ph)
        return px + int(pw) - PEEK_PROBE_THICK, py, PEEK_PROBE_THICK, int(ph)

    def _stage_rect(self):
        if self.backend.dock_edge not in DOCK_EDGES:
            x, y = self.backend.card_x, self.backend.card_y
            cw, ch = self._card_size()
            return int(x), int(y), int(cw), int(ch)
        if self.stage == "card":
            return self._docked_card_rect()
        if self.stage == "probe":
            return self._probe_rect()
        return self._peek_rect()

    def _want_topmost(self):
        return True if self.backend.dock_edge in DOCK_EDGES else bool(self.backend.user_topmost)

    def _apply_stage_region(self, w, h):
        edge = self.backend.dock_edge
        if edge in DOCK_EDGES and self.stage == "peek":
            pts = core._peek_shape_points(w, h, edge, PEEK_RADIUS, steps=12)
            _set_window_region_poly(self.hwnd, pts)
            _set_dwm_corner(self.hwnd, 1)
        elif edge in DOCK_EDGES and self.stage == "probe":
            r = max(4, min(6, PEEK_PROBE_THICK // 2))
            pts = core._peek_shape_points(w, h, edge, r, steps=8)
            _set_window_region_poly(self.hwnd, pts)
            _set_dwm_corner(self.hwnd, 1)
        else:
            # 主卡片不使用 Window Region（交由 DWM 原生圆角），彻底避免 resize 后旧 Region 残留黑缝
            _clear_window_region(self.hwnd)
            _set_dwm_corner(self.hwnd, 2)
        # 每次尺寸 / 吸附形态变化后强制保持深色非客户区，避免 DWM 回落浅色 Caption
        _dwm_set_int(self.hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, 1)

    def _sync_child_bounds(self, w, h):
        """把 WebView2 子窗口显式铺满当前客户区，杜绝旧宽度残影 / 右侧黑缝。"""
        if self.wv_hwnd:
            _move_window_child(self.wv_hwnd, 0, 0, int(w), int(h))

    def _apply_geometry(self, save=False):
        if not self.hwnd:
            return
        x, y, w, h = self._stage_rect()
        want_top = self._want_topmost()
        if self._is_topmost is None or bool(self._is_topmost) != bool(want_top):
            _set_window_rect(self.hwnd, x, y, w, h, insert_after=bool(want_top))
            self._is_topmost = bool(want_top)
        else:
            _set_window_rect(self.hwnd, x, y, w, h, insert_after=None)
        self._rect = (int(x), int(y), int(w), int(h))
        self._sync_child_bounds(w, h)
        self._apply_stage_region(w, h)
        _invalidate_hwnd(self.wv_hwnd)
        self._dirty = True
        if save:
            self.backend.persist()

    def _strip_stage(self):
        return self.backend.dock_edge in DOCK_EDGES and self.stage in ("peek", "probe")

    def _apply_native_material(self):
        """按当前材质启用 / 关闭真实毛玻璃（WCA 纯黑低透 Acrylic vs ACCENT_DISABLED）。"""
        if not self.hwnd:
            return
        if self.hwnd != self._dwm_inited_hwnd:
            _init_dwm_attrs(self.hwnd, 1 if self._strip_stage() else 2)
            self._dwm_inited_hwnd = self.hwnd
        corner = 1 if self._strip_stage() else 2
        if self.backend.material_mode == core.MATERIAL_LIQUID:
            self._acrylic_ok = bool(_apply_dwm_glass(self.hwnd, True, corner))
        else:
            _apply_dwm_glass(self.hwnd, False, corner)
            self._acrylic_ok = False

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
        x, y, w, h = self._initial_rect()
        self._rect = (int(x), int(y), int(w), int(h))
        icon = ICON_FILE if os.path.isfile(ICON_FILE) else None
        self.window = webview.create_window(
            APP_TITLE,
            url=self.ui_file,
            js_api=JsApi(self),
            width=int(w), height=int(h), x=int(x), y=int(y),
            frameless=True, transparent=True, resizable=False,
            shadow=False,
            on_top=bool(self._want_topmost()),
            text_select=False, zoomable=False, draggable=False,
            min_size=(1, 1),
        )
        self.window.events.before_show += self._on_before_show
        self.window.events.loaded += self._on_loaded
        self.window.events.closing += self._on_closing
        self.window.events.closed += self._on_closed
        self._icon_path = icon

    def _on_before_show(self, window):
        """GUI 线程同步回调：在窗口首次显示前完成透明 WebView2 + 黑色窗体底 + DWM Acrylic。"""
        try:
            from System.Drawing import Color, Size
            from System.Windows.Forms import FormBorderStyle, DockStyle
            form = window.native
            self.form = form
            self.hwnd = form.Handle.ToInt32()
            # 始终无边框 + WebView2 Dock=Fill 严格铺满窗口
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
            # 允许灵动岛（36px）/ 探头（10px）/ 侧边 HUD（62px）等极小窗口尺寸
            try:
                form.MinimumSize = Size(1, 1)
            except Exception:
                pass
            # 宿主 Form 开启透明背景支持（避免把毛玻璃抠成实色/锯齿）
            try:
                from System.Windows.Forms import ControlStyles
                from System.Reflection import BindingFlags
                mi = form.GetType().GetMethod(
                    "SetStyle", BindingFlags.Instance | BindingFlags.NonPublic)
                if mi is not None:
                    mi.Invoke(form, [ControlStyles.SupportsTransparentBackColor, True])
            except Exception:
                pass
            # WebView2 背景必须为 ARGB(0,0,0,0) 透明黑；Form 底为黑色以透出毛玻璃
            form.BackColor = Color.FromArgb(0, 0, 0)
            form.webview.DefaultBackgroundColor = Color.FromArgb(0, 0, 0, 0)
            want_top = bool(self._want_topmost())
            form.TopMost = want_top
            self._is_topmost = want_top
            _init_dwm_attrs(self.hwnd, 1 if self._strip_stage() else 2)
            self._dwm_inited_hwnd = self.hwnd
            self._apply_native_material()
            x, y, w, h = self._rect
            self._sync_child_bounds(w, h)
            self._apply_stage_region(w, h)
        except Exception:
            self._log_exc("before_show")

    def _ensure_transparent_host(self):
        """WebView2 初始化完成后再次锁定：无边框、Dock=Fill、透明背景 ARGB(0,0,0,0)。"""
        form = self.form
        if form is None:
            return
        try:
            from System import Action

            def apply():
                try:
                    from System.Drawing import Color
                    from System.Windows.Forms import FormBorderStyle, DockStyle
                    form.FormBorderStyle = getattr(FormBorderStyle, "None")
                    form.webview.Dock = DockStyle.Fill
                    form.BackColor = Color.FromArgb(0, 0, 0)
                    form.webview.DefaultBackgroundColor = Color.FromArgb(0, 0, 0, 0)
                except Exception:
                    pass

            form.Invoke(Action(apply))
            try:
                self.wv_hwnd = form.webview.Handle.ToInt32()
            except Exception:
                pass
        except Exception:
            pass

    def _on_loaded(self, window):
        """页面加载完成（独立线程）：再次锁定 WebView2 透明通道并同步毛玻璃与几何。"""
        try:
            if self.form is None and getattr(window, "native", None) is not None:
                self.form = window.native
            if self.hwnd is None and self.form is not None:
                self.hwnd = self.form.Handle.ToInt32()
            self._ensure_transparent_host()
            self._apply_native_material()
            self._apply_geometry()
            self._start_ticker()
        except Exception:
            self._log_exc("loaded")

    def _on_closing(self):
        self.closing = True
        try:
            self.backend.persist()
        except Exception:
            pass
        return True

    def _on_closed(self):
        self.closing = True

    # ------------------------------------------------------------------
    # 状态推送 / 主循环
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
            "acrylic": bool(self._acrylic_ok),
            "dragging": bool(self.dragging),
            "resizing": bool(self.resizing),
            "modal": bool(self.modal_open),
            "dock_size": [int(self._peek_size[0]), int(self._peek_size[1])],
        }

    def state_payload(self):
        snap = self.backend.snapshot()
        snap["window_state"] = self._window_state()
        snap["settings"] = self.backend.get_settings()
        return snap

    def api_ready(self):
        self._page_ready = True
        self._dirty = False
        return self.state_payload()

    def _push_state(self):
        if not self._page_ready or self.window is None:
            return
        try:
            payload = self.state_payload()
            js = "window.__qtApply && window.__qtApply(%s)" % json.dumps(
                payload, ensure_ascii=False)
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
    # 三向边缘吸附：悬停展开 / 收起状态机
    # ------------------------------------------------------------------
    def _reset_hover_timers(self):
        with self._hover_lock:
            self._inside_since = None
            self._expand_since = None
            self._collapse_since = None
            self._wake_since = None

    def _pointer_inside(self, rect):
        pos = _get_cursor_pos()
        if not pos or not rect:
            return False
        x, y, w, h = rect
        return x <= pos[0] < x + w and y <= pos[1] < y + h

    def _pointer_inside_hover_zone(self):
        cur = _get_window_rect(self.hwnd) if self.hwnd else self._rect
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
        # stage == "peek"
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
        self.modal_open = bool(opened)
        if opened:
            self._reset_hover_timers()
            if self.backend.dock_edge in DOCK_EDGES and self.stage != "card":
                self.expand_to_card()
        else:
            self._reset_hover_timers()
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
            nw = max(core.PEEK_TOP_MIN_W, min(1600, int(round(w))))
            nh = PEEK_TOP_H
        else:
            nw = PEEK_SIDE_W
            nh = max(240, min(1000, int(round(h))))
        with self._lock:
            if (nw, nh) == self._peek_size:
                return
            self._peek_size = (nw, nh)
        if self.stage in ("peek", "probe") and not self.dragging:
            self._apply_geometry()
        self._dirty = True

    # ------------------------------------------------------------------
    # 标题栏拖拽 / 预览条直接拖动（Win32 原生全局鼠标跟随）
    # ------------------------------------------------------------------
    def begin_drag(self):
        if self.dragging or self.resizing is not None or self.hwnd is None:
            return
        self.dragging = True
        self._reset_hover_timers()
        threading.Thread(target=self._drag_loop, daemon=True, name="qt-drag").start()

    def _store_dock_offset_from_window(self, wx, wy, ww, wh, edge, mon):
        l, t, r, b = mon["work"]
        cw, ch = self._card_size()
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
            start_pt = _get_cursor_pos()
            rect = _get_window_rect(hwnd)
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
            orig_mon = core.monitor_rects_at(
                x0 + w0 / 2.0, y0 + h0 / 2.0, None) if docked else None

            while True:
                down = _mouse_down()
                if not down:
                    break
                pt = _get_cursor_pos()
                if pt is None:
                    break
                cx, cy = pt
                dx, dy = cx - cx0, cy - cy0
                if not moved and (abs(dx) > 3 or abs(dy) > 3):
                    moved = True
                if not moved:
                    time.sleep(0.008)
                    continue

                # ---- 吸附态预览条 / 探头直接拖动：沿边滑动，向内 >36px 挣脱 ----
                if docked and not detached and stage0 in ("peek", "probe"):
                    edge = edge0
                    mon = core.monitor_rects_at(wx + w0 / 2.0, wy + h0 / 2.0, None)
                    l, t, r, b = mon["work"]
                    inward = dy if edge == "top" else (dx if edge == "left" else -dx)
                    if inward > DOCK_UNDOCK_DIST:
                        cw, ch = self._card_size()
                        nxp = int(cx - cw / 2.0)
                        nyp = int(cy - 18)
                        nxp = max(l, min(nxp, max(l, r - cw)))
                        nyp = max(t, min(nyp, max(t, b - ch)))
                        with self._lock:
                            self.backend.dock_edge = "none"
                            self.backend.card_x, self.backend.card_y = nxp, nyp
                            self.stage = "card"
                            self.magnet_edge = None
                        docked = False
                        detached = True
                        x0, y0, w0, h0 = nxp, nyp, cw, ch
                        wx, wy = nxp, nyp
                        cx0, cy0 = cx, cy
                        self._set_rect_live(nxp, nyp, cw, ch, self.backend.topmost_effective())
                        self._apply_stage_region(cw, ch)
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
                    if not down:
                        break
                    time.sleep(0.008)
                    continue

                # ---- 吸附态展开卡片拖动：向内 >36px 脱离，否则贴边滑动 ----
                if docked and not detached and stage0 == "card":
                    edge = edge0
                    cw, ch = self._card_size()
                    mon = orig_mon
                    l, t, r, b = mon["work"]
                    cand_x = x0 + dx
                    cand_y = y0 + dy
                    inward = ((cand_y - t) if edge == "top" else
                              ((cand_x - l) if edge == "left" else (r - (cand_x + cw))))
                    if inward > DOCK_UNDOCK_DIST:
                        nxp = max(l, min(int(round(cand_x)), max(l, r - cw)))
                        nyp = max(t, min(int(round(cand_y)), max(t, b - ch)))
                        with self._lock:
                            self.backend.dock_edge = "none"
                            self.backend.card_x, self.backend.card_y = nxp, nyp
                            self.stage = "card"
                            self.magnet_edge = None
                        docked = False
                        detached = True
                        x0, y0, w0, h0 = nxp, nyp, cw, ch
                        wx, wy = nxp, nyp
                        cx0, cy0 = cx, cy
                        self._set_rect_live(nxp, nyp, cw, ch, self.backend.topmost_effective())
                        self._apply_stage_region(cw, ch)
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
                    if not down:
                        break
                    time.sleep(0.008)
                    continue

                # ---- 自由拖动（含普通卡片 / 已挣脱吸附） ----
                cand_x = x0 + dx
                cand_y = y0 + dy
                mon = core.monitor_rects_at(cand_x + w0 / 2.0, cand_y + h0 / 2.0, None)
                l, t, r, b = mon["work"]
                allow_snap = bool(self.backend.dock_auto_snap)
                if allow_snap:
                    if snapped is not None:
                        if snapped == "top":
                            esc = cy - snap_cy
                        elif snapped == "left":
                            esc = cx - snap_cx
                        else:
                            esc = snap_cx - cx
                        if esc > DOCK_UNDOCK_DIST:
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
                        if d_near <= DOCK_SNAP_DIST:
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
                if not down:
                    break
                time.sleep(0.008)

            # ---------------- 松手结算 ----------------
            if not moved:
                # 纯点击：单击吸附态灵动岛 / 探头展开完整仪表盘
                if docked and stage0 in ("peek", "probe"):
                    self.expand_to_card()
                return
            if snapped is not None and snap_work is not None:
                edge = snapped
                sl, st, sr, sb = snap_work["work"]
                cw, ch = self._card_size()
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
                # 仍处于吸附态（沿边滑动 / 轻微移动）
                edge = edge0
                mon = orig_mon
                self._store_dock_offset_from_window(wx, wy, w0, h0, edge, mon)
                with self._lock:
                    self.stage = stage0
                self._apply_geometry()
                self.backend.persist()
            else:
                # 自由卡片落点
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
                if self._page_ready and self.window is not None:
                    self.window.evaluate_js("window.__qtDragEnd && window.__qtDragEnd()")
            except Exception:
                pass

    def _set_rect_live(self, x, y, w, h, topmost):
        want_top = bool(topmost)
        if self._is_topmost is None or bool(self._is_topmost) != want_top:
            _set_window_rect(self.hwnd, x, y, w, h, insert_after=want_top)
            self._is_topmost = want_top
        else:
            _set_window_rect(self.hwnd, x, y, w, h, insert_after=None)
        self._rect = (int(x), int(y), int(w), int(h))
        self._sync_child_bounds(w, h)

    # ------------------------------------------------------------------
    # 八方向缩放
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
        threading.Thread(target=self._resize_loop, args=(zone,), daemon=True,
                         name="qt-resize").start()
        return True

    def _resize_loop(self, zone):
        hwnd = self.hwnd
        try:
            start_pt = _get_cursor_pos()
            rect = _get_window_rect(hwnd)
            if not start_pt or not rect:
                return
            cx0, cy0 = start_pt
            x0, y0, w0, h0 = rect
            nx, ny, nw, nh = x0, y0, w0, h0
            # 以发起缩放时的窗口定位为基准，避免每帧累计误差
            right_edge = x0 + w0
            bottom_edge = y0 + h0
            while True:
                if not _mouse_down():
                    break
                pt = _get_cursor_pos()
                if pt is not None:
                    dx = pt[0] - cx0
                    dy = pt[1] - cy0
                    if "w" in zone:
                        nx = min(max(x0 + dx, right_edge - WIN_MAX_W), right_edge - WIN_MIN_W)
                        nw = right_edge - nx
                    elif "e" in zone:
                        nx = x0
                        nw = min(max(w0 + dx, WIN_MIN_W), WIN_MAX_W)
                    else:
                        nx, nw = x0, w0
                    if "n" in zone:
                        ny = min(max(y0 + dy, bottom_edge - WIN_MAX_H), bottom_edge - WIN_MIN_H)
                        nh = bottom_edge - ny
                    elif "s" in zone:
                        ny = y0
                        nh = min(max(h0 + dy, WIN_MIN_H), WIN_MAX_H)
                    else:
                        ny, nh = y0, h0
                    if (nx, ny, nw, nh) != (self._rect or (x0, y0, w0, h0)):
                        self._set_rect_live(nx, ny, nw, nh, self.backend.user_topmost)
                        self._dirty = True
                time.sleep(0.008)
            # 落盘最终尺寸与位置
            with self._lock:
                self.backend.win_w = int(nw)
                self.backend.win_h = int(nh)
                self.backend.card_x = int(nx)
                self.backend.card_y = int(ny)
            self.backend.persist()
            self._apply_stage_region(nw, nh)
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
            old_topmost = self.backend.topmost_effective()
            if self.stage == "card" and old_edge not in DOCK_EDGES and self._rect:
                # 自由卡片：记录当前真实位置用于推导吸附偏移
                self.backend.card_x, self.backend.card_y = self._rect[0], self._rect[1]
            self.backend.update_settings(payload)
            new_edge = self.backend.dock_edge
            with self._lock:
                if new_edge in DOCK_EDGES:
                    if old_edge not in DOCK_EDGES:
                        cw, ch = self._card_size()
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
                    else:
                        self.stage = "card"
            self._reset_hover_timers()
            if self.backend.material_mode != old_material:
                self._apply_native_material()
            self._apply_geometry()
            self.backend.persist()
            self._dirty = True
            return self.state_payload()
        except Exception:
            self._log_exc("save_settings")
            return self.state_payload()

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def request_close(self):
        def _close():
            self.closing = True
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
    app = LiquidGlassApp()
    app.start()


if __name__ == "__main__":
    main()
