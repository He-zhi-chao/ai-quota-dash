# 仪表盘（AI 工具状态与额度看板）

![预览图](docs/preview.png)

Windows 桌面悬浮看板（窗口标题与标题栏均为「仪表盘」），集中展示 AI 工具实时活跃状态、各平台额度与重置/到期时间。自上而下四层：**实时活跃状态栏** → **三大主力双同心环** → **其余 AI 横向卡片（默认空）** → **底部统一条形区（Token Plan + 订阅到期）**。

核心特性：

- **顶部 6 软件实时活跃栏**：Codex / ZCode / Antigravity / DSH / Gemini / TRAE，根据本地日志与会话写入判断「工作中 / 待命」；DSH 胶囊内置 DeepSeek 峰谷 5 折提醒（工作日高峰 `2×` 显示红色「高峰」，其余时段与周末低谷显示绿色「5折」，悬停查看下一切换时刻）
- **三列双同心环额度监控**：Codex、Antigravity、ZCode 横排等宽卡片，外环 5 小时窗口、内环周/月额度，按剩余额度健康度着色；Pillow 可用时 4× 超采样抗锯齿，未安装自动降级
- **底部 30 天等比例多行倒计时条**：Token Plan 与订阅到期条目统一单行结构，1 行 = 30 天、最多 3 行（1/2/3 行粗细自适应 7/5/3px），按绝对剩余天数分档配色
- **边缘拖拽调宽**：左/右边缘与右下角热区拖动调整宽度（360–720px），顶部胶囊、三列卡片与底部条形区随宽度自适应重排并记忆宽度
- **多显示器支持**：使用 Win32 虚拟桌面范围限制窗口位置与拖拽边界，主窗在副屏时编辑弹窗就近弹出
- **桌面悬浮体验**：无边框、可拖动、可折叠、可置顶、Windows 11 圆角与 DPI 适配
- **零强制第三方依赖**：标准库 + tkinter 即可运行；仅 `Pillow` 为可选依赖（同心环抗锯齿）

## 快速开始

### 方式一：GitHub Releases 下载 EXE（推荐普通用户）

前往本仓库的 **Releases** 页面下载最新的 `Dashboard.exe`，双击即可运行（Windows 10/11）。

> 提示：PyInstaller 单文件 EXE 偶发被 Windows Defender 误报为未知程序，这属于打包工具常见误报；如介意，可直接按方式二运行源码。

- 单文件绿色版，无需安装 Python
- 首次运行会在 exe 同目录自动生成 `data.json`（条目与窗口配置）
- 窗口默认宽度 476px（顶部 6 个活跃胶囊单行排开），出现在主屏右上角，**不默认置顶**；可在右键菜单勾选「窗口置顶」

### 方式二：源码运行

需要 Python 3.10+（Windows 自带 tkinter）：

```bash
python quota_timer.py
# 或双击 启动.bat（后台静默启动）
```

可选安装 Pillow 启用同心环 4× 超采样抗锯齿（未安装时自动降级为原生 `create_arc`）：

```bash
pip install -r requirements.txt
```

窗口位置、宽度、折叠状态自动保存到同目录 `data.json`。

## 打包为 Windows EXE

使用 PyInstaller 单文件、无控制台打包：

```bash
pip install pyinstaller pillow
pyinstaller --noconfirm --onefile --windowed --name Dashboard quota_timer.py
```

也可以直接双击 `build.bat`：

- 自动执行 `pyinstaller --noconfirm --onefile --windowed --name Dashboard quota_timer.py`
- 若同目录存在 `app.ico`，会自动附加 `--icon=app.ico`
- 未安装 PyInstaller 时会给出安装提示；构建成功后得到 `dist\Dashboard.exe`

打包说明：

- 已适配打包态：`APP_DIR` 在 `sys.frozen` 为真时取 `os.path.dirname(sys.executable)`，因此 `data.json` 会读写于 exe 同目录；源码运行时仍为 `quota_timer.py` 所在目录
- 构建环境安装了 Pillow 时会一并打入（保留平滑同心环）；未安装 Pillow 也能正常打包并自动降级为原生 `create_arc`
- `data.json` 不会被打进 exe，首次运行自动生成默认 9 个条目（含通用占位名 `订阅 ①` / `订阅 ②`）

## 界面说明（单一四层看板）

窗口高度自动贴合内容；宽度可拖拽调整（默认 476px）。

### 第一层 · 顶部实时活跃状态栏

6 个软件胶囊：`Codex`、`ZCode`、`Antigravity`、`DSH`、`Gemini`、`TRAE`。

- 默认宽度 476px 下 **6 个胶囊单行排开**；窗口收窄时自动折成两排
- **正在工作**：绿色状态点 + 绿边 + 高亮文字
- **待命**：低调深灰胶囊
- **DSH 峰谷角标**：`DSH` 胶囊内紧跟小一号角标（不影响 DSH 自身的亮绿工作状态，胶囊总宽仍短于 `Antigravity`）
  - 判定按**北京时间（UTC+8）**：工作日（周一至周五）`09:00–12:00` 与 `14:00–18:00` 为**高峰期**（2× 价格），显示红色小字 `高峰`（`#f85149`）
  - 其余时段与周末全天为**低谷期**（5 折），显示绿色小字 `5折`（`#3fb950`）
  - 鼠标悬停显示完整说明与下一切换时刻：`DeepSeek 低谷 5 折 · 09:00 进入高峰`、`DeepSeek 低谷 5 折 · 14:00 进入高峰`、`DeepSeek 周末全天 5 折`、`DeepSeek 高峰 2× · 12:00 结束`、`DeepSeek 高峰 2× · 18:00 结束`、`DeepSeek 低谷 5 折 · 明天 09:00 进入高峰`（周五 18:00 后为 `下周一 09:00`）

活跃状态由后台线程探测（每 6 秒刷新一次缓存，主线程只读缓存绘制，不在 UI 线程做文件 IO）。各软件的判断依据（均为本机实测路径）：

| 软件 | 检测依据 |
| --- | --- |
| Codex | `~/.codex/sessions/**/rollout-*.jsonl` 的最新写入（递归全部日期目录，兼容恢复的历史会话） |
| ZCode | `~/.zcode/cli/log/zcode-YYYY-MM-DD.jsonl` 尾部最近一条非心跳事件（`turn./model./tool./ttft./session.event`）的时间戳；空闲时每 ~60 秒的 `process.memory_sample` 心跳不算活动 |
| Antigravity | `~/.gemini/antigravity/brain/<会话>/.system_generated/` 下的实时写入：`messages/*`（`os.scandir` 全量遍历，不截断）、`logs/transcript*.jsonl`、`tasks/*`、`steps/` |
| DSH（DeepSeek Harness） | `~/.dsh/storages/session_projcache/sessions/*.json`、`~/.dsh/sessions/**/session.v4.jsonl.zstd`、`~/.dsh/.dshw-turn.json` 的最新写入（排除后台每 1–5 分钟轮询的 `.dshw-usage.json` / `token-monitor.db-wal`） |
| Gemini（Windows 桌面端） | `%LOCALAPPDATA%/Google/Gemini/logs/gemini.log` 最后一条 `turn_lifecycle` 状态：`start` 且距今 ≤30 分钟视为工作中，`complete` 视为待命（日志每分钟有 `SET_CRASH_ANNOTATION` 心跳，不能看 mtime） |
| TRAE（Trae CN / TRAE SOLO） | `%APPDATA%/Trae CN/ModularData/ai-agent/database.db`（及 `-wal`）的最新写入 |

文件写入类判据统一为「最近一次活动写入距今 ≤ 90 秒」。探针实现见 `quota_timer.py` 的 `collect_activity()` 与 `_probe_*_activity()`，函数注释写明了路径与依据。

### 第二层 · 三大主力双同心环横排区（Codex / Antigravity / ZCode）

三列等宽并排（列宽随窗口宽度自适应，默认约 144px），每列一张紧凑卡片：

- **外环**：直径 68px、线宽 6px —— **5 小时窗口额度**
- **内环**：直径 48px、线宽 5px —— **周额度 / 月度额度**
- **颜色**：统一按剩余额度健康度着色（>30% 绿、≤30% 黄、≤10% 或已到期红），轨道底色 `TRACK_BG`；`0%` 只画底轨不画残点，`100%` 用 `-359.9°` 画满环
- **圆心**：两行等宽小号百分比（上 = 外环 5h，下 = 内环 周/月），颜色随各自健康度
- **圆环下方**：两行紧凑倒计时
  - 第一行 `5h`：如 `02:07`；无重置时间时显示 `满额` 或 `2000/2000`（ZCode 5h 满额场景）
  - 第二行 `周`（Codex / Antigravity）或 `月`（ZCode）：如 `6天14h`
- **标题**：品牌色圆点 + 工具名；**ZCode** 右上角紧凑错峰徽标（`5折` 绿色 / `高峰` 红色），鼠标悬停提示完整文案（如「周末全天 5 折」「错峰 5 折 · 明天 14:00」「高峰期 · 18:00 结束」）
- **活跃联动**：对应软件工作时，该列卡片边框亮起柔和绿色 + 轻微绿色底色（与顶部胶囊联动）
- **抗锯齿**：检测到 `Pillow` 时用 4× 超采样绘制平滑同心环并转成 `PhotoImage`，按环数值缓存（倒计时每秒刷新时直接复用，不重复生成）；未安装则自动降级为原生 `canvas.create_arc`
- 点击任意一列卡片打开 `EditDialog` 并选中该工具对应条目

### 第三层 · 其余 AI 横向卡片（自建条目时出现）

如果用户自行添加了不属于三大主力、也不属于 Token Plan 的 AI 条目，它们会以横向进度条卡片排在这里（同心环下方、底部统一条形区上方）。默认数据下该层为空。

### 第四层 · 底部统一条形区（Token Plan、订阅到期）

`Token Plan` 与 `deadline` 订阅条目（如默认的 `订阅 ①`、`订阅 ②`，可在编辑面板改成自己的订阅名）使用**同一套视觉结构、同一套时间比例、同一套天数配色**；顺序固定为 **Token Plan 最上方**，紧接订阅到期条目，三者左右对齐。

**单行文字结构**：

- **左侧**：品牌色圆点 + 名称；仅 `Token Plan` 在名称后附剩余额度标注（如 `剩余 80%`，按额度比例着绿 >30% / 黄 ≤30% / 红 ≤10%）；令牌过期或刷新失败保留旧数据时照常附黄色 `待更新`
- **右侧**：统一格式的剩余天数 + 目标日期，右对齐
  - Token Plan（重置）：`27天 · 01-17 重置`
  - 订阅到期：`71天 · 2027-03-01`、`41天 · 2027-01-31`；已到期显示 `已到期 · 日期`

**等比例多行时间进度条（1 行 = 30 天，最多 3 行）**：

- `0 < d ≤ 30` 天：1 行（如 27 天画 27/30）
- `30 < d ≤ 60` 天：2 行（第 1 行满条，第 2 行 `(d - 30) / 30`）
- `d > 60` 天：3 行（前 2 行满条，第 3 行 `min(d - 60, 30) / 30`，超过 90 天按 3 行满条）
- 已到期（`d ≤ 0`）：1 行空底轨

按行数动态调整条形粗细：**1 行 7px 粗条**、**2 行每行 5px（行距 2px）**、**3 行每行 3px（行距 2px）**。

**统一按「绝对剩余天数」分档着色**（进度条 + 右侧天数文字，不再按比例变色）：

| 剩余天数 | 进度条颜色 | 右侧天数文字颜色 |
| --- | --- | --- |
| `> 7 天` | 柔和低饱和蓝青 `#4b92b8` | `#6ea8cc`（略亮于条形，更易读） |
| `≤ 7 天` | 黄色 `#d29922` | 同左 |
| `≤ 3 天` | 橙色 `#f0883e` | 同左 |
| `≤ 1 天` 或已到期 | 红色 `#f85149` | 同左 |

点击任意一行同样打开编辑窗口，右键菜单可用。

## 窗口拖拽与调宽

- **移动窗口**：按住标题栏（非边缘区域）或卡片空白处拖动，位置自动保存
- **拖拽调宽**：无边框窗口左边缘、右边缘（标题栏与内容区均可）以及右下角 12×12 角区为拖拽热区；鼠标悬停时切换为左右缩放光标 `size_we`，拖动实时调整窗口宽度
  - 宽度范围：最小 `360px`、最大 `720px`
  - 拖动左边缘时右边界保持不动，拖动右边缘/角区时左边界保持不动
  - 高度始终自动贴合内容；宽度变化时顶部胶囊（宽时单行、窄时自动折行）、三列同心环卡片与底部条形区全部按当前宽度重新排版
  - 松手后宽度保存到 `data.json` 的 `window.width`，重启后恢复
- **编辑条目**：点击任意卡片 / 条形行，或点击标题栏 `⚙`
- **右键菜单**：编辑此条目、添加条目、立即刷新额度、窗口置顶、收起 / 展开、重置窗口位置、退出
- **折叠**：点击标题栏 `—` 只保留标题栏（保持当前宽度）
- **滚动**：条目较多时鼠标滚轮滚动
- **关闭**：点击标题栏 `✕`（保存位置与宽度后退出）

所有修改自动保存到同目录 `data.json`；保存时会按条目类型清理历史遗留的冗余字段。

## 三种条目类型

### 1. 实时额度（`live`）

从平台或本地客户端读取真实剩余额度。编辑面板里选择「数据来源」和「额度项」：

**Codex · ChatGPT**（读取 `~/.codex/auth.json` 的登录令牌，接口 `chatgpt.com/backend-api/wham/usage`）

- 额度项：5 小时窗口（`primary`）/ 每周额度（`secondary`）

**Antigravity · Google**（通过 Antigravity 桌面端本地 `language_server` 读取）

- 额度项：5 小时窗口（`5h`）/ 每周额度（`weekly`）
- 本机实测方式：Antigravity 运行时会在 `~/.gemini/antigravity/daemon/hub_<port>.json` 写入本地 `httpPort` 与 `csrfToken`；程序向 `http://127.0.0.1:<port>/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary` 发送 POST `{}`（带 `x-codeium-csrf-token` 头），解析 `Gemini Models` 组的 `gemini-5h` / `gemini-weekly` 两个 bucket 的 `remainingFraction` 与 `resetTime`
- 需要 Antigravity 桌面端正在运行；未运行时该项显示「获取失败 / 待更新」，启动 Antigravity 后自动恢复（每 5 分钟刷新一次，或右键「立即刷新额度」）

**ZCode · 智谱 BigModel**（读取 `~/.zcode/v2/config.json` 的 API Key，接口 `open.bigmodel.cn/api/monitor/usage/quota/limit`）

- 额度项：5 小时窗口（显示 `剩余 / 总额`）/ 月度额度
- 卡片右上角显示错峰状态徽标

**Token Plan · 阿里云百炼**（调用本机 `bailian-cli usage token-plan --output json`）

- 额度项：月度额度（套餐额度，没有“工作中”概念，不参与活跃状态）
- 在底部统一条形区最上方显示，附剩余额度百分比；剩余天数按重置时间计算

刷新与容错：

- 每 5 分钟自动刷新；右键「立即刷新额度」；额度重置时刻一到 1 秒内自动刷新一次
- 网络类临时错误（SSL EOF、超时、5xx）自动重试一次
- 令牌过期或刷新失败时**保留上次额度**并标注「待更新」，恢复后自动更新；只有从未成功获取过数据时才显示「获取失败」

### 2. 周期重置（`cycle`）

按固定周期刷新的手填额度（适用于没有实时接口的工具）。

- **周期长度**：数值 + 单位（小时 / 天 / 周 / 月，月按自然月计算）
- **重置时间**：填任意一次已知的「额度已刷新」时刻，程序按周期自动推算下一次重置

### 3. 固定到期日（`deadline`）

适用于 VPN、订阅续费等一次性截止日期。

- **开始日期**：进度条的起点（续费周期开始），留空时默认按到期前 30 天计算
- **到期日期**：到期时刻

在底部统一条形区显示剩余天数、到期日与 1~3 行等比例时间条。

时间格式统一为 `YYYY-MM-DD HH:MM`，例如 `2026-12-10 20:00`。

## 默认条目

首次启动生成 9 个条目：

- 第二层同心环：Codex（5 小时窗口 + 每周额度）、Antigravity（5 小时窗口 + 每周额度）、ZCode（5 小时额度 + 月度额度）
- 第四层统一条形区：Token Plan、订阅 ①、订阅 ②（`deadline`，通用占位名，可在编辑面板改成自己的订阅名）

旧版 `data.json` 里的单条 Antigravity 周期条目会在启动时自动迁移为同编组的两条 `live` 实时额度（`source: antigravity`，`match: 5h / weekly`）；旧命名「反重力」同样兼容。

## 项目结构

```text
.
├─ quota_timer.py              # 主程序（单文件，标准库 + tkinter，可选 Pillow）
├─ app.ico                     # 应用图标（运行时窗口 / 任务栏图标 + EXE 图标）
├─ build.bat                   # Windows 一键打包脚本 → dist/Dashboard.exe（自动使用 app.ico）
├─ requirements.txt            # 可选运行依赖（Pillow）
├─ requirements-build.txt      # 打包依赖（requirements.txt + PyInstaller）
├─ 启动.bat                    # 源码方式后台静默启动
├─ LICENSE                     # MIT 开源协议（发布前填写作者名）
├─ README.md
├─ docs/
│  └─ preview.png              # README 预览图（脱敏默认示例数据）
└─ .github/
   └─ workflows/
      └─ release.yml           # GitHub Actions：构建 Dashboard.exe 并随 tag 发布 Release
```

本机运行时还会在同目录生成 `data.json`（已加入 `.gitignore`，不会进入版本库）。

## 隐私与安全

- 所有登录凭证与活跃检测日志仅在本地读取：Codex 读取 `~/.codex/auth.json` 的登录令牌，ZCode 读取 `~/.zcode/v2/config.json` 的 API Key，活跃状态只查看本地会话/日志文件的修改时间或日志尾部（不读取对话内容）
- 除直接请求对应官方额度接口（ChatGPT 用量接口、智谱 BigModel 额度接口、本机 Antigravity `language_server` 的 `RetrieveUserQuotaSummary`、本机 `bailian-cli`）外，不向任何第三方上传数据
- 所有配置与状态仅保存在本机 `data.json`，不会上传到任何服务器
- `data.json` 中可能包含你的订阅名称与到期日，请勿把它提交到公开仓库（已在 `.gitignore` 中忽略）

## 发布到 GitHub

1. 在 GitHub 新建仓库并推送本目录代码（默认分支 `main`）：

   ```bash
   git init
   git add .
   git commit -m "chore: initial open-source release"
   git branch -M main
   git remote add origin https://github.com/He-zhi-chao/ai-quota-dash.git
   git push -u origin main
   ```

2. 发布新版本时打 tag 并推送，GitHub Actions 会自动在 Windows 环境用 PyInstaller 打包，并把 `dist/Dashboard.exe` 附加到对应的 GitHub Release：

   ```bash
   git tag v1.0.0
   git push origin v1.0.0
   ```

   也可以在仓库 **Actions → Build Windows EXE → Run workflow** 手动触发构建，在 workflow artifacts 中下载 exe。

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
