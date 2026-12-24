<p align="center">
  <img src="./assets/readme/hero.svg" width="100%" alt="XMU SportMate：厦大体育场馆本地预约助手，支持 Windows 和 macOS 桌面应用、查余量、定时预约、订单管理与系统通知">
</p>

<p align="center">
  <a href="https://github.com/wcz2544/XMU-SportMate/releases"><strong>下载安装包 (Releases)</strong></a> ·
  <a href="#01-下载与开始使用">快速开始</a> ·
  <a href="#02-核心能力与预约流程">核心能力</a> ·
  <a href="#03-双平台机制与安全边界">双平台说明</a> ·
  <a href="./AGENTS.md">开发规范</a> ·
  <a href="./VALIDATION.md">验收报告</a>
</p>

面向厦门大学师生的跨平台**本地体育场馆预约助手**。基于本机回环服务运行，把余量查询、单次免费预约、定时任务与官方订单核对收进 Windows 与 macOS 桌面托盘。

<p align="center">
  <img src="./assets/readme/showcase.png" width="100%" alt="XMU SportMate 桌面工作台深色模式、浅色模式与定时预约任务界面预览（模拟数据，不含真实账号信息）">
</p>

---

<a id="01-下载与开始使用"></a>
<p align="center">
  <img src="./assets/readme/section-download.svg" width="100%" alt="01 下载与开始使用">
</p>

从 **[GitHub Releases](https://github.com/wcz2544/XMU-SportMate/releases)** 下载对应系统的安装包。客户端已内置 Electron、Python 运行环境、前端界面与本地 OCR 模型，无需额外安装 Python 或 Node.js。

| 平台 | 系统要求 | 交付格式 | 后台入口与通知 | 数据目录 |
| --- | --- | --- | --- | --- |
| **Windows** | Windows 10/11 x64 | 安装版 `XMU-SportMate-Windows-x64-Setup.exe`<br>免安装版 `release/win-unpacked/`（保持目录完整） | 关闭窗口隐藏至**系统托盘**；双击打开，右键管理 Windows 结果通知或退出 | `%LOCALAPPDATA%\XMU SportMate` |
| **macOS** | macOS 13 (Ventura)+ | Apple Silicon：`XMU-SportMate-macOS-arm64.dmg`<br>Intel：`XMU-SportMate-macOS-x64.dmg` | 拖入 Applications 启动；关闭窗口后**菜单栏**图标与后台服务保持运行，菜单栏与 Dock 显示未读角标 | `~/Library/Application Support/XMU SportMate` |

> **使用前提与签名说明**
> - 登录前请确认已连接校园网或校方提供的接入方式；本项目支持**单人免费场次**预约与取消，收费或要求同行人的场次仅支持查看余量。
> - 当前 Windows 安装包为**未签名**本地开发构建；macOS 版本采用**临时代码签名**（尚未经 Apple 公证），系统横幅通知受本地通知权限与签名状态影响。
> - Windows 用户升级桌面版前请退出使用同一数据目录的旧版网页服务；安装或更新无需迁移已有的 DPAPI 加密会话与 SQLite 数据库。

### 网页开发模式（Windows）

若希望直接从源码启动网页工作台（需 Windows 10/11 与 Python 3.10+，项目已附带构建后的前端）：

```powershell
powershell -ExecutionPolicy Bypass -File .\Start-SportMate.ps1
```

首次运行会在 `.venv` 中自动安装依赖。启动后访问 <http://127.0.0.1:8769/>，使用学校账号密码、企业微信扫码登录，或恢复已保存会话即可。

---

<a id="02-核心能力与预约流程"></a>
<p align="center">
  <img src="./assets/readme/section-features.svg" width="100%" alt="02 核心能力与预约流程">
</p>

<p align="center">
  <img src="./assets/readme/workflow.svg" width="100%" alt="单次免费预约工作流：安全认证、筛选场次、定时与 OCR、核对与通知">
</p>

| 功能模块 | 能为你做什么 |
| --- | --- |
| **场馆余量与收藏** | 从官方目录动态加载校区、运动类型与场馆；支持名称搜索、日期筛选、仅有余量筛选、分页与常用场馆收藏。 |
| **单次定时预约** | 选择免费运动项目，设定北京时间执行点、入场日期以及首选 / 备选时段。到点按顺序尝试并提交**一笔**符合条件的免费预约。 |
| **手动预约与 OCR** | 预约前自动重新查询并执行学校预校验；使用本地 **ddddocr** 模型辅助识别验证码，核对后手动确认提交（每次挑战仅允许一次提交）。 |
| **我的预约与取消** | 分页查看官方订单，详情核对日期、时段、场地与状态；经明确确认后取消仍有效且免费的场次，并回查官方结果。 |
| **本地设置与通知** | 支持浅色 / 深色 / 跟随系统主题与默认筛选偏好。任务结果保存在本地并记录未读数，桌面版支持系统通知，网页模式支持浏览器通知。 |

### macOS 每日预约与捡漏

在「场馆预约」选择免费项目后，打开「定时任务」，选择「每日自动预约」并填写首选、备选时段。默认北京时间每天 **07:02** 查询并尝试预约当天场次，也可选择预约次日。首次无匹配时，默认 **07:05 至 07:32 每 3 分钟查一次，共 10 轮**。执行时间、捡漏开始时间、间隔和轮数均可调整。

- 单日约到一笔、收到待核对结果或监控窗口结束后，当天停止查询；每日计划会在次日重新执行。可在计划卡片点「停止每日计划」取消之后的查询。
- 短暂断网会在后续轮次重新尝试；断网错过的轮次不会集中补跑。账号失效且无法恢复、学校拒绝且原因并非明确名额不足、或提交状态未知时，结束当次任务。
- Mac 需开盖并保持客户端后台运行；存在每日计划或待执行任务时，客户端阻止空闲系统休眠，屏幕仍可熄灭。

### 登录与自动重新认证

- 支持官方 **CAS 账号密码登录** 与 **企业微信扫码**。学校要求图片验证码、滑块或二次验证时，需由用户手动完成。
- 勾选「加密保存密码，用于自动重新登录」后，仅在学校确认登录成功时保存密码（Windows 使用 DPAPI，macOS 使用系统钥匙串，密码与会话分开存储）。
- 「本地设置」默认开启「自动恢复和续期会话」，启动时优先恢复有效会话，后台确认过期后仅自动重登一次；遇到额外验证、账号不一致或失败立即暂停并提示手动登录。
- 可随时在「账号与连接」中忘记保存的密码，或注销并清除全部本地凭据。

<details>
<summary><strong>展开查看：定时任务策略与防重细节</strong></summary>

1. 在「场馆预约」选定具体项目，点击「创建定时任务」。
2. 输入北京时间执行点与入场日期，每行填写一个 `HH:MM-HH:MM` 时段（可直接从官方时段参考加入首选或备选）。首选无可用免费场次时自动考虑备选。
3. 确认单次预约授权后保存。同一账号、项目和日期会避免重复挂载待执行任务。
4. 后台到点重新校验账号并拉取最新目录与余量；预约成功、学校拒绝、验证码失败或提交结果未知时任务即结束。
5. 超过计划点 **120 秒** 的未执行任务标记为错过；执行中断的任务保留「待核对」状态，不会自动重复提交。取消待执行任务仅撤销本地计划，已完成的订单请在「我的预约」处理。
6. 退出桌面应用时会检查队列：运行中任务结束前暂缓退出，存在待执行任务时提示确认。

</details>

---

<a id="03-双平台机制与安全边界"></a>
<p align="center">
  <img src="./assets/readme/section-platform.svg" width="100%" alt="03 双平台机制与安全边界">
</p>

<p align="center">
  <img src="./assets/readme/platform-arch.svg" width="100%" alt="XMU SportMate 双平台架构：共用业务层、Windows 专属层与 macOS 专属层">
</p>

项目遵循「一套共用业务层 + 两套原生系统专属层」的结构（详见 [AGENTS.md](AGENTS.md)）。操作系统相关能力按各自平台 API 独立实现：

| 能力维度 | Windows 专属实现 | macOS 专属实现 | 说明与边界 |
| --- | --- | --- | --- |
| **凭据与会话加密** | DPAPI 加密文件（`session.bin`） | 系统钥匙串（Keychain） | 密码与会话分开存储，前端状态接口仅返回脱敏状态。 |
| **常驻与未读提示** | 系统托盘图标与右键菜单 | 菜单栏图标与 Dock 未读角标 | 关闭主窗口仅隐藏至后台，实际退出前会检查任务状态。 |
| **系统结果通知** | Windows 原生通知 | macOS 原生通知 | 实际横幅弹窗受系统通知权限与本地签名状态影响。 |
| **待执行任务防休眠** | 系统执行状态接口 | 系统电源断言 | 队列存在待执行或运行中任务时自动启用，任务结束或退出时释放，显示器仍可正常熄屏。Mac 在开盖、联网且后台运行时可继续执行；关机、合盖睡眠、手动休眠、低电量强制休眠或退出客户端会中断任务。 |

### 本地存储与隐私安全

- **仅本机回环通信**：Electron 主进程拉起独立 PyInstaller 后端，使用动态回环端口与每次启动随机生成的本地访问凭据，无凭据请求直接拒绝（403）。
- **本地文件明细**：配置保存在 `config.json`（原子写入，不含账号、Cookie 或验证码）；定时任务保存在 `tasks.sqlite3`；提交前防重复日志保存在 `booking.sqlite3`。网络响应丢失时保留「待核对」状态，避免重复下单。
- **敏感标识不外泄**：订单号、账号身份与场次关系保留在本机服务内部，前端仅接收临时引用与必要业务字段。真实访问需连接学校认证服务。

---

<a id="04-构建开发与开源致谢"></a>
<p align="center">
  <img src="./assets/readme/section-build.svg" width="100%" alt="04 构建开发与开源致谢">
</p>

参与任何开发、修复或发布前，请先阅读根目录的 **[AGENTS.md](AGENTS.md)**。历史打包与真实读取验收结果见 **[VALIDATION.md](VALIDATION.md)**。

<details>
<summary><strong>展开查看：从源码构建安装包与运行测试</strong></summary>

#### 构建 Windows 安装包
需要 Node.js 22.12+ 与 Python 3.12 x64 隔离虚拟环境：

```powershell
.\Build-Windows.ps1 -Python "C:\path\to\venv\Scripts\python.exe" -BuildDirectory "C:\path\to\build"
```

安装包与免安装版输出至 `release/`，可用环境变量 `SPORTMATE_DESKTOP_DATA_DIR` 指定独立验收数据目录。

#### 构建 macOS 安装包（DMG）
在原生 macOS 环境安装 Python 3.12 与 Node.js 24 后执行（GitHub Actions 使用 `arm64` 与 `x64` 原生运行器分别构建，可从对应 Artifacts 下载）：

```bash
bash Build-macOS.sh /path/to/build /path/to/release
```

#### 前端构建与回归测试

```powershell
# 前端构建
cd frontend
npm ci
npm run build
cd ..

# 后端离线测试（模拟学校数据与本地临时凭据）
python -m pip install -r requirements-dev.txt
python -B -m pytest -q -p no:cacheprovider tests

# 浏览器模拟回归（需先启动服务并安装前端依赖与 Chrome，可用 SPORTMATE_CHROME 指定路径）
node frontend/tests/ui-regression.mjs
node frontend/tests/tasks-ui-regression.mjs
```

</details>

### 复用与许可

- [XMU-Fit](https://github.com/SakuraLoveForever/XMU-Fit/tree/d4942e9b00aaf5f5fb46c13a20972f4258437429) — 复用 CAS 扫码认证、HTTP 会话、场馆、验证码、预约与订单接口及取消核验逻辑（位于 `backend/vendor/`）。
- [XMU-Gym-reservation-script](https://github.com/hechen-coder/XMU-Gym-reservation-script/tree/5282ef3527da5546a815fe1f24f4494aedec4008) — 上游 MIT 许可与版权声明见 [LICENSE.upstream](LICENSE.upstream)。
- [ddddocr](https://github.com/sml2h3/ddddocr) — 本地 OCR 模型；许可声明见 [LICENSE.ddddocr](LICENSE.ddddocr)。
- 本项目为独立的非官方本地桌面应用，基于 React、TypeScript、FastAPI、Python 与 Electron 构建。若学校系统接口调整，需同步核对适配器。
