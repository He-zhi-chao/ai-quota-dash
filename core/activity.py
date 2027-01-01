# -*- coding: utf-8 -*-
"""实时活跃状态探测（本地日志热缓存 + 低频全量扫描 + Win32 进程/窗口快照，无 GUI 依赖）。"""

import ctypes
import json
import os
import re
import shutil
import sys
import threading
import time
from ctypes import wintypes
from datetime import datetime, timedelta

from .config import APPDATA_DIR, HOME_DIR, LOCALAPPDATA_DIR
from .time_rules import parse_utc_timestamp

ACTIVITY_NAMES = ["Codex", "ZCode", "Antigravity", "DSH", "Gemini", "TRAE", "Claude"]
ACTIVITY_WINDOW_SEC = 90
ACTIVITY_CACHE_SEC = 2.5
ACTIVITY_FULL_SCAN_SEC = 45.0
ACTIVITY_INSTALL_CACHE_SEC = 60.0
ACTIVITY_STATES = ("offline", "idle", "working")
ACTIVITY_VISIBILITY_MODES = ("auto", "show", "hide")
ACTIVITY_TAIL_BYTES = 128 * 1024

ACTIVITY_DEFAULT_RULES = {
    "Codex": {"process_names": "Codex.exe", "window_keywords": "codex", "visibility": "auto"},
    "ZCode": {"process_names": "ZCode.exe", "window_keywords": "zcode, 智谱", "visibility": "auto"},
    "Antigravity": {"process_names": "Antigravity.exe", "window_keywords": "antigravity", "visibility": "auto"},
    "DSH": {"process_names": "DeepSeek Harness.exe, dsh.exe",
            "window_keywords": "deepseek harness, dsh", "visibility": "auto"},
    "Gemini": {"process_names": "Gemini.exe", "window_keywords": "gemini", "visibility": "auto"},
    "TRAE": {"process_names": "Trae CN.exe, Trae.exe, TRAE SOLO.exe",
             "window_keywords": "trae", "visibility": "auto"},
    "Claude": {"process_names": "Claude.exe, claude.exe",
               "window_keywords": "claude", "visibility": "auto"},
}
GEMINI_ACTIVE_MAX_AGE = 30 * 60

ZCODE_ACTIVE_EVENT_PREFIXES = ("turn.", "model.", "tool.", "ttft.", "session.event")
GEMINI_LOG = os.path.join(LOCALAPPDATA_DIR, "Google", "Gemini", "logs", "gemini.log")
GEMINI_TURN_RE = re.compile(r"\[turn_lifecycle\].*phase and clientTools:\s*(start|complete)\b")
LOG_TS_RE = re.compile(r"^\[([0-9T:.\-]+Z?)\]")
TRAE_AGENT_DB_ROOTS = [os.path.join(APPDATA_DIR, name, "ModularData", "ai-agent")
                       for name in ("Trae CN", "TRAE SOLO CN", "TRAE SOLO")]

# 热缓存（后台探针线程使用，加锁保护以支持测试 reset）
_cache_lock = threading.Lock()
_codex_cache = {"root": None, "last_full": 0.0, "root_mtime": None, "hot_files": []}
_claude_cache = {"root": None, "last_full": 0.0, "root_mtime": None, "hot_files": []}
_agy_cache = {"root": None, "last_full": 0.0, "subdirs": {}}
_dsh_cache = {"home": None, "last_full": 0.0, "proj_mtime": None, "proj_max": 0.0,
              "sess_mtime": None, "zstd_max": 0.0, "hot_zstd": []}
_install_cache = {"last_ts": 0.0, "result": None}


def reset_probe_caches():
    """清空所有磁盘探针热缓存与安装探测缓存。"""
    with _cache_lock:
        _codex_cache.update({"root": None, "last_full": 0.0, "root_mtime": None, "hot_files": []})
        _claude_cache.update({"root": None, "last_full": 0.0, "root_mtime": None, "hot_files": []})
        _agy_cache.update({"root": None, "last_full": 0.0, "subdirs": {}})
        _dsh_cache.update({"home": None, "last_full": 0.0, "proj_mtime": None, "proj_max": 0.0,
                           "sess_mtime": None, "zstd_max": 0.0, "hot_zstd": []})
        _install_cache.update({"last_ts": 0.0, "result": None})


def _safe_stat_mtime(path):
    try:
        return os.stat(path).st_mtime
    except OSError:
        return None


def _activity_result(newest_mtime, now, basis):
    if not newest_mtime:
        return {"active": False, "age": None, "basis": basis}
    age = max(0.0, now - newest_mtime)
    return {"active": age <= ACTIVITY_WINDOW_SEC, "age": age, "basis": basis}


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


def _probe_codex_activity(now, full_scan=False):
    """Codex：~/.codex/sessions/**/rollout-*.jsonl 的最新写入时间（热路径 + 45s 全量兜底）。"""
    root = os.path.join(HOME_DIR, ".codex", "sessions")
    root_mtime = _safe_stat_mtime(root)
    newest = 0.0
    with _cache_lock:
        need_full = (
            full_scan
            or _codex_cache["root"] != root
            or _codex_cache["root_mtime"] != root_mtime
            or (now - _codex_cache["last_full"] >= ACTIVITY_FULL_SCAN_SEC)
        )
        hot_files = list(_codex_cache["hot_files"])

    if need_full:
        found = []
        for d, _dirs, files in os.walk(root):
            for fn in files:
                if not fn.endswith(".jsonl"):
                    continue
                p = os.path.join(d, fn)
                m = _safe_stat_mtime(p)
                if m is None:
                    continue
                found.append((m, p))
                if m > newest:
                    newest = m
        found.sort(key=lambda pair: pair[0], reverse=True)
        hot_files = [p for _m, p in found[:20]]
        with _cache_lock:
            _codex_cache["root"] = root
            _codex_cache["root_mtime"] = root_mtime
            _codex_cache["last_full"] = now
            _codex_cache["hot_files"] = hot_files
    else:
        seen = set()
        # 检查热文件缓存
        for p in hot_files:
            seen.add(p)
            m = _safe_stat_mtime(p)
            if m is not None and m > newest:
                newest = m
        # 始终扫今天和昨天的 YYYY/MM/DD 日期目录以捕捉新会话
        day_candidates = []
        for offset in (0, 1):
            day = datetime.fromtimestamp(now) - timedelta(days=offset)
            day_dir = os.path.join(root, "%04d" % day.year, "%02d" % day.month, "%02d" % day.day)
            try:
                with os.scandir(day_dir) as it:
                    for entry in it:
                        if not entry.name.endswith(".jsonl") or entry.path in seen:
                            continue
                        try:
                            m = entry.stat().st_mtime
                        except OSError:
                            continue
                        seen.add(entry.path)
                        day_candidates.append((m, entry.path))
                        if m > newest:
                            newest = m
            except OSError:
                continue
        if day_candidates:
            day_candidates.sort(key=lambda pair: pair[0], reverse=True)
            merged = [p for _m, p in day_candidates] + [p for p in hot_files if p not in {x[1] for x in day_candidates}]
            with _cache_lock:
                _codex_cache["hot_files"] = merged[:20]
    return _activity_result(newest, now, "~/.codex/sessions 会话写入")


def _probe_zcode_activity(now):
    """ZCode：读取 ~/.zcode/cli/log/zcode-YYYY-MM-DD.jsonl 尾部的非心跳事件时间戳。

    跨午夜时若当天日志刚创建仅含心跳、尚未产生有效事件，则继续回退检查前一天日志。
    """
    log_dir = os.path.join(HOME_DIR, ".zcode", "cli", "log")
    newest = 0.0
    base_dt = datetime.fromtimestamp(now)
    for offset in (0, 1):
        day = base_dt - timedelta(days=offset)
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
            ts = parse_utc_timestamp(rec.get("timestamp"))
            if ts is not None:
                newest = ts
                break
        if newest > 0.0:
            break
    return _activity_result(newest, now, "~/.zcode/cli/log 非心跳事件")


def _probe_antigravity_activity(now, full_scan=False):
    """Antigravity：~/.gemini/antigravity/brain/<会话>/.system_generated 写入（目录 mtime 缓存）。"""
    brain = os.path.join(HOME_DIR, ".gemini", "antigravity", "brain")
    newest = 0.0
    with _cache_lock:
        need_full = (
            full_scan
            or _agy_cache["root"] != brain
            or (now - _agy_cache["last_full"] >= ACTIVITY_FULL_SCAN_SEC)
        )
        old_subdirs = dict(_agy_cache["subdirs"]) if _agy_cache["root"] == brain else {}

    new_subdirs = {}
    try:
        sessions = [e for e in os.scandir(brain) if e.is_dir()]
    except OSError:
        sessions = []

    for sess in sessions:
        gen = os.path.join(sess.path, ".system_generated")
        for sub in ("messages", "tasks"):
            sub_dir = os.path.join(gen, sub)
            dir_mtime = _safe_stat_mtime(sub_dir)
            if dir_mtime is None:
                continue
            cached = old_subdirs.get(sub_dir)
            if not need_full and cached is not None and cached[0] == dir_mtime:
                sub_max = cached[1]
            else:
                sub_max = dir_mtime
                try:
                    with os.scandir(sub_dir) as it:
                        for entry in it:
                            try:
                                m = entry.stat().st_mtime
                            except OSError:
                                continue
                            if m > sub_max:
                                sub_max = m
                except OSError:
                    pass
            new_subdirs[sub_dir] = (dir_mtime, sub_max)
            if sub_max > newest:
                newest = sub_max
        for fn in ("transcript.jsonl", "transcript_full.jsonl"):
            m = _safe_stat_mtime(os.path.join(gen, "logs", fn))
            if m is not None and m > newest:
                newest = m
        m_steps = _safe_stat_mtime(os.path.join(gen, "steps"))
        if m_steps is not None and m_steps > newest:
            newest = m_steps

    with _cache_lock:
        _agy_cache["root"] = brain
        _agy_cache["subdirs"] = new_subdirs
        if need_full:
            _agy_cache["last_full"] = now
    return _activity_result(newest, now, "~/.gemini/antigravity/brain 会话消息/转录写入")


def _probe_dsh_activity(now, full_scan=False):
    """DSH（DeepSeek Harness）：会话投影缓存 / 会话归档 / .dshw-turn.json 写入。"""
    newest = 0.0
    cache_dir = os.path.join(HOME_DIR, ".dsh", "storages", "session_projcache", "sessions")
    sessions_dir = os.path.join(HOME_DIR, ".dsh", "sessions")
    proj_mtime = _safe_stat_mtime(cache_dir)
    sess_mtime = _safe_stat_mtime(sessions_dir)

    m_turn = _safe_stat_mtime(os.path.join(HOME_DIR, ".dsh", ".dshw-turn.json"))
    if m_turn is not None and m_turn > newest:
        newest = m_turn

    with _cache_lock:
        same_home = _dsh_cache["home"] == HOME_DIR
        time_due = (now - _dsh_cache["last_full"] >= ACTIVITY_FULL_SCAN_SEC)
        need_proj = full_scan or not same_home or time_due or (_dsh_cache["proj_mtime"] != proj_mtime)
        need_zstd = full_scan or not same_home or time_due or (_dsh_cache["sess_mtime"] != sess_mtime)
        proj_max = _dsh_cache["proj_max"] if same_home else 0.0
        hot_zstd = list(_dsh_cache["hot_zstd"]) if same_home else []

    if need_proj:
        proj_max = 0.0
        try:
            with os.scandir(cache_dir) as it:
                for entry in it:
                    if not entry.name.endswith(".json"):
                        continue
                    try:
                        m = entry.stat().st_mtime
                    except OSError:
                        continue
                    if m > proj_max:
                        proj_max = m
        except OSError:
            pass
    if proj_max > newest:
        newest = proj_max

    zstd_max = 0.0
    if need_zstd:
        found = []
        for d, _dirs, files in os.walk(sessions_dir):
            for fn in files:
                if not fn.endswith(".zstd"):
                    continue
                p = os.path.join(d, fn)
                m = _safe_stat_mtime(p)
                if m is None:
                    continue
                found.append((m, p))
                if m > zstd_max:
                    zstd_max = m
        found.sort(key=lambda pair: pair[0], reverse=True)
        hot_zstd = [p for _m, p in found[:20]]
    else:
        for p in hot_zstd:
            m = _safe_stat_mtime(p)
            if m is not None and m > zstd_max:
                zstd_max = m
    if zstd_max > newest:
        newest = zstd_max

    with _cache_lock:
        _dsh_cache["home"] = HOME_DIR
        _dsh_cache["proj_mtime"] = proj_mtime
        _dsh_cache["proj_max"] = proj_max
        _dsh_cache["sess_mtime"] = sess_mtime
        _dsh_cache["zstd_max"] = zstd_max
        _dsh_cache["hot_zstd"] = hot_zstd
        if full_scan or not same_home or time_due:
            _dsh_cache["last_full"] = now
    return _activity_result(newest, now, "~/.dsh 会话缓存/归档写入")


def _probe_gemini_activity(now):
    """Gemini Windows 桌面端：解析 gemini.log 最后一条 turn_lifecycle 状态。"""
    last_state, last_ts = None, None
    for line in _tail_lines(GEMINI_LOG):
        m = GEMINI_TURN_RE.search(line)
        if not m:
            continue
        last_state = m.group(1)
        tm = LOG_TS_RE.match(line)
        last_ts = parse_utc_timestamp(tm.group(1)) if tm else None
    if last_state is None:
        return {"active": False, "age": None, "basis": "gemini.log 无回合记录"}
    age = max(0.0, now - last_ts) if last_ts else None
    active = last_state == "start" and age is not None and age <= GEMINI_ACTIVE_MAX_AGE
    return {"active": active, "age": age, "basis": "gemini.log turn_lifecycle=%s" % last_state}


def _probe_claude_activity(now, full_scan=False):
    """Claude Code：~/.claude/projects/**/*.jsonl 与 history.jsonl 的最新写入时间（仅 stat）。"""
    claude_dir = os.path.join(HOME_DIR, ".claude")
    root = os.path.join(claude_dir, "projects")
    root_mtime = _safe_stat_mtime(root)
    newest = 0.0
    m_hist = _safe_stat_mtime(os.path.join(claude_dir, "history.jsonl"))
    if m_hist is not None and m_hist > newest:
        newest = m_hist

    with _cache_lock:
        need_full = (
            full_scan
            or _claude_cache["root"] != root
            or _claude_cache["root_mtime"] != root_mtime
            or (now - _claude_cache["last_full"] >= ACTIVITY_FULL_SCAN_SEC)
        )
        hot_files = list(_claude_cache["hot_files"])

    if need_full:
        found = []
        for d, _dirs, files in os.walk(root):
            for fn in files:
                if not fn.endswith(".jsonl"):
                    continue
                p = os.path.join(d, fn)
                m = _safe_stat_mtime(p)
                if m is None:
                    continue
                found.append((m, p))
                if m > newest:
                    newest = m
        found.sort(key=lambda pair: pair[0], reverse=True)
        hot_files = [p for _m, p in found[:20]]
        with _cache_lock:
            _claude_cache["root"] = root
            _claude_cache["root_mtime"] = root_mtime
            _claude_cache["last_full"] = now
            _claude_cache["hot_files"] = hot_files
    else:
        for p in hot_files:
            m = _safe_stat_mtime(p)
            if m is not None and m > newest:
                newest = m
    return _activity_result(newest, now, "~/.claude/projects 会话写入")


def _probe_trae_activity(now):
    """TRAE（Trae CN / TRAE SOLO）：AI 代理会话数据库的写入时间。"""
    newest = 0.0
    for root in TRAE_AGENT_DB_ROOTS:
        for fn in ("database.db-wal", "database.db"):
            m = _safe_stat_mtime(os.path.join(root, fn))
            if m is not None and m > newest:
                newest = m
    return _activity_result(newest, now, "%APPDATA%/Trae CN/.../ai-agent/database.db 写入")


_ACTIVITY_PROBES = (
    ("Codex", _probe_codex_activity),
    ("ZCode", _probe_zcode_activity),
    ("Antigravity", _probe_antigravity_activity),
    ("DSH", _probe_dsh_activity),
    ("Gemini", _probe_gemini_activity),
    ("TRAE", _probe_trae_activity),
    ("Claude", _probe_claude_activity),
)


# ---------------- 纯只读本机安装探测（不看配置残留目录，不碰凭证） ----------------
def _build_install_specs():
    pf = os.environ.get("ProgramFiles") or ""
    la = LOCALAPPDATA_DIR
    roam = APPDATA_DIR
    home = HOME_DIR

    def _p(*parts):
        if not parts[0]:
            return ""
        return os.path.join(*parts)

    def _clean(paths):
        return tuple(p for p in paths if p)

    return {
        "Codex": {
            "commands": ("codex",),
            "registry_patterns": (r"\bcodex\b",),
            "package_prefixes": ("openai.codex",),
            "exe_paths": _clean((
                _p(la, "Programs", "Codex", "Codex.exe"),
                _p(pf, "Codex", "Codex.exe"),
                _p(roam, "npm", "codex.cmd"),
            )),
        },
        "ZCode": {
            "commands": ("zcode",),
            "registry_patterns": (r"\bzcode\b",),
            "package_prefixes": (),
            "exe_paths": _clean((
                _p(la, "Programs", "ZCode", "ZCode.exe"),
                _p(la, "Programs", "zcode", "ZCode.exe"),
                _p(pf, "ZCode", "ZCode.exe"),
                _p(roam, "npm", "zcode.cmd"),
            )),
        },
        "Antigravity": {
            "commands": ("antigravity",),
            "registry_patterns": (r"\bantigravity\b",),
            "package_prefixes": (),
            "exe_paths": _clean((
                _p(la, "Programs", "Antigravity", "Antigravity.exe"),
                _p(la, "Programs", "antigravity", "Antigravity.exe"),
                _p(la, "Antigravity", "bin", "antigravity.cmd"),
                _p(la, "Antigravity", "Antigravity.exe"),
                _p(pf, "Antigravity", "Antigravity.exe"),
            )),
        },
        "DSH": {
            "commands": ("dsh",),
            "registry_patterns": (r"deepseek\s*harness", r"\bdsh\b"),
            "package_prefixes": (),
            "exe_paths": _clean((
                _p(la, "Programs", "DeepSeek Harness", "DeepSeek Harness.exe"),
                _p(la, "Programs", "dsh", "dsh.exe"),
                _p(home, ".dsh", "bin", "dsh.exe"),
                _p(pf, "DeepSeek Harness", "DeepSeek Harness.exe"),
                _p(roam, "npm", "dsh.cmd"),
            )),
        },
        "Gemini": {
            "commands": ("gemini",),
            "registry_patterns": (r"google\s+gemini", r"^gemini$"),
            "package_prefixes": (),
            "exe_paths": _clean((
                _p(la, "Google", "Gemini", "Gemini.exe"),
                _p(la, "Programs", "Gemini", "Gemini.exe"),
                _p(roam, "npm", "gemini.cmd"),
            )),
        },
        "TRAE": {
            "commands": ("trae", "trae-cn"),
            "registry_patterns": (r"\btrae\b",),
            "package_prefixes": (),
            "exe_paths": _clean((
                _p(la, "Programs", "Trae CN", "Trae CN.exe"),
                _p(la, "Programs", "Trae", "Trae.exe"),
                _p(la, "Programs", "TRAE SOLO", "TRAE SOLO.exe"),
                _p(la, "Programs", "TRAE SOLO CN", "TRAE SOLO CN.exe"),
                _p(pf, "Trae CN", "Trae CN.exe"),
                _p(pf, "Trae", "Trae.exe"),
                _p(pf, "TRAE SOLO", "TRAE SOLO.exe"),
            )),
        },
        "Claude": {
            "commands": ("claude",),
            "registry_patterns": (r"\bclaude\b", r"anthropic\s*claude"),
            "package_prefixes": ("claude_", "anthropic.claude"),
            "exe_paths": _clean((
                _p(la, "AnthropicClaude", "claude.exe"),
                _p(la, "AnthropicClaude", "Claude.exe"),
                _p(la, "Programs", "Claude", "Claude.exe"),
                _p(la, "Programs", "claude-desktop", "Claude.exe"),
                _p(home, ".local", "bin", "claude.exe"),
                _p(roam, "npm", "claude.cmd"),
                _p(pf, "Claude", "Claude.exe"),
            )),
        },
    }


TOOL_INSTALL_SPECS = _build_install_specs()


def scan_uninstall_registry():
    """只读扫描 Windows Uninstall 注册表；若 InstallLocation 非空且目录已不存在则忽略残留项。"""
    entries = []
    if sys.platform != "win32":
        return entries
    try:
        import winreg
    except Exception:
        return entries
    hives = (
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    )
    for hive, path in hives:
        try:
            with winreg.OpenKey(hive, path, 0, winreg.KEY_READ) as root_key:
                count = winreg.QueryInfoKey(root_key)[0]
                for i in range(count):
                    try:
                        sub_name = winreg.EnumKey(root_key, i)
                        with winreg.OpenKey(root_key, sub_name, 0, winreg.KEY_READ) as sk:
                            def _q(val_name):
                                try:
                                    return str(winreg.QueryValueEx(sk, val_name)[0] or "").strip()
                                except OSError:
                                    return ""

                            display = _q("DisplayName")
                            loc = _q("InstallLocation").strip('"')
                            if not display:
                                continue
                            if loc and not os.path.isdir(loc):
                                continue
                            entries.append((display, sub_name, loc))
                    except OSError:
                        continue
        except OSError:
            continue
    return entries


def scan_appx_registry():
    """只读扫描当前用户 MSIX / 商店应用包列表（卸载后立即消失）。"""
    names = []
    if sys.platform != "win32":
        return names
    try:
        import winreg
    except Exception:
        return names
    path = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ) as key:
            count = winreg.QueryInfoKey(key)[0]
            for i in range(count):
                try:
                    names.append(str(winreg.EnumKey(key, i) or ""))
                except OSError:
                    continue
    except OSError:
        pass
    return names


def detect_installed_tools(force=False, now=None):
    """纯只读探测内置 7 个智能体工具的本机安装状态（带 60 秒缓存）。"""
    now = time.time() if now is None else now
    with _cache_lock:
        if (not force and _install_cache["result"] is not None
                and (now - _install_cache["last_ts"] < ACTIVITY_INSTALL_CACHE_SEC)):
            return dict(_install_cache["result"])

    specs = _build_install_specs()
    reg_entries = scan_uninstall_registry()
    appx_names = scan_appx_registry()
    out = {}

    for name in ACTIVITY_NAMES:
        spec = specs.get(name) or {}
        found_basis = None

        for p in spec.get("exe_paths") or ():
            if os.path.isfile(p):
                found_basis = "程序: %s" % os.path.basename(p)
                break

        if found_basis is None:
            for cmd in spec.get("commands") or ():
                if shutil.which(cmd):
                    found_basis = "命令: %s" % cmd
                    break

        if found_basis is None:
            pats = [re.compile(pat, re.I) for pat in (spec.get("registry_patterns") or ())]
            for display, sub_name, _loc in reg_entries:
                text = display or sub_name
                if any(rx.search(text) for rx in pats):
                    found_basis = "注册表: %s" % display[:32]
                    break

        if found_basis is None:
            prefixes = tuple(p.lower() for p in (spec.get("package_prefixes") or ()))
            if prefixes:
                for pkg in appx_names:
                    low = pkg.lower()
                    if any(low.startswith(px) for px in prefixes):
                        found_basis = "应用包: %s" % pkg.split("_", 1)[0]
                        break

        out[name] = {
            "installed": bool(found_basis),
            "basis": found_basis or "未检测到安装",
        }

    with _cache_lock:
        _install_cache["last_ts"] = now
        _install_cache["result"] = dict(out)
    return out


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

        handle = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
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
    """合并用户配置与默认规则：缺失字段用默认值；visibility 非法值回退 auto。"""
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
        vis = str(src.get("visibility", dft.get("visibility", "auto")) or "auto").strip().lower()
        if vis not in ACTIVITY_VISIBILITY_MODES:
            vis = "auto"
        item["visibility"] = vis
        out[name] = item
    return out


def is_tool_visible(visibility, installed, runtime_state):
    """按显示策略、安装状态与运行态决定工具是否在状态栏/灵动岛/侧栏展示。"""
    vis = str(visibility or "auto").strip().lower()
    if vis == "show":
        return True
    if vis == "hide":
        return False
    return bool(installed or runtime_state in ("working", "idle"))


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


def collect_activity(now=None, rules=None, full_scan=False):
    """探测内置 7 个 AI 工具的安装状态与运行三态（由后台线程调用，不阻塞 UI 主线程）。"""
    now = time.time() if now is None else now
    resolved = resolve_activity_rules(rules)
    install_map = detect_installed_tools(force=full_scan, now=now)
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
        vis = cfg.get("visibility", "auto")
        inst = install_map.get(name) or {"installed": False, "basis": "未检测到安装"}
        matched_procs = match_activity_processes(processes, cfg.get("process_names", ""))
        matched_wins = match_activity_windows(titles, cfg.get("window_keywords", ""))
        try:
            if name in ("Codex", "Antigravity", "DSH", "Claude"):
                log = fn(now, full_scan=full_scan)
            else:
                log = fn(now)
        except Exception as exc:
            log = {"active": False, "age": None, "basis": "探测异常：%s" % exc}
        log_active = bool(log.get("active"))
        online = bool(matched_procs or matched_wins)
        state = classify_activity_state(log_active, online)
        effective_installed = bool(inst.get("installed") or state in ("working", "idle"))
        install_basis = inst.get("basis") or "未检测到安装"
        if not inst.get("installed") and state in ("working", "idle"):
            install_basis = "运行中检测"
        visible = is_tool_visible(vis, effective_installed, state)
        detail = log.get("basis") or ""
        if state == "idle":
            parts = []
            if matched_procs:
                parts.append("进程: " + ", ".join(matched_procs[:2]))
            if matched_wins:
                parts.append("窗口: " + ", ".join(t[:36] for t in matched_wins[:2]))
            detail = " / ".join(parts)
        elif state == "offline":
            detail = detail or ("未匹配进程 / 窗口" if effective_installed else "未检测到本机安装")
        out[name] = {
            "state": state,
            "active": state == "working",
            "installed": effective_installed,
            "install_basis": install_basis,
            "visibility": vis,
            "visible": visible,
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
    ("Claude", ("claude",)),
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
            return None
    text = ("%s %s" % (group_name or "", item.get("name") or "")).lower()
    for key, words in _ACTIVITY_ALIASES:
        if any(w in text for w in words):
            return key
    return None
