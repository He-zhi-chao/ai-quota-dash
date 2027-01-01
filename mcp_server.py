# -*- coding: utf-8 -*-
"""AI 额度与智能体看板 — 零依赖 Stdio MCP Server（JSON-RPC 2.0）。

兼容协议版本 2024-11-05 与 2025-03-26；严格使用二进制 stdin/stdout + UTF-8，
诊断信息仅输出到 stderr，绝不污染 stdout JSON-RPC 通道。
"""

import argparse
import json
import os
import sys

import cli

SERVER_NAME = "ai-quota-dashboard"
SERVER_VERSION = "2.2.1"
SUPPORTED_PROTOCOLS = ("2025-03-26", "2024-11-05")

TOOLS = [
    {
        "name": "get_quota_summary",
        "description": "查询 AI 编程工具（Codex / Antigravity / ZCode / Token Plan）的实时剩余额度、重置倒计时与订阅到期进度。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_live": {
                    "type": "boolean",
                    "description": "是否实时抓取各平台/本机额度（默认 true；false 时仅计算本地周期/到期条目）。",
                    "default": True,
                },
                "timeout_sec": {
                    "type": "number",
                    "description": "实时抓取总超时时间（秒，默认 12）。",
                    "default": 12,
                },
                "sources": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["codex", "antigravity", "bigmodel", "bailian"]},
                    "description": "可选：仅抓取指定数据源。",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_agent_activity",
        "description": "纯只读检测本机 7 个智能体工具（Codex / ZCode / Antigravity / DSH / Gemini / TRAE / Claude）的安装状态与运行三态（working / idle / offline），不触碰凭证、不联网。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_all": {
                    "type": "boolean",
                    "description": "是否包含未安装或隐藏的工具（默认 false，仅返回可见工具）。",
                    "default": False,
                },
                "full_scan": {
                    "type": "boolean",
                    "description": "是否强制忽略缓存做全量刷新（默认 false）。",
                    "default": False,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_peak_pricing",
        "description": "查询当前北京时间（UTC+8）下 DeepSeek 与 ZCode 的峰谷 5 折时段状态及下一切换时间。",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "list_items",
        "description": "列出看板 data.json 中所有额度、周期与订阅到期条目（含 0-based 索引和当前剩余时间）。",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "add_item",
        "description": "向看板 data.json 添加一条新的订阅到期（deadline）、周期重置（cycle）或实时额度（live）条目（原子写入）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "条目显示名称。"},
                "type": {"type": "string", "enum": ["deadline", "cycle", "live"], "description": "条目类型。"},
                "group": {"type": "string", "description": "可选编组（如 Codex / Antigravity / ZCode）。"},
                "color": {"type": "string", "description": "可选颜色（#rrggbb）。"},
                "start": {"type": "string", "description": "deadline 类型可选：开始时间 YYYY-MM-DD HH:MM。"},
                "due": {"type": "string", "description": "deadline 类型必填：到期时间 YYYY-MM-DD HH:MM。"},
                "cycle_value": {"type": "number", "description": "cycle 类型必填：周期数值（>0）。"},
                "cycle_unit": {"type": "string", "enum": ["小时", "天", "周", "月"], "description": "cycle 类型必填：周期单位。"},
                "anchor": {"type": "string", "description": "cycle 类型必填：一次已知重置时刻 YYYY-MM-DD HH:MM。"},
                "source": {"type": "string", "enum": ["codex", "antigravity", "bigmodel", "bailian"], "description": "live 类型必填：数据源。"},
                "match": {"type": "string", "description": "live 类型必填：匹配键（如 primary/secondary/5h/weekly/3/5/6/1/month）。"},
            },
            "required": ["name", "type"],
            "additionalProperties": False,
        },
    },
    {
        "name": "update_or_remove_item",
        "description": "更新、删除或调整看板 data.json 中指定条目的顺序（按 0-based index 或精确 name 定位，原子写入）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["update", "delete", "move"], "description": "操作类型。"},
                "index": {"type": "integer", "description": "条目 0-based 索引（与 name 二选一）。"},
                "name": {"type": "string", "description": "条目精确名称（与 index 二选一）。"},
                "fields": {"type": "object", "description": "update 操作要修改的字段对象。"},
                "target_index": {"type": "integer", "description": "move 操作的目标 0-based 索引。"},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
    {
        "name": "launch_dashboard",
        "description": "后台启动或聚焦 Windows 桌面「仪表盘」悬浮窗（优先 dist/Dashboard.exe，其次 pythonw main.py）。",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
]


def _write_message(msg):
    raw = (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8")
    sys.stdout.buffer.write(raw)
    sys.stdout.buffer.flush()


def _text_result(data, is_error=False):
    return {
        "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}],
        "isError": bool(is_error),
    }


def _dispatch_tool(name, args, data_path, app_root):
    args = args if isinstance(args, dict) else {}
    if name == "get_quota_summary":
        return cli.query_quota_summary(
            data_path=data_path,
            include_live=bool(args.get("include_live", True)),
            timeout_sec=float(args.get("timeout_sec", 12.0)),
            sources=args.get("sources"),
        )
    if name == "get_agent_activity":
        return cli.query_agent_activity(
            data_path=data_path,
            include_all=bool(args.get("include_all", False)),
            full_scan=bool(args.get("full_scan", False)),
        )
    if name == "get_peak_pricing":
        return cli.query_peak_pricing()
    if name == "list_items":
        return cli.list_items(data_path=data_path)
    if name == "add_item":
        return cli.add_item(data_path=data_path, item_dict=args)
    if name == "update_or_remove_item":
        return cli.mutate_item(
            data_path=data_path,
            action=args.get("action"),
            index=args.get("index"),
            name=args.get("name"),
            fields=args.get("fields"),
            target_index=args.get("target_index"),
        )
    if name == "launch_dashboard":
        return cli.launch_dashboard(app_root=app_root)
    raise ValueError("未知工具：%s" % name)


def handle_request(req, data_path=None, app_root=None):
    """处理单条 JSON-RPC 请求；通知类消息返回 None。"""
    if not isinstance(req, dict):
        return {"jsonrpc": "2.0", "id": None,
                "error": {"code": -32600, "message": "Invalid Request"}}
    method = req.get("method")
    has_id = "id" in req
    req_id = req.get("id")
    params = req.get("params") or {}

    if not has_id:
        # JSON-RPC 通知（如 notifications/initialized）不回复
        return None

    if method == "initialize":
        req_ver = params.get("protocolVersion") if isinstance(params, dict) else None
        proto = req_ver if req_ver in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": proto,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        t_name = params.get("name") if isinstance(params, dict) else None
        t_args = params.get("arguments") if isinstance(params, dict) else {}
        try:
            res = _dispatch_tool(t_name, t_args, data_path, app_root)
            return {"jsonrpc": "2.0", "id": req_id, "result": _text_result(res, False)}
        except Exception as exc:
            return {"jsonrpc": "2.0", "id": req_id,
                    "result": _text_result({"ok": False, "error": str(exc)}, True)}

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": "Method not found: %s" % method},
    }


def serve(data_path=None, app_root=None):
    for raw_line in sys.stdin.buffer:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line.decode("utf-8"))
        except Exception as exc:
            _write_message({
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "Parse error: %s" % exc},
            })
            continue
        try:
            resp = handle_request(req, data_path=data_path, app_root=app_root)
        except Exception as exc:
            print("[mcp_server] unhandled error: %s" % exc, file=sys.stderr, flush=True)
            resp = {
                "jsonrpc": "2.0",
                "id": req.get("id") if isinstance(req, dict) else None,
                "error": {"code": -32603, "message": str(exc)},
            }
        if resp is not None:
            _write_message(resp)


def main(argv=None):
    parser = argparse.ArgumentParser(description="AI 额度与智能体看板 MCP Stdio Server")
    parser.add_argument("--data", default=os.environ.get("AI_QUOTA_DATA_FILE"),
                        help="data.json 路径")
    parser.add_argument("--app-root", default=os.environ.get("AI_QUOTA_APP_ROOT"),
                        help="桌面看板项目根目录（用于 launch_dashboard）")
    args = parser.parse_args(argv)
    serve(data_path=args.data, app_root=args.app_root)


if __name__ == "__main__":
    main()
