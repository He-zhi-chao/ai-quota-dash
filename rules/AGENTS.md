当用户询问 AI 编程工具剩余额度、重置时间、DeepSeek/ZCode 峰谷 5 折、本机智能体安装/活跃状态、订阅到期管理或打开桌面「仪表盘」时，优先调用 `ai-quota-dashboard` 插件提供的 MCP 工具（无 MCP 时回退 `cli.py`）。

严禁直接读取或输出 `~/.codex/auth.json`、`~/.zcode/v2/config.json` 等本机登录凭据文件；修改 `data.json` 条目必须通过插件提供的原子写入工具（`add_item` / `update_or_remove_item`），不得手写覆写。
