# 仪表盘（AI 工具状态与额度看板）

![预览图](docs/preview.png)

Windows 桌面悬浮看板（窗口标题与标题栏均为「仪表盘」），集中展示 AI 工具实时活跃状态、各平台额度与重置/到期时间。自上而下四层：**实时活跃状态栏** → **三大主力双同心环** → **其余 AI 横向卡片（默认空）** → **底部统一条形区（Token Plan + 订阅到期）**。

核心特性：

- **顶部 6 软件三态活跃栏**：Codex / ZCode / Antigravity / DSH / Gemini / TRAE，按「干活中 working / 已打开待命 idle / 未打开 offline」三态显示；三态胶囊统一为同高度（24px）、同 8px 柔和圆角矩形与固定内边距，切换状态只变颜色、圆点样式与微光，外轮廓与宽度完全稳定不跳动；优先读本地日志写入，并用 Win32 API 以进程名 / 可见窗口标题兜底（无 subprocess），可在 ⚙ → 状态栏设置中自定义；DSH 胶囊内置 DeepSeek 峰谷 5 折提醒（工作日高峰 `2×` 显示红色「高峰」，其余时段与周末低谷显示绿色「5折」，悬停查看下一切换时刻）
- **统一 3 档字号体系**：大号 11pt Bold（窗口标题、环卡标题、环心 5h 主百分比、底栏条目名称）、中号 9.5pt（底栏「剩余 xx%」、环心下方百分比、倒计时与天数日期，按需 Bold / Regular 与明暗区分主次）、小号 8.5pt（顶部状态栏工具名 working Bold / idle·offline Regular、`5折 / 高峰` 角标、`5h / 周 / 月` 标签、Token Plan 右侧「重置」）；Tk 点字号不接受小数，统一按当前 DPI 换算为负像素字号，精确实现 9.5 / 8.5pt
- **三列双同心环额度监控**：Codex、Antigravity、ZCode 横排等宽卡片，外环 5 小时窗口、内环周/月额度，按剩余额度健康度着色；Pillow 可用时 4× 超采样抗锯齿 + 克制通透的光学辉光，未安装自动降级
- **克制光学发光（OLED 仪表盘质感）**：双同心环「外层柔光晕 + 清晰彩色弧线 + 25% 白色高光细芯线」灯管自发光；底部 30 天进度条采用同源四层材质（极暗底槽 → Bloom 柔光外晕 → 主体光条 → 27% 白色中心细亮芯），并叠加 10 天 / 20 天（1/3、2/3）极细半透明 HUD 微刻痕；working 卡片光晕再增强约 18% 并带 3 层向内衰减的绿色溢光边；working 胶囊带 LED 圆点光晕与暗绿渐变内发光（idle / offline 保持干净哑光）。文字、圆环底轨与底板不参与模糊，边缘保持绝对锐利
- **底部 30 天等比例多行倒计时条**：Token Plan 与订阅到期条目统一单行结构，1 行 = 30 天、最多 3 行（1/2/3 行粗细自适应 7/5/3px），按绝对剩余天数分档配色
- **八方向自由缩放**：四条边 + 四个角热区拖动调整窗口大小（420–720 × 300–900px）；高度变化时双同心环卡片等比放大、底部条形区均匀分配内边距与行距；双击底边恢复默认高度；宽高与位置一并记忆到 `data.json`
- **多显示器支持**：使用 Win32 虚拟桌面范围限制窗口位置与拖拽边界，主窗在副屏时编辑弹窗就近弹出
- **桌面悬浮体验**：无边框、可拖动、可折叠、可置顶、Windows 11 圆角与 DPI 适配
- **零强制第三方依赖**：标准库 + tkinter 即可运行；仅 `Pillow` 为可选依赖（同心环抗锯齿与光学辉光，缺失时自动降级回纯色 Tkinter 绘制）
- **低开销缓存**：所有 Pillow 发光图层仅在额度数值、活跃状态或窗口尺寸变化时重新生成并缓存为 `PhotoImage`，每秒倒计时刷新直接复用缓存，不重复做模糊运算

## 更新说明

### v1.1.0

- **顶部实时活跃状态栏升级为三态显示**：离线 / 在线待命 / 干活中（offline / idle / working），基于 Win32 API 纯本地轻量探测进程与可见窗口标题，支持在设置面板自定义关键词
- **窗口升级为八方向自由拖拽缩放**：上下左右四边与四角均可拖拽调整窗口大小，自适应重绘双同心环与底部进度条，宽高与位置持久化到 `data.json`
- **视觉全面升级**：桌面端高亮 OLED 自发光双同心细环与同源发光进度条，底部加入 10 天 / 20 天极简精密分度线
- **统一全局 3 档字号体系**：对齐圆环卡片与进度条条目名称的平级标题层级，收敛顶部状态栏字号并优化「重置」标签细节

### v1.0.0

- 首次开源发布：单文件桌面看板、额度监控与 GitHub Actions 自动构建 Release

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

可选安装 Pillow 启用同心环 4× 超采样抗锯齿与光学辉光（未安装时自动降级为原生 `create_arc` / 纯色绘制，功能不受影响）：

```bash
pip install -r requirements.txt
```

窗口位置、宽度、高度、折叠状态自动保存到同目录 `data.json`。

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

默认窗口尺寸 `476×430`；支持四边 + 四角八方向自由缩放，高度变化时界面响应式重排（圆环随卡片可用宽高缩放、底部条形区舒展间距）。整体前景色经过提亮（翠绿 `#34e672` / 文字 `#4ef086`、琥珀 `#fbbf24` / 文字 `#fcd34d`、亮红 `#ff5a5f` / 文字 `#ff7075`、清透青蓝 `#3cb8f5` / 文字 `#7dd3fc`），深色底板保持克制哑光。全局字号收敛为 **11pt Bold / 9.5pt / 8.5pt** 三档（环心数值可随环尺寸等比微调；同档内按需用 Bold / Regular 与明暗区分主次），顶部三态胶囊统一为 **8px 柔和圆角矩形**。

### 第一层 · 顶部实时活跃状态栏

6 个软件胶囊：`Codex`、`ZCode`、`Antigravity`、`DSH`、`Gemini`、`TRAE`。

- 默认宽度 476px 下 **6 个胶囊单行排开**；窗口收窄时自动折成两排
- **三态轮廓统一**：offline / idle / working 共用同一套尺寸（高 24px、8px 柔和圆角矩形、圆点距左缘 9px / 文字右侧留白 10px 的舒适内边距与圆点位置），胶囊宽度始终按 Bold / Regular 较宽名称与固定角标位预留计算，**三态切换只变化颜色、圆点样式与微光，外轮廓形状与大小完全稳定不跳动**
- **小号工具名**：胶囊内文字统一下调至小号体系 `FS_SM`（约 8.5pt），与下方环卡大标题 `FS_LG`（11pt Bold）拉开明显主次层级；working 保持 Bold，idle / offline 保持 Regular
- **干活中（working）**：暗绿底 + 绿框 + 亮绿实心圆点 + 纯白 **Bold** 小号文字（8.5pt；本地日志最近有写入，最高优先级）；圆点带柔和同心 LED 光晕，胶囊边框内侧有一层极柔和的暗绿渐变内发光（Pillow 小贴图，无 Pillow 时退化为 2 层过渡圆/内边）
- **已打开待命（idle）**：深蓝灰底 + 浅灰边 + 浅灰白 **Regular** 小号文字（`#e2e8f0`）+ 空心浅灰圆点（软件已运行 / 窗口已打开但最近无日志写入，不抢焦点；保持干净哑光，不加发光）
- **未打开（offline）**：最暗静默样式（暗灰边框、暗灰圆点、低对比度灰字，**Regular** 小号文字；存在感最低；保持干净哑光，不加发光）
- **DSH 峰谷角标**：`DSH` 胶囊内紧跟小号 8.5pt Regular 角标（预留固定宽度，跨峰谷与三态切换胶囊外轮廓不变；不影响 DSH 自身的亮绿工作状态，胶囊总宽仍短于 `Antigravity`）
  - 判定按**北京时间（UTC+8）**：工作日（周一至周五）`09:00–12:00` 与 `14:00–18:00` 为**高峰期**（2× 价格），显示红色小字 `高峰`
  - 其余时段与周末全天为**低谷期**（5 折），显示绿色小字 `5折`（`#4ade80`，ZCode 徽标边框 `#22c55e`）
  - 鼠标悬停显示完整说明与下一切换时刻：`DeepSeek 低谷 5 折 · 09:00 进入高峰`、`DeepSeek 低谷 5 折 · 14:00 进入高峰`、`DeepSeek 周末全天 5 折`、`DeepSeek 高峰 2× · 12:00 结束`、`DeepSeek 高峰 2× · 18:00 结束`、`DeepSeek 低谷 5 折 · 明天 09:00 进入高峰`（周五 18:00 后为 `下周一 09:00`）

活跃状态由后台线程探测（每 2～3 秒刷新一次缓存，主线程只读缓存绘制，不在 UI 线程做文件 / 进程 / 窗口 IO）。三态优先级为 **working（本地日志最近有写入） > idle（命中进程名或可见窗口标题关键词） > offline**；即使进程检测未命中，只要本地日志 mtime 仍在活跃窗口内仍判定为 working。各软件的日志判断依据（均为本机实测路径）：

| 软件 | 检测依据 |
| --- | --- |
| Codex | `~/.codex/sessions/**/rollout-*.jsonl` 的最新写入（递归全部日期目录，兼容恢复的历史会话） |
| ZCode | `~/.zcode/cli/log/zcode-YYYY-MM-DD.jsonl` 尾部最近一条非心跳事件（`turn./model./tool./ttft./session.event`）的时间戳；空闲时每 ~60 秒的 `process.memory_sample` 心跳不算活动 |
| Antigravity | `~/.gemini/antigravity/brain/<会话>/.system_generated/` 下的实时写入：`messages/*`（`os.scandir` 全量遍历，不截断）、`logs/transcript*.jsonl`、`tasks/*`、`steps/` |
| DSH（DeepSeek Harness） | `~/.dsh/storages/session_projcache/sessions/*.json`、`~/.dsh/sessions/**/session.v4.jsonl.zstd`、`~/.dsh/.dshw-turn.json` 的最新写入（排除后台每 1–5 分钟轮询的 `.dshw-usage.json` / `token-monitor.db-wal`） |
| Gemini（Windows 桌面端） | `%LOCALAPPDATA%/Google/Gemini/logs/gemini.log` 最后一条 `turn_lifecycle` 状态：`start` 且距今 ≤30 分钟视为工作中，`complete` 视为待命（日志每分钟有 `SET_CRASH_ANNOTATION` 心跳，不能看 mtime） |
| TRAE（Trae CN / TRAE SOLO） | `%APPDATA%/Trae CN/ModularData/ai-agent/database.db`（及 `-wal`）的最新写入 |

文件写入类判据统一为「最近一次活动写入距今 ≤ 90 秒」。探针实现见 `quota_timer.py` 的 `collect_activity()` 与 `_probe_*_activity()`，函数注释写明了路径与依据。

**进程 / 窗口兜底（纯本地 Win32 API）**：通过 `ctypes` 调用 `CreateToolhelp32Snapshot` + `Process32FirstW / Process32NextW` 获取进程 exe 名称快照，并通过 `EnumWindows` + `IsWindowVisible` + `GetWindowTextW` 获取可见顶层窗口标题列表（均不使用 subprocess，不触发控制台闪烁），用于兜底 Electron / 浏览器 PWA 桌面客户端。

每个工具支持两个可选配置字段（保存在 `data.json` 的 `activity_rules` 中，旧配置缺失字段时自动使用默认值）：

- `process_names`：逗号分隔的进程名列表（忽略大小写，可省略 `.exe`，如 `TRAE.exe`）
- `window_keywords`：逗号分隔的窗口标题关键词列表（忽略大小写，按包含匹配，如 `trae, gemini`）

默认匹配规则：Codex `Codex.exe` / `codex`；ZCode `ZCode.exe` / `zcode, 智谱`；Antigravity `Antigravity.exe` / `antigravity`；DSH `DeepSeek Harness.exe, dsh.exe` / `deepseek harness, dsh`；Gemini `Gemini.exe` / `gemini`；TRAE `Trae CN.exe, Trae.exe, TRAE SOLO.exe` / `trae`。在 ⚙ 设置 → **状态栏设置** 页签中可逐项修改或清空（留空即停用该检测方式），并实时显示当前探测状态与命中的进程 / 窗口名。

### 第二层 · 三大主力双同心环横排区（Codex / Antigravity / ZCode）

三列等宽并排（列宽随窗口宽度自适应，默认约 144px），卡片高度随窗口高度响应式伸缩；每列一张紧凑卡片：

- **圆环尺寸**：圆环直径实时取卡片可用宽高的较小值并留足边距（基准画布 76px、外环外缘基准直径 70px，随拉宽/拉高放大），始终保持正圆
- **纤细发光环线宽**：从「敦实厚环」收敛为精密纤细比例，并与底栏约 7px 的粗进度条线宽统一——默认卡片下外环实际约 **6.5～6.9px**、内环约 **5.1～5.4px**（略细于外环强化层级）、两环净间距约 **7.3～7.8px**（避免两圈光晕互糊）；随圆环直径等比自适应并夹取上下限（最小 5.4 / 4.2 / 6.2px，最大 7.0 / 5.5 / 8.0px），缩小不过细、放大不重新变臃肿
- **外环**：**5 小时窗口额度**（基准线宽 4.58px）；**内环**：**周额度 / 月度额度**（基准线宽 3.56px）
- **颜色**：统一按剩余额度健康度着色（>30% 翠绿 `#34e672`、≤30% 琥珀 `#fbbf24`、≤10% 或已到期亮红 `#ff5a5f`；文字对应提亮为 `#4ef086` / `#fcd34d` / `#ff7075`）；圆环底轨为略压暗的 `#27303f`（原 `#2b3444`），且与对应彩色弧保持完全相同的线宽，让亮色细光弧更有悬浮发光的科幻感；`0%` 只画底轨不画残点，`100%` 用 `-359.9°` 画满环；左下角 `5h / 周 / 月` 标签为 `#9aa6b8`
- **圆心**：上层 = 外环 5h 主百分比（大号 11pt Bold 等宽、清晰高亮，随环尺寸等比微调）；下层 = 内环 周/月 百分比（中号 9.5pt Regular，亮度比上方主数字柔低约 12%，一眼拉开主次），颜色随各自健康度
- **圆环下方**：两行紧凑倒计时（数值为中号 9.5pt 等宽 Bold；`5h / 周 / 月` 标签为小号 8.5pt Regular `#9aa6b8`）
  - 第一行 `5h`：如 `02:07`；无重置时间时显示 `满额` 或 `2000/2000`（ZCode 5h 满额场景）
  - 第二行 `周`（Codex / Antigravity）或 `月`（ZCode）：如 `6天14h`
- **标题**：品牌色圆点 + 工具名（大号 11pt Bold）；**ZCode** 右上角紧凑错峰徽标（小号 8.5pt Regular，`5折` 绿色 / `高峰` 红色），鼠标悬停提示完整文案（如「周末全天 5 折」「错峰 5 折 · 明天 14:00」「高峰期 · 18:00 结束」）
- **活跃联动**：对应软件工作时，该列卡片边框亮起柔和绿色 + 轻微绿色底色，并在亮绿外框内侧叠加 3 层向内快速衰减的半透明绿边（模拟边框向卡内散出的柔和溢光，而非一条生硬细线）
- **光学辉光**：检测到 `Pillow` 时在 4× 超采样管线上为有效进度弧增加两层光学发光——外层柔光晕（独立 RGBA 图层加粗 1.5px 后高斯模糊，等效 1× 半径约 5～6.6px，**较原参数收紧约 18%** 以适配细环、让光弧锐利通透不发虚，透明度约 52%）与锐利发光核心（清晰彩色弧线 + 严格居中于光弧内的 25% 白色高光细芯线）；`working` 卡片光晕强度再提升约 18% 与待命卡片拉开层次。圆环底轨与圆心百分比文字不参与模糊
- **缓存与降级**：同心环 `PhotoImage` 按环数值、配色、尺寸与 `working` 状态缓存（倒计时每秒刷新时直接复用，不重复生成）；未安装 `Pillow` 时自动降级为原生 `canvas.create_arc` 纯色绘制
- 点击任意一列卡片打开 `EditDialog` 并选中该工具对应条目

### 第三层 · 其余 AI 横向卡片（自建条目时出现）

如果用户自行添加了不属于三大主力、也不属于 Token Plan 的 AI 条目，它们会以横向进度条卡片排在这里（同心环下方、底部统一条形区上方）。默认数据下该层为空。

### 第四层 · 底部统一条形区（Token Plan、订阅到期）

`Token Plan` 与 `deadline` 订阅条目（如默认的 `订阅 ①`、`订阅 ②`，可在编辑面板改成自己的订阅名）使用**同一套视觉结构、同一套时间比例、同一套天数配色**；顺序固定为 **Token Plan 最上方**，紧接订阅到期条目，三者左右对齐。

**单行文字结构**：

- **左侧**：品牌色圆点 + 名称（与上方圆环卡片标题完全一致的大号 11pt Bold 纯白文字 `TEXT_MAIN`，与左侧彩点垂直居中对齐）；仅 `Token Plan` 在名称后附剩余额度标注（如 `剩余 80%`，保持中号 9.5pt Regular 不变，按额度比例着绿 >30% / 黄 ≤30% / 红 ≤10%）；令牌过期或刷新失败保留旧数据时照常附黄色 `待更新`（小号 8.5pt Regular）
- **右侧**：统一格式的剩余天数 + 目标日期，右对齐（中号 9.5pt 等宽 Bold）
  - Token Plan（重置）：`27天 · 01-17 重置`——其中「重置」二字拆出为小号 8.5pt Regular 浅灰（`#a1adbd`），不加粗，并与左侧天数日期垂直基线对齐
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
| `> 7 天` | 清透亮青蓝 `#3cb8f5` | `#7dd3fc` |
| `≤ 7 天` | 明快琥珀黄 `#fbbf24` | `#fcd34d` |
| `≤ 3 天` | 橙色 `#ff9f4d` | `#ffb366` |
| `≤ 1 天` 或已到期 | 清晰亮红 `#ff5a5f` | `#ff7075` |

**OLED 灯管材质与 HUD 微刻痕**（Pillow 2× 超采样，无 Pillow 时自动回退纯色绘制）：

- **四层合成**：① 干净极暗灰蓝底槽 `#212a38`（哑光不发光）→ ② 柔和外晕 Bloom（已填充光条遮罩高斯模糊后按透明度纯色合成，1 行粗条等效半径约 4.5px / 48%，2 行中条约 2.8px / 40%，3 行细条约 1.8px / 33%，三条细光条之间保持清晰分隔不糊成一片）→ ③ 清晰彩色主体光条 → ④ 中心细亮芯（约 27% 白色混合，1 行粗条约 2px、2 行中条约 1px、3 行细条中心 1px 适度提亮），与上方双同心环呈现一致的“灯管自发光”通透质感
- **10 / 20 天精密分度线**：在整条 30 天宽度的精确 1/3（10 天）和 2/3（20 天）位置，压上两条 1px 半透明暗色垂直微刻痕（`#141920`、约 54% 透明度，高度刚好覆盖每行光条本身）；1/2/3 行与上下各卡片共用同一套垂直对齐刻度，不添加数字或密集小格
- **缓存**：光条图像按窗口宽度、各行比例（3 位小数）、行高/行距与颜色缓存为 `PhotoImage`，常规每秒倒计时刷新与拖拽缩放命中/按新宽度重建，不重复做模糊运算
- 窗口高度富余时，条形区自动把额外空间均匀分配到行内边距与行间距，避免底部留白。

点击任意一行同样打开编辑窗口，右键菜单可用。

## 窗口拖拽与八方向缩放

- **移动窗口**：按住标题栏（非边缘区域）或卡片空白处拖动，位置自动保存
- **八方向缩放**：无边框窗口四条边 + 四个角均为拖拽热区
  - 上下边缘 `size_ns`，左右边缘 `size_we`，左上/右下 `size_nw_se`，右上/左下 `size_ne_sw`（Windows Tk 标准光标名）
  - 宽度范围 `420–720px`，高度范围 `300–900px`（并受可见桌面限制）
  - 拖动左/上边缘时保持右/下边界不动；拖动期间约 35ms 防抖重绘，缩放流畅不闪烁
  - 折叠状态只保留标题栏高度（`42px`）：纵向拖拽不会撑开，展开后恢复上次的展开高度
  - **双击底部边缘**（不含左右下角）可一键恢复默认推荐高度 `430px`
  - 响应式排版：中间双同心环卡片随窗口可用宽高缩放，圆环直径取卡片可用宽高较小值并保持正圆与抗锯齿；底部 30 天条形区随高度均匀分配行内边距与行间距，避免底部大片空白
  - 松手后 `window.width / height / x / y` 一并保存到 `data.json`，重启后恢复
- **编辑条目**：点击任意卡片 / 条形行，或点击标题栏 `⚙`
- **右键菜单**：编辑此条目、添加条目、立即刷新额度、窗口置顶、收起 / 展开、重置窗口位置、退出
- **折叠**：点击标题栏 `—` 只保留标题栏（记住展开高度与当前宽度）
- **滚动**：窗口高度小于内容所需高度时，鼠标滚轮滚动
- **关闭**：点击标题栏 `✕`（保存位置与宽高后退出）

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

- 所有登录凭证与活跃检测日志仅在本地读取：Codex 读取 `~/.codex/auth.json` 的登录令牌，ZCode 读取 `~/.zcode/v2/config.json` 的 API Key，活跃状态只查看本地会话/日志文件的修改时间或日志尾部（不读取对话内容），以及本机进程名与可见窗口标题（仅本地内存比对，不保存、不上传）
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
   git tag v1.1.0
   git push origin v1.1.0
   ```

   也可以在仓库 **Actions → Build Windows EXE → Run workflow** 手动触发构建，在 workflow artifacts 中下载 exe。

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
