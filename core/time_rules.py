# -*- coding: utf-8 -*-
"""时间推算、峰谷规则、状态配色与 30 天等比例条形计算（无 GUI 依赖）。"""

import calendar
import math
from datetime import datetime, timedelta, timezone

from .config import (
    BADGE_GREEN,
    GREEN,
    GREEN_TEXT,
    ORANGE,
    ORANGE_TEXT,
    RED,
    RED_TEXT,
    SAFE_BAR,
    SAFE_TEXT,
    TEXT_DIM,
    UNIT_HOURS,
    YELLOW,
    YELLOW_TEXT,
)

BEIJING_TZ = timezone(timedelta(hours=8))
GLM_PEAK_START_HOUR = 14
GLM_PEAK_END_HOUR = 18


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
        step = max(1, int(v))
        diff = (now.year - anchor.year) * 12 + (now.month - anchor.month)
        months = (diff // step) * step
        cur = add_months(anchor, months)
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
    """返回 {remaining(秒), ratio(0~1 剩余比例), next, label}；配置无效返回 None。"""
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


def fmt_day(dt, now=None):
    cur = now or datetime.now()
    if dt.year != cur.year:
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


def parse_utc_timestamp(ts):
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


_parse_utc_timestamp = parse_utc_timestamp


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


def to_beijing(dt=None):
    """把时间转换为北京时间（UTC+8）；naive 时间按系统本地时间理解。"""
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
    if wd == 4:
        tip = "DeepSeek 低谷 5 折 · 下周一 09:00 进入高峰"
    else:
        tip = "DeepSeek 低谷 5 折 · 明天 09:00 进入高峰"
    return (False, "5折", BADGE_GREEN, tip)


def glm_peak_state(now=None):
    """智谱 Coding Plan 错峰判断（北京时间 UTC+8），返回 (是否高峰, 徽标文字, 颜色)。

    规则：每周一至周五 14:00-18:00 为高峰期，其余时间与周末全天按 5 折抵扣。
    """
    bj = to_beijing(now)
    is_weekday = bj.weekday() < 5
    if is_weekday and GLM_PEAK_START_HOUR <= bj.hour < GLM_PEAK_END_HOUR:
        return (True, "高峰期 · %02d:00 结束" % GLM_PEAK_END_HOUR, RED)
    if not is_weekday:
        return (False, "周末全天 5 折", BADGE_GREEN)
    if bj.hour < GLM_PEAK_START_HOUR:
        return (False, "错峰 5 折 · %02d:00 开始" % GLM_PEAK_START_HOUR, BADGE_GREEN)
    if bj.weekday() == 4:
        return (False, "错峰 5 折 · 下周一 14:00", BADGE_GREEN)
    return (False, "错峰 5 折 · 明天 14:00", BADGE_GREEN)


def days_bar_color(remaining):
    """底部统一条形图按“绝对剩余天数”分档着色。"""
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
    """底部条形图右侧剩余天数文字配色。"""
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
    """等比例时间条：1 行 = 30 天，最多 3 行；返回每行填充比例（0~1）。"""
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
