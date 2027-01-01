# -*- coding: utf-8 -*-
"""Win32 原生能力统一封装：多显示器 / DPI / DWM Acrylic / Region / 任务栏显隐 / 单实例 / 开机自启。"""

import ctypes
import os
import sys
from ctypes import wintypes

from .config import APP_DIR, AUTOSTART_APP_NAME, SINGLE_INSTANCE_MUTEX

# Windows 真·液态玻璃：纯黑低透 tint ARGB 0x3005070c（RGB #05070c / α 0x30 → WCA 内部按 ABGR 编码）
ACRYLIC_TINT_RGB = (0x05, 0x07, 0x0C)
ACRYLIC_TINT_ALPHA = 0x30
ACRYLIC_ACCENT_FLAGS = 0
CARD_RADIUS = 14

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_SYSTEMBACKDROP_TYPE = 38
DWMSBT_NONE = 1

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
SW_RESTORE = 9
SW_SHOW = 5
ERROR_ALREADY_EXISTS = 183

RUN_REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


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


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


# ---------------- 多显示器 & 虚拟桌面 ----------------
def virtual_screen_bounds(root=None):
    """虚拟桌面范围（含所有显示器）：(vx, vy, vw, vh)。"""
    if sys.platform == "win32":
        try:
            u = ctypes.windll.user32
            vx, vy = u.GetSystemMetrics(76), u.GetSystemMetrics(77)
            vw, vh = u.GetSystemMetrics(78), u.GetSystemMetrics(79)
            if vw > 1 and vh > 1:
                return vx, vy, vw, vh
        except Exception:
            pass
    if root is not None:
        try:
            vx, vy = root.winfo_vrootx(), root.winfo_vrooty()
            vw, vh = root.winfo_vrootwidth(), root.winfo_vrootheight()
            if vw > 1 and vh > 1:
                return vx, vy, vw, vh
        except Exception:
            pass
        try:
            return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()
        except Exception:
            pass
    return 0, 0, 1920, 1080


def monitor_rects_at(x, y, root=None):
    """返回屏幕物理坐标 (x, y) 所在显示器的边界：{"monitor": (l,t,r,b), "work": (l,t,r,b)}。"""
    if sys.platform == "win32":
        try:
            user32 = ctypes.windll.user32
            user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
            user32.MonitorFromPoint.restype = ctypes.c_void_p
            user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MONITORINFO)]
            user32.GetMonitorInfoW.restype = wintypes.BOOL
            hmon = user32.MonitorFromPoint(
                wintypes.POINT(int(round(x)), int(round(y))), 2)
            if hmon:
                mi = _MONITORINFO()
                mi.cbSize = ctypes.sizeof(_MONITORINFO)
                if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                    mon = (int(mi.rcMonitor.left), int(mi.rcMonitor.top),
                           int(mi.rcMonitor.right), int(mi.rcMonitor.bottom))
                    work = (int(mi.rcWork.left), int(mi.rcWork.top),
                            int(mi.rcWork.right), int(mi.rcWork.bottom))
                    if work[2] - work[0] > 1 and work[3] - work[1] > 1:
                        return {"monitor": mon, "work": work}
        except Exception:
            pass
    vx, vy, vw, vh = virtual_screen_bounds(root)
    fallback = (int(vx), int(vy), int(vx + vw), int(vy + vh))
    return {"monitor": fallback, "work": fallback}


# ---------------- 高 DPI 缩放因子 ----------------
def dpi_scale_for_hwnd(hwnd):
    """按窗口所在显示器返回 DPI 缩放比（96 DPI = 1.0）。"""
    if sys.platform != "win32" or not hwnd:
        return 1.0
    try:
        user32 = ctypes.windll.user32
        fn = getattr(user32, "GetDpiForWindow", None)
        if fn is not None:
            fn.argtypes = [ctypes.c_void_p]
            fn.restype = ctypes.c_uint
            dpi = int(fn(ctypes.c_void_p(int(hwnd))))
            if dpi >= 48:
                return max(0.5, float(dpi) / 96.0)
    except Exception:
        pass
    return 1.0


def dpi_scale_for_point(x, y):
    """按屏幕物理坐标 (x, y) 所在显示器返回 DPI 缩放比（96 DPI = 1.0）。"""
    if sys.platform != "win32":
        return 1.0
    try:
        user32 = ctypes.windll.user32
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        user32.MonitorFromPoint.restype = ctypes.c_void_p
        hmon = user32.MonitorFromPoint(
            wintypes.POINT(int(round(x)), int(round(y))), 2)
        if hmon:
            shcore = ctypes.windll.shcore
            shcore.GetDpiForMonitor.argtypes = [
                ctypes.c_void_p, ctypes.c_int,
                ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)]
            shcore.GetDpiForMonitor.restype = ctypes.c_long
            dx, dy = ctypes.c_uint(), ctypes.c_uint()
            if int(shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dx), ctypes.byref(dy))) == 0:
                if dx.value >= 48:
                    return max(0.5, float(dx.value) / 96.0)
    except Exception:
        pass
    return 1.0


# ---------------- DWM / Acrylic / Region ----------------
def dwm_set_int(hwnd, attr, value):
    """DwmSetWindowAttribute 整型属性封装；成功返回 True。"""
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


def init_dwm_attrs(hwnd, corner=2):
    """一次性初始化 DWM 属性：强制深色、圆角，关闭 Win11 系统 backdrop。"""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        dwm_set_int(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_NONE)
        dwm_set_int(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, 1)
        dwm_set_int(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, int(corner))
    except Exception:
        pass


def set_acrylic(hwnd, enabled, alpha=ACRYLIC_TINT_ALPHA, rgb=ACRYLIC_TINT_RGB, flags=0):
    """Win32 WCA Acrylic 开关（GradientColor 编码为 ABGR）。"""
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


def apply_dwm_glass(hwnd, enabled, corner=2):
    """按材质开关真实毛玻璃：液态玻璃 = 纯黑低透 WCA Acrylic；哑光 = ACCENT_DISABLED。"""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        dwm_set_int(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_NONE)
        dwm_set_int(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, 1)
        dwm_set_int(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, int(corner))
        if not enabled:
            set_acrylic(hwnd, False)
            return False
        return bool(set_acrylic(hwnd, True, ACRYLIC_TINT_ALPHA, ACRYLIC_TINT_RGB,
                                flags=ACRYLIC_ACCENT_FLAGS))
    except Exception:
        return False


def set_dwm_corner(hwnd, pref=2):
    """DWMWA_WINDOW_CORNER_PREFERENCE：2=ROUND，1=DONOTROUND。"""
    dwm_set_int(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, int(pref))


def set_window_region_poly(hwnd, pts):
    """设置多边形窗口裁剪区域；SetWindowRgn 失败时释放 hrgn 防止 GDI 句柄泄漏。"""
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
        gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
        gdi32.DeleteObject.restype = wintypes.BOOL
        user32.SetWindowRgn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL]
        user32.SetWindowRgn.restype = ctypes.c_int
        hrgn = gdi32.CreatePolygonRgn(arr, len(pts), 2)
        if hrgn:
            ok = user32.SetWindowRgn(ctypes.c_void_p(int(hwnd)), ctypes.c_void_p(hrgn), True)
            if not ok:
                gdi32.DeleteObject(ctypes.c_void_p(hrgn))
    except Exception:
        pass


def set_window_region_round(hwnd, w, h, radius=CARD_RADIUS):
    """设置圆角矩形窗口裁剪区域；SetWindowRgn 失败时释放 hrgn。"""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        gdi32 = ctypes.windll.gdi32
        user32 = ctypes.windll.user32
        gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                             ctypes.c_int, ctypes.c_int, ctypes.c_int]
        gdi32.CreateRoundRectRgn.restype = ctypes.c_void_p
        gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
        gdi32.DeleteObject.restype = wintypes.BOOL
        user32.SetWindowRgn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL]
        user32.SetWindowRgn.restype = ctypes.c_int
        d = int(round(radius * 2))
        hrgn = gdi32.CreateRoundRectRgn(0, 0, int(w) + 1, int(h) + 1, d, d)
        if hrgn:
            ok = user32.SetWindowRgn(ctypes.c_void_p(int(hwnd)), ctypes.c_void_p(hrgn), True)
            if not ok:
                gdi32.DeleteObject(ctypes.c_void_p(hrgn))
    except Exception:
        pass


def clear_window_region(hwnd):
    if sys.platform != "win32" or not hwnd:
        return
    try:
        user32 = ctypes.windll.user32
        user32.SetWindowRgn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL]
        user32.SetWindowRgn.restype = ctypes.c_int
        user32.SetWindowRgn(ctypes.c_void_p(int(hwnd)), None, True)
    except Exception:
        pass


# ---------------- 窗口与鼠标操作 ----------------
def get_cursor_pos():
    if sys.platform != "win32":
        return None
    try:
        pt = _POINT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
    except Exception:
        pass
    return None


def get_window_rect(hwnd):
    if sys.platform != "win32" or not hwnd:
        return None
    try:
        r = _RECT()
        if ctypes.windll.user32.GetWindowRect(ctypes.c_void_p(int(hwnd)), ctypes.byref(r)):
            return int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top)
    except Exception:
        pass
    return None


def mouse_down():
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)
    except Exception:
        return False


def set_window_rect(hwnd, x, y, w, h, insert_after=None, show=True, frame_changed=False):
    """SetWindowPos 封装：insert_after 为 None 保持 Z 序，True/-1 置顶，False/-2 取消置顶。"""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        user32 = ctypes.windll.user32
        SWP_NOZORDER = 0x0004
        SWP_NOACTIVATE = 0x0010
        SWP_FRAMECHANGED = 0x0020
        SWP_SHOWWINDOW = 0x0040
        user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_uint]
        user32.SetWindowPos.restype = wintypes.BOOL
        flags = SWP_NOACTIVATE
        if show:
            flags |= SWP_SHOWWINDOW
        if frame_changed:
            flags |= SWP_FRAMECHANGED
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


def move_window_child(hwnd, x, y, w, h):
    """显式把 WebView2 子窗口铺满当前窗口精确尺寸。"""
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


def invalidate_hwnd(hwnd):
    if sys.platform != "win32" or not hwnd:
        return
    try:
        fn = ctypes.windll.user32.InvalidateRect
        fn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL]
        fn(ctypes.c_void_p(int(hwnd)), None, True)
    except Exception:
        pass


def _get_window_long_ptr(hwnd, index):
    user32 = ctypes.windll.user32
    fn = getattr(user32, "GetWindowLongPtrW", None)
    if fn is not None:
        fn.argtypes = [ctypes.c_void_p, ctypes.c_int]
        fn.restype = ctypes.c_ssize_t
        return int(fn(ctypes.c_void_p(int(hwnd)), int(index)))
    fn = user32.GetWindowLongW
    fn.argtypes = [ctypes.c_void_p, ctypes.c_int]
    fn.restype = ctypes.c_long
    return int(fn(ctypes.c_void_p(int(hwnd)), int(index)))


def _set_window_long_ptr(hwnd, index, value):
    user32 = ctypes.windll.user32
    fn = getattr(user32, "SetWindowLongPtrW", None)
    if fn is not None:
        fn.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
        fn.restype = ctypes.c_ssize_t
        return int(fn(ctypes.c_void_p(int(hwnd)), int(index), int(value)))
    fn = user32.SetWindowLongW
    fn.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
    fn.restype = ctypes.c_long
    return int(fn(ctypes.c_void_p(int(hwnd)), int(index), int(value)))


def set_toolwindow_style(hwnd, hide_taskbar):
    """安全切换任务栏显隐（WS_EX_TOOLWINDOW / WS_EX_APPWINDOW），不触发 WinForms RecreateHandle。"""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
        user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        ex = _get_window_long_ptr(hwnd, GWL_EXSTYLE)
        if hide_taskbar:
            new_ex = (ex | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
        else:
            new_ex = (ex & ~WS_EX_TOOLWINDOW) | WS_EX_APPWINDOW
        if new_ex == ex:
            return True
        was_visible = bool(user32.IsWindowVisible(ctypes.c_void_p(int(hwnd))))
        if was_visible:
            user32.ShowWindow(ctypes.c_void_p(int(hwnd)), SW_HIDE)
        _set_window_long_ptr(hwnd, GWL_EXSTYLE, new_ex)
        if was_visible:
            user32.ShowWindow(ctypes.c_void_p(int(hwnd)), SW_SHOWNOACTIVATE)
        return True
    except Exception:
        return False


# ---------------- 单实例互斥锁 ----------------
class SingleInstanceGuard:
    """Win32 命名互斥锁，防止双击多次开启多个看板实例争抢 data.json。"""

    def __init__(self, name=SINGLE_INSTANCE_MUTEX):
        self.name = name
        self.handle = None
        self.acquired = False
        if sys.platform != "win32":
            self.acquired = True
            return
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, ctypes.c_wchar_p]
            kernel32.CreateMutexW.restype = ctypes.c_void_p
            kernel32.GetLastError.restype = wintypes.DWORD
            h = kernel32.CreateMutexW(None, False, self.name)
            if not h:
                self.acquired = True
                return
            self.handle = h
            self.acquired = (int(kernel32.GetLastError()) != ERROR_ALREADY_EXISTS)
        except Exception:
            self.acquired = True

    def release(self):
        if self.handle and sys.platform == "win32":
            try:
                kernel32 = ctypes.windll.kernel32
                kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
                kernel32.CloseHandle(ctypes.c_void_p(self.handle))
            except Exception:
                pass
            self.handle = None
            self.acquired = False


def focus_existing_window(title):
    """尝试找到并唤醒已运行的看板窗口。"""
    if sys.platform != "win32" or not title:
        return False
    try:
        user32 = ctypes.windll.user32
        user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        user32.FindWindowW.restype = ctypes.c_void_p
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        hwnd = user32.FindWindowW(None, title)
        if not hwnd:
            return False
        user32.ShowWindow(ctypes.c_void_p(hwnd), SW_SHOW)
        user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
        return True
    except Exception:
        return False


# ---------------- 开机自启动（HKCU Run） ----------------
def default_autostart_command():
    """生成开机自启动命令：打包态为 exe，源码态优先 pythonw main.py。"""
    if getattr(sys, "frozen", False):
        return '"%s"' % sys.executable
    py_exe = sys.executable
    py_dir = os.path.dirname(py_exe)
    pythonw = os.path.join(py_dir, "pythonw.exe")
    if os.path.isfile(pythonw):
        py_exe = pythonw
    entry = os.path.join(APP_DIR, "main.py")
    return '"%s" "%s"' % (py_exe, entry)


def get_autostart_enabled(app_name=AUTOSTART_APP_NAME):
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_KEY, 0, winreg.KEY_READ) as key:
            val, _typ = winreg.QueryValueEx(key, app_name)
            return bool(str(val or "").strip())
    except OSError:
        return False
    except Exception:
        return False


def set_autostart_enabled(enabled, app_name=AUTOSTART_APP_NAME, command=None):
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                cmd = command or default_autostart_command()
                winreg.SetValueEx(key, app_name, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, app_name)
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        return False
