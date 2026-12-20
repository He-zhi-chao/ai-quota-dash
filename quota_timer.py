# -*- coding: utf-8 -*-
"""仪表盘 —— AI 工具实时状态与额度看板悬浮窗

展示各 AI 工具实时活跃状态、额度重置 / 续费 / 到期时间与峰谷价格提醒。
所有条目均可在界面内编辑，数据保存在同目录 data.json。
"""

import calendar
import copy
import ctypes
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
    # Pillow 为可选增强：存在时用 4× 超采样绘制平滑同心环；未安装则自动降级为原生 create_arc
    from PIL import Image, ImageDraw, ImageTk
    HAS_PIL = True
except Exception:
    Image = ImageDraw = ImageTk = None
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
CARD_BORDER = "#272e38"
TRACK_BG = "#2d3540"
TEXT_MAIN = "#e8edf3"
TEXT_SUB = "#8b949e"
TEXT_DIM = "#6b7480"
GREEN = "#3fb950"
YELLOW = "#d29922"
ORANGE = "#f0883e"
RED = "#f85149"
SAFE_BAR = "#4b92b8"    # 底部条形图“>7 天”进度条：柔和低饱和蓝青，避免与同心环抢视觉
SAFE_TEXT = "#6ea8cc"   # 底部条形图“>7 天”右侧剩余天数文字（略亮于条形，更易读）
ACCENT = "#4c8dff"
BORDER = "#2a3038"
INPUT_BG = "#242a34"

FONT = "Microsoft YaHei UI"
FONT_MONO = "Consolas"
FONT_SYM = "Segoe UI Symbol"

WIN_W = 476            # 默认窗口宽度：顶部 6 个活跃胶囊单行排开
WIN_MIN_W = 360        # 拖拽调宽下限
WIN_MAX_W = 720        # 拖拽调宽上限
RESIZE_EDGE = 5        # 左 / 右边缘拖拽热区宽度（右下角另有 12×12 角区）
HEADER_H = 42
BODY_H = 540
CARD_H = 66
GAP = 8
PAD_X = 12
SUB_ROW_H = 40      # 横向大卡片内每条额度的行高（两行文字 + 细进度条）
GROUP_HEAD_H = 28   # 横向大卡片标题区高度
GROUP_PAD = 6
ACTIVITY_H = 24     # 顶部活跃状态胶囊高度
ACTIVITY_GAP = 6    # 胶囊间距

# 底部统一条形区（Token Plan + 订阅到期）：单行文字 + 1~3 行等比例时间条（1 行 = 30 天）
BAR_ROW_GAP = 5
BAR_TEXT_CY = 13      # 文字行中心距行顶
BAR_BARS_TOP = 23     # 条形区距行顶
BAR_BOTTOM_PAD = 7

# 第二层：三大主力（Codex / Antigravity / ZCode）三列等宽双同心环卡片（列宽随窗口自适应）
RING_ORDER = ("Codex", "Antigravity", "ZCode")
RING_COL_GAP = 10
RING_CARD_H = 138
RING_OUTER_D = 68      # 外环：5 小时窗口额度
RING_OUTER_W = 6
RING_INNER_D = 48      # 内环：周 / 月度额度
RING_INNER_W = 5
RING_IMG_SIZE = 76     # Pillow 图像画布（外环 68 + 4px 透明边距，便于抗锯齿）
RING_SS = 4            # Pillow 4× 超采样
RING_PHOTO_CACHE_MAX = 48
RING_CY = 62           # 圆心距卡片顶部
RING_LINE1_Y = 111     # 第一行 5h 倒计时
RING_LINE2_Y = 125     # 第二行 周/月 倒计时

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
    """额度健康度统一配色：剩余 ≤10% 或已到期红色，≤30% 黄色，其余绿色。"""
    if ratio is None:
        return TEXT_DIM
    if remaining is not None and remaining <= 0:
        return RED
    if ratio <= 0.10:
        return RED
    if ratio <= 0.30:
        return YELLOW
    return GREEN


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
        return (False, "5折", GREEN, "DeepSeek 周末全天 5 折")
    if 9 * 60 <= hm < 12 * 60:
        return (True, "高峰", RED, "DeepSeek 高峰 2× · 12:00 结束")
    if 14 * 60 <= hm < 18 * 60:
        return (True, "高峰", RED, "DeepSeek 高峰 2× · 18:00 结束")
    if hm < 9 * 60:
        return (False, "5折", GREEN, "DeepSeek 低谷 5 折 · 09:00 进入高峰")
    if hm < 14 * 60:
        return (False, "5折", GREEN, "DeepSeek 低谷 5 折 · 14:00 进入高峰")
    # 工作日 18:00 之后：下一个高峰在下一个工作日 09:00
    if wd == 4:  # 周五
        tip = "DeepSeek 低谷 5 折 · 下周一 09:00 进入高峰"
    else:
        tip = "DeepSeek 低谷 5 折 · 明天 09:00 进入高峰"
    return (False, "5折", GREEN, tip)


def days_bar_color(remaining):
    """底部统一条形图按“绝对剩余天数”分档着色（不再按比例）。

    >7 天：柔和蓝青 SAFE_BAR；≤7 天：黄；≤3 天：橙；≤1 天或已到期：红。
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
    """底部条形图右侧剩余天数文字配色：安全档用略亮的 SAFE_TEXT，预警档与条形同色。"""
    if remaining is None:
        return TEXT_DIM
    days = remaining / 86400.0
    if remaining <= 0 or days <= 1:
        return RED
    if days <= 3:
        return ORANGE
    if days <= 7:
        return YELLOW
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
def draw_ring_pair_pil(outer_ratio, inner_ratio):
    """用 Pillow 4× 超采样绘制透明底的双同心环 RGBA 图；未安装 Pillow 返回 None。

    外环：5 小时窗口额度（直径 68、线宽 6）；内环：周/月度额度（直径 48、线宽 5）。
    轨道底色 TRACK_BG，进度颜色统一按剩余额度健康度（>30% 绿 / ≤30% 黄 / ≤10% 红）。
    """
    if not HAS_PIL:
        return None
    size = RING_IMG_SIZE
    ss = RING_SS
    big = size * ss
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    c = big / 2.0

    def ring(radius, width, ratio, color):
        w = int(round(width * ss))
        r = radius * ss
        box = (c - r, c - r, c + r, c + r)
        draw.ellipse(box, outline=TRACK_BG, width=w)
        if not isinstance(ratio, (int, float)):
            return
        ratio = max(0.0, min(1.0, float(ratio)))
        if ratio <= 0.001:
            return  # 0%：只保留底轨，不画残点
        if ratio >= 0.999:
            draw.ellipse(box, outline=color, width=w)
            return
        start = -90.0                       # 12 点钟方向起笔
        end = start + 360.0 * ratio         # PIL 角度顺时针增长
        draw.arc(box, start=start, end=end, fill=color, width=w)
        # 圆头端帽：起笔点 + 终点（Pillow 弧线本身没有圆头）
        cap_r = w / 2.0
        mid_r = r - w / 2.0
        for ang in (start, end):
            rad = math.radians(ang)
            px = c + mid_r * math.cos(rad)
            py = c + mid_r * math.sin(rad)
            draw.ellipse((px - cap_r, py - cap_r, px + cap_r, py + cap_r), fill=color)

    ring(RING_OUTER_D / 2.0, RING_OUTER_W, outer_ratio, status_color(outer_ratio))
    ring(RING_INNER_D / 2.0, RING_INNER_W, inner_ratio, status_color(inner_ratio))
    return img.resize((size, size), Image.LANCZOS)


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
ACTIVITY_CACHE_SEC = 6          # 后台探针刷新间隔（主线程只读缓存）
ACTIVITY_TAIL_BYTES = 128 * 1024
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


def collect_activity(now=None):
    """探测 6 个 AI 工具是否正在工作（由后台线程调用，避免阻塞 Tk 主线程）。

    返回 {name: {"active": bool, "age": 秒|None, "basis": 依据说明}}；单个探针异常不影响其它探针。
    """
    now = time.time() if now is None else now
    out = {}
    for name, fn in _ACTIVITY_PROBES:
        try:
            out[name] = fn(now)
        except Exception as exc:  # 探针失败按待命处理
            out[name] = {"active": False, "age": None, "basis": "探测异常：%s" % exc}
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
        return (False, "周末全天 5 折", GREEN)
    if now.hour < GLM_PEAK_START_HOUR:
        return (False, "错峰 5 折 · %02d:00 开始" % GLM_PEAK_START_HOUR, GREEN)
    if now.weekday() == 4:
        return (False, "错峰 5 折 · 下周一 14:00", GREEN)
    return (False, "错峰 5 折 · 明天 14:00", GREEN)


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
        self.live_data = {}
        self.live_errors = {}
        self.live_stale = {}
        self.live_ok_time = {}
        self.live_busy = False
        self.live_queue = queue.Queue()
        self.live_updated = None
        self.live_timer = None
        self._reset_refreshed = set()
        # 窗口宽度：读取 data.json 的 window.width 并限制在 [360, 720]
        try:
            saved_w = int(self.data.get("window", {}).get("width", WIN_W))
        except (TypeError, ValueError):
            saved_w = WIN_W
        self.win_w = max(WIN_MIN_W, min(WIN_MAX_W, saved_w))
        self._resizing = None           # 正在拖拽调宽：left / right / corner
        self._resize_start_w = self.win_w
        self._resize_start_x = 0
        self._resize_start_geo = (0, 0)
        self._canvas_cursor = ""
        # 旧版多余的 window.view 字段已废弃：直接忽略，保存时清除
        self._hit_regions = []          # [(x1, y1, x2, y2, 条目下标)]，支持三列并排卡片
        self._font_cache = {}
        self._ring_photos = {}          # Pillow 双同心环图像缓存（按数值变化复用）
        self._badge = None              # ZCode 错峰徽标区域 (x1, y1, x2, y2, 完整文案)
        self._badge_hover = False
        self._dsh_rect = None           # DSH 活跃胶囊区域 (x1, y1, x2, y2, 峰谷完整说明)
        self._dsh_hover = False
        self._cursor = None             # 画布坐标下的鼠标位置
        # 活跃状态：主线程只读缓存 self._activity，后台线程探测结果经队列回传
        self._activity = {name: False for name in ACTIVITY_NAMES}
        self._activity_detail = {}
        self._activity_ts = 0.0
        self._activity_busy = False
        self.activity_queue = queue.Queue()

        self._init_window()
        self._build_header()
        self._build_canvas()
        self._build_menu()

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

    def reset_window_pos(self):
        """重置窗口位置：回到主屏右上角。"""
        w = self.win_w
        h = self.root.winfo_height() or (HEADER_H if self.collapsed else 380)
        x = self.root.winfo_screenwidth() - w - 48
        y = 72
        x, y = self._clamp_to_screen(x, y, w, h)
        self.root.geometry("+%d+%d" % (x, y))
        self.save_window()

    def _init_window(self):
        root = self.root
        root.overrideredirect(True)
        root.attributes("-topmost", self.topmost)
        win = self.data.get("window", {})
        sw = root.winfo_screenwidth()
        w = self.win_w          # 已按 data.json 的 window.width 读取并夹取到 [360, 720]
        h = HEADER_H if self.collapsed else HEADER_H + BODY_H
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
                         font=(FONT, 10, "bold"))
        title.pack(side="left", padx=(14, 0))

        for txt, cmd in (("✕", self.quit_app),
                         ("—", self.toggle_fold),
                         ("⚙", self.open_editor)):
            btn = self._header_btn(hd, txt, cmd)
            btn.pack(side="right", padx=(0, RESIZE_EDGE), pady=6)

        for w in (hd, title):
            w.bind("<ButtonPress-1>", self._on_press)
            w.bind("<B1-Motion>", self._on_drag)
            w.bind("<ButtonRelease-1>", self._on_header_release)

        # 标题栏左右边缘拖拽调宽热区（不影响标题栏拖动移动窗口）
        grip_l = tk.Frame(hd, bg=HEADER_BG, cursor="size_we")
        grip_l.place(x=0, y=0, width=RESIZE_EDGE, relheight=1.0)
        grip_r = tk.Frame(hd, bg=HEADER_BG, cursor="size_we")
        grip_r.place(relx=1.0, x=-RESIZE_EDGE, y=0, width=RESIZE_EDGE, relheight=1.0)
        for grip, zone in ((grip_l, "left"), (grip_r, "right")):
            grip.bind("<ButtonPress-1>", lambda e, z=zone: self._start_resize(z, e))
            grip.bind("<B1-Motion>", self._on_drag)
            grip.bind("<ButtonRelease-1>", self._on_release)

        # 细分隔线
        tk.Frame(self.root, bg=BORDER, height=1).pack(fill="x", side="top")

    def _header_btn(self, parent, text, cmd):
        b = tk.Label(parent, text=text, bg=HEADER_BG, fg=TEXT_SUB,
                     font=(FONT_SYM, 12), cursor="hand2", padx=8, pady=3)
        b.bind("<Button-1>", lambda e: cmd())
        b.bind("<Enter>", lambda e: b.configure(fg=TEXT_MAIN, bg=CARD_BG))
        b.bind("<Leave>", lambda e: b.configure(fg=TEXT_SUB, bg=HEADER_BG))
        return b

    def _build_canvas(self):
        self.canvas = tk.Canvas(self.root, bg=BG, highlightthickness=0, bd=0)
        if not self.collapsed:
            self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-3>", self._on_right_click)
        self.root.bind("<MouseWheel>", self._on_wheel)

    def _build_menu(self):
        self.menu = tk.Menu(self.root, tearoff=0, bg=CARD_BG, fg=TEXT_MAIN,
                            activebackground=ACCENT, activeforeground="#ffffff",
                            bd=0, relief="flat", font=(FONT, 9))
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

    # ---- 实时活跃状态（后台线程探测，主线程只读缓存） ----
    def _probe_activity(self):
        """返回缓存的活跃状态 {名称: bool}；缓存过期时触发后台刷新，不在 UI 线程做 IO。"""
        if not self._activity_busy and time.time() - self._activity_ts >= ACTIVITY_CACHE_SEC:
            self._request_activity_probe()
        return self._activity

    def _request_activity_probe(self):
        if self._activity_busy:
            return
        self._activity_busy = True
        self._activity_ts = time.time()

        def worker():
            try:
                res = collect_activity()
            except Exception as exc:
                res = {name: {"active": False, "age": None,
                              "basis": "探测异常：%s" % exc} for name in ACTIVITY_NAMES}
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
        self._activity = {name: bool((latest.get(name) or {}).get("active"))
                          for name in ACTIVITY_NAMES}
        self._activity_ts = time.time()
        return True

    def _card_working(self, indices):
        """该卡片对应的软件是否正在工作（用于左侧绿色状态竖条）。"""
        activity = self._probe_activity()
        for i in indices:
            item = self.items[i]
            key = activity_key_for(item, (item.get("group") or "").strip())
            if key and activity.get(key):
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

    def _ring_photo(self, outer_ratio, inner_ratio):
        """取（或生成）Pillow 4× 超采样同心环 PhotoImage；不可用时返回 None。"""
        if not HAS_PIL:
            return None
        def rkey(v):
            return round(float(v), 3) if isinstance(v, (int, float)) else None
        key = (rkey(outer_ratio), rkey(inner_ratio),
               status_color(outer_ratio), status_color(inner_ratio))
        photo = self._ring_photos.get(key)
        if photo is not None:
            return photo
        img = draw_ring_pair_pil(outer_ratio, inner_ratio)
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

    def _draw_ring_line(self, c, lx, rx, y, label, value, color):
        c.create_text(lx, y, text=label, anchor="w", fill=TEXT_DIM, font=(FONT, 8))
        c.create_text(rx, y, text=value, anchor="e", fill=color,
                      font=(FONT_MONO, 8, "bold"))

    def _font_obj(self, spec):
        f = self._font_cache.get(spec)
        if f is None:
            f = tkfont.Font(root=self.root, font=spec)
            self._font_cache[spec] = f
        return f

    def _text_width(self, text, spec):
        return self._font_obj(spec).measure(text)

    def _draw_activity_bar(self, c, activity, y0, now=None):
        """顶部实时活跃状态栏：6 个软件胶囊，默认宽度单行排开，变窄时自动折行。

        DSH 胶囊内紧跟小一号峰谷角标：北京时间工作日 09:00–12:00 / 14:00–18:00 显示
        红色「高峰」（2× 价格），其余时段与周末显示绿色「5折」；悬停显示完整说明与下一切换时刻。
        """
        x, y = PAD_X, y0
        fnt = (FONT, 8, "bold")
        bfnt = (FONT, 7, "bold")
        _peak, dsh_badge, dsh_col, dsh_tip = deepseek_peak_state(now)
        for name in ACTIVITY_NAMES:
            active = bool(activity.get(name))
            name_w = self._text_width(name, fnt)
            extra_w = 0
            if name == "DSH":
                extra_w = 4 + self._text_width(dsh_badge, bfnt)
            w = name_w + 28 + extra_w
            if x + w > self.win_w - PAD_X and x > PAD_X:
                x = PAD_X
                y += ACTIVITY_H + ACTIVITY_GAP
            if active:
                fill, outline, dot, fg = "#152e21", "#2f8f53", "#4ade80", "#b9f6ca"
            else:
                fill, outline, dot, fg = "#1a1f27", "#252c36", "#3d4652", "#7b8592"
            round_rect(c, x, y, x + w, y + ACTIVITY_H, ACTIVITY_H / 2.0,
                       fill=fill, outline=outline, width=1)
            cy = y + ACTIVITY_H / 2.0
            c.create_oval(x + 9, cy - 3, x + 15, cy + 3, fill=dot, outline="")
            c.create_text(x + 20, cy, text=name, anchor="w", fill=fg, font=fnt)
            if name == "DSH":
                c.create_text(x + 20 + name_w + 4, cy, text=dsh_badge,
                              anchor="w", fill=dsh_col, font=bfnt)
                self._dsh_rect = (x, y, x + w, y + ACTIVITY_H, dsh_tip)
            x += w + ACTIVITY_GAP
        return y + ACTIVITY_H + 8

    def redraw(self):
        if self.collapsed:
            return
        c = self.canvas
        c.delete("all")
        now = datetime.now()
        self._hit_regions = []
        self._badge = None
        self._dsh_rect = None
        activity = self._probe_activity()

        # ① 第一层：顶部实时活跃状态栏
        y = self._draw_activity_bar(c, activity, GAP, now)

        # ② 第二层：三大主力双同心环横排区（Codex / Antigravity / ZCode）
        ring_groups, other_cards, bar_rows = self._split_items()
        if not self.items:
            c.create_text(self.win_w / 2, y + 70, text="暂无条目\n右键点击此处添加",
                          fill=TEXT_DIM, font=(FONT, 10), justify="center")
            y += 160
        if any(ring_groups.values()):
            y = self._draw_ring_row(c, ring_groups, now, y) + GAP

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
            y = self._draw_bars(c, bar_rows, now, y)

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

        content_h = max(y + 6, 120)
        c.configure(scrollregion=(0, 0, self.win_w, content_h))
        self._fit_height(content_h)
        try:
            view_h = max(0, (self.root.winfo_height() or 0) - HEADER_H - 1)
            if content_h <= view_h:
                c.yview_moveto(0)
        except tk.TclError:
            pass

    def _draw_ring_row(self, c, ring_groups, now, y):
        """第二层：Codex / Antigravity / ZCode 三列等宽双同心环卡片（列宽随窗口自适应）。"""
        total_w = self.win_w - 2 * PAD_X
        col_w = (total_w - 2 * RING_COL_GAP) / 3.0
        for col, key in enumerate(RING_ORDER):
            indices = ring_groups.get(key)
            if not indices:
                continue
            x1 = PAD_X + col * (col_w + RING_COL_GAP)
            self._draw_ring_card(c, key, indices, now, x1, y, col_w, RING_CARD_H)
            self._hit_regions.append((x1, y, x1 + col_w, y + RING_CARD_H, indices[0]))
        return y + RING_CARD_H

    def _draw_ring_card(self, c, key, indices, now, x1, y, width, height):
        """单列双同心环卡片：外环 5h、内环 周/月，圆心两行百分比 + 下方两行倒计时。"""
        x2 = x1 + width
        hovered = self.hover_index in indices
        working = self._card_working(indices)
        if working:
            bg, outline = "#1b2521", GREEN
        else:
            bg, outline = (CARD_HOVER if hovered else CARD_BG), CARD_BORDER
        round_rect(c, x1, y, x2, y + height, 12, fill=bg, outline=outline, width=1)

        short, long_ = self._ring_items(indices)
        short_slot = self._ring_slot(short, now) if short is not None else None
        long_slot = self._ring_slot(long_, now) if long_ is not None else None
        outer_ratio = short_slot["ratio"] if short_slot else None
        inner_ratio = long_slot["ratio"] if long_slot else None
        outer_col = status_color(outer_ratio) if outer_ratio is not None else TEXT_DIM
        inner_col = status_color(inner_ratio) if inner_ratio is not None else TEXT_DIM

        cx = x1 + width / 2.0
        cy = y + RING_CY
        photo = self._ring_photo(outer_ratio, inner_ratio)
        if photo is not None:
            # Pillow 4× 超采样平滑同心环（按数值缓存，倒计时每秒刷新时直接复用）
            c.create_image(cx, cy, image=photo, anchor="center")
        else:
            # 未安装 Pillow：降级为原生 create_arc
            def ring(r, w, ratio, col):
                c.create_oval(cx - r, cy - r, cx + r, cy + r,
                              outline=TRACK_BG, width=w)
                if isinstance(ratio, (int, float)):
                    ratio = max(0.0, min(1.0, float(ratio)))
                    if ratio > 0.001:
                        c.create_arc(cx - r, cy - r, cx + r, cy + r,
                                     start=90, extent=-359.9 * ratio,
                                     style="arc", outline=col, width=w)

            ring(RING_OUTER_D / 2.0, RING_OUTER_W, outer_ratio, outer_col)
            ring(RING_INNER_D / 2.0, RING_INNER_W, inner_ratio, inner_col)

        # 圆心：外环（5h）在上、内环（周/月）在下的两行等宽百分比
        c.create_text(cx, cy - 7, text=self._pct_text(outer_ratio), fill=outer_col,
                      font=(FONT_MONO, 9, "bold"))
        c.create_text(cx, cy + 7, text=self._pct_text(inner_ratio), fill=inner_col,
                      font=(FONT_MONO, 8, "bold"))

        # 顶部：品牌色圆点 + 工具名；ZCode 右上角紧凑错峰徽标（悬停看完整文案）
        first = self.items[indices[0]]
        dot = first.get("color") or PALETTE[indices[0] % len(PALETTE)]
        c.create_oval(x1 + 9, y + 12, x1 + 15, y + 18, fill=dot, outline="")
        c.create_text(x1 + 20, y + 15, text=key, anchor="w", fill=TEXT_MAIN,
                      font=(FONT, 9, "bold"))
        if key == "ZCode":
            peak, full, bcol = glm_peak_state(now)
            badge = "高峰" if peak else "5折"
            bfnt = (FONT, 7, "bold")
            bw = self._text_width(badge, bfnt) + 10
            bx1, bx2 = x2 - 7 - bw, x2 - 7
            by1, by2 = y + 7, y + 23
            round_rect(c, bx1, by1, bx2, by2, 7,
                       fill=("#2a1a1a" if peak else "#17261d"),
                       outline=("#7a3030" if peak else "#2f6b46"), width=1)
            c.create_text((bx1 + bx2) / 2.0, (by1 + by2) / 2.0, text=badge,
                          fill=bcol, font=bfnt)
            self._badge = (bx1, by1, bx2, by2, full)

        # 下方两行紧凑倒计时
        self._draw_ring_line(c, x1 + 9, x2 - 9, y + RING_LINE1_Y, "5h",
                             self._outer_text(short_slot), outer_col)
        ilabel = "月" if (long_ is not None and self._ring_is_monthly(long_)) else "周"
        self._draw_ring_line(c, x1 + 9, x2 - 9, y + RING_LINE2_Y, ilabel,
                             self._inner_text(long_slot), inner_col)

    def _draw_tip_box(self, c, rect, x=None):
        """圆角悬停提示框：ZCode 错峰徽标 / DSH 峰谷角标共用。"""
        _bx1, _by1, _bx2, by2, text = rect
        fnt = (FONT, 8)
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

    def _fit_height(self, content_h):
        """窗口高度贴合内容（不超过可见桌面），拖动中不调整。"""
        if self.collapsed or self._moved:
            return
        _vx, _vy, _vw, vh = self._screen_bounds()
        need = HEADER_H + 1 + max(int(content_h), 120)
        need = min(need, max(HEADER_H + 120, vh - 120))
        try:
            cur_w = self.win_w      # 用当前逻辑宽度，避免拖拽调宽时被旧 winfo 宽度回退
            if abs(self.root.winfo_height() - need) > 1:
                x, y = self.root.winfo_x(), self.root.winfo_y()
                x, y = self._clamp_to_screen(x, y, cur_w, need)
                self.root.geometry("%dx%d+%d+%d" % (cur_w, need, x, y))
        except tk.TclError:
            pass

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
                        "quota": "获取失败", "quota_col": RED, "stale": False,
                        "extra": "", "col": brand, "error": ""}
            quota_txt = detail or (rtext if when is None else "")
            return {"ok": True, "remaining": rem, "when": when, "kind": "live",
                    "quota": quota_txt, "quota_col": status_color(ratio),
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

    def _draw_bars(self, c, indices, now, y):
        """底部统一条形区：Token Plan 在上、订阅到期在后；统一单行文字 + 1~3 行等比例时间条。

        · 左侧：品牌色圆点 + 名称；仅 Token Plan 在名称后附剩余额度（按额度健康度着色，
          过期时附黄色「待更新」）
        · 右侧：剩余天数 + 目标日期（右对齐），与进度条统一按绝对剩余天数着色
        · 进度条：1 行 = 30 天，最多 3 行；1 行高 7px，2 行 5px，3 行 3px（行距 2px）
        """
        y += 6
        c.create_line(PAD_X, y, self.win_w - PAD_X, y, fill=BORDER)
        y += 8
        for idx in indices:
            item = self.items[idx]
            info = self._bar_info(item, now)
            rows = bar_rows_for(info.get("remaining"))
            bar_h, bar_gap = bar_row_metrics(len(rows))
            bar_total = len(rows) * bar_h + (len(rows) - 1) * bar_gap
            row_h = BAR_BARS_TOP + bar_total + BAR_BOTTOM_PAD
            hovered = self.hover_index == idx
            round_rect(c, PAD_X, y, self.win_w - PAD_X, y + row_h, 8,
                       fill=(CARD_HOVER if hovered else "#191d24"), outline="")
            cy = y + BAR_TEXT_CY
            x_left = PAD_X + 12
            x_right = self.win_w - PAD_X - 12
            dot = info.get("col") or PALETTE[idx % len(PALETTE)]
            c.create_oval(x_left, cy - 3, x_left + 6, cy + 3, fill=dot, outline="")
            name = item.get("name") or "未命名"
            if len(name) > 14:
                name = name[:13] + "…"
            c.create_text(x_left + 12, cy, text=name, anchor="w",
                          fill=TEXT_MAIN, font=(FONT, 9))
            # Token Plan 名称后的剩余额度标注（按额度比例着色；过期时附「待更新」）
            quota_txt = info.get("quota") or ""
            if quota_txt:
                nx = x_left + 12 + self._text_width(name, (FONT, 9)) + 8
                c.create_text(nx, cy, text=quota_txt, anchor="w",
                              fill=info.get("quota_col") or TEXT_DIM, font=(FONT, 8))
                if info.get("stale"):
                    qx = nx + self._text_width(quota_txt, (FONT, 8)) + 5
                    c.create_text(qx, cy, text="待更新", anchor="w",
                                  fill=YELLOW, font=(FONT, 8, "bold"))
            # 右侧剩余天数 + 目标日期（安全档文字用略亮的 SAFE_TEXT）
            days_col = days_text_color(info.get("remaining"))
            right_txt = self._bar_days_text(info)
            if info.get("ok") is None:
                right_txt, days_col = "—", TEXT_DIM
            elif info.get("ok") is False and info.get("error"):
                right_txt, days_col = info["error"], RED
            c.create_text(x_right, cy, text=right_txt, anchor="e",
                          fill=days_col, font=(FONT_MONO, 8, "bold"))
            # 1 行 = 30 天，最多 3 行的等比例时间条
            bar_col = days_bar_color(info.get("remaining"))
            if info.get("ok") is None:
                bar_col = TEXT_DIM
            elif info.get("ok") is False:
                bar_col = RED
            bx1, bx2 = x_left, x_right
            by = y + BAR_BARS_TOP
            for ratio in rows:
                round_rect(c, bx1, by, bx2, by + bar_h, bar_h / 2.0,
                           fill=TRACK_BG, outline="")
                if ratio > 0.001:
                    fill_w = (bx2 - bx1) * max(0.0, min(1.0, ratio))
                    round_rect(c, bx1, by, bx1 + max(fill_w, bar_h), by + bar_h,
                               bar_h / 2.0, fill=bar_col, outline="")
                by += bar_h + bar_gap
            self._hit_regions.append((PAD_X, y, self.win_w - PAD_X, y + row_h, idx))
            y += row_h + BAR_ROW_GAP
        return y - BAR_ROW_GAP

    def _draw_group_card(self, c, indices, now, y, height):
        x1, x2 = PAD_X, self.win_w - PAD_X
        bg = CARD_HOVER if self.hover_index in indices else CARD_BG
        round_rect(c, x1, y, x2, y + height, 12, fill=bg,
                   outline=CARD_BORDER, width=1)
        # 该软件正在工作时，卡片左侧亮起柔和的绿色竖条（与顶部胶囊联动）
        if self._card_working(indices):
            round_rect(c, x1 + 4, y + 11, x1 + 7, y + height - 11, 2,
                       fill=GREEN, outline="")
        first = self.items[indices[0]]
        dot = first.get("color") or PALETTE[indices[0] % len(PALETTE)]
        c.create_oval(x1 + 14, y + 13, x1 + 22, y + 21, fill=dot, outline="")
        group_name = (first.get("group") or "").strip()
        c.create_text(x1 + 30, y + 17, text=group_name, anchor="w",
                      fill=TEXT_MAIN, font=(FONT, 10, "bold"))
        if any(self.items[i].get("type") == "live"
               and self.items[i].get("source") == "bigmodel" for i in indices):
            _peak, badge, badge_col = glm_peak_state(now)
            c.create_text(x2 - 14, y + 17, text=badge, anchor="e",
                          fill=badge_col, font=(FONT, 8, "bold"))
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
                      fill=TEXT_MAIN, font=(FONT, 9))
        c.create_text(bx2, y0 + 9, text=right, anchor="e",
                      fill=col, font=(FONT_MONO, 10, "bold"))
        if extra:
            c.create_text(bx1, y0 + 23, text=extra, anchor="w",
                          fill=TEXT_DIM, font=(FONT, 8))
        stale = (item.get("type") == "live" and ok
                 and self.live_stale.get(item.get("source") or "bigmodel"))
        if stale:
            c.create_text(bx2, y0 + 23, text="待更新", anchor="e",
                          fill=YELLOW, font=(FONT, 8, "bold"))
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
        col = status_color(ratio, rem)
        return (True, ratio, fmt_remaining(rem), st["label"], col)

    def _draw_card(self, c, idx, item, now, y):
        x1, x2 = PAD_X, self.win_w - PAD_X
        bg = CARD_HOVER if idx == self.hover_index else CARD_BG
        round_rect(c, x1, y, x2, y + CARD_H, 12, fill=bg,
                   outline=CARD_BORDER, width=1)
        if self._card_working([idx]):
            round_rect(c, x1 + 4, y + 10, x1 + 7, y + CARD_H - 10, 2,
                       fill=GREEN, outline="")
        dot = item.get("color") or PALETTE[idx % len(PALETTE)]
        c.create_oval(x1 + 14, y + 16, x1 + 22, y + 24, fill=dot, outline="")

        name = item.get("name") or "未命名"
        if len(name) > 14:
            name = name[:13] + "…"
        c.create_text(x1 + 30, y + 20, text=name, anchor="w",
                      fill=TEXT_MAIN, font=(FONT, 10, "bold"))

        bx1, bx2 = x1 + 14, x2 - 14
        by1, by2 = y + 32, y + 38

        if item.get("type") == "live":
            self._draw_live_card(c, item, now, y, x2, bx1, bx2, by1, by2)
            return

        st = item_status(item, now)

        if st is None:
            c.create_text(x2 - 14, y + 20, text="待设置", anchor="e",
                          fill=RED, font=(FONT, 9))
            round_rect(c, bx1, by1, bx2, by2, 3, fill=TRACK_BG, outline="")
            c.create_text(bx1, y + 53, text="点击卡片设置周期 / 到期时间",
                          anchor="w", fill=TEXT_DIM, font=(FONT, 8))
            return

        ratio, rem = st["ratio"], st["remaining"]
        col = status_color(ratio, rem)
        c.create_text(x2 - 14, y + 20, text=fmt_remaining(rem), anchor="e",
                      fill=col, font=(FONT_MONO, 11, "bold"))

        round_rect(c, bx1, by1, bx2, by2, 3, fill=TRACK_BG, outline="")
        w = (bx2 - bx1) * ratio
        if w > 0.5:
            round_rect(c, bx1, by1, bx1 + max(w, 8), by2, 3, fill=col, outline="")

        c.create_text(bx1, y + 53, text=st["label"], anchor="w",
                      fill=TEXT_SUB, font=(FONT, 8))
        c.create_text(bx2, y + 53, text="剩余 %d%%" % round(ratio * 100),
                      anchor="e", fill=TEXT_DIM, font=(FONT, 8))

    def _tick(self):
        self._drain_activity_queue()
        self._drain_live_queue()
        self._check_reset_due()
        if not self.collapsed:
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
            return (False, None, "获取失败", "", "", RED)
        entry = (self.live_data.get(src) or {}).get(item.get("match"))
        if not entry:
            return (None, None, "读取中", "", "", TEXT_DIM)
        ratio = entry.get("ratio")
        if not isinstance(ratio, (int, float)):
            return (False, None, "获取失败", "", "", RED)
        ratio = max(0.0, min(1.0, float(ratio)))
        detail = entry.get("detail") or ("剩余 %d%%" % round(ratio * 100))
        col = status_color(ratio)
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
                      fill=col, font=(FONT_MONO, 11, "bold"))
        round_rect(c, bx1, by1, bx2, by2, 3, fill=TRACK_BG, outline="")
        if ok and ratio and ratio > 0:
            w = (bx2 - bx1) * ratio
            round_rect(c, bx1, by1, bx1 + max(w, 8), by2, 3, fill=col, outline="")
        if extra:
            c.create_text(bx1, y + 53, text=extra, anchor="w",
                          fill=TEXT_SUB, font=(FONT, 8))
        bottom = detail
        if stale:
            bottom = (bottom + " · 待更新") if bottom else "待更新"
        if bottom:
            c.create_text(bx2, y + 53, text=bottom, anchor="e",
                          fill=(YELLOW if stale else TEXT_DIM), font=(FONT, 8))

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

    def _start_resize(self, zone, e):
        """开始拖拽调宽（左边缘 / 右边缘 / 右下角热区，或标题栏边缘 grip）。"""
        self._resizing = zone
        self._resize_start_w = self.win_w
        self._resize_start_x = e.x_root
        self._resize_start_geo = (self.root.winfo_x(), self.root.winfo_y())
        self._press_xy = None
        self._moved = False

    def _resize_zone(self, x, y):
        """判断画布内 (x, y) 是否在边缘拖拽热区：left / right / corner / None。"""
        cur_w = self.win_w
        try:
            h = self.canvas.winfo_height() or 1
        except tk.TclError:
            h = 1
        if x >= cur_w - 12 and y >= h - 12:
            return "corner"
        if x <= RESIZE_EDGE:
            return "left"
        if x >= cur_w - RESIZE_EDGE:
            return "right"
        return None

    def _set_canvas_cursor(self, cursor):
        if self._canvas_cursor == cursor:
            return
        self._canvas_cursor = cursor
        try:
            self.canvas.configure(cursor=cursor)
        except tk.TclError:
            pass

    def _apply_resize(self, new_w, x=None, y=None):
        """应用新宽度（限制 360~720px），高度由 redraw/_fit_height 自动贴合内容。"""
        new_w = max(WIN_MIN_W, min(WIN_MAX_W, int(new_w)))
        try:
            cur_h = self.root.winfo_height() or (HEADER_H if self.collapsed else 400)
            wx = self.root.winfo_x() if x is None else x
            wy = self.root.winfo_y() if y is None else y
        except tk.TclError:
            return
        wx, wy = self._clamp_to_screen(wx, wy, new_w, cur_h)
        self.win_w = new_w
        self.root.geometry("%dx%d+%d+%d" % (new_w, cur_h, wx, wy))
        if not self.collapsed:
            self.redraw()

    def _on_press(self, e):
        if e.widget is self.canvas:
            zone = self._resize_zone(e.x, e.y)
            if zone:
                self._start_resize(zone, e)
                return
        self._press_xy = (e.x_root, e.y_root)
        self._win_xy = (self.root.winfo_x(), self.root.winfo_y())
        self._moved = False

    def _on_drag(self, e):
        if self._resizing:
            dx = e.x_root - self._resize_start_x
            start_x, start_y = self._resize_start_geo
            start_w = self._resize_start_w
            if self._resizing == "left":
                new_w = max(WIN_MIN_W, min(WIN_MAX_W, int(start_w - dx)))
                x = start_x + (start_w - new_w)   # 左边缘拖动：右边界保持不动
                self._apply_resize(new_w, x=x, y=start_y)
            else:
                new_w = max(WIN_MIN_W, min(WIN_MAX_W, int(start_w + dx)))
                self._apply_resize(new_w, x=start_x, y=start_y)
            return
        if not self._press_xy:
            return
        dx = e.x_root - self._press_xy[0]
        dy = e.y_root - self._press_xy[1]
        if abs(dx) > 3 or abs(dy) > 3:
            self._moved = True
        if self._moved:
            nx = self._win_xy[0] + dx
            ny = self._win_xy[1] + dy
            w = self.win_w
            h = self.root.winfo_height() or 200
            nx, ny = self._clamp_to_screen(nx, ny, w, h)
            self.root.geometry("+%d+%d" % (nx, ny))

    def _on_release(self, e):
        if self._resizing:
            self._resizing = None
            self._press_xy = None
            self._moved = False
            self.save_window()          # 持久化 window.width
            self.redraw()
            if e.widget is self.canvas:
                self._set_canvas_cursor("size_we" if self._resize_zone(e.x, e.y) else "")
            return
        if self._press_xy and not self._moved:
            idx = self._hit_test(self.canvas.canvasx(e.x), self.canvas.canvasy(e.y))
            if idx is not None:
                self.open_editor(idx)
        if self._moved:
            self.save_window()
        self._press_xy = None

    def _on_header_release(self, e):
        if self._moved:
            self.save_window()
        self._press_xy = None

    def _on_motion(self, e):
        zone = self._resize_zone(e.x, e.y)
        if zone:
            self._set_canvas_cursor("size_we")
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
        try:
            self.menu.tk_popup(e.x_root, e.y_root)
        finally:
            self.menu.grab_release()

    def _menu_edit(self):
        if self._menu_index is not None:
            self.open_editor(self._menu_index)

    # ---- 窗口控制 ----
    def toggle_fold(self):
        self.collapsed = not self.collapsed
        if self.collapsed:
            self.canvas.pack_forget()
            self.root.geometry("%dx%d" % (self.win_w, HEADER_H))
        else:
            self.canvas.pack(fill="both", expand=True)
            self.root.geometry("%dx%d" % (self.win_w, HEADER_H + BODY_H))
            self.redraw()
        self.save_window()

    def _toggle_topmost(self):
        self.topmost = bool(self.topmost_var.get())
        self.root.attributes("-topmost", self.topmost)
        self.data.setdefault("window", {})["topmost"] = self.topmost
        self.save_data()

    def quit_app(self):
        self.save_window()
        self.root.destroy()

    # ---- 数据 ----
    def save_window(self):
        win = self.data.setdefault("window", {})
        try:
            win["x"] = self.root.winfo_x()
            win["y"] = self.root.winfo_y()
            win["width"] = int(self.win_w)
            win["collapsed"] = self.collapsed
        except tk.TclError:
            return
        win.pop("view", None)  # 清理旧版遗留的视图字段
        self.save_data()

    def save_data(self):
        self.data["items"] = self.items
        try:
            with open(DATA_FILE, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
        except OSError as exc:
            messagebox.showerror("保存失败", "无法写入数据文件：\n%s" % exc,
                                 parent=self.root)

    def open_editor(self, index=None, add_new=False):
        EditDialog(self.root, self, preselect=index, add_new=add_new)


# ---------------- 编辑窗口 ----------------
class EditDialog(tk.Toplevel):
    def __init__(self, master, app, preselect=None, add_new=False):
        super().__init__(master)
        self.app = app
        self.working = copy.deepcopy(app.items)
        self.current = -1
        self._loading = False
        self._color = "#58a6ff"

        self.title("编辑条目")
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

    # ---- 界面 ----
    def _build_ui(self):
        # 底部按钮先占位，避免被左右分栏挤掉
        bottom = tk.Frame(self, bg=BG)
        bottom.pack(side="bottom", fill="x", padx=14, pady=(0, 14))
        tk.Button(bottom, text="保存", command=self._save, bg=ACCENT, fg="#ffffff",
                  activebackground="#3b7ae0", activeforeground="#ffffff",
                  bd=0, relief="flat", font=(FONT, 10, "bold"), padx=22, pady=6,
                  cursor="hand2").pack(side="right")
        tk.Button(bottom, text="取消", command=self.destroy, bg=INPUT_BG, fg=TEXT_MAIN,
                  activebackground=CARD_BG, activeforeground=TEXT_MAIN,
                  bd=0, relief="flat", font=(FONT, 10), padx=18, pady=6,
                  cursor="hand2").pack(side="right", padx=(0, 8))

        left = tk.Frame(self, bg=BG)
        left.pack(side="left", fill="y", padx=(14, 6), pady=14)
        right = tk.Frame(self, bg=BG)
        right.pack(side="left", fill="both", expand=True, padx=(6, 14), pady=14)

        tk.Label(left, text="条目列表", bg=BG, fg=TEXT_SUB,
                 font=(FONT, 9)).pack(anchor="w")
        self.listbox = tk.Listbox(
            left, width=22, bg=INPUT_BG, fg=TEXT_MAIN, bd=0,
            highlightthickness=1, highlightbackground=BORDER,
            selectbackground=ACCENT, selectforeground="#ffffff",
            activestyle="none", font=(FONT, 9), exportselection=False)
        self.listbox.pack(fill="both", expand=True, pady=(6, 8))
        self.listbox.bind("<<ListboxSelect>>", self._on_select)

        bar = tk.Frame(left, bg=BG)
        bar.pack(fill="x")
        for txt, cmd in (("添加", self._add), ("删除", self._delete),
                         ("上移", lambda: self._move(-1)), ("下移", lambda: self._move(1))):
            tk.Button(bar, text=txt, command=cmd, bg=INPUT_BG, fg=TEXT_MAIN,
                      activebackground=CARD_BG, activeforeground=TEXT_MAIN,
                      bd=0, relief="flat", font=(FONT, 9), padx=8, pady=4,
                      cursor="hand2").pack(side="left", padx=(0, 4))

        # ---- 右侧表单 ----
        right.grid_columnconfigure(1, weight=1)

        def lab(text, r):
            tk.Label(right, text=text, bg=BG, fg=TEXT_SUB, font=(FONT, 9)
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
                 bg=BG, fg=TEXT_DIM, font=(FONT, 8)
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
                           activeforeground=TEXT_MAIN, font=(FONT, 9),
                           bd=0, highlightthickness=0).pack(side="left", padx=(0, 16))

        # 周期型
        self.cycle_frame = tk.Frame(right, bg=BG)
        self.cycle_frame.grid_columnconfigure(1, weight=1)

        tk.Label(self.cycle_frame, text="周期长度", bg=BG, fg=TEXT_SUB,
                 font=(FONT, 9)).grid(row=0, column=0, sticky="w", pady=8, padx=(0, 10))
        row = tk.Frame(self.cycle_frame, bg=BG)
        row.grid(row=0, column=1, sticky="w", pady=8)
        self.var_cycle_value = tk.StringVar(value="1")
        self._entry(row, self.var_cycle_value, width=7).pack(side="left")
        self.var_cycle_unit = tk.StringVar(value="天")
        unit = tk.OptionMenu(row, self.var_cycle_unit, *UNITS)
        unit.configure(bg=INPUT_BG, fg=TEXT_MAIN, activebackground=CARD_BG,
                       activeforeground=TEXT_MAIN, bd=0, relief="flat",
                       highlightthickness=0, font=(FONT, 9), width=4,
                       indicatoron=False, padx=6, pady=2)
        unit["menu"].configure(bg=CARD_BG, fg=TEXT_MAIN,
                               activebackground=ACCENT, activeforeground="#ffffff",
                               font=(FONT, 9))
        unit.pack(side="left", padx=(6, 0))

        tk.Label(self.cycle_frame, text="重置时间", bg=BG, fg=TEXT_SUB,
                 font=(FONT, 9)).grid(row=1, column=0, sticky="w", pady=8, padx=(0, 10))
        row2 = tk.Frame(self.cycle_frame, bg=BG)
        row2.grid(row=1, column=1, sticky="ew", pady=8)
        self.var_anchor = tk.StringVar()
        self._entry(row2, self.var_anchor).pack(side="left", fill="x", expand=True)
        tk.Button(row2, text="填入现在", command=self._fill_anchor,
                  bg=INPUT_BG, fg=TEXT_SUB, activebackground=CARD_BG,
                  activeforeground=TEXT_MAIN, bd=0, relief="flat",
                  font=(FONT, 8), padx=8, pady=3,
                  cursor="hand2").pack(side="left", padx=(6, 0))

        tk.Label(self.cycle_frame, text="填任意一次已知的重置发生时间，之后按周期自动推算。\n格式：YYYY-MM-DD HH:MM",
                 bg=BG, fg=TEXT_DIM, font=(FONT, 8), justify="left",
                 wraplength=360
                 ).grid(row=2, column=1, sticky="w")

        # 到期型
        self.deadline_frame = tk.Frame(right, bg=BG)
        self.deadline_frame.grid_columnconfigure(1, weight=1)

        tk.Label(self.deadline_frame, text="开始日期", bg=BG, fg=TEXT_SUB,
                 font=(FONT, 9)).grid(row=0, column=0, sticky="w", pady=8, padx=(0, 10))
        row3 = tk.Frame(self.deadline_frame, bg=BG)
        row3.grid(row=0, column=1, sticky="ew", pady=8)
        self.var_start = tk.StringVar()
        self._entry(row3, self.var_start).pack(side="left", fill="x", expand=True)
        tk.Button(row3, text="今天", command=self._fill_start,
                  bg=INPUT_BG, fg=TEXT_SUB, activebackground=CARD_BG,
                  activeforeground=TEXT_MAIN, bd=0, relief="flat",
                  font=(FONT, 8), padx=8, pady=3,
                  cursor="hand2").pack(side="left", padx=(6, 0))

        tk.Label(self.deadline_frame, text="到期日期", bg=BG, fg=TEXT_SUB,
                 font=(FONT, 9)).grid(row=1, column=0, sticky="w", pady=8, padx=(0, 10))
        self.var_due = tk.StringVar()
        self._entry(self.deadline_frame, self.var_due).grid(row=1, column=1,
                                                            sticky="ew", pady=8)
        tk.Label(self.deadline_frame, text="进度条按「开始 → 到期」的剩余比例显示；\n开始日期留空时默认按到期前 30 天计算。",
                 bg=BG, fg=TEXT_DIM, font=(FONT, 8), justify="left",
                 wraplength=360
                 ).grid(row=2, column=1, sticky="w")

        # 实时额度型
        self.live_frame = tk.Frame(right, bg=BG)
        self.live_frame.grid_columnconfigure(1, weight=1)

        tk.Label(self.live_frame, text="数据来源", bg=BG, fg=TEXT_SUB,
                 font=(FONT, 9)).grid(row=0, column=0, sticky="w", pady=8, padx=(0, 10))
        self.var_source_label = tk.StringVar(value=LIVE_SOURCES["codex"]["label"])
        self.source_menu = self._optmenu(
            self.live_frame, self.var_source_label,
            [v["label"] for v in LIVE_SOURCES.values()],
            command=lambda _v: self._populate_match_menu())
        self.source_menu.grid(row=0, column=1, sticky="w", pady=8)

        tk.Label(self.live_frame, text="额度项", bg=BG, fg=TEXT_SUB,
                 font=(FONT, 9)).grid(row=1, column=0, sticky="w", pady=8, padx=(0, 10))
        self.var_match_label = tk.StringVar()
        self.match_menu = self._optmenu(self.live_frame, self.var_match_label, [])
        self.match_menu.grid(row=1, column=1, sticky="w", pady=8)

        tk.Label(self.live_frame, text="自动读取真实额度，每 5 分钟刷新；凭证失效或接口异常时显示「获取失败」。",
                 bg=BG, fg=TEXT_DIM, font=(FONT, 8), justify="left",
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
                  font=(FONT, 8), padx=8, pady=3,
                  cursor="hand2").pack(side="left", padx=(8, 0))

        # 底部按钮已在上方创建
        self._on_type_change()

    def _optmenu(self, parent, var, values, command=None):
        opts = list(values) or ["—"]
        m = tk.OptionMenu(parent, var, *opts, command=command)
        m.configure(bg=INPUT_BG, fg=TEXT_MAIN, activebackground=CARD_BG,
                    activeforeground=TEXT_MAIN, bd=0, relief="flat",
                    highlightthickness=0, font=(FONT, 9),
                    indicatoron=False, padx=8, pady=2)
        m["menu"].configure(bg=CARD_BG, fg=TEXT_MAIN,
                            activebackground=ACCENT,
                            activeforeground="#ffffff", font=(FONT, 9))
        return m

    def _entry(self, parent, var, width=18):
        e = tk.Entry(parent, textvariable=var, bg=INPUT_BG, fg=TEXT_MAIN,
                     insertbackground=TEXT_MAIN, bd=0, relief="flat",
                     highlightthickness=1, highlightbackground=BORDER,
                     highlightcolor=ACCENT, font=(FONT, 9), width=width)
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
        self.app.hover_index = None
        self.app.save_data()
        self.app.redraw()
        self.app._refresh_live_now()
        self.destroy()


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


def apply_round_corners(root):
    """Windows 11 无边框窗口圆角（失败则忽略）。"""
    if sys.platform != "win32":
        return
    try:
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        if not hwnd:
            hwnd = root.winfo_id()
        pref = ctypes.c_int(2)  # DWMWCP_ROUND
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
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
