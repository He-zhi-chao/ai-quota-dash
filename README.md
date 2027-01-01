# ai-quota-dash（AI 额度与智能体看板）

轻量级 Windows 桌面 AI 额度与活跃状态悬浮看板 + 多智能体 MCP / CLI 插件：实时汇总 Codex、Antigravity、ZCode、Token Plan 等额度与订阅到期时间，纯本地只读、不上传凭证；单文件 EXE 仅约 **13.9 MB**。

![预览图](docs/preview.png)

> 界面预览：支持完整液态玻璃面板、顶边灵动岛与侧边 HUD 三种形态。

## 核心特性

- **真·黑曜石液态玻璃（Liquid Glass）**：基于 Python 后端 + Windows 原生 WebView2（pywebview）+ HTML/CSS/SVG GPU 加速渲染，支持 Win32 实时亚克力背景虚化、可调玻璃通透度，以及「液态玻璃 / 经典哑光」一键切换。
- **统一极简圆环瓷砖 HUD**：融合柔和翡翠绿 OLED 发光细环、自适应 5h 单 / 双环切换、Codex / Antigravity / ZCode / Claude 只读自动探测、Token Plan 底部双行对齐显示，以及 DeepSeek / ZCode 峰谷 5 折提醒。
- **三态活跃栏与三向磁吸灵动岛**：Win32 进程与窗口标题轻量探测（离线 / 在线待命 / 干活中三态）；支持顶边 54px 横向灵动岛与左右 60px 侧边 HUD（三组渐隐分隔线）、磁吸阻力光带、140ms 抽屉动画与自动半隐藏探头，适配多显示器。
- **多智能体原生插件生态**：内置无 GUI 依赖的 `core/` 核心包，提供标准 MCP Server（`mcp_server.py`）、命令行工具（`cli.py`）、Skill 规范（`skills/ai-quota-dashboard`）以及 Windows 一键安装脚本（`安装插件.bat` / `install-plugin.ps1`），让 AI 助手也能直接查询剩余额度。
- **轻量与原生体验**：系统托盘、单实例互斥锁、开机自启、八方向自由缩放与位置持久化；PyInstaller 精简打包约 **13.9 MB**，附带 **31 项单元测试**。

## 快速开始

### 1. 直接运行（推荐）

前往 GitHub **Releases** 下载最新的 `Dashboard.exe`，双击即可使用（Windows 10 / 11）：

- 单文件绿色版，无需安装 Python；Win11 自带 WebView2 Runtime，Win10 如缺失请安装 Microsoft Edge WebView2 Runtime。
- 首次运行会在 exe 同目录生成 `data.json`（条目、窗口与材质配置）；支持系统托盘、单实例运行与开机自启。
- 拖动靠近屏幕顶 / 左 / 右边缘即可吸附为灵动岛或侧边 HUD，可在设置中切换常驻 / 半隐藏探头与经典哑光模式。

> 提示：PyInstaller 单文件 EXE 偶发被 Windows Defender 误报为未知程序，属于打包工具常见误报；如介意可改用源码运行。

### 2. 源码运行

需要 Python 3.10+ 与 Windows 10 / 11 的 **WebView2 Runtime**（Win11 默认内置）：

```bash
pip install -r requirements.txt
python main.py
# 或双击 启动.bat（后台静默启动）
```

经典 Tk 轻量版仍保留在 `quota_timer.py`，可执行 `python quota_timer.py` 独立运行（可选安装 Pillow 获得 4× 超采样发光环）；主版与经典版默认共享同目录 `data.json`。

### 3. 多智能体 / MCP 插件

Antigravity / Codex / DSH / Claude Code 的安装与接入方式见「[智能体插件与 CLI 接入](#智能体插件与-cli-接入)」。

## 项目结构

```text
ai-quota-dash/
├─ main.py                     # v2 主入口：pywebview 窗口 / 系统托盘 / 单实例 / Win32 拖拽缩放吸附 / JS API 桥接
├─ backend.py                  # v2 后端服务：并发额度拉取、原子写盘、错误透传与增量状态快照
├─ ui/
│  └─ index.html               # 单文件 HTML/CSS/SVG 液态玻璃前端（统一圆环瓷砖、灵动岛 / 侧边 HUD）
├─ core/                       # 无 GUI 依赖的核心共享包
│  ├─ config.py                # 配置、默认条目、配色与几何常量
│  ├─ time_rules.py            # 重置 / 周期 / 到期时间规则与 DeepSeek / ZCode 峰谷计算
│  ├─ fetchers.py              # Codex / Antigravity / ZCode / Token Plan 实时额度抓取
│  ├─ activity.py              # 三态活跃探测（本地日志 / 进程 / 窗口标题）与 Claude 只读识别
│  └─ win32.py                 # Win32 原生能力（多显示器、圆角、亚克力、进程与窗口枚举）
├─ quota_timer.py              # 保留的经典 Tk 轻量版（可独立运行，复用 core/）
├─ mcp_server.py               # 零第三方依赖 Stdio MCP Server（7 个工具）
├─ cli.py                      # 命令行工具与共享查询 / 编辑服务层
├─ skills/
│  └─ ai-quota-dashboard/
│     └─ SKILL.md              # 通用 Agent Skill 规范
├─ plugin.json                 # Antigravity 插件清单（2.2.1）
├─ .claude-plugin/plugin.json  # Claude Code 插件清单
├─ mcp_config.json / .mcp.json # 通用 MCP 配置模板 / Claude Code 插件自动识别配置
├─ rules/AGENTS.md             # 插件级安全规则
├─ assets/logo.png             # 插件图标
├─ install-plugin.ps1          # 一键安装 / 卸载脚本（Antigravity / Skill / Codex / DSH MCP）
├─ 安装插件.bat                # 双击一键安装插件、通用 Skill 与 Codex / DSH MCP
├─ 启动.bat                    # 源码方式后台静默启动（main.py）
├─ build.bat                   # PyInstaller 单文件瘦身打包脚本
├─ requirements.txt            # 运行依赖（pywebview；Pillow 仅经典 Tk 版可选）
├─ requirements-build.txt      # 打包依赖（requirements.txt + PyInstaller）
├─ tests/
│  ├─ test_core.py             # 核心时间规则、迁移、原子写盘与活跃探测单测
│  ├─ test_backend.py          # 并发推送、错误保留、退避重试与稳态快照单测
│  └─ test_agent_plugin.py     # 插件清单、MCP 端到端与 CLI JSON 端到端测试
├─ docs/
│  └─ preview.png              # README 预览图（脱敏示例数据）
├─ .github/workflows/release.yml # GitHub Actions：单测 → 打包 Dashboard.exe → 发布 Release
├─ LICENSE                     # MIT 开源协议
└─ README.md
```

## 智能体插件与 CLI 接入

### 安装与接入

> 前提：本机已安装 Python 3.10+；`mcp_server.py` 与 `cli.py` 仅依赖 Python 标准库，无需额外 `pip install`。

#### 方式一：Windows 一键安装（推荐，覆盖 Antigravity / Codex / DSH）

直接双击仓库根目录的 `安装插件.bat` 即可完成配置：

- 自动将完整插件与本机路径配置写入 Antigravity（`%USERPROFILE%\.gemini\config\plugins\ai-quota-dashboard`），包含 `mcp_config.json`。
- 自动将通用 Skill 写入 `%USERPROFILE%\.agents\skills\ai-quota-dashboard`，Codex 与 DSH 默认自动扫描该目录，新开对话即可直接查额度（DSH 无需在「添加插件」弹窗中手动添加，Codex 的 `config.toml` 也由脚本自动维护，无需手动编辑）。
- 检测到 `%USERPROFILE%\.codex` 或 `%USERPROFILE%\.dsh` 时，自动写入原生 MCP 配置（Codex 的 `~/.codex/config.toml` 标记块、DSH 的 `~/.dsh/cordis.patch.yml` 补丁项），优先直接调用 MCP 工具，免去命令行沙盒审批。
- 若后续移动了项目文件夹位置，重新双击一次 `安装插件.bat` 即可刷新路径。

#### 方式二：官方方式直接导入（Claude Code / Antigravity）

- **Claude Code**：直接加载仓库根目录（例如 `claude --plugin-dir <本仓库路径>` 或 `claude plugin add <本仓库路径>`），会自动识别 `.claude-plugin/`、`.mcp.json` 与 `skills/`。
- **Antigravity**：除双击安装脚本外，也支持使用官方命令 `/plugin install <本地路径或 GitHub 仓库地址>` 导入。

<details>
<summary>进阶：install-plugin.ps1 高级参数与卸载</summary>

`安装插件.bat` 等价于 `install-plugin.ps1 -Target all`，也可按需在 PowerShell 中手动调用：

```powershell
# 目标选择：antigravity | skills | codex | dsh | all（默认 antigravity）
powershell -ExecutionPolicy Bypass -File .\install-plugin.ps1 -Target all
powershell -ExecutionPolicy Bypass -File .\install-plugin.ps1 -Target codex
powershell -ExecutionPolicy Bypass -File .\install-plugin.ps1 -Target dsh

# 指定 Python 解释器（Python 未加入 PATH 时）
powershell -ExecutionPolicy Bypass -File .\install-plugin.ps1 -Target all -PythonExe "<python.exe路径>"

# 指定数据文件（绿色版 EXE 用户可指向其同目录的 data.json）
powershell -ExecutionPolicy Bypass -File .\install-plugin.ps1 -Target all -DataFile "<data.json路径>"

# 卸载 Antigravity 插件、通用 Skill 及受管的 Codex / DSH MCP 配置
powershell -ExecutionPolicy Bypass -File .\install-plugin.ps1 -Target all -Uninstall
```

- `-Target antigravity` 仅安装 Antigravity 插件；`-Target skills` 仅写入通用 Skill；`-Target codex` / `-Target dsh` 写入对应原生 MCP 配置；`-Target all` 同时处理以上全部，并在检测到 `~/.codex` 或 `~/.dsh` 目录时自动配置对应客户端。
- 安装脚本会在通用 Skill 目录生成 `LOCAL_PATH.txt`，记录本机 `cli.py` 与 `data.json` 路径；Codex 与 DSH 配置通过起止标记块管理，重复运行会原地更新，`-Uninstall` 仅移除脚本写入的标记块，不破坏你的其他配置。

</details>

<details>
<summary>进阶：手动配置 MCP Server 与 CLI 命令</summary>

适用于 Cursor、Windsurf 及其他支持 stdio MCP Server 的客户端。复制仓库内 `mcp_config.json`，将 `<仓库目录>` 替换为本仓库实际路径后填入客户端配置：

```json
{
  "mcpServers": {
    "ai-quota-dashboard": {
      "command": "python",
      "args": ["<仓库目录>/mcp_server.py"],
      "env": {
        "AI_QUOTA_DATA_FILE": "<仓库目录>/data.json",
        "AI_QUOTA_APP_ROOT": "<仓库目录>"
      }
    }
  }
}
```

- `AI_QUOTA_DATA_FILE`：指定插件读写的 `data.json`。使用独立打包的 `Dashboard.exe` 时，指向其同目录下的 `data.json`（如 `<exe所在目录>/data.json`），即可与看板共用同一份数据；未设置时默认读取仓库根目录的 `data.json`。
- `AI_QUOTA_APP_ROOT`：可选，供 `launch_dashboard` 定位桌面看板工程根目录。

无 MCP 时优先单次调用 `overview` 获取完整总览（峰谷状态 + 实时额度 + 智能体活跃状态 + 订阅条目），避免连续多次命令；其余子命令可按需单独调用（将 `<cli.py路径>` 替换为实际路径）：

```bash
python <cli.py路径> --json overview
python <cli.py路径> --json overview --no-live
python <cli.py路径> --json quota
python <cli.py路径> --json quota --no-live
python <cli.py路径> --json activity
python <cli.py路径> --json activity --all
python <cli.py路径> --json peak
python <cli.py路径> --json items list
python <cli.py路径> --json items add --name "Cursor" --type deadline --due "2027-06-01 00:00"
python <cli.py路径> --json items update --name "Cursor" --fields '{"due":"2027-07-01 00:00"}'
python <cli.py路径> --json items move --name "Cursor" --to 0
python <cli.py路径> --json items remove --name "Cursor"
python <cli.py路径> --json launch
```

> `--data <data.json路径>` 与 `--json` 需放在子命令之前（如 `python cli.py --data .\dist\data.json --json items list`）。SKILL.md 定位 `cli.py` 的顺序为：当前目录 `LOCAL_PATH.txt` → 相对 SKILL.md 的 `../../cli.py` → 当前工作目录 `cli.py`。

</details>

### 对话示例

- 「查一下我现在的 Codex、Antigravity、ZCode 和 Token Plan 剩余额度」
- 「现在北京时间是 DeepSeek / ZCode 的 5 折低谷期吗？下次切换是什么时候？」
- 「看看本机安装了哪些智能体工具、哪些正在干活？」
- 「帮我把订阅 `Cursor`（2027-06-01 到期）加到看板里」/「把某订阅的到期日改到下个月」
- 「帮我打开桌面仪表盘」

### 暴露的 7 个 MCP 工具

| 工具名 | 作用 | 常用参数 / 返回要点 |
| --- | --- | --- |
| `get_quota_summary` | 并发查询实时剩余额度、重置倒计时与订阅到期进度 | `include_live`（默认 `true`）、`timeout_sec`（默认 `12`）、`sources`（可选）；返回 `has_5h_limit`、`single_ring`、`sources_meta`、`bars`、`live_errors`、`peak_pricing` |
| `get_agent_activity` | 纯只读检测本机 7 个智能体安装状态与三态（`working` / `idle` / `offline`） | `include_all`（默认 `false`）、`full_scan`（默认 `false`）；返回各工具 `installed`、`install_basis`、`state`、`detail`、`age_sec` |
| `get_peak_pricing` | 查询北京时间（UTC+8）下 DeepSeek 与 ZCode 峰谷 5 折状态与下一切换时间 | 无参数；返回 `beijing_time`、`deepseek`、`zcode` |
| `list_items` | 列出 `data.json` 全部条目（含 0-based `index` 与剩余时间计算） | 无参数 |
| `add_item` | 添加 `deadline` / `cycle` / `live` 条目（底层原子写入） | `name`、`type`（必填）及对应字段：`due`/`start`、`cycle_value`/`cycle_unit`/`anchor`、`source`/`match` |
| `update_or_remove_item` | 更新、删除或调整条目顺序（底层原子写入） | `action`（`update`/`delete`/`move`）、`index` 或 `name`、`fields`、`target_index` |
| `launch_dashboard` | 后台启动或聚焦 Windows 桌面「仪表盘」悬浮窗 | 无参数；优先启动 `dist/Dashboard.exe`，其次 `pythonw main.py` |

### `data.json` 路径对齐与排查

- **源码版与绿色 EXE 数据分离**：源码运行与直接加载仓库内 `skills/ai-quota-dashboard` 默认读写 `<仓库>/data.json`，绿色版 `Dashboard.exe` 默认读写 `<exe所在目录>/data.json`。若需插件同步绿色版数据，在 MCP 配置中设置 `env.AI_QUOTA_DATA_FILE` 指向 `<exe所在目录>/data.json`；使用 `install-plugin.ps1` 时传入 `-DataFile "<data.json路径>"`（脚本优先选择 `<仓库>/data.json`，不存在时自动回退到 `<仓库>/dist/data.json`）。
- **插件列表未出现**：安装后重启或刷新客户端，并在 Plugins / Customizations 中确认「AI 额度与智能体看板」已启用；重新执行安装脚本可覆盖升级。
- **提示找不到 Python**：确认 `python --version` ≥ 3.10 且已加入 `PATH`，或安装时传入 `-PythonExe "<python.exe路径>"`。
- **`Token Plan` 显示登录过期**：在本机重新登录 `bailian-cli` 后刷新即可，不影响其他数据源。
- **`Antigravity` 额度读取失败**：该数据源依赖 Antigravity 桌面端运行产生的本地 `language_server` 会话，打开桌面端后会自动恢复。

## 打包为 Windows EXE

使用 PyInstaller 单文件、无控制台打包，并通过 `--add-data "ui;ui"` 将前端资源打入 exe：

```bash
pip install -r requirements.txt
pip install -r requirements-build.txt
pyinstaller --noconfirm --onefile --windowed --name Dashboard --icon=app.ico ^
  --add-data "ui;ui" --collect-all webview --collect-all pythonnet --collect-all clr_loader --hidden-import clr ^
  --exclude-module tkinter --exclude-module _tkinter --exclude-module PIL ^
  --exclude-module numpy --exclude-module cryptography --exclude-module pytest ^
  --exclude-module scipy --exclude-module matplotlib --exclude-module pandas main.py
```

也可以直接双击 `build.bat` 自动执行同等打包流程，产物位于 `dist\Dashboard.exe`。

- 打包态 `APP_DIR` 取 `os.path.dirname(sys.executable)`，`data.json` 始终读写于 exe 同目录；
- 前端资源通过 `sys._MEIPASS/ui/index.html` 定位，由 `main.py` 的 `_resource_dir()` 加载；
- `data.json` 不会被打进 exe，首次运行自动生成默认条目（含通用占位名 `订阅 ①` / `订阅 ②`）。

## 隐私与安全

- 所有登录凭证与活跃检测日志仅在本地读取：Codex 读取 `~/.codex/auth.json` 的登录令牌，ZCode 读取 `~/.zcode/v2/config.json` 的 API Key；活跃状态仅查看本地会话 / 日志文件的修改时间或日志尾部状态（不读取对话内容），以及本机进程名与可见窗口标题（仅本地内存比对，不保存、不上传）。
- 除直接请求对应官方额度接口（ChatGPT 用量接口、智谱 BigModel 额度接口、本机 Antigravity `language_server` 的 `RetrieveUserQuotaSummary`、本机 `bailian-cli`）外，不向任何第三方上传数据。
- 所有配置与状态仅保存在本机 `data.json`，不会上传到任何服务器。
- `data.json` 中可能包含你的订阅名称与到期日，请勿提交到公开仓库（已在 `.gitignore` 中忽略）。

## 更新说明

### v2.2.1

- **展开版 `Token Plan` 底部两行对齐**：有明确到期时间时，底部统一显示「`剩余 XX天` + `到期 YYYY-MM-DD`」，与另外两张订阅卡片顶部圆环齐平、底部基线对齐
- **灵动岛与侧边 HUD 三组渐隐分隔线**：在「左 3 主力 / 中 4 伴随 / 右 3 订阅」之间增加两头渐隐的冰蓝微光渐变线，分区层次更清晰
- **更紧凑的体量与外框层次**：顶部灵动岛收紧至 `54px`、侧边 HUD 收紧至 `60px`（默认高 `446px`）；外露边叠加三层内倒角与两端端帽微光/细亮条（任一智能体处于 `working` 态时过渡为翡翠绿）

### v2.2.0

- **统一极简圆环瓷砖网格与柔和翡翠绿视觉**：主界面三排全部统一为圆环瓷砖（主力双/单同心环 + 订阅 30 天同心多环 + `DSH / Gemini / TRAE / Claude` 58px 紧凑状态环小瓷砖）；绿色系收敛为柔和翡翠绿 `#2fd17e`，有效进度弧叠加两层同色 `drop-shadow` 光学微光，报错卡片增加暗红边框、顶部淡红内光与右上角一键重试按钮
- **灵动岛与侧边 HUD 全面重构为纯圆环小瓷砖**：所有圆环统一配备环心小圆点（工作态同色呼吸点、正常态同色实心点、报错态暗红点、离线态淡灰点）；`DSH` 与 `ZCode` 的 `5折 / 高峰` 角标轻贴在圆环右上角；主次环径区分（顶部 26px / 23px，侧边 22px / 19px），提亮待命态（`idle`）白色，暗红环区分报错项，外露边叠加金属倒角高光与工作态翡翠绿呼吸光学灯丝
- **稳定性与细节修复**：修复 Windows 浅色主题下冷启动白框闪现；修复订阅 `<30` 天时 `bar_ratio` 每秒浮点变化导致灵动岛工作态旋转动画“只转半圈”即被重置的 Bug（后端 3 位小数稳态 + 前端 `patchDockDom` 原地增量更新）；修复展开态订阅卡片因重试按钮 SVG 抢占选择器导致圆环不显示的 Bug；扩展临时网络错误短退避自动重试；`Token Plan` 底部与 CLI/MCP 文案统一为「到期」
- **插件安装体验与文档完善**：新增双击安装脚本 `安装插件.bat`，`install-plugin.ps1` 新增 `-DataFile` 并自动识别 `dist/data.json`（兼容绿色 EXE 用户）；版本同步升级为 `2.2.0`，补充完整的多客户端插件接入、对话示例、工具参数与排查指南

### v2.1.0

- **架构解耦与 EXE 大幅瘦身**：抽离无 GUI 依赖的 `core/` 核心包（`config` / `time_rules` / `fetchers` / `activity` / `win32`），打包排除 `tkinter` / `PIL` / `numpy` / `cryptography` 等无关依赖，单文件 `Dashboard.exe` 由 ~44.5 MB 精简至 **~15.1 MB**（解压文件数 1,169 → 169）
- **多智能体标准插件与 CLI**：新增零第三方依赖 Stdio MCP Server（`mcp_server.py`，7 个工具）、通用 Skill（`skills/ai-quota-dashboard/SKILL.md`）、`cli.py` 与一键安装脚本 `install-plugin.ps1`，同时兼容 Antigravity 原生插件与 Claude Code（`.claude-plugin/` + `.mcp.json`）
- **只读自动识别已安装工具（新增 Claude）**：扩展支持 `Claude`（Desktop / Code）；默认「自动」模式通过程序路径、`PATH`、Windows 卸载注册表（忽略已删除目录残留）与 MSIX 应用包只读探测，卸载自动隐藏，设置页支持「自动 / 显示 / 隐藏」三档开关
- **自动识别 5 小时限制与单环自适应**：按平台真实窗口时长（如 Codex `limit_window_seconds`）动态判断 `has_5h_limit`，区分「读取中」与「无限制」；无 5h 窗口但有周/月额度时自动切换清爽单发光环并回退灵动岛迷你环，MCP/CLI 同步透出 `has_5h_limit` 与 `sources_meta`
- **稳定性、性能与桌面体验升级**：按源并发抓取与单源增量推送、热缓存磁盘探测、前端增量 DOM 更新（保留 CSS 过渡）、高 DPI 逻辑/物理坐标隔离、WinForms UI 线程安全封送与异常防护、原生系统托盘、隐藏任务栏图标、单实例互斥锁、开机自启、标题栏手动刷新、自定义液态玻璃右键菜单、`data.json` 原子写入及 31 项核心/插件单测（CI 打包前自动执行）

### v2.0.0

- **全新渲染架构**：升级为 Python 后端 + Windows 原生 WebView2（pywebview）+ 单文件 HTML/CSS/SVG GPU 硬件加速界面（`ui/index.html`），完整保留原有纯本地额度抓取与三态进程监测，不引入 Electron / 重型 Chromium，体积依然轻巧
- **真·深色液态玻璃（Liquid Glass）**：打通 WebView2 逐像素透明通道 + Win32 纯黑低透 DWM 亚克力实时背景虚化，搭配锐利 1px 玻璃切面高光；支持在设置中一键切换「液态玻璃 / 经典哑光」并实时调节玻璃通透度
- **旗舰级 OLED 发光与三向灵动岛**：60fps SVG 自发光细环与发光进度条，支持顶边横向灵动岛、左右侧边 HUD、磁吸阻力光带、阻尼滑出动画与半隐藏探头模式

### v1.2.0

- **三向边缘吸附与多显示器适配**：拖动卡片靠近当前屏幕顶 / 左 / 右边缘自动吸附为 HUD 预览条（`dock_edge` 持久化），基于 Win32 `MonitorFromPoint` / `GetMonitorInfoW` 获取当前显示器工作区边界，吸附态自动置顶并在脱离时恢复原置顶与窗口尺寸
- **「圆环嵌进状态胶囊」灵动岛 / 侧边 HUD**：顶边横向灵动岛与左右纵向细条统一采用三态状态胶囊设计，完整呈现 6 个工具活跃态、迷你 OLED 发光额度环与底部所有订阅彩点倒计时（Token Plan + 全部 deadline 订阅，默认隐藏订阅名称保护隐私，条目增多自动加宽 / 加高）
- **磁吸阻力、140ms 抽屉动画与半隐藏探头**：拖近边缘 ≤24px 磁吸贴边并亮起提示光带、向内拖离 >36px 才挣脱；展开 / 收起使用约 140ms cubic ease-out 阻尼滑出 / 收回动画（仅位移与透明度过渡，不重复重绘）；设置中可切换「常驻灵动岛 / 自动半隐藏探头」模式（平时仅露 10px、不遮挡浏览器标签页与滚动条，弹窗 / 拖拽 / 缩放期间自动锁定不误收起）

### v1.1.0

- **顶部实时活跃状态栏升级为三态显示**：离线 / 在线待命 / 干活中（offline / idle / working），基于 Win32 API 纯本地轻量探测进程与可见窗口标题，支持在设置面板自定义关键词
- **窗口升级为八方向自由拖拽缩放**：上下左右四边与四角均可拖拽调整窗口大小，自适应重绘双同心环与底部进度条，宽高与位置持久化到 `data.json`
- **视觉全面升级**：桌面端高亮 OLED 自发光双同心细环与同源发光进度条，底部加入 10 天 / 20 天极简精密分度线
- **统一全局 3 档字号体系**：对齐圆环卡片与进度条条目名称的平级标题层级，收敛顶部状态栏字号并优化「重置」标签细节

### v1.0.0

- 首次开源发布：单文件桌面看板、额度监控与 GitHub Actions 自动构建 Release

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
