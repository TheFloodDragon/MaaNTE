# 网页云异环：独立适配方案与验证记录

> **交付状态：已实现网页专用适配；尚未完成云游戏端到端验收。**
>
> 2026-12-21（UTC+8）实测通过浏览器首启/复用、已有登录态检测、时长读取、节点选择与进入串流加载；云服务随后返回连接码 **6043**，约 20 秒后回到大厅，未收到游戏首帧。因此游戏登录、公告/月卡、大世界、游戏内 Win32 输入和业务任务均不能记为实机通过。用户已选择先提交、推送，并保留这些未验证项。自动化测试和大厅原生截图不能替代游戏内验收。

## 1. 基线与范围

- 新分支：`feat/cloud-nte-web-only-20261221`。
- 基线：`Maa-NTE/MaaNTE` 默认分支 `dev`，提交 `b3159acc456f52bf441e96a4ca4f0e2f4f9126ca`（2026-12-10）。核对时 fork 的 `origin/dev` 与上游一致。
- 推送目标：`TheFloodDragon/MaaNTE` 的上述新分支，不覆盖 `dev`，不合并旧集成分支。
- 运行平台：Windows、Edge/Chrome 应用窗口；进入游戏后的普通任务仍是 MaaFramework Win32 控制器。
- 只新增网页云异环支持。上游原有 `CloudGame-Front`、本地游戏控制器及其他任务保持原样；**没有新增原生云客户端启动支持**。
- 原集成工作区及其 17 个未提交文件保留不动。只白名单提取网页实现与相应修复，不复制浏览器 profile、cookie、账号、运行日志或截图。

### 为什么不能整体摘取旧分支

旧工作区 `chore/integrate-gift-cloud-task` 的 HEAD 为 `4c7be75`。相关历史包括：

| 历史 | 实际内容及处理 |
| --- | --- |
| `99abd40` | 提交名为网页启动，但还包含原生云客户端及诊断工具；不能整提交摘取 |
| `ccc78a7` | 将网页启动收敛到预任务；保留设计，不整份覆盖共享文件 |
| `cf666a5`、`4c7be75` | 云、送礼、战斗等集成提交；不作为新分支父提交 |
| 工作区未提交修复 | CDP 端口已监听而 HTTP 未就绪、队列出口、游戏登录文字识别、非全屏默认值及文案/测试；按语义移植 |

旧分支与最新 `dev` 已分叉。整体复制会回退上游导航、Windows Agent 初始化/IPC、多客户端提示等修复，甚至丢失 PickWallet、NewVolleyball 等任务。三点 diff 也只是合并基点以来的变化，不能直接当作最新 `dev` 的移植补丁。

## 2. 详细适配清单

| 适配点 | 旧实现情况 | 本次独立处理 |
| --- | --- | --- |
| 浏览器启动 | 专用 profile、应用模式、Edge/Chrome | 保留标准库启动器，不引入 Selenium、Playwright 或浏览器下载器 |
| 端点发现 | `DevToolsActivePort`、本机端口、浏览器 PID、GUID | 保留校验；启动中的 HTTP 未就绪只等待，不另开浏览器 |
| 页面选择 | 官方域名页面与同进程窗口 | 收紧 URL 路径；多目标/多窗口拒绝，不选第一个普通 Chrome 窗口 |
| 会话复用 | 旧登录态可复用 | 仅复用明确命名的专用 profile；不读/复制日常浏览器资料 |
| 窗口发现 | 普通网页标题即可连接 | 只有交接验证完成后才发布精确“已就绪”标题 |
| 预任务 | 连接控制器前打开网页 | 在预任务内完成全部启动与交接；不再增加重复的普通启动任务 |
| 配置 | 原生/Web 混在 `CloudGame.json` | 新建 `CloudGameWeb.json`，`task: []`，仅承载四个网页选项 |
| 网页登录 | 人工登录、程序等待 | 不代填账号、验证码、扫码或第三方授权；超时失败 |
| 剩余时长 | DOM 读取免费/付费分钟 | 只记录分钟；无时长停止。确认使用已有时长不等于购买新时长 |
| 节点 | 推荐节点与确认弹窗 | 只选非维护、非 VIP/付费优先节点；未知控件失败 |
| 排队 | 超时、名次、ETA | 状态变化播报；全局/阶段截止；自动模式超时尝试一次退出 |
| 关闭自动排队 | 旧版登录后直接成功 | 改为等待用户手动进入，仍须首帧、大世界和原生交接；不能提前放行 |
| 串流失败 | 刷新/回大厅再排队若干次 | 移除盲目刷新和重新排队；返回首页或服务错误明确失败 |
| SDK 事件 | WelinkCloudGame 回调 | 仅记录事件种类、连接状态/错误码，不输出完整回调载荷 |
| 启动画面 | CDP 裁剪视频内容，归一化 720p | 保留 CSS 坐标反向映射；拒绝异常比例/异常截图尺寸，不任意拉伸 |
| 游戏登录识别 | 引用原生 `CloudGameGameLogin` | 独立 `CloudWebWorldLoginScreen`，使用上游已有公共退出图标及进入游戏 OCR |
| 公告/月卡/加载 | 云端截图跑 Pipeline | 复用公共场景/模板；动作后重新识别，不连续盲点 |
| 大世界 | 两次 CDP 识别即成功 | 两次 CDP 识别只是第一道门槛，之后还必须验证真正 Win32 帧 |
| 图像/输入交接 | CDP 视频区域切到整客户区 Win32 | 新增 PMv2、物理客户区、布局、原始帧、720p 帧和原生识别校验 |
| 非全屏窗口 | 标题栏/黑边可能混入客户区 | 尝试标准窗口；不满足则全屏重验。不能猜测减去固定标题栏高度 |
| 鼠标锁定 | 启动时临时禁锁 | 仅专用页面使用，结束恢复；不移植星铁专用虚拟视角后端 |
| 输入释放 | 按下后异常可能漏释放 | CDP 点击/按键在 `finally` 中尝试抬起；请求超时不重复发送按下 |
| 停止与接管 | 独立进程、命名互斥体 | 保留单实例接管、可停止等待；只释放自己持有的锁 |
| 错误清理 | Reset 局部 session 可能泄漏 | 连接前取得状态所有权；正常失败撤就绪、释放输入、关闭 CDP |
| 动态路由 | 失败分支 `override_next` 可能残留 | 成功出口明确指定 World/Done；不依赖旧重排路由恢复 |
| 无状态页面 | 部分等待无截止 | 页面、unknown、串流、大世界与总流程都有预算 |
| 预任务失败 | 旧 MXU 可能只警告继续 | 构建锁定 MXU 2.9.0；已知过旧运行版本拒绝 |
| Agent | 旧分支改动较多 | 仅新增 Web 基准分辨率分支；保留最新上游 IPC、初始化和本地逻辑 |
| 国际化 | Web 与原生/其他功能混装 | 只新增五语言 Web 界面键和 agent 键，不覆盖旧键 |
| 日志 | 原始 CDP DEBUG 可能回显端点/页面数据 | 禁止专用协议 logger，关闭异常局部变量诊断；保留上游 `file_only` |
| 发行路径 | 开发路径不能原样用于安装包 | 只重写 Web 预任务为随包解释器和 `./agent/` 路径 |
| 任务兼容 | 有些任务有控制器白名单，有些无限制 | 不批量放开；可见不等于已实测，游戏内任务均待后续验收 |

### 明确排除

没有移植 `agent/cloud_start.py`、`custom/action/cloud_game.py`、`utils/cloud_window.py`、原生 `CloudGame.json`、原生云客户端图片/fixture；也没有移植 Gift、Combat、task-control 或 Navi 行为修改。原生诊断工具 `cloud_live_run`、`cloud_agent_boot`、`cloud_recog_image` 不是 Web 生产依赖。

## 3. 文件职责与调用顺序

| 文件 | 职责 |
| --- | --- |
| `agent/cloud_web_start.py` | 浏览器发现、专用目录校验、启动/复用、端点及窗口确认；也可单独运行排查 |
| `agent/utils/cloud_cdp.py` | 同步、有截止的 CDP；页面状态白名单、串流事件、截图与 CSS 输入 |
| `agent/cloud_web_flow.py` | 七个自定义动作及状态机；不导入 `maa.agent` 或全量 `custom` 包 |
| `agent/cloud_web_pretask.py` | 配置解析、依赖准备、单实例、进程内 Resource/Tasker、退出码 |
| `agent/utils/cloud_web_handoff.py` | CDP 到 Win32 的几何/原生识别门槛及就绪标题发布 |
| `assets/resource/base/pipeline/CloudGame/CloudGameWeb.json` | 启动编排、选项载体和公共游戏场景识别包装 |
| `assets/resource/tasks/CloudGameWeb.json` | 网页专用选项；没有普通任务条目 |
| `assets/interface.json` | Web 控制器、预任务和选项文件导入 |
| `tools/ci/install_mxu.py` | 安装包中的 Web 预任务解释器/路径重写 |

```text
MXU 开始任务
  └─ CloudGameWebLaunch（独立 Python 进程）
      ├─ 校验版本/依赖，取得专用 profile 单实例锁，撤销旧就绪状态
      ├─ 本进程 Resource 注册七个 ACTIONS，绑定拒绝输入的空白 Controller
      └─ CloudWebStartEntrance / Reset
          → Login（用户自行登录、时长检查）
          → Lobby（自动模式）或 Queue（手动模式）
          → Queue（排队、首帧、总截止）
          → World（CDP 视频帧识别、动作、重新识别）
          → Finish / prepare_handoff（真正 Win32 验证）
          → 发布就绪标题、退出 0
  └─ 搜索精确就绪窗口、连接 Win32、执行现有任务
```

本地 Tasker 的空白控制器只是满足框架连接/截屏契约，不是游戏截图，也拒绝一切输入。启动时的真实画面来自 CDP。不要在该进程导入 `maa.agent`：它会切换框架的 AgentServer 模式，破坏进程内 Tasker 的使用方式。正式启动不需要把七个 Web 动作注册到普通 Agent 的 `custom/action/__init__.py`。

## 4. 截图、DPI 与输入坐标

### 4.1 启动阶段

基准帧为 1280×720。网页通过 `getBoundingClientRect()` 测量视频显示区域，处理居中的 `contain/scale-down` 黑边；CDP 截取该内容区域，并使用逆映射：

```text
css_x = content_left + frame_x × content_width / 1280
css_y = content_top  + frame_y × content_height / 720
```

`Input.dispatchMouseEvent` 的位置是主 frame 视口 CSS 像素，不能传入桌面物理坐标。`STREAM_OVERRIDE` 中 `width/height=0` 意味着不强制这两个视口维度；`screenWidth/Height=1280/720` 只是提供启动分辨率提示，**不证明**实际网页视口或最终云游戏分辨率等于 1280×720。

截图只容许约 1 像素舍入差；不是把任意比例图片强行压到 16:9。`scale-down` 的缩放不会放大本征视频。浏览器缩放/捏合、非简单 transform 和不受支持视频布局不在保证范围内。

### 4.2 交接阶段

1. 撤销就绪标记，释放 CDP 输入、恢复临时鼠标锁。
2. 清除临时设备指标覆盖，回到真实 DPI。
3. 在调用线程进入 Windows PMv2，退出时恢复原 DPI 上下文。
4. 绑定已校验浏览器 PID 的唯一根窗口；不接受最小化或歧义窗口。
5. 尝试将真实客户区归一化为 1280×720；保留窗口位置，不跨显示器猜尺寸。
6. 如果 Chromium 自绘标题栏导致网页视口不能覆盖客户区，切换浏览器全屏，再次有界等待布局稳定。
7. 要求 `inner × dpr` 与物理客户区一致，完整视频覆盖客户区、16:9、可播放、无已知云弹窗/加载层；拒绝黑边、裁切或未知映射。
8. 使用与 GUI 同配置的 `Win32Controller(PrintWindow, Seize, Seize)` 取得 **raw** 帧，核对真实尺寸。
9. 明确关闭 raw、设置短边 720，在两张真正原生帧上识别 `CloudWebWorldReady → InWorld`。
10. 重新校验窗口/布局，最后设置并等待原生窗口标题精确变为 `MaaNTE 云异环 - 已就绪`。

正常窗口可通过则保留正常窗口，否则受支持的全屏布局可能保持到任务结束。全屏不是成功判据，非 16:9 显示器仍可能被拒绝。启动阶段的“临时全屏”选项不承诺最终窗口模式。

本次在 125% DPI 设备上的实测发现，普通 app 窗口物理客户区为 1582×941，网页 `1266×723 × 1.25` 只对应约 1582.5×903.75，自绘标题栏约占 37 像素。直接把整窗缩到 720p 会产生偏移，因此不能沿用旧实现直接交接。

### 4.3 不承诺的能力

- 不支持 Seize 在无交互桌面、远程会话锁定或被其他程序争夺前台时可靠输入。
- 交接验证是启动时门槛，不是持续监控器。任务运行期间不要缩放浏览器、调整窗口、改变显示器/DPI或退出全屏。
- 不支持任意窗口比例的永久裁剪控制器，也没有实现全部 CDP 长按/拖动/相对视角后端。
- 现有任务的可见性来自上游配置，不能据此声称所有任务已经兼容。受控制器限制的任务未被批量放开。

## 5. 配置、安装与运行

### 最低环境

- Windows 交互式桌面，已安装 Edge 或 Chrome。
- MaaFramework **5.16.1**（沿用上游，未降级）。
- MXU **2.9.0+**；本分支构建与 CI 均固定 `v2.9.0`。
- Python 依赖沿用 `requirements.txt`，其中已有 `websockets>=14.0,<17.0`。
- 已配置 OCR、分类、导航等上游模型；开发环境按项目原流程初始化子模块并运行 `tools/ci/configure.py`。
- 云服务可达、有可用时长、用户能够自行完成登录。

### 为什么不是 MXU 2.3.1

根据官方 tag 源码，而不是仅看发布说明：

| MXU | 预任务非零/普通异常是否阻断后续启动 | 取消是否尝试 kill 直接子进程 |
| --- | --- | --- |
| 2.3.1 | 否 | 否 |
| 2.8.1 | 否 | 是 |
| **2.9.0** | **是** | **是** |

`v2.9.0` 对应 `e8283e4da1bb0c7add6e01091f7d226f9b23bd4d`。`child.kill()` 不等于递归清理浏览器，失败也不能保证 Python `finally` 执行。专用浏览器正常情况下保留；下次启动先撤销旧就绪状态。就绪标题是纵深保护，不能拿它作为支持旧 MXU 的理由。已知过旧版本会拒绝；缺少可解析版本信息会警告，CLI 排查不被误判为旧客户端。

### 四个独立选项

| 选项 | 默认值 | 行为 |
| --- | --- | --- |
| `CloudWebAutoQueue` | Yes | 自动大厅/节点/确认；关闭后仅等待用户手动进入，仍要验证大世界 |
| `CloudWebLoginTimeout` | 10 分钟 | 合法范围 1–120 |
| `CloudWebQueueTimeout` | 60 分钟 | 合法范围 1–1440；手动模式也使用此等待上限 |
| `CloudWebFullscreen` | No | 只影响启动阶段临时全屏；不跳过交接归一化/全屏回退与校验 |

选项使用不同禁用配置节点的 `attach`，避免覆盖互相冲掉。解析以选项定义为单一来源：未知键、非法 case、无效数值立即报错，不猜默认值。

### MXU 操作

1. 选择“云游戏 - 网页”控制器及资源，勾选需要的现有任务。
2. 点“开始任务”。预任务在搜索可连接窗口之前运行，无须先启动本地异环客户端。
3. 初次出现网页时自行登录；不要把登录信息写入配置文件或命令行。
4. 程序读取时长、进入节点与排队，等待首帧和游戏场景。
5. 只有交接验证成功，MXU 才连接就绪窗口。失败请看本轮预任务日志，不手工伪造就绪标题。
6. 任务期间保持窗口模式/DPI不变，不争用前台输入。

安装包会将预任务改写为 `./python/pythonw.exe ./agent/cloud_web_pretask.py`（Windows）。开发路径是 `python ../agent/cloud_web_pretask.py`，不要混用发行路径。普通 Agent 初始化与 IPC 保留上游实现。

### 命令行排查（PowerShell）

以下假定已按上游流程准备 `.venv` 和模型：

```powershell
# 仅打开/复用专用浏览器，不排队、不代表已进入游戏
& .\.venv\Scripts\python.exe .\agent\cloud_web_start.py

# 完整网页预任务，使用定义中的默认选项
& .\.venv\Scripts\python.exe .\agent\cloud_web_pretask.py

# 自动化回归（不是实机游戏验收）
& .\.venv\Scripts\python.exe -m unittest discover -s tests -v

git diff --check
```

默认 profile 位于本安装/仓库的 `cache/cloud-web-profile`。可用 `MAANTE_CLOUD_PROFILE` 指向另一个绝对路径的 `cloud-web-profile[-后缀]` 专用目录，或 `MAANTE_CLOUD_BROWSER` 指定 Edge/Chrome 可执行文件。禁止指向日常 `User Data`；本功能不复制登录态。不要同时操作同一个 profile 的两个流程。

## 6. 状态、失败与清理

| 阶段 | 完成条件 | 失败处理 |
| --- | --- | --- |
| 浏览器 | 本机端点、官方页面、唯一所属窗口 | 超时/歧义拒绝；只清理本次拉起且从未就绪的进程 |
| 页面 | 完整加载且出现登录前/后或游戏状态 | 不固定刷新重试，30 秒截止 |
| 登录 | 人工完成登录或已在游戏 | 登录截止，绝不代填 |
| 大厅 | 识别安全按钮，进入队列/串流 | 每类按钮只执行一次；未知弹窗失败 |
| 排队 | 首帧且视频播放 | 队列截止；自动模式尝试一次“退出排队”，手动模式只停止等待 |
| 串流 | 可用视频区域、未暂停、加载层结束 | 首帧最多180秒；返回大厅失败，不重排 |
| 游戏场景 | 两次稳定命中大世界 | 最多300秒；同一动作后15秒画面不变则失败，不反复点击 |
| 交接 | 物理几何、原生帧、原生大世界、原生标题通过 | 任一门槛失败不发布就绪状态 |
| 总流程 | 各阶段共享不可续期预算 | 阶段切换不能无限续时 |

预任务退出码：`0` 已验证交接；`1` 流程失败/停止/被接管；`2` 选项无效；`3` 缺依赖；`4` 接管等待超时；`5` 资源/框架初始化失败。

诊断使用固定原因码，例如 `cdp_http_pending`、`cdp_unverified`、`returned_home`、`first_frame_timeout`、`handoff_geometry`、`handoff_frame`、`handoff_world`。6043 是此次实际观察到的服务连接码，不等于已经证明根因为防火墙、UDP或地区；提示用户检查串流网络只是排查建议。

正常失败尽力撤就绪、释放按键/鼠标、恢复临时鼠标锁并断开 CDP；不关用户已登录/排队的浏览器。按下动作若回执超时，也不重复点击，先尝试释放。新进程接管会通知旧流程停止，等待其释放 profile 互斥体。强制 kill、断电和浏览器崩溃仍可能跳过清理，不能承诺完美回收。

## 7. 安全与隐私边界

- 只使用独立命名的浏览器资料目录；浏览器自己保存登录态，程序不读取 cookie、密码、令牌或浏览器数据库。
- CDP 使用 loopback 随机端口，校验端口记录、监听者、浏览器映像和 GUID；不是监听 `0.0.0.0` 的公共调试服务。
- 不向任意普通浏览器 tab 派输入，不批量终止 `chrome.exe`/`msedge.exe`。
- DOM 只提取状态字段；弹窗文字只供固定分支分类，不记录整个页面或账号载荷。
- 不购买、充值、开通 VIP、选择付费优先节点或勾“不再提醒”。**已有付费时长可能随网页默认确认被使用**；这与不购买新时长不是同一承诺。
- 禁止专用 CDP 协议原文日志，关闭 loguru 局部变量诊断/长回溯；保留上游 `file_only` 过滤。
- `cache/`、`.narrafork/` 被忽略。预任务日志仍可能包含本机路径及框架识别信息；分享前脱敏，不把原始调试目录、截图和 profile 打包到提交中。

## 8. 验证记录

### 环境与证据口径

- 日期：2026-12-21，UTC+8。
- Windows 远程机器；1920×1080 显示器，125% DPI，Administrator 的交互桌面会话。
- 执行器最初位于 services 会话，真实 GUI 检查通过本次临时交互任务执行，不能把 services 截图能力当作 Seize 后台输入支持。
- 使用隔离安装的 MaaFramework 5.16.1；机器原有运行库为5.10.4，未覆盖原安装。
- 实测脚本、模型副本、隔离依赖及原始诊断只留在忽略目录；以下仅保留脱敏结果。

### 真实浏览器/站点结果

| 环节 | 结果 | 证据/限制 |
| --- | --- | --- |
| 新独立 profile 首次启动 | 通过 | `created=true`，官方网页出现；没有登录或读凭据 |
| 同 profile 第二次启动 | 通过 | `reuse_created=false`，PID/HWND与首启一致 |
| 已有专用登录会话复用 | 通过 | `logged_in=true`、`home=true`；未复制cookie |
| 初始未登录状态检测 | 通过 | 新 profile `logged_out=true`；没有代替用户完成登录 |
| 人工扫码/验证码完整流程 | 未验证 | 本轮使用已有登录会话进入串流 |
| 免费/付费分钟读取 | 通过 | 返回免费时长非零、付费为0；只记录类型及分钟 |
| 推荐节点、时长确认 | 通过 | 真实流程进入游戏加载容器；未点击购买/充值 |
| 繁忙队列名次/退出 | 未实际遇到 | 有状态机回归，不作实机通过 |
| 串流首帧 | **受阻** | 约20秒后 `connect_fail_codes=[6043]`，回大厅，无可播放video |
| 失败传播 | 通过此次真实路径 | `reason=returned_home`、退出1，未发布就绪标题，没有自动重排 |
| 登录页/公告/月卡/大世界 | **未验证** | 没有游戏首帧，不能继续 |
| 全屏真实客户区与视口 | 通过大厅测量 | client1920×1080，CSS1536×864，DPR1.25 |
| PrintWindow 原始截图 | 通过大厅测量 | 实际帧1920×1080，非黑帧；不代表游戏帧可识别 |
| PrintWindow 短边720 | 通过大厅测量 | 实际归一化帧1280×720 |
| 游戏原生双帧 InWorld 交接 | **未验证** | 单测覆盖门槛，真实游戏受6043阻断 |
| 游戏内按键、鼠标、导航/日常任务 | **未验证** | 无游戏画面，未盲发输入 |
| 关闭本次新建探测浏览器 | 通过 | 关闭后再次发现端点为stale；不终止既有用户会话 |
| MXU2.9.0取消/失败实际UI | 未实测UI | 已固定tag源码核验并做发行契约测试；不冒充真实界面点击通过 |

首次完整站点流程耗时43.1秒（含资源初始化），进入串流加载后约20.2秒失败。最小脱敏摘要：

```json
{
  "framework": "5.16.1",
  "site": "official-cloud-nte",
  "existing_dedicated_profile": true,
  "login_detected": true,
  "node_and_duration_confirmed": true,
  "stream_error_codes": [6043],
  "game_first_frame": false,
  "exit_code": 1,
  "reason": "returned_home",
  "end_to_end_passed": false
}
```

### 自动化与静态检查

自动化测试分为启动器/端点、CDP输入/截图、交接几何/失败门槛、状态机、预任务与配置/发行契约。真实进程内 Tasker 的离线成功/失败/停止测试使用临时 Pipeline 与空白控制器，**不是游戏实测**。还运行了上游钱包/转向回归，避免以剥离名义回退新功能。

最终检查结果：

- `unittest discover`：**155项通过，0失败、0错误、0跳过**（3.444秒，MaaFramework 5.16.1）。其中CDP与交接专项47项，覆盖模拟的输入释放、比例/DPI、正常窗口到全屏、raw/720p及就绪标题失败门槛。
- 真实 `Resource.post_bundle` 加载完整 `assets/resource/base` 成功，包含上游与新增Web pipeline及本机配置模型。
- `compileall`：完整Agent、tests及发行重写脚本通过。
- Black检查：11个新增Web实现/测试文件保持不变；`git diff --check`通过。
- 原工作区17个未提交文件的差异统计与开始时一致；提交前再次核验上游和fork的dev仍为基线`b3159ac`。
- 未运行完整发行包构建、旧schema整文件校验或MXU2.9真实UI操作；本地schema尚不含pretask，替代为明确的协议/资源引用与发行重写测试。

以上自动化结果不替代上表的游戏实机未验证项。

### 网络恢复后的复测清单

1. 用同一专用网页手工确认能够实际进入游戏；仅网页大厅可达不够。
2. 再跑默认完整预任务，记录首帧真实尺寸、串流状态与耗时。
3. 检查游戏登录继续、公告、月卡、加载和大世界两帧识别。
4. 确认标准窗口/全屏回退、PMv2、raw尺寸、720p尺寸和真正Win32 InWorld全部通过后才出现就绪标题。
5. 用无资源消耗的菜单打开/关闭验证Win32鼠标与Esc；再验证按住/释放、移动和视角，逐个登记任务兼容性。
6. 实测登录/队列超时、关闭窗口、接管、MXU停止、串流中断；失败不能进入后续任务。
7. 额外覆盖100%/150%DPI、非16:9显示器、最小化与运行中改尺寸等拒绝路径。未经复测，不改本记录为端到端通过。

## 9. 三月七参考与差异

参考固定到官方 `moesnow/March7thAssistant` 的 `d6dc741f7d7192fde75a6547e813a269893108c6`（2026-12-19）。借鉴独立浏览器会话、专用 profile、重连与新建区分、状态驱动和截图/输入坐标统一；本实现没有整段搬入其业务代码。

重要差异：

- 三月七云端默认逻辑基准1920×1080；MaaNTE资源为1280×720，不能复制常量。
- 其当前主要截图路径为CDP视口截图；video/canvas原帧辅助方法存在不等于当前默认使用。
- 其主截图/输入可全程由浏览器后端处理；MaaNTE普通任务仍走Win32，所以必须额外交接验证。
- 星铁网页DOM、SDK及虚拟鼠标锁后端不适用于云异环。
- 不复制全局进程标签/标题清理策略；只处理自己验证的专用会话。
- 三月七仓库许可证为GPL-3.0，MaaNTE为AGPL-3.0；此处只记录来源，不作法律解释。

### 固定来源

- [三月七云游戏实现](https://github.com/moesnow/March7thAssistant/blob/d6dc741f7d7192fde75a6547e813a269893108c6/module/game/cloud.py)
- [三月七 CDP 输入](https://github.com/moesnow/March7thAssistant/blob/d6dc741f7d7192fde75a6547e813a269893108c6/module/automation/cdp_input.py)
- [三月七浏览器资源管理](https://github.com/moesnow/March7thAssistant/blob/d6dc741f7d7192fde75a6547e813a269893108c6/module/game/browser_mirror.py)
- [三月七许可证](https://github.com/moesnow/March7thAssistant/blob/d6dc741f7d7192fde75a6547e813a269893108c6/LICENSE)
- [MXU2.9.0 Toolbar：预任务失败传播](https://github.com/MaaXYZ/MXU/blob/e8283e4da1bb0c7add6e01091f7d226f9b23bd4d/src/components/Toolbar.tsx)
- [MXU2.9.0 system：取消直接子进程](https://github.com/MaaXYZ/MXU/blob/e8283e4da1bb0c7add6e01091f7d226f9b23bd4d/src-tauri/src/commands/system.rs)
- [Chrome DevTools Emulation 协议](https://chromedevtools.github.io/devtools-protocol/tot/Emulation/#method-setDeviceMetricsOverride)
- [Chrome DevTools Input 协议](https://chromedevtools.github.io/devtools-protocol/tot/Input/#method-dispatchMouseEvent)
