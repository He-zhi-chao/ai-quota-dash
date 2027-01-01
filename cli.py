# -*- coding: utf-8 -*-
"""AI 额度与智能体看板 — 命令行工具与共享服务层（零 GUI / 零第三方依赖）。

供终端、智能体 Skill 与 mcp_server.py 复用，仅依赖标准库 + `core` + `backend`。
"""

import argparse
import copy
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

import backend as backend_mod
import core


def _configure_stdio_utf8():
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def default_data_path(explicit=None):
    return explicit or os.environ.get("AI_QUOTA_DATA_FILE") or core.DATA_FILE


def default_app_root(explicit=None):
    return explicit or os.environ.get("AI_QUOTA_APP_ROOT") or core.APP_DIR


# ------------------------------------------------------------------
# 可复用业务函数（CLI 与 MCP Server 共享）
# ------------------------------------------------------------------
def query_peak_pricing(now=None):
    """返回当前北京时间下 DeepSeek 与 ZCode 峰谷 5 折状态。"""
    now = now or datetime.now()
    bj = core.to_beijing(now)
    ds_peak, ds_badge, ds_col, ds_tip = core.deepseek_peak_state(now)
    zm_peak, zm_tip, zm_col = core.glm_peak_state(now)
    return {
        "beijing_time": bj.strftime("%Y-%m-%d %H:%M:%S"),
        "deepseek": {
            "is_peak": bool(ds_peak),
            "badge": ds_badge,
            "discount": "2x" if ds_peak else "5折",
            "color": ds_col,
            "description": ds_tip,
        },
        "zcode": {
            "is_peak": bool(zm_peak),
            "badge": "高峰" if zm_peak else "5折",
            "discount": "高峰" if zm_peak else "5折",
            "color": zm_col,
            "description": zm_tip,
        },
    }


def query_agent_activity(data_path=None, include_all=False, full_scan=False):
    """只读探测本机 7 个智能体工具的安装状态与运行三态（不读凭证、不联网）。"""
    dp = default_data_path(data_path)
    data = core.load_json_file(dp)
    rules = core.resolve_activity_rules(data.get("activity_rules"))
    raw = core.collect_activity(rules=rules, full_scan=bool(full_scan))
    visible = [name for name in core.ACTIVITY_NAMES if (raw.get(name) or {}).get("visible")]
    tools = {}
    for name in core.ACTIVITY_NAMES:
        rec = raw.get(name) or {}
        if not include_all and name not in visible:
            continue
        tools[name] = {
            "state": rec.get("state", "offline"),
            "installed": bool(rec.get("installed")),
            "install_basis": rec.get("install_basis") or "",
            "visibility": rec.get("visibility", "auto"),
            "visible": bool(rec.get("visible")),
            "detail": rec.get("detail") or "",
            "age_sec": round(rec["age"], 1) if isinstance(rec.get("age"), (int, float)) else None,
        }
    return {
        "names": list(core.ACTIVITY_NAMES),
        "visible": visible,
        "tools": tools,
    }


def _fetch_sources_bounded(sources, timeout_sec=12.0):
    """按源并发抓取实时额度，超过 timeout_sec 的源优雅返回超时错误而不阻塞。"""
    results, errors = {}, {}
    unique = []
    for s in sources:
        if s and s not in unique:
            unique.append(s)
    if not unique:
        return results, errors

    def _run_one(src):
        fn = core.LIVE_FETCHERS.get(src)
        if fn is None:
            return None, "未知数据来源"
        for attempt in range(2):
            try:
                return fn(), None
            except Exception as exc:
                msg = str(exc)[:100]
                if attempt == 0 and core.is_transient_error(msg):
                    time.sleep(0.8)
                    continue
                return None, msg
        return None, "获取失败"

    ex = ThreadPoolExecutor(max_workers=min(4, len(unique)), thread_name_prefix="cli-live")
    futures = {ex.submit(_run_one, src): src for src in unique}
    deadline = time.time() + max(0.5, float(timeout_sec))
    try:
        remaining = max(0.0, deadline - time.time())
        for fut in as_completed(futures, timeout=remaining):
            src = futures[fut]
            try:
                data, err = fut.result()
                if err is None and data is not None:
                    results[src] = data
                else:
                    errors[src] = err or "获取失败"
            except Exception as exc:
                errors[src] = str(exc)[:100]
    except Exception:
        pass
    finally:
        for fut, src in futures.items():
            if src not in results and src not in errors:
                errors[src] = "请求超时（>%.1fs）" % float(timeout_sec)
        ex.shutdown(wait=False, cancel_futures=True)
    return results, errors


def query_quota_summary(data_path=None, include_live=True, timeout_sec=12.0, sources=None):
    """查询实时额度、周期重置与订阅到期摘要。"""
    dp = default_data_path(data_path)
    be = backend_mod.QuotaBackend(dp)
    try:
        if include_live:
            target_sources = list(sources) if sources else be._active_sources_locked()
            results, errors = _fetch_sources_bounded(target_sources, timeout_sec=timeout_sec)
            now = datetime.now()
            for src, data in results.items():
                be.live_data[src] = data
                be.live_errors[src] = None
                be.live_last_errors[src] = None
                be.live_stale[src] = False
                be.live_ok_time[src] = now
            for src, err in errors.items():
                be.live_errors[src] = err
                be.live_last_errors[src] = err
            be.live_updated = now
        snap = be.snapshot()
        return {
            "now": snap["now"],
            "include_live": bool(include_live),
            "data_file": os.path.abspath(dp),
            "rings": [
                {
                    "key": r["key"],
                    "has_5h_limit": r.get("has_5h_limit"),
                    "single_ring": bool(r.get("single_ring")),
                    "detected_windows": r.get("detected_windows") or [],
                    "outer_5h": {
                        "available": r["outer"].get("available", True),
                        "pct": r["outer"]["pct"],
                        "countdown": r["outer"]["num"],
                        "error": r["outer"].get("error") or "",
                    },
                    "inner": {
                        "available": r["inner"].get("available", True),
                        "label": r["inner"]["label"],
                        "pct": r["inner"]["pct"],
                        "countdown": r["inner"]["num"],
                        "error": r["inner"].get("error") or "",
                    },
                    "badge": r["badge"]["text"] if r.get("badge") else None,
                    "error": r.get("error") or "",
                }
                for r in snap["rings"]
            ],
            "sources_meta": snap["live"].get("sources_meta") or {},
            "others": [
                {
                    "kind": o["kind"],
                    "name": o["name"],
                    "right": o.get("right", ""),
                    "bottom_left": o.get("bottom_left", ""),
                    "bottom_right": o.get("bottom_right", ""),
                    "rows": o.get("rows") if o["kind"] == "group" else None,
                }
                for o in snap["others"]
            ],
            "bars": [
                {
                    "index": b["index"],
                    "name": b["name"],
                    "kind": b["kind"],
                    "quota": b["quota"],
                    "remaining": (b["days_main"] + (" " + b["days_suffix"] if b["days_suffix"] else "")).strip(),
                    "error": b.get("error") or "",
                }
                for b in snap["bars"]
            ],
            "live_errors": snap["live"]["errors"],
            "peak_pricing": query_peak_pricing(),
        }
    finally:
        be.shutdown()


def list_items(data_path=None):
    """列出 data.json 中所有条目（含 0-based 索引）。"""
    dp = default_data_path(data_path)
    be = backend_mod.QuotaBackend(dp)
    try:
        now = datetime.now()
        out = []
        for idx, it in enumerate(be.items):
            rec = copy.deepcopy(it)
            rec["index"] = idx
            if rec.get("type") in ("deadline", "cycle"):
                st = core.item_status(rec, now)
                rec["computed_label"] = st["label"] if st else "待设置"
                rec["computed_remaining"] = core.fmt_remaining(st["remaining"]) if st else "—"
            out.append(rec)
        return {"data_file": os.path.abspath(dp), "count": len(out), "items": out}
    finally:
        be.shutdown()


def query_overview(data_path=None, include_live=True, timeout_sec=12.0, sources=None,
                   include_all_activity=False, full_scan=False):
    """单次聚合峰谷状态、实时额度、智能体活跃状态与订阅条目列表。"""
    peak = query_peak_pricing()
    quota = query_quota_summary(
        data_path, include_live=include_live, timeout_sec=timeout_sec, sources=sources)
    activity = query_agent_activity(
        data_path, include_all=include_all_activity, full_scan=full_scan)
    items = list_items(data_path)
    return {
        "generated_at": peak["beijing_time"],
        "peak": peak,
        "quota": quota,
        "activity": activity,
        "items": items,
    }


def _save_items_atomic(data_path, data, items):
    data["items"] = items
    core.atomic_write_json(data_path, data)


def _validate_item(item):
    if not item.get("name"):
        raise ValueError("条目名称 (name) 不能为空")
    t = item.get("type")
    if t not in ("live", "deadline", "cycle"):
        raise ValueError("不支持的条目类型：%r（可选：live / deadline / cycle）" % (t,))
    if t == "live":
        src = item.get("source")
        if src not in core.LIVE_SOURCES:
            raise ValueError("不支持的数据来源：%r（可选：%s）" % (
                src, ", ".join(core.LIVE_SOURCES.keys())))
        valid_matches = [k for k, _lbl in core.LIVE_SOURCES[src]["matches"]]
        if item.get("match") not in valid_matches:
            raise ValueError("来源 %s 不支持匹配项 %r（可选：%s）" % (
                src, item.get("match"), ", ".join(valid_matches)))
    elif t == "deadline":
        if not core.parse_dt(item.get("due")):
            raise ValueError("deadline 条目需要有效的到期时间 due（格式：YYYY-MM-DD HH:MM）")
    else:
        v = core.cycle_value(item)
        if v is None or v <= 0:
            raise ValueError("cycle 条目需要大于 0 的 cycle_value")
        if item.get("cycle_unit") not in core.UNITS:
            raise ValueError("cycle_unit 必须是 %s 之一" % "/".join(core.UNITS))
        if not core.parse_dt(item.get("anchor")):
            raise ValueError("cycle 条目需要有效的锚点时间 anchor（格式：YYYY-MM-DD HH:MM）")


def add_item(data_path=None, item_dict=None):
    """新增一条额度/订阅/周期条目并原子写入 data.json。"""
    dp = default_data_path(data_path)
    if not isinstance(item_dict, dict):
        raise ValueError("item_dict 必须是对象")
    data = core.load_json_file(dp)
    raw_items = data.get("items") or core.default_items()
    items, _migrated = core.migrate_items(raw_items)
    raw = copy.deepcopy(item_dict)
    raw.setdefault("color", core.PALETTE[len(items) % len(core.PALETTE)])
    if raw.get("type") == "deadline" and not raw.get("start"):
        due_dt = core.parse_dt(raw.get("due"))
        if due_dt:
            from datetime import timedelta
            raw["start"] = (due_dt - timedelta(days=30)).strftime("%Y-%m-%d %H:%M")
    cleaned = core.clean_item(raw)
    _validate_item(cleaned)
    items.append(cleaned)
    _save_items_atomic(dp, data, items)
    return {
        "ok": True,
        "action": "add",
        "index": len(items) - 1,
        "item": cleaned,
        "count": len(items),
        "data_file": os.path.abspath(dp),
    }


def _resolve_item_index(items, index=None, name=None):
    if index is not None:
        idx = int(index)
        if 0 <= idx < len(items):
            return idx
        raise IndexError("条目索引 %d 越界（共 %d 条）" % (idx, len(items)))
    if name:
        target = str(name).strip()
        for i, it in enumerate(items):
            if (it.get("name") or "").strip() == target:
                return i
        raise KeyError("未找到名为 %r 的条目" % target)
    raise ValueError("必须提供 index 或 name 定位条目")


def mutate_item(data_path=None, action=None, index=None, name=None,
                fields=None, target_index=None):
    """更新 / 删除 / 移动指定条目并原子写入 data.json。"""
    dp = default_data_path(data_path)
    if action not in ("update", "delete", "move"):
        raise ValueError("不支持的 action：%r（可选：update / delete / move）" % (action,))
    data = core.load_json_file(dp)
    raw_items = data.get("items") or core.default_items()
    items, _migrated = core.migrate_items(raw_items)
    idx = _resolve_item_index(items, index=index, name=name)

    if action == "delete":
        removed = items.pop(idx)
        _save_items_atomic(dp, data, items)
        return {
            "ok": True,
            "action": "delete",
            "index": idx,
            "removed": removed,
            "count": len(items),
            "data_file": os.path.abspath(dp),
        }

    if action == "move":
        if target_index is None:
            raise ValueError("move 操作需要提供 target_index")
        dst = max(0, min(len(items) - 1, int(target_index)))
        item = items.pop(idx)
        items.insert(dst, item)
        _save_items_atomic(dp, data, items)
        return {
            "ok": True,
            "action": "move",
            "from_index": idx,
            "to_index": dst,
            "item": item,
            "count": len(items),
            "data_file": os.path.abspath(dp),
        }

    # action == "update"
    if not isinstance(fields, dict) or not fields:
        raise ValueError("update 操作需要提供非空 fields 对象")
    merged = copy.deepcopy(items[idx])
    merged.update(fields)
    cleaned = core.clean_item(merged)
    _validate_item(cleaned)
    items[idx] = cleaned
    _save_items_atomic(dp, data, items)
    return {
        "ok": True,
        "action": "update",
        "index": idx,
        "item": cleaned,
        "count": len(items),
        "data_file": os.path.abspath(dp),
    }


def launch_dashboard(app_root=None):
    """后台非阻塞启动桌面看板（优先 dist/Dashboard.exe，其次 pythonw main.py）。"""
    root = os.path.abspath(default_app_root(app_root))
    exe = os.path.join(root, "dist", "Dashboard.exe")
    main_py = os.path.join(root, "main.py")
    if os.path.isfile(exe):
        cmd = [exe]
        mode = "exe"
    elif os.path.isfile(main_py):
        py_dir = os.path.dirname(sys.executable)
        pythonw = os.path.join(py_dir, "pythonw.exe")
        py = pythonw if os.path.isfile(pythonw) else sys.executable
        cmd = [py, main_py]
        mode = "python"
    else:
        raise FileNotFoundError("未找到 dist/Dashboard.exe 或 main.py（搜索目录：%s）" % root)

    flags = 0
    if os.name == "nt":
        flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen(
        cmd,
        cwd=root,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
        close_fds=True,
    )
    return {"ok": True, "mode": mode, "pid": int(proc.pid), "command": cmd, "cwd": root}


# ------------------------------------------------------------------
# 人类可读格式化与命令行入口
# ------------------------------------------------------------------
def _print_result(obj, as_json):
    if as_json:
        print(json.dumps(obj, ensure_ascii=False, indent=2))
        return
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def format_peak_text(res):
    ds = res["deepseek"]
    zm = res["zcode"]
    return (
        "北京时间：%s\n"
        "DeepSeek：[%s] %s\n"
        "ZCode：[%s] %s"
    ) % (res["beijing_time"], ds["badge"], ds["description"], zm["badge"], zm["description"])


def format_activity_text(res):
    lines = ["可见工具：%s" % (", ".join(res["visible"]) if res["visible"] else "无")]
    for name, info in res["tools"].items():
        inst = "已安装" if info["installed"] else "未安装"
        lines.append("- %s：%s（%s / %s）%s" % (
            name, info["state"], inst, info["visibility"],
            (" · " + info["detail"]) if info["detail"] else ""))
    return "\n".join(lines)


def format_quota_text(res):
    lines = ["快照时间：%s" % res["now"]]
    for r in res["rings"]:
        o, i = r["outer_5h"], r["inner"]
        b = (" [%s]" % r["badge"]) if r.get("badge") else ""
        lines.append("- %s%s：5h %s (%s) / %s %s (%s)" % (
            r["key"], b, o["pct"], o["countdown"], i["label"], i["pct"], i["countdown"]))
    for bar in res["bars"]:
        q = (" %s" % bar["quota"]) if bar["quota"] else ""
        lines.append("- %s%s：%s" % (bar["name"], q, bar["remaining"]))
    if res.get("live_errors"):
        lines.append("部分源拉取失败：%s" % json.dumps(res["live_errors"], ensure_ascii=False))
    return "\n".join(lines)


def format_overview_text(res):
    lines = [
        "=== 峰谷状态 ===",
        format_peak_text(res["peak"]),
        "",
        "=== 实时额度 ===",
        format_quota_text(res["quota"]),
        "",
        "=== 智能体活跃状态 ===",
        format_activity_text(res["activity"]),
        "",
        "=== 订阅条目（%d）===" % res["items"]["count"],
    ]
    if not res["items"]["items"]:
        lines.append("- （无）")
    for it in res["items"]["items"]:
        label = it.get("computed_label") or it.get("type") or ""
        remaining = it.get("computed_remaining") or ""
        suffix = (" · " + remaining) if remaining else ""
        lines.append("- [%s] %s（%s）%s" % (
            it.get("index", ""), it.get("name", ""), label, suffix))
    return "\n".join(lines)


def build_parser():
    p = argparse.ArgumentParser(description="AI 额度与智能体看板 CLI")
    p.add_argument("--data", help="data.json 路径（默认 AI_QUOTA_DATA_FILE 或项目目录 data.json）")
    p.add_argument("--json", action="store_true", help="输出 JSON 格式")
    sub = p.add_subparsers(dest="command", required=True)

    pq = sub.add_parser("quota", help="查询实时额度、周期与订阅到期摘要")
    pq.add_argument("--no-live", action="store_true", help="跳过实时网络/CLI 抓取")
    pq.add_argument("--timeout", type=float, default=12.0, help="单次实时抓取总超时秒数")
    pq.add_argument("--sources", nargs="*", help="仅抓取指定来源（codex/antigravity/bigmodel/bailian）")

    pa = sub.add_parser("activity", help="只读查询本机智能体安装状态与活跃三态")
    pa.add_argument("--all", action="store_true", help="包含未安装或隐藏的工具")
    pa.add_argument("--full-scan", action="store_true", help="强制全量刷新缓存")

    sub.add_parser("peak", help="查询 DeepSeek / ZCode 当前北京时间峰谷 5 折状态")

    po = sub.add_parser("overview", help="一次聚合峰谷状态、实时额度、智能体活跃状态与订阅条目")
    po.add_argument("--no-live", action="store_true", help="跳过实时网络/CLI 抓取")
    po.add_argument("--timeout", type=float, default=12.0, help="单次实时抓取总超时秒数")
    po.add_argument("--sources", nargs="*", help="仅抓取指定来源（codex/antigravity/bigmodel/bailian）")
    po.add_argument("--all", action="store_true", help="活跃状态包含未安装或隐藏的工具")
    po.add_argument("--full-scan", action="store_true", help="强制全量刷新活跃探测缓存")

    pi = sub.add_parser("items", help="管理 data.json 条目")
    isub = pi.add_subparsers(dest="subcmd", required=True)
    isub.add_parser("list", help="列出全部条目")

    padd = isub.add_parser("add", help="添加条目")
    padd.add_argument("--name", required=True)
    padd.add_argument("--type", required=True, choices=("live", "deadline", "cycle"))
    padd.add_argument("--group", default="")
    padd.add_argument("--color", default="")
    padd.add_argument("--start", default="")
    padd.add_argument("--due", default="")
    padd.add_argument("--cycle-value", type=float, default=1)
    padd.add_argument("--cycle-unit", default="天")
    padd.add_argument("--anchor", default="")
    padd.add_argument("--source", default="")
    padd.add_argument("--match", default="")

    pup = isub.add_parser("update", help="更新条目")
    pup.add_argument("--index", type=int)
    pup.add_argument("--name")
    pup.add_argument("--fields", required=True, help="JSON 对象字符串，如 '{\"due\":\"2027-06-01 00:00\"}'")

    prm = isub.add_parser("remove", help="删除条目")
    prm.add_argument("--index", type=int)
    prm.add_argument("--name")

    pmv = isub.add_parser("move", help="移动条目顺序")
    pmv.add_argument("--index", type=int)
    pmv.add_argument("--name")
    pmv.add_argument("--to", type=int, required=True)

    pl = sub.add_parser("launch", help="后台启动桌面看板")
    pl.add_argument("--app-root", help="看板项目根目录")
    return p


def main(argv=None):
    _configure_stdio_utf8()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "peak":
            res = query_peak_pricing()
            if args.json:
                _print_result(res, True)
            else:
                print(format_peak_text(res))
        elif args.command == "activity":
            res = query_agent_activity(args.data, include_all=args.all, full_scan=args.full_scan)
            if args.json:
                _print_result(res, True)
            else:
                print(format_activity_text(res))
        elif args.command == "quota":
            res = query_quota_summary(
                args.data, include_live=not args.no_live,
                timeout_sec=args.timeout, sources=args.sources)
            if args.json:
                _print_result(res, True)
            else:
                print(format_quota_text(res))
        elif args.command == "overview":
            res = query_overview(
                args.data, include_live=not args.no_live,
                timeout_sec=args.timeout, sources=args.sources,
                include_all_activity=args.all, full_scan=args.full_scan)
            if args.json:
                _print_result(res, True)
            else:
                print(format_overview_text(res))
        elif args.command == "items":
            if args.subcmd == "list":
                _print_result(list_items(args.data), args.json)
            elif args.subcmd == "add":
                item = {
                    "name": args.name,
                    "type": args.type,
                    "group": args.group,
                    "color": args.color or None,
                    "start": args.start,
                    "due": args.due,
                    "cycle_value": args.cycle_value,
                    "cycle_unit": args.cycle_unit,
                    "anchor": args.anchor,
                    "source": args.source,
                    "match": args.match,
                }
                if not item["color"]:
                    item.pop("color", None)
                _print_result(add_item(args.data, item), args.json)
            elif args.subcmd == "update":
                fields = json.loads(args.fields)
                _print_result(mutate_item(
                    args.data, "update", index=args.index, name=args.name, fields=fields), args.json)
            elif args.subcmd == "remove":
                _print_result(mutate_item(
                    args.data, "delete", index=args.index, name=args.name), args.json)
            elif args.subcmd == "move":
                _print_result(mutate_item(
                    args.data, "move", index=args.index, name=args.name, target_index=args.to), args.json)
        elif args.command == "launch":
            _print_result(launch_dashboard(args.app_root), args.json)
        return 0
    except Exception as exc:
        err = {"ok": False, "error": str(exc)}
        if args.json:
            print(json.dumps(err, ensure_ascii=False))
        else:
            print("错误：%s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
