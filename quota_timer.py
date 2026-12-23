# -*- coding: utf-8 -*-
"""仪表盘 —— AI 工具实时状态与额度看板悬浮窗

展示各 AI 工具实时活跃状态、额度重置 / 续费 / 到期时间与峰谷价格提醒。
所有条目均可在界面内编辑，数据保存在同目录 data.json。
"""

import calendar
import copy
import ctypes
from ctypes import wintypes
import json
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from tkinter import colorchooser, messagebox

try:
    # Pillow 为可选增强：存在时用 4× 超采样绘制平滑同心环与克制光学发光；未安装自动降级为原生绘制
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageTk
    HAS_PIL = True
except Exception:
    Image = ImageChops = ImageDraw = ImageFilter = ImageTk = None
    HAS_PIL = False

# ---------------- 基础配置 ----------------
# 兼容源码运行与 PyInstaller 单文件打包：打包后 data.json 保存在 exe 同目录
APP_DIR = (os.path.dirname(sys.executable)
           if getattr(sys, "frozen", False)
           else os.path.dirname(os.path.abspath(__file__)))
DATA_FILE = os.path.join(APP_DIR, "data.json")
HOME_DIR = os.path.expanduser("~")
APPDATA_DIR = os.environ.get("APPDATA") or os.path.join(HOME_DIR, "AppData", "Roaming")
LOCALAPPDATA_DIR = os.environ.get("LOCALAPPDATA") or os.path.join(HOME_DIR, "AppData", "Local")

BG = "#14171d"
HEADER_BG = "#171b22"
CARD_BG = "#1d222b"
CARD_HOVER = "#242b36"
CARD_BORDER = "#2f3848"
TRACK_BG = "#2b3444"
RING_TRACK = "#27303f"    # 同心环底轨（较原 #2b3444 略压暗一点，衬托亮色细光弧的悬浮感）
BAR_TRACK = "#212a38"     # 底部 30 天进度条底槽（干净极暗灰蓝，衬托悬浮发光条）
BAR_TICK_COLOR = "#141920"  # HUD 10 / 20 天分度刻痕颜色（接近卡片底色）
BAR_TICK_ALPHA = 138        # 分度刻痕半透明叠加（约 54%）
TEXT_MAIN = "#f0f4f9"
TEXT_SUB = "#a1adbd"
TEXT_DIM = "#7f8a9b"
GREEN = "#34e672"         # 图形 / 圆环 / 进度条：清透翠绿
GREEN_TEXT = "#4ef086"    # 绿色系文字
YELLOW = "#fbbf24"        # 明快琥珀黄
YELLOW_TEXT = "#fcd34d"
ORANGE = "#ff9f4d"
ORANGE_TEXT = "#ffb366"
RED = "#ff5a5f"           # 清晰亮红
RED_TEXT = "#ff7075"
SAFE_BAR = "#3cb8f5"      # 底部条形图“>7 天”进度条：清透亮青蓝
SAFE_TEXT = "#7dd3fc"     # 底部条形图“>7 天”右侧剩余天数文字
BADGE_GREEN = "#4ade80"   # 5折角标文字
BADGE_GREEN_BORDER = "#22c55e"
RING_LABEL = "#9aa6b8"    # 环卡左下角 5h / 周 / 月 标签：清晰浅银灰
HEADER_ICON = "#9aa7b8"   # 标题栏右侧图标（齿轮 / 最小化 / 关闭）
ACCENT = "#4c8dff"
BORDER = "#2c3545"
INPUT_BG = "#242a34"

FONT = "Microsoft YaHei UI"
FONT_MONO = "Consolas"
FONT_SYM = "Segoe UI Symbol"

# ---------------- 统一 3 档字号体系（pt） ----------------
# 大号：主标题与核心数值（Bold）；中号：主体信息与数据（Bold / Regular）；小号：弱辅助与角标（Regular）
FS_LG = 11.0    # 窗口标题、环卡标题、环心上方 5h 主百分比
FS_MD = 9.5     # 胶囊工具名、底栏名称/剩余额度、环心下方百分比、倒计时与天数日期
FS_SM = 8.5     # 5折/高峰角标、5h/周/月 标签、Token Plan 右侧“重置”等弱辅助
FS_XS = 7.5     # 吸附预览条侧边环卡下方的极小号短名（Codex / Anti / ZCode）


def _pt_to_px(pt, root=None):
    """pt → Tk 负像素字号（按当前 DPI 缩放）。Tk 正整数点字号只接受整数，无法精确表达 9.5 / 8.5。"""
    try:
        r = root if root is not None else tk._default_root
        scaling = float(r.tk.call("tk", "scaling")) if r is not None else 96.0 / 72.0
    except Exception:
        scaling = 96.0 / 72.0
    return -max(6, int(round(float(pt) * scaling)))


def ui_font(pt, bold=False, mono=False, sym=False, root=None):
    """返回统一档位的 Tk 字体元组；字号仅取 FS_LG / FS_MD / FS_SM（或按环尺寸等比缩放值）。"""
    family = FONT_SYM if sym else (FONT_MONO if mono else FONT)
    px = _pt_to_px(pt, root)
    return (family, px, "bold") if bold else (family, px)

WIN_W = 476            # 默认窗口宽度：顶部 6 个活跃胶囊单行排开
WIN_MIN_W = 420        # 拖拽缩放下限宽度
WIN_MAX_W = 720        # 拖拽缩放上限宽度
WIN_DEFAULT_H = 430    # 默认推荐高度（双击底边恢复）
WIN_MIN_H = 300        # 拖拽缩放下限高度
WIN_MAX_H = 900        # 拖拽缩放上限高度
RESIZE_EDGE = 6        # 四边拖拽热区宽度
RESIZE_CORNER = 14     # 四角拖拽热区尺寸

# ---------------- 屏幕三向边缘吸附 + 悬停展开预览条 ----------------
DOCK_EDGES = ("top", "left", "right")
DOCK_SNAP_DIST = 24          # 拖拽时距当前显示器工作区边缘 ≤24px 触发磁吸贴边并亮起提示光带
DOCK_UNDOCK_DIST = 36        # 磁吸 / 已吸附状态需向屏幕内侧拖离超过 36px 才能挣脱并熄灭光带
DOCK_MAGNET_BREAK_DIST = DOCK_UNDOCK_DIST
DOCK_EXPAND_DELAY_MS = 180   # 常驻灵动岛：鼠标停留预览条 180ms 展开完整仪表盘
DOCK_PROBE_WAKE_MS = 100     # 半隐藏探头：触碰 10px 探头边停留 100ms 滑出灵动岛预览条
DOCK_PEEK_EXPAND_MS = 240    # 半隐藏探头：在灵动岛上继续停留 240ms 或单击展开完整仪表盘
DOCK_COLLAPSE_DELAY_MS = 350 # 鼠标离开窗口 350ms 后平滑收起 / 缩回
DOCK_POLL_MS = 50            # 吸附态指针巡检间隔（ms）
DOCK_ANIM_MS = 140           # 抽屉滑出 / 收回动画时长（ms，约 60fps，cubic ease-out）
DOCK_ANIM_TICK_MS = 16       # 动画帧间隔（约 60fps）
DOCK_ANIM_ALPHA = 0.78       # 起始透明度（滑入 / 滑出时 0.78 → 1.0）
DOCK_BOUNDARY_ALPHA = 0.55   # 显示器交界处防溢出：改用透明度渐变 + 紧凑尺寸过渡
DOCK_SLIDE_DIST = 28         # 展开完整卡片时从屏幕边缘外滑入的起始偏移（px）
DOCK_RETRACT_DIST = 16       # 收回灵动岛 / 探头时向屏幕内侧回缩的起始偏移（px）
PEEK_PROBE_THICK = 10        # 半隐藏探头沿边露出的极窄厚度（px）
PEEK_PROBE_ALPHA = 0.75      # 半隐藏探头整体透明度（0.72~0.78）
DOCK_MODE_ISLAND = "island"  # 展示模式：常驻灵动岛
DOCK_MODE_PROBE = "probe"    # 展示模式：自动半隐藏探头
DOCK_DISPLAY_MODES = (DOCK_MODE_ISLAND, DOCK_MODE_PROBE)
MAGNET_BAND_THICK = 7        # 磁吸提示光带总厚度（核心 3px + 两侧柔和过渡）
MAGNET_BAND_COLORS = ("#123a30", "#27a383", "#49f5c6", "#49f5c6", "#49f5c6",
                      "#27a383", "#123a30")  # 由外到内的亮青绿柔光渐变

# ---------------- 界面材质：经典哑光 / 液态玻璃（Liquid Glass） ----------------
MATERIAL_MATTE = "matte"      # 经典哑光（原视觉，一键无损还原）
MATERIAL_LIQUID = "liquid"    # 液态玻璃（Win32 DWM Acrylic 实时虚化 + Pillow 光学层）
MATERIAL_MODES = (MATERIAL_MATTE, MATERIAL_LIQUID)
MATERIAL_DEFAULT = MATERIAL_LIQUID   # 默认启用液态玻璃，便于直接体验
GLASS_APPEARANCE_VERSION = 2  # 外观参数版本：v2 起旧默认 82% 一次性迁移为新默认 93%
GLASS_OPACITY_MIN = 75        # 玻璃通透度下限（%）
GLASS_OPACITY_MAX = 98        # 玻璃通透度上限（%）
GLASS_OPACITY_DEFAULT = 93    # 默认约 93% 不透明（92%~95%），确保前景高亮锐利
GLASS_TINT_RGB = (0x08, 0x0B, 0x10)  # #080b10 极深纯黑蓝 Acrylic tint
GLASS_PANEL_RADIUS = 8        # 主面板外缘圆角（配合 Win11 DWM ROUND 裁切）
GLASS_SHEEN_MAX_ALPHA = 0.0   # 去雾：彻底移除顶部大面积灰白曲面遮罩（≤1.5% 或直接为 0）
GLASS_DRAG_ALPHA = 0.92       # 拖拽 / 缩放 / 动画期间临时关闭 Acrylic 时的平滑半透明
GLASS_CARD_HIGHLIGHT_ALPHA = 0.14  # 黑曜石悬浮卡片顶部 1px 极克制冷白反光线
GLASS_CARD_BG = "#111620"     # 液态玻璃内部卡片深色底（黑曜石深底，非灰蓝 slate）
GLASS_CARD_OFFLINE_BG = "#0b0f16"  # offline 静默胶囊 / 卡片：更暗一档，保持低存在感
GLASS_CARD_HOVER = "#151d2a"  # 内部卡片悬停态（仅略亮于 #111620）
GLASS_CARD_BORDER = "#1b2532" # 卡片内部边框压暗收细
GLASS_CARD_BORDER_HOVER = "#283548"
GLASS_RIM_WIDTH = 1.0         # 外圈切面高光棱线：1px 锐利冷白
PEEK_TOP_H = 36                      # 顶部横向灵动岛高度
PEEK_TOP_MIN_W = 560                 # 顶部灵动岛内容自适应宽度下限
PEEK_TOP_MAX_W = 640                 # 常规条目数下的紧凑参考宽度（订阅增多时宽度继续自适应加宽）
PEEK_TOP_PAD_X = 10                  # 顶部灵动岛左侧内边距
PEEK_TOP_PAD_RIGHT = 8               # 顶部灵动岛右侧内边距
PEEK_TOP_CAP_GAP = 4                 # 6 个状态胶囊间距
PEEK_TOP_RING_SIZE = 18              # 胶囊内嵌迷你 OLED 圆环视觉直径（16~18px）
PEEK_TOP_RING_CENTER_DX = 15         # 环心距胶囊左边（含柔光留白）
PEEK_TOP_RING_TEXT_DX = 30           # 环卡文字起点距胶囊左边
PEEK_TOP_RING_RIGHT_PAD = 7          # 环卡文字右侧留白
PEEK_TOP_SEP_MARGIN = 8              # 尾段左侧细竖线两侧留白
PEEK_TOP_TOKEN_GAP = 3               # Token 与百分比之间间距
PEEK_TOP_DIV_GAP = 5                 # Token 尾段 / 订阅条目与细竖线两侧间距
PEEK_TOP_ENTRY_GAP = 4               # 各 deadline 订阅条目并排间距
PEEK_TOP_TOKEN_MAX = "100%"          # Token 比例预留最大宽度，避免数值变化引起宽度跳动
PEEK_TOP_DAY_MAX = "999d"            # 订阅剩余天数预留最大宽度（避免每日变化导致顶边宽度跳动）
PEEK_TOP_SUB_DOT_R = 2.6             # 顶边 / 侧边订阅彩色圆点半径
PEEK_TOP_SUB_TEXT_DX = 8             # 订阅天数文字起点距条目左边
PEEK_SUB_TEXT_GAP = 4                # 侧边订阅圆点与天数文字间距
PEEK_SIDE_W = 62                     # 左 / 右侧纵向 HUD 宽度（约 58~64px）
PEEK_SIDE_CARD_W = 48                # 侧边环卡 / 小胶囊宽度
PEEK_SIDE_CARD_H = 46                # 侧边环卡高度（22px 迷你环 + 极小号短名）
PEEK_SIDE_CARD_GAP = 5               # 侧边环卡间距
PEEK_SIDE_CAP_H = 22                 # 侧边小胶囊高度
PEEK_SIDE_CAP_GAP = 4                # 侧边小胶囊间距
PEEK_SIDE_PAD_TOP = 8                # 侧边 HUD 顶部留白
PEEK_SIDE_SECTION_GAP = 8            # 分区横线上下留白
PEEK_SIDE_RING_SIZE = 22             # 侧边环卡迷你 OLED 圆环视觉直径
PEEK_SIDE_TOKEN_BAR_W = 36           # 侧边底部 Token 微光条宽度
PEEK_SIDE_TOKEN_BAR_H = 2            # 侧边 / 顶部微光条高度
PEEK_RADIUS = 12                     # 预览条向内侧柔和圆角（贴屏侧直角齐平）
PEEK_BG = "#0d1117"                  # 预览条深色暗黑底
PEEK_BORDER = "#35465b"              # 预览条细亮边
PEEK_DIVIDER = "#273242"             # 预览条内部分隔线
MINI_RING_PAD = 6                    # 迷你 OLED 圆环四周柔光留白（1× px）
MINI_RING_EMPTY_TRACK = "#3b4655"    # 无数据 / 获取失败时的暗灰空底轨
PEEK_RING_TOOLS = ("Codex", "ZCode", "Antigravity")       # 顶部胶囊顺序（与主界面状态栏一致）
PEEK_SIDE_RING_TOOLS = ("Codex", "Antigravity", "ZCode")  # 侧边上段环卡顺序（与主界面三列一致）
PEEK_LED_TOOLS = ("DSH", "Gemini", "TRAE")                # 另外 3 个原味 LED 胶囊
PEEK_SHORT_NAMES = {"Codex": "Codex", "ZCode": "ZCode", "Antigravity": "Anti",
                    "DSH": "DSH", "Gemini": "Gem", "TRAE": "TRAE"}

HEADER_H = 42
BODY_H = 540           # 兼容保留（窗口高度改由 window.height + 响应式布局控制）
CARD_H = 66
GAP = 8
PAD_X = 12
SUB_ROW_H = 40      # 横向大卡片内每条额度的行高（两行文字 + 细进度条）
GROUP_HEAD_H = 28   # 横向大卡片标题区高度
GROUP_PAD = 6
ACTIVITY_H = 24         # 顶部活跃状态胶囊高度（三态统一）
ACTIVITY_RADIUS = 8     # 顶部三态胶囊统一圆角半径（柔和圆角矩形，offline / idle / working 完全一致）
ACTIVITY_GAP = 4        # 胶囊间距（小号 8.5pt 工具名 + 舒适内边距下 476 默认宽度仍保持 6 个单行）
ACTIVITY_DOT_X = 12     # 圆点中心距胶囊左边（LED 24px 光晕完整落在胶囊内）
ACTIVITY_TEXT_X = 20    # 工具名起点距胶囊左边（距圆点右缘 5px）
ACTIVITY_W_PAD = 30     # 胶囊宽度固定附加量 = ACTIVITY_TEXT_X(20) + 右边留白(10)，三态恒定不跳动

# 底部统一条形区（Token Plan + 订阅到期）：单行文字 + 1~3 行等比例时间条（1 行 = 30 天）
BAR_ROW_GAP = 5
BAR_TEXT_CY = 13      # 文字行中心距行顶
BAR_BARS_TOP = 23     # 条形区距行顶
BAR_BOTTOM_PAD = 7

# 第二层：三大主力（Codex / Antigravity / ZCode）三列等宽双同心环卡片（列宽随窗口自适应）
RING_ORDER = ("Codex", "Antigravity", "ZCode")
RING_COL_GAP = 10
RING_CARD_H = 138
# 双同心环几何（基准画布 76px）：线宽与环间距均以 1× 输出像素为基准随环径等比缩放，并夹取上下限
RING_OUTER_R = 35.0    # 外环外缘基准半径（5h 窗口；基准外径 70px）
RING_OUTER_W = 4.58    # 外环基准线宽（默认卡片 scale≈1.42~1.51 时实际约 6.5~6.9px，与底栏 7px 细条统一）
RING_OUTER_W_MIN, RING_OUTER_W_MAX = 5.4, 7.0
RING_INNER_W = 3.56    # 内环基准线宽（默认卡片实际约 5.1~5.4px，略细于外环强化层级）
RING_INNER_W_MIN, RING_INNER_W_MAX = 4.2, 5.5
RING_GAP = 5.15        # 外/内环净间距基准（默认卡片实际约 7.3~7.8px，避免两圈光晕互糊）
RING_GAP_MIN, RING_GAP_MAX = 6.2, 8.0
RING_GLOW_BLUR_FACTOR = 0.82   # 细环适配：高斯模糊半径较原参数收紧约 18%
RING_IMG_SIZE = 76     # Pillow 图像基准画布（外环外缘 70 + 透明留白）
RING_SS = 4            # Pillow 4× 超采样
RING_PHOTO_CACHE_MAX = 48
RING_CY = 62           # 兼容旧基准（响应式布局下圆心按卡片高度动态计算）
RING_LINE1_Y = 111     # 兼容旧基准（第一行 5h 倒计时）
RING_LINE2_Y = 125     # 兼容旧基准（第二行 周/月 倒计时）

UNITS = ["小时", "天", "周", "月"]
UNIT_HOURS = {"小时": 1, "天": 24, "周": 168}
PALETTE = ["#58a6ff", "#10a37f", "#a371f7", "#ec6cb9",
           "#f0883e", "#e3b341", "#3fb950", "#f85149"]


# ---------------- 时间工具 ----------------
def parse_dt(s):
    """解析用户输入的时间，失败返回 None。"""
    if not s:
        return None
    s = str(s).strip().replace("/", "-").replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    return None


def add_months(dt, n):
    """按自然月偏移，自动处理月末。"""
    n = int(n)
    y = dt.year + (dt.month - 1 + n) // 12
    m = (dt.month - 1 + n) % 12 + 1
    d = min(dt.day, calendar.monthrange(y, m)[1])
    return dt.replace(year=y, month=m, day=d)


def cycle_value(item):
    try:
        return float(item.get("cycle_value", 1))
    except (TypeError, ValueError):
        return None


def next_reset(item, now):
    """计算周期型条目的下一次重置时刻。anchor 为已知的一次重置时刻。"""
    anchor = parse_dt(item.get("anchor"))
    v = cycle_value(item)
    if anchor is None or v is None or v <= 0:
        return None
    unit = item.get("cycle_unit", "天")
    if unit == "月":
        if now < anchor:
            return anchor
        months = (now.year - anchor.year) * 12 + (now.month - anchor.month)
        cur = add_months(anchor, months)
        # 按 v 个月为步长，向前推进
        step = max(1, int(v))
        while cur <= now:
            months += step
            cur = add_months(anchor, months)
        return cur
    if unit not in UNIT_HOURS:
        return None
    need = v * UNIT_HOURS[unit] * 3600
    if now <= anchor:
        return anchor
    elapsed = (now - anchor).total_seconds()
    n = math.floor(elapsed / need) + 1
    return anchor + timedelta(seconds=n * need)


def prev_reset(item, nxt):
    """已知下一次重置时刻，倒推出对应周期的起点。"""
    unit = item.get("cycle_unit", "天")
    v = cycle_value(item) or 1
    if unit == "月":
        return add_months(nxt, -max(1, int(v)))
    return nxt - timedelta(seconds=v * UNIT_HOURS.get(unit, 24) * 3600)


def item_status(item, now):
    """返回 {remaining(秒), ratio(0~1 剩余比例), next, label} ；配置无效返回 None。"""
    if item.get("type") == "deadline":
        due = parse_dt(item.get("due"))
        if due is None:
            return None
        start = parse_dt(item.get("start"))
        if start is None or start >= due:
            start = due - timedelta(days=30)
        total = (due - start).total_seconds()
        rem = (due - now).total_seconds()
        nxt = due
        label = "%s 到期" % fmt_day(due)
    else:
        nxt = next_reset(item, now)
        if nxt is None:
            return None
        start = prev_reset(item, nxt)
        total = (nxt - start).total_seconds()
        rem = (nxt - now).total_seconds()
        label = "%s 重置" % fmt_day(nxt)
    ratio = 0.0 if total <= 0 else max(0.0, min(1.0, rem / total))
    return {"remaining": max(0.0, rem), "ratio": ratio, "next": nxt, "label": label}


def fmt_day(dt):
    now = datetime.now()
    if dt.year != now.year:
        return dt.strftime("%Y-%m-%d %H:%M")
    return dt.strftime("%m-%d %H:%M")


def parse_reset(ts):
    """把秒 / 毫秒时间戳转成 datetime，失败返回 None。"""
    if not isinstance(ts, (int, float)) or ts <= 0:
        return None
    if ts > 1e11:
        ts /= 1000.0
    try:
        return datetime.fromtimestamp(ts)
    except (OverflowError, OSError, ValueError):
        return None


def fmt_remaining(sec):
    if sec <= 0:
        return "已到期"
    sec = int(sec)
    if sec >= 86400:
        d, rest = divmod(sec, 86400)
        h, rest = divmod(rest, 3600)
        m = rest // 60
        return "%d天 %02d:%02d" % (d, h, m)
    h, rest = divmod(sec, 3600)
    m, s = divmod(rest, 60)
    return "%02d:%02d:%02d" % (h, m, s)


def status_color(ratio, remaining=None):
    """额度健康度图形配色：剩余 ≤10% 或已到期红色，≤30% 黄色，其余绿色。"""
    if ratio is None:
        return TEXT_DIM
    if remaining is not None and remaining <= 0:
        return RED
    if ratio <= 0.10:
        return RED
    if ratio <= 0.30:
        return YELLOW
    return GREEN


def status_text_color(ratio, remaining=None):
    """额度健康度文字配色（比图形色再提亮一档）：绿 / 黄 / 红。"""
    if ratio is None:
        return TEXT_DIM
    if remaining is not None and remaining <= 0:
        return RED_TEXT
    if ratio <= 0.10:
        return RED_TEXT
    if ratio <= 0.30:
        return YELLOW_TEXT
    return GREEN_TEXT


BEIJING_TZ = timezone(timedelta(hours=8))


def to_beijing(dt=None):
    """把时间转换为北京时间（UTC+8）；naive 时间按系统本地时间理解，不依赖系统时区显示。"""
    if dt is None:
        return datetime.now(BEIJING_TZ)
    if dt.tzinfo is None:
        return dt.astimezone(BEIJING_TZ)
    return dt.astimezone(BEIJING_TZ)


def deepseek_peak_state(now=None):
    """DeepSeek 官方 API 峰谷价（北京时间 UTC+8）。

    工作日（周一至周五）09:00–12:00、14:00–18:00 为高峰期（2× 价格），
    其余时段及周末全天为低谷期（5 折）。
    返回 (是否高峰, 胶囊角标文字, 角标颜色, 悬停完整说明与下一切换时刻)。
    """
    bj = to_beijing(now)
    wd, hm = bj.weekday(), bj.hour * 60 + bj.minute
    if wd >= 5:
        return (False, "5折", BADGE_GREEN, "DeepSeek 周末全天 5 折")
    if 9 * 60 <= hm < 12 * 60:
        return (True, "高峰", RED, "DeepSeek 高峰 2× · 12:00 结束")
    if 14 * 60 <= hm < 18 * 60:
        return (True, "高峰", RED, "DeepSeek 高峰 2× · 18:00 结束")
    if hm < 9 * 60:
        return (False, "5折", BADGE_GREEN, "DeepSeek 低谷 5 折 · 09:00 进入高峰")
    if hm < 14 * 60:
        return (False, "5折", BADGE_GREEN, "DeepSeek 低谷 5 折 · 14:00 进入高峰")
    # 工作日 18:00 之后：下一个高峰在下一个工作日 09:00
    if wd == 4:  # 周五
        tip = "DeepSeek 低谷 5 折 · 下周一 09:00 进入高峰"
    else:
        tip = "DeepSeek 低谷 5 折 · 明天 09:00 进入高峰"
    return (False, "5折", BADGE_GREEN, tip)


def days_bar_color(remaining):
    """底部统一条形图按“绝对剩余天数”分档着色（不再按比例）。

    >7 天：清透亮青蓝 SAFE_BAR；≤7 天：黄；≤3 天：橙；≤1 天或已到期：红。
    """
    if remaining is None:
        return TEXT_DIM
    days = remaining / 86400.0
    if remaining <= 0 or days <= 1:
        return RED
    if days <= 3:
        return ORANGE
    if days <= 7:
        return YELLOW
    return SAFE_BAR


def days_text_color(remaining):
    """底部条形图右侧剩余天数文字配色：安全档 SAFE_TEXT，预警档用更亮的文字色。"""
    if remaining is None:
        return TEXT_DIM
    days = remaining / 86400.0
    if remaining <= 0 or days <= 1:
        return RED_TEXT
    if days <= 3:
        return ORANGE_TEXT
    if days <= 7:
        return YELLOW_TEXT
    return SAFE_TEXT


def bar_rows_for(remaining):
    """等比例时间条：1 行 = 30 天，最多 3 行；返回每行填充比例（0~1）。

    0 < d ≤ 30 → 1 行；30 < d ≤ 60 → 2 行；d > 60 → 3 行（第 3 行最多 30 天，超出按满条）；
    已到期（d ≤ 0）或无重置时间 → 1 行空底轨。
    """
    if remaining is None:
        return [0.0]
    d = remaining / 86400.0
    if d <= 0:
        return [0.0]
    if d <= 30:
        return [min(1.0, d / 30.0)]
    if d <= 60:
        return [1.0, min(1.0, (d - 30) / 30.0)]
    return [1.0, 1.0, min(1.0, (d - 60) / 30.0)]


def bar_row_metrics(count):
    """按行数返回 (每行高度, 行间距)：1 行 7px；2 行 5px / 间距 2px；3 行 3px / 间距 2px。"""
    if count <= 1:
        return 7, 0
    if count == 2:
        return 5, 2
    return 3, 2


# ---------------- 双同心环绘制（Pillow 可选） ----------------
RING_GLOW_PAD = 10       # 柔光晕在圆环画布四周预留的 1× 像素（不改变圆环视觉直径）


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


def ring_geometry(base_size=RING_IMG_SIZE):
    """返回 (外环半径, 外环线宽, 内环半径, 内环线宽, 环间距)，单位为 1× 输出像素。

    PIL 弧线描边自 box 向内生长，因此 radius 即环外缘半径；线宽与间距随环径等比缩放，
    并夹取上下限——缩小后不过细，放大后不重新变臃肿。
    """
    scale = max(0.4, float(base_size) / float(RING_IMG_SIZE))

    def clamp(v, lo, hi):
        return max(lo, min(hi, v))

    outer_r = RING_OUTER_R * scale
    outer_w = clamp(RING_OUTER_W * scale, RING_OUTER_W_MIN, RING_OUTER_W_MAX)
    inner_w = clamp(RING_INNER_W * scale, RING_INNER_W_MIN, RING_INNER_W_MAX)
    gap = clamp(RING_GAP * scale, RING_GAP_MIN, RING_GAP_MAX)
    # 内环外缘半径 = 外环内缘 - 净间距；同时保证内孔至少留出容纳两行百分比的空间
    inner_r = max(inner_w + 8.0, outer_r - outer_w - gap)
    return outer_r, outer_w, inner_r, inner_w, gap


def _draw_ring_arc(draw, center, radius, width, ratio, fill):
    """在 ImageDraw 上绘制进度弧（满环 / 弧线 + 圆头端帽）；ratio 为 0~1。"""
    width = max(1, int(round(width)))
    box = (center - radius, center - radius, center + radius, center + radius)
    if ratio >= 0.999:
        draw.ellipse(box, outline=fill, width=width)
        return
    start = -90.0                       # 12 点钟方向起笔
    end = start + 360.0 * ratio         # PIL 角度顺时针增长
    draw.arc(box, start=start, end=end, fill=fill, width=width)
    cap_r = width / 2.0
    mid_r = radius - width / 2.0
    for ang in (start, end):
        rad = math.radians(ang)
        px = center + mid_r * math.cos(rad)
        py = center + mid_r * math.sin(rad)
        draw.ellipse((px - cap_r, py - cap_r, px + cap_r, py + cap_r), fill=fill)


def draw_ring_pair_pil(outer_ratio, inner_ratio, img_size=None, working=False):
    """用 Pillow 4× 超采样绘制带克制光学辉光的纤细双同心环透明 RGBA 图；无 Pillow 返回 None。

    基准 76px 画布：外环外缘半径 35（外径 70）/ 基准线宽 4.58（默认卡片实际约 6.5~6.9px），
    内环基准线宽 3.56（默认卡片实际约 5.1~5.4px），两环净间距默认约 7.3~7.8px；
    线宽与间距随环径等比缩放并夹取上下限。输出四周另留 RING_GLOW_PAD 透明像素承载柔光晕。
    层次：① 外层柔光晕（加粗 1.5px + 高斯模糊，等效 1× 半径约 5~6.6px，较原参数收紧约 18%，
             透明度 52%，working 再 +18%）
          ② 清晰底轨（同宽、颜色略压暗，不模糊） ③ 清晰彩色进度弧
          ④ 弧线中心 25% 白色高光细芯线（灯管质感）。
    """
    if not HAS_PIL:
        return None
    base = int(RING_IMG_SIZE if img_size is None else max(40, img_size))
    pad = RING_GLOW_PAD
    out_size = base + 2 * pad
    outer_r, outer_w, inner_r, inner_w, _ring_gap = ring_geometry(base)
    ss = RING_SS
    big = out_size * ss
    center = big / 2.0
    glow_blur = max(6.0, min(8.0, base / 16.0)) * RING_GLOW_BLUR_FACTOR * ss
    glow_opacity = min(0.62, 0.52 * (1.18 if working else 1.0))

    rings = ((outer_r, outer_w, outer_ratio, status_color(outer_ratio)),
             (inner_r, inner_w, inner_ratio, status_color(inner_ratio)))

    # ① 柔光晕：独立遮罩加粗后高斯模糊，压透明度后以纯色 RGBA 合成（避免黑边污染）
    glow = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    for radius_1x, width_1x, ratio, color in rings:
        if not isinstance(ratio, (int, float)):
            continue
        ratio = max(0.0, min(1.0, float(ratio)))
        if ratio <= 0.001:
            continue  # 0%：不加光晕，仅保留清晰底轨
        mask = Image.new("L", (big, big), 0)
        md = ImageDraw.Draw(mask)
        _draw_ring_arc(md, center, radius_1x * ss,
                       (width_1x + 1.5) * ss, ratio, 255)
        mask = mask.filter(ImageFilter.GaussianBlur(radius=glow_blur))
        mask = mask.point(lambda v, k=glow_opacity: int(min(255, v * k)))
        rgb = _hex_rgb(color)
        layer = Image.new("RGBA", (big, big), rgb + (0,))
        layer.putalpha(mask)
        glow.alpha_composite(layer)

    img = glow
    draw = ImageDraw.Draw(img)
    # ② 清晰底轨 / ③ 彩色进度弧 / ④ 高光细芯线（均不参与模糊，边缘保持锐利）
    for radius_1x, width_1x, ratio, color in rings:
        r_big = radius_1x * ss
        w_big = int(round(width_1x * ss))
        box = (center - r_big, center - r_big, center + r_big, center + r_big)
        draw.ellipse(box, outline=RING_TRACK, width=w_big)
        if not isinstance(ratio, (int, float)):
            continue
        ratio = max(0.0, min(1.0, float(ratio)))
        if ratio <= 0.001:
            continue  # 0%：仅底轨，不画残点
        _draw_ring_arc(draw, center, r_big, w_big, ratio, color)
        highlight = _mix_white(color, 0.25)
        hl_big = max(int(round(ss * 0.75)), int(round(w_big * 0.36)))
        # 高光细芯线严格居中于彩色光弧内（PIL 描边自外缘向内生长，故半径需内缩半个差值）
        hl_r_big = r_big - max(0.0, (w_big - hl_big) / 2.0)
        _draw_ring_arc(draw, center, hl_r_big, hl_big, ratio, highlight)
    return img.resize((out_size, out_size), Image.LANCZOS)


def _bar_glow_params(row_count):
    """底部进度条按行数返回 (模糊半径, 柔光透明度, 上下留白)：与双同心环同源的 OLED 灯管参数。

    1 行粗条 4.5px / 48%；2 行中条 2.8px / 40%；3 行细条 1.8px / 33%（克制收敛，避免多行粘连）。
    """
    if row_count <= 1:
        blur, opacity = 4.5, 0.48
    elif row_count == 2:
        blur, opacity = 2.8, 0.40
    else:
        blur, opacity = 1.8, 0.33
    pad = int(math.ceil(blur * 2.0)) + 1
    return blur, opacity, pad


def draw_bar_rows_pil(width, rows, bar_h, bar_gap, fill_color):
    """Pillow 2× 超采样绘制 1~3 行等比例 OLED 灯管进度条（与双同心环同源的四层发光材质）。

    四层合成：① 干净极暗底槽（BAR_TRACK，无发光）
              → ② 柔和外晕 Bloom（已填充光条遮罩高斯模糊，半径/透明度按行数自动收敛）
              → ③ 清晰主体光条
              → ④ 中心细亮芯（混入约 27% 白色：1 行约 2px、2 行约 1px、3 行中心 1px 适度提亮）
    最后在整条 30 天宽度的精确 1/3（10 天）与 2/3（20 天）位置压上 1px 半透明暗色 HUD 微刻痕：
    高度刚好覆盖每行光条本身，各行 / 各卡片垂直对齐，不额外添加数字或密集小格。
    返回 RGBA 图（宽 width，高 total_h + 2*pad）；未安装 Pillow 返回 None。
    """
    if not HAS_PIL:
        return None
    n = max(1, len(rows))
    blur_r, opacity, pad = _bar_glow_params(n)
    w = max(8, int(round(width)))
    h = max(2, int(round(bar_h)))
    gap = max(1, int(round(bar_gap)))
    total_h = n * h + (n - 1) * gap
    out_h = total_h + 2 * pad
    ss = 2
    W, H = w * ss, out_h * ss
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(out)
    # ① 干净极暗底槽（不发光，未填充部分保持哑光）
    for i in range(n):
        y0 = (pad + i * (h + gap)) * ss
        d.rounded_rectangle((0, y0, W - 1, y0 + h * ss - 1),
                            radius=(h * ss) / 2.0, fill=BAR_TRACK)
    # 已填充进度：构建遮罩，供 Bloom 与主体光条共用
    mask = Image.new("L", (W, H), 0)
    md = ImageDraw.Draw(mask)
    shapes = []
    for i, ratio in enumerate(rows):
        if not isinstance(ratio, (int, float)):
            continue
        ratio = max(0.0, min(1.0, float(ratio)))
        if ratio <= 0.001:
            continue
        y0 = (pad + i * (h + gap)) * ss
        HB = h * ss
        if ratio >= 0.999:
            fw = W
        else:
            fw = max(HB, int(round(W * ratio)))
        fw = max(HB, min(W, fw))
        box = (0, y0, fw - 1, y0 + HB - 1)
        radius = HB / 2.0
        shapes.append((y0, box, radius, fw, HB))
        md.rounded_rectangle(box, radius=radius, fill=255)
    if shapes:
        # ② 柔和外晕 Bloom：遮罩高斯模糊 → 压透明度 → 以纯色 RGBA 合成（避免透明黑边）
        glow_mask = mask.filter(ImageFilter.GaussianBlur(radius=blur_r * ss))
        glow_mask = glow_mask.point(lambda v, k=opacity: int(min(255, v * k)))
        rgb = _hex_rgb(fill_color)
        glow_layer = Image.new("RGBA", (W, H), rgb + (0,))
        glow_layer.putalpha(glow_mask)
        out.alpha_composite(glow_layer)
        d = ImageDraw.Draw(out)
        # ③ 清晰实心主体光条
        for _y0, box, radius, _fw, _HB in shapes:
            d.rounded_rectangle(box, radius=radius, fill=fill_color)
        # ④ 中心细亮芯：集中在光条垂直中轴线上，与两端圆头同心内嵌
        core_px = 2.0 if n <= 1 else 1.0
        hl_rgba = _mix_white(fill_color, 0.27) + (255,)
        for y0, _box, _radius, fw, HB in shapes:
            HBc = max(2, int(round(core_px * ss)))
            if n >= 3:
                HBc = max(2, min(HBc, HB - 2))  # 3 行细条上下仍保留彩色边缘
            yc = y0 + int(round((HB - HBc) / 2.0))
            r_cap = HB / 2.0
            r_core = HBc / 2.0
            x1 = int(round(r_cap - r_core))
            x2 = int(round(fw - 1 - r_cap + r_core))
            if x2 < x1:
                x1 = x2 = fw // 2
            d.rounded_rectangle((x1, yc, x2, yc + HBc - 1),
                                radius=r_core, fill=hl_rgba)
    out1 = out.resize((w, out_h), Image.LANCZOS)
    # ⑤ HUD 微刻痕：10 天 / 20 天（1/3、2/3）——1px 半透明暗色，仅覆盖每行光条高度，所有行/卡片垂直对齐
    tick_layer = Image.new("RGBA", (w, out_h), (0, 0, 0, 0))
    td = ImageDraw.Draw(tick_layer)
    tick_fill = _hex_rgb(BAR_TICK_COLOR) + (BAR_TICK_ALPHA,)
    x_t1 = max(1, min(w - 2, int(round(w / 3.0))))
    x_t2 = max(1, min(w - 2, int(round(w * 2.0 / 3.0))))
    if x_t2 <= x_t1:
        x_t2 = min(w - 1, x_t1 + 1)
    for i in range(n):
        ty0 = pad + i * (h + gap)
        ty1 = ty0 + h - 1
        td.rectangle((x_t1, ty0, x_t1, ty1), fill=tick_fill)
        td.rectangle((x_t2, ty0, x_t2, ty1), fill=tick_fill)
    return Image.alpha_composite(out1, tick_layer)


def draw_active_capsule_pil(width, height):
    """working 态胶囊背景：暗绿底 + 极柔和内侧渐变绿光 + 清晰亮绿边框；无 Pillow 返回 None。"""
    if not HAS_PIL:
        return None
    w = max(2, int(round(width)))
    h = max(2, int(round(height)))
    ss = 3
    W, H = w * ss, h * ss
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # 与 idle / offline 胶囊保持完全一致的 8px 柔和圆角
    radius = min(float(ACTIVITY_RADIUS), h / 2.0) * ss
    box = (0, 0, W - 1, H - 1)
    d.rounded_rectangle(box, radius=radius, fill="#152e21")
    # 内侧极柔和的暗绿渐变内发光：模糊描边作遮罩并裁切在胶囊内部
    glow_mask = Image.new("L", (W, H), 0)
    gd = ImageDraw.Draw(glow_mask)
    gd.rounded_rectangle(box, radius=radius, outline=255,
                         width=max(2, int(round(1.6 * ss))))
    glow_mask = glow_mask.filter(ImageFilter.GaussianBlur(radius=2.4 * ss))
    base_alpha = img.split()[3]
    glow_mask = ImageChops.multiply(glow_mask, base_alpha)
    glow_mask = glow_mask.point(lambda v: int(min(255, v * 0.42)))
    g_rgb = _hex_rgb(GREEN)
    layer = Image.new("RGBA", (W, H), g_rgb + (0,))
    layer.putalpha(glow_mask)
    img.alpha_composite(layer)
    # 清晰亮绿边框
    d = ImageDraw.Draw(img)
    d.rounded_rectangle(box, radius=radius, outline=GREEN,
                        width=max(1, int(round(1.0 * ss))))
    return img.resize((w, h), Image.LANCZOS)


def draw_led_glow_pil(color_hex, size=24):
    """working 态圆点的柔和 LED 光晕 RGBA 贴图；未安装 Pillow 返回 None。"""
    if not HAS_PIL:
        return None
    ss = 4
    S = size * ss
    mask = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(mask)
    c = S / 2.0
    r = 4.2 * ss
    d.ellipse((c - r, c - r, c + r, c + r), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(radius=4.2 * ss))
    mask = mask.point(lambda v: int(min(255, v * 1.55)))
    rgb = _hex_rgb(color_hex)
    layer = Image.new("RGBA", (S, S), rgb + (0,))
    layer.putalpha(mask)
    return layer.resize((size, size), Image.LANCZOS)


def draw_mini_ring_pil(ratio, size=20, working=False):
    """吸附预览条迷你 OLED 发光圆环：复用 4× 超采样 + 柔光辉光 + 高光细芯管线；无 Pillow 返回 None。"""
    if not HAS_PIL:
        return None
    size = int(max(12, size))
    pad = MINI_RING_PAD
    out_size = size + 2 * pad
    ss = RING_SS
    big = out_size * ss
    center = big / 2.0
    radius = max(4.0, size / 2.0 - 0.8) * ss
    width = max(1.6, size * 0.115) * ss
    valid = isinstance(ratio, (int, float))
    rr = max(0.0, min(1.0, float(ratio))) if valid else None
    color = status_color(rr) if valid else TEXT_DIM
    glow_blur = max(1.5, size * 0.08) * ss
    glow_opacity = min(0.66, 0.55 * (1.18 if working else 1.0))
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    # ① 外层柔光晕
    if valid and rr > 0.001:
        mask = Image.new("L", (big, big), 0)
        md = ImageDraw.Draw(mask)
        _draw_ring_arc(md, center, radius, width + 1.5 * ss, rr, 255)
        mask = mask.filter(ImageFilter.GaussianBlur(radius=glow_blur))
        mask = mask.point(lambda v, k=glow_opacity: int(min(255, v * k)))
        layer = Image.new("RGBA", (big, big), _hex_rgb(color) + (0,))
        layer.putalpha(mask)
        img.alpha_composite(layer)
    draw = ImageDraw.Draw(img)
    w_px = max(1, int(round(width)))
    # ② 清晰底轨（获取失败 / 无数据时用更易辨识的暗灰空底轨）
    track_col = RING_TRACK if valid else MINI_RING_EMPTY_TRACK
    draw.ellipse((center - radius, center - radius, center + radius, center + radius),
                 outline=track_col, width=w_px)
    # ③ 彩色进度弧 + ④ 居中白色高光细芯
    if valid and rr > 0.001:
        _draw_ring_arc(draw, center, radius, w_px, rr, color)
        hl_w = max(1, int(round(w_px * 0.36)))
        hl_r = radius - max(0.0, (w_px - hl_w) / 2.0)
        _draw_ring_arc(draw, center, hl_r, hl_w, rr, _mix_white(color, 0.26))
    return img.resize((out_size, out_size), Image.LANCZOS)


def _peek_shape_points(w, h, edge, r=PEEK_RADIUS, steps=10):
    """预览条面板轮廓点（顺时针）：贴屏侧两角直角齐平，向内侧两角为半径 r 的圆角。"""
    w = float(w)
    h = float(h)
    r = max(0.0, min(float(r), w / 2.0, h / 2.0))
    tl = edge == "right"      # 贴右屏：内侧在左
    tr = edge == "left"       # 贴左屏：内侧在右
    br = edge in ("left", "top")
    bl = edge in ("right", "top")
    pts = []

    def arc(cx, cy, a0, a1):
        for i in range(steps + 1):
            a = math.radians(a0 + (a1 - a0) * i / float(steps))
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))

    pts.append((r, 0.0) if tl else (0.0, 0.0))          # 顶边起点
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


def _glass_base_colors(glass_opacity):
    """黑曜石玻璃底板上下渐变色（严格落在 #0a0d13~#0d1118 极深蓝黑区间）：通透度越高越深邃。"""
    op = max(GLASS_OPACITY_MIN, min(GLASS_OPACITY_MAX, float(glass_opacity)))
    t = (op - GLASS_OPACITY_MIN) / float(GLASS_OPACITY_MAX - GLASS_OPACITY_MIN)
    top = lerp_color("#0c1017", "#0a0d13", t)
    bot = lerp_color("#0a0d13", "#080b10", t)
    return top, bot


def _glass_rim_color_at(x, y, w, h):
    """1px 锐利切面高光棱边：左上角约 45% 冷白，沿顶边平滑衰减到两侧暗灰；底边压暗收细。"""
    span = max(3.0, min(14.0, min(w, h) * 0.45))
    d_top, d_bot = y, h - y
    d_left, d_right = x, w - x
    w_top = max(0.0, 1.0 - d_top / span)
    w_bot = max(0.0, 1.0 - d_bot / span)
    w_left = max(0.0, 1.0 - d_left / span)
    w_right = max(0.0, 1.0 - d_right / span)
    nx = max(0.0, min(1.0, x / max(1.0, w)))
    ny = max(0.0, min(1.0, y / max(1.0, h)))
    # 顶边：左上角约 45% 冷白，向右按 1.15 次幂平滑衰减至暗灰（约 6%）
    a_top = w_top * (0.06 + 0.39 * ((1.0 - nx) ** 1.15))
    col_top = (242, 248, 255)
    # 左侧 / 右侧：暗灰细棱，自上而下轻微收暗
    a_left = w_left * (0.055 + 0.085 * (1.0 - ny))
    col_left = _hex_rgb("#93a3b3")
    a_right = w_right * (0.04 + 0.05 * (1.0 - ny))
    col_right = _hex_rgb("#6d7c8b")
    # 底边：压暗收细，仅保留极弱轮廓
    a_bot = w_bot * 0.02
    col_bot = (58, 70, 84)
    parts = ((a_top, col_top), (a_left, col_left),
             (a_right, col_right), (a_bot, col_bot))
    a = max(p[0] for p in parts)
    if a <= 1e-6:
        return col_right + (0,)
    # 颜色按 alpha 平方加权，保证左上冷白不被相邻侧边暗灰稀释
    wsum = sum(p[0] * p[0] for p in parts)
    rgb = tuple(
        int(round(sum((p[0] * p[0]) * p[1][i] for p in parts) / wsum))
        for i in range(3))
    return rgb + (int(round(max(0.02, min(0.45, a)) * 255)),)


def _stroke_glass_rim(img, path_pts, w, h, ss, width_px=GLASS_RIM_WIDTH):
    """沿路径绘制 1px 锐利角度渐变高光棱线（无模糊 Bloom，原地 alpha 合成到 img）。"""
    rim = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(rim)
    wpx = max(1, int(round(width_px * ss)))
    # 细分长直边，让角度渐变色沿顶边 / 侧边连续平滑变化（而非整段单色）
    dense = []
    n = len(path_pts)
    for i in range(n):
        p0 = path_pts[i]
        p1 = path_pts[(i + 1) % n]
        seg = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
        steps = max(1, int(math.ceil(seg / max(1.0, 3.0 * ss))))
        for k in range(steps):
            t = k / float(steps)
            dense.append((p0[0] + (p1[0] - p0[0]) * t,
                          p0[1] + (p1[1] - p0[1]) * t))
    m = len(dense)
    for i in range(m):
        p0 = dense[i]
        p1 = dense[(i + 1) % m]
        mx = (p0[0] + p1[0]) / (2.0 * ss)
        my = (p0[1] + p1[1]) / (2.0 * ss)
        col = _glass_rim_color_at(mx, my, w, h)
        d.line([p0, p1], fill=col, width=wpx)
    r = wpx / 2.0
    for p in dense:
        col = _glass_rim_color_at(p[0] / ss, p[1] / ss, w, h)
        d.ellipse((p[0] - r, p[1] - r, p[0] + r, p[1] + r), fill=col)
    img.alpha_composite(rim)


def _glass_sheen_layer(size, top_ratio=0.34, max_alpha=GLASS_SHEEN_MAX_ALPHA):
    """顶部弧面反光层（已去雾）：max_alpha=0 时返回全透明图层，不再铺灰白雾层。"""
    W, H = size
    sheen = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    max_a = int(round(max_alpha * 255.0))
    if max_a <= 0:
        return sheen
    sd = ImageDraw.Draw(sheen)
    sheen_h = max(1, int(round(H * top_ratio)))
    rgb = (229, 241, 255)
    for yy in range(sheen_h):
        t = yy / float(max(1, sheen_h - 1))
        alpha = int(round(max_a * ((1.0 - t) ** 1.55)))
        if alpha > 0:
            sd.line([(0, yy), (W, yy)], fill=rgb + (alpha,))
    return sheen


def draw_glass_backdrop_pil(width, height, radius=GLASS_PANEL_RADIUS,
                            glass_opacity=GLASS_OPACITY_DEFAULT):
    """主面板黑曜石玻璃底图：极深蓝黑渐变 + 1px 锐利切面高光棱线（无灰白雾层）。"""
    if not HAS_PIL:
        return None
    w, h = max(16, int(round(width))), max(16, int(round(height)))
    ss = 3
    W, H = w * ss, h * ss
    top_hex, bot_hex = _glass_base_colors(glass_opacity)
    top_rgb, bot_rgb = _hex_rgb(top_hex), _hex_rgb(bot_hex)
    base = Image.new("RGBA", (W, H), (0, 0, 0, 255))
    d = ImageDraw.Draw(base)
    for yy in range(H):
        t = yy / float(max(1, H - 1))
        col = tuple(int(round(top_rgb[i] + (bot_rgb[i] - top_rgb[i]) * t)) for i in range(3))
        d.line([(0, yy), (W, yy)], fill=col + (255,))
    # 棱线中心对齐最外圈像素中心（inset=0.5px），保证 1px 锐利切面不被超采样摊成 2px
    pts = [(px * ss, py * ss)
           for px, py in _rounded_rect_points(w, h, radius, inset=0.5, steps=12)]
    _stroke_glass_rim(base, pts, w, h, ss, width_px=GLASS_RIM_WIDTH)
    return base.resize((w, h), Image.LANCZOS)


def draw_peek_frame_pil(width, height, edge, material=MATERIAL_MATTE,
                        glass_opacity=GLASS_OPACITY_DEFAULT):
    """预览条面板底板：经典哑光（深色渐变 + 1px 细边）或黑曜石液态玻璃（深黑底 + 1px 锐利棱线）。"""
    if not HAS_PIL:
        return None
    w, h = max(8, int(round(width))), max(8, int(round(height)))
    ss = 3
    W, H = w * ss, h * ss
    outer = [(x * ss, y * ss) for x, y in _peek_shape_points(w, h, edge, PEEK_RADIUS, steps=12)]
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).polygon(outer, fill=255)
    if material == MATERIAL_LIQUID:
        top_hex, bot_hex = _glass_base_colors(glass_opacity)
    else:
        top_hex, bot_hex = "#141a24", "#0a0e14"
    top_rgb, bot_rgb = _hex_rgb(top_hex), _hex_rgb(bot_hex)
    grad = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grad)
    for yy in range(H):
        t = yy / float(max(1, H - 1))
        col = tuple(int(round(top_rgb[i] + (bot_rgb[i] - top_rgb[i]) * t)) for i in range(3))
        gd.line([(0, yy), (W, yy)], fill=col + (255,))
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)
    if material == MATERIAL_LIQUID:
        # 1px 锐利切面高光棱线（左上角约 45% 冷白 → 两侧暗灰，无模糊 Bloom / 无顶部灰白雾层）
        # 棱线中心对齐最外圈像素中心（+0.5px），保证 1px 锐利切面
        inset = max(1.0, PEEK_RADIUS - 0.5)
        border = [((x + 0.5) * ss, (y + 0.5) * ss)
                  for x, y in _peek_shape_points(w - 1, h - 1, edge, inset, steps=12)]
        _stroke_glass_rim(img, border, w, h, ss, width_px=GLASS_RIM_WIDTH)
        return img.resize((w, h), Image.LANCZOS)
    # 经典哑光：1px 细亮边（与旧版完全一致）
    inset = max(1.0, PEEK_RADIUS - 1.0)
    border = [((x + 1.0) * ss, (y + 1.0) * ss)
              for x, y in _peek_shape_points(w - 2, h - 2, edge, inset, steps=12)]
    d = ImageDraw.Draw(img)
    d.line(border + [border[0]], fill=_hex_rgb(PEEK_BORDER) + (255,),
           width=max(1, ss), joint="curve")
    return img.resize((w, h), Image.LANCZOS)


def round_rect(canvas, x1, y1, x2, y2, r, **kw):
    """画圆角矩形（以平滑多边形近似）。"""
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
           x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
           x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(pts, smooth=True, **kw)


# ---------------- 实时额度数据源（ZCode / 智谱 BigModel） ----------------
BIGMODEL_API = "https://open.bigmodel.cn/api/monitor/usage/quota/limit"
ZCODE_CONFIG = os.path.join(os.path.expanduser("~"), ".zcode", "v2", "config.json")
LIVE_REFRESH_SEC = 300  # 实时额度刷新间隔
CODEX_AUTH = os.path.join(os.path.expanduser("~"), ".codex", "auth.json")
CODEX_USAGE_API = "https://chatgpt.com/backend-api/wham/usage"

LIVE_SOURCES = {
    "codex": {"label": "Codex · ChatGPT",
              "matches": [("primary", "5 小时窗口"), ("secondary", "每周额度")]},
    "antigravity": {"label": "Antigravity · Google",
                    "matches": [("5h", "5 小时窗口"), ("weekly", "每周额度")]},
    "bigmodel": {"label": "ZCode · 智谱 BigModel",
                 "matches": [("3/5", "5 小时窗口"), ("6/1", "月度额度")]},
    "bailian": {"label": "Token Plan · 阿里云百炼",
                "matches": [("month", "月度额度")]},
}

BAILIAN_CLI = os.path.join(os.environ.get("APPDATA", ""), "npm", "node_modules",
                           "bailian-cli", "dist", "bailian.mjs")
BAILIAN_AUTH_RE = re.compile(
    r"not authenticated|authenticated:\s*false|not logged in|unauthori[sz]ed"
    r"|\b401\b|\"code\"\s*:\s*3\b|token[^\n]{0,30}(expired|invalid)"
    r"|session[^\n]{0,60}expired|login required|未登录|登录态?[^\n]{0,8}(失效|过期)"
    r"|请(重新)?登录", re.I)


def live_source_label(source):
    return (LIVE_SOURCES.get(source) or {}).get("label", source or "未知来源")


def live_match_label(source, key):
    for k, label in (LIVE_SOURCES.get(source) or {}).get("matches", []):
        if k == key:
            return label
    return key or "未选择"


def bigmodel_api_keys():
    """从 zcode 配置中取智谱 API Key，优先指向 open.bigmodel.cn 的 provider。"""
    try:
        with open(ZCODE_CONFIG, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        return []
    providers = cfg.get("provider") or {}
    preferred, others = [], []
    for p in providers.values():
        opts = p.get("options") or {}
        key = (opts.get("apiKey") or "").strip()
        if not key:
            continue
        base = opts.get("baseURL") or ""
        (preferred if "bigmodel.cn" in base else others).append(key)
    return preferred + others


def fetch_codex_usage():
    """用 Codex 登录令牌查询 ChatGPT 用量，返回 {"primary"/"secondary": {...}}。"""
    try:
        with open(CODEX_AUTH, "r", encoding="utf-8") as f:
            auth = json.load(f)
    except (OSError, ValueError):
        raise RuntimeError("未找到 Codex 登录凭证")
    tokens = auth.get("tokens") or {}
    access = tokens.get("access_token")
    if not access:
        raise RuntimeError("Codex 未登录")
    headers = {
        "Authorization": "Bearer " + access,
        "User-Agent": "codex-cli/0.174.0",
        "origin": "https://chatgpt.com",
        "referer": "https://chatgpt.com/",
        "Accept": "application/json",
    }
    if tokens.get("account_id"):
        headers["chatgpt-account-id"] = tokens["account_id"]
    req = urllib.request.Request(CODEX_USAGE_API, headers=headers)
    with urllib.request.urlopen(req, timeout=8) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    rl = payload.get("rate_limit") or {}
    out = {}
    for field, key in (("primary_window", "primary"),
                       ("secondary_window", "secondary")):
        w = rl.get(field)
        if not isinstance(w, dict):
            continue
        used = w.get("used_percent")
        if not isinstance(used, (int, float)):
            continue
        ratio = max(0.0, min(1.0, 1.0 - used / 100.0))
        out[key] = {
            "ratio": ratio,
            "next_reset": w.get("reset_at"),
            "detail": "剩余 %d%%" % round(ratio * 100),
        }
    if not out:
        raise RuntimeError("接口未返回额度窗口")
    return out


def fetch_bigmodel_limits():
    """请求智谱额度接口，返回 {"unit/number": {...}}；全部凭证失败时抛异常。"""
    keys = bigmodel_api_keys()
    if not keys:
        raise RuntimeError("未找到 zcode 登录凭证")
    last_err = None
    for key in keys:
        req = urllib.request.Request(BIGMODEL_API, headers={
            "Authorization": "Bearer " + key,
            "Accept": "application/json",
        })
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last_err = exc
            continue
        except Exception as exc:
            last_err = exc
            continue
        data = payload.get("data") or {}
        limits = data.get("limits") or []
        if not limits:
            last_err = RuntimeError("接口未返回额度数据")
            continue
        out = {}
        for it in limits:
            total = it.get("usage")
            rem = it.get("remaining")
            used = it.get("currentValue")
            if rem is None and isinstance(total, (int, float)) \
                    and isinstance(used, (int, float)):
                rem = total - used
            if not isinstance(total, (int, float)) or total <= 0 \
                    or not isinstance(rem, (int, float)):
                continue
            ms = it.get("nextResetTime")
            out["%s/%s" % (it.get("unit"), it.get("number"))] = {
                "ratio": max(0.0, min(1.0, rem / total)),
                "next_reset": (ms / 1000.0) if isinstance(ms, (int, float)) and ms > 0 else None,
                "detail": "%d / %d" % (int(rem), int(total)),
            }
        if not out:
            last_err = RuntimeError("额度数据不完整")
            continue
        return out
    raise RuntimeError("额度接口请求失败" if last_err is None else str(last_err)[:80])


def find_node_executable():
    """优先从 PATH 查找 node，其次从环境变量推断常见安装目录（不写死盘符路径）。"""
    p = shutil.which("node")
    if p:
        return p
    candidates = []
    for env_key in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env_key)
        if base:
            candidates.append(os.path.join(base, "nodejs", "node.exe"))
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(os.path.join(local, "Programs", "nodejs", "node.exe"))
    for cand in candidates:
        if os.path.exists(cand):
            return cand
    return None


def fetch_bailian_usage():
    """调用百炼 CLI 查询 Token Plan 配额，返回 {"month": {...}}。"""
    if not os.path.exists(BAILIAN_CLI):
        raise RuntimeError("未找到 bailian-cli")
    node = find_node_executable()
    if not node:
        raise RuntimeError("未找到 node")
    flags = 0x08000000 if os.name == "nt" else 0  # 隐藏控制台窗口
    try:
        proc = subprocess.run(
            [node, BAILIAN_CLI, "usage", "token-plan", "--output", "json"],
            capture_output=True, text=True, timeout=30, creationflags=flags)
    except subprocess.TimeoutExpired:
        raise RuntimeError("bl 命令超时")
    except OSError as exc:
        raise RuntimeError("bl 命令失败：%s" % exc)

    text = proc.stdout or ""
    start, end = text.find("{"), text.rfind("}")
    body = None
    if 0 <= start < end:
        try:
            body = json.loads(text[start:end + 1])
        except ValueError:
            body = None
    if isinstance(body, dict) and isinstance(body.get("per1MonthPercentage"), (int, float)):
        if body.get("hasQuotaData") is False:
            raise RuntimeError("Token Plan 暂无额度数据")
        used = float(body["per1MonthPercentage"])
        ratio = max(0.0, min(1.0, 1.0 - used))
        ms = body.get("per1MonthResetTime")
        return {"month": {
            "ratio": ratio,
            "next_reset": (ms / 1000.0) if isinstance(ms, (int, float)) and ms > 0 else None,
            "detail": "剩余 %d%%" % round(ratio * 100),
        }}
    combined = "%s\n%s" % (proc.stdout or "", proc.stderr or "")
    if BAILIAN_AUTH_RE.search(combined):
        raise RuntimeError("AUTH:登录已过期")
    raise RuntimeError("bl 输出无法解析")


AGY_DAEMON_DIR = os.path.join(HOME_DIR, ".gemini", "antigravity", "daemon")
AGY_QUOTA_RPC = "/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary"


def fetch_antigravity_usage():
    """通过 Antigravity 本地 language_server 读取 Gemini Models 的 5 小时 / 周额度。

    本机实测：Antigravity 运行时会在 ~/.gemini/antigravity/daemon/hub_<port>.json
    写入本地 httpPort 与 csrfToken；向
      http://127.0.0.1:<port>/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary
    发送 POST {}（带 x-codeium-csrf-token）返回 groups[].buckets[]，其中
    Gemini Models 组包含：
      - window == "5h"      → 5 小时窗口剩余比例 + resetTime（UTC）
      - window == "weekly"  → 每周额度剩余比例 + resetTime（UTC）
    返回 {"5h": {...}, "weekly": {...}}；Antigravity 未运行或接口无数据时抛异常。
    """
    try:
        names = [n for n in os.listdir(AGY_DAEMON_DIR)
                 if n.startswith("hub_") and n.endswith(".json")]
    except OSError:
        names = []
    hubs = sorted((os.path.join(AGY_DAEMON_DIR, n) for n in names),
                  key=lambda p: os.path.getmtime(p), reverse=True)[:5]
    last_err = None
    for hub in hubs:
        try:
            with open(hub, "r", encoding="utf-8") as f:
                info = json.load(f)
            port = int(info.get("httpPort") or 0)
            token = info.get("csrfToken") or ""
            if port <= 0 or not token:
                continue
            req = urllib.request.Request(
                "http://127.0.0.1:%d%s" % (port, AGY_QUOTA_RPC),
                data=b"{}",
                headers={"Content-Type": "application/json",
                         "x-codeium-csrf-token": token})
            with urllib.request.urlopen(req, timeout=4) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            last_err = exc
            continue
        groups = (payload.get("response") or {}).get("groups") or []
        group = None
        for g in groups:
            if "gemini" in (g.get("displayName") or "").lower():
                group = g
                break
        if group is None and groups:
            group = groups[0]
        out = {}
        for b in (group or {}).get("buckets") or []:
            bid = (b.get("bucketId") or "").lower()
            win = (b.get("window") or "").lower()
            if win == "5h" or "5h" in bid:
                key = "5h"
            elif win == "weekly" or "week" in win or "weekly" in bid:
                key = "weekly"
            else:
                continue
            frac = b.get("remainingFraction")
            if not isinstance(frac, (int, float)):
                continue
            ratio = max(0.0, min(1.0, float(frac)))
            out[key] = {
                "ratio": ratio,
                "next_reset": _parse_utc_timestamp(b.get("resetTime")),
                "detail": "剩余 %d%%" % round(ratio * 100),
            }
        if out:
            return out
        last_err = RuntimeError("Antigravity 未返回额度窗口")
    if last_err is not None and not isinstance(last_err, RuntimeError):
        raise RuntimeError("Antigravity 未运行或本地服务未就绪")
    raise RuntimeError(str(last_err)[:80] if last_err else "Antigravity 未运行或本地服务未就绪")


LIVE_FETCHERS = {"codex": fetch_codex_usage, "antigravity": fetch_antigravity_usage,
                 "bigmodel": fetch_bigmodel_limits, "bailian": fetch_bailian_usage}

_TRANSIENT_HINTS = ("urlopen error", "ssl", "eof", "timed out", "timeout",
                    "connection", "remote end closed", "429", "500", "502",
                    "503", "504")


def is_transient_error(msg):
    """网络类临时错误可重试；登录失效（AUTH:）等配置问题不重试。"""
    if not msg or msg.startswith("AUTH:"):
        return False
    if "超时" in msg:
        return True
    low = msg.lower()
    return any(k in low for k in _TRANSIENT_HINTS)


# ---------------- 实时活跃状态探测 ----------------
# 6 个软件各自的工作状态依据（全部只做 stat / 读日志尾部，不做阻塞网络请求）：
#   Codex       ~/.codex/sessions/**/*.jsonl 写入（含恢复的旧日期会话）
#   ZCode       ~/.zcode/cli/log/zcode-YYYY-MM-DD.jsonl 里最近一条非心跳事件
#   Antigravity ~/.gemini/antigravity/brain/*/.system_generated/messages/* 写入
#   DSH         ~/.dsh 会话投影缓存 / 会话归档 / .dshw-turn.json 写入
#   Gemini      %LOCALAPPDATA%/Google/Gemini/logs/gemini.log 的 turn_lifecycle 状态
#   TRAE        %APPDATA%/Trae CN/ModularData/ai-agent/database.db(-wal) 写入
ACTIVITY_NAMES = ["Codex", "ZCode", "Antigravity", "DSH", "Gemini", "TRAE"]
ACTIVITY_WINDOW_SEC = 90        # 最近一次活动写入距今 ≤ 90 秒视为“工作中”
ACTIVITY_CACHE_SEC = 2.5        # 后台探针刷新间隔（每 2–3 秒检查一次；主线程只读缓存）
ACTIVITY_STATES = ("offline", "idle", "working")
ACTIVITY_TAIL_BYTES = 128 * 1024

# 状态栏三态检测的默认进程名 / 窗口标题关键词（可在 ⚙ 设置 → 状态栏设置中修改或清空）
ACTIVITY_DEFAULT_RULES = {
    "Codex": {"process_names": "Codex.exe", "window_keywords": "codex"},
    "ZCode": {"process_names": "ZCode.exe", "window_keywords": "zcode, 智谱"},
    "Antigravity": {"process_names": "Antigravity.exe", "window_keywords": "antigravity"},
    "DSH": {"process_names": "DeepSeek Harness.exe, dsh.exe",
            "window_keywords": "deepseek harness, dsh"},
    "Gemini": {"process_names": "Gemini.exe", "window_keywords": "gemini"},
    "TRAE": {"process_names": "Trae CN.exe, Trae.exe, TRAE SOLO.exe",
             "window_keywords": "trae"},
}
GEMINI_ACTIVE_MAX_AGE = 30 * 60  # Gemini 残留 start 状态的最长有效期，避免崩溃后一直显示工作中

ZCODE_ACTIVE_EVENT_PREFIXES = ("turn.", "model.", "tool.", "ttft.", "session.event")
GEMINI_LOG = os.path.join(LOCALAPPDATA_DIR, "Google", "Gemini", "logs", "gemini.log")
GEMINI_TURN_RE = re.compile(r"\[turn_lifecycle\].*phase and clientTools:\s*(start|complete)\b")
LOG_TS_RE = re.compile(r"^\[([0-9T:.\-]+Z?)\]")
TRAE_AGENT_DB_ROOTS = [os.path.join(APPDATA_DIR, name, "ModularData", "ai-agent")
                       for name in ("Trae CN", "TRAE SOLO CN", "TRAE SOLO")]


def _activity_result(newest_mtime, now, basis):
    """按“最近一次写入距今是否 ≤ ACTIVITY_WINDOW_SEC”生成探针结果。"""
    if not newest_mtime:
        return {"active": False, "age": None, "basis": basis}
    age = max(0.0, now - newest_mtime)
    return {"active": age <= ACTIVITY_WINDOW_SEC, "age": age, "basis": basis}


def _parse_utc_timestamp(ts):
    """把日志中的 ISO-8601 UTC 时间（如 2026-12-20T10:04:09.598Z）转成 Unix 秒。"""
    if not isinstance(ts, str) or not ts:
        return None
    s = ts.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.timestamp()


def _tail_lines(path, max_bytes=ACTIVITY_TAIL_BYTES):
    """只读文件尾部若干 KB 并解码成行；首行可能被截断时丢弃。"""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            data = f.read()
    except OSError:
        return []
    lines = data.decode("utf-8", "replace").splitlines()
    if size > max_bytes and lines:
        lines = lines[1:]
    return lines


def _probe_codex_activity(now):
    """Codex：~/.codex/sessions/**/rollout-*.jsonl 的最新写入时间。

    恢复的旧会话可能位于任意历史日期目录（例如 2026/10/21），
    所以递归扫描整个 sessions 目录，而不是只看当天文件夹。仅 stat，后台线程执行。
    """
    root = os.path.join(HOME_DIR, ".codex", "sessions")
    newest = 0.0
    for d, _dirs, files in os.walk(root):
        for fn in files:
            if not fn.endswith(".jsonl"):
                continue
            try:
                m = os.path.getmtime(os.path.join(d, fn))
            except OSError:
                continue
            if m > newest:
                newest = m
    return _activity_result(newest, now, "~/.codex/sessions 会话写入")


def _probe_zcode_activity(now):
    """ZCode：读取 ~/.zcode/cli/log/zcode-YYYY-MM-DD.jsonl 尾部的事件时间戳。

    该日志空闲时也会每 ~60 秒写一条 zcode_protocol.process.memory_sample 心跳，
    因此不能看文件 mtime；改为找最近一条 turn./model./tool./ttft./session.event
    事件（真实对话、模型请求、工具调用才会产生），取其 timestamp 判断是否在工作。
    """
    log_dir = os.path.join(HOME_DIR, ".zcode", "cli", "log")
    newest = 0.0
    for offset in (0, 1):  # 跨午夜时回退到前一天
        day = datetime.now() - timedelta(days=offset)
        path = os.path.join(log_dir, "zcode-%s.jsonl" % day.strftime("%Y-%m-%d"))
        if not os.path.exists(path):
            continue
        for line in reversed(_tail_lines(path)):
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            event = rec.get("event") or ""
            if not event.startswith(ZCODE_ACTIVE_EVENT_PREFIXES):
                continue
            ts = _parse_utc_timestamp(rec.get("timestamp"))
            if ts is not None:
                newest = ts
                break
        break
    return _activity_result(newest, now, "~/.zcode/cli/log 非心跳事件")


def _probe_antigravity_activity(now):
    """Antigravity：~/.gemini/antigravity/brain/<会话>/.system_generated 下的实时写入。

    本机实测（会话运行期间逐秒采样）：真正随对话 / 工具执行更新 mtime 的是
      - brain/<sid>/.system_generated/messages/*          消息快照（单会话 200+ 个文件）
      - brain/<sid>/.system_generated/logs/transcript*.jsonl  流式转录（回合进行中持续写）
      - brain/<sid>/.system_generated/tasks/*、steps/     任务日志与步骤输出
    旧实现只取 os.listdir(messages)[:40]，单会话文件数超过 40 后会截断掉最新写入，
    导致一直误报待命；这里改为 os.scandir 全量遍历，不再截断（10 个会话共 367 个
    消息文件实测约 0.04 秒，由后台线程执行）。
    """
    brain = os.path.join(HOME_DIR, ".gemini", "antigravity", "brain")
    newest = 0.0
    try:
        sessions = [e for e in os.scandir(brain) if e.is_dir()]
    except OSError:
        sessions = []
    for sess in sessions:
        gen = os.path.join(sess.path, ".system_generated")
        for sub in ("messages", "tasks"):
            try:
                with os.scandir(os.path.join(gen, sub)) as it:
                    for entry in it:
                        try:
                            m = entry.stat().st_mtime
                        except OSError:
                            continue
                        if m > newest:
                            newest = m
            except OSError:
                pass
        for fn in ("transcript.jsonl", "transcript_full.jsonl"):
            try:
                m = os.path.getmtime(os.path.join(gen, "logs", fn))
            except OSError:
                continue
            if m > newest:
                newest = m
        try:
            m = os.stat(os.path.join(gen, "steps")).st_mtime
        except OSError:
            m = 0.0
        if m > newest:
            newest = m
    return _activity_result(newest, now, "~/.gemini/antigravity/brain 会话消息/转录写入")


def _probe_dsh_activity(now):
    """DSH（DeepSeek Harness）：本地会话文件的写入时间。

    依据：
      - ~/.dsh/storages/session_projcache/sessions/*.json  会话投影缓存（回合中持续落盘）
      - ~/.dsh/sessions/**/session.v4.jsonl.zstd           会话正文归档
      - ~/.dsh/.dshw-turn.json                             桌面挂件记录的回合（seq / updatedAt）
    注意：~/.dsh/.dshw-usage.json 与 ~/.dsh/storages/token-monitor/token-monitor.db-wal
    会被后台余额/用量轮询每 1–5 分钟写入一次（本机实测），不能当作“工作中”信号，故排除。
    """
    newest = 0.0
    cache_dir = os.path.join(HOME_DIR, ".dsh", "storages", "session_projcache", "sessions")
    try:
        with os.scandir(cache_dir) as it:
            for entry in it:
                if not entry.name.endswith(".json"):
                    continue
                try:
                    m = entry.stat().st_mtime
                except OSError:
                    continue
                if m > newest:
                    newest = m
    except OSError:
        pass
    try:
        newest = max(newest, os.path.getmtime(os.path.join(HOME_DIR, ".dsh", ".dshw-turn.json")))
    except OSError:
        pass
    sessions = os.path.join(HOME_DIR, ".dsh", "sessions")
    for d, _dirs, files in os.walk(sessions):
        for fn in files:
            if not fn.endswith(".zstd"):
                continue
            try:
                m = os.path.getmtime(os.path.join(d, fn))
            except OSError:
                continue
            if m > newest:
                newest = m
    return _activity_result(newest, now, "~/.dsh 会话缓存/归档写入")


def _probe_gemini_activity(now):
    """Gemini Windows 桌面端：解析 %LOCALAPPDATA%/Google/Gemini/logs/gemini.log。

    空闲时该日志每分钟仍会写 SET_CRASH_ANNOTATION 心跳，因此不能看 mtime；
    真正的对话回合在 turn_lifecycle 中记录：
      "phase and clientTools: start true"    开始生成
      "phase and clientTools: complete true" 回合结束
    取最后一条回合状态：start 且距今 ≤30 分钟视为工作中，complete 视为待命。
    """
    last_state, last_ts = None, None
    for line in _tail_lines(GEMINI_LOG):
        m = GEMINI_TURN_RE.search(line)
        if not m:
            continue
        last_state = m.group(1)
        tm = LOG_TS_RE.match(line)
        last_ts = _parse_utc_timestamp(tm.group(1)) if tm else None
    if last_state is None:
        return {"active": False, "age": None, "basis": "gemini.log 无回合记录"}
    age = max(0.0, now - last_ts) if last_ts else None
    active = last_state == "start" and age is not None and age <= GEMINI_ACTIVE_MAX_AGE
    return {"active": active, "age": age, "basis": "gemini.log turn_lifecycle=%s" % last_state}


def _probe_trae_activity(now):
    """TRAE（Trae CN / TRAE SOLO）：AI 代理会话数据库的写入时间。

    %APPDATA%/Trae CN/ModularData/ai-agent/database.db（及 -wal）在发消息、模型流式
    回复、工具调用时都会实时写入（本机实测）；仅打开 IDE 不对话不会持续写入。
    """
    newest = 0.0
    for root in TRAE_AGENT_DB_ROOTS:
        for fn in ("database.db-wal", "database.db"):
            try:
                newest = max(newest, os.path.getmtime(os.path.join(root, fn)))
            except OSError:
                continue
    return _activity_result(newest, now, "%APPDATA%/Trae CN/.../ai-agent/database.db 写入")


_ACTIVITY_PROBES = (
    ("Codex", _probe_codex_activity),
    ("ZCode", _probe_zcode_activity),
    ("Antigravity", _probe_antigravity_activity),
    ("DSH", _probe_dsh_activity),
    ("Gemini", _probe_gemini_activity),
    ("TRAE", _probe_trae_activity),
)


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def snapshot_process_names():
    """Win32 进程名快照：返回当前所有进程 exe 名称的小写集合；异常安全返回空集合。"""
    names = set()
    if sys.platform != "win32":
        return names
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    handle = None
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
        kernel32.Process32FirstW.argtypes = [ctypes.c_void_p,
                                            ctypes.POINTER(_PROCESSENTRY32W)]
        kernel32.Process32FirstW.restype = wintypes.BOOL
        kernel32.Process32NextW.argtypes = [ctypes.c_void_p,
                                           ctypes.POINTER(_PROCESSENTRY32W)]
        kernel32.Process32NextW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = wintypes.BOOL

        handle = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
        if not handle or handle == INVALID_HANDLE_VALUE:
            return names
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if not kernel32.Process32FirstW(handle, ctypes.byref(entry)):
            return names
        while True:
            exe = (entry.szExeFile or "").strip().lower()
            if exe:
                names.add(exe)
            if not kernel32.Process32NextW(handle, ctypes.byref(entry)):
                break
    except Exception:
        return set()
    finally:
        if handle and handle != INVALID_HANDLE_VALUE:
            try:
                ctypes.windll.kernel32.CloseHandle(handle)
            except Exception:
                pass
    return names


def visible_window_titles():
    """Win32 可见顶层窗口标题列表（统一转小写）；异常安全返回空列表。"""
    titles = []
    if sys.platform != "win32":
        return titles
    try:
        user32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
        user32.EnumWindows.restype = wintypes.BOOL

        def _callback(hwnd, _lparam):
            try:
                if user32.IsWindowVisible(hwnd):
                    length = user32.GetWindowTextLengthW(hwnd)
                    if length > 0:
                        buf = ctypes.create_unicode_buffer(length + 1)
                        user32.GetWindowTextW(hwnd, buf, length + 1)
                        text = buf.value.strip().lower()
                        if text:
                            titles.append(text)
            except Exception:
                pass
            return True

        callback = WNDENUMPROC(_callback)
        user32.EnumWindows(callback, 0)
    except Exception:
        return titles
    return titles


def split_activity_patterns(value):
    """解析逗号分隔的配置（兼容中英文逗号），返回小写去空列表。"""
    if not isinstance(value, str):
        return []
    return [p.strip().lower() for p in re.split(r"[,，]", value) if p.strip()]


def _normalize_process_pattern(pattern):
    p = (pattern or "").strip().lower()
    if not p:
        return ""
    if "." not in p:
        p += ".exe"
    return p


def resolve_activity_rules(raw=None):
    """合并用户配置与默认规则：字段缺失时用默认值；显式空字符串表示停用对应检测方式。"""
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    for name in ACTIVITY_NAMES:
        src = raw.get(name)
        src = src if isinstance(src, dict) else {}
        dft = ACTIVITY_DEFAULT_RULES.get(name, {})
        item = {}
        for field in ("process_names", "window_keywords"):
            val = src.get(field, dft.get(field, ""))
            if val is None:
                val = ""
            if not isinstance(val, str):
                val = str(val)
            item[field] = val
        out[name] = item
    return out


def match_activity_processes(processes, process_names):
    """返回命中配置的进程名列表（忽略大小写，可省略 .exe）。"""
    patterns = {_normalize_process_pattern(p)
                for p in split_activity_patterns(process_names)}
    patterns.discard("")
    if not patterns or not processes:
        return []
    return sorted({p for p in processes if p in patterns})


def match_activity_windows(titles, window_keywords):
    """返回命中关键词的可见窗口标题列表（忽略大小写，按包含匹配）。"""
    keywords = split_activity_patterns(window_keywords)
    if not keywords or not titles:
        return []
    return [t for t in titles if any(k in t for k in keywords)]


def classify_activity_state(log_active, online):
    """三态优先级：working（本地日志活跃） > idle（进程/窗口命中） > offline。"""
    if log_active:
        return "working"
    if online:
        return "idle"
    return "offline"


def collect_activity(now=None, rules=None):
    """探测 6 个 AI 工具的三态（由后台线程调用，不阻塞 Tk 主线程）。

    working：本地日志/会话最近有写入（优先，即使进程检测未命中）；
    idle：本地日志无近期写入，但命中进程名或可见顶层窗口标题关键词；
    offline：以上均未命中。
    进程名快照与窗口标题仅通过 Win32 API（ctypes，无 subprocess）获取，异常安全。
    """
    now = time.time() if now is None else now
    resolved = resolve_activity_rules(rules)
    try:
        processes = snapshot_process_names()
    except Exception:
        processes = set()
    try:
        titles = visible_window_titles()
    except Exception:
        titles = []
    out = {}
    for name, fn in _ACTIVITY_PROBES:
        cfg = resolved.get(name, {})
        matched_procs = match_activity_processes(processes, cfg.get("process_names", ""))
        matched_wins = match_activity_windows(titles, cfg.get("window_keywords", ""))
        try:
            log = fn(now)
        except Exception as exc:  # 单个探针异常不影响其它工具
            log = {"active": False, "age": None, "basis": "探测异常：%s" % exc}
        log_active = bool(log.get("active"))
        online = bool(matched_procs or matched_wins)
        state = classify_activity_state(log_active, online)
        detail = log.get("basis") or ""
        if state == "idle":
            parts = []
            if matched_procs:
                parts.append("进程: " + ", ".join(matched_procs[:2]))
            if matched_wins:
                parts.append("窗口: " + ", ".join(t[:36] for t in matched_wins[:2]))
            detail = " / ".join(parts)
        elif state == "offline":
            detail = detail or "未匹配进程 / 窗口"
        out[name] = {
            "state": state,
            "active": state == "working",
            "log_active": log_active,
            "process_hit": bool(matched_procs),
            "window_hit": bool(matched_wins),
            "matched_processes": matched_procs[:3],
            "matched_windows": matched_wins[:3],
            "age": log.get("age"),
            "basis": log.get("basis") or "",
            "detail": detail,
        }
    return out


_ACTIVITY_ALIASES = (
    ("Codex", ("codex",)),
    ("ZCode", ("zcode", "智谱", "bigmodel")),
    ("Antigravity", ("antigravity",)),
    ("DSH", ("dsh", "deepseek harness")),
    ("Gemini", ("gemini",)),
    ("TRAE", ("trae",)),
)


def activity_key_for(item, group_name=""):
    """条目 → 顶部活跃胶囊的键；Token Plan（百炼套餐）等没有工作概念的返回 None。"""
    if item.get("type") == "live":
        src = (item.get("source") or "").lower()
        if src == "codex":
            return "Codex"
        if src == "antigravity":
            return "Antigravity"
        if src == "bigmodel":
            return "ZCode"
        if src == "bailian":
            return None  # Token Plan 是套餐额度，没有“工作中”概念
    text = ("%s %s" % (group_name or "", item.get("name") or "")).lower()
    for key, words in _ACTIVITY_ALIASES:
        if any(w in text for w in words):
            return key
    return None


# ---------------- 智谱错峰规则 ----------------
GLM_PEAK_START_HOUR = 14
GLM_PEAK_END_HOUR = 18


def glm_peak_state(now):
    """智谱 Coding Plan 错峰判断，返回 (是否高峰, 徽标文字, 颜色)。

    规则：每周一至周五 14:00-18:00 为高峰期，其余时间与周末全天按 5 折抵扣。
    """
    is_weekday = now.weekday() < 5
    if is_weekday and GLM_PEAK_START_HOUR <= now.hour < GLM_PEAK_END_HOUR:
        return (True, "高峰期 · %02d:00 结束" % GLM_PEAK_END_HOUR, RED)
    if not is_weekday:
        return (False, "周末全天 5 折", BADGE_GREEN)
    if now.hour < GLM_PEAK_START_HOUR:
        return (False, "错峰 5 折 · %02d:00 开始" % GLM_PEAK_START_HOUR, BADGE_GREEN)
    if now.weekday() == 4:
        return (False, "错峰 5 折 · 下周一 14:00", BADGE_GREEN)
    return (False, "错峰 5 折 · 明天 14:00", BADGE_GREEN)


# ---------------- 默认数据 ----------------
ITEM_TYPE_FIELDS = {
    "cycle": ("cycle_value", "cycle_unit", "anchor"),
    "deadline": ("start", "due"),
    "live": ("source", "match"),
}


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
    for it in items:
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
            # Antigravity 的 5 小时 / 周额度可从本地 language_server 实时读取，
            # 旧的单条周期条目拆分为同编组的 5 小时窗口 + 每周额度两条实时额度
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
    # 同软件条目自动归入同一编组（Codex / Antigravity / ZCode）
    for it in result:
        if it.get("group"):
            continue
        name = (it.get("name") or "").lower()
        for group in ("Codex", "Antigravity", "ZCode"):
            if name.startswith(group.lower()) or ("· " + group.lower()) in name:
                it["group"] = group
                changed = True
                break
    # 旧命名：反重力 -> Antigravity
    for it in result:
        if (it.get("name") or "").strip() == "反重力":
            it["name"] = "Antigravity"
            changed = True
    # 按类型裁剪冗余字段（旧 data.json 里 live 条目可能残留 start/due/cycle_* 等）
    cleaned = []
    for it in result:
        c = clean_item(it)
        if c != it:
            changed = True
        cleaned.append(c)
    return cleaned, changed


# ---------------- 主窗口 ----------------
class TimerApp:
    def __init__(self, root):
        self.root = root
        self.data = load_data()
        raw_items = self.data.get("items") or default_items()
        self.items, migrated = migrate_items(raw_items)
        self.hover_index = None
        self._press_xy = None
        self._win_xy = None
        self._moved = False
        self.collapsed = bool(self.data.get("window", {}).get("collapsed", False))
        self.topmost = bool(self.data.get("window", {}).get("topmost", False))
        # 屏幕边缘吸附状态（持久化在 data.json 的 window 节点）
        win_cfg0 = self.data.get("window", {})
        edge0 = win_cfg0.get("dock_edge", "none")
        self.dock_edge = edge0 if edge0 in DOCK_EDGES else "none"
        self.dock_auto_snap = bool(win_cfg0.get("dock_auto_snap", True))
        mode0 = win_cfg0.get("dock_mode", DOCK_MODE_ISLAND)
        self.dock_display_mode = mode0 if mode0 in DOCK_DISPLAY_MODES else DOCK_MODE_ISLAND
        # 界面材质：经典哑光 / 液态玻璃（Liquid Glass）；旧配置缺字段时默认液态玻璃
        app_cfg0 = self.data.get("appearance")
        if not isinstance(app_cfg0, dict):
            app_cfg0 = {}
        mat0 = app_cfg0.get("material", MATERIAL_DEFAULT)
        self.material_mode = mat0 if mat0 in MATERIAL_MODES else MATERIAL_DEFAULT
        try:
            op0 = int(round(float(app_cfg0.get("glass_opacity", GLASS_OPACITY_DEFAULT))))
        except (TypeError, ValueError):
            op0 = GLASS_OPACITY_DEFAULT
        try:
            app_ver0 = int(app_cfg0.get("v", 1))
        except (TypeError, ValueError):
            app_ver0 = 1
        # v1 配置中 82% 是旧版自动写入的默认值，升级到黑曜石玻璃时一次性迁移为新默认 93%
        if app_ver0 < GLASS_APPEARANCE_VERSION and op0 == 82:
            op0 = GLASS_OPACITY_DEFAULT
        self.glass_opacity = max(GLASS_OPACITY_MIN, min(GLASS_OPACITY_MAX, op0))
        try:
            self.dock_offset = int(win_cfg0.get("dock_offset", 0))
        except (TypeError, ValueError):
            self.dock_offset = 0
        self.dock_expanded = False
        # dock_stage: "probe"（10px 半隐藏探头）/ "peek"（灵动岛预览条）/ "card"（完整仪表盘）
        self.dock_stage = "peek"
        self._pre_dock_topmost = bool(win_cfg0.get("dock_prev_topmost", self.topmost))
        if self.dock_edge in DOCK_EDGES:
            # 吸附态强制置顶；脱离吸附时恢复用户原本的置顶偏好
            self.topmost = True
        self._peek_armed = True
        self._peek_sig = None
        self._probe_sig = None
        self._expand_job = None
        self._collapse_job = None
        self._probe_wake_job = None
        self._dock_poll_job = None
        self._dialogs = set()
        self._menu_open = False
        self._drag_from_dock = None
        self._drag_origin_work = None
        self._drag_xy = None
        self._magnet_edge = None
        self._magnet_work = None
        self._magnet_suppressed = False
        self._peek_pressing = False
        self._peek_drag_detached = False
        self._magnet_band = None
        self._anim_job = None
        self._anim_state = None
        self._anim_seq = 0
        self._card_x = 0
        self._card_y = 0
        self._peek_frame_photos = {}
        self._mini_ring_photos = {}
        self._probe_photos = {}
        self._peek_top_layout_cache = None
        self._peek_side_layout_cache = None
        # 液态玻璃 / Acrylic 状态
        self._acrylic_supported = (sys.platform == "win32")
        self._acrylic_active = False
        self._drag_active = False
        self._glass_key = None
        self._glass_header_photo = None
        self._glass_body_photo = None
        self._glass_header_canvas = None
        self._glass_header_visible = False
        self._glass_header_drawn_key = None
        self._glass_photos = {}
        self.live_data = {}
        self.live_errors = {}
        self.live_stale = {}
        self.live_ok_time = {}
        self.live_busy = False
        self.live_queue = queue.Queue()
        self.live_updated = None
        self.live_timer = None
        self._reset_refreshed = set()
        # 窗口尺寸：读取 data.json 的 window.width / height 并限制在合理范围
        win_cfg = self.data.get("window", {})
        try:
            saved_w = int(win_cfg.get("width", WIN_W))
        except (TypeError, ValueError):
            saved_w = WIN_W
        self.win_w = max(WIN_MIN_W, min(WIN_MAX_W, saved_w))
        try:
            saved_h = int(win_cfg.get("height", WIN_DEFAULT_H))
        except (TypeError, ValueError):
            saved_h = WIN_DEFAULT_H
        self.win_h = max(WIN_MIN_H, min(WIN_MAX_H, saved_h))
        self._resizing = None           # 正在缩放：n/s/e/w/nw/ne/sw/se
        self._resize_start_w = self.win_w
        self._resize_start_h = self.win_h
        self._resize_start_x = 0
        self._resize_start_y = 0
        self._resize_start_geo = (0, 0, self.win_w, self.win_h)
        self._resize_redraw_job = None
        self._canvas_cursor = ""
        # 旧版多余的 window.view 字段已废弃：直接忽略，保存时清除
        self._hit_regions = []          # [(x1, y1, x2, y2, 条目下标)]，支持三列并排卡片
        self._font_cache = {}
        self._ring_photos = {}          # Pillow 双同心环发光图像缓存（按数值/状态/尺寸复用）
        self._capsule_photos = {}       # working 态胶囊背景缓存
        self._led_photos = {}           # working 态 LED 圆点光晕缓存
        self._bar_photos = {}           # 底部进度条辉光图像缓存
        self._badge = None              # ZCode 错峰徽标区域 (x1, y1, x2, y2, 完整文案)
        self._badge_hover = False
        self._dsh_rect = None           # DSH 活跃胶囊区域 (x1, y1, x2, y2, 峰谷完整说明)
        self._dsh_hover = False
        self._cursor = None             # 画布坐标下的鼠标位置
        # 活跃状态：三态缓存 {名称: "offline"|"idle"|"working"}，后台线程探测经队列回传
        self._activity = {name: "offline" for name in ACTIVITY_NAMES}
        self._activity_detail = {}
        self._activity_ts = 0.0
        self._activity_busy = False
        self.activity_queue = queue.Queue()

        self._init_window()
        self._build_header()
        self._build_canvas()
        self._build_peek_canvas()
        self._build_menu()
        self._apply_startup_dock()
        self._apply_material_state(initial=True)

        if migrated or not os.path.exists(DATA_FILE):
            self.save_data()
        self._request_activity_probe()
        self._tick()
        self._refresh_live_now()

    # ---- 窗口 ----
    def _screen_bounds(self):
        """虚拟桌面范围（含多显示器）：(vx, vy, vw, vh)。"""
        return virtual_screen_bounds(self.root)

    def _clamp_to_screen(self, x, y, w, h):
        """把窗口坐标限制在可见桌面内，避免显示器布局变化后跑到屏幕外。"""
        vx, vy, vw, vh = self._screen_bounds()
        w = max(1, int(w))
        h = max(1, int(h))
        x = max(vx, min(int(x), max(vx, vx + vw - w)))
        y = max(vy, min(int(y), max(vy, vy + vh - h)))
        return x, y

    # ---- 边缘吸附：显示器边界与几何计算 ----
    def _is_docked(self):
        return self.dock_edge in DOCK_EDGES

    def _is_peek(self):
        return self._is_docked() and not self.dock_expanded

    def _card_size(self):
        """完整仪表盘卡片尺寸（折叠态仅标题栏高度）；吸附不改变用户保存的逻辑宽高。"""
        return int(self.win_w), (HEADER_H if self.collapsed else int(self.win_h))

    def _peek_layout_size(self):
        """灵动岛 / 预览条尺寸：顶部宽度按内容自适应（约 560~640px），侧边高度随内容自适应。"""
        if self.dock_edge == "top":
            return self._peek_top_layout()["width"], PEEK_TOP_H
        layout = self._peek_side_layout()
        return layout["width"], layout["height"]

    def _probe_size(self):
        """半隐藏探头尺寸：沿边长度与灵动岛一致，仅露出 PEEK_PROBE_THICK(10px) 厚度。"""
        pw, ph = self._peek_layout_size()
        if self.dock_edge == "top":
            return pw, PEEK_PROBE_THICK
        return PEEK_PROBE_THICK, ph

    def _peek_size(self):
        """当前吸附收起态窗口尺寸：半隐藏探头态返回 10px 探头尺寸，否则返回完整灵动岛尺寸。"""
        if self.dock_stage == "probe":
            return self._probe_size()
        return self._peek_layout_size()

    def _monitor_for_rect(self, x, y, w, h):
        """窗口主体（中心点）所在显示器：返回 {"monitor": (l,t,r,b), "work": (l,t,r,b)}。"""
        return monitor_rects_at(x + w / 2.0, y + h / 2.0, self.root)

    def _clamp_to_work(self, x, y, w, h, mon):
        l, t, r, b = mon["work"]
        w = max(1, int(round(w)))
        h = max(1, int(round(h)))
        x = max(l, min(int(round(x)), max(l, r - w)))
        y = max(t, min(int(round(y)), max(t, b - h)))
        return x, y

    def _normalize_dock_offset(self, mon=None):
        """把贴边偏移夹取在当前显示器工作区内，确保卡片完整不越界。"""
        if not self._is_docked():
            return self.dock_offset
        if mon is None:
            mon = self._monitor_for_rect(self._card_x, self._card_y, *self._card_size())
        l, t, r, b = mon["work"]
        cw, ch = self._card_size()
        if self.dock_edge == "top":
            max_off = max(0, (r - l) - cw)
        else:
            max_off = max(0, (b - t) - ch)
        self.dock_offset = max(0, min(int(self.dock_offset), max_off))
        return self.dock_offset

    def _docked_expanded_xy(self, mon=None):
        """吸附展开态紧贴当前吸附边缘的完整卡片坐标（自动钳制在当前显示器工作区内）。"""
        if mon is None:
            mon = self._monitor_for_rect(self._card_x, self._card_y, *self._card_size())
        l, t, r, b = mon["work"]
        cw, ch = self._card_size()
        if self.dock_edge == "top":
            x, y = l + self.dock_offset, t
        elif self.dock_edge == "left":
            x, y = l, t + self.dock_offset
        else:  # right
            x, y = r - cw, t + self.dock_offset
        return self._clamp_to_work(x, y, cw, ch, mon)

    def _peek_xy(self, mon=None):
        """吸附预览条紧贴屏幕边缘的坐标：沿边方向围绕完整卡片中心对齐并夹取在工作区内。"""
        if mon is None:
            mon = self._monitor_for_rect(self._card_x, self._card_y, *self._card_size())
        l, t, r, b = mon["work"]
        pw, ph = self._peek_size()
        cw, ch = self._card_size()
        if self.dock_edge == "top":
            x = self._card_x + (cw - pw) / 2.0
            return self._clamp_to_work(x, t, pw, ph, mon)
        if self.dock_edge == "left":
            y = self._card_y + (ch - ph) / 2.0
            return self._clamp_to_work(l, y, pw, ph, mon)
        y = self._card_y + (ch - ph) / 2.0
        return self._clamp_to_work(r - pw, y, pw, ph, mon)

    def _apply_topmost(self):
        """应用窗口置顶：吸附态始终置顶，普通卡片态遵循用户原本的置顶设置。"""
        effective = True if self._is_docked() else bool(self.topmost)
        try:
            self.root.attributes("-topmost", bool(effective))
            if effective:
                self.root.lift()
        except tk.TclError:
            pass

    def _edge_shift_xy(self, x, y, w, h, edge, dist, outward=False):
        """返回相对贴边坐标 (x, y) 沿吸附边法线方向的偏移坐标。

        outward=True 向屏幕外侧（越出屏幕边缘）；False 向屏幕内侧（屏幕内缩 dist）。
        """
        if edge == "top":
            return x, y + (-dist if outward else dist)
        if edge == "left":
            return x + (-dist if outward else dist), y
        return x + (dist if outward else -dist), y  # right

    def _edge_at_monitor_boundary(self, edge, mon, w, h, fx, fy):
        """判断吸附边是否位于两块显示器交界 / 工作区外仍有可见区域（不能向屏幕外滑出防溢出）。"""
        l, t, r, b = mon["work"]
        ml, mt, mr, mb = mon["monitor"]
        if edge == "top" and t > mt:
            return True
        if edge == "left" and l > ml:
            return True
        if edge == "right" and r < mr:
            return True
        mx, my = fx + w / 2.0, fy + h / 2.0
        if edge == "top":
            px, py = mx, t - 6
        elif edge == "left":
            px, py = l - 6, my
        else:
            px, py = r + 6, my
        try:
            other = monitor_rects_at(px, py, self.root)
        except Exception:
            return False
        om = tuple(other.get("monitor") or ())
        if om == tuple(mon.get("monitor") or ()):
            return False
        # 仅当该点确实落在另一块显示器矩形内（而非显示器间隙）才算交界
        return bool(om and om[0] <= px < om[2] and om[1] <= py < om[3])

    def _pointer_in_rect(self, x, y, w, h):
        pos = self._pointer_pos()
        if not pos or pos[0] < 0 or pos[1] < 0:
            return False
        return x <= pos[0] < x + w and y <= pos[1] < y + h

    @staticmethod
    def _dock_away_distance(edge, work, x, y, w, h):
        """吸附卡片到所吸附边缘的离开距离（沿脱离方向，px）。"""
        l, t, r, b = work
        if edge == "top":
            return y - t
        if edge == "left":
            return x - l
        return r - (x + w)

    def _near_dock_edge(self, x, y, w, h, mon):
        """普通卡片拖拽松手时，返回距当前显示器顶 / 左 / 右工作区边缘最近者 (edge, dist)。"""
        l, t, r, b = mon["work"]
        cands = (("top", abs(y - t)),
                 ("left", abs(x - l)),
                 ("right", abs((x + w) - r)))
        return min(cands, key=lambda kv: kv[1])

    def reset_window_pos(self):
        """重置窗口位置：脱离吸附并回到主屏右上角。"""
        if self._is_docked():
            self._undock_to_card(persist=False)
        w = self.win_w
        h = HEADER_H if self.collapsed else self.win_h
        x = self.root.winfo_screenwidth() - w - 48
        y = 72
        x, y = self._clamp_to_screen(x, y, w, h)
        self._card_x, self._card_y = int(x), int(y)
        self.root.geometry("%dx%d+%d+%d" % (w, h, x, y))
        self.root.update_idletasks()
        apply_window_region(self.root, None)
        if not self.collapsed:
            self.redraw()
        self.save_window()

    def _init_window(self):
        root = self.root
        root.overrideredirect(True)
        root.attributes("-topmost", True if self._is_docked() else self.topmost)
        win = self.data.get("window", {})
        sw = root.winfo_screenwidth()
        w = self.win_w          # 已按 data.json 的 window.width 读取并夹取
        h = HEADER_H if self.collapsed else self.win_h
        vx, vy, vw, vh = self._screen_bounds()
        try:
            x = int(win.get("x", sw - w - 48))
            y = int(win.get("y", 72))
        except (TypeError, ValueError):
            x, y = sw - w - 48, 72
        # 保存的位置完全不在可见桌面内（显示器布局变化 / 旧异常值）时回到默认右上角
        if not (vx - w + 60 <= x <= vx + vw - 60 and vy <= y <= vy + vh - 40):
            x, y = sw - w - 48, 72
        x, y = self._clamp_to_screen(x, y, w, h)
        self._card_x, self._card_y = int(x), int(y)
        root.geometry("%dx%d+%d+%d" % (w, h, x, y))
        root.configure(bg=BG)
        root.update_idletasks()
        apply_round_corners(root)
        set_window_icon(root)
        self.save_window()  # 立即写回校正后的坐标

    def _build_header(self):
        hd = tk.Frame(self.root, bg=HEADER_BG, height=HEADER_H)
        hd.pack(fill="x", side="top")
        hd.pack_propagate(False)
        self.header = hd

        title = tk.Label(hd, text="仪表盘", bg=HEADER_BG, fg=TEXT_MAIN,
                         font=self._font(FS_LG, bold=True))
        title.pack(side="left", padx=(14, 0))
        self._header_title = title
        self._header_btns = []

        for txt, cmd in (("✕", self.quit_app),
                         ("—", self.toggle_fold),
                         ("⚙", lambda: self.open_editor(tab="activity"))):
            btn = self._header_btn(hd, txt, cmd)
            btn.pack(side="right", padx=(0, RESIZE_EDGE), pady=6)
            self._header_btns.append(btn)

        for w in (hd, title):
            w.bind("<ButtonPress-1>", self._on_press)
            w.bind("<B1-Motion>", self._on_drag)
            w.bind("<ButtonRelease-1>", self._on_header_release)

        # 标题栏边缘 / 顶角缩放热区（左/右边缘 + 上边缘 + 左上/右上角；不影响标题栏拖动）
        grip_l = tk.Frame(hd, bg=HEADER_BG, cursor="size_we")
        grip_l.place(x=0, y=0, width=RESIZE_EDGE, relheight=1.0)
        grip_r = tk.Frame(hd, bg=HEADER_BG, cursor="size_we")
        grip_r.place(relx=1.0, x=-RESIZE_EDGE, y=0, width=RESIZE_EDGE, relheight=1.0)
        grip_t = tk.Frame(hd, bg=HEADER_BG, cursor="size_ns")
        grip_t.place(x=0, y=0, relwidth=1.0, height=RESIZE_EDGE)
        grip_tl = tk.Frame(hd, bg=HEADER_BG, cursor="size_nw_se")
        grip_tl.place(x=0, y=0, width=RESIZE_CORNER, height=RESIZE_CORNER)
        grip_tr = tk.Frame(hd, bg=HEADER_BG, cursor="size_ne_sw")
        grip_tr.place(relx=1.0, x=-RESIZE_CORNER, y=0,
                      width=RESIZE_CORNER, height=RESIZE_CORNER)
        self._header_grips = [grip_l, grip_r, grip_t, grip_tl, grip_tr]
        for grip, zone in ((grip_l, "w"), (grip_r, "e"), (grip_t, "n"),
                           (grip_tl, "nw"), (grip_tr, "ne")):
            grip.bind("<ButtonPress-1>", lambda e, z=zone: self._start_resize(z, e))
            grip.bind("<B1-Motion>", self._on_drag)
            grip.bind("<ButtonRelease-1>", self._on_release)

        # 液态玻璃标题栏底图层（lower 到标题 / 按钮 / 缩放手柄之下，空白区可拖动窗口）
        self._glass_header_canvas = tk.Canvas(hd, bg=HEADER_BG, highlightthickness=0, bd=0)
        self._glass_header_canvas.bind("<ButtonPress-1>", self._on_press)
        self._glass_header_canvas.bind("<B1-Motion>", self._on_drag)
        self._glass_header_canvas.bind("<ButtonRelease-1>", self._on_header_release)
        self._glass_header_canvas.bind("<MouseWheel>", self._on_wheel)

        # 细分隔线
        self._header_sep = tk.Frame(self.root, bg=BORDER, height=1)
        self._header_sep.pack(fill="x", side="top")

    def _header_btn(self, parent, text, cmd):
        b = tk.Label(parent, text=text, bg=HEADER_BG, fg=HEADER_ICON,
                     font=self._font(FS_LG, sym=True), cursor="hand2", padx=8, pady=3)
        b.bind("<Button-1>", lambda e: cmd())
        b.bind("<Enter>", lambda e: b.configure(fg=TEXT_MAIN, bg=self._header_hover_bg()))
        b.bind("<Leave>", lambda e: b.configure(fg=HEADER_ICON, bg=self._header_child_bg()))
        return b

    def _header_child_bg(self):
        """标题栏内子控件底色：经典哑光为原 HEADER_BG；液态玻璃匹配玻璃底图顶部色。"""
        if not self._glass_mode():
            return HEADER_BG
        top_hex, bot_hex = _glass_base_colors(self.glass_opacity)
        return lerp_color(top_hex, bot_hex, 0.22)

    def _header_hover_bg(self):
        if not self._glass_mode():
            return CARD_BG
        base = self._header_child_bg()
        return lerp_color(base, "#eaf4ff", 0.09)

    def _apply_header_glass_colors(self):
        """同步标题栏 Label / 按钮 / 缩放手柄底色，消除玻璃底图上的深色矩形补丁。"""
        key = (self.material_mode, int(self.glass_opacity))
        if getattr(self, "_header_bg_key", None) == key:
            return
        self._header_bg_key = key
        bg = self._header_child_bg()
        targets = [getattr(self, "_header_title", None)] + list(getattr(self, "_header_btns", []))
        targets += list(getattr(self, "_header_grips", []))
        for w in targets:
            if w is None:
                continue
            try:
                w.configure(bg=bg)
            except tk.TclError:
                pass

    def _build_canvas(self):
        self.canvas = tk.Canvas(self.root, bg=BG, highlightthickness=0, bd=0)
        if not self.collapsed:
            self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Double-Button-1>", self._on_double_click)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-3>", self._on_right_click)
        self.root.bind("<MouseWheel>", self._on_wheel)

    def _build_peek_canvas(self):
        """吸附收起态的 HUD 预览条画布（默认隐藏，仅在吸附预览条形态下显示）。"""
        self.peek_canvas = tk.Canvas(self.root, bg=PEEK_BG, highlightthickness=0, bd=0)
        self.peek_canvas.bind("<Enter>", lambda _e: self._update_dock_hover())
        self.peek_canvas.bind("<Leave>", lambda _e: self._update_dock_hover())
        self.peek_canvas.bind("<ButtonPress-1>", self._on_peek_press)
        # 根窗口级拖动 / 松开绑定：预览条脱离成普通卡片后仍能通过隐式抓取持续拖拽
        self.root.bind("<B1-Motion>", self._on_peek_root_drag, add="+")
        self.root.bind("<ButtonRelease-1>", self._on_peek_root_release, add="+")
        # 磁吸贴边提示光带（默认隐藏，仅拖动磁吸时以 place 显示在对应窗口边缘）
        self._magnet_band = tk.Canvas(self.root, bg=BG, highlightthickness=0, bd=0)

    def _build_menu(self):
        self.menu = tk.Menu(self.root, tearoff=0, bg=CARD_BG, fg=TEXT_MAIN,
                            activebackground=ACCENT, activeforeground="#ffffff",
                            bd=0, relief="flat", font=self._font(FS_MD))
        self.menu.add_command(label="编辑此条目…", command=self._menu_edit)
        self.menu.add_command(label="添加条目…", command=lambda: self.open_editor(None, add_new=True))
        self.menu.add_command(label="立即刷新额度", command=self._refresh_live_now)
        self.menu.add_separator()
        self.topmost_var = tk.BooleanVar(value=self.topmost)
        self.menu.add_checkbutton(label="窗口置顶", variable=self.topmost_var,
                                  command=self._toggle_topmost)
        self.menu.add_command(label="收起 / 展开", command=self.toggle_fold)
        self.menu.add_command(label="重置窗口位置", command=self.reset_window_pos)
        self.menu.add_separator()
        self.menu.add_command(label="退出", command=self.quit_app)
        self._menu_index = None

    # ---- 实时活跃状态（三态：offline / idle / working；后台线程探测，主线程只读缓存） ----
    def activity_rules(self):
        """返回 6 个状态栏工具的生效匹配配置（旧配置缺失字段时补默认值）。"""
        return resolve_activity_rules(self.data.get("activity_rules"))

    def _probe_activity(self):
        """返回缓存的三态 {名称: 'offline'|'idle'|'working'}；缓存过期时触发后台刷新。"""
        if not self._activity_busy and time.time() - self._activity_ts >= ACTIVITY_CACHE_SEC:
            self._request_activity_probe()
        return self._activity

    def _request_activity_probe(self):
        if self._activity_busy:
            return
        self._activity_busy = True
        self._activity_ts = time.time()
        rules = self.activity_rules()

        def worker():
            try:
                res = collect_activity(rules=rules)
            except Exception as exc:
                res = {name: {"state": "offline", "active": False, "age": None,
                              "basis": "探测异常：%s" % exc,
                              "detail": "探测异常"} for name in ACTIVITY_NAMES}
            self.activity_queue.put(res)

        threading.Thread(target=worker, daemon=True).start()

    def _drain_activity_queue(self):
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
        states = {}
        for name in ACTIVITY_NAMES:
            rec = latest.get(name) or {}
            st = rec.get("state")
            if st not in ACTIVITY_STATES:
                st = "working" if rec.get("active") else "offline"
            states[name] = st
        self._activity = states
        return True

    def _card_working(self, indices):
        """该卡片对应的软件是否正在工作（用于左侧绿色状态竖条，仅 working 亮起）。"""
        activity = self._probe_activity()
        for i in indices:
            item = self.items[i]
            key = activity_key_for(item, (item.get("group") or "").strip())
            if key and activity.get(key) == "working":
                return True
        return False

    # ---- 绘制 ----
    def _is_token_plan_item(self, item):
        if item.get("type") == "live" and (item.get("source") or "") == "bailian":
            return True
        return "token plan" in (item.get("name") or "").lower()

    def _split_items(self):
        """按层归类：三大主力同心环卡片、其余 AI 横向卡片、底部统一条形区。

        底部统一条形区顺序：Token Plan 在最上方，紧接 deadline 订阅条目。
        """
        ring_groups = {k: [] for k in RING_ORDER}
        token_rows, deadline_rows = [], []
        other_cards, other_map = [], {}
        for i, item in enumerate(self.items):
            if item.get("type") == "deadline":
                deadline_rows.append(i)
                continue
            key = activity_key_for(item, (item.get("group") or "").strip())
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

    # ---- 第二层：三列等宽双同心环 ----
    def _is_short_quota_item(self, item):
        """是否 5 小时窗口额度（对应外环）。"""
        name = item.get("name") or ""
        if "5小时" in name or "5 小时" in name:
            return True
        match = item.get("match") if item.get("type") == "live" else ""
        return match in ("primary", "3/5", "5h")

    def _ring_items(self, indices):
        """从同一工具的条目里挑出外环（5 小时窗口）与内环（周 / 月度额度）。"""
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
        """内环是月度额度（ZCode）还是周额度（Codex / Antigravity）。"""
        if item.get("type") == "live":
            if item.get("match") == "6/1":
                return True
            if "月" in live_match_label(item.get("source"), item.get("match")):
                return True
        return "月" in (item.get("name") or "")

    def _ring_slot(self, item, now):
        """把条目整理成同心环槽位数据（ratio / remaining / detail 等）。"""
        if item is None:
            return None
        if item.get("type") == "live":
            ok, ratio, right, extra, detail, col = self._live_parts(item, now)
            src = item.get("source") or "bigmodel"
            entry = (self.live_data.get(src) or {}).get(item.get("match"))
            when = parse_reset(entry.get("next_reset")) if entry else None
            rem = (when - now).total_seconds() if when is not None else None
            return {"ok": ok, "ratio": ratio, "remaining": rem, "when": when,
                    "right": right, "extra": extra, "detail": detail, "col": col,
                    "stale": bool(self.live_stale.get(src))}
        st = item_status(item, now)
        if st is None:
            return {"ok": False, "ratio": None, "remaining": None, "when": None,
                    "right": "待设置", "extra": "", "detail": "", "col": RED,
                    "stale": False}
        return {"ok": True, "ratio": st["ratio"], "remaining": st["remaining"],
                "when": st["next"], "right": fmt_remaining(st["remaining"]),
                "extra": st["label"], "detail": "",
                "col": status_color(st["ratio"], st["remaining"]), "stale": False}

    @staticmethod
    def _pct_text(ratio):
        if not isinstance(ratio, (int, float)):
            return "—"
        return "%d%%" % round(max(0.0, min(1.0, float(ratio))) * 100)

    def _outer_text(self, slot):
        """外环（5h）下方紧凑倒计时文案，如 02:07 / 满额 / 2000/2000。"""
        if slot is None:
            return "—"
        if slot["ok"] is None:
            return "读取中"
        if not slot["ok"]:
            return "获取失败"
        if slot["when"] is not None and slot["remaining"] is not None:
            rem = max(0.0, slot["remaining"])
            if rem >= 3600:
                return "%02d:%02d" % (int(rem // 3600), int((rem % 3600) // 60))
            return "%02d:%02d" % (int(rem // 60), int(rem % 60))
        detail = (slot.get("detail") or "").strip()
        right = (slot.get("right") or "").strip()
        # 例：ZCode 5h 无重置时间时 right/detail 为「2000 / 2000」→ 2000/2000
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
        """内环（周/月）下方紧凑倒计时文案，如 6天14h。"""
        if slot is None:
            return "—"
        if slot["ok"] is None:
            return "读取中"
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

    def _ring_photo(self, outer_ratio, inner_ratio, img_size=RING_IMG_SIZE, working=False):
        """取（或生成）Pillow 4× 超采样发光同心环 PhotoImage；不可用时返回 None。"""
        if not HAS_PIL:
            return None
        img_size = int(max(40, img_size))
        def rkey(v):
            return round(float(v), 3) if isinstance(v, (int, float)) else None
        key = (rkey(outer_ratio), rkey(inner_ratio),
               status_color(outer_ratio), status_color(inner_ratio),
               img_size, bool(working))
        photo = self._ring_photos.get(key)
        if photo is not None:
            return photo
        img = draw_ring_pair_pil(outer_ratio, inner_ratio,
                                 img_size=img_size, working=working)
        if img is None:
            return None
        try:
            try:
                photo = ImageTk.PhotoImage(img, master=self.root)
            except TypeError:
                photo = ImageTk.PhotoImage(img)
        except Exception:
            return None
        if len(self._ring_photos) >= RING_PHOTO_CACHE_MAX:
            self._ring_photos.clear()
        self._ring_photos[key] = photo
        return photo

    def _pil_photo(self, img, cache, key, max_entries):
        """把 Pillow RGBA 图转成 Tk PhotoImage 并写入缓存；失败返回 None（调用方回退原生绘制）。"""
        if img is None or not HAS_PIL:
            return None
        try:
            root = getattr(self, "root", None)
            if root is not None:
                photo = ImageTk.PhotoImage(img, master=root)
            else:
                photo = ImageTk.PhotoImage(img)
        except Exception:
            try:
                photo = ImageTk.PhotoImage(img)
            except Exception:
                return None
        if len(cache) >= max_entries:
            cache.clear()
        cache[key] = photo
        return photo

    def _capsule_photo(self, width, height):
        """working 态胶囊背景图（含内侧渐变绿光）；无 Pillow 返回 None。"""
        if not HAS_PIL:
            return None
        cache = getattr(self, "_capsule_photos", None)
        if cache is None:
            cache = self._capsule_photos = {}
        key = (int(round(width)), int(round(height)))
        photo = cache.get(key)
        if photo is not None:
            return photo
        img = draw_active_capsule_pil(width, height)
        return self._pil_photo(img, cache, key, 32)

    def _led_photo(self, color, size=24):
        """working 态 LED 圆点光晕贴图；无 Pillow 返回 None。"""
        if not HAS_PIL:
            return None
        cache = getattr(self, "_led_photos", None)
        if cache is None:
            cache = self._led_photos = {}
        key = (color, int(size))
        photo = cache.get(key)
        if photo is not None:
            return photo
        img = draw_led_glow_pil(color, size)
        return self._pil_photo(img, cache, key, 32)

    def _bar_photo(self, width, rows, bar_h, bar_gap, fill_color):
        """底部进度条辉光图（按宽度 / 行比例 / 颜色缓存）；无 Pillow 返回 None。"""
        if not HAS_PIL:
            return None
        cache = getattr(self, "_bar_photos", None)
        if cache is None:
            cache = self._bar_photos = {}
        def rkey(v):
            return round(float(v), 3) if isinstance(v, (int, float)) else None
        key = (int(round(width)), tuple(rkey(r) for r in rows),
               int(bar_h), int(bar_gap), fill_color)
        photo = cache.get(key)
        if photo is not None:
            return photo
        img = draw_bar_rows_pil(width, rows, bar_h, bar_gap, fill_color)
        return self._pil_photo(img, cache, key, 64)

    def _draw_ring_line(self, c, lx, rx, y, label, value, color):
        c.create_text(lx, y, text=label, anchor="w", fill=RING_LABEL,
                      font=self._font(FS_SM))
        c.create_text(rx, y, text=value, anchor="e", fill=color,
                      font=self._font(FS_MD, bold=True, mono=True))

    def _font(self, pt, bold=False, mono=False, sym=False):
        """统一字号入口：仅使用 FS_LG / FS_MD / FS_SM 三档（及环心数值的等比缩放）。"""
        return ui_font(pt, bold=bold, mono=mono, sym=sym, root=self.root)

    def _font_obj(self, spec):
        f = self._font_cache.get(spec)
        if f is None:
            f = tkfont.Font(root=self.root, font=spec)
            self._font_cache[spec] = f
        return f

    def _font_metrics(self, spec):
        m = self._font_obj(spec).metrics()
        return m.get("ascent", 12), m.get("descent", 3)

    def _text_width(self, text, spec):
        return self._font_obj(spec).measure(text)

    def _draw_activity_bar(self, c, activity, y0, now=None):
        """顶部实时活跃状态栏：6 个软件三态胶囊（offline / idle / working），默认单行、窄时折行。

        三态视觉（外轮廓完全一致：同高度 24、同 8px 柔和圆角、同舒适内边距，切换只变颜色/圆点/微光）：
          - offline 未打开：最暗静默样式（暗灰边框/圆点/低对比度灰字，Regular）
          - idle 已打开待命：稍提亮的深蓝灰底 + 浅灰边 + 浅灰白文字（Regular）+ 空心浅灰圆点
          - working 干活中：暗绿底 + 绿框 + 亮绿实心圆点（LED 光晕）+ 纯白文字（Bold）
        显示字号统一为小号体系 FS_SM（约 8.5pt），与下方环卡大标题 FS_LG（11pt Bold）形成明显主次。
        DSH 胶囊内紧跟小号角标：北京时间工作日 09:00–12:00 / 14:00–18:00 显示
        红色「高峰」（2× 价格），其余时段与周末显示绿色「5折」；悬停显示完整说明与下一切换时刻。
        """
        x, y = PAD_X, y0
        # 胶囊文字统一下调至小号体系 FS_SM（约 8.5pt）：working 用 Bold，idle / offline 用 Regular；
        # 相比下方环卡大标题（FS_LG 11pt Bold）拉开明显主次层级，胶囊内留出更舒适的左右边距。
        name_b = self._font(FS_SM, bold=True)
        name_r = self._font(FS_SM)
        badge_spec = self._font(FS_SM)  # “5折 / 高峰”角标同属小号档
        # 角标预留宽度取“5折 / 高峰”较宽者：跨峰谷切换与三态切换胶囊外轮廓均不跳动
        badge_reserve = max(self._text_width("5折", badge_spec),
                            self._text_width("高峰", badge_spec))
        _peak, dsh_badge, dsh_col, dsh_tip = deepseek_peak_state(now)
        for name in ACTIVITY_NAMES:
            raw_state = activity.get(name, "offline")
            if raw_state is True:
                state = "working"
            elif raw_state in ACTIVITY_STATES:
                state = raw_state
            else:
                state = "offline"
            # 名称宽度始终按 Bold / Regular 较宽者计算，保证三态外轮廓形状与大小完全一致
            name_w = max(self._text_width(name, name_b),
                         self._text_width(name, name_r))
            extra_w = (4 + badge_reserve) if name == "DSH" else 0
            w = name_w + ACTIVITY_W_PAD + extra_w
            if x + w > self.win_w - PAD_X and x > PAD_X:
                x = PAD_X
                y += ACTIVITY_H + ACTIVITY_GAP
            cy = y + ACTIVITY_H / 2.0
            if state == "working":
                cap_bg = "#152e21"
                fg, spec = "#ffffff", name_b
                # working 胶囊：Pillow 生成暗绿底 + 极柔和内侧渐变绿光 + 清晰亮绿边框（8px 圆角）
                photo = self._capsule_photo(w, ACTIVITY_H)
                if photo is not None:
                    c.create_image(x, y, image=photo, anchor="nw")
                else:
                    round_rect(c, x, y, x + w, y + ACTIVITY_H, ACTIVITY_RADIUS,
                               fill="#152e21", outline="#34f57e", width=1)
                    # 无 Pillow 兜底：用 2 层近似内发光边替代渐变
                    for inset, mix in ((1.4, 0.28), (2.8, 0.12)):
                        round_rect(c, x + inset, y + inset, x + w - inset,
                                   y + ACTIVITY_H - inset,
                                   max(2, ACTIVITY_RADIUS - inset), fill="",
                                   outline=lerp_color("#152e21", "#34f57e", mix),
                                   width=1)
            elif state == "idle":
                fg, spec = "#e2e8f0", name_r
                if self._glass_mode():
                    cap_bg, cap_outline = GLASS_CARD_BG, GLASS_CARD_BORDER
                else:
                    cap_bg, cap_outline = "#1f2937", "#4a5568"
                round_rect(c, x, y, x + w, y + ACTIVITY_H, ACTIVITY_RADIUS,
                           fill=cap_bg, outline=cap_outline, width=1)
            else:
                fg, spec = "#7b8592", name_r
                if self._glass_mode():
                    cap_bg, cap_outline = GLASS_CARD_OFFLINE_BG, "#141b24"
                else:
                    cap_bg, cap_outline = "#1a1f27", "#252c36"
                round_rect(c, x, y, x + w, y + ACTIVITY_H, ACTIVITY_RADIUS,
                           fill=cap_bg, outline=cap_outline, width=1)
            if self._glass_mode():
                # 液态玻璃：胶囊顶部 1px 极淡冷白高光顶线
                self._glass_highlight_line(c, x, y, x + w, cap_bg, inset=6.0)
            dot_cx = x + ACTIVITY_DOT_X
            if state == "working":
                # LED 圆点柔光光晕（Pillow 透明贴图；缺失时退化为 2 层过渡圆）
                glow = self._led_photo("#34f57e", 24)
                if glow is not None:
                    c.create_image(dot_cx, cy, image=glow, anchor="center")
                else:
                    c.create_oval(dot_cx - 8, cy - 8, dot_cx + 8, cy + 8,
                                  fill="#173a28", outline="")
                    c.create_oval(dot_cx - 6, cy - 6, dot_cx + 6, cy + 6,
                                  fill="#1b4f31", outline="")
                c.create_oval(dot_cx - 3, cy - 3, dot_cx + 3, cy + 3,
                              fill="#34f57e", outline="")
            elif state == "idle":
                # 空心浅灰圆点：已打开待命，干净哑光、不加任何发光
                c.create_oval(dot_cx - 3, cy - 2.6, dot_cx + 3, cy + 2.6,
                              fill="", outline="#a3b3c6", width=1.5)
            else:
                c.create_oval(dot_cx - 3, cy - 3, dot_cx + 3, cy + 3,
                              fill="#3d4652", outline="")
            c.create_text(x + ACTIVITY_TEXT_X, cy, text=name, anchor="w",
                          fill=fg, font=spec)
            if name == "DSH":
                c.create_text(x + ACTIVITY_TEXT_X + name_w + 4, cy, text=dsh_badge,
                              anchor="w", fill=dsh_col, font=badge_spec)
                self._dsh_rect = (x, y, x + w, y + ACTIVITY_H, dsh_tip)
            x += w + ACTIVITY_GAP
        return y + ACTIVITY_H + 8

    # ---- 边缘吸附：140ms 阻尼动画 / 磁吸提示光带 / 形态切换 ----
    def _set_window_alpha(self, value):
        try:
            self.root.attributes("-alpha", max(0.05, min(1.0, float(value))))
        except tk.TclError:
            pass

    # ---- 界面材质：液态玻璃（Win32 DWM Acrylic + Pillow 光学层）/ 经典哑光 ----
    def _glass_mode(self):
        return self.material_mode == MATERIAL_LIQUID

    def _fallback_glass_alpha(self):
        """Acrylic 不可用时的半透明深色玻璃透明度（随通透度 75%~98% 映射 0.88~0.97，默认 93%≈0.95）。"""
        op = max(GLASS_OPACITY_MIN, min(GLASS_OPACITY_MAX, int(self.glass_opacity)))
        t = (op - GLASS_OPACITY_MIN) / float(GLASS_OPACITY_MAX - GLASS_OPACITY_MIN)
        return 0.88 + t * 0.09

    def _acrylic_should_be_on(self):
        if not self._glass_mode() or not self._acrylic_supported:
            return False
        if self._is_docked() and self.dock_stage == "probe":
            return False
        if self._drag_active or self._resizing is not None or self._anim_state is not None:
            return False
        return True

    def _set_acrylic_enabled(self, enabled):
        if enabled and not self._glass_mode():
            return False
        if enabled:
            if not self._acrylic_supported:
                return False
            ok = set_window_acrylic(self.root, True, GLASS_TINT_RGB, self.glass_opacity)
            if not ok:
                self._acrylic_supported = False
                self._acrylic_active = False
                return False
            self._acrylic_active = True
            # 主面板 / 展开卡片使用 DWM 原生圆角，避免 Acrylic 溢出圆角产生黑角；吸附条由 Window Region 裁切
            if not (self._is_docked() and self.dock_stage != "card"):
                _set_dwm_corner_pref(_window_hwnd(self.root), 2)
            return True
        if self._acrylic_active or sys.platform == "win32":
            set_window_acrylic(self.root, False)
        self._acrylic_active = False
        return False

    def _sync_material_effect(self):
        """同步材质对应的 Acrylic / 降级半透明 / 静止透明度；拖拽、缩放、动画期间自动暂停 Acrylic。"""
        probe_stage = self._is_docked() and self.dock_stage == "probe"
        if not self._glass_mode():
            self._set_acrylic_enabled(False)
            if self._anim_state is None:
                self._set_window_alpha(PEEK_PROBE_ALPHA if probe_stage else 1.0)
            return
        if self._anim_state is not None:
            if self._acrylic_active:
                self._set_acrylic_enabled(False)
            return
        desired = self._acrylic_should_be_on()
        if desired != self._acrylic_active:
            self._set_acrylic_enabled(desired)
        if probe_stage:
            self._set_window_alpha(PEEK_PROBE_ALPHA)
        elif self._acrylic_active:
            self._set_window_alpha(1.0)
        elif self._drag_active or self._resizing is not None:
            # Acrylic 暂停期间保持平滑半透明
            self._set_window_alpha(GLASS_DRAG_ALPHA)
        else:
            # Acrylic 不支持 / 不可用：优雅降级为干净的半透明深色玻璃
            self._set_window_alpha(self._fallback_glass_alpha())

    def _draw_glass_header_fallback(self, hc, w, h):
        """无 Pillow 降级：Tk 线段近似 1px 锐利切面高光（左上角约 45% 冷白衰减到两侧暗灰，无雾层）。"""
        if not self._glass_mode():
            return
        top_hex, bot_hex = _glass_base_colors(self.glass_opacity)
        base = lerp_color(top_hex, bot_hex, 0.18)
        try:
            segs = max(24, int(w // 8))
            for i in range(segs):
                x0 = 1 + (w - 2) * i / float(segs)
                x1 = 1 + (w - 2) * (i + 1) / float(segs)
                nx = (i + 0.5) / float(segs)
                a = 0.06 + 0.39 * ((1.0 - nx) ** 1.15)
                hc.create_line(x0, 1, x1 + 1, 1,
                               fill=lerp_color(base, "#f2f8ff", a), width=1)
            vsegs = max(12, int(h // 6))
            for i in range(vsegs):
                y0 = 1 + (h - 2) * i / float(vsegs)
                y1 = 1 + (h - 2) * (i + 1) / float(vsegs)
                ny = (i + 0.5) / float(vsegs)
                al = 0.055 + 0.085 * (1.0 - ny)
                ar = 0.04 + 0.05 * (1.0 - ny)
                hc.create_line(1, y0, 1, y1 + 1,
                               fill=lerp_color(base, "#93a3b3", al), width=1)
                hc.create_line(w - 2, y0, w - 2, y1 + 1,
                               fill=lerp_color(base, "#6d7c8b", ar), width=1)
        except tk.TclError:
            pass

    def _draw_glass_body_fallback(self, c, w, h):
        """无 Pillow 降级：主画布黑曜石底 + 左右 / 底边 1px 压暗细线（无灰白雾层）。"""
        if not self._glass_mode():
            return
        _top_hex, bot_hex = _glass_base_colors(self.glass_opacity)
        try:
            c.create_line(1, 0, 1, h, fill=lerp_color(bot_hex, "#93a3b3", 0.12), width=1)
            c.create_line(w - 2, 0, w - 2, h, fill=lerp_color(bot_hex, "#6d7c8b", 0.07), width=1)
            c.create_line(0, h - 2, w, h - 2, fill=lerp_color(bot_hex, "#3a4654", 0.035), width=1)
        except tk.TclError:
            pass

    def _update_glass_surfaces(self):
        """维护主面板液态玻璃底图与标题栏玻璃覆盖层（仅在尺寸 / 材质 / 通透度变化时重绘）。"""
        liquid = self._glass_mode()
        hc = getattr(self, "_glass_header_canvas", None)
        if hc is None:
            return
        sep = getattr(self, "_header_sep", None)
        if not liquid:
            try:
                if hc.winfo_manager():
                    hc.place_forget()
            except tk.TclError:
                pass
            self._glass_header_visible = False
            self._glass_key = None
            self._glass_header_photo = None
            self._glass_body_photo = None
            self._glass_header_drawn_key = None
            try:
                self.canvas.configure(bg=BG)
                if sep is not None:
                    sep.configure(bg=BORDER)
                if self._is_peek():
                    self.root.configure(bg=PEEK_BG)
                else:
                    self.root.configure(bg=BG)
            except tk.TclError:
                pass
            self._apply_header_glass_colors()
            return
        w = int(self.win_w)
        h = HEADER_H if self.collapsed else int(self.win_h)
        key = (w, h, int(self.glass_opacity), bool(HAS_PIL))
        if key != self._glass_key:
            self._glass_key = key
            self._glass_header_photo = None
            self._glass_body_photo = None
            if HAS_PIL:
                full = draw_glass_backdrop_pil(w, h, radius=GLASS_PANEL_RADIUS,
                                               glass_opacity=self.glass_opacity)
                if full is not None:
                    hh = min(HEADER_H, h)
                    hdr = full.crop((0, 0, w, hh))
                    if len(self._glass_photos) > 16:
                        self._glass_photos.clear()
                    self._glass_header_photo = self._pil_photo(
                        hdr, self._glass_photos, ("hdr", key), 16)
                    if h > hh:
                        body = full.crop((0, hh, w, h))
                        self._glass_body_photo = self._pil_photo(
                            body, self._glass_photos, ("body", key), 16)
        _top_hex, bot_hex = _glass_base_colors(self.glass_opacity)
        header_bg = self._header_child_bg()
        try:
            hh = min(HEADER_H, int(self.win_h))
            if not self._glass_header_visible:
                hc.place(x=0, y=0, relwidth=1.0, height=hh)
                # Canvas.lower 是画布标签命令，这里需通过 Tcl lower 将底图层降到标题 / 按钮之下
                hc.tk.call("lower", hc._w)
                self._glass_header_visible = True
            if self._glass_header_drawn_key != key:
                hc.configure(bg=header_bg)
                hc.delete("all")
                if self._glass_header_photo is not None:
                    hc.create_image(0, 0, image=self._glass_header_photo, anchor="nw")
                else:
                    self._draw_glass_header_fallback(hc, w, hh)
                self._glass_header_drawn_key = key
        except tk.TclError:
            pass
        try:
            self.canvas.configure(bg=bot_hex)
            if sep is not None:
                sep.configure(bg="#141a22")
            self.header.configure(bg=header_bg)
            if not self._is_peek():
                self.root.configure(bg=bot_hex)
        except tk.TclError:
            pass
        self._apply_header_glass_colors()

    def _glass_highlight_line(self, c, x1, y, x2, bg, inset=8.0,
                              alpha=GLASS_CARD_HIGHLIGHT_ALPHA):
        """液态玻璃卡片 / 胶囊顶部 1px 极淡冷白高光顶线（预混色，兼容无 alpha 的 Tk Canvas）。"""
        if not self._glass_mode():
            return
        if x2 - x1 < 2 * inset + 4:
            return
        col = lerp_color(bg, "#eaf4ff", alpha)
        try:
            c.create_line(x1 + inset, y + 1.5, x2 - inset, y + 1.5,
                          fill=col, width=1, capstyle="round")
        except tk.TclError:
            pass

    def _apply_material_state(self, initial=False):
        """应用当前材质 / 通透度：更新玻璃光学层、Acrylic 与透明度，并重绘当前形态。"""
        self._peek_frame_photos.clear()
        self._probe_sig = None
        if self._is_peek():
            self._sync_material_effect()
            self._peek_sig = None
            self._draw_peek(force=True)
        elif not self.collapsed:
            self._sync_material_effect()
            self.redraw()
        else:
            self._sync_material_effect()
            self._update_glass_surfaces()

    def apply_appearance(self, material=None, glass_opacity=None, persist=True):
        """设置弹窗「外观」页实时预览 / 保存：界面材质模式 + 玻璃通透度。"""
        changed = False
        if material in MATERIAL_MODES and material != self.material_mode:
            self.material_mode = material
            changed = True
        if glass_opacity is not None:
            try:
                op = int(round(float(glass_opacity)))
            except (TypeError, ValueError):
                op = self.glass_opacity
            op = max(GLASS_OPACITY_MIN, min(GLASS_OPACITY_MAX, op))
            if op != self.glass_opacity:
                self.glass_opacity = op
                changed = True
        if changed:
            self._glass_key = None
            self._glass_header_drawn_key = None
            self._peek_frame_photos.clear()
            self._peek_sig = None
            self._probe_sig = None
            # 通透度 / 材质变化时立即重下发 Acrylic tint，实现滑块实时预览
            if self._glass_mode() and self._acrylic_supported and self._acrylic_active:
                self._set_acrylic_enabled(True)
        self._apply_material_state()
        if persist:
            self.save_appearance()

    def save_appearance(self):
        self.data["appearance"] = {"material": self.material_mode,
                                   "glass_opacity": int(self.glass_opacity),
                                   "v": GLASS_APPEARANCE_VERSION}
        self.save_data()

    def _set_dock_stage(self, stage):
        self.dock_stage = stage
        self.dock_expanded = (stage == "card")

    def _stage_target_base(self):
        return "probe" if self.dock_display_mode == DOCK_MODE_PROBE else "peek"

    @staticmethod
    def _ease_out_cubic(t):
        t = max(0.0, min(1.0, float(t)))
        return 1.0 - (1.0 - t) ** 3

    def _interrupt_state(self):
        """动画进行中时返回当前窗口坐标与透明度，用于反向平滑过渡不跳变。"""
        st = self._anim_state
        if st is not None:
            return (st["cur_x"], st["cur_y"]), st["cur_a"]
        return None, None

    def _cancel_dock_anim(self):
        if self._anim_job is not None:
            try:
                self.root.after_cancel(self._anim_job)
            except Exception:
                pass
            self._anim_job = None
        self._anim_state = None
        self._anim_seq += 1

    def _anim_setup(self, size, start_xy, alpha0):
        """取消旧动画并一次性设置目标窗口尺寸（位于动画起点），返回 (token, start_xy)。"""
        self._cancel_dock_anim()
        self._anim_seq += 1
        token = self._anim_seq
        w = max(1, int(round(size[0])))
        h = max(1, int(round(size[1])))
        sx = int(round(start_xy[0]))
        sy = int(round(start_xy[1]))
        # 动画期间临时关闭高开销 Acrylic，仅以坐标 + 透明度渐变动画，结束后恢复真实毛玻璃
        if self._acrylic_active:
            self._set_acrylic_enabled(False)
        self.root.geometry("%dx%d+%d+%d" % (w, h, sx, sy))
        self.root.update_idletasks()
        self._set_window_alpha(alpha0)
        return token, (sx, sy)

    def _anim_start(self, token, start_xy, final_xy, alpha0, alpha1, done=None,
                   duration_ms=DOCK_ANIM_MS):
        fx, fy = int(round(final_xy[0])), int(round(final_xy[1]))
        sx, sy = float(start_xy[0]), float(start_xy[1])
        if abs(sx - fx) < 0.5 and abs(sy - fy) < 0.5 and abs(alpha0 - alpha1) < 0.01:
            try:
                self.root.geometry("+%d+%d" % (fx, fy))
            except tk.TclError:
                return
            self._set_window_alpha(alpha1)
            self._sync_material_effect()
            if done:
                try:
                    done()
                except Exception:
                    pass
            return
        st = {"token": token, "x0": sx, "y0": sy, "x1": float(fx), "y1": float(fy),
              "cur_x": sx, "cur_y": sy, "cur_a": float(alpha0),
              "a0": float(alpha0), "a1": float(alpha1),
              "t0": time.monotonic(), "dur": max(0.001, duration_ms / 1000.0),
              "done": done}
        self._anim_state = st
        try:
            self._anim_job = self.root.after(DOCK_ANIM_TICK_MS, self._anim_tick, token)
        except tk.TclError:
            self._anim_job = None
            self._finish_dock_anim(token)

    def _anim_tick(self, token):
        st = self._anim_state
        if st is None or st.get("token") != token:
            return
        self._anim_job = None
        t = (time.monotonic() - st["t0"]) / st["dur"]
        if t >= 1.0:
            self._finish_dock_anim(token)
            return
        e = self._ease_out_cubic(t)
        x = st["x0"] + (st["x1"] - st["x0"]) * e
        y = st["y0"] + (st["y1"] - st["y0"]) * e
        a = st["a0"] + (st["a1"] - st["a0"]) * e
        st["cur_x"], st["cur_y"], st["cur_a"] = x, y, a
        try:
            self.root.geometry("+%d+%d" % (int(round(x)), int(round(y))))
            self._set_window_alpha(a)
        except tk.TclError:
            self._anim_state = None
            return
        try:
            self._anim_job = self.root.after(DOCK_ANIM_TICK_MS, self._anim_tick, token)
        except tk.TclError:
            self._anim_job = None
            self._finish_dock_anim(token)

    def _finish_dock_anim(self, token):
        st = self._anim_state
        if st is None or st.get("token") != token:
            return
        self._anim_job = None
        self._anim_state = None
        try:
            self.root.geometry("+%d+%d" % (int(round(st["x1"])), int(round(st["y1"]))))
        except tk.TclError:
            pass
        self._set_window_alpha(st["a1"])
        # 动画结束立即恢复真实亚克力毛玻璃（或经典 / 降级透明度）
        self._sync_material_effect()
        done = st.get("done")
        if done:
            try:
                done()
            except Exception:
                pass

    def _show_magnet_band(self, edge, w=None, h=None):
        """拖拽磁吸贴边时，在对应窗口边缘显示 3px 亮青绿核心 + 柔光过渡提示光带。"""
        band = getattr(self, "_magnet_band", None)
        if band is None or edge not in DOCK_EDGES:
            return
        self._magnet_edge = edge
        try:
            if w is None or h is None:
                w, h = self.root.winfo_width(), self.root.winfo_height()
            w, h = max(8, int(round(w))), max(8, int(round(h)))
            T = MAGNET_BAND_THICK
            colors = MAGNET_BAND_COLORS
            band.delete("all")
            band.configure(bg=BG)
            if edge == "top":
                band.place(x=0, y=0, width=w, height=T)
                for i, col in enumerate(colors):
                    band.create_rectangle(0, i, w, i + 1, fill=col, outline="")
            elif edge == "left":
                band.place(x=0, y=0, width=T, height=h)
                for i, col in enumerate(colors):
                    band.create_rectangle(i, 0, i + 1, h, fill=col, outline="")
            else:
                band.place(x=w - T, y=0, width=T, height=h)
                for i, col in enumerate(colors):
                    band.create_rectangle(i, 0, i + 1, h, fill=col, outline="")
            band.lift()
        except tk.TclError:
            pass

    def _hide_magnet_band(self):
        self._magnet_edge = None
        self._magnet_work = None
        band = getattr(self, "_magnet_band", None)
        if band is not None:
            try:
                band.place_forget()
            except tk.TclError:
                pass

    def _apply_startup_dock(self):
        """启动恢复：data.json 记录了吸附边缘时直接以灵动岛 / 10px 半隐藏探头形态出现在对应屏幕边缘。"""
        if not self._is_docked():
            return
        mon = self._monitor_for_rect(self._card_x, self._card_y, *self._card_size())
        self._normalize_dock_offset(mon)
        self._card_x, self._card_y = self._docked_expanded_xy(mon)
        self._enter_dock_stage(self._stage_target_base(), mon=mon, persist=True, animated=False)

    def _show_peek_ui(self):
        """切换为吸附预览条外观：隐藏标题栏与仪表盘画布，仅显示预览条画布。"""
        for w in (self.header, self._header_sep, self.canvas):
            try:
                w.pack_forget()
            except tk.TclError:
                pass
        self.root.configure(bg=PEEK_BG)
        try:
            self.peek_canvas.pack(fill="both", expand=True)
        except tk.TclError:
            pass
        self.hover_index = None
        self._badge_hover = False
        self._dsh_hover = False
        self._cursor = None
        self._set_canvas_cursor("")

    def _show_dashboard_ui(self):
        """恢复完整仪表盘外观：顶部标题栏 + 细分隔线 + 主画布（折叠态仅标题栏）。"""
        try:
            self.peek_canvas.pack_forget()
        except tk.TclError:
            pass
        self.root.configure(bg=BG)
        try:
            self.header.pack(fill="x", side="top")
            self._header_sep.pack(fill="x", side="top")
            if self.collapsed:
                self.canvas.pack_forget()
            else:
                self.canvas.pack(fill="both", expand=True)
        except tk.TclError:
            pass

    def _enter_dock_stage(self, stage, mon=None, persist=True, animated=True):
        """切换到吸附收起态（灵动岛预览条 / 10px 半隐藏探头），可选 140ms 收回动画。"""
        if not self._is_docked():
            return
        if stage not in ("peek", "probe"):
            stage = self._stage_target_base()
        self._cancel_hover_jobs()
        self._hide_magnet_band()
        cur_xy, cur_alpha = self._interrupt_state() if animated else (None, None)
        self._set_dock_stage(stage)
        if mon is None:
            mon = self._monitor_for_rect(self._card_x, self._card_y, *self._card_size())
        self._normalize_dock_offset(mon)
        self._card_x, self._card_y = self._docked_expanded_xy(mon)
        tx, ty = self._peek_xy(mon)
        pw, ph = self._peek_size()
        self._apply_topmost()
        self._show_peek_ui()
        alpha1 = PEEK_PROBE_ALPHA if stage == "probe" else 1.0
        if not animated:
            self._cancel_dock_anim()
            try:
                self.root.geometry("%dx%d+%d+%d" % (pw, ph, int(tx), int(ty)))
                self.root.update_idletasks()
            except tk.TclError:
                return
            self._set_window_alpha(alpha1)
            apply_window_region(self.root, self.dock_edge, pw, ph)
            self._peek_sig = None
            self._probe_sig = None
            self._draw_peek(force=True)
            self._peek_armed = not self._pointer_in_rect(tx, ty, pw, ph)
            self._ensure_dock_poll()
            self._sync_material_effect()
            if persist:
                self.save_window()
            return
        boundary = self._edge_at_monitor_boundary(self.dock_edge, mon, pw, ph, tx, ty)
        if cur_xy is not None:
            start_x, start_y = cur_xy
            alpha0 = cur_alpha if cur_alpha is not None else DOCK_ANIM_ALPHA
        elif boundary:
            start_x, start_y = tx, ty
            alpha0 = DOCK_BOUNDARY_ALPHA
        else:
            start_x, start_y = self._edge_shift_xy(tx, ty, pw, ph, self.dock_edge,
                                                   DOCK_RETRACT_DIST, outward=False)
            start_x, start_y = self._clamp_to_work(start_x, start_y, pw, ph, mon)
            alpha0 = DOCK_ANIM_ALPHA
        try:
            token, start_xy = self._anim_setup((pw, ph), (start_x, start_y), alpha0)
        except tk.TclError:
            return
        apply_window_region(self.root, self.dock_edge, pw, ph)
        self._peek_sig = None
        self._probe_sig = None
        self._draw_peek(force=True)
        self._peek_armed = not self._pointer_in_rect(tx, ty, pw, ph)
        self._ensure_dock_poll()
        if persist:
            self.save_window()
        self._anim_start(token, start_xy, (tx, ty), alpha0, alpha1, done=None)

    def _enter_peek_mode(self, mon=None, persist=True, stage=None, animated=False):
        """兼容入口：切换到吸附收起态（默认取当前展示模式对应的灵动岛 / 探头形态）。"""
        if not self._is_docked():
            return
        if stage not in ("peek", "probe"):
            stage = self._stage_target_base()
        self._enter_dock_stage(stage, mon=mon, persist=persist, animated=animated)

    def _enter_dock(self, edge, offset=None, mon=None, persist=True, animated=True):
        """进入吸附态：自动置顶并平滑收起为对应边缘的灵动岛 / 半隐藏探头。"""
        if edge not in DOCK_EDGES:
            return
        cw, ch = self._card_size()
        if mon is None:
            if self._is_docked():
                mon = self._monitor_for_rect(self._card_x, self._card_y, cw, ch)
            else:
                x, y = self.root.winfo_x(), self.root.winfo_y()
                mon = self._monitor_for_rect(x, y, cw, ch)
        l, t, r, b = mon["work"]
        if not self._is_docked():
            self._pre_dock_topmost = bool(self.topmost)
        self.dock_edge = edge
        self.topmost = True
        if offset is None:
            if edge == "top":
                offset = ((r - l) - cw) // 2
            else:
                offset = ((b - t) - ch) // 2
        self.dock_offset = int(round(offset))
        self._normalize_dock_offset(mon)
        self._card_x, self._card_y = self._docked_expanded_xy(mon)
        self._enter_dock_stage(self._stage_target_base(), mon=mon, persist=persist,
                               animated=animated)

    def _expand_dock(self, animated=True):
        """悬停 / 单击展开：紧贴吸附边缘滑出完整仪表盘卡片（140ms cubic ease-out）。"""
        if not self._is_docked() or self.dock_stage == "card":
            return
        self._cancel_hover_jobs()
        self._hide_magnet_band()
        cur_xy, cur_alpha = self._interrupt_state() if animated else (None, None)
        self._set_dock_stage("card")
        mon = self._monitor_for_rect(self._card_x, self._card_y, *self._card_size())
        self._normalize_dock_offset(mon)
        self._card_x, self._card_y = self._docked_expanded_xy(mon)
        cw, ch = self._card_size()
        fx, fy = self._card_x, self._card_y
        self._show_dashboard_ui()
        self._apply_topmost()
        apply_window_region(self.root, None)
        apply_round_corners(self.root)
        if not animated:
            self._cancel_dock_anim()
            try:
                self.root.geometry("%dx%d+%d+%d" % (cw, ch, fx, fy))
                self.root.update_idletasks()
            except tk.TclError:
                return
            self.redraw()
            self._sync_material_effect()
            return
        boundary = self._edge_at_monitor_boundary(self.dock_edge, mon, cw, ch, fx, fy)
        if cur_xy is not None:
            start_x, start_y = cur_xy
            alpha0 = cur_alpha if cur_alpha is not None else DOCK_ANIM_ALPHA
        elif boundary:
            start_x, start_y = fx, fy
            alpha0 = DOCK_BOUNDARY_ALPHA
        else:
            start_x, start_y = self._edge_shift_xy(fx, fy, cw, ch, self.dock_edge,
                                                   DOCK_SLIDE_DIST, outward=True)
            alpha0 = DOCK_ANIM_ALPHA
        try:
            token, start_xy = self._anim_setup((cw, ch), (start_x, start_y), alpha0)
        except tk.TclError:
            return
        self.redraw()
        self._anim_start(token, start_xy, (fx, fy), alpha0, 1.0, done=None)

    def _wake_from_probe(self, animated=True):
        """半隐藏探头 → 灵动岛预览条：从 10px 探头边平滑滑出完整预览条（140ms）。"""
        if not self._is_docked() or self.dock_stage != "probe" or self._dock_lock():
            return
        self._cancel_hover_jobs()
        self._hide_magnet_band()
        cur_xy, cur_alpha = self._interrupt_state() if animated else (None, None)
        mon = self._monitor_for_rect(self._card_x, self._card_y, *self._card_size())
        self._normalize_dock_offset(mon)
        self._card_x, self._card_y = self._docked_expanded_xy(mon)
        self._set_dock_stage("peek")
        self._peek_armed = True
        pw, ph = self._peek_layout_size()
        fx, fy = self._peek_xy(mon)
        self._apply_topmost()
        self._show_peek_ui()
        if not animated:
            self._cancel_dock_anim()
            try:
                self.root.geometry("%dx%d+%d+%d" % (pw, ph, int(fx), int(fy)))
                self.root.update_idletasks()
            except tk.TclError:
                return
            apply_window_region(self.root, self.dock_edge, pw, ph)
            self._peek_sig = None
            self._draw_peek(force=True)
            self._ensure_dock_poll()
            self._sync_material_effect()
            return
        boundary = self._edge_at_monitor_boundary(self.dock_edge, mon, pw, ph, fx, fy)
        if cur_xy is not None:
            start_x, start_y = cur_xy
            alpha0 = cur_alpha if cur_alpha is not None else DOCK_ANIM_ALPHA
        elif boundary:
            start_x, start_y = fx, fy
            alpha0 = DOCK_BOUNDARY_ALPHA
        else:
            slide = (ph - PEEK_PROBE_THICK) if self.dock_edge == "top" else (pw - PEEK_PROBE_THICK)
            start_x, start_y = self._edge_shift_xy(fx, fy, pw, ph, self.dock_edge,
                                                   max(0, slide), outward=True)
            alpha0 = DOCK_ANIM_ALPHA
        try:
            token, start_xy = self._anim_setup((pw, ph), (start_x, start_y), alpha0)
        except tk.TclError:
            return
        apply_window_region(self.root, self.dock_edge, pw, ph)
        self._peek_sig = None
        self._draw_peek(force=True)
        self._ensure_dock_poll()
        self._anim_start(token, start_xy, (fx, fy), alpha0, 1.0, done=None)

    def _collapse_dock(self, animated=True):
        """自动收起：从完整仪表盘 / 灵动岛收回为灵动岛预览条或 10px 半隐藏探头。"""
        if not self._is_docked() or self.dock_stage == "probe":
            return
        if self._dock_lock():
            return
        target = self._stage_target_base()
        if self.dock_stage == "peek" and target == "peek":
            return
        self._enter_dock_stage(target, mon=None, persist=False, animated=animated)

    def _undock_to_card(self, x=None, y=None, persist=True):
        """脱离吸附：恢复普通桌面卡片，恢复用户原本的置顶设置与保存的窗口宽高。"""
        if not self._is_docked():
            return
        self._cancel_hover_jobs()
        self._cancel_dock_anim()
        self._hide_magnet_band()
        self._stop_dock_poll()
        self._peek_pressing = False
        self._peek_drag_detached = False
        self.dock_edge = "none"
        self._set_dock_stage("peek")
        self._drag_from_dock = None
        self._drag_origin_work = None
        self._drag_xy = None
        self._drag_active = False
        self.topmost = bool(self._pre_dock_topmost)
        self._show_dashboard_ui()
        cw, ch = self._card_size()
        if x is None or y is None:
            x, y = self._card_x, self._card_y
        mon = self._monitor_for_rect(x, y, cw, ch)
        x, y = self._clamp_to_work(x, y, cw, ch, mon)
        self._card_x, self._card_y = int(x), int(y)
        self._apply_topmost()
        try:
            self.root.geometry("%dx%d+%d+%d" % (cw, ch, self._card_x, self._card_y))
            self.root.update_idletasks()
        except tk.TclError:
            return
        apply_window_region(self.root, None)
        apply_round_corners(self.root)
        if not self.collapsed:
            self.redraw()
        self._sync_material_effect()
        if persist:
            self.save_window()

    def apply_dock_config(self, edge, auto_snap, display_mode=None):
        """应用设置弹窗中的「边缘吸附」配置（边缘模式 / 自动吸附 / 常驻灵动岛或半隐藏探头）。"""
        edge = edge if edge in DOCK_EDGES else "none"
        self.dock_auto_snap = bool(auto_snap)
        if display_mode in DOCK_DISPLAY_MODES:
            self.dock_display_mode = display_mode
        if edge == "none":
            if self._is_docked():
                self._undock_to_card(persist=False)
            else:
                self.dock_edge = "none"
                self._set_dock_stage("peek")
            self._stop_dock_poll()
            self._cancel_hover_jobs()
            self.save_window()
            if not self.collapsed and not self._is_docked():
                self.redraw()
            return
        if self._is_docked() and self.dock_edge == edge:
            # 已处于目标边缘：若当前未展开则同步原生的灵动岛 / 探头形态；展开态待弹窗关闭后自然收起
            if self.dock_stage != "card":
                base = self._stage_target_base()
                if self.dock_stage != base:
                    if base == "peek":
                        self._wake_from_probe()
                    else:
                        self._enter_dock_stage("probe", animated=True)
            self.save_window()
            return
        if self._is_docked():
            mon = self._monitor_for_rect(self._card_x, self._card_y, *self._card_size())
        else:
            x, y = self.root.winfo_x(), self.root.winfo_y()
            mon = self._monitor_for_rect(x, y, *self._card_size())
        l, t, r, b = mon["work"]
        cw, ch = self._card_size()
        offset = ((r - l) - cw) // 2 if edge == "top" else ((b - t) - ch) // 2
        self._enter_dock(edge, offset=offset, mon=mon, persist=False, animated=True)
        self.save_window()

    # ---- 边缘吸附：悬停计时 / 指针巡检 / 操作保护锁 ----
    def _dock_lock(self):
        """操作保护：弹窗打开、拖拽窗口或缩放边缘期间锁定展开态并暂停自动收起。"""
        pressing = self._press_xy is not None and not self._peek_pressing
        return (bool(self._dialogs) or self._resizing is not None
                or pressing or self._menu_open)

    def _pointer_pos(self):
        try:
            return self.root.winfo_pointerxy()
        except tk.TclError:
            return None

    def _pointer_inside_window(self):
        pos = self._pointer_pos()
        if not pos or pos[0] < 0 or pos[1] < 0:
            return False
        try:
            if not self.root.winfo_viewable():
                return False
            x, y = self.root.winfo_rootx(), self.root.winfo_rooty()
            w, h = self.root.winfo_width(), self.root.winfo_height()
        except tk.TclError:
            return False
        return x <= pos[0] < x + w and y <= pos[1] < y + h

    def _pointer_inside_hover_zone(self):
        """展开态悬停有效区：完整卡片矩形 ∪ 原预览条矩形。

        顶部预览条较宽（约 610px）而用户卡片可能较窄（默认 476px），
        指针停在预览条两端展开后仍视为有效悬停，避免刚展开就触发移出收起。
        """
        if self._pointer_inside_window():
            return True
        if self._is_docked() and self.dock_expanded:
            pos = self._pointer_pos()
            if not pos:
                return False
            try:
                px, py = self._peek_xy()
                pw, ph = self._peek_size()
            except Exception:
                return False
            return px <= pos[0] < px + pw and py <= pos[1] < py + ph
        return False

    def _ensure_dock_poll(self):
        if self._dock_poll_job is None and self._is_docked():
            try:
                self._dock_poll_job = self.root.after(DOCK_POLL_MS, self._dock_poll)
            except tk.TclError:
                self._dock_poll_job = None

    def _stop_dock_poll(self):
        if self._dock_poll_job is not None:
            try:
                self.root.after_cancel(self._dock_poll_job)
            except Exception:
                pass
            self._dock_poll_job = None

    def _cancel_expand_job(self):
        if self._expand_job is not None:
            try:
                self.root.after_cancel(self._expand_job)
            except Exception:
                pass
            self._expand_job = None

    def _cancel_collapse_job(self):
        if self._collapse_job is not None:
            try:
                self.root.after_cancel(self._collapse_job)
            except Exception:
                pass
            self._collapse_job = None

    def _cancel_probe_wake_job(self):
        if self._probe_wake_job is not None:
            try:
                self.root.after_cancel(self._probe_wake_job)
            except Exception:
                pass
            self._probe_wake_job = None

    def _cancel_hover_jobs(self):
        self._cancel_expand_job()
        self._cancel_collapse_job()
        self._cancel_probe_wake_job()

    def _schedule_collapse(self):
        if self._collapse_job is not None:
            return
        try:
            self._collapse_job = self.root.after(DOCK_COLLAPSE_DELAY_MS, self._confirm_collapse)
        except tk.TclError:
            self._collapse_job = None

    def _dock_poll(self):
        self._dock_poll_job = None
        if not self._is_docked():
            return
        try:
            if not self.root.winfo_exists():
                return
        except tk.TclError:
            return
        self._update_dock_hover()
        self._ensure_dock_poll()

    def _update_dock_hover(self):
        """每 50ms 巡检：常驻模式悬停 180ms 展开；半隐藏探头 100ms 唤醒灵动岛再 240ms 展开；移开 350ms 收起。"""
        if not self._is_docked():
            return
        if self._peek_pressing:
            self._cancel_hover_jobs()
            return
        if self._dock_lock():
            self._cancel_hover_jobs()
            if self.dock_stage != "card":
                self._expand_dock()
            return
        stage = self.dock_stage
        inside = self._pointer_inside_hover_zone()
        if stage == "card":
            self._cancel_probe_wake_job()
            self._cancel_expand_job()
            if inside:
                self._cancel_collapse_job()
            elif self._collapse_job is None:
                self._schedule_collapse()
            return
        if stage == "probe":
            self._cancel_collapse_job()
            self._cancel_expand_job()
            if not inside:
                self._peek_armed = True
                self._cancel_probe_wake_job()
                return
            if not self._peek_armed:
                self._cancel_probe_wake_job()
                return
            if self._probe_wake_job is None:
                try:
                    self._probe_wake_job = self.root.after(
                        DOCK_PROBE_WAKE_MS, self._confirm_probe_wake)
                except tk.TclError:
                    self._probe_wake_job = None
            return
        # stage == "peek"（灵动岛预览条）
        self._cancel_probe_wake_job()
        if not inside:
            self._peek_armed = True
            self._cancel_expand_job()
            if self.dock_display_mode == DOCK_MODE_PROBE:
                if self._collapse_job is None:
                    self._schedule_collapse()
            else:
                self._cancel_collapse_job()
            return
        if self.dock_display_mode == DOCK_MODE_PROBE:
            self._cancel_collapse_job()
        if not self._peek_armed:
            self._cancel_expand_job()
            return
        # 滑出 / 收回动画期间不启动展开倒计时，待灵动岛完整滑出后再累计停留时间
        if self._anim_state is not None:
            self._cancel_expand_job()
            return
        if self._expand_job is None:
            delay = (DOCK_PEEK_EXPAND_MS if self.dock_display_mode == DOCK_MODE_PROBE
                     else DOCK_EXPAND_DELAY_MS)
            try:
                self._expand_job = self.root.after(delay, self._confirm_expand)
            except tk.TclError:
                self._expand_job = None

    def _confirm_probe_wake(self):
        self._probe_wake_job = None
        if not self._is_docked() or self.dock_stage != "probe" or self._dock_lock():
            return
        if not self._peek_armed or not self._pointer_inside_window():
            return
        self._wake_from_probe()

    def _confirm_expand(self):
        self._expand_job = None
        if not self._is_docked() or self.dock_stage != "peek" or self._dock_lock():
            return
        if not self._peek_armed or not self._pointer_inside_window():
            return
        self._expand_dock()

    def _confirm_collapse(self):
        self._collapse_job = None
        if not self._is_docked() or self._dock_lock():
            return
        stage = self.dock_stage
        if stage == "probe":
            return
        if stage == "peek" and self.dock_display_mode != DOCK_MODE_PROBE:
            return
        if self._pointer_inside_hover_zone():
            return
        self._collapse_dock()

    def _on_dialog_closed(self):
        """编辑 / 设置弹窗关闭后：若鼠标已在卡片外，恢复 350ms 自动收起计时。"""
        if not self._is_docked():
            return
        self._cancel_hover_jobs()
        stage = self.dock_stage
        if stage == "card" or (stage == "peek" and self.dock_display_mode == DOCK_MODE_PROBE):
            if not self._pointer_inside_hover_zone():
                self._schedule_collapse()

    # ---- 边缘吸附：预览条 / 探头直接拖动（沿边滑动 · 向外 >36px 脱离） ----
    def _on_peek_press(self, e):
        if not self._is_docked() or self.dock_stage == "card":
            return
        self._cancel_hover_jobs()
        self._hide_magnet_band()
        self._magnet_suppressed = False
        self._peek_pressing = True
        self._peek_drag_detached = False
        self._press_xy = (e.x_root, e.y_root)
        self._win_xy = (self.root.winfo_x(), self.root.winfo_y())
        self._moved = False
        self._drag_xy = None
        self._drag_from_dock = self.dock_edge
        mon = self._monitor_for_rect(self._card_x, self._card_y, *self._card_size())
        self._drag_origin_work = mon["work"]

    def _on_peek_root_drag(self, e):
        if self._peek_pressing:
            self._on_peek_drag(e)

    def _on_peek_root_release(self, e):
        if self._peek_pressing:
            self._on_peek_release(e)

    def _on_peek_drag(self, e):
        if not self._peek_pressing or not self._press_xy:
            return
        dx = e.x_root - self._press_xy[0]
        dy = e.y_root - self._press_xy[1]
        if abs(dx) > 3 or abs(dy) > 3:
            self._moved = True
        if not self._moved:
            return
        if not self._drag_active:
            self._drag_active = True
            self._sync_material_effect()
        if self._peek_drag_detached:
            self._on_drag(e)
            return
        if not self._is_docked():
            return
        w = self.root.winfo_width()
        h = self.root.winfo_height()
        nx = self._win_xy[0] + dx
        ny = self._win_xy[1] + dy
        origin = self._drag_origin_work or self._monitor_for_rect(nx, ny, w, h)["work"]
        edge = self.dock_edge
        away = self._dock_away_distance(edge, origin, nx, ny, w, h)
        if away > DOCK_UNDOCK_DIST:
            self._detach_peek_during_drag(nx, ny, w, h, e)
            return
        l, t, r, b = origin
        if edge == "top":
            nx = max(l, min(int(round(nx)), max(l, r - w)))
            ny = t
        elif edge == "left":
            nx = l
            ny = max(t, min(int(round(ny)), max(t, b - h)))
        else:
            nx = r - w
            ny = max(t, min(int(round(ny)), max(t, b - h)))
        self._show_magnet_band(edge, w, h)
        self._drag_xy = (int(nx), int(ny))
        self.root.geometry("+%d+%d" % (int(nx), int(ny)))

    def _detach_peek_during_drag(self, nx, ny, w, h, e):
        """预览条 / 探头被向外拖离 >36px：顺滑脱离吸附恢复为普通浮动卡片并继续拖拽。"""
        self._cancel_hover_jobs()
        self._cancel_dock_anim()
        self._hide_magnet_band()
        self._stop_dock_poll()
        pcx = nx + w / 2.0
        pcy = ny + h / 2.0
        cw, ch = self._card_size()
        cx = pcx - cw / 2.0
        cy = pcy - ch / 2.0
        mon = self._monitor_for_rect(cx, cy, cw, ch)
        cx, cy = self._clamp_to_work(cx, cy, cw, ch, mon)
        self.dock_edge = "none"
        self._set_dock_stage("peek")
        self._drag_from_dock = None
        self._drag_origin_work = None
        self._magnet_suppressed = True
        self._drag_active = True
        self.topmost = bool(self._pre_dock_topmost)
        self._show_dashboard_ui()
        self._apply_topmost()
        apply_window_region(self.root, None)
        apply_round_corners(self.root)
        self._card_x, self._card_y = int(cx), int(cy)
        try:
            self.root.geometry("%dx%d+%d+%d" % (cw, ch, self._card_x, self._card_y))
            self.root.update_idletasks()
        except tk.TclError:
            return
        if not self.collapsed:
            self.redraw()
        self._sync_material_effect()
        self._peek_drag_detached = True
        self._press_xy = (e.x_root, e.y_root)
        self._win_xy = (self._card_x, self._card_y)
        self._drag_xy = (self._card_x, self._card_y)
        self._moved = True
        self.save_window()

    def _finish_peek_drag(self):
        if not self._is_docked() or self.dock_stage == "card":
            return
        if self._drag_xy is not None:
            sx, sy = self._drag_xy
        else:
            sx, sy = self.root.winfo_x(), self.root.winfo_y()
        w = self.root.winfo_width()
        h = self.root.winfo_height()
        origin = self._drag_origin_work
        if origin is None:
            mon = self._monitor_for_rect(sx, sy, w, h)
        else:
            mon = {"work": origin, "monitor": origin}
        l, t, r, b = mon["work"]
        cw, ch = self._card_size()
        if self.dock_edge == "top":
            self.dock_offset = int(round((sx + w / 2.0) - cw / 2.0 - l))
        else:
            self.dock_offset = int(round((sy + h / 2.0) - ch / 2.0 - t))
        self._normalize_dock_offset(mon)
        self._card_x, self._card_y = self._docked_expanded_xy(mon)
        fx, fy = self._peek_xy(mon)
        pw, ph = self._peek_size()
        try:
            self.root.geometry("%dx%d+%d+%d" % (pw, ph, int(fx), int(fy)))
            self.root.update_idletasks()
        except tk.TclError:
            return
        apply_window_region(self.root, self.dock_edge, pw, ph)
        self._peek_sig = None
        self._probe_sig = None
        self._draw_peek(force=True)
        self._set_window_alpha(PEEK_PROBE_ALPHA if self.dock_stage == "probe" else 1.0)
        self._peek_armed = not self._pointer_in_rect(fx, fy, pw, ph)
        self.save_window()

    def _on_peek_release(self, e):
        if not self._peek_pressing:
            return
        self._peek_pressing = False
        detached = self._peek_drag_detached
        self._peek_drag_detached = False
        moved = self._moved
        self._hide_magnet_band()
        self._cancel_hover_jobs()
        self._drag_active = False
        if detached:
            if moved:
                self._finish_window_drag(e)
            self._press_xy = None
            self._moved = False
            self._drag_xy = None
            self._drag_from_dock = None
            self._drag_origin_work = None
            self._magnet_suppressed = False
            self._sync_material_effect()
            return
        if moved:
            self._finish_peek_drag()
            self._press_xy = None
            self._moved = False
            self._drag_xy = None
            self._drag_origin_work = None
            self._magnet_suppressed = False
            self._ensure_dock_poll()
            self._sync_material_effect()
            return
        self._press_xy = None
        self._moved = False
        self._drag_xy = None
        self._drag_origin_work = None
        self._magnet_suppressed = False
        if not self._is_docked():
            self._sync_material_effect()
            return
        if self.dock_stage == "probe":
            self._wake_from_probe()
        elif self.dock_stage == "peek":
            self._peek_armed = True
            self._expand_dock()
        self._sync_material_effect()

    # ---- 边缘吸附：预览条数据与 OLED 绘制（Pillow 缓存 + 无 Pillow 降级） ----
    def _tool_outer_ratio(self, key, ring_groups, now):
        """三大主力迷你圆环：只取 5h 外环额度比例；获取失败 / 无数据 / 待设置返回 None（暗灰空底轨）。"""
        indices = ring_groups.get(key) or []
        if not indices:
            return None
        short, _long = self._ring_items(indices)
        if short is None:
            return None
        slot = self._ring_slot(short, now)
        ratio = slot.get("ratio") if slot else None
        if isinstance(ratio, (int, float)):
            return max(0.0, min(1.0, float(ratio)))
        return None

    def _peek_deadline_count(self):
        return sum(1 for it in self.items if it.get("type") == "deadline")

    def _peek_top_layout(self):
        """顶部灵动岛自适应布局：6 个状态胶囊 + 尾段 Token Plan 与全部 deadline 订阅。

        尾段结构：Token 比例 + 2px 亮青蓝微光底线 │ 各 deadline 条目（彩色圆点 + 剩余天数）并排；
        订阅数量变化时自动重算加宽，保证多条订阅清晰不截断。
        """
        key = self._peek_deadline_count()
        cached = self._peek_top_layout_cache
        if cached is not None and cached.get("_key") == key:
            return cached
        name_b = self._font(FS_SM, bold=True)
        name_r = self._font(FS_SM)
        badge_spec = self._font(FS_SM)
        badge_reserve = max(self._text_width("5折", badge_spec),
                            self._text_width("高峰", badge_spec))
        x = PEEK_TOP_PAD_X
        y = (PEEK_TOP_H - ACTIVITY_H) / 2.0
        capsules = []
        for name in ACTIVITY_NAMES:
            name_w = max(self._text_width(name, name_b), self._text_width(name, name_r))
            if name in PEEK_RING_TOOLS:
                w = PEEK_TOP_RING_TEXT_DX + name_w + PEEK_TOP_RING_RIGHT_PAD
                kind = "ring"
            else:
                extra = (4 + badge_reserve) if name == "DSH" else 0
                w = name_w + ACTIVITY_W_PAD + extra
                kind = "led"
            capsules.append({"name": name, "kind": kind, "x": x, "y": y,
                             "w": w, "h": ACTIVITY_H})
            x += w + PEEK_TOP_CAP_GAP
        capsules_end = x - PEEK_TOP_CAP_GAP
        tok_label_w = self._text_width("Token", self._font(FS_SM))
        tok_val_spec = self._font(FS_SM, bold=True, mono=True)
        tok_val_max = max(self._text_width(PEEK_TOP_TOKEN_MAX, tok_val_spec),
                          self._text_width("—", tok_val_spec),
                          self._text_width("…", tok_val_spec))
        token_w = tok_label_w + PEEK_TOP_TOKEN_GAP + tok_val_max
        day_spec = self._font(FS_SM, bold=True, mono=True)
        day_max = max(self._text_width(PEEK_TOP_DAY_MAX, day_spec),
                      self._text_width("—", day_spec),
                      self._text_width("…", day_spec))
        entry_w = PEEK_TOP_SUB_TEXT_DX + day_max
        sep_x = capsules_end + PEEK_TOP_SEP_MARGIN
        token_x = sep_x + 8
        token_right = token_x + token_w
        entries = []
        if key > 0:
            divider_x = token_right + PEEK_TOP_DIV_GAP
            entries_x0 = divider_x + PEEK_TOP_DIV_GAP
            ex = entries_x0
            for _ in range(key):
                entries.append({"x": ex, "w": entry_w})
                ex += entry_w + PEEK_TOP_ENTRY_GAP
            content_right = entries[-1]["x"] + entry_w
        else:
            divider_x = None
            entries_x0 = None
            content_right = token_right
        natural_right = content_right + PEEK_TOP_PAD_RIGHT
        width = max(PEEK_TOP_MIN_W, natural_right)
        layout = {"_key": key, "width": int(round(width)), "height": PEEK_TOP_H,
                  "capsules": capsules, "capsules_end": capsules_end,
                  "sep_x": sep_x, "token_x": token_x, "token_w": token_w,
                  "tok_label_w": tok_label_w, "tok_val_gap": PEEK_TOP_TOKEN_GAP,
                  "divider_x": divider_x, "entries": entries,
                  "entries_x0": entries_x0, "entry_w": entry_w,
                  "badge_reserve": badge_reserve}
        self._peek_top_layout_cache = layout
        return layout

    def _peek_side_layout(self):
        """侧边纵向 HUD 自适应布局：上段 3 环卡 + 中段 3 小胶囊 + 下段 Token 比例与全部 deadline 订阅竖排。"""
        key = self._peek_deadline_count()
        cached = self._peek_side_layout_cache
        if cached is not None and cached.get("_key") == key:
            return cached
        w = PEEK_SIDE_W
        x = (w - PEEK_SIDE_CARD_W) / 2.0
        y = PEEK_SIDE_PAD_TOP
        ring_cards = []
        for name in PEEK_SIDE_RING_TOOLS:
            ring_cards.append({"name": name, "x": x, "y": y,
                               "w": PEEK_SIDE_CARD_W, "h": PEEK_SIDE_CARD_H})
            y += PEEK_SIDE_CARD_H + PEEK_SIDE_CARD_GAP
        cards_end = y - PEEK_SIDE_CARD_GAP
        divider1_y = cards_end + PEEK_SIDE_SECTION_GAP
        y = divider1_y + PEEK_SIDE_SECTION_GAP
        small_capsules = []
        for name in PEEK_LED_TOOLS:
            small_capsules.append({"name": name, "x": x, "y": y,
                                   "w": PEEK_SIDE_CARD_W, "h": PEEK_SIDE_CAP_H})
            y += PEEK_SIDE_CAP_H + PEEK_SIDE_CAP_GAP
        caps_end = y - PEEK_SIDE_CAP_GAP
        divider2_y = caps_end + PEEK_SIDE_SECTION_GAP
        token_cy = divider2_y + 16
        bar_top = divider2_y + 30
        entry_y0 = divider2_y + 50
        entry_step = 18
        entry_ys = [entry_y0 + i * entry_step for i in range(key)]
        height = 308 if not entry_ys else entry_ys[-1] + 16
        layout = {"_key": key, "width": w, "height": int(round(height)),
                  "ring_cards": ring_cards, "small_capsules": small_capsules,
                  "divider1_y": divider1_y, "divider2_y": divider2_y,
                  "token_cy": token_cy, "bar_top": bar_top,
                  "entry_y0": entry_y0, "entry_step": entry_step,
                  "entry_ys": entry_ys, "cx": w / 2.0}
        self._peek_side_layout_cache = layout
        return layout

    def _peek_state_style(self, state, pt=FS_SM):
        """三态胶囊文字配色与字重：working 纯白 Bold；idle 灰白 Regular；offline 暗灰 Regular。"""
        if state == "working":
            return "#ffffff", self._font(pt, bold=True)
        if state == "idle":
            return "#e2e8f0", self._font(pt)
        return "#7b8592", self._font(pt)

    def _peek_token_summary(self, now):
        """预览条 Token Plan 剩余比例：返回 (text, text_color, ratio, bar_color)。"""
        item = None
        for it in self.items:
            if it.get("type") != "deadline" and self._is_token_plan_item(it):
                item = it
                break
        if item is None:
            return "—", TEXT_DIM, None, BAR_TRACK
        info = self._bar_info(item, now)
        ratio = None
        if info.get("ok") is True:
            if item.get("type") == "live":
                ok, r, _right, _extra, _detail, _col = self._live_parts(item, now)
                if ok and isinstance(r, (int, float)):
                    ratio = max(0.0, min(1.0, float(r)))
            else:
                st = item_status(item, now)
                if st is not None:
                    ratio = max(0.0, min(1.0, float(st["ratio"])))
        if ratio is None:
            if info.get("ok") is None:
                return "…", TEXT_DIM, None, BAR_TRACK
            if info.get("ok") is False:
                return "—", RED_TEXT, None, RED
            return "—", TEXT_DIM, None, BAR_TRACK
        return ("%d%%" % round(ratio * 100), status_text_color(ratio),
                ratio, status_color(ratio))

    def _peek_deadline_summaries(self, now):
        """全部 deadline 订阅（按主卡片条目顺序）的紧凑摘要：彩色圆点 + 剩余天数 + 预警色 + 微光条数据。"""
        out = []
        for it in self.items:
            if it.get("type") != "deadline":
                continue
            info = self._bar_info(it, now)
            dot = info.get("col") or it.get("color") or PALETTE[0]
            rem = info.get("remaining")
            if info.get("ok") is True and isinstance(rem, (int, float)):
                rem = max(0.0, float(rem))
                days = int(rem // 86400)
                text = "%dd" % days
                text_col = days_text_color(rem)
                bar_ratio = 0.0 if rem <= 0 else min(1.0, (rem / 86400.0) / 30.0)
                bar_col = days_bar_color(rem)
            else:
                text = "—"
                err = info.get("error") or ""
                text_col = RED_TEXT if (info.get("ok") is False and err and err != "待设置") else TEXT_DIM
                bar_ratio = 0.0
                bar_col = RED if text_col == RED_TEXT else BAR_TRACK
            out.append({"text": text, "text_col": text_col, "dot": dot,
                        "bar_ratio": bar_ratio, "bar_col": bar_col})
        return out

    def _peek_shortest_subscription(self, now):
        """兼容辅助：全部订阅中剩余天数最短的一项 (text, text_color, bar_ratio, bar_color)。"""
        best = None
        for it in self.items:
            if it.get("type") != "deadline":
                continue
            st = item_status(it, now)
            if st is None or st.get("remaining") is None:
                continue
            if best is None or st["remaining"] < best:
                best = st["remaining"]
        if best is None:
            return "—", TEXT_DIM, 0.0, BAR_TRACK
        rem = max(0.0, float(best))
        days = int(rem // 86400)
        bar_ratio = 0.0 if rem <= 0 else min(1.0, (rem / 86400.0) / 30.0)
        return "%dd" % days, days_text_color(rem), bar_ratio, days_bar_color(rem)

    def _peek_states(self):
        activity = self._probe_activity()
        states = {}
        for name in ACTIVITY_NAMES:
            st = activity.get(name, "offline")
            if st is True or st not in ACTIVITY_STATES:
                st = "working" if st is True else "offline"
            states[name] = st
        return states

    def _peek_data(self, now):
        ring_groups, _other, _bars = self._split_items()
        states = self._peek_states()
        rings = {}
        for key in RING_ORDER:
            ratio = self._tool_outer_ratio(key, ring_groups, now)
            rings[key] = (ratio, states.get(key) == "working")
        _peak, dsh_badge, dsh_col, _tip = deepseek_peak_state(now)
        token_txt, token_col, token_ratio, token_bar_col = self._peek_token_summary(now)
        day_txt, day_col, day_ratio, day_bar_col = self._peek_shortest_subscription(now)
        deadlines = self._peek_deadline_summaries(now)
        return {"states": states, "rings": rings,
                "dsh_badge": dsh_badge, "dsh_col": dsh_col,
                "token_txt": token_txt, "token_col": token_col,
                "token_ratio": token_ratio, "token_bar_col": token_bar_col,
                "day_txt": day_txt, "day_col": day_col,
                "day_ratio": day_ratio, "day_bar_col": day_bar_col,
                "deadlines": deadlines}

    def _peek_signature(self, data):
        def r(v):
            return round(float(v), 3) if isinstance(v, (int, float)) else None
        states = data["states"]
        rings = data["rings"]
        deadlines_sig = tuple(
            (d["text"], d["text_col"], r(d["bar_ratio"]), d["bar_col"], d["dot"])
            for d in data.get("deadlines") or [])
        return (self.dock_edge,
                tuple((name, states.get(name, "offline")) for name in ACTIVITY_NAMES),
                tuple((key, r(rings.get(key, (None, False))[0]),
                       bool(rings.get(key, (None, False))[1])) for key in RING_ORDER),
                data["dsh_badge"], data["dsh_col"],
                data["token_txt"], data["token_col"], r(data["token_ratio"]),
                deadlines_sig)

    def _peek_frame_photo(self, edge, w, h):
        if not HAS_PIL:
            return None
        cache = self._peek_frame_photos
        key = (edge, int(w), int(h))
        photo = cache.get(key)
        if photo is not None:
            return photo
        img = draw_peek_frame_pil(w, h, edge, material=self.material_mode,
                                  glass_opacity=self.glass_opacity)
        return self._pil_photo(img, cache, key, 8)

    def _mini_ring_photo(self, ratio, size, working=False):
        if not HAS_PIL:
            return None

        def rkey(v):
            return round(float(v), 3) if isinstance(v, (int, float)) else None

        key = (rkey(ratio),
               status_color(ratio) if isinstance(ratio, (int, float)) else None,
               int(size), bool(working))
        cache = self._mini_ring_photos
        photo = cache.get(key)
        if photo is not None:
            return photo
        img = draw_mini_ring_pil(ratio, int(size), working=working)
        return self._pil_photo(img, cache, key, 48)

    def _draw_probe(self, force=False):
        """绘制 10px 半隐藏探头边：深色极窄底边 + 对应活跃工具的微弱绿光辉晕（已缓存，仅状态变化重绘）。"""
        if not self._is_docked() or self.dock_stage != "probe":
            return
        states = self._peek_states()
        edge = self.dock_edge
        pw, ph = self._probe_size()
        sig = (edge, pw, ph, tuple(states.get(n, "offline") for n in ACTIVITY_NAMES))
        if not force and sig == self._probe_sig:
            return
        self._probe_sig = sig
        c = self.peek_canvas
        try:
            c.delete("all")
        except tk.TclError:
            return
        try:
            c.configure(bg=PEEK_BG, width=pw, height=ph)
        except tk.TclError:
            return
        frame = self._peek_frame_photo(edge, pw, ph)
        if frame is not None:
            c.create_image(0, 0, image=frame, anchor="nw")
        else:
            self._draw_peek_frame_fallback(c, edge, pw, ph)
        # 露出的 10px 探头沿边保留微弱绿光辉晕：对应工作态工具位置绘制柔和 LED 光晕 + 2px 亮绿芯线
        if edge == "top":
            c.create_line(10, ph - 1, pw - 10, ph - 1, fill="#1d3832")
            items = self._peek_top_layout()["capsules"]
            for cap in items:
                if states.get(cap["name"]) != "working":
                    continue
                cx, cy = cap["x"] + cap["w"] / 2.0, ph / 2.0
                glow = self._led_photo("#34f57e", 24)
                if glow is not None:
                    c.create_image(cx, cy, image=glow, anchor="center")
                else:
                    c.create_oval(cx - 7, cy - 7, cx + 7, cy + 7, fill="#173a28", outline="")
                c.create_line(cx - 7, cy, cx + 7, cy, fill="#34f57e", width=2,
                              capstyle="round")
        else:
            lx = (pw - 2) if edge == "left" else 1
            c.create_line(lx, 10, lx, ph - 10, fill="#1d3832")
            items = self._peek_side_layout()["ring_cards"] + self._peek_side_layout()["small_capsules"]
            for item in items:
                if states.get(item["name"]) != "working":
                    continue
                cx, cy = pw / 2.0, item["y"] + item["h"] / 2.0
                glow = self._led_photo("#34f57e", 24)
                if glow is not None:
                    c.create_image(cx, cy, image=glow, anchor="center")
                else:
                    c.create_oval(cx - 7, cy - 7, cx + 7, cy + 7, fill="#173a28", outline="")
                c.create_line(cx, cy - 7, cx, cy + 7, fill="#34f57e", width=2,
                              capstyle="round")

    def _draw_peek(self, force=False):
        """绘制吸附预览条 / 10px 探头：仅在状态 / 数值变化（或 force）时重绘，其余帧直接复用缓存。"""
        if not self._is_peek():
            return
        if self.dock_stage == "probe":
            self._draw_probe(force=force)
            return
        c = self.peek_canvas
        now = datetime.now()
        data = self._peek_data(now)
        sig = self._peek_signature(data)
        if not force and sig == self._peek_sig:
            return
        self._peek_sig = sig
        try:
            c.delete("all")
        except tk.TclError:
            return
        edge = self.dock_edge
        pw, ph = self._peek_size()
        try:
            c.configure(bg=PEEK_BG, width=pw, height=ph)
        except tk.TclError:
            return
        frame = self._peek_frame_photo(edge, pw, ph)
        if frame is not None:
            c.create_image(0, 0, image=frame, anchor="nw")
        else:
            self._draw_peek_frame_fallback(c, edge, pw, ph)
        if edge == "top":
            self._draw_peek_top(c, data, pw, ph)
        else:
            self._draw_peek_side(c, data, pw, ph)

    def _draw_peek_frame_fallback(self, c, edge, w, h):
        pts = _peek_shape_points(w, h, edge, PEEK_RADIUS, steps=10)
        flat = [v for p in pts for v in p]
        c.create_polygon(flat, fill=PEEK_BG, outline=PEEK_BORDER, width=1)

    def _draw_mini_ring_fallback(self, c, cx, cy, size, ratio):
        r = max(4.0, size / 2.0 - 0.8)
        width = max(2, int(round(size * 0.115)))
        valid = isinstance(ratio, (int, float))
        track_col = RING_TRACK if valid else MINI_RING_EMPTY_TRACK
        c.create_oval(cx - r, cy - r, cx + r, cy + r, outline=track_col, width=width)
        if valid:
            rr = max(0.0, min(1.0, float(ratio)))
            if rr > 0.001:
                c.create_arc(cx - r, cy - r, cx + r, cy + r, start=90,
                             extent=-359.9 * rr, style="arc",
                             outline=status_color(rr), width=width)

    def _draw_peek_led(self, c, cx, cy, state, glow_size=24, radius=3.0):
        if state == "working":
            glow = self._led_photo("#34f57e", glow_size)
            if glow is not None:
                c.create_image(cx, cy, image=glow, anchor="center")
            else:
                c.create_oval(cx - radius - 2, cy - radius - 2, cx + radius + 2,
                              cy + radius + 2, fill="#173a28", outline="")
            c.create_oval(cx - radius, cy - radius, cx + radius, cy + radius,
                          fill="#34f57e", outline="")
        elif state == "idle":
            c.create_oval(cx - radius, cy - radius, cx + radius, cy + radius,
                          fill="", outline="#a3b3c6", width=1.4)
        else:
            c.create_oval(cx - radius * 0.93, cy - radius * 0.93,
                          cx + radius * 0.93, cy + radius * 0.93,
                          fill="#3d4652", outline="")

    def _draw_peek_microbar_fallback(self, c, x, y, width, height, ratio, color):
        round_rect(c, x, y, x + width, y + height, height / 2.0,
                   fill=BAR_TRACK, outline="")
        if ratio and ratio > 0.001:
            fw = max(height, width * max(0.0, min(1.0, float(ratio))))
            round_rect(c, x, y, x + fw, y + height, height / 2.0,
                       fill=color, outline="")

    def _draw_peek_capsule_bg(self, c, x, y, w, h, state):
        """三态胶囊底框：与主界面第一行状态栏完全同源（8px 圆角、三态配色与 working 柔光底）。"""
        if state == "working":
            cap_bg = "#152e21"
            photo = self._capsule_photo(w, h)
            if photo is not None:
                c.create_image(x, y, image=photo, anchor="nw")
            else:
                round_rect(c, x, y, x + w, y + h, ACTIVITY_RADIUS,
                           fill="#152e21", outline="#34f57e", width=1)
                for inset, mix in ((1.4, 0.28), (2.8, 0.12)):
                    round_rect(c, x + inset, y + inset, x + w - inset, y + h - inset,
                               max(2, ACTIVITY_RADIUS - inset), fill="",
                               outline=lerp_color("#152e21", "#34f57e", mix), width=1)
        elif state == "idle":
            if self._glass_mode():
                cap_bg, cap_outline = GLASS_CARD_BG, GLASS_CARD_BORDER
            else:
                cap_bg, cap_outline = "#1f2937", "#4a5568"
            round_rect(c, x, y, x + w, y + h, ACTIVITY_RADIUS,
                       fill=cap_bg, outline=cap_outline, width=1)
        else:
            if self._glass_mode():
                cap_bg, cap_outline = GLASS_CARD_OFFLINE_BG, "#141b24"
            else:
                cap_bg, cap_outline = "#1a1f27", "#252c36"
            round_rect(c, x, y, x + w, y + h, ACTIVITY_RADIUS,
                       fill=cap_bg, outline=cap_outline, width=1)
        if self._glass_mode():
            self._glass_highlight_line(c, x, y, x + w, cap_bg, inset=6.0)

    def _draw_peek_top(self, c, data, w, h):
        """顶部横向灵动岛（高 36、宽随内容自适应）：6 个三态胶囊 + 右侧 Token 与全部 deadline 订阅尾段。"""
        L = self._peek_top_layout()
        states = data["states"]
        rings = data["rings"]
        name_b = self._font(FS_SM, bold=True)
        name_r = self._font(FS_SM)
        for cap in L["capsules"]:
            name = cap["name"]
            state = states.get(name, "offline")
            x, y, cw, ch = cap["x"], cap["y"], cap["w"], cap["h"]
            cyc = y + ch / 2.0
            self._draw_peek_capsule_bg(c, x, y, cw, ch, state)
            fg, spec = self._peek_state_style(state)
            if cap["kind"] == "ring":
                ratio, working = rings.get(name, (None, False))
                rcx = x + PEEK_TOP_RING_CENTER_DX
                photo = self._mini_ring_photo(ratio, PEEK_TOP_RING_SIZE, working)
                if photo is not None:
                    c.create_image(rcx, cyc, image=photo, anchor="center")
                else:
                    self._draw_mini_ring_fallback(c, rcx, cyc, PEEK_TOP_RING_SIZE, ratio)
                c.create_text(x + PEEK_TOP_RING_TEXT_DX, cyc, text=name, anchor="w",
                              fill=fg, font=spec)
            else:
                self._draw_peek_led(c, x + ACTIVITY_DOT_X, cyc, state,
                                    glow_size=24, radius=3.0)
                name_w = max(self._text_width(name, name_b), self._text_width(name, name_r))
                c.create_text(x + ACTIVITY_TEXT_X, cyc, text=name, anchor="w",
                              fill=fg, font=spec)
                if name == "DSH":
                    c.create_text(x + ACTIVITY_TEXT_X + name_w + 4, cyc,
                                  text=data["dsh_badge"], anchor="w",
                                  fill=data["dsh_col"], font=self._font(FS_SM))
        # 尾段左侧极细暗灰竖线
        sep_x = L["sep_x"]
        c.create_line(sep_x, 7, sep_x, h - 7, fill=PEEK_DIVIDER)
        # 尾段：Token Plan 剩余比例 + 2px 亮青蓝微光底线
        tx = L["token_x"]
        text_cy = 15.0
        tok_label_spec = self._font(FS_SM)
        tok_val_spec = self._font(FS_SM, bold=True, mono=True)
        c.create_text(tx, text_cy, text="Token", anchor="w", fill=TEXT_SUB, font=tok_label_spec)
        c.create_text(tx + L["tok_label_w"] + L.get("tok_val_gap", PEEK_TOP_TOKEN_GAP),
                      text_cy, text=data["token_txt"], anchor="w",
                      fill=data["token_col"], font=tok_val_spec)
        token_ratio = data["token_ratio"]
        token_rows = [0.0 if token_ratio is None else max(0.0, min(1.0, float(token_ratio)))]
        bar_w = max(8, int(round(L["token_w"])))
        bar_top = 24
        photo = self._bar_photo(bar_w, token_rows, PEEK_SIDE_TOKEN_BAR_H, 0, SAFE_BAR)
        if photo is not None:
            _blur, _op, pad = _bar_glow_params(1)
            c.create_image(tx, bar_top - pad, image=photo, anchor="nw")
        else:
            self._draw_peek_microbar_fallback(c, tx, bar_top, bar_w, PEEK_SIDE_TOKEN_BAR_H,
                                              token_rows[0], SAFE_BAR)
        # 分隔线 + 全部 deadline 订阅并排（彩色圆点 + 剩余天数 + 2px 微光短条）
        divider_x = L.get("divider_x")
        if divider_x is not None:
            c.create_line(divider_x, 8, divider_x, 22, fill=PEEK_DIVIDER)
        day_spec = self._font(FS_SM, bold=True, mono=True)
        deadlines = data.get("deadlines") or []
        slots = L.get("entries") or []
        for entry, slot in zip(deadlines, slots):
            ex, ew = slot["x"], slot["w"]
            r = PEEK_TOP_SUB_DOT_R
            dot_cx = ex + r
            c.create_oval(dot_cx - r, text_cy - r, dot_cx + r, text_cy + r,
                          fill=entry["dot"], outline="")
            c.create_text(ex + PEEK_TOP_SUB_TEXT_DX, text_cy, text=entry["text"], anchor="w",
                          fill=entry["text_col"], font=day_spec)
            rows = [entry["bar_ratio"]]
            photo = self._bar_photo(int(round(ew)), rows, PEEK_SIDE_TOKEN_BAR_H, 0, entry["bar_col"])
            if photo is not None:
                _blur, _op, pad = _bar_glow_params(1)
                c.create_image(ex, bar_top - pad, image=photo, anchor="nw")
            else:
                self._draw_peek_microbar_fallback(c, ex, bar_top, ew,
                                                  PEEK_SIDE_TOKEN_BAR_H, rows[0], entry["bar_col"])

    def _draw_peek_side(self, c, data, w, h):
        """左 / 右侧纵向 HUD（宽 62、高随条目数自适应）：上段 3 环卡 | 中段 3 小胶囊 | 下段 Token 比例 / 微光条 / 全部 deadline 订阅竖排。"""
        L = self._peek_side_layout()
        states = data["states"]
        rings = data["rings"]
        # 上段：3 个有环工具竖排（迷你发光环居中 + 极小号短名）
        for card in L["ring_cards"]:
            name = card["name"]
            state = states.get(name, "offline")
            x, y, cw, ch = card["x"], card["y"], card["w"], card["h"]
            self._draw_peek_capsule_bg(c, x, y, cw, ch, state)
            ratio, working = rings.get(name, (None, False))
            rcx = x + cw / 2.0
            rcy = y + 18
            photo = self._mini_ring_photo(ratio, PEEK_SIDE_RING_SIZE, working)
            if photo is not None:
                c.create_image(rcx, rcy, image=photo, anchor="center")
            else:
                self._draw_mini_ring_fallback(c, rcx, rcy, PEEK_SIDE_RING_SIZE, ratio)
            fg, spec = self._peek_state_style(state, FS_XS)
            c.create_text(rcx, y + 37, text=PEEK_SHORT_NAMES.get(name, name),
                          anchor="center", fill=fg, font=spec)
        c.create_line(12, L["divider1_y"], w - 12, L["divider1_y"], fill=PEEK_DIVIDER)
        # 中段：另外 3 个工具竖排（三态 LED 小圆点 + 短名）
        for cap in L["small_capsules"]:
            name = cap["name"]
            state = states.get(name, "offline")
            x, y, cw, ch = cap["x"], cap["y"], cap["w"], cap["h"]
            cyc = y + ch / 2.0
            self._draw_peek_capsule_bg(c, x, y, cw, ch, state)
            self._draw_peek_led(c, x + 9.5, cyc, state, glow_size=24, radius=2.4)
            fg, spec = self._peek_state_style(state)
            c.create_text(x + 14, cyc, text=PEEK_SHORT_NAMES.get(name, name),
                          anchor="w", fill=fg, font=spec)
        c.create_line(12, L["divider2_y"], w - 12, L["divider2_y"], fill=PEEK_DIVIDER)
        # 下段：Token Plan 百分比 + 36×2px 亮青蓝微光条
        cx = L["cx"]
        c.create_text(cx, L["token_cy"], text=data["token_txt"], anchor="center",
                      fill=data["token_col"], font=self._font(FS_SM, bold=True, mono=True))
        token_ratio = data["token_ratio"]
        token_rows = [0.0 if token_ratio is None else max(0.0, min(1.0, float(token_ratio)))]
        bar_w = PEEK_SIDE_TOKEN_BAR_W
        bar_h = PEEK_SIDE_TOKEN_BAR_H
        bx = (w - bar_w) / 2.0
        photo = self._bar_photo(bar_w, token_rows, bar_h, 0, SAFE_BAR)
        if photo is not None:
            _blur, _op, pad = _bar_glow_params(1)
            c.create_image(bx, L["bar_top"] - pad, image=photo, anchor="nw")
        else:
            self._draw_peek_microbar_fallback(c, bx, L["bar_top"], bar_w, bar_h,
                                              token_rows[0], SAFE_BAR)
        # 每条 deadline 订阅竖向紧凑排列：品牌色小圆点 + 预警色剩余天数
        deadlines = data.get("deadlines") or []
        ys = L.get("entry_ys") or []
        day_spec = self._font(FS_SM, bold=True, mono=True)
        r = PEEK_TOP_SUB_DOT_R
        for entry, cy in zip(deadlines, ys):
            text = entry["text"]
            tw = self._text_width(text, day_spec)
            group_w = 2 * r + PEEK_SUB_TEXT_GAP + tw
            gx = (w - group_w) / 2.0
            c.create_oval(gx, cy - r, gx + 2 * r, cy + r, fill=entry["dot"], outline="")
            c.create_text(gx + 2 * r + PEEK_SUB_TEXT_GAP, cy, text=text, anchor="w",
                          fill=entry["text_col"], font=day_spec)

    def redraw(self):
        if self._is_peek():
            self._draw_peek()
            return
        if self.collapsed:
            return
        c = self.canvas
        c.delete("all")
        self._update_glass_surfaces()
        if self._glass_mode():
            if self._glass_body_photo is not None:
                c.create_image(0, 0, image=self._glass_body_photo, anchor="nw")
            else:
                self._draw_glass_body_fallback(c, self.win_w,
                                               max(120, int(self.win_h) - HEADER_H - 1))
        now = datetime.now()
        self._hit_regions = []
        self._badge = None
        self._dsh_rect = None
        activity = self._probe_activity()

        # ① 第一层：顶部实时活跃状态栏
        y = self._draw_activity_bar(c, activity, GAP, now)

        # ② 第二层：三大主力双同心环横排区（Codex / Antigravity / ZCode）
        ring_groups, other_cards, bar_rows = self._split_items()
        has_rings = any(ring_groups.values())
        if not self.items:
            c.create_text(self.win_w / 2, y + 70, text="暂无条目\n右键点击此处添加",
                          fill=TEXT_DIM, font=self._font(FS_MD), justify="center")
            y += 160

        # 响应式纵向分配：按窗口可用高度放大同心环、舒展底部条形区，避免底部大片留白
        view_h = max(120, int(self.win_h) - HEADER_H - 1)
        other_total = 0.0
        for indices in other_cards:
            h = (CARD_H if len(indices) == 1
                 else GROUP_HEAD_H + len(indices) * SUB_ROW_H + GROUP_PAD)
            other_total += h + GAP
        bars_base = self._bars_base_height(bar_rows, now) if bar_rows else 0.0
        base_total = (y + ((RING_CARD_H + GAP) if has_rings else 0.0)
                      + other_total + bars_base + 6)
        extra = max(0.0, view_h - base_total)
        ring_card_h = RING_CARD_H
        if has_rings:
            col_w = self._ring_col_width()
            # 环卡最大高度：宽度受限后仍预留一定呼吸空间，避免多余高度全压到底部条形区
            max_ring_h = max(RING_CARD_H, int(col_w - 20 + 62 + 100))
            ring_card_h = min(max_ring_h, int(round(RING_CARD_H + extra * 0.65)))
            y = self._draw_ring_row(c, ring_groups, now, y, ring_card_h) + GAP
        used_by_rings = (ring_card_h - RING_CARD_H) if has_rings else 0.0
        bar_style = self._bar_layout_style(max(0.0, extra - used_by_rings), len(bar_rows))

        # ③ 其余 AI 额度横向卡片（如有自建条目；默认数据为空）
        for indices in other_cards:
            if len(indices) == 1:
                h = CARD_H
                self._draw_card(c, indices[0], self.items[indices[0]], now, y)
            else:
                h = GROUP_HEAD_H + len(indices) * SUB_ROW_H + GROUP_PAD
                self._draw_group_card(c, indices, now, y, h)
            self._hit_regions.append((PAD_X, y, self.win_w - PAD_X, y + h, indices[0]))
            y += h + GAP

        # ④ 底部统一条形区：Token Plan 在最上方，紧接订阅到期条目
        if bar_rows:
            y = self._draw_bars(c, bar_rows, now, y, bar_style)

        # 悬停提示：ZCode 错峰徽标（完整文案）/ DSH 峰谷角标（完整说明与下一切换时刻）
        if self._cursor:
            cx, cy = self._cursor
            for rect, align_left in ((self._badge, False), (self._dsh_rect, True)):
                if not rect:
                    continue
                bx1, by1, bx2, by2, _full = rect
                if bx1 <= cx <= bx2 and by1 <= cy <= by2:
                    self._draw_tip_box(c, rect, x=(bx1 - 8) if align_left else None)
                    break

        content_h = max(int(round(y + 6)), int(view_h), 120)
        c.configure(scrollregion=(0, 0, self.win_w, content_h))
        try:
            if content_h <= view_h + 1:
                c.yview_moveto(0)
        except tk.TclError:
            pass

    def _ring_col_width(self):
        """三列同心环卡片单列宽度（随窗口宽度等分）。"""
        total_w = self.win_w - 2 * PAD_X
        return (total_w - 2 * RING_COL_GAP) / 3.0

    def _draw_ring_row(self, c, ring_groups, now, y, card_h=RING_CARD_H):
        """第二层：Codex / Antigravity / ZCode 三列等宽双同心环卡片（尺寸随窗口宽高自适应）。"""
        col_w = self._ring_col_width()
        for col, key in enumerate(RING_ORDER):
            indices = ring_groups.get(key)
            if not indices:
                continue
            x1 = PAD_X + col * (col_w + RING_COL_GAP)
            self._draw_ring_card(c, key, indices, now, x1, y, col_w, card_h)
            self._hit_regions.append((x1, y, x1 + col_w, y + card_h, indices[0]))
        return y + card_h

    def _draw_ring_card(self, c, key, indices, now, x1, y, width, height):
        """单列双同心环卡片：外环 5h、内环 周/月；圆环随卡片可用宽高缩放并保持正圆。"""
        x2 = x1 + width
        hovered = self.hover_index in indices
        working = self._card_working(indices)
        if working:
            bg, outline = ("#0d1a15" if self._glass_mode() else "#1b2521"), GREEN
            round_rect(c, x1, y, x2, y + height, 12, fill=bg, outline=outline, width=1)
            # 亮绿外框内侧叠 3 层快速衰减的绿色溢光边（模拟边框向卡内散出的柔和光）
            for inset, mix, stroke in ((1.3, 0.40, 2), (2.8, 0.20, 2), (4.4, 0.09, 1)):
                round_rect(c, x1 + inset, y + inset, x2 - inset, y + height - inset,
                           max(4, 12 - inset), fill="",
                           outline=lerp_color(bg, GREEN, mix), width=stroke)
        else:
            if self._glass_mode():
                bg = GLASS_CARD_HOVER if hovered else GLASS_CARD_BG
                outline = GLASS_CARD_BORDER_HOVER if hovered else GLASS_CARD_BORDER
            else:
                bg, outline = (CARD_HOVER if hovered else CARD_BG), CARD_BORDER
            round_rect(c, x1, y, x2, y + height, 12, fill=bg, outline=outline, width=1)
        if self._glass_mode():
            # 液态玻璃悬浮卡片：顶部 1px 极淡冷白高光顶线
            self._glass_highlight_line(c, x1, y, x2, bg, inset=14.0)

        short, long_ = self._ring_items(indices)
        short_slot = self._ring_slot(short, now) if short is not None else None
        long_slot = self._ring_slot(long_, now) if long_ is not None else None
        outer_ratio = short_slot["ratio"] if short_slot else None
        inner_ratio = long_slot["ratio"] if long_slot else None
        outer_col = status_color(outer_ratio) if outer_ratio is not None else TEXT_DIM
        inner_col = status_color(inner_ratio) if inner_ratio is not None else TEXT_DIM
        outer_txt = status_text_color(outer_ratio) if outer_ratio is not None else TEXT_DIM
        inner_txt = status_text_color(inner_ratio) if inner_ratio is not None else TEXT_DIM

        # 响应式布局：两行倒计时贴底，圆环占据中间区域；直径取卡片可用宽高的较小值
        line2_y = y + height - 13
        line1_y = line2_y - 14
        ring_top = y + 24
        ring_bottom = line1_y - 11
        avail_h = max(48.0, ring_bottom - ring_top)
        avail_w = max(48.0, width - 20.0)
        img_size = int(min(avail_w, avail_h))
        cx = x1 + width / 2.0
        cy = (ring_top + ring_bottom) / 2.0
        scale = img_size / float(RING_IMG_SIZE)
        photo = self._ring_photo(outer_ratio, inner_ratio, img_size, working=working)
        if photo is not None:
            # Pillow 4× 超采样平滑同心环（按数值与尺寸缓存，倒计时每秒刷新时直接复用）
            c.create_image(cx, cy, image=photo, anchor="center")
        else:
            # 未安装 Pillow：降级为原生 create_arc（沿用同一套纤细环几何与缩放上下限，100% 用 -359.9° 避免消失）
            o_r, o_w, i_r, i_w, _ring_gap = ring_geometry(img_size)

            def ring(radius, stroke, ratio, col):
                r = radius
                w = max(2, int(round(stroke)))
                c.create_oval(cx - r, cy - r, cx + r, cy + r,
                              outline=RING_TRACK, width=w)
                if isinstance(ratio, (int, float)):
                    ratio = max(0.0, min(1.0, float(ratio)))
                    if ratio > 0.001:
                        c.create_arc(cx - r, cy - r, cx + r, cy + r,
                                     start=90, extent=-359.9 * ratio,
                                     style="arc", outline=col, width=w)

            ring(o_r, o_w, outer_ratio, outer_col)
            ring(i_r, i_w, inner_ratio, inner_col)

        # 圆心：上 = 外环 5h 主百分比（大号 Bold 高亮）；下 = 内环 周/月 百分比（中号 Regular，亮度低约 12%）
        outer_pt = max(FS_LG, min(16.0, FS_LG * scale))
        inner_pt = max(FS_MD, min(13.0, FS_MD * scale))
        pct_offset = max(9.5, min(14.0, 9.5 * scale))
        inner_txt_dim = dim_brightness(inner_txt, 0.88)
        c.create_text(cx, cy - pct_offset, text=self._pct_text(outer_ratio),
                      fill=outer_txt,
                      font=self._font(outer_pt, bold=True, mono=True))
        c.create_text(cx, cy + pct_offset, text=self._pct_text(inner_ratio),
                      fill=inner_txt_dim,
                      font=self._font(inner_pt, mono=True))

        # 顶部：品牌色圆点 + 工具名（大号 Bold）；ZCode 右上角紧凑错峰徽标（小号 Regular）
        first = self.items[indices[0]]
        dot = first.get("color") or PALETTE[indices[0] % len(PALETTE)]
        c.create_oval(x1 + 9, y + 12, x1 + 15, y + 18, fill=dot, outline="")
        c.create_text(x1 + 20, y + 15, text=key, anchor="w", fill=TEXT_MAIN,
                      font=self._font(FS_LG, bold=True))
        if key == "ZCode":
            peak, full, bcol = glm_peak_state(now)
            badge = "高峰" if peak else "5折"
            bfnt = self._font(FS_SM)
            bw = self._text_width(badge, bfnt) + 10
            bx1, bx2 = x2 - 7 - bw, x2 - 7
            by1, by2 = y + 7, y + 23
            round_rect(c, bx1, by1, bx2, by2, 7,
                       fill=("#2a1a1a" if peak else "#17261d"),
                       outline=("#9c4040" if peak else BADGE_GREEN_BORDER), width=1)
            c.create_text((bx1 + bx2) / 2.0, (by1 + by2) / 2.0, text=badge,
                          fill=bcol, font=bfnt)
            self._badge = (bx1, by1, bx2, by2, full)

        # 下方两行紧凑倒计时（贴底，文字色提亮）
        self._draw_ring_line(c, x1 + 9, x2 - 9, line1_y, "5h",
                             self._outer_text(short_slot), outer_txt)
        ilabel = "月" if (long_ is not None and self._ring_is_monthly(long_)) else "周"
        self._draw_ring_line(c, x1 + 9, x2 - 9, line2_y, ilabel,
                             self._inner_text(long_slot), inner_txt)

    def _draw_tip_box(self, c, rect, x=None):
        """圆角悬停提示框：ZCode 错峰徽标 / DSH 峰谷角标共用。"""
        _bx1, _by1, _bx2, by2, text = rect
        fnt = self._font(FS_SM)
        box_w = self._text_width(text, fnt) + 18
        box_h = 24
        if x is None:
            x = max(PAD_X + 4, self.win_w - PAD_X - 4 - box_w)
        else:
            x = max(PAD_X + 4, min(x, self.win_w - PAD_X - 4 - box_w))
        y = by2 + 6
        round_rect(c, x, y, x + box_w, y + box_h, 6,
                   fill="#1b2330", outline="#3f4c5c", width=1)
        c.create_text(x + box_w / 2.0, y + box_h / 2.0, text=text,
                      fill=TEXT_MAIN, font=fnt)

    def _bars_base_height(self, indices, now):
        """底部条形区在默认内边距 / 行距下的总高度（用于响应式高度分配）。"""
        if not indices:
            return 0.0
        total = 14.0
        for idx in indices:
            info = self._bar_info(self.items[idx], now)
            rows = bar_rows_for(info.get("remaining"))
            bar_h, bar_gap = bar_row_metrics(len(rows))
            bar_total = len(rows) * bar_h + (len(rows) - 1) * bar_gap
            total += BAR_BARS_TOP + bar_total + BAR_BOTTOM_PAD + BAR_ROW_GAP
        return total - BAR_ROW_GAP

    def _bar_layout_style(self, extra_h, count):
        """把多余纵向空间均匀分配到行内边距与行间距，保持底部条形区视觉均衡。"""
        if count <= 0:
            return {"gap": BAR_ROW_GAP, "row_extra": 0.0}
        extra = max(0.0, float(extra_h))
        gap_extra = min(4.0, extra / float(count) * 0.15)
        gaps_total = gap_extra * max(0, count - 1)
        row_extra = max(0.0, extra - gaps_total) / float(count)
        return {"gap": BAR_ROW_GAP + gap_extra, "row_extra": row_extra}

    def _bar_info(self, item, now):
        """底部统一条形行的数据：剩余秒数 / 目标时刻 / 品牌色 / Token Plan 剩余文案等。"""
        brand = item.get("color") or PALETTE[0]
        if item.get("type") == "deadline":
            st = item_status(item, now)
            if st is None:
                return {"ok": False, "remaining": None, "when": None, "kind": "deadline",
                        "quota": "", "quota_col": TEXT_DIM, "stale": False,
                        "extra": "", "col": brand, "error": "待设置"}
            return {"ok": True, "remaining": st["remaining"], "when": st["next"],
                    "kind": "deadline", "quota": "", "quota_col": TEXT_DIM,
                    "stale": False, "extra": "", "col": brand, "error": ""}
        if item.get("type") == "live":
            src = item.get("source") or "bigmodel"
            ok, ratio, rtext, extra, detail, _col = self._live_parts(item, now)
            entry = (self.live_data.get(src) or {}).get(item.get("match"))
            when = parse_reset(entry.get("next_reset")) if entry else None
            rem = (when - now).total_seconds() if when is not None else None
            stale = bool(self.live_stale.get(src))
            if ok is None:
                return {"ok": None, "remaining": None, "when": None, "kind": "live",
                        "quota": "读取中", "quota_col": TEXT_DIM, "stale": False,
                        "extra": "", "col": brand, "error": ""}
            if not ok:
                return {"ok": False, "remaining": None, "when": None, "kind": "live",
                        "quota": "获取失败", "quota_col": RED_TEXT, "stale": False,
                        "extra": "", "col": brand, "error": ""}
            quota_txt = detail or (rtext if when is None else "")
            return {"ok": True, "remaining": rem, "when": when, "kind": "live",
                    "quota": quota_txt, "quota_col": status_text_color(ratio),
                    "stale": stale, "extra": extra or (rtext if when is None else ""),
                    "col": brand, "error": ""}
        # cycle 兜底
        st = item_status(item, now)
        if st is None:
            return {"ok": False, "remaining": None, "when": None, "kind": "cycle",
                    "quota": "", "quota_col": TEXT_DIM, "stale": False,
                    "extra": "", "col": brand, "error": "待设置"}
        return {"ok": True, "remaining": st["remaining"], "when": st["next"],
                "kind": "cycle", "quota": "", "quota_col": TEXT_DIM,
                "stale": False, "extra": "", "col": brand, "error": ""}

    def _bar_days_text(self, info):
        """右侧统一格式：剩余天数 + 目标日期，如 `27天 · 01-17 重置`、`71天 · 2027-03-01`。"""
        when = info.get("when")
        kind = info.get("kind")
        if when is not None:
            if kind == "deadline":
                target = when.strftime("%Y-%m-%d")
            else:
                target = when.strftime("%m-%d") + " 重置"
        else:
            target = (info.get("extra") or "").strip() or "—"
        rem = info.get("remaining")
        if rem is None:
            return target
        if rem <= 0:
            return ("已到期 · %s" % target) if kind == "deadline" else ("已过期 · %s" % target)
        return "%d天 · %s" % (int(rem // 86400), target)

    def _draw_bars(self, c, indices, now, y, style=None):
        """底部统一条形区：Token Plan 在上、订阅到期在后；统一单行文字 + 1~3 行等比例时间条。

        · 左侧：品牌色圆点 + 名称（与环卡标题一致的大号 11pt Bold 纯白文字，与彩点垂直居中）；
          仅 Token Plan 在名称后附剩余额度（中号 9.5pt，按额度健康度着色，过期时附黄色「待更新」）
        · 右侧：剩余天数 + 目标日期（中号等宽 Bold，右对齐），与进度条统一按绝对剩余天数着色；
          「重置」为小号 8.5pt Regular 浅灰字
        · 进度条：1 行 = 30 天，最多 3 行；1 行高 7px，2 行 5px，3 行 3px（行距 2px）
        · 高度富余时由 style 增加行内边距与行间距，保持整体均衡、底部不留白
        """
        style = style or {}
        row_gap = float(style.get("gap", BAR_ROW_GAP))
        row_extra = float(style.get("row_extra", 0.0))
        shift = row_extra / 2.0
        # 条目名称与上方圆环卡片标题完全一致：大号 11pt Bold，纯白文字（与环卡标题同色 TEXT_MAIN）
        name_spec = self._font(FS_LG, bold=True)
        quota_spec = self._font(FS_MD)
        aux_spec = self._font(FS_SM)
        days_spec = self._font(FS_MD, bold=True, mono=True)
        y += 6
        c.create_line(PAD_X, y, self.win_w - PAD_X, y, fill=BORDER)
        y += 8
        for idx in indices:
            item = self.items[idx]
            info = self._bar_info(item, now)
            rows = bar_rows_for(info.get("remaining"))
            bar_h, bar_gap = bar_row_metrics(len(rows))
            bar_total = len(rows) * bar_h + (len(rows) - 1) * bar_gap
            row_h = BAR_BARS_TOP + bar_total + BAR_BOTTOM_PAD + row_extra
            hovered = self.hover_index == idx
            if self._glass_mode():
                row_bg = GLASS_CARD_HOVER if hovered else GLASS_CARD_BG
            else:
                row_bg = CARD_HOVER if hovered else "#191d24"
            round_rect(c, PAD_X, y, self.win_w - PAD_X, y + row_h, 8,
                       fill=row_bg, outline="")
            if self._glass_mode():
                # 底部进度条玻璃悬浮卡片：顶部 1px 极淡冷白高光顶线
                self._glass_highlight_line(c, PAD_X, y, self.win_w - PAD_X,
                                           row_bg, inset=8.0)
            cy = y + BAR_TEXT_CY + shift
            x_left = PAD_X + 12
            x_right = self.win_w - PAD_X - 12
            dot = info.get("col") or PALETTE[idx % len(PALETTE)]
            c.create_oval(x_left, cy - 3, x_left + 6, cy + 3, fill=dot, outline="")
            name = item.get("name") or "未命名"
            if len(name) > 14:
                name = name[:13] + "…"
            c.create_text(x_left + 12, cy, text=name, anchor="w",
                          fill=TEXT_MAIN, font=name_spec)  # 大号 Bold 纯白，与左侧彩点同心垂直居中
            # Token Plan 名称后的剩余额度标注（按额度比例着色；过期时附「待更新」）
            quota_txt = info.get("quota") or ""
            if quota_txt:
                nx = x_left + 12 + self._text_width(name, name_spec) + 8
                c.create_text(nx, cy, text=quota_txt, anchor="w",
                              fill=info.get("quota_col") or TEXT_DIM, font=quota_spec)
                if info.get("stale"):
                    qx = nx + self._text_width(quota_txt, quota_spec) + 5
                    c.create_text(qx, cy, text="待更新", anchor="w",
                                  fill=YELLOW_TEXT, font=aux_spec)
            # 右侧剩余天数 + 目标日期（中号）；Token Plan 的“重置”拆出为小号 Regular 浅灰字并与左侧数字基线对齐
            days_col = days_text_color(info.get("remaining"))
            right_txt = self._bar_days_text(info)
            if info.get("ok") is None:
                right_txt, days_col = "—", TEXT_DIM
            elif info.get("ok") is False and info.get("error"):
                right_txt, days_col = info["error"], RED_TEXT
            suffix = ""
            if right_txt.endswith(" 重置"):
                right_txt = right_txt[:-3]
                suffix = "重置"
            if suffix:
                asc_m, desc_m = self._font_metrics(days_spec)
                baseline_y = cy + (asc_m - desc_m) / 2.0
                asc_s, desc_s = self._font_metrics(aux_spec)
                suffix_y = baseline_y - (asc_s - desc_s) / 2.0
                sw = self._text_width(suffix, aux_spec)
                c.create_text(x_right - sw - 4, cy, text=right_txt, anchor="e",
                              fill=days_col, font=days_spec)
                c.create_text(x_right, suffix_y, text=suffix, anchor="e",
                              fill=TEXT_SUB, font=aux_spec)
            else:
                c.create_text(x_right, cy, text=right_txt, anchor="e",
                              fill=days_col, font=days_spec)
            # 1 行 = 30 天，最多 3 行的等比例时间条（底槽 BAR_TRACK 略提亮）
            bar_col = days_bar_color(info.get("remaining"))
            if info.get("ok") is None:
                bar_col = TEXT_DIM
            elif info.get("ok") is False:
                bar_col = RED
            bx1, bx2 = x_left, x_right
            by = y + BAR_BARS_TOP + shift
            photo = self._bar_photo(bx2 - bx1, rows, bar_h, bar_gap, bar_col)
            if photo is not None:
                # Pillow 2× 超采样：极暗底槽 → Bloom 柔光 → 主体光条 → 中心亮芯 + 10/20 天 HUD 微刻痕
                _blur_r, _opacity, glow_pad = _bar_glow_params(len(rows))
                c.create_image(bx1, by - glow_pad, image=photo, anchor="nw")
            else:
                # 无 Pillow 兜底：纯色 Tkinter 绘制（不发光）
                for ratio in rows:
                    round_rect(c, bx1, by, bx2, by + bar_h, bar_h / 2.0,
                               fill=BAR_TRACK, outline="")
                    if ratio > 0.001:
                        fill_w = (bx2 - bx1) * max(0.0, min(1.0, ratio))
                        round_rect(c, bx1, by, bx1 + max(fill_w, bar_h), by + bar_h,
                                   bar_h / 2.0, fill=bar_col, outline="")
                    by += bar_h + bar_gap
            self._hit_regions.append((PAD_X, y, self.win_w - PAD_X, y + row_h, idx))
            y += row_h + row_gap
        return y - row_gap

    def _draw_group_card(self, c, indices, now, y, height):
        x1, x2 = PAD_X, self.win_w - PAD_X
        hovered = self.hover_index in indices
        if self._glass_mode():
            bg = GLASS_CARD_HOVER if hovered else GLASS_CARD_BG
            border = GLASS_CARD_BORDER_HOVER if hovered else GLASS_CARD_BORDER
        else:
            bg = CARD_HOVER if hovered else CARD_BG
            border = CARD_BORDER
        round_rect(c, x1, y, x2, y + height, 12, fill=bg,
                   outline=border, width=1)
        if self._glass_mode():
            self._glass_highlight_line(c, x1, y, x2, bg, inset=14.0)
        # 该软件正在工作时，卡片左侧亮起柔和的绿色竖条（与顶部胶囊联动）
        if self._card_working(indices):
            round_rect(c, x1 + 4, y + 11, x1 + 7, y + height - 11, 2,
                       fill=GREEN, outline="")
        first = self.items[indices[0]]
        dot = first.get("color") or PALETTE[indices[0] % len(PALETTE)]
        c.create_oval(x1 + 14, y + 13, x1 + 22, y + 21, fill=dot, outline="")
        group_name = (first.get("group") or "").strip()
        c.create_text(x1 + 30, y + 17, text=group_name, anchor="w",
                      fill=TEXT_MAIN, font=self._font(FS_LG, bold=True))
        if any(self.items[i].get("type") == "live"
               and self.items[i].get("source") == "bigmodel" for i in indices):
            _peak, badge, badge_col = glm_peak_state(now)
            c.create_text(x2 - 14, y + 17, text=badge, anchor="e",
                          fill=badge_col, font=self._font(FS_SM))
        row_y = y + GROUP_HEAD_H
        for idx in indices:
            self._draw_sub_row(c, self.items[idx], now, row_y)
            row_y += SUB_ROW_H

    def _draw_sub_row(self, c, item, now, y0):
        """编组卡片内的一条额度：名称 + 倒计时（健康色）+ 说明行 + 细进度条。"""
        bx1, bx2 = PAD_X + 14, self.win_w - PAD_X - 14
        label = self._sub_label(item)
        ok, ratio, right, extra, col = self._row_parts(item, now)
        c.create_text(bx1, y0 + 9, text=label, anchor="w",
                      fill=TEXT_MAIN, font=self._font(FS_MD))
        c.create_text(bx2, y0 + 9, text=right, anchor="e",
                      fill=col, font=self._font(FS_MD, bold=True, mono=True))
        if extra:
            c.create_text(bx1, y0 + 23, text=extra, anchor="w",
                          fill=TEXT_DIM, font=self._font(FS_SM))
        stale = (item.get("type") == "live" and ok
                 and self.live_stale.get(item.get("source") or "bigmodel"))
        if stale:
            c.create_text(bx2, y0 + 23, text="待更新", anchor="e",
                          fill=YELLOW, font=self._font(FS_SM))
        round_rect(c, bx1, y0 + 31, bx2, y0 + 35, 2, fill=TRACK_BG, outline="")
        if ok and ratio and ratio > 0:
            w = (bx2 - bx1) * ratio
            round_rect(c, bx1, y0 + 31, bx1 + max(w, 6), y0 + 35, 2,
                       fill=col, outline="")

    def _sub_label(self, item):
        name = (item.get("name") or "未命名").strip()
        g = (item.get("group") or "").strip()
        if g and name.lower().startswith(g.lower()):
            rest = name[len(g):].lstrip(" ·-—")
            if rest:
                name = rest
        if len(name) > 13:
            name = name[:12] + "…"
        return name

    def _row_parts(self, item, now):
        """返回 (ok, ratio, 右上倒计时, 说明行, 健康色)。"""
        if item.get("type") == "live":
            ok, ratio, right, extra, detail, col = self._live_parts(item, now)
            if ok is None:
                return (False, None, "读取中", "", TEXT_DIM)
            if not ok:
                return (False, None, "获取失败", "", RED)
            left = " · ".join(p for p in (detail, extra) if p)
            return (True, ratio, right, left, col)
        st = item_status(item, now)
        if st is None:
            return (False, None, "待设置", "", RED)
        ratio, rem = st["ratio"], st["remaining"]
        col = status_text_color(ratio, rem)
        return (True, ratio, fmt_remaining(rem), st["label"], col)

    def _draw_card(self, c, idx, item, now, y):
        x1, x2 = PAD_X, self.win_w - PAD_X
        hovered = idx == self.hover_index
        if self._glass_mode():
            bg = GLASS_CARD_HOVER if hovered else GLASS_CARD_BG
            border = GLASS_CARD_BORDER_HOVER if hovered else GLASS_CARD_BORDER
        else:
            bg = CARD_HOVER if hovered else CARD_BG
            border = CARD_BORDER
        round_rect(c, x1, y, x2, y + CARD_H, 12, fill=bg,
                   outline=border, width=1)
        if self._glass_mode():
            self._glass_highlight_line(c, x1, y, x2, bg, inset=14.0)
        if self._card_working([idx]):
            round_rect(c, x1 + 4, y + 10, x1 + 7, y + CARD_H - 10, 2,
                       fill=GREEN, outline="")
        dot = item.get("color") or PALETTE[idx % len(PALETTE)]
        c.create_oval(x1 + 14, y + 16, x1 + 22, y + 24, fill=dot, outline="")

        name = item.get("name") or "未命名"
        if len(name) > 14:
            name = name[:13] + "…"
        c.create_text(x1 + 30, y + 20, text=name, anchor="w",
                      fill=TEXT_MAIN, font=self._font(FS_LG, bold=True))

        bx1, bx2 = x1 + 14, x2 - 14
        by1, by2 = y + 32, y + 38

        if item.get("type") == "live":
            self._draw_live_card(c, item, now, y, x2, bx1, bx2, by1, by2)
            return

        st = item_status(item, now)

        if st is None:
            c.create_text(x2 - 14, y + 20, text="待设置", anchor="e",
                          fill=RED, font=self._font(FS_MD))
            round_rect(c, bx1, by1, bx2, by2, 3, fill=TRACK_BG, outline="")
            c.create_text(bx1, y + 53, text="点击卡片设置周期 / 到期时间",
                          anchor="w", fill=TEXT_DIM, font=self._font(FS_SM))
            return

        ratio, rem = st["ratio"], st["remaining"]
        col = status_color(ratio, rem)
        tcol = status_text_color(ratio, rem)
        c.create_text(x2 - 14, y + 20, text=fmt_remaining(rem), anchor="e",
                      fill=tcol, font=self._font(FS_MD, bold=True, mono=True))

        round_rect(c, bx1, by1, bx2, by2, 3, fill=TRACK_BG, outline="")
        w = (bx2 - bx1) * ratio
        if w > 0.5:
            round_rect(c, bx1, by1, bx1 + max(w, 8), by2, 3, fill=col, outline="")

        c.create_text(bx1, y + 53, text=st["label"], anchor="w",
                      fill=TEXT_SUB, font=self._font(FS_SM))
        c.create_text(bx2, y + 53, text="剩余 %d%%" % round(ratio * 100),
                      anchor="e", fill=TEXT_DIM, font=self._font(FS_SM))

    def _tick(self):
        self._drain_activity_queue()
        self._drain_live_queue()
        self._check_reset_due()
        if self._anim_state is None and (self._is_peek() or not self.collapsed):
            self.redraw()
        self.root.after(1000, self._tick)

    def _check_reset_due(self):
        """重置时刻已过：立即刷新一次，避免旧额度一直显示到下一个刷新周期。"""
        if self.live_busy or not self.live_data:
            return
        now = datetime.now()
        due = False
        for src in self._active_sources():
            for entry in (self.live_data.get(src) or {}).values():
                nxt = parse_reset(entry.get("next_reset"))
                if nxt is None or nxt > now:
                    continue
                key = (src, entry.get("next_reset"))
                if key not in self._reset_refreshed:
                    self._reset_refreshed.add(key)
                    due = True
        if due:
            self._refresh_live_now()

    def _drain_live_queue(self):
        try:
            results, errors = self.live_queue.get_nowait()
        except queue.Empty:
            return
        self._on_live_done(results, errors)

    # ---- 实时额度 ----
    def _live_parts(self, item, now):
        """返回 (ok, ratio, 右上倒计时/文字, 左下重置文字, 右下剩余量, 颜色)；ok=None 表示读取中。"""
        src = item.get("source") or "bigmodel"
        if self.live_errors.get(src):
            return (False, None, "获取失败", "", "", RED_TEXT)
        entry = (self.live_data.get(src) or {}).get(item.get("match"))
        if not entry:
            return (None, None, "读取中", "", "", TEXT_DIM)
        ratio = entry.get("ratio")
        if not isinstance(ratio, (int, float)):
            return (False, None, "获取失败", "", "", RED_TEXT)
        ratio = max(0.0, min(1.0, float(ratio)))
        detail = entry.get("detail") or ("剩余 %d%%" % round(ratio * 100))
        col = status_text_color(ratio)
        nxt = parse_reset(entry.get("next_reset"))
        if nxt is not None:
            sec = (nxt - now).total_seconds()
            return (True, ratio, fmt_remaining(sec), "%s 重置" % fmt_day(nxt),
                    detail, col)
        return (True, ratio, detail, "滚动窗口", "", col)

    def _draw_live_card(self, c, item, now, y, x2, bx1, bx2, by1, by2):
        ok, ratio, right, extra, detail, col = self._live_parts(item, now)
        stale = bool(ok) and bool(self.live_stale.get(item.get("source") or "bigmodel"))
        c.create_text(x2 - 14, y + 20, text=right, anchor="e",
                      fill=col, font=self._font(FS_MD, bold=True, mono=True))
        round_rect(c, bx1, by1, bx2, by2, 3, fill=TRACK_BG, outline="")
        if ok and ratio and ratio > 0:
            w = (bx2 - bx1) * ratio
            round_rect(c, bx1, by1, bx1 + max(w, 8), by2, 3, fill=col, outline="")
        if extra:
            c.create_text(bx1, y + 53, text=extra, anchor="w",
                          fill=TEXT_SUB, font=self._font(FS_SM))
        bottom = detail
        if stale:
            bottom = (bottom + " · 待更新") if bottom else "待更新"
        if bottom:
            c.create_text(bx2, y + 53, text=bottom, anchor="e",
                          fill=(YELLOW if stale else TEXT_DIM), font=self._font(FS_SM))

    def _has_live_items(self):
        return any(it.get("type") == "live" for it in self.items)

    def _active_sources(self):
        out = []
        for it in self.items:
            if it.get("type") == "live":
                src = it.get("source") or "bigmodel"
                if src not in out:
                    out.append(src)
        return out

    def _refresh_live_now(self):
        if self.live_busy or not self._has_live_items():
            return
        self.live_busy = True
        threading.Thread(target=self._live_worker, daemon=True).start()

    def _live_worker(self):
        results, errors = {}, {}
        for src in self._active_sources():
            fetcher = LIVE_FETCHERS.get(src)
            if fetcher is None:
                errors[src] = "未知数据来源"
                continue
            for attempt in range(2):
                try:
                    results[src] = fetcher()
                    break
                except Exception as exc:
                    msg = str(exc)[:80]
                    if attempt == 0 and is_transient_error(msg):
                        time.sleep(1.2)
                        continue
                    errors[src] = msg
                    break
        self.live_queue.put((results, errors))

    def _on_live_done(self, results, errors):
        self.live_busy = False
        now = datetime.now()
        for src, data in results.items():
            self.live_data[src] = data
            self.live_errors[src] = None
            self.live_stale[src] = False
            self.live_ok_time[src] = now
        for src, err in errors.items():
            # 有旧数据时保留并标记「待更新」，避免偶发网络/令牌错误把额度清零
            if self.live_data.get(src):
                self.live_errors[src] = None
                self.live_stale[src] = True
            else:
                self.live_errors[src] = err
        self.live_updated = now
        if self._anim_state is None:
            self.redraw()
        if self.live_timer:
            try:
                self.root.after_cancel(self.live_timer)
            except tk.TclError:
                pass
        self.live_timer = self.root.after(LIVE_REFRESH_SEC * 1000,
                                          self._refresh_live_now)

    # ---- 交互 ----
    def _hit_test(self, cx, cy):
        for x1, y1, x2, y2, idx in self._hit_regions:
            if x1 <= cx <= x2 and y1 <= cy <= y2:
                return idx
        return None

    @staticmethod
    def _zone_cursor(zone):
        """缩放方向 → 鼠标指针样式。"""
        if zone in ("n", "s"):
            return "size_ns"
        if zone in ("e", "w"):
            return "size_we"
        if zone in ("nw", "se"):
            return "size_nw_se"
        if zone in ("ne", "sw"):
            return "size_ne_sw"
        return ""

    def _start_resize(self, zone, e):
        """开始八方向缩放：n / s / e / w / nw / ne / sw / se。"""
        self._resizing = zone
        start_h = HEADER_H if self.collapsed else self.win_h
        self._resize_start_w = self.win_w
        self._resize_start_h = start_h
        self._resize_start_x = e.x_root
        self._resize_start_y = e.y_root
        self._resize_start_geo = (self.root.winfo_x(), self.root.winfo_y(),
                                  self.win_w, start_h)
        self._press_xy = None
        self._moved = False
        self._drag_from_dock = None
        self._drag_origin_work = None
        self._drag_active = False
        self._sync_material_effect()

    def _resize_zone(self, x, y):
        """判断画布内 (x, y) 是否在缩放热区（左右边缘、下边缘、左下/右下角）。"""
        cur_w = self.win_w
        try:
            h = self.canvas.winfo_height() or 1
        except tk.TclError:
            h = 1
        c, e = RESIZE_CORNER, RESIZE_EDGE
        if y >= h - c:
            if x <= c:
                return "sw"
            if x >= cur_w - c:
                return "se"
        if y >= h - e:
            return "s"
        if x <= e:
            return "w"
        if x >= cur_w - e:
            return "e"
        return None

    def _set_canvas_cursor(self, cursor):
        if self._canvas_cursor == cursor:
            return
        self._canvas_cursor = cursor
        try:
            self.canvas.configure(cursor=cursor)
        except tk.TclError:
            pass

    def _schedule_resize_redraw(self):
        """缩放拖动期间防抖重绘（约 35ms 合并一次），避免圆环与文字高频重排闪烁。"""
        if self._resize_redraw_job is not None:
            return
        try:
            self._resize_redraw_job = self.root.after(35, self._run_resize_redraw)
        except tk.TclError:
            self._resize_redraw_job = None

    def _run_resize_redraw(self):
        self._resize_redraw_job = None
        if not self.collapsed:
            self.redraw()

    def _cancel_resize_redraw(self):
        if self._resize_redraw_job is not None:
            try:
                self.root.after_cancel(self._resize_redraw_job)
            except Exception:
                pass
            self._resize_redraw_job = None

    def _apply_resize(self, new_w, x=None, y=None, new_h=None):
        """应用新宽高（限制范围；折叠态只保持标题栏高度），并安排防抖重绘。"""
        new_w = max(WIN_MIN_W, min(WIN_MAX_W, int(round(new_w))))
        if self.collapsed:
            actual_h = HEADER_H
        else:
            if new_h is None:
                new_h = self.win_h
            new_h = max(WIN_MIN_H, min(WIN_MAX_H, int(round(new_h))))
            self.win_h = new_h
            actual_h = new_h
        try:
            wx = self.root.winfo_x() if x is None else int(round(x))
            wy = self.root.winfo_y() if y is None else int(round(y))
        except tk.TclError:
            return
        if self._is_docked() and self.dock_expanded:
            mon = self._monitor_for_rect(wx, wy, new_w, actual_h)
            wx, wy = self._clamp_to_work(wx, wy, new_w, actual_h, mon)
        else:
            wx, wy = self._clamp_to_screen(wx, wy, new_w, actual_h)
        self.win_w = new_w
        if not self._is_docked():
            self._card_x, self._card_y = int(wx), int(wy)
        self.root.geometry("%dx%d+%d+%d" % (new_w, actual_h, wx, wy))
        if not self.collapsed:
            self._schedule_resize_redraw()

    def _on_press(self, e):
        if e.widget is self.canvas:
            zone = self._resize_zone(e.x, e.y)
            if zone:
                self._start_resize(zone, e)
                return
        self._hide_magnet_band()
        self._magnet_suppressed = False
        self._press_xy = (e.x_root, e.y_root)
        self._win_xy = (self.root.winfo_x(), self.root.winfo_y())
        self._moved = False
        self._drag_xy = None
        self._drag_from_dock = (self.dock_edge
                                if (self._is_docked() and self.dock_expanded) else None)
        if self._drag_from_dock:
            mon = self._monitor_for_rect(self._card_x, self._card_y, *self._card_size())
            self._drag_origin_work = mon["work"]
        else:
            self._drag_origin_work = None

    def _on_drag(self, e):
        if self._resizing:
            zone = self._resizing
            dx = e.x_root - self._resize_start_x
            dy = e.y_root - self._resize_start_y
            start_x, start_y, start_w, start_h = self._resize_start_geo
            new_w = start_w
            new_h = start_h
            x, y = start_x, start_y
            if "w" in zone:
                new_w = start_w - dx
            elif "e" in zone:
                new_w = start_w + dx
            new_w = max(WIN_MIN_W, min(WIN_MAX_W, int(round(new_w))))
            if "w" in zone:
                x = start_x + (start_w - new_w)   # 拖左边缘保持右边界不动
            if self.collapsed:
                # 折叠态只保留标题栏高度：只接受左右宽度变化（角部也只调宽度）
                self._apply_resize(new_w, x=x, y=start_y, new_h=HEADER_H)
                return
            if "n" in zone:
                new_h = start_h - dy
            elif "s" in zone:
                new_h = start_h + dy
            new_h = max(WIN_MIN_H, min(WIN_MAX_H, int(round(new_h))))
            if "n" in zone:
                y = start_y + (start_h - new_h)   # 拖上边缘保持下边界不动
            self._apply_resize(new_w, x=x, y=y, new_h=new_h)
            return
        if not self._press_xy:
            return
        dx = e.x_root - self._press_xy[0]
        dy = e.y_root - self._press_xy[1]
        if abs(dx) > 3 or abs(dy) > 3:
            self._moved = True
        if not self._moved:
            return
        if not self._drag_active:
            self._drag_active = True
            self._sync_material_effect()
        nx = self._win_xy[0] + dx
        ny = self._win_xy[1] + dy
        w = self.win_w
        h = self.root.winfo_height() or 200
        # 已吸附展开态：≤36px 保持磁吸贴边（仅沿边滑动 + 提示光带），超过 36px 才顺滑脱离
        if self._drag_from_dock and self._is_docked():
            origin = self._drag_origin_work
            if origin is None:
                origin = self._monitor_for_rect(nx, ny, w, h)["work"]
            away = self._dock_away_distance(self._drag_from_dock, origin, nx, ny, w, h)
            if away > DOCK_UNDOCK_DIST:
                self._undock_during_drag(nx, ny, w, h, e)
                return
            edge = self._drag_from_dock
            l, t, r, b = origin
            if edge == "top":
                nx = max(l, min(int(round(nx)), max(l, r - w)))
                ny = t
            elif edge == "left":
                nx = l
                ny = max(t, min(int(round(ny)), max(t, b - h)))
            else:
                nx = r - w
                ny = max(t, min(int(round(ny)), max(t, b - h)))
            self._show_magnet_band(edge, w, h)
            self._drag_xy = (int(nx), int(ny))
            self.root.geometry("+%d+%d" % (int(nx), int(ny)))
            return
        # 普通浮动卡片拖拽：靠近当前显示器顶 / 左 / 右边缘 ≤24px 触发磁吸贴边 + 光带预告
        edge = self._magnet_edge
        work = self._magnet_work
        if edge is None and self.dock_auto_snap and not self._magnet_suppressed:
            mon = self._monitor_for_rect(nx, ny, w, h)
            work = mon["work"]
            l, t, r, b = work
            dists = (("top", ny - t), ("left", nx - l), ("right", r - (nx + w)))
            best_edge, best_dist = min(dists, key=lambda kv: kv[1])
            if best_dist <= DOCK_SNAP_DIST:
                edge = best_edge
                self._magnet_edge = edge
                self._magnet_work = work
        if edge is not None:
            if work is None:
                work = self._magnet_work or self._monitor_for_rect(nx, ny, w, h)["work"]
            away = self._dock_away_distance(edge, work, nx, ny, w, h)
            if away > DOCK_MAGNET_BREAK_DIST:
                self._hide_magnet_band()
                self._magnet_suppressed = True  # 本次拖拽已挣脱：松手前不再反复吸附抖动
            else:
                l, t, r, b = work
                if edge == "top":
                    nx = max(l, min(int(round(nx)), max(l, r - w)))
                    ny = t
                elif edge == "left":
                    nx = l
                    ny = max(t, min(int(round(ny)), max(t, b - h)))
                else:
                    nx = r - w
                    ny = max(t, min(int(round(ny)), max(t, b - h)))
                self._show_magnet_band(edge, w, h)
                self._drag_xy = (int(nx), int(ny))
                self.root.geometry("+%d+%d" % (int(nx), int(ny)))
                return
        nx, ny = self._clamp_to_screen(nx, ny, w, h)
        self._drag_xy = (int(nx), int(ny))
        self.root.geometry("+%d+%d" % (nx, ny))

    def _undock_during_drag(self, nx, ny, w, h, e):
        """吸附展开态拖离边缘超过 36px：中途脱离，保持当前位置继续拖拽不跳变。"""
        self._cancel_hover_jobs()
        self._cancel_dock_anim()
        self._hide_magnet_band()
        self._stop_dock_poll()
        self.dock_edge = "none"
        self._set_dock_stage("peek")
        self._drag_from_dock = None
        self._drag_origin_work = None
        self._magnet_suppressed = True
        self._drag_active = True
        self.topmost = bool(self._pre_dock_topmost)
        apply_window_region(self.root, None)
        apply_round_corners(self.root)
        self._apply_topmost()
        nx, ny = self._clamp_to_screen(nx, ny, w, h)
        self._card_x, self._card_y = int(nx), int(ny)
        self.root.geometry("%dx%d+%d+%d" % (w, h, int(nx), int(ny)))
        self._sync_material_effect()
        self._press_xy = (e.x_root, e.y_root)
        self._win_xy = (int(nx), int(ny))
        self._drag_xy = (int(nx), int(ny))
        self._moved = True
        self.save_window()

    def _update_offset_from_xy(self, edge, x, y, w, h, mon):
        l, t, r, b = mon["work"]
        if edge == "top":
            self.dock_offset = int(round(x - l))
        else:
            self.dock_offset = int(round(y - t))

    def _finish_window_drag(self, e):
        """结束窗口拖动：处理边缘吸附 / 保持吸附并更新偏移 / 普通位置持久化。"""
        if not self._moved:
            self._drag_from_dock = None
            self._drag_origin_work = None
            return
        w = self.win_w
        h = self.root.winfo_height() or (HEADER_H if self.collapsed else self.win_h)
        if self._drag_xy is not None:
            x, y = self._drag_xy
        else:
            x, y = self.root.winfo_x(), self.root.winfo_y()
        self._drag_xy = None
        self._drag_from_dock = None
        self._drag_origin_work = None
        magnet_edge = self._magnet_edge
        magnet_work = self._magnet_work
        self._hide_magnet_band()
        if self._is_docked() and self.dock_expanded:
            mon = self._monitor_for_rect(x, y, w, h)
            self._update_offset_from_xy(self.dock_edge, x, y, w, h, mon)
            self._normalize_dock_offset(mon)
            self._card_x, self._card_y = self._docked_expanded_xy(mon)
            # 先应用置顶（内部含 lift），再设置几何并立即刷新，避免旧窗口位置覆盖本次吸附回弹
            self._apply_topmost()
            self.root.geometry("%dx%d+%d+%d" % (w, h, self._card_x, self._card_y))
            try:
                self.root.update_idletasks()
            except tk.TclError:
                pass
            self.save_window()
            return
        if self.dock_auto_snap and not self._is_docked() and not self._magnet_suppressed:
            if magnet_edge is not None:
                mon = self._monitor_for_rect(x, y, w, h)
                l, t, r, b = mon["work"]
                off = (x - l) if magnet_edge == "top" else (y - t)
                self._enter_dock(magnet_edge, offset=off, mon=mon, animated=True)
                return
            mon = self._monitor_for_rect(x, y, w, h)
            edge, dist = self._near_dock_edge(x, y, w, h, mon)
            if dist <= DOCK_SNAP_DIST:
                l, t, r, b = mon["work"]
                off = (x - l) if edge == "top" else (y - t)
                self._enter_dock(edge, offset=off, mon=mon, animated=True)
                return
        self._card_x, self._card_y = int(x), int(y)
        self.save_window()

    def _snap_docked_after_resize(self):
        """吸附展开态缩放结束后重新贴齐当前吸附边缘并夹取到当前显示器内。"""
        try:
            self.root.update_idletasks()
        except tk.TclError:
            pass
        w, h = self._card_size()
        x, y = self.root.winfo_x(), self.root.winfo_y()
        mon = self._monitor_for_rect(x, y, w, h)
        self._update_offset_from_xy(self.dock_edge, x, y, w, h, mon)
        self._normalize_dock_offset(mon)
        self._card_x, self._card_y = self._docked_expanded_xy(mon)
        try:
            self.root.geometry("%dx%d+%d+%d" % (w, h, self._card_x, self._card_y))
        except tk.TclError:
            pass

    def _on_release(self, e):
        if self._resizing:
            self._cancel_resize_redraw()
            self._resizing = None
            self._press_xy = None
            self._moved = False
            if self._is_docked() and self.dock_expanded:
                self._snap_docked_after_resize()
            self.save_window()          # 持久化 window.width / height / x / y
            self.redraw()
            self._update_glass_surfaces()
            self._sync_material_effect()
            if e.widget is self.canvas:
                self._set_canvas_cursor(self._zone_cursor(self._resize_zone(e.x, e.y)))
            return
        if self._press_xy and not self._moved:
            idx = self._hit_test(self.canvas.canvasx(e.x), self.canvas.canvasy(e.y))
            if idx is not None:
                self.open_editor(idx)
            self._drag_from_dock = None
            self._drag_origin_work = None
        elif self._moved:
            self._finish_window_drag(e)
        self._press_xy = None
        self._moved = False
        self._magnet_suppressed = False
        self._drag_active = False
        self._sync_material_effect()

    def _on_header_release(self, e):
        if self._moved:
            self._finish_window_drag(e)
        else:
            self._drag_from_dock = None
            self._drag_origin_work = None
        self._press_xy = None
        self._moved = False
        self._magnet_suppressed = False
        self._drag_active = False
        self._sync_material_effect()

    def _on_double_click(self, e):
        """双击底部边缘（不含左右下角）：一键恢复默认推荐高度。"""
        if self.collapsed:
            return
        try:
            h = self.canvas.winfo_height() or 0
        except tk.TclError:
            return
        zone = self._resize_zone(e.x, e.y)
        if zone == "s" and e.y >= h - max(RESIZE_EDGE, 8):
            self.reset_default_height()

    def reset_default_height(self):
        """恢复默认推荐高度（保持当前宽度、左边位置与顶部位置）。"""
        if self.collapsed:
            return
        self._resizing = None
        self._press_xy = None
        self._moved = False
        self._cancel_resize_redraw()
        self.win_h = WIN_DEFAULT_H
        try:
            if self._is_docked() and self.dock_expanded:
                cw, ch = self._card_size()
                mon = self._monitor_for_rect(self._card_x, self._card_y, cw, ch)
                self._normalize_dock_offset(mon)
                x, y = self._docked_expanded_xy(mon)
                self._card_x, self._card_y = int(x), int(y)
                self.root.geometry("%dx%d+%d+%d" % (cw, ch, x, y))
            else:
                x, y = self.root.winfo_x(), self.root.winfo_y()
                x, y = self._clamp_to_screen(x, y, self.win_w, self.win_h)
                self._card_x, self._card_y = int(x), int(y)
                self.root.geometry("%dx%d+%d+%d" % (self.win_w, self.win_h, x, y))
        except tk.TclError:
            return
        self.save_window()
        self.redraw()

    def _on_motion(self, e):
        zone = self._resize_zone(e.x, e.y)
        if zone:
            self._set_canvas_cursor(self._zone_cursor(zone))
            if (self.hover_index is not None or self._badge_hover or self._dsh_hover
                    or self._cursor is not None):
                self.hover_index = None
                self._badge_hover = False
                self._dsh_hover = False
                self._cursor = None
                self.redraw()
            return
        self._set_canvas_cursor("")
        cx = self.canvas.canvasx(e.x)
        cy = self.canvas.canvasy(e.y)
        idx = self._hit_test(cx, cy)
        badge = self._badge
        over_badge = bool(badge and badge[0] <= cx <= badge[2]
                          and badge[1] <= cy <= badge[3])
        dsh = self._dsh_rect
        over_dsh = bool(dsh and dsh[0] <= cx <= dsh[2]
                        and dsh[1] <= cy <= dsh[3])
        self._cursor = (cx, cy)
        changed = (idx != self.hover_index or over_badge != self._badge_hover
                   or over_dsh != self._dsh_hover)
        self.hover_index = idx
        self._badge_hover = over_badge
        self._dsh_hover = over_dsh
        if changed:
            self.redraw()

    def _on_leave(self, _e):
        self._set_canvas_cursor("")
        if (self.hover_index is not None or self._badge_hover or self._dsh_hover
                or self._cursor is not None):
            self.hover_index = None
            self._badge_hover = False
            self._dsh_hover = False
            self._cursor = None
            self.redraw()

    def _on_wheel(self, e):
        if self.collapsed:
            return
        self.canvas.yview_scroll(-1 if e.delta > 0 else 1, "units")

    def _on_right_click(self, e):
        self._menu_index = self._hit_test(self.canvas.canvasx(e.x),
                                          self.canvas.canvasy(e.y))
        state = "normal" if self._menu_index is not None else "disabled"
        self.menu.entryconfigure(0, state=state)
        self._cancel_collapse_job()
        self._menu_open = True
        try:
            self.menu.tk_popup(e.x_root, e.y_root)
        finally:
            self._menu_open = False
            try:
                self.menu.grab_release()
            except Exception:
                pass

    def _menu_edit(self):
        if self._menu_index is not None:
            self.open_editor(self._menu_index)

    # ---- 窗口控制 ----
    def toggle_fold(self):
        if self._is_peek():
            return
        self._cancel_dock_anim()
        self._set_window_alpha(1.0)
        self.collapsed = not self.collapsed
        try:
            if self._is_docked():
                if self.collapsed:
                    self._cancel_resize_redraw()
                    self.canvas.pack_forget()
                else:
                    self.canvas.pack(fill="both", expand=True)
                cw, ch = self._card_size()
                mon = self._monitor_for_rect(self._card_x, self._card_y, cw, ch)
                self._normalize_dock_offset(mon)
                self._card_x, self._card_y = self._docked_expanded_xy(mon)
                self.root.geometry("%dx%d+%d+%d" % (cw, ch, self._card_x, self._card_y))
                self.root.update_idletasks()
                if not self.collapsed:
                    self.redraw()
                self._update_glass_surfaces()
                self._sync_material_effect()
                self.save_window()
                return
            x, y = self.root.winfo_x(), self.root.winfo_y()
            if self.collapsed:
                self._cancel_resize_redraw()
                self.canvas.pack_forget()
                h = HEADER_H
            else:
                self.canvas.pack(fill="both", expand=True)
                h = self.win_h
            x, y = self._clamp_to_screen(x, y, self.win_w, h)
            self._card_x, self._card_y = int(x), int(y)
            self.root.geometry("%dx%d+%d+%d" % (self.win_w, h, x, y))
            if not self.collapsed:
                self.redraw()
            self._update_glass_surfaces()
            self._sync_material_effect()
        except tk.TclError:
            pass
        self.save_window()

    def _toggle_topmost(self):
        want = bool(self.topmost_var.get())
        if self._is_docked():
            # 吸附态始终置顶；记录用户偏好，脱离吸附时恢复
            self._pre_dock_topmost = want
            self.topmost = True
            try:
                self.topmost_var.set(True)
            except Exception:
                pass
            self._apply_topmost()
            self.save_window()
            return
        self.topmost = want
        self._apply_topmost()
        self.data.setdefault("window", {})["topmost"] = self.topmost
        self.save_data()

    def quit_app(self):
        self._cancel_hover_jobs()
        self._cancel_dock_anim()
        self._hide_magnet_band()
        self._stop_dock_poll()
        if sys.platform == "win32":
            try:
                set_window_acrylic(self.root, False)
            except Exception:
                pass
        self._acrylic_active = False
        self._set_window_alpha(1.0)
        self.save_window()
        self.root.destroy()

    # ---- 数据 ----
    def save_window(self):
        win = self.data.setdefault("window", {})
        try:
            if self._is_docked():
                x, y = int(self._card_x), int(self._card_y)
            else:
                x, y = self.root.winfo_x(), self.root.winfo_y()
                self._card_x, self._card_y = int(x), int(y)
            win["x"] = int(x)
            win["y"] = int(y)
            win["width"] = int(self.win_w)
            win["height"] = int(self.win_h)
            win["collapsed"] = bool(self.collapsed)
            win["topmost"] = bool(self.topmost)
            win["dock_edge"] = self.dock_edge if self._is_docked() else "none"
            win["dock_offset"] = int(self.dock_offset)
            win["dock_auto_snap"] = bool(self.dock_auto_snap)
            win["dock_mode"] = self.dock_display_mode
            if self._is_docked():
                win["dock_prev_topmost"] = bool(self._pre_dock_topmost)
            else:
                win.pop("dock_prev_topmost", None)
        except tk.TclError:
            return
        win.pop("view", None)  # 清理旧版遗留的视图字段
        self.data["appearance"] = {"material": self.material_mode,
                                   "glass_opacity": int(self.glass_opacity),
                                   "v": GLASS_APPEARANCE_VERSION}
        self.save_data()

    def save_data(self):
        self.data["items"] = self.items
        try:
            with open(DATA_FILE, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
        except OSError as exc:
            messagebox.showerror("保存失败", "无法写入数据文件：\n%s" % exc,
                                 parent=self.root)

    def open_editor(self, index=None, add_new=False, tab="entries"):
        if self._is_docked() and not self.dock_expanded:
            self._expand_dock()
        self._cancel_collapse_job()
        return EditDialog(self.root, self, preselect=index, add_new=add_new, tab=tab)


# ---------------- 编辑窗口 ----------------
class EditDialog(tk.Toplevel):
    def __init__(self, master, app, preselect=None, add_new=False, tab="entries"):
        super().__init__(master)
        self.app = app
        self.working = copy.deepcopy(app.items)
        self.current = -1
        self._loading = False
        self._color = "#58a6ff"
        self._destroyed = False
        self._saved = False
        self._appearance_dirty = False
        self._orig_material = getattr(app, "material_mode", MATERIAL_DEFAULT)
        self._orig_opacity = getattr(app, "glass_opacity", GLASS_OPACITY_DEFAULT)
        self.start_tab = (tab if tab in ("entries", "activity", "appearance", "dock")
                          else "entries")
        self._active_tab = None
        self._activity_vars = {}
        self._activity_status_labels = {}
        self._activity_status_dots = {}
        self._status_after_id = None
        if hasattr(app, "_dialogs"):
            app._dialogs.add(self)

        self.title("仪表盘设置")
        self.configure(bg=BG)
        self.withdraw()

        self._build_ui()
        self._refresh_list()

        if add_new:
            self._add()
        elif preselect is not None and 0 <= preselect < len(self.working):
            self.current = preselect
            self._refresh_list()
            self._load()
        elif self.working:
            self.current = 0
            self._refresh_list()
            self._load()

        # 先完成布局再显示，避免窗口以旧尺寸渲染后不重绘
        self.update_idletasks()
        w, h = 720, 500
        vx, vy, vw, vh = virtual_screen_bounds(self)
        master_w = getattr(app, "win_w", WIN_W)
        x = master.winfo_x() - (w - master_w) // 2
        y = master.winfo_y() + 30
        # 在虚拟桌面（含副屏）内就近弹出，主窗口在副屏时不会飞回主屏
        x = max(vx + 20, min(x, vx + vw - w - 20))
        y = max(vy + 20, min(y, vy + vh - h - 60))
        self.geometry("%dx%d+%d+%d" % (w, h, x, y))
        self.resizable(False, False)
        self.transient(master)
        self.deiconify()
        self.update_idletasks()
        set_window_icon(self)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def destroy(self):
        if self._destroyed:
            return
        self._destroyed = True
        self._stop_activity_status_poll()
        # 未保存关闭：若外观页做过实时预览，恢复打开弹窗前的材质设置
        if (not getattr(self, "_saved", False)
                and getattr(self, "_appearance_dirty", False)
                and hasattr(self.app, "apply_appearance")):
            try:
                self.app.apply_appearance(self._orig_material, self._orig_opacity, persist=False)
            except Exception:
                pass
        try:
            if hasattr(self.app, "_dialogs"):
                self.app._dialogs.discard(self)
        except Exception:
            pass
        try:
            super().destroy()
        except tk.TclError:
            pass
        try:
            if hasattr(self.app, "_on_dialog_closed"):
                self.app._on_dialog_closed()
        except Exception:
            pass

    # ---- 界面 ----
    def _build_ui(self):
        # 底部按钮先占位，避免被左右分栏挤掉
        bottom = tk.Frame(self, bg=BG)
        bottom.pack(side="bottom", fill="x", padx=14, pady=(0, 14))
        tk.Button(bottom, text="保存", command=self._save, bg=ACCENT, fg="#ffffff",
                  activebackground="#3b7ae0", activeforeground="#ffffff",
                  bd=0, relief="flat", font=ui_font(FS_MD, bold=True), padx=22, pady=6,
                  cursor="hand2").pack(side="right")
        tk.Button(bottom, text="取消", command=self.destroy, bg=INPUT_BG, fg=TEXT_MAIN,
                  activebackground=CARD_BG, activeforeground=TEXT_MAIN,
                  bd=0, relief="flat", font=ui_font(FS_MD), padx=18, pady=6,
                  cursor="hand2").pack(side="right", padx=(0, 8))

        tabbar = tk.Frame(self, bg=BG)
        tabbar.pack(side="top", fill="x", padx=14, pady=(10, 0))
        self._tab_buttons = {}
        for key, text in (("entries", "条目设置"), ("activity", "状态栏设置"),
                          ("appearance", "外观"), ("dock", "边缘吸附")):
            btn = tk.Label(tabbar, text=text, bg=BG, fg=TEXT_SUB,
                           font=ui_font(FS_MD, bold=True), padx=10, pady=5,
                           cursor="hand2")
            btn.pack(side="left", padx=(0, 6))
            btn.bind("<Button-1>", lambda e, k=key: self._show_tab(k))
            self._tab_buttons[key] = btn

        self.content = tk.Frame(self, bg=BG)
        self.content.pack(fill="both", expand=True)
        self.entries_tab = tk.Frame(self.content, bg=BG)
        self.activity_tab = tk.Frame(self.content, bg=BG)
        self.appearance_tab = tk.Frame(self.content, bg=BG)
        self.dock_tab = tk.Frame(self.content, bg=BG)

        left = tk.Frame(self.entries_tab, bg=BG)
        left.pack(side="left", fill="y", padx=(14, 6), pady=10)
        right = tk.Frame(self.entries_tab, bg=BG)
        right.pack(side="left", fill="both", expand=True, padx=(6, 14), pady=10)

        tk.Label(left, text="条目列表", bg=BG, fg=TEXT_SUB,
                 font=ui_font(FS_MD)).pack(anchor="w")
        self.listbox = tk.Listbox(
            left, width=22, bg=INPUT_BG, fg=TEXT_MAIN, bd=0,
            highlightthickness=1, highlightbackground=BORDER,
            selectbackground=ACCENT, selectforeground="#ffffff",
            activestyle="none", font=ui_font(FS_MD), exportselection=False)
        self.listbox.pack(fill="both", expand=True, pady=(6, 8))
        self.listbox.bind("<<ListboxSelect>>", self._on_select)

        bar = tk.Frame(left, bg=BG)
        bar.pack(fill="x")
        for txt, cmd in (("添加", self._add), ("删除", self._delete),
                         ("上移", lambda: self._move(-1)), ("下移", lambda: self._move(1))):
            tk.Button(bar, text=txt, command=cmd, bg=INPUT_BG, fg=TEXT_MAIN,
                      activebackground=CARD_BG, activeforeground=TEXT_MAIN,
                      bd=0, relief="flat", font=ui_font(FS_MD), padx=8, pady=4,
                      cursor="hand2").pack(side="left", padx=(0, 4))

        # ---- 右侧表单 ----
        right.grid_columnconfigure(1, weight=1)

        def lab(text, r):
            tk.Label(right, text=text, bg=BG, fg=TEXT_SUB, font=ui_font(FS_MD)
                     ).grid(row=r, column=0, sticky="nw", pady=8, padx=(0, 10))

        lab("名称", 0)
        self.var_name = tk.StringVar()
        self.var_name.trace_add("write", lambda *a: self._sync_list_name())
        self._entry(right, self.var_name).grid(row=0, column=1, sticky="ew", pady=8)

        lab("编组", 1)
        group_row = tk.Frame(right, bg=BG)
        group_row.grid(row=1, column=1, sticky="ew", pady=8)
        self.var_group = tk.StringVar()
        self._entry(group_row, self.var_group, width=16).pack(side="left")
        tk.Label(group_row, text="同编组的条目会合并成一张大卡片，留空则独立显示",
                 bg=BG, fg=TEXT_DIM, font=ui_font(FS_SM)
                 ).pack(side="left", padx=(10, 0))

        lab("类型", 2)
        type_frame = tk.Frame(right, bg=BG)
        type_frame.grid(row=2, column=1, sticky="w", pady=8)
        self.var_type = tk.StringVar(value="cycle")
        for txt, val in (("周期重置", "cycle"), ("固定到期日", "deadline"),
                         ("实时额度", "live")):
            tk.Radiobutton(type_frame, text=txt, variable=self.var_type, value=val,
                           command=self._on_type_change, bg=BG, fg=TEXT_MAIN,
                           selectcolor=INPUT_BG, activebackground=BG,
                           activeforeground=TEXT_MAIN, font=ui_font(FS_MD),
                           bd=0, highlightthickness=0).pack(side="left", padx=(0, 16))

        # 周期型
        self.cycle_frame = tk.Frame(right, bg=BG)
        self.cycle_frame.grid_columnconfigure(1, weight=1)

        tk.Label(self.cycle_frame, text="周期长度", bg=BG, fg=TEXT_SUB,
                 font=ui_font(FS_MD)).grid(row=0, column=0, sticky="w", pady=8, padx=(0, 10))
        row = tk.Frame(self.cycle_frame, bg=BG)
        row.grid(row=0, column=1, sticky="w", pady=8)
        self.var_cycle_value = tk.StringVar(value="1")
        self._entry(row, self.var_cycle_value, width=7).pack(side="left")
        self.var_cycle_unit = tk.StringVar(value="天")
        unit = tk.OptionMenu(row, self.var_cycle_unit, *UNITS)
        unit.configure(bg=INPUT_BG, fg=TEXT_MAIN, activebackground=CARD_BG,
                       activeforeground=TEXT_MAIN, bd=0, relief="flat",
                       highlightthickness=0, font=ui_font(FS_MD), width=4,
                       indicatoron=False, padx=6, pady=2)
        unit["menu"].configure(bg=CARD_BG, fg=TEXT_MAIN,
                               activebackground=ACCENT, activeforeground="#ffffff",
                               font=ui_font(FS_MD))
        unit.pack(side="left", padx=(6, 0))

        tk.Label(self.cycle_frame, text="重置时间", bg=BG, fg=TEXT_SUB,
                 font=ui_font(FS_MD)).grid(row=1, column=0, sticky="w", pady=8, padx=(0, 10))
        row2 = tk.Frame(self.cycle_frame, bg=BG)
        row2.grid(row=1, column=1, sticky="ew", pady=8)
        self.var_anchor = tk.StringVar()
        self._entry(row2, self.var_anchor).pack(side="left", fill="x", expand=True)
        tk.Button(row2, text="填入现在", command=self._fill_anchor,
                  bg=INPUT_BG, fg=TEXT_SUB, activebackground=CARD_BG,
                  activeforeground=TEXT_MAIN, bd=0, relief="flat",
                  font=ui_font(FS_SM), padx=8, pady=3,
                  cursor="hand2").pack(side="left", padx=(6, 0))

        tk.Label(self.cycle_frame, text="填任意一次已知的重置发生时间，之后按周期自动推算。\n格式：YYYY-MM-DD HH:MM",
                 bg=BG, fg=TEXT_DIM, font=ui_font(FS_SM), justify="left",
                 wraplength=360
                 ).grid(row=2, column=1, sticky="w")

        # 到期型
        self.deadline_frame = tk.Frame(right, bg=BG)
        self.deadline_frame.grid_columnconfigure(1, weight=1)

        tk.Label(self.deadline_frame, text="开始日期", bg=BG, fg=TEXT_SUB,
                 font=ui_font(FS_MD)).grid(row=0, column=0, sticky="w", pady=8, padx=(0, 10))
        row3 = tk.Frame(self.deadline_frame, bg=BG)
        row3.grid(row=0, column=1, sticky="ew", pady=8)
        self.var_start = tk.StringVar()
        self._entry(row3, self.var_start).pack(side="left", fill="x", expand=True)
        tk.Button(row3, text="今天", command=self._fill_start,
                  bg=INPUT_BG, fg=TEXT_SUB, activebackground=CARD_BG,
                  activeforeground=TEXT_MAIN, bd=0, relief="flat",
                  font=ui_font(FS_SM), padx=8, pady=3,
                  cursor="hand2").pack(side="left", padx=(6, 0))

        tk.Label(self.deadline_frame, text="到期日期", bg=BG, fg=TEXT_SUB,
                 font=ui_font(FS_MD)).grid(row=1, column=0, sticky="w", pady=8, padx=(0, 10))
        self.var_due = tk.StringVar()
        self._entry(self.deadline_frame, self.var_due).grid(row=1, column=1,
                                                            sticky="ew", pady=8)
        tk.Label(self.deadline_frame, text="进度条按「开始 → 到期」的剩余比例显示；\n开始日期留空时默认按到期前 30 天计算。",
                 bg=BG, fg=TEXT_DIM, font=ui_font(FS_SM), justify="left",
                 wraplength=360
                 ).grid(row=2, column=1, sticky="w")

        # 实时额度型
        self.live_frame = tk.Frame(right, bg=BG)
        self.live_frame.grid_columnconfigure(1, weight=1)

        tk.Label(self.live_frame, text="数据来源", bg=BG, fg=TEXT_SUB,
                 font=ui_font(FS_MD)).grid(row=0, column=0, sticky="w", pady=8, padx=(0, 10))
        self.var_source_label = tk.StringVar(value=LIVE_SOURCES["codex"]["label"])
        self.source_menu = self._optmenu(
            self.live_frame, self.var_source_label,
            [v["label"] for v in LIVE_SOURCES.values()],
            command=lambda _v: self._populate_match_menu())
        self.source_menu.grid(row=0, column=1, sticky="w", pady=8)

        tk.Label(self.live_frame, text="额度项", bg=BG, fg=TEXT_SUB,
                 font=ui_font(FS_MD)).grid(row=1, column=0, sticky="w", pady=8, padx=(0, 10))
        self.var_match_label = tk.StringVar()
        self.match_menu = self._optmenu(self.live_frame, self.var_match_label, [])
        self.match_menu.grid(row=1, column=1, sticky="w", pady=8)

        tk.Label(self.live_frame, text="自动读取真实额度，每 5 分钟刷新；凭证失效或接口异常时显示「获取失败」。",
                 bg=BG, fg=TEXT_DIM, font=ui_font(FS_SM), justify="left",
                 wraplength=380
                 ).grid(row=2, column=1, sticky="w")

        lab("颜色", 4)
        color_row = tk.Frame(right, bg=BG)
        color_row.grid(row=4, column=1, sticky="w", pady=8)
        self.swatch = tk.Canvas(color_row, width=34, height=22, bg=INPUT_BG,
                               highlightthickness=1, highlightbackground=BORDER,
                               cursor="hand2")
        self.swatch.pack(side="left")
        self.swatch.bind("<Button-1>", lambda e: self._pick_color())
        tk.Button(color_row, text="选择颜色", command=self._pick_color,
                  bg=INPUT_BG, fg=TEXT_MAIN, activebackground=CARD_BG,
                  activeforeground=TEXT_MAIN, bd=0, relief="flat",
                  font=ui_font(FS_SM), padx=8, pady=3,
                  cursor="hand2").pack(side="left", padx=(8, 0))

        # 底部按钮已在上方创建
        self._on_type_change()
        self._build_activity_tab()
        self._build_appearance_tab()
        self._build_dock_tab()
        self._show_tab(self.start_tab)

    # ---- 设置页签：条目设置 / 状态栏设置 / 外观 / 边缘吸附 ----
    def _show_tab(self, key):
        if key not in ("entries", "activity", "appearance", "dock"):
            key = "entries"
        self._active_tab = key
        self.entries_tab.pack_forget()
        self.activity_tab.pack_forget()
        self.appearance_tab.pack_forget()
        self.dock_tab.pack_forget()
        if key == "entries":
            self.entries_tab.pack(fill="both", expand=True)
            self._stop_activity_status_poll()
        elif key == "activity":
            self.activity_tab.pack(fill="both", expand=True)
            self._start_activity_status_poll()
        elif key == "appearance":
            self.appearance_tab.pack(fill="both", expand=True)
            self._stop_activity_status_poll()
        else:
            self.dock_tab.pack(fill="both", expand=True)
            self._stop_activity_status_poll()
        for k, btn in self._tab_buttons.items():
            active = k == key
            try:
                btn.configure(bg=CARD_BG if active else BG,
                              fg=TEXT_MAIN if active else TEXT_SUB)
            except tk.TclError:
                pass

    # ---- 设置页签：边缘吸附 ----
    @staticmethod
    def _dock_edge_label(edge):
        return {"top": "顶部", "left": "左侧", "right": "右侧"}.get(edge, "不吸附")

    def _selected_dock_edge(self):
        label = self.var_dock_edge.get() if hasattr(self, "var_dock_edge") else "不吸附"
        for key, text in (("none", "不吸附"), ("top", "顶部"),
                          ("left", "左侧"), ("right", "右侧")):
            if text == label:
                return key
        return "none"

    @staticmethod
    def _dock_display_label(mode):
        return "自动半隐藏探头" if mode == DOCK_MODE_PROBE else "常驻灵动岛"

    def _selected_dock_display(self):
        label = self.var_dock_display.get() if hasattr(self, "var_dock_display") else "常驻灵动岛"
        return DOCK_MODE_PROBE if label == "自动半隐藏探头" else DOCK_MODE_ISLAND

    # ---- 设置页签：外观（经典哑光 / 液态玻璃 + 通透度实时预览） ----
    @staticmethod
    def _material_label(mode):
        return "液态玻璃（Liquid Glass）" if mode == MATERIAL_LIQUID else "经典哑光"

    def _selected_material(self):
        label = self.var_material_label.get() if hasattr(self, "var_material_label") else "液态玻璃（Liquid Glass）"
        return MATERIAL_MATTE if label == "经典哑光" else MATERIAL_LIQUID

    def _glass_slider_x(self, op):
        w = int(self.scale_glass.winfo_width() or 300)
        pad = 10.0
        frac = (max(GLASS_OPACITY_MIN, min(GLASS_OPACITY_MAX, float(op))) - GLASS_OPACITY_MIN) / float(
            GLASS_OPACITY_MAX - GLASS_OPACITY_MIN)
        return pad + frac * max(1.0, w - 2 * pad)

    def _draw_glass_slider(self):
        """自绘深色液态玻璃通透度滑块（深色底 + 亮蓝已选轨道 + 冷白圆形滑块）。"""
        c = getattr(self, "scale_glass", None)
        if c is None:
            return
        try:
            w = max(120, int(c.winfo_width() or 300))
            h = 26
            c.delete("all")
            x0, x1, y = 10.0, w - 10.0, h / 2.0
            c.create_line(x0, y, x1, y, fill="#2b3444", width=6, capstyle="round")
            try:
                op = float(self.var_glass_opacity.get())
            except Exception:
                op = float(self._orig_opacity)
            xk = self._glass_slider_x(op)
            c.create_line(x0, y, xk, y, fill="#57a7ff", width=6, capstyle="round")
            c.create_oval(xk - 7, y - 7, xk + 7, y + 7,
                          fill="#eaf4ff", outline="#3b82f6", width=2)
        except Exception:
            pass

    def _on_glass_slider(self, e):
        try:
            w = max(120, int(self.scale_glass.winfo_width() or 300))
            pad = 10.0
            x = max(pad, min(w - pad, float(e.x)))
            frac = (x - pad) / max(1.0, w - 2 * pad)
            op = int(round(GLASS_OPACITY_MIN + frac * (GLASS_OPACITY_MAX - GLASS_OPACITY_MIN)))
            op = max(GLASS_OPACITY_MIN, min(GLASS_OPACITY_MAX, op))
            self.var_glass_opacity.set(op)
            self._preview_appearance()
        except Exception:
            pass

    def _preview_appearance(self, _val=None):
        """外观页实时预览：切换材质 / 拖动通透度滑块立即反映在主窗口与吸附预览条。"""
        try:
            op = int(round(float(self.var_glass_opacity.get())))
        except Exception:
            op = int(self._orig_opacity)
        try:
            self.lbl_glass_value.configure(text="%d%%" % op)
        except Exception:
            pass
        self._draw_glass_slider()
        self._appearance_dirty = True
        if hasattr(self.app, "apply_appearance"):
            try:
                self.app.apply_appearance(self._selected_material(), op, persist=False)
            except Exception:
                pass

    def _build_appearance_tab(self):
        parent = self.appearance_tab
        tk.Label(parent,
                 text="液态玻璃（Liquid Glass）基于 Win32 DWM Acrylic 实时虚化桌面背景，采用极深黑曜石蓝黑底色（#0a0d13~#0d1118）与内部卡片 #111620，\n"
                      "仅靠外圈 1px 锐利切面高光棱线（左上角约 45% 冷白平滑衰减到暗灰）与卡片顶部约 14% 冷白微光顶线撑起黑水晶质感，不铺灰白雾层；\n"
                      "前景白色标题、OLED 发光圆环与蓝色光条始终 100% 锐利高亮。拖拽 / 八方向缩放 / 140ms 滑出动画期间自动暂停 Acrylic 并保持平滑半透明。",
                 bg=BG, fg=TEXT_DIM, font=ui_font(FS_SM), justify="left",
                 wraplength=676).pack(anchor="w", padx=14, pady=(10, 6))

        box = tk.Frame(parent, bg=CARD_BG, highlightthickness=1,
                       highlightbackground=BORDER)
        box.pack(fill="x", padx=14, pady=(8, 8))

        row = tk.Frame(box, bg=CARD_BG)
        row.pack(fill="x", padx=16, pady=(14, 8))
        tk.Label(row, text="界面材质", bg=CARD_BG, fg=TEXT_MAIN,
                 font=ui_font(FS_MD, bold=True)).pack(side="left", padx=(0, 18))
        self.var_material_label = tk.StringVar(value=self._material_label(self._orig_material))
        for _mode, label in ((MATERIAL_LIQUID, "液态玻璃（Liquid Glass）"),
                             (MATERIAL_MATTE, "经典哑光")):
            tk.Radiobutton(row, text=label, variable=self.var_material_label, value=label,
                           command=self._preview_appearance,
                           bg=CARD_BG, fg=TEXT_MAIN, selectcolor="#2f5fa8",
                           activebackground=CARD_BG, activeforeground=TEXT_MAIN,
                           font=ui_font(FS_MD), bd=0, highlightthickness=0,
                           cursor="hand2").pack(side="left", padx=(0, 18))
        tk.Label(row, text="经典哑光可一键无损还原原外观",
                 bg=CARD_BG, fg=TEXT_DIM, font=ui_font(FS_SM)).pack(side="left")

        row2 = tk.Frame(box, bg=CARD_BG)
        row2.pack(fill="x", padx=16, pady=(6, 14))
        tk.Label(row2, text="玻璃通透度", bg=CARD_BG, fg=TEXT_MAIN,
                 font=ui_font(FS_MD, bold=True)).pack(side="left", padx=(0, 18))
        self.var_glass_opacity = tk.IntVar(value=int(self._orig_opacity))
        self.scale_glass = tk.Canvas(row2, width=300, height=26, bg=CARD_BG,
                                     highlightthickness=0, bd=0, cursor="hand2")
        self.scale_glass.pack(side="left")
        self.scale_glass.bind("<ButtonPress-1>", self._on_glass_slider)
        self.scale_glass.bind("<B1-Motion>", self._on_glass_slider)
        self.scale_glass.bind("<Configure>", lambda _e: self._draw_glass_slider())
        self._draw_glass_slider()
        self.lbl_glass_value = tk.Label(row2, text="%d%%" % int(self._orig_opacity),
                                        bg=CARD_BG, fg="#9ad8ff",
                                        font=ui_font(FS_MD, bold=True), width=5)
        self.lbl_glass_value.pack(side="left", padx=(10, 0))
        tk.Label(row2, text="75% 更通透 · 93% 默认 · 98% 更沉稳",
                 bg=CARD_BG, fg=TEXT_DIM, font=ui_font(FS_SM)).pack(side="left", padx=(10, 0))

        tips = tk.Frame(parent, bg=BG)
        tips.pack(fill="x", padx=14, pady=(8, 0))
        for title, desc in (
            ("Acrylic", "优先调用 user32.SetWindowCompositionAttribute（ACCENT_ENABLE_ACRYLICBLURBEHIND）"
                        " + 极深纯黑蓝 #080b10 高不透明熏黑 tint；不支持时优雅降级为半透明黑曜石玻璃"),
            ("高光棱边", "外圈 1px 锐利切面棱线：左上角约 45% 冷白沿顶边平滑衰减，两侧与底边收暗为暗灰；"
                        "已彻底移除顶部大面积灰白反光雾层（≤1.5% 或 0）"),
            ("悬浮卡片", "内部卡片底色压深至 #111620（悬停 #151d2a、offline #0b0f16），边框压暗为 #1b2532，"
                        "仅顶部保留 1px 约 14% 冷白微光反光线，OLED 发光元件保持 100% 鲜亮"),
        ):
            line = tk.Frame(tips, bg=BG)
            line.pack(fill="x", pady=4)
            tk.Label(line, text=title, bg=BG, fg=TEXT_MAIN, width=10, anchor="w",
                     font=ui_font(FS_MD, bold=True)).pack(side="left")
            tk.Label(line, text=desc, bg=BG, fg=TEXT_SUB, anchor="w",
                     wraplength=580, justify="left",
                     font=ui_font(FS_SM)).pack(side="left")

    def _build_dock_tab(self):
        parent = self.dock_tab
        tk.Label(parent,
                 text="拖拽仪表盘靠近当前显示器顶 / 左 / 右边 ≤24px 立即磁吸贴边并亮起提示光带，沿边可滑动；向内拖离 >36px 才挣脱。\n"
                      "松手进入吸附态（自动置顶）；展开 / 收起采用 140ms cubic ease-out 抽屉滑出动画，展开态拖离 >36px 自动脱离并恢复原置顶与窗口尺寸。\n"
                      "常驻模式：悬停灵动岛 180ms 展开、移开 350ms 收回；半隐藏探头模式：平时仅露 10px 探头边，停留 100ms 滑出灵动岛，再停 240ms 或单击展开。",
                 bg=BG, fg=TEXT_DIM, font=ui_font(FS_SM), justify="left",
                 wraplength=676).pack(anchor="w", padx=14, pady=(8, 4))

        box = tk.Frame(parent, bg=CARD_BG, highlightthickness=1,
                       highlightbackground=BORDER)
        box.pack(fill="x", padx=14, pady=(8, 8))
        row = tk.Frame(box, bg=CARD_BG)
        row.pack(fill="x", padx=16, pady=(14, 8))
        tk.Label(row, text="边缘吸附", bg=CARD_BG, fg=TEXT_MAIN,
                 font=ui_font(FS_MD, bold=True)).pack(side="left", padx=(0, 18))
        self.var_dock_edge = tk.StringVar(
            value=self._dock_edge_label(getattr(self.app, "dock_edge", "none")))
        for _key, label in (("none", "不吸附"), ("top", "顶部"),
                            ("left", "左侧"), ("right", "右侧")):
            tk.Radiobutton(row, text=label, variable=self.var_dock_edge, value=label,
                           bg=CARD_BG, fg=TEXT_MAIN, selectcolor=INPUT_BG,
                           activebackground=CARD_BG, activeforeground=TEXT_MAIN,
                           font=ui_font(FS_MD), bd=0, highlightthickness=0,
                           cursor="hand2").pack(side="left", padx=(0, 16))
        row2 = tk.Frame(box, bg=CARD_BG)
        row2.pack(fill="x", padx=16, pady=(4, 6))
        self.var_dock_auto = tk.BooleanVar(
            value=bool(getattr(self.app, "dock_auto_snap", True)))
        tk.Checkbutton(row2, text="拖动到屏幕边缘自动吸附", variable=self.var_dock_auto,
                       bg=CARD_BG, fg=TEXT_MAIN, selectcolor=INPUT_BG,
                       activebackground=CARD_BG, activeforeground=TEXT_MAIN,
                       font=ui_font(FS_MD), bd=0, highlightthickness=0,
                       cursor="hand2").pack(side="left")
        tk.Label(row2, text="关闭后仅可通过上方「边缘吸附」手动切换",
                 bg=CARD_BG, fg=TEXT_DIM, font=ui_font(FS_SM)).pack(side="left", padx=(12, 0))
        row3 = tk.Frame(box, bg=CARD_BG)
        row3.pack(fill="x", padx=16, pady=(4, 12))
        tk.Label(row3, text="展示模式", bg=CARD_BG, fg=TEXT_MAIN,
                 font=ui_font(FS_MD, bold=True)).pack(side="left", padx=(0, 18))
        self.var_dock_display = tk.StringVar(
            value=self._dock_display_label(getattr(self.app, "dock_display_mode", DOCK_MODE_ISLAND)))
        for _key, label in ((DOCK_MODE_ISLAND, "常驻灵动岛"),
                            (DOCK_MODE_PROBE, "自动半隐藏探头")):
            tk.Radiobutton(row3, text=label, variable=self.var_dock_display, value=label,
                           bg=CARD_BG, fg=TEXT_MAIN, selectcolor=INPUT_BG,
                           activebackground=CARD_BG, activeforeground=TEXT_MAIN,
                           font=ui_font(FS_MD), bd=0, highlightthickness=0,
                           cursor="hand2").pack(side="left", padx=(0, 16))
        tk.Label(row3, text="探头仅露 10px，不遮挡浏览器标签栏 / 滚动条",
                 bg=CARD_BG, fg=TEXT_DIM, font=ui_font(FS_SM)).pack(side="left", padx=(4, 0))

        tips = tk.Frame(parent, bg=BG)
        tips.pack(fill="x", padx=14, pady=(4, 0))
        for title, desc in (
            ("磁吸阻力", "拖近边缘 ≤24px 自动贴边并亮起提示光带，可沿边滑动；向内拖离 >36px 才挣脱熄灭"),
            ("抽屉动画", "140ms cubic ease-out 滑出 / 收回，仅单次设置目标尺寸并通过坐标 + 透明度过渡"),
            ("半隐藏探头", "平时仅露 10px 柔和探头边并保留活跃绿光辉晕；触碰 100ms 滑出灵动岛，停留 240ms 或单击展开"),
            ("防误触保护", "打开设置 / 编辑弹窗、拖拽或缩放期间锁定展开态；动画中快速移入 / 移出可安全反向过渡"),
        ):
            line = tk.Frame(tips, bg=BG)
            line.pack(fill="x", pady=4)
            tk.Label(line, text=title, bg=BG, fg=TEXT_MAIN, width=12, anchor="w",
                     font=ui_font(FS_MD, bold=True)).pack(side="left")
            tk.Label(line, text=desc, bg=BG, fg=TEXT_SUB, anchor="w",
                     font=ui_font(FS_SM)).pack(side="left")

    def _build_activity_tab(self):
        parent = self.activity_tab
        tk.Label(parent,
                 text="状态栏配置：进程名与窗口标题关键词均用逗号分隔、忽略大小写；留空表示停用对应检测方式。\n"
                      "提示：任务管理器「详细信息」可查看真实进程名；窗口标题关键词按包含匹配，适合 Electron / 浏览器 PWA 客户端。",
                 bg=BG, fg=TEXT_DIM, font=ui_font(FS_SM), justify="left",
                 wraplength=676).pack(anchor="w", padx=14, pady=(10, 6))
        grid = tk.Frame(parent, bg=BG)
        grid.pack(fill="both", expand=True, padx=14, pady=(0, 8))
        headers = ("工具", "当前探测状态",
                   "进程名（如 TRAE.exe）", "窗口标题关键词（如 trae, gemini）")
        for col, text in enumerate(headers):
            tk.Label(grid, text=text, bg=BG, fg=TEXT_SUB, font=ui_font(FS_SM),
                     anchor="w").grid(row=0, column=col, sticky="w",
                                      padx=(0, 8), pady=(0, 4))
        grid.grid_columnconfigure(0, minsize=82)
        grid.grid_columnconfigure(1, minsize=176)
        grid.grid_columnconfigure(2, weight=1, minsize=150)
        grid.grid_columnconfigure(3, weight=1, minsize=150)
        if hasattr(self.app, "activity_rules"):
            rules = self.app.activity_rules()
        else:
            rules = resolve_activity_rules(
                (getattr(self.app, "data", None) or {}).get("activity_rules"))
        for idx, name in enumerate(ACTIVITY_NAMES):
            row = idx + 1
            tk.Label(grid, text=name, bg=BG, fg=TEXT_MAIN, font=ui_font(FS_MD, bold=True),
                     anchor="w").grid(row=row, column=0, sticky="w",
                                      padx=(0, 8), pady=6)
            status_cell = tk.Frame(grid, bg=BG)
            status_cell.grid(row=row, column=1, sticky="w", padx=(0, 8), pady=6)
            dot = tk.Label(status_cell, text="●", bg=BG, fg="#566070",
                           font=ui_font(FS_SM))
            dot.pack(side="left")
            status = tk.Label(status_cell, text="检测中…", bg=BG, fg=TEXT_DIM,
                              font=ui_font(FS_SM), anchor="w")
            status.pack(side="left", padx=(4, 0))
            self._activity_status_dots[name] = dot
            self._activity_status_labels[name] = status
            cfg = rules.get(name, {})
            pv = tk.StringVar(value=cfg.get("process_names", ""))
            wv = tk.StringVar(value=cfg.get("window_keywords", ""))
            self._activity_vars[name] = {"process_names": pv,
                                         "window_keywords": wv}
            self._entry(grid, pv, width=18).grid(row=row, column=2, sticky="ew",
                                                 padx=(0, 8), pady=6)
            self._entry(grid, wv, width=18).grid(row=row, column=3, sticky="ew",
                                                 pady=6)

    def _start_activity_status_poll(self):
        self._stop_activity_status_poll()
        self._refresh_activity_status()
        try:
            self._status_after_id = self.after(1000, self._poll_activity_status)
        except tk.TclError:
            self._status_after_id = None

    def _poll_activity_status(self):
        self._status_after_id = None
        if self._active_tab != "activity":
            return
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        self._refresh_activity_status()
        try:
            self._status_after_id = self.after(1000, self._poll_activity_status)
        except tk.TclError:
            self._status_after_id = None

    def _stop_activity_status_poll(self):
        if self._status_after_id:
            try:
                self.after_cancel(self._status_after_id)
            except Exception:
                pass
            self._status_after_id = None

    def _refresh_activity_status(self):
        details = getattr(self.app, "_activity_detail", {}) or {}
        states = getattr(self.app, "_activity", {}) or {}
        for name in ACTIVITY_NAMES:
            rec = details.get(name) or {}
            state = rec.get("state")
            if state not in ACTIVITY_STATES:
                cached = states.get(name)
                if cached in ACTIVITY_STATES:
                    state = cached
                elif rec.get("active") or cached is True:
                    state = "working"
                else:
                    state = "offline"
            if state == "working":
                dot_col, state_txt, text_col = "#4ade80", "工作中", "#e2e8f0"
                extra = ""
            elif state == "idle":
                dot_col, state_txt, text_col = "#94a3b8", "已打开待命", "#cbd5e1"
                extra = rec.get("detail") or "命中进程 / 窗口"
            else:
                dot_col, state_txt, text_col = "#566070", "未打开", TEXT_DIM
                extra = ""
            if extra:
                if len(extra) > 22:
                    extra = extra[:21] + "…"
                text = "%s · %s" % (state_txt, extra)
            else:
                text = state_txt
            dot = self._activity_status_dots.get(name)
            lbl = self._activity_status_labels.get(name)
            try:
                if dot and dot.winfo_exists():
                    dot.configure(fg=dot_col)
                if lbl and lbl.winfo_exists():
                    lbl.configure(text=text, fg=text_col)
            except tk.TclError:
                pass

    def _collect_activity_rules(self):
        rules = {}
        for name in ACTIVITY_NAMES:
            vars_ = self._activity_vars.get(name) or {}
            pv = vars_.get("process_names")
            wv = vars_.get("window_keywords")
            rules[name] = {
                "process_names": pv.get().strip() if pv is not None else "",
                "window_keywords": wv.get().strip() if wv is not None else "",
            }
        return rules

    def _optmenu(self, parent, var, values, command=None):
        opts = list(values) or ["—"]
        m = tk.OptionMenu(parent, var, *opts, command=command)
        m.configure(bg=INPUT_BG, fg=TEXT_MAIN, activebackground=CARD_BG,
                    activeforeground=TEXT_MAIN, bd=0, relief="flat",
                    highlightthickness=0, font=ui_font(FS_MD),
                    indicatoron=False, padx=8, pady=2)
        m["menu"].configure(bg=CARD_BG, fg=TEXT_MAIN,
                            activebackground=ACCENT,
                            activeforeground="#ffffff", font=ui_font(FS_MD))
        return m

    def _entry(self, parent, var, width=18):
        e = tk.Entry(parent, textvariable=var, bg=INPUT_BG, fg=TEXT_MAIN,
                     insertbackground=TEXT_MAIN, bd=0, relief="flat",
                     highlightthickness=1, highlightbackground=BORDER,
                     highlightcolor=ACCENT, font=ui_font(FS_MD), width=width)
        return e

    # ---- 表单 ----
    def _on_type_change(self):
        for frame in (self.cycle_frame, self.deadline_frame, self.live_frame):
            frame.grid_forget()
        t = self.var_type.get()
        frame = {"cycle": self.cycle_frame,
                 "deadline": self.deadline_frame,
                 "live": self.live_frame}.get(t, self.cycle_frame)
        frame.grid(row=3, column=0, columnspan=2, sticky="ew")
        if t == "live":
            self._populate_match_menu()

    def _populate_match_menu(self):
        src = self._source_key_from_label(self.var_source_label.get())
        matches = (LIVE_SOURCES.get(src) or {}).get("matches", [])
        cur = self.var_match_label.get()
        menu = self.match_menu["menu"]
        menu.delete(0, "end")
        for key, txt in matches:
            menu.add_command(
                label=txt,
                command=lambda tt=txt: self.var_match_label.set(tt))
        if not any(txt == cur for _, txt in matches):
            self.var_match_label.set(matches[0][1] if matches else "")

    def _source_key_from_label(self, label):
        for key, val in LIVE_SOURCES.items():
            if val["label"] == label:
                return key
        return "codex"

    def _match_key_from_label(self, source, label):
        for key, txt in (LIVE_SOURCES.get(source) or {}).get("matches", []):
            if txt == label:
                return key
        return label

    def _fill_anchor(self):
        self.var_anchor.set(datetime.now().strftime("%Y-%m-%d %H:%M"))

    def _fill_start(self):
        self.var_start.set(datetime.now().strftime("%Y-%m-%d"))

    def _pick_color(self):
        rgb, hex_color = colorchooser.askcolor(color=self._color, parent=self)
        if hex_color:
            self._color = hex_color
            self._paint_swatch()

    def _paint_swatch(self):
        self.swatch.delete("all")
        self.swatch.create_rectangle(1, 1, 33, 21, fill=self._color, outline="")

    def _load(self):
        if not (0 <= self.current < len(self.working)):
            return
        it = self.working[self.current]
        self._loading = True
        self.var_name.set(it.get("name", ""))
        self.var_group.set(it.get("group", ""))
        self.var_type.set(it.get("type", "cycle"))
        v = it.get("cycle_value", 1)
        self.var_cycle_value.set(("%g" % v) if isinstance(v, (int, float)) else str(v))
        self.var_cycle_unit.set(it.get("cycle_unit", "天"))
        self.var_anchor.set(it.get("anchor", ""))
        self.var_start.set(it.get("start", ""))
        self.var_due.set(it.get("due", ""))
        src = it.get("source") or "codex"
        self.var_source_label.set(live_source_label(src))
        self._populate_match_menu()
        self.var_match_label.set(live_match_label(src, it.get("match")))
        self._color = it.get("color") or PALETTE[self.current % len(PALETTE)]
        self._paint_swatch()
        self._loading = False
        self._on_type_change()

    def _flush(self):
        if not (0 <= self.current < len(self.working)):
            return
        it = self.working[self.current]
        it["name"] = self.var_name.get().strip()
        it["group"] = self.var_group.get().strip()
        it["type"] = self.var_type.get()
        raw = self.var_cycle_value.get().strip()
        try:
            it["cycle_value"] = float(raw)
        except ValueError:
            it["cycle_value"] = raw
        it["cycle_unit"] = self.var_cycle_unit.get()
        it["anchor"] = self.var_anchor.get().strip()
        it["start"] = self.var_start.get().strip()
        it["due"] = self.var_due.get().strip()
        it["color"] = self._color
        if it["type"] == "live":
            src = self._source_key_from_label(self.var_source_label.get())
            it["source"] = src
            it["match"] = self._match_key_from_label(
                src, self.var_match_label.get().strip())
        # 按类型只保留必要字段，清理历史遗留的无关字段
        self.working[self.current] = clean_item(it)

    # ---- 列表 ----
    def _refresh_list(self):
        self._loading = True
        self.listbox.delete(0, "end")
        for i, it in enumerate(self.working):
            self.listbox.insert("end", "%d. %s" % (i + 1, it.get("name") or "未命名"))
        if 0 <= self.current < len(self.working):
            self.listbox.selection_set(self.current)
            self.listbox.see(self.current)
        self._loading = False

    def _sync_list_name(self):
        if self._loading or not (0 <= self.current < len(self.working)):
            return
        self._loading = True
        self.listbox.delete(self.current)
        self.listbox.insert(self.current,
                            "%d. %s" % (self.current + 1,
                                        self.var_name.get().strip() or "未命名"))
        self.listbox.selection_set(self.current)
        self._loading = False

    def _on_select(self, _event):
        if self._loading:
            return
        sel = self.listbox.curselection()
        if not sel:
            return
        new = int(sel[0])
        if new == self.current:
            return
        self._flush()
        self.current = new
        self._load()

    def _add(self):
        self._flush()
        now = datetime.now()
        item = {"name": "新条目", "type": "cycle", "cycle_value": 1,
                "cycle_unit": "天", "anchor": now.strftime("%Y-%m-%d %H:%M"),
                "start": now.strftime("%Y-%m-%d"),
                "due": (now + timedelta(days=30)).strftime("%Y-%m-%d"),
                "color": PALETTE[len(self.working) % len(PALETTE)]}
        self.working.append(item)
        self.current = len(self.working) - 1
        self._refresh_list()
        self._load()
        self.listbox.focus_set()

    def _delete(self):
        if not (0 <= self.current < len(self.working)):
            return
        name = self.working[self.current].get("name") or "未命名"
        if not messagebox.askyesno("删除条目", "确定删除「%s」？" % name, parent=self):
            return
        del self.working[self.current]
        self.current = min(self.current, len(self.working) - 1)
        if self.working:
            self.current = max(0, self.current)
        self._refresh_list()
        self._load()

    def _move(self, delta):
        i = self.current
        j = i + delta
        if not (0 <= i < len(self.working) and 0 <= j < len(self.working)):
            return
        self._flush()
        self.working[i], self.working[j] = self.working[j], self.working[i]
        self.current = j
        self._refresh_list()
        self._load()

    # ---- 保存 ----
    def _save(self):
        self._flush()
        errors = []
        for i, it in enumerate(self.working):
            tag = it.get("name") or ("第 %d 项" % (i + 1))
            if not it.get("name"):
                errors.append("%s：名称不能为空" % tag)
            if it.get("type") == "deadline":
                if parse_dt(it.get("due")) is None:
                    errors.append("%s：到期时间格式应为 YYYY-MM-DD HH:MM" % tag)
                if it.get("start") and parse_dt(it.get("start")) is None:
                    errors.append("%s：开始日期格式应为 YYYY-MM-DD" % tag)
            elif it.get("type") == "live":
                if not it.get("match"):
                    errors.append("%s：请选择要显示的额度项" % tag)
            else:
                v = cycle_value(it)
                if v is None or v <= 0:
                    errors.append("%s：周期必须是大于 0 的数字" % tag)
                if parse_dt(it.get("anchor")) is None:
                    errors.append("%s：重置时间格式应为 YYYY-MM-DD HH:MM" % tag)
        if errors:
            messagebox.showwarning("无法保存", "\n".join(errors[:6]), parent=self)
            return
        self.app.items = [clean_item(it) for it in self.working]
        if hasattr(self.app, "data"):
            self.app.data["activity_rules"] = self._collect_activity_rules()
        self.app.hover_index = None
        self.app.save_data()
        if hasattr(self.app, "_request_activity_probe"):
            self.app._activity_ts = 0.0
            self.app._request_activity_probe()
        self.app.redraw()
        self.app._refresh_live_now()
        dock_edge = self._selected_dock_edge()
        dock_auto = bool(self.var_dock_auto.get())
        dock_display = self._selected_dock_display()
        material = self._selected_material()
        try:
            glass_opacity = int(round(float(self.var_glass_opacity.get())))
        except Exception:
            glass_opacity = int(self._orig_opacity)
        self._saved = True
        self.destroy()
        if hasattr(self.app, "apply_dock_config"):
            self.app.apply_dock_config(dock_edge, dock_auto, dock_display)
        if hasattr(self.app, "apply_appearance"):
            self.app.apply_appearance(material, glass_opacity, persist=True)


# ---------------- 系统辅助 ----------------
def virtual_screen_bounds(root=None):
    """虚拟桌面范围（含所有显示器）：(vx, vy, vw, vh)。

    Windows 下优先用 GetSystemMetrics(76..79) 获取真实的虚拟桌面（Tk 的
    winfo_vroot* 在部分多屏/DPI 场景只返回主屏尺寸）；其它平台或失败时回退 Tk。
    """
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
        except tk.TclError:
            pass
        try:
            return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()
        except tk.TclError:
            pass
    return 0, 0, 1920, 1080


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


def monitor_rects_at(x, y, root=None):
    """返回屏幕坐标 (x, y) 所在显示器的边界：{"monitor": (l,t,r,b), "work": (l,t,r,b)}。

    通过 ctypes 调用 Win32 MonitorFromPoint(MONITOR_DEFAULTTONEAREST) + GetMonitorInfoW，
    同时取完整显示器 rcMonitor 与工作区 rcWork（排除任务栏），多显示器下准确吸附当前屏幕边缘。
    """
    if sys.platform == "win32":
        try:
            user32 = ctypes.windll.user32
            user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
            user32.MonitorFromPoint.restype = ctypes.c_void_p
            user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MONITORINFO)]
            user32.GetMonitorInfoW.restype = wintypes.BOOL
            hmon = user32.MonitorFromPoint(
                wintypes.POINT(int(round(x)), int(round(y))), 2)  # MONITOR_DEFAULTTONEAREST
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


class _ACCENTPOLICY(ctypes.Structure):
    _fields_ = [("AccentState", ctypes.c_int), ("AccentFlags", ctypes.c_int),
                ("GradientColor", ctypes.c_uint32), ("AnimationId", ctypes.c_int)]


class _WINCOMPATTRDATA(ctypes.Structure):
    _fields_ = [("Attribute", ctypes.c_int), ("Data", ctypes.c_void_p),
                ("SizeOfData", ctypes.c_size_t)]


def set_window_acrylic(root, enabled=True, tint_rgb=GLASS_TINT_RGB,
                       opacity=GLASS_OPACITY_DEFAULT):
    """Win32 DWM Acrylic 实时背景虚化开关；返回 API 是否调用成功。

    使用 user32.SetWindowCompositionAttribute(WCA_ACCENT_POLICY=19)：
      enabled=True  → ACCENT_ENABLE_ACRYLICBLURBEHIND(4)，极深纯黑蓝 #080b10 tint（ABGR）+ 高不透明 alpha
      enabled=False → ACCENT_DISABLED(0)，立即关闭高开销模糊（拖拽 / 缩放 / 动画期间使用）
    """
    if sys.platform != "win32":
        return False
    try:
        hwnd = _window_hwnd(root)
        if not hwnd:
            try:
                hwnd = int(root.winfo_id())
            except Exception:
                hwnd = 0
        if not hwnd:
            return False
        user32 = ctypes.windll.user32
        fn = getattr(user32, "SetWindowCompositionAttribute", None)
        if fn is None:
            return False
        fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(_WINCOMPATTRDATA)]
        fn.restype = ctypes.c_int
        if enabled:
            r, g, b = tint_rgb
            op = max(GLASS_OPACITY_MIN, min(GLASS_OPACITY_MAX, int(round(opacity))))
            alpha = int(round(op / 100.0 * 255.0))
            color = ((alpha & 0xFF) << 24) | ((b & 0xFF) << 16) | ((g & 0xFF) << 8) | (r & 0xFF)
            policy = _ACCENTPOLICY(4, 2, color, 0)   # ACCENT_ENABLE_ACRYLICBLURBEHIND
        else:
            policy = _ACCENTPOLICY(0, 0, 0, 0)       # ACCENT_DISABLED
        data = _WINCOMPATTRDATA(19, ctypes.addressof(policy), ctypes.sizeof(policy))
        res = fn(ctypes.c_void_p(int(hwnd)), ctypes.byref(data))
        return bool(res)
    except Exception:
        return False


def _set_dwm_corner_pref(hwnd, pref):
    """设置 Windows 11 DWM 窗口圆角偏好：2=ROUND，1=DONOTROUND。"""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        val = ctypes.c_int(int(pref))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(int(hwnd)), 33, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


def apply_window_region(root, edge=None, width=None, height=None):
    """设置无边框窗口裁剪区域。

    edge 为 top/left/right 时代表预览条形态：贴屏侧保持直角齐平，仅向内侧两角做 12px 圆角；
    edge 为 None 时清除裁剪区域并恢复 Windows 11 四角圆角。
    """
    if sys.platform != "win32":
        return
    try:
        hwnd = _window_hwnd(root)
        if not hwnd:
            try:
                hwnd = int(root.winfo_id())
            except Exception:
                hwnd = 0
        if not hwnd:
            return
        user32 = ctypes.windll.user32
        user32.SetWindowRgn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL]
        user32.SetWindowRgn.restype = ctypes.c_int
        if not edge or edge not in DOCK_EDGES:
            _set_dwm_corner_pref(hwnd, 2)
            user32.SetWindowRgn(ctypes.c_void_p(hwnd), None, True)
            return
        w = int(width or max(1, root.winfo_width()))
        h = int(height or max(1, root.winfo_height()))
        pts = _peek_shape_points(w, h, edge, PEEK_RADIUS, steps=10)
        arr_type = wintypes.POINT * len(pts)
        arr = arr_type(*[wintypes.POINT(int(round(px)), int(round(py))) for px, py in pts])
        gdi32 = ctypes.windll.gdi32
        gdi32.CreatePolygonRgn.argtypes = [ctypes.POINTER(wintypes.POINT), ctypes.c_int, ctypes.c_int]
        gdi32.CreatePolygonRgn.restype = ctypes.c_void_p
        hrgn = gdi32.CreatePolygonRgn(arr, len(pts), 2)  # WINDING
        if hrgn:
            _set_dwm_corner_pref(hwnd, 1)
            # SetWindowRgn 成功后区域归系统所有，不可再 DeleteObject
            user32.SetWindowRgn(ctypes.c_void_p(hwnd), ctypes.c_void_p(hrgn), True)
    except Exception:
        pass


ICON_FILE = os.path.join(APP_DIR, "app.ico")
_ICON_HICONS = None


def _window_hwnd(win):
    """取 Tk 顶层窗口对应的 Win32 窗口句柄（优先 wm_frame 包装窗口）。"""
    if sys.platform != "win32":
        return 0
    try:
        frame = win.wm_frame()
        if frame:
            hwnd = int(str(frame), 16)
            if hwnd:
                return hwnd
    except Exception:
        pass
    try:
        user32 = ctypes.windll.user32
        return int(user32.GetParent(win.winfo_id()) or win.winfo_id())
    except Exception:
        return 0


def _apply_exe_icon(win):
    """PyInstaller 打包态：从 exe 内嵌图标资源提取并设置为窗口 / 任务栏图标。"""
    global _ICON_HICONS
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return
    hwnd = _window_hwnd(win)
    if not hwnd:
        return
    if _ICON_HICONS is None:
        shell32 = ctypes.windll.shell32
        try:
            shell32.ExtractIconExW.argtypes = [
                ctypes.c_wchar_p, ctypes.c_int,
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint]
            shell32.ExtractIconExW.restype = ctypes.c_uint
        except Exception:
            pass
        big, small = ctypes.c_void_p(), ctypes.c_void_p()
        count = shell32.ExtractIconExW(sys.executable, 0, ctypes.byref(big),
                                       ctypes.byref(small), 1)
        _ICON_HICONS = (big.value or 0, small.value or 0) if count else ()
    if not _ICON_HICONS:
        return
    big_h, small_h = _ICON_HICONS
    user32 = ctypes.windll.user32
    try:
        user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                        ctypes.c_size_t, ctypes.c_ssize_t]
        user32.SendMessageW.restype = ctypes.c_ssize_t
    except Exception:
        pass
    WM_SETICON, ICON_BIG, ICON_SMALL = 0x0080, 1, 0
    if big_h:
        user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, big_h)
    if small_h:
        user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, small_h)


def set_window_icon(win):
    """设置窗口与任务栏图标：源码态加载同目录 app.ico，打包态用 exe 内嵌图标；失败静默忽略。"""
    if sys.platform != "win32":
        return
    try:
        if os.path.exists(ICON_FILE):
            win.iconbitmap(default=ICON_FILE)
            return
        if getattr(sys, "frozen", False):
            _apply_exe_icon(win)
    except Exception:
        pass


def apply_round_corners(root, pref=2):
    """Windows 11 无边框窗口圆角（失败则忽略）。pref: 2=ROUND，1=DONOTROUND。"""
    if sys.platform != "win32":
        return
    try:
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        if not hwnd:
            hwnd = root.winfo_id()
        pref_c = ctypes.c_int(int(pref))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 33, ctypes.byref(pref_c), ctypes.sizeof(pref_c))
    except Exception:
        pass


def enable_dpi_awareness():
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def load_data():
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {}


def main():
    enable_dpi_awareness()
    root = tk.Tk()
    root.title("仪表盘")
    TimerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
