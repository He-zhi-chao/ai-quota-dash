# -*- coding: utf-8 -*-
"""实时额度抓取器（Codex / Antigravity / ZCode / Token Plan，无 GUI 依赖）。"""

import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request

from .config import APPDATA_DIR, HOME_DIR
from .time_rules import parse_reset, parse_utc_timestamp

BIGMODEL_API = "https://open.bigmodel.cn/api/monitor/usage/quota/limit"
ZCODE_CONFIG = os.path.join(HOME_DIR, ".zcode", "v2", "config.json")
LIVE_REFRESH_SEC = 300
CODEX_AUTH = os.path.join(HOME_DIR, ".codex", "auth.json")
CODEX_USAGE_API = "https://chatgpt.com/backend-api/wham/usage"

BAILIAN_CLI = os.path.join(APPDATA_DIR, "npm", "node_modules",
                           "bailian-cli", "dist", "bailian.mjs")
BAILIAN_AUTH_RE = re.compile(
    r"not authenticated|authenticated:\s*false|not logged in|unauthori[sz]ed"
    r"|\b401\b|\"code\"\s*:\s*3\b|token[^\n]{0,30}(expired|invalid)"
    r"|session[^\n]{0,60}expired|login required|未登录|登录态?[^\n]{0,8}(失效|过期)"
    r"|请(重新)?登录", re.I)

AGY_DAEMON_DIR = os.path.join(HOME_DIR, ".gemini", "antigravity", "daemon")
AGY_QUOTA_RPC = "/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary"


def _safe_mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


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


def _codex_window_meta(w, field):
    """根据 limit_window_seconds（或兜底 reset_at）识别 Codex 窗口属于短窗 primary 还是长窗 secondary。"""
    raw_sec = w.get("limit_window_seconds")
    win_sec = None
    if isinstance(raw_sec, (int, float)) and raw_sec > 0:
        win_sec = int(raw_sec)
    else:
        nxt = parse_reset(w.get("reset_at"))
        if nxt is not None:
            rem = (nxt.timestamp() - time.time())
            if rem > 86400:
                win_sec = int(round(rem))
    if win_sec is not None:
        if win_sec <= 86400:
            hrs = max(1, int(round(win_sec / 3600.0)))
            lbl = "5h" if 4 <= hrs <= 6 else "%dh" % hrs
            return "primary", win_sec, lbl
        lbl = "周" if win_sec <= 14 * 86400 else "月"
        return "secondary", win_sec, lbl
    if field == "primary_window":
        return "primary", 18000, "5h"
    return "secondary", 604800, "周"


def _bigmodel_window_meta(unit, number):
    """智谱 limits 的 (unit, number) → (window_seconds, window_label)。"""
    try:
        u = int(unit)
        n = max(1, int(number))
    except (TypeError, ValueError):
        return None, ""
    if u == 3:
        return n * 3600, "5h" if n == 5 else "%dh" % n
    if u == 4:
        return n * 86400, "%d天" % n
    if u == 5:
        return n * 7 * 86400, "周" if n == 1 else "%d周" % n
    if u == 6:
        return n * 30 * 86400, "月" if n == 1 else "%d月" % n
    return None, ""


def summarize_source_windows(src_data):
    """汇总某数据源已返回的窗口与是否存在 5 小时限制。

    src_data 为 None 表示尚未拉取到数据或失败，返回 has_5h_limit=None。
    """
    if not isinstance(src_data, dict):
        return {"has_5h_limit": None, "windows": [], "window_labels": []}
    windows = list(src_data.keys())
    labels = []
    has_5h = False
    for k, entry in src_data.items():
        if not isinstance(entry, dict):
            continue
        lbl = str(entry.get("window_label") or k)
        labels.append(lbl)
        ws = entry.get("window_seconds")
        if k in ("primary", "5h", "3/5") or (isinstance(ws, (int, float)) and 0 < ws <= 21600):
            has_5h = True
    return {"has_5h_limit": has_5h, "windows": windows, "window_labels": labels}


def fetch_codex_usage():
    """用 Codex 登录令牌查询 ChatGPT 用量，按真实窗口时长归类 primary(≤24h) / secondary(>24h)。"""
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
    for field in ("primary_window", "secondary_window"):
        w = rl.get(field)
        if not isinstance(w, dict):
            continue
        used = w.get("used_percent")
        if not isinstance(used, (int, float)):
            continue
        ratio = max(0.0, min(1.0, 1.0 - used / 100.0))
        key, win_sec, win_lbl = _codex_window_meta(w, field)
        if key in out:
            key = "secondary" if key == "primary" else "primary"
        out[key] = {
            "ratio": ratio,
            "next_reset": w.get("reset_at"),
            "detail": "剩余 %d%%" % round(ratio * 100),
            "window_seconds": win_sec,
            "window_label": win_lbl,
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
            win_sec, win_lbl = _bigmodel_window_meta(it.get("unit"), it.get("number"))
            out["%s/%s" % (it.get("unit"), it.get("number"))] = {
                "ratio": max(0.0, min(1.0, rem / total)),
                "next_reset": (ms / 1000.0) if isinstance(ms, (int, float)) and ms > 0 else None,
                "detail": "%d / %d" % (int(rem), int(total)),
                "window_seconds": win_sec,
                "window_label": win_lbl,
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


def find_bailian_cli():
    """优先直接用 node 调用默认 bailian.mjs（避免 cmd.exe 开销），未命中再回退 PATH。

    返回启动命令前缀 list（例如 [node, script_path] 或 [exe]）；未找到返回 None。
    """
    if os.path.exists(BAILIAN_CLI):
        node = find_node_executable()
        if node:
            return [node, BAILIAN_CLI]
    for cmd_name in ("bailian-cli", "bl"):
        exe = shutil.which(cmd_name)
        if exe:
            return [exe]
    return None


def fetch_bailian_usage():
    """调用百炼 CLI 查询 Token Plan 配额，返回 {"month": {...}}。"""
    cmd_prefix = find_bailian_cli()
    if not cmd_prefix:
        if os.path.exists(BAILIAN_CLI) and not find_node_executable():
            raise RuntimeError("未找到 node")
        raise RuntimeError("未找到 bailian-cli")
    flags = 0x08000000 if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            cmd_prefix + ["usage", "token-plan", "--output", "json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, creationflags=flags)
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
    if isinstance(body, dict):
        if body.get("hasQuotaData") is False:
            raise RuntimeError("Token Plan 暂无额度数据")
        out = {}
        mapping = (
            ("per5HourPercentage", "per5HourResetTime", "5h", 18000, "5h"),
            ("per1WeekPercentage", "per1WeekResetTime", "week", 604800, "周"),
            ("per1MonthPercentage", "per1MonthResetTime", "month", 2592000, "月"),
        )
        for pct_k, rst_k, key, win_sec, win_lbl in mapping:
            val = body.get(pct_k)
            if not isinstance(val, (int, float)):
                continue
            ratio = max(0.0, min(1.0, 1.0 - float(val)))
            ms = body.get(rst_k)
            out[key] = {
                "ratio": ratio,
                "next_reset": (ms / 1000.0) if isinstance(ms, (int, float)) and ms > 0 else None,
                "detail": "剩余 %d%%" % round(ratio * 100),
                "window_seconds": win_sec,
                "window_label": win_lbl,
            }
        if out:
            return out
    combined = "%s\n%s" % (proc.stdout or "", proc.stderr or "")
    if BAILIAN_AUTH_RE.search(combined):
        raise RuntimeError("AUTH:登录已过期")
    raise RuntimeError("bl 输出无法解析")


def fetch_antigravity_usage():
    """通过 Antigravity 本地 language_server 读取 Gemini Models 的 5 小时 / 周额度。"""
    try:
        names = [n for n in os.listdir(AGY_DAEMON_DIR)
                 if n.startswith("hub_") and n.endswith(".json")]
    except OSError:
        names = []
    hubs = sorted((os.path.join(AGY_DAEMON_DIR, n) for n in names),
                  key=_safe_mtime, reverse=True)[:5]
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
                "next_reset": parse_utc_timestamp(b.get("resetTime")),
                "detail": "剩余 %d%%" % round(ratio * 100),
                "window_seconds": 18000 if key == "5h" else 604800,
                "window_label": "5h" if key == "5h" else "周",
            }
        if out:
            return out
        last_err = RuntimeError("Antigravity 未返回额度窗口")
    if last_err is not None and not isinstance(last_err, RuntimeError):
        raise RuntimeError("Antigravity 未运行或本地服务未就绪")
    raise RuntimeError(str(last_err)[:80] if last_err else "Antigravity 未运行或本地服务未就绪")


LIVE_FETCHERS = {
    "codex": fetch_codex_usage,
    "antigravity": fetch_antigravity_usage,
    "bigmodel": fetch_bigmodel_limits,
    "bailian": fetch_bailian_usage,
}

_TRANSIENT_HINTS = ("urlopen error", "ssl", "eof", "timed out", "timeout",
                    "connection", "remote end closed", "remotedisconnected",
                    "reset", "winerror", "403", "429", "500", "502", "503", "504")


def is_transient_error(msg):
    """网络类临时错误可重试；登录失效（AUTH:）等配置问题不重试。"""
    if not msg or msg.startswith("AUTH:"):
        return False
    if "超时" in msg:
        return True
    low = msg.lower()
    return any(k in low for k in _TRANSIENT_HINTS)
