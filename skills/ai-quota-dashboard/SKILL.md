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

优先调用已挂载的 **`ai-quota-dashboard` MCP 工具**；如果当前环境未挂载 MCP 服务，再回退到命令行 `python cli.py --json <subcommand>`。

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

```bash
python cli.py --json quota
python cli.py --json quota --no-live
python cli.py --json activity
python cli.py --json activity --all
python cli.py --json peak
python cli.py --json items list
python cli.py --json items add --name "Cursor" --type deadline --due "2027-06-01 00:00"
python cli.py --json items update --name "Cursor" --fields '{"due":"2027-07-01 00:00"}'
python cli.py --json items remove --name "Cursor"
python cli.py --json launch
```

> 若通过全局 Skill 目录（`~/.agents/skills/ai-quota-dashboard/`）调用，请先读取同目录下的 `LOCAL_PATH.txt` 获取本机真实的 `cli.py` 与 `data.json` 路径，再执行上述命令或传入 `--data <data.json路径>`。

## 3. 安全边界

- **严禁**直接读取、打印或上传用户本机登录凭据文件（例如 `~/.codex/auth.json`、`~/.zcode/v2/config.json`）。
- 所有 `data.json` 变更必须通过 `add_item` / `update_or_remove_item` 或 `cli.py items ...`（底层使用原子写入 `os.replace`），不要手动覆盖写 `data.json`。
- 修改或删除条目前，如目标名称不唯一或用户未确认要删除的具体条目，先调用 `list_items` 确认索引与名称。
