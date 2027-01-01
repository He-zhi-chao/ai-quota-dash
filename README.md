# 仪表盘（AI 工具状态与额度看板）

![预览图](docs/preview.png)

Windows 桌面悬浮看板（窗口标题与标题栏均为「仪表盘」），集中展示 AI 工具实时活跃状态、各平台额度与重置/到期时间。自 **v2.2.0** 起，v2 液态玻璃版采用**统一极简圆环瓷砖网格**（主力双/单同心环 + 订阅 30 天同心多环 + 伴随工具紧凑状态环小瓷砖），收起态灵动岛与侧边 HUD 同样统一为带环心圆点的纯圆环小瓷砖；经典 Tk 版（`quota_timer.py`）保留原四层条形布局。

核心特性：

- **顶部 6 软件三态活跃栏**：Codex / ZCode / Antigravity / DSH / Gemini / TRAE，按「干活中 working / 已打开待命 idle / 未打开 offline」三态显示；三态胶囊统一为同高度（24px）、同 8px 柔和圆角矩形与固定内边距，切换状态只变颜色、圆点样式与微光，外轮廓与宽度完全稳定不跳动；优先读本地日志写入，并用 Win32 API 以进程名 / 可见窗口标题兜底（无 subprocess），可在 ⚙ → 状态栏设置中自定义；DSH 胶囊内置 DeepSeek 峰谷 5 折提醒（工作日高峰 `2×` 显示红色「高峰」，其余时段与周末低谷显示绿色「5折」，悬停查看下一切换时刻）
- **统一 3 档字号体系**：大号 11pt Bold（窗口标题、环卡标题、环心 5h 主百分比、底栏条目名称）、中号 9.5pt（底栏「剩余 xx%」、环心下方百分比、倒计时与天数日期，按需 Bold / Regular 与明暗区分主次）、小号 8.5pt（顶部状态栏工具名 working Bold / idle·offline Regular、`5折 / 高峰` 角标、`5h / 周 / 月` 标签、Token Plan 右侧「重置」）；Tk 点字号不接受小数，统一按当前 DPI 换算为负像素字号，精确实现 9.5 / 8.5pt
- **三列双同心环额度监控**：Codex、Antigravity、ZCode 横排等宽卡片，外环 5 小时窗口、内环周/月额度，按剩余额度健康度着色；Pillow 可用时 4× 超采样抗锯齿 + 克制通透的光学辉光，未安装自动降级
- **克制光学发光（OLED 仪表盘质感）**：双同心环「外层柔光晕 + 清晰彩色弧线 + 25% 白色高光细芯线」灯管自发光；底部 30 天进度条采用同源四层材质（极暗底槽 → Bloom 柔光外晕 → 主体光条 → 27% 白色中心细亮芯），并叠加 10 天 / 20 天（1/3、2/3）极细半透明 HUD 微刻痕；working 卡片光晕再增强约 18% 并带 3 层向内衰减的绿色溢光边；working 胶囊带 LED 圆点光晕与暗绿渐变内发光（idle / offline 保持干净哑光）。文字、圆环底轨与底板不参与模糊，边缘保持绝对锐利
- **底部 30 天等比例多行倒计时条**：Token Plan 与订阅到期条目统一单行结构，1 行 = 30 天、最多 3 行（1/2/3 行粗细自适应 7/5/3px），按绝对剩余天数分档配色
- **八方向自由缩放**：四条边 + 四个角热区拖动调整窗口大小（420–720 × 300–900px）；高度变化时双同心环卡片等比放大、底部条形区均匀分配内边距与行距；双击底边恢复默认高度；宽高与位置一并记忆到 `data.json`
- **三向边缘吸附 + 磁吸光带 + 140ms 抽屉动画 + 半隐藏探头**：拖拽靠近当前显示器顶 / 左 / 右边缘 ≤24px 立即磁吸贴边并亮起亮青绿提示光带，沿边可滑动，向内拖离 >36px 才挣脱；松手吸附为 HUD 预览条（顶部高 36px、常规约 638px 并随订阅数量自适应加宽的灵动岛；左右宽 62px、高度随订阅数量自适应的纵向 HUD），以「圆环嵌进状态胶囊」延续主界面三态风格，尾段完整展示 Token Plan 与全部 deadline 订阅（配置色圆点 + 剩余天数 + 2px 微光条）；展开 / 收起使用 140ms cubic ease-out 滑出 / 收回动画（单次设尺寸 + 坐标 / 透明度过渡，无重复重绘）；可选「自动半隐藏探头」平时仅露 10px 并把透明度降到 0.75、保留活跃工具绿光辉晕，触碰 100ms 滑出灵动岛、停留 240ms 或单击展开，移开 350ms 缩回探头；弹窗 / 拖拽 / 缩放期间锁定展开态，动画可安全中断反向过渡
- **v2.0.0 黑曜石液态玻璃（Liquid Glass）桌面版**：重构为「Python 后端 + `pywebview`（Windows 原生 WebView2）+ 单文件 HTML/CSS/JS 前端（`ui/index.html`）」架构。`backend.py` 完整复用 `quota_timer.py` 的实时额度、峰谷规则、Win32 三态活跃检测与 `data.json` 兼容读写；`main.py` 以 `frameless + transparent + 逐像素透明 WebView2`（`DefaultBackgroundColor = ARGB(0,0,0,0)`）创建无边框窗口，纯黑低透 Win32 `SetWindowCompositionAttribute`（`ACCENT_ENABLE_ACRYLICBLURBEHIND`，tint `ARGB 0x3005070c` / `AccentFlags=0`）实现真实毛玻璃，并始终强制 `DWMWA_USE_IMMERSIVE_DARK_MODE=1` 与圆角、关闭 Win11 系统 backdrop（避免灰底与浅色 Caption 残影），经典哑光模式以 `ACCENT_DISABLED` 彻底关闭毛玻璃并还原 `#0f131a` 不透明深色板；CSS 液态玻璃主体默认 `rgba(8, 12, 18, 0.36)`，通透度滑块实时在 `0.15～0.75` 调节，内部卡片 `rgba(14, 20, 30, 0.32)` + `inset 0 1px 0 rgba(255,255,255,0.22)` 顶部高光线 + 外框对角折射高光边，经典哑光为 `#0f131a` / `#161b24` 并关闭玻璃棱线；3 档字号体系、三态胶囊、SVG 纤细双同心环 + CSS `drop-shadow` OLED 自发光、底部 30 天等比例发光条（10/20 天刻痕 + 7/3/1 天预警）全部延续 v1.2.0 规范；齿轮设置弹窗同为半透玻璃风格，含材质模式、75%~98% 通透度滑块实时预览、边缘吸附模式、进程 / 窗口关键词配置与条目增删改；拖拽 / 八方向缩放由后端 Win32 原生跟随，三向磁吸、青绿阻力光带、140ms 阻尼抽屉动画、常驻灵动岛 / 自动半隐藏探头模式（10px 绿光探头）与多显示器工作区探测全部保留；`data.json` 与 v1.2.0 100% 兼容（旧默认 82% 自动迁移为 93%）
- **多显示器支持**：使用 `ctypes` 调用 Win32 `MonitorFromPoint` / `GetMonitorInfoW` 获取当前显示器 `rcWork` / `rcMonitor`，并保留虚拟桌面范围限制窗口位置与拖拽边界；多屏下准确吸附当前屏幕边缘，主窗在副屏时编辑弹窗就近弹出
- **桌面悬浮体验**：无边框、可拖动、可折叠、可置顶、Windows 11 圆角与 DPI 适配
- **轻量依赖**：仅新增 `pywebview`（使用系统自带 WebView2 运行时，无 Electron / Chromium 体积臃肿）；`Pillow` 仍为可选依赖（v1 经典 Tk 版同心环光学层使用，v2 前端为纯内联 SVG / CSS，不依赖 Pillow）
- **低开销刷新**：v2 前端由后端每秒推送一次紧凑状态快照（仅变化时立即推送），CSS 过渡与 SVG 发光全部 GPU 合成；v1 经典 Tk 版（`quota_timer.py`）仍保留并可独立运行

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

## 快速开始

### 方式一：GitHub Releases 下载 EXE（推荐普通用户）

前往本仓库的 **Releases** 页面下载最新的 `Dashboard.exe`，双击即可运行（Windows 10/11）。

> 提示：PyInstaller 单文件 EXE 偶发被 Windows Defender 误报为未知程序，这属于打包工具常见误报；如介意，可直接按方式二运行源码。

- 单文件绿色版，无需安装 Python
- 首次运行会在 exe 同目录自动生成 `data.json`（条目与窗口配置）
- 窗口默认宽度 476px（顶部 6 个活跃胶囊单行排开），出现在主屏右上角；吸附时自动置顶，普通卡片态可在设置 → 边缘吸附中勾选「窗口置顶」

### 方式二：源码运行（v2.0.0 液态玻璃版）

需要 Python 3.10+ 与 Windows 11/10 自带的 **WebView2 Runtime**（Win11 默认内置）：

```bash
pip install -r requirements.txt
python main.py
# 或双击 启动.bat（后台静默启动）
```

> v1.2.0 经典 Tk 版仍保留在 `quota_timer.py`，可执行 `python quota_timer.py` 独立运行；两版共享同一份 `data.json`。

窗口位置、宽度、高度、折叠状态、吸附边缘与材质配置自动保存到同目录 `data.json`。

## 打包为 Windows EXE

使用 PyInstaller 单文件、无控制台打包，并通过 `--add-data "ui;ui"` 将前端 `ui` 目录打入 exe：

```bash
pip install -r requirements.txt
pip install -r requirements-build.txt
pyinstaller --noconfirm --onefile --windowed --name Dashboard --icon=app.ico ^
  --add-data "ui;ui" --collect-all webview --collect-all pythonnet --collect-all clr_loader --hidden-import clr ^
  --exclude-module tkinter --exclude-module _tkinter --exclude-module PIL ^
  --exclude-module numpy --exclude-module cryptography --exclude-module pytest ^
  --exclude-module scipy --exclude-module matplotlib --exclude-module pandas main.py
```

也可以直接双击 `build.bat`：

- 自动执行上述 PyInstaller 命令（自动附加 `app.ico` 与 `ui` 资源）
- 未安装 PyInstaller 时会给出安装提示；构建成功后得到 `dist\Dashboard.exe`

打包说明：

- 已适配打包态：`APP_DIR` 在 `sys.frozen` 为真时取 `os.path.dirname(sys.executable)`，因此 `data.json` 会读写于 exe 同目录；源码运行时为 `main.py` 所在目录
- 前端资源 `ui/index.html` 会解压到 PyInstaller 的 `sys._MEIPASS/ui/index.html`，由 `main.py` 的 `_resource_dir()` 定位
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

## 屏幕边缘吸附与悬停预览条

保留完整仪表盘布局、OLED 自发光风格与八方向自由缩放，新增三向边缘吸附与悬停展开形态（零新增第三方依赖，Windows 多显示器边界通过 `ctypes` 调用 `MonitorFromPoint` / `GetMonitorInfoW` 获取当前显示器 `rcWork` / `rcMonitor`）：

- **拖拽触发吸附**：拖动标题栏靠近当前显示器顶边、左边或右边（≤24px 磁吸贴边并亮起提示光带）松开鼠标，自动进入对应吸附态（`dock_edge = "top" / "left" / "right"`），开启置顶（`-topmost True`），并将 `dock_edge`、`dock_offset`（贴边偏移）、`dock_prev_topmost`（原置顶偏好）与 `dock_mode`（展示模式）持久化到 `data.json`；设置弹窗 **边缘吸附** 页签可手动切换 `不吸附 / 顶部 / 左侧 / 右侧`、`拖动到屏幕边缘自动吸附` 开关及展示模式 `常驻灵动岛 / 自动半隐藏探头`
- **磁吸阻力与提示光带**：拖拽卡片靠近当前显示器顶 / 左 / 右边缘 ≤24px 时立即磁吸对齐屏幕边缘（不可越界、可沿边自由滑动），并在即将吸附的窗口边缘亮起 3px 亮青绿核心 + 柔和过渡的提示光带；向内拖离超过 36px 才会挣脱磁吸并熄灭光带（同一次拖拽内已挣脱后不再反复吸附抖动）
- **拖拽脱离**：在吸附展开态拖动标题栏、或直接用鼠标拖动灵动岛预览条 / 10px 探头沿边滑动，向外（屏幕内侧）拖离超过 36px 即顺滑脱离吸附恢复为普通浮动卡片（`dock_edge = "none"`），并恢复用户原本的置顶设置与保存的窗口宽高
- **140ms 阻尼滑出 / 收回动画**：展开完整仪表盘与收回灵动岛 / 探头使用 `140ms`（约 60fps、`cubic ease-out`）抽屉动画——切换时只做一次目标布局窗口尺寸设置，动画期间仅平滑插值 `(x, y)` 坐标（从屏幕边缘外滑入 / 向边缘收回）与透明度（约 `0.78 → 1.0`），不重复触发 Canvas 重绘；动画中快速移入 / 移出会捕获当前坐标与透明度反向平滑过渡，不会锁死或抖动；若吸附边位于两块显示器交界处（或工作区外仍有可见区域），自动改用透明度渐变 + 紧凑目标尺寸过渡，避免窗口滑出到隔壁显示器
- **自动半隐藏探头模式**（`dock_mode = "probe"`，持久化到 `data.json`）：平时仅在屏幕边缘露出 `10px` 极窄探头边、整窗透明度约 `0.75`，不遮挡浏览器标签栏 / 侧边滚动条；探头沿边按工作态工具位置保留微弱绿光辉晕（2px 亮绿芯线 + 柔和 LED 光晕），余光可知是否有 AI 在干活。两段式唤醒：触碰 10px 探头边停留 `100ms` → `140ms` 平滑滑出完整灵动岛预览条（透明度恢复到 1.0）；继续停留在灵动岛上 `240ms` 或单击灵动岛 → 平滑展开完整仪表盘；鼠标离开窗口 `350ms` 且无弹窗 / 拖拽 / 缩放操作 → 平滑缩回 10px 半隐藏探头
- **顶部横向灵动岛（高 36px，宽随内容自适应约 560～640px）**：与主界面第一行状态栏统一的「圆环嵌进状态胶囊」设计——完整一排 6 个三态胶囊（统一 24px 高、8px 圆角、`FS_SM` 字号）：
  - `Codex / ZCode / Antigravity` 三个有额度工具：沿用主界面三态胶囊边框与底色规范（working 亮绿发光框 + 暗绿柔光底 + 粗体纯白字；idle 浅灰框 + 灰白字；offline 暗灰静默），左侧状态圆点替换为 18px 迷你 OLED 发光圆环（4× 超采样 + 柔光辉光 + 高光细芯，显示 5h 外环进度与红 / 黄 / 绿健康色；获取失败或无数据时显示暗灰空底轨）
  - `DSH / Gemini / TRAE` 三个工具：沿用原味 LED 圆点胶囊（DSH 带当前时段的绿色 `5折` / 红色 `高峰` 角标）
  - 最右侧进度尾段（极细暗灰竖线隔开）：`Token 74%` 剩余比例 + 下方 2px 亮青蓝微光底线；分隔线右侧按主卡片顺序依次并排展示**全部 deadline 订阅**，每条采用「条目配置色圆点 + 剩余天数」（如 `● 69d ● 39d`，不暴露订阅名称）+ 各自 2px 微光短条，剩余天数按 `>7 天` 亮蓝 / `≤7 天` 黄 / `≤3 天` 橙 / `≤1 天` 红预警变色；订阅超过 2 条时顶边灵动岛自动自适应加宽 / 紧凑排布，全部清晰不截断
- **左 / 右侧纵向 HUD（宽 62px，高度随订阅条目数自适应）**：纵向清晰分区：
  - 上段：3 个 48px 宽紧凑圆角小卡片（Codex / Anti / ZCode，约 7.5pt 极小号短名竖排），上方居中 22px 迷你 OLED 发光圆环（5h 外环进度），整卡边框同步三态（working 亮绿发光 / idle 浅灰 / offline 暗灰）
  - 中段（细横线隔开）：3 条 48×22px 紧凑小胶囊（三态 LED 小圆点 + 短名 DSH / Gem / TRAE），同样响应三态边框与发光
  - 下段（细横线隔开）：上方 `74%` + 36×2px 亮青蓝微光条；下方竖向紧凑列出**全部 deadline 订阅**（配置色小圆点 + 预警色剩余天数，如 `● 69d` / `● 39d`），高度随订阅数量自动增长
  - 贴屏侧直角齐平，向内侧 12px 柔和圆角与深色暗黑底 + 细亮边（Win32 窗口区域裁剪，无 Pillow 自动降级为原生绘制）
- **丝滑悬停与防误触**：常驻灵动岛模式下鼠标移入预览条停留 `180ms` 平滑展开完整仪表盘（紧贴吸附边缘并自动钳制在当前显示器工作区内，不越界），`180ms` 内划走取消；顶部预览条较宽时，展开后原预览条区域仍视为有效悬停区，避免指针停在两端刚展开即触发移出收起；移出完整卡片 / 预览条并集后等待 `350ms` 收回，期间移回取消；打开设置 / 编辑弹窗、按住拖拽窗口或缩放边缘时锁定展开态并暂停自动收起，结束后且鼠标在外才恢复自动收起；迷你圆环、胶囊背景、预览条 / 探头底板与微光条均按数值 / 状态缓存，仅变化时重绘，悬停切换无卡顿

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
├─ core/                       # 无 GUI 依赖的核心包（config / time_rules / fetchers / activity / win32）
├─ cli.py                      # 零依赖 CLI 与共享查询/编辑服务层（供终端与 Skill 调用）
├─ mcp_server.py               # 零依赖 Stdio MCP Server（JSON-RPC 2.0，7 个工具）
├─ plugin.json                 # Antigravity 插件清单（配合 mcp_config.json / assets/logo.png / rules/ / skills/）
├─ .claude-plugin/plugin.json  # Claude Code 兼容插件清单（配合 .mcp.json）
├─ skills/ai-quota-dashboard/  # 通用 Agent Skill（SKILL.md）
├─ rules/AGENTS.md             # 插件级精简安全规则
├─ install-plugin.ps1          # 一键安装/卸载到 Antigravity 插件目录与 ~/.agents/skills/（支持 -DataFile）
├─ 安装插件.bat                # 双击一键安装 Antigravity 插件 + 通用 Skill（包装 install-plugin.ps1）
├─ main.py                     # v2 入口：pywebview 窗口 / 高 DPI / 系统托盘 / 单实例 / Win32 拖拽缩放吸附 / JS API 桥接
├─ backend.py                  # v2 后端服务：并发额度拉取、原子写盘、错误透传与增量视图快照
├─ ui/
│  └─ index.html               # 单文件 HTML/CSS/JS 液态玻璃前端（统一圆环瓷砖、原地增量更新、自定义右键菜单）
├─ tests/
│  ├─ test_core.py             # 核心时间规则、迁移、原子写盘、跨午夜日志与竞态容错单测
│  ├─ test_backend.py          # 并发增量推送、stale 错误保留、退避重试、稳态快照与无 Tk/PIL 约束测试
│  └─ test_agent_plugin.py     # 智能体插件清单、Stdio MCP 端到端与 CLI JSON 端到端测试
├─ quota_timer.py              # v1.2.0 经典 Tk 版主程序（复用 core 包；依赖 tkinter，可选 Pillow）
├─ app.ico                     # 应用图标（运行时窗口 / 任务栏图标 + EXE 图标）
├─ build.bat                   # Windows 一键瘦身打包脚本 → dist/Dashboard.exe（排除 Tk/PIL/numpy 等）
├─ requirements.txt            # 运行依赖（pywebview；Pillow 仅 v1 Tk 版可选）
├─ requirements-build.txt      # 打包依赖（requirements.txt + PyInstaller）
├─ 启动.bat                    # 源码方式后台静默启动（v2 main.py）
├─ LICENSE                     # MIT 开源协议
├─ README.md
├─ docs/
│  └─ preview.png              # README 预览图（脱敏默认示例数据）
└─ .github/
   └─ workflows/
      └─ release.yml           # GitHub Actions：先跑单测，再构建瘦身 Dashboard.exe 并发布 Release
```

本版优化亮点：

- **架构解耦与 EXE 瘦身**：抽离无 GUI 依赖的 `core/` 包，打包排除 `tkinter` / `PIL` / `numpy` / `cryptography` 等无关依赖，大幅减小单文件体积并提升冷启动速度
- **只读自动识别已安装智能体（含 Claude）**：顶部状态栏、灵动岛与侧边 HUD 扩展支持 `Claude`（Desktop / Code）；默认「自动」模式下仅通过本机只读方式检查程序路径、`PATH` 命令、Windows 卸载注册表（忽略已删除目录残留）与 MSIX 应用包（不触碰凭证、不联网），软件卸载后自动隐藏，并在「设置 → 状态栏」支持逐工具切换「自动 / 显示 / 隐藏」
- **并发抓取与低 IO 探测**：实时额度按数据源并发请求、单源完成即增量推送；活跃日志探测引入目录 mtime 热缓存 + 45 秒低频全量兜底；`data.json` 改用临时文件 + `os.replace` 原子写入
- **前端增量渲染与桌面体验**：移除每秒全量 `innerHTML` 重建与冗余 `settings` 推送，补齐标题栏手动刷新按钮、自定义液态玻璃右键菜单、失败原因 Tooltip、条目上移/下移排序、高 DPI 坐标换算、系统托盘图标、隐藏任务栏图标（`WS_EX_TOOLWINDOW`）、单实例互斥锁与开机自启动（`HKCU Run`）

本机运行时还会在同目录生成 `data.json`（已加入 `.gitignore`，不会进入版本库）。

## 作为智能体插件 / 技能安装与调用

项目已提供零第三方依赖的 **MCP Stdio Server + 通用 Skill + CLI**，可直接被 Antigravity、Claude Code、Codex、Cursor、Windsurf 及其他支持 `SKILL.md` 或 MCP 的智能体安装和调用。

### 前置条件

- Windows 10 / 11 + **Python 3.10+**（`mcp_server.py` 与 `cli.py` 仅依赖 Python 标准库，无需额外 `pip install`；若需源码启动桌面窗口才需 `pip install -r requirements.txt`）

### 安装方式（按客户端选择）

#### 1. Antigravity（推荐，一键安装）

- **最简方式**：直接双击仓库根目录的 **`安装插件.bat`**（自动同时安装 Antigravity 全局插件与 `~/.agents/skills/` 通用技能）。
- **命令行方式**（支持自定义参数与卸载）：

```powershell
# 同时安装 Antigravity 全局插件 + ~/.agents/skills/ 通用技能
powershell -ExecutionPolicy Bypass -File .\install-plugin.ps1 -Target all

# 仅安装 Antigravity 插件，或仅安装通用 Skill
powershell -ExecutionPolicy Bypass -File .\install-plugin.ps1 -Target antigravity
powershell -ExecutionPolicy Bypass -File .\install-plugin.ps1 -Target skills

# 若你使用绿色版 EXE（数据在别处）或自定义 Python 路径，可显式指定
powershell -ExecutionPolicy Bypass -File .\install-plugin.ps1 -Target all -DataFile "D:\path\to\dist\data.json" -PythonExe "D:\path\to\python.exe"

# 卸载
powershell -ExecutionPolicy Bypass -File .\install-plugin.ps1 -Target all -Uninstall
```

安装完成后，**重启或刷新 Antigravity**，并在 **Plugins / Customizations** 页面确认「AI 额度与智能体看板」处于启用状态即可开始对话调用。

#### 2. Claude Code

仓库已内置 `.claude-plugin/plugin.json` 与 `.mcp.json`（使用 `${CLAUDE_PLUGIN_ROOT}/mcp_server.py`），直接以插件目录加载即可：

```bash
claude --plugin-dir "D:/path/to/ai-quota-dash"
```

#### 3. Codex / Cursor / Windsurf / 其他 MCP 或 Skill 客户端

在客户端的 MCP 配置文件中添加如下 `mcpServers` 条目（将路径替换为你的实际路径）：

```json
{
  "mcpServers": {
    "ai-quota-dashboard": {
      "command": "python",
      "args": ["D:/path/to/ai-quota-dash/mcp_server.py"],
      "env": {
        "AI_QUOTA_DATA_FILE": "D:/path/to/ai-quota-dash/data.json",
        "AI_QUOTA_APP_ROOT": "D:/path/to/ai-quota-dash"
      }
    }
  }
}
```

若客户端不支持 MCP 而仅支持 `SKILL.md` 通用技能，可运行 `install-plugin.ps1 -Target skills` 安装到 `~/.agents/skills/ai-quota-dashboard/`（目录内会自动写入 `LOCAL_PATH.txt`，智能体会据此调用本机 `cli.py`）。

### 在对话中怎么用（自然语言示例）

启用插件后无需记命令，直接对智能体提问即可自动路由：

- 「查一下我现在的 Codex、Antigravity、ZCode 和 Token Plan 剩余额度」
- 「现在北京时间是 DeepSeek / ZCode 的 5 折低谷期吗？下次切换是什么时候？」
- 「看看本机安装了哪些智能体工具、哪些正在干活？」
- 「帮我把订阅 `Cursor`（2027-06-01 到期）加到看板里」/「把 `IPRoyal` 到期日改成 `2027-03-01 10:00`」
- 「帮我打开桌面仪表盘」

### 暴露的 7 个 MCP 工具与参数说明

| 工具名 | 作用 | 常用参数 / 返回要点 |
| --- | --- | --- |
| `get_quota_summary` | 并发查询实时剩余额度、重置倒计时与订阅到期进度 | `include_live`（默认 `true`）、`timeout_sec`（默认 `12`）、`sources`（可选）；返回 `has_5h_limit`、`single_ring`、`sources_meta`、`bars`、`live_errors`、`peak_pricing` |
| `get_agent_activity` | 纯只读检测本机 7 个智能体安装状态与三态（`working` / `idle` / `offline`） | `include_all`（默认 `false`）、`full_scan`（默认 `false`）；返回各工具 `installed`、`install_basis`、`state`、`detail`、`age_sec` |
| `get_peak_pricing` | 查询北京时间（UTC+8）下 DeepSeek 与 ZCode 峰谷 5 折状态与下一切换时间 | 无参数；返回 `beijing_time`、`deepseek`、`zcode` |
| `list_items` | 列出 `data.json` 全部条目（含 0-based `index` 与剩余时间计算） | 无参数 |
| `add_item` | 添加 `deadline` / `cycle` / `live` 条目（底层原子写入） | `name`、`type`（必填）及对应字段：`due`/`start`、`cycle_value`/`cycle_unit`/`anchor`、`source`/`match` |
| `update_or_remove_item` | 更新、删除或调整条目顺序（底层原子写入） | `action`（`update`/`delete`/`move`）、`index` 或 `name`、`fields`、`target_index` |
| `launch_dashboard` | 后台启动或聚焦 Windows 桌面「仪表盘」悬浮窗 | 无参数；优先启动 `dist/Dashboard.exe`，其次 `pythonw main.py` |

### CLI 直接调用（无 MCP 回退）

```bash
python cli.py --json quota
python cli.py --json quota --no-live
python cli.py --json activity
python cli.py --json activity --all
python cli.py --json peak
python cli.py --json items list
python cli.py --json items add --name "Cursor" --type deadline --due "2027-06-01 00:00"
python cli.py --json items update --name "Cursor" --fields '{"due":"2027-07-01 00:00"}'
python cli.py --json items move --name "Cursor" --to 0
python cli.py --json items remove --name "Cursor"
python cli.py --json launch
```

> `--data <data.json路径>` 与 `--json` 均需放在子命令之前（如 `python cli.py --data .\dist\data.json --json items list`）；从 `~/.agents/skills/ai-quota-dashboard/` 调用时请参考同目录下的 `LOCAL_PATH.txt`。

### `data.json` 路径对齐与常见问题排查

- **源码版与绿色 EXE 数据分离**：源码运行默认读写 `<仓库>/data.json`，而绿色版 `dist/Dashboard.exe` 默认读写 `<exe所在目录>/data.json`。`install-plugin.ps1` 会优先选择 `<仓库>/data.json`，若不存在则自动回退到 `<仓库>/dist/data.json`；若两者同时存在且你想让插件同步绿色版数据，安装时传入 `-DataFile ".\dist\data.json"`（或在 MCP 配置里设置 `env.AI_QUOTA_DATA_FILE`）即可。
- **插件列表未出现或未生效**：运行完安装脚本后，重启或刷新 Antigravity，并在 Plugins / Customizations 中确认已启用「AI 额度与智能体看板」；在插件目录下重新执行 `install-plugin.ps1` 可覆盖升级。
- **提示找不到 Python**：确认 `python --version` ≥ 3.10 且已加入 `PATH`，或安装时传入 `-PythonExe "C:\path\to\python.exe"`。
- **`Token Plan` 显示 `AUTH:登录已过期`**：在本机重新登录 `bailian-cli` 后刷新即可，不影响其他数据源。
- **`Antigravity` 额度显示读取失败**：该数据源依赖 Antigravity 桌面端运行产生的本地 `language_server` 会话，打开 Antigravity 桌面端后会自动恢复。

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
   git tag v2.2.1
   git push origin v2.2.1
   ```

   也可以在仓库 **Actions → Build Windows EXE → Run workflow** 手动触发构建，在 workflow artifacts 中下载 exe。

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
