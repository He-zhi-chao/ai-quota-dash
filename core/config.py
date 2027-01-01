# -*- coding: utf-8 -*-
"""核心共享配置、常量、颜色/几何工具与 data.json 原子读写（无 GUI 依赖）。"""

import json
import math
import os
import sys
import threading
from datetime import datetime, timedelta

# ---------------- 路径配置 ----------------
# 兼容源码运行与 PyInstaller 单文件打包：打包后 data.json 保存在 exe 同目录
if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(sys.executable)
    RESOURCE_DIR = getattr(sys, "_MEIPASS", APP_DIR)
else:
    APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    RESOURCE_DIR = APP_DIR

DATA_FILE = os.path.join(APP_DIR, "data.json")
ICON_FILE = os.path.join(RESOURCE_DIR, "app.ico")
HOME_DIR = os.path.expanduser("~")
APPDATA_DIR = os.environ.get("APPDATA") or os.path.join(HOME_DIR, "AppData", "Roaming")
LOCALAPPDATA_DIR = os.environ.get("LOCALAPPDATA") or os.path.join(HOME_DIR, "AppData", "Local")

APP_TITLE = "仪表盘"
AUTOSTART_APP_NAME = "AIQuotaDashboard"
SINGLE_INSTANCE_MUTEX = "Local\\AIQuotaDashboard_SingleInstance_v2"

# ---------------- 配色 ----------------
BG = "#14171d"
HEADER_BG = "#171b22"
CARD_BG = "#1d222b"
CARD_HOVER = "#242b36"
CARD_BORDER = "#2f3848"
TRACK_BG = "#2b3444"
RING_TRACK = "#27303f"
BAR_TRACK = "#212a38"
BAR_TICK_COLOR = "#141920"
BAR_TICK_ALPHA = 138
TEXT_MAIN = "#f0f4f9"
TEXT_SUB = "#a1adbd"
TEXT_DIM = "#7f8a9b"
GREEN = "#2fd17e"
GREEN_TEXT = "#48db8e"
YELLOW = "#fbbf24"
YELLOW_TEXT = "#fcd34d"
ORANGE = "#ff9f4d"
ORANGE_TEXT = "#ffb366"
RED = "#ff5a5f"
RED_TEXT = "#ff7075"
SAFE_BAR = "#3cb8f5"
SAFE_TEXT = "#7dd3fc"
BADGE_GREEN = "#43d185"
BADGE_GREEN_BORDER = "#24b56a"
RING_LABEL = "#9aa6b8"
HEADER_ICON = "#9aa7b8"
ACCENT = "#4c8dff"
BORDER = "#2c3545"
INPUT_BG = "#242a34"

# ---------------- 窗口尺寸（逻辑像素 / 96 DPI） ----------------
WIN_W = 476
WIN_MIN_W = 420
WIN_MAX_W = 720
WIN_DEFAULT_H = 430
WIN_MIN_H = 300
WIN_MAX_H = 900
HEADER_H = 42

# ---------------- 屏幕三向边缘吸附 + 悬停展开预览条 ----------------
DOCK_EDGES = ("top", "left", "right")
DOCK_SNAP_DIST = 24
DOCK_UNDOCK_DIST = 36
DOCK_MAGNET_BREAK_DIST = DOCK_UNDOCK_DIST
DOCK_EXPAND_DELAY_MS = 180
DOCK_PROBE_WAKE_MS = 100
DOCK_PEEK_EXPAND_MS = 240
DOCK_COLLAPSE_DELAY_MS = 350
DOCK_POLL_MS = 50
DOCK_ANIM_MS = 140
DOCK_ANIM_TICK_MS = 16
DOCK_ANIM_ALPHA = 0.78
DOCK_BOUNDARY_ALPHA = 0.55
DOCK_SLIDE_DIST = 28
DOCK_RETRACT_DIST = 16
PEEK_PROBE_THICK = 10
PEEK_PROBE_ALPHA = 0.75
DOCK_MODE_ISLAND = "island"
DOCK_MODE_PROBE = "probe"
DOCK_DISPLAY_MODES = (DOCK_MODE_ISLAND, DOCK_MODE_PROBE)

# ---------------- 界面材质：经典哑光 / 液态玻璃 ----------------
MATERIAL_MATTE = "matte"
MATERIAL_LIQUID = "liquid"
MATERIAL_MODES = (MATERIAL_MATTE, MATERIAL_LIQUID)
MATERIAL_DEFAULT = MATERIAL_LIQUID
GLASS_APPEARANCE_VERSION = 2
GLASS_OPACITY_MIN = 75
GLASS_OPACITY_MAX = 98
GLASS_OPACITY_DEFAULT = 93
GLASS_TINT_RGB = (0x08, 0x0B, 0x10)
GLASS_PANEL_RADIUS = 8
GLASS_SHEEN_MAX_ALPHA = 0.0
GLASS_DRAG_ALPHA = 0.92
GLASS_CARD_HIGHLIGHT_ALPHA = 0.14
GLASS_CARD_BG = "#111620"
GLASS_CARD_OFFLINE_BG = "#0b0f16"
GLASS_CARD_HOVER = "#151d2a"
GLASS_CARD_BORDER = "#1b2532"
GLASS_CARD_BORDER_HOVER = "#283548"
GLASS_RIM_WIDTH = 1.0

PEEK_TOP_H = 62
PEEK_TOP_MIN_W = 500
PEEK_TOP_MAX_W = 660
PEEK_SIDE_W = 72
PEEK_SIDE_DEFAULT_H = 496
PEEK_RADIUS = 14

RING_ORDER = ("Codex", "Antigravity", "ZCode")
UNITS = ["小时", "天", "周", "月"]
UNIT_HOURS = {"小时": 1, "天": 24, "周": 168}
PALETTE = ["#58a6ff", "#10a37f", "#a371f7", "#ec6cb9",
           "#f0883e", "#e3b341", "#3fb950", "#f85149"]

LIVE_SOURCES = {
    "codex": {"label": "Codex · ChatGPT",
              "matches": [("primary", "5 小时窗口"), ("secondary", "每周额度")]},
    "antigravity": {"label": "Antigravity · Google",
                    "matches": [("5h", "5 小时窗口"), ("weekly", "每周额度")]},
    "bigmodel": {"label": "ZCode · 智谱 BigModel",
                 "matches": [("3/5", "5 小时窗口"), ("6/1", "月度额度")]},
    "bailian": {"label": "Token Plan · 阿里云百炼",
                "matches": [("month", "月度额度"), ("week", "每周额度"), ("5h", "5 小时窗口")]},
}

ITEM_TYPE_FIELDS = {
    "cycle": ("cycle_value", "cycle_unit", "anchor"),
    "deadline": ("start", "due"),
    "live": ("source", "match"),
}


# ---------------- 纯颜色与几何工具 ----------------
def _hex_rgb(color_hex):
    """#rrggbb → (r, g, b)。"""
    h = str(color_hex).lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def lerp_color(c1, c2, t):
    """两色线性插值，t∈[0,1]，返回 #rrggbb。"""
    t = max(0.0, min(1.0, t))
    r1, g1, b1 = _hex_rgb(c1)
    r2, g2, b2 = _hex_rgb(c2)
    return "#%02x%02x%02x" % (
        int(round(r1 + (r2 - r1) * t)),
        int(round(g1 + (g2 - g1) * t)),
        int(round(b1 + (b2 - b1) * t)),
    )


def _mix_white(color_hex, t=0.25):
    """把颜色向白色混合 t 比例，返回 (r, g, b) 元组。"""
    r, g, b = _hex_rgb(color_hex)
    t = max(0.0, min(1.0, t))
    return (int(round(r + (255 - r) * t)),
            int(round(g + (255 - g) * t)),
            int(round(b + (255 - b) * t)))


def dim_brightness(color_hex, factor=0.88):
    """按比例压低 RGB 亮度，返回 #rrggbb（用于环心下方百分比文字柔化主次）。"""
    r, g, b = _hex_rgb(color_hex)
    factor = max(0.0, min(1.0, factor))
    return "#%02x%02x%02x" % (
        int(round(r * factor)),
        int(round(g * factor)),
        int(round(b * factor)),
    )


def _peek_shape_points(w, h, edge, r=PEEK_RADIUS, steps=10):
    """预览条面板轮廓点（顺时针）：贴屏侧两角直角齐平，向内侧两角为半径 r 的圆角。"""
    w = float(w)
    h = float(h)
    r = max(0.0, min(float(r), w / 2.0, h / 2.0))
    tl = edge == "right"
    tr = edge == "left"
    br = edge in ("left", "top")
    bl = edge in ("right", "top")
    pts = []

    def arc(cx, cy, a0, a1):
        for i in range(steps + 1):
            a = math.radians(a0 + (a1 - a0) * i / float(steps))
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))

    pts.append((r, 0.0) if tl else (0.0, 0.0))
    if tr:
        arc(w - r, r, 270, 360)
    else:
        pts.append((w, 0.0))
    if br:
        arc(w - r, h - r, 0, 90)
    else:
        pts.append((w, h))
    if bl:
        arc(r, h - r, 90, 180)
    else:
        pts.append((0.0, h))
    if tl:
        arc(r, r, 180, 270)
    else:
        pts.append((0.0, 0.0))
    return pts


def _rounded_rect_points(w, h, r, inset=0.0, steps=8):
    """顺时针圆角矩形轮廓点（可内缩 inset），用于液态玻璃高光棱边。"""
    x0, y0, x1, y1 = inset, inset, w - inset, h - inset
    r = max(0.0, min(float(r), (x1 - x0) / 2.0, (y1 - y0) / 2.0))
    pts = []

    def arc(cx, cy, a0, a1):
        for i in range(steps + 1):
            a = math.radians(a0 + (a1 - a0) * i / float(steps))
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))

    arc(x1 - r, y0 + r, -90, 0)
    arc(x1 - r, y1 - r, 0, 90)
    arc(x0 + r, y1 - r, 90, 180)
    arc(x0 + r, y0 + r, 180, 270)
    return pts


# ---------------- 配置与条目工具 ----------------
def live_source_label(source):
    return (LIVE_SOURCES.get(source) or {}).get("label", source or "未知来源")


def live_match_label(source, key):
    for k, label in (LIVE_SOURCES.get(source) or {}).get("matches", []):
        if k == key:
            return label
    return key or "未选择"


def clean_item(item):
    """按条目类型只保留必要字段，清理历史遗留的无关字段（兼容旧 data.json 读取）。"""
    t = item.get("type") or "cycle"
    out = {
        "name": (item.get("name") or "").strip(),
        "group": (item.get("group") or "").strip(),
        "type": t,
        "color": item.get("color") or PALETTE[0],
    }
    if t == "cycle":
        out["cycle_value"] = item.get("cycle_value", 1)
        out["cycle_unit"] = item.get("cycle_unit", "天")
        out["anchor"] = item.get("anchor", "")
    elif t == "deadline":
        out["start"] = item.get("start", "")
        out["due"] = item.get("due", "")
    elif t == "live":
        src = item.get("source") or "codex"
        out["source"] = src
        match = item.get("match") or ""
        if not match:
            matches = (LIVE_SOURCES.get(src) or {}).get("matches") or [("", "")]
            match = matches[0][0]
        out["match"] = match
    else:
        out["type"] = "cycle"
        out["cycle_value"] = item.get("cycle_value", 1)
        out["cycle_unit"] = item.get("cycle_unit", "天")
        out["anchor"] = item.get("anchor", "")
    return out


def default_items():
    now = datetime.now()
    due = (now + timedelta(days=30)).replace(hour=0, minute=0, second=0, microsecond=0)
    return [
        {"name": "Codex · 5小时窗口", "group": "Codex", "type": "live",
         "source": "codex", "match": "primary", "color": "#10a37f"},
        {"name": "Codex · 每周额度", "group": "Codex", "type": "live",
         "source": "codex", "match": "secondary", "color": "#10a37f"},
        {"name": "Antigravity · 5小时窗口", "group": "Antigravity", "type": "live",
         "source": "antigravity", "match": "5h", "color": "#a371f7"},
        {"name": "Antigravity · 每周额度", "group": "Antigravity", "type": "live",
         "source": "antigravity", "match": "weekly", "color": "#a371f7"},
        {"name": "Token Plan", "type": "live", "source": "bailian",
         "match": "month", "color": "#58a6ff"},
        {"name": "ZCode · 5小时额度", "group": "ZCode", "type": "live",
         "source": "bigmodel", "match": "3/5", "color": "#ec6cb9"},
        {"name": "ZCode · 月度额度", "group": "ZCode", "type": "live",
         "source": "bigmodel", "match": "6/1", "color": "#ec6cb9"},
        {"name": "订阅 ①", "type": "deadline",
         "start": (now - timedelta(days=30)).strftime("%Y-%m-%d %H:%M"),
         "due": due.strftime("%Y-%m-%d %H:%M"), "color": "#f0883e"},
        {"name": "订阅 ②", "type": "deadline",
         "start": (now - timedelta(days=30)).strftime("%Y-%m-%d %H:%M"),
         "due": due.strftime("%Y-%m-%d %H:%M"), "color": "#e3b341"},
    ]


def migrate_items(items):
    """升级旧数据：Codex / Antigravity / ZCode 的时间推算改为实时额度，并补齐同软件编组。"""
    result, changed = [], False
    for orig in items:
        if not isinstance(orig, dict):
            changed = True
            continue
        it = dict(orig)
        name = it.get("name") or ""
        low = name.lower()
        if it.get("type") == "cycle" and "zcode" in low:
            color = it.get("color") or "#ec6cb9"
            result.append({"name": "ZCode · 5小时额度", "group": "ZCode",
                           "type": "live", "source": "bigmodel",
                           "match": "3/5", "color": color})
            result.append({"name": "ZCode · 月度额度", "group": "ZCode",
                           "type": "live", "source": "bigmodel",
                           "match": "6/1", "color": color})
            changed = True
        elif it.get("type") == "cycle" and (
                "antigravity" in low or "反重力" in name):
            color = it.get("color") or "#a371f7"
            result.append({"name": "Antigravity · 5小时窗口", "group": "Antigravity",
                           "type": "live", "source": "antigravity",
                           "match": "5h", "color": color})
            result.append({"name": "Antigravity · 每周额度", "group": "Antigravity",
                           "type": "live", "source": "antigravity",
                           "match": "weekly", "color": color})
            changed = True
        elif it.get("type") == "cycle" and "codex" in low:
            match = "secondary" if ("周" in name or "week" in low) else "primary"
            it["type"] = "live"
            it["source"] = "codex"
            it["match"] = match
            it["group"] = it.get("group") or "Codex"
            for k in ("cycle_value", "cycle_unit", "anchor"):
                it.pop(k, None)
            changed = True
            result.append(it)
        elif it.get("type") == "cycle" and (
                "token" in low or "百炼" in name or "千问" in name):
            it["type"] = "live"
            it["source"] = "bailian"
            it["match"] = "month"
            for k in ("cycle_value", "cycle_unit", "anchor"):
                it.pop(k, None)
            changed = True
            result.append(it)
        else:
            result.append(it)
    for it in result:
        if it.get("group"):
            continue
        name = (it.get("name") or "").lower()
        for group in ("Codex", "Antigravity", "ZCode"):
            if name.startswith(group.lower()) or ("· " + group.lower()) in name:
                it["group"] = group
                changed = True
                break
    for it in result:
        if (it.get("name") or "").strip() == "反重力":
            it["name"] = "Antigravity"
            changed = True
    cleaned = []
    for it in result:
        c = clean_item(it)
        if c != it:
            changed = True
        cleaned.append(c)
    return cleaned, changed


def load_json_file(path):
    """安全读取 JSON 字典，失败或非字典返回 {}。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {}


def atomic_write_json(path, data):
    """原子写入 JSON 文件：临时文件 + flush/fsync + os.replace，异常时清理临时文件。"""
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    os.makedirs(parent, exist_ok=True)
    tmp_path = "%s.tmp.%d.%d" % (abs_path, os.getpid(), threading.get_ident())
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(tmp_path, abs_path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise
