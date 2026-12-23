# XMU SportMate

厦大体育场馆本地预约助手。本项目提供 Windows 和 macOS 桌面应用、系统托盘或菜单栏、后台运行及系统结果通知。

## 开发规范

参与任何开发任务前，请先阅读项目根目录的 [AGENTS.md](AGENTS.md)，按共用功能、Windows 专属功能和 macOS 专属功能的划分开展开发。

## Windows 桌面版

Windows 10/11 x64。可从 [GitHub Releases](https://github.com/wcz2544/XMU-SportMate/releases) 下载 Windows 安装包，也可按下方说明从源码构建。

- 安装版：双击 `release/XMU-SportMate-Windows-x64-Setup.exe`，可选择安装目录。安装包为未签名的本地开发版本。
- 免安装版：保持 `release/win-unpacked/` 目录完整，双击其中的 `XMU SportMate.exe` 即可。客户端已包含 Electron、Python、网页和 OCR 模型，无需单独安装 Python 或 Node.js。
- 主窗口右上角关闭按钮将窗口隐藏至系统托盘，后台服务和定时任务继续运行。托盘图标可双击打开窗口，右键管理 Windows 结果通知、隐藏窗口或退出。
- 退出时会检查定时任务；运行中任务结束前暂缓退出，存在待执行任务时提示确认。电脑关机、休眠或退出应用期间不会执行后台任务。
- 校园登录、配置、预约日志和定时任务沿用 `%LOCALAPPDATA%\XMU SportMate`。使用桌面版前请退出使用相同数据目录的旧版网页服务。安装或更新无需迁移 DPAPI 加密会话和数据库。

## macOS 桌面版

支持 macOS 13（Ventura）及更新版本，提供两个独立的 DMG 安装包。

- Apple Silicon（M 系列）：`XMU-SportMate-macOS-arm64.dmg`。
- Intel Mac：`XMU-SportMate-macOS-x64.dmg`。
- 打开 DMG，将 XMU SportMate 拖入 Applications，再启动应用。当前开发构建采用临时代码签名，尚未获得 Apple 开发者签名和公证。
- 关闭窗口后，菜单栏的 SportMate 图标及后台定时预约服务保持运行；通过菜单栏打开应用、管理系统通知或退出。预约结果的未读数量显示于菜单栏和 Dock；系统横幅受 macOS 通知权限及签名状态影响。
- 偏好、日志和任务存储于 `~/Library/Application Support/XMU SportMate`。认证会话存储于 macOS 钥匙串，不会写入明文文件。首次运行可选择学校账号密码或企业微信扫码认证。

在原生 macOS 环境安装 Python 3.12 与 Node.js 24，执行：

```bash
bash Build-macOS.sh /path/to/build /path/to/release
```

构建脚本根据当前 Mac 的架构生成独立后端与 DMG，并验证 OCR、安装包完整性及代码签名。GitHub Actions 的 macOS 构建流程采用 arm64 和 x64 两种原生运行器，可从对应工作流运行的 Artifacts 下载安装包。

## 网页开发模式

Windows 10/11，Python 3.10 或更高版本。项目附带已构建的前端。

在项目根目录运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\Start-SportMate.ps1
```

首次启动会在项目 `.venv` 下安装依赖。启动完成后打开 <http://127.0.0.1:8769/>，使用学校账号密码登录、企业微信扫码，或恢复已保存的登录会话。

登录完成后，选择运动类型、校区、场馆、运动项目，查看学校返回的场次。可使用日期或有余量筛选，点击「刷新余量」获取最新结果。

## 使用方式

- **场馆预约**：官方目录动态显示校区、运动类型和场馆。选择具体项目后查询余量，支持场馆名称搜索、日期筛选、有余量筛选、分页以及收藏。收费场次或要求同行人的项目仍可查看学校返回的余量。
- **我的预约**：分页查看官方预约记录，通过详情核对日期、时段、场地及订单状态，明确确认后取消免费有效场次。
- **本地设置**：选择浅色、深色或跟随系统，设置默认校区、运动类型、日期筛选、有余量偏好及是否自动恢复和续期登录。支持常用场馆收藏的移除与恢复默认配置。
- **定时任务**：选择一个学校官方免费运动项目，设定北京时间执行时刻和入场日期，按顺序填写首选及备选时段，确认授权后保存任务。一项任务只尝试提交一笔免费预约。
- **预约结果通知**：任务结束后在本地保存成功、失败、无名额、待核对或取消结果及实际执行时间。工作台显示未读数量，可查看通知并设置已读；桌面应用可通过系统托盘或菜单栏开启系统通知，网页模式可按浏览器支持情况启用浏览器通知。

### 登录和自动重新认证

- 支持官方 CAS 账号密码登录与企业微信扫码。学校要求登录图片验证码时，用户需要手动填写；出现滑块或二次验证时按学校要求重新认证。
- 勾选「加密保存密码，用于自动重新登录」，在学校确认账号登录成功后保存密码。Windows 使用 DPAPI，macOS 使用系统钥匙串，密码和会话分别保存。
- 「本地设置」中的「自动恢复和续期会话」默认启用，新启动时先恢复有效会话，后台定期核对，确认会话过期后使用已保存的密码重新认证一次。已有配置中的关闭选项继续生效。
- 自动认证遇到额外验证、账号不一致或失败时暂停重复尝试，并提示手动登录。预约任务执行前重新核对账号和会话，每个任务仍仅提交一次预约。
- 可以在「账号与连接」中忘记保存的密码，或退出并清除全部保存的凭据。

### 待执行任务防休眠

Windows 和 macOS 桌面版在队列中存在待执行或运行中的任务时请求系统保持运行，显示器仍可正常熄屏。最后一个任务完成、取消或退出客户端时释放防休眠请求。任务页面显示当前请求状态。

Windows 使用系统执行状态接口，macOS 使用系统电源断言。Mac 在开盖、已联网且客户端后台运行的情况下，可自动熄屏并继续执行任务。实际关机、合盖引发的睡眠、手动休眠、低电量强制休眠或退出客户端会中断执行。

### 预约任务策略

1. 在「场馆预约」选择具体项目，点击「创建定时任务」进入任务页面。
2. 输入北京时间执行点与入场日期；首选、备选每行填写一个 `HH:MM-HH:MM` 时段，可从查询结果的官方时段参考加入。按填写顺序执行首选，首选无可用免费场次时考虑备选。
3. 确认单次预约授权、保存任务。后台到点恢复或检查同一学校账号并重新读取场馆目录及余量，选择符合条件的一笔场次，校验资格和验证码后提交。
4. 预约成功、学校拒绝、验证码失败或提交结果未知时任务结束。提交后通过官方订单核对结果；待核对时可打开「我的预约」检查。取消待执行任务只撤销本地计划，已完成的预约从官方订单详情处理。

任务保存在各平台数据目录中的 `tasks.sqlite3`（Windows 为 `%LOCALAPPDATA%\XMU SportMate`，macOS 为 `~/Library/Application Support/XMU SportMate`），同一账号、项目和日期避免重复挂载待执行任务。后台服务必须保持运行，超过计划点 120 秒的未执行任务标记为错过；中断执行的任务保留未知状态供核对，不自动重复提交。任务通知在后台保存，关闭网页后仍可重新查看，桌面版关闭窗口后后台继续运行并发送系统结果通知；网页模式的浏览器通知需保持页面运行及授予权限。

配置文件存放在各平台数据目录中的 `config.json`；配置不会包含账号、Cookie 或验证码，也不会改变学校系统的数据。配置保存使用原子文件替换。已有 V0.2 会话及本地 SQLite 防重记录可以继续使用。

## 预约与订单

1. 选择一笔免费可用场次，点击「预约」，程序重新查询并执行学校预约预校验。
2. 获取学校验证码图片，使用本地 ddddocr 模型辅助识别。核对图像和识别结果，必要时编辑验证码，再点击「确认并提交预约」。每次挑战仅允许一次提交。
3. 打开「我的预约」，点击查询订单，进入具体订单详情核对场次与状态。
4. 对学校确认仍有效且免费的场次，点击取消预约并确认，程序重新验证订单身份后取消并回查官方状态。

本地 SQLite 防重复日志位于各平台数据目录中的 `booking.sqlite3`。提交前持久记录，网络响应丢失时保留待核对状态，避免自动重复下单。订单号、账户身份与场次关系保留在本机服务内部，网页只接收临时引用和必要业务字段。

状态校验、目录查询和余量查询均由本机 Python 服务执行。Windows 认证凭据通过 DPAPI 加密保存在 `%LOCALAPPDATA%\XMU SportMate\session.bin`，macOS 认证凭据存储在系统钥匙串中，前端状态接口只显示脱敏的登录状态。「注销本地会话」会清除本地凭据。后端监听本机回环地址，真实访问需要学校认证及可用网络连接。

## 开发

桌面外壳位于 `desktop/main.cjs`，后端启动入口位于 `desktop/backend_entry.py`。Electron 主进程启动独立 PyInstaller 后端，使用动态回环端口及每次启动随机生成的本地访问凭据，窗口保持开放的本地工作台与托盘共享同一后台。

构建 Windows 安装包（需要 Node.js 22.12 或以上、Python 3.12 x64 的隔离虚拟环境）：

```powershell
.\Build-Windows.ps1 -Python "C:\path\to\venv\Scripts\python.exe" -BuildDirectory "C:\path\to\build"
```

安装包和免安装版生成在 `release/`。支持环境变量 `SPORTMATE_DESKTOP_DATA_DIR` 指定独立数据目录用于验收。

```powershell
cd frontend
npm ci
npm run build
cd ..
```

后端接口、状态管理、预约调度、配置和学校适配器位于 `backend/main.py`、`backend/service.py`、`backend/booking.py`、`backend/tasks.py`、`backend/config.py`、`backend/vendor/`。前端源码位于 `frontend/src/`。

离线测试（模拟学校数据与本地 DPAPI 临时文件）：

```powershell
python -m pip install -r requirements-dev.txt
python -B -m pytest -q -p no:cacheprovider tests
```

浏览器回归采用 Playwright 的本地模拟接口。先启动服务并安装前端依赖，然后运行（需要已安装 Chrome，也可使用 `SPORTMATE_CHROME` 环境变量指定浏览器路径）：

```powershell
node frontend/tests/ui-regression.mjs
node frontend/tests/tasks-ui-regression.mjs
```

浏览器验收证据可通过 `SPORTMATE_UI_EVIDENCE` 指定输出目录。模拟测试不创建真实预约，真实验收报告见 `VALIDATION.md`。

真实登录前请确认连接校园网或校方提供的接入方式。场次余量和预约资格由学校服务器提供，刷新时可能发生变化。本项目支持单人免费场次预约及取消，付费场次和要求添加同行人的场次仅支持查询。

## 复用与许可

- [XMU-Fit](https://github.com/SakuraLoveForever/XMU-Fit/tree/d4942e9b00aaf5f5fb46c13a20972f4258437429)，复用其 CAS 扫码认证、HTTP 会话、场馆、验证码、预约与订单接口及取消核验逻辑；在 `backend/vendor/` 中保留并适配相关代码。
- [XMU-Gym-reservation-script](https://github.com/hechen-coder/XMU-Gym-reservation-script/tree/5282ef3527da5546a815fe1f24f4494aedec4008)，上游 MIT 许可与版权声明见 `LICENSE.upstream`。
- [ddddocr](https://github.com/sml2h3/ddddocr)，本地 OCR 模型；许可声明见 `LICENSE.ddddocr`。
- 本项目为独立的非官方本地应用，采用 React、TypeScript、FastAPI 和 Python。学校网页接口发生变化时，需要重新核对适配器。
