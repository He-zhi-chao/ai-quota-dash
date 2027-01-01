---
name: ai-quota-dashboard
description: >-
  Query real-time AI coding tool quotas (Codex, Antigravity, ZCode, Alibaba Cloud Bailian Token Plan),
  check DeepSeek and ZCode 50% off-peak pricing windows (Beijing UTC+8), inspect which local AI agents
  (Codex, ZCode, Antigravity, DSH, Gemini, TRAE, Claude) are installed or actively working, manage
  subscription/cycle/live items in data.json, and launch the Windows desktop dashboard HUD.
  Activate whenever the user asks about AI quota, remaining tokens/credits, reset countdown,
  5折/峰谷时段, active AI agents, subscription reminders, or opening the 仪表盘.
---

# AI 额度与智能体看板（ai-quota-dashboard）

优先直接调用已挂载的 **`ai-quota-dashboard` MCP 工具**，避免触发命令行沙盒审批。在 DSH 等带命名空间前缀的客户端中，MCP 工具名可能显示为 `mcp__ai-quota-dashboard__<tool_name>`（如 `mcp__ai-quota-dashboard__get_quota_summary`）；如果当前环境未挂载 MCP 服务，再按第 2 节的路径查找顺序定位 `cli.py`，回退到命令行调用。

## 1. MCP 工具清单（优先使用）

| 工具名 | 作用 | 常用参数 |
| --- | --- | --- |
| `get_quota_summary` | 查询实时剩余额度、重置倒计时与订阅到期进度 | `include_live`（默认 `true`）、`timeout_sec`（默认 `12`）、`sources`（可选） |
| `get_agent_activity` | 纯只读检测本机 7 个智能体安装状态与三态（`working` / `idle` / `offline`） | `include_all`（默认 `false`）、`full_scan`（默认 `false`） |
| `get_peak_pricing` | 查询北京时间（UTC+8）下 DeepSeek 与 ZCode 峰谷 5 折状态与下一切换时间 | 无 |
| `list_items` | 列出 `data.json` 中全部条目（含 0-based `index`） | 无 |
| `add_item` | 添加 `deadline` / `cycle` / `live` 条目（原子写入） | `name`, `type`, 及对应字段（如 `due`、`cycle_value`/`cycle_unit`/`anchor`、`source`/`match`） |
| `update_or_remove_item` | 更新、删除或移动指定条目（原子写入） | `action`（`update`/`delete`/`move`）, `index` 或 `name`, `fields`, `target_index` |
| `launch_dashboard` | 后台启动或聚焦 Windows 桌面「仪表盘」悬浮窗 | 无 |

## 2. 无 MCP 时的 CLI 回退

未配置 MCP Server、需要通过 CLI 兜底调用时，优先单次执行 `cli.py --json overview` 获取峰谷状态、实时额度、智能体活跃状态与订阅条目的完整总览，避免连续调用 3~4 次命令；严禁在用户工作区创建临时中转文件（如 `_quota_test.json`）。

按以下优先级定位 `cli.py`（下文以 `<cli.py路径>` 代指定位结果）：

1. **当前目录的 `LOCAL_PATH.txt`**：先检查当前目录是否存在由安装脚本生成的 `LOCAL_PATH.txt`（优先适配通过全局 `~/.agents/skills/ai-quota-dashboard/` 安装的 Codex / DSH），若存在则读取其中记录的本地 `cli.py` 与 `data.json` 路径。
2. **相对当前 SKILL.md 所在目录**：若不存在 `LOCAL_PATH.txt`，则相对于当前 SKILL.md 所在目录查找 `../../cli.py`（适配不运行安装脚本、直接从仓库目录加载的场景）。
3. **当前工作目录**：最后回退到当前目录下的 `cli.py`。

```bash
python <cli.py路径> --json overview
python <cli.py路径> --json overview --no-live
python <cli.py路径> --json peak
python <cli.py路径> --json quota
python <cli.py路径> --json quota --no-live
python <cli.py路径> --json activity
python <cli.py路径> --json activity --all
python <cli.py路径> --json items list
python <cli.py路径> --json items add --name "Cursor" --type deadline --due "2027-06-01 00:00"
python <cli.py路径> --json items update --name "Cursor" --fields '{"due":"2027-07-01 00:00"}'
python <cli.py路径> --json items remove --name "Cursor"
python <cli.py路径> --json launch
```

> 若使用独立打包的 `Dashboard.exe`，可通过环境变量 `AI_QUOTA_DATA_FILE` 指定其同目录下的 `data.json` 路径。

## 3. 安全边界

- **严禁**直接读取、打印或上传用户本机登录凭据文件（例如 `~/.codex/auth.json`、`~/.zcode/v2/config.json`）。
- 所有 `data.json` 变更必须通过 `add_item` / `update_or_remove_item` 或 `cli.py items ...`（底层使用原子写入 `os.replace`），不要手动覆盖写 `data.json`。
- 修改或删除条目前，如目标名称不唯一或用户未确认要删除的具体条目，先调用 `list_items` 确认索引与名称。
