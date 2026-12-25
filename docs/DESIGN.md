# 设计：Orca 桥重新设计

> 2026-12-22 定稿，12-23 并入本仓库。12-23 上午已先在主豆包落地「并发与归属内核」（`doubao/session_core.py`），解决两个机器人同桥并发互相抢会话/抢窗口/文件锁失效的问题；下方常驻 hub 计划仍是后续演进方向，按步骤逐步替换。

## 一句话

旧桥「每修一个点、冒出一个新点」不是因为哪一行写错了，而是因为**状态散、窗口归属靠猜、
界面文案散在三份各抄一遍的 7000 行里**。新设计把这三样各自收拢成一个有唯一写者的模块，
其余代码只读不写。

## 旧桥为什么老出新问题（证据都在旧仓库里）

| # | 根因 | 证据 |
|---|---|---|
| 1 | **状态散在十来个 JSON 里，十几个进程各自「读-改-写」**，靠 `WindowLock`、`_TurnGate`、`_state_lock`、`with_lock`、`_WindowCreateLock` 五种锁文件互斥；D 盘上删除还会静默失效 | 12-22「共享 JSON 并发写坏/丢键」；踩坑记录第 44、45 条；每轮新起一个 `dbask.py` 进程 |
| 2 | **窗口归属靠猜**：谁开的、归哪条会话、能不能收，全靠登记文件 + 最近使用时间推断 | 12-22 两条：分身窗口被另一支 bot 当死窗收掉；读模型时新开空白窗弹到前台。豆包驱动 109 个函数里约 60 个是窗口/进程管理 |
| 3 | **行为靠界面文字推断**：「生成中」「请稍后再试」「允许一次」「按需确认」「工作 · LAPTOP-…」散在代码各处 | 踩坑记录第 35 条（「生成中」命中聊天正文误杀长任务）；12-22 云电脑/本地电脑模式一天内改了三次 |
| 4 | **三份驱动抄着改**：豆包 / 千问办公 / WorkBuddy 三个 ACP 服务端 105～133 个函数里 64 个同名 | 修一处要同步三处；仓库里专门有一个 `bot_parity.py` 检查有没有漏改 |
| 5 | **改了不等于生效、不知道跑的是哪一版**：仓库、三份部署目录、常驻进程各一份代码 | 踩坑记录第 12.5 条和第六节「改文件≠生效（三层）」；README 靠手记 MD5 对账 |
| 6 | **文档成了日志**：README 107 KB、踩坑记录 49 条 111 KB、历史文档 264 KB | 新来的人（或新 bot）读不完，只能反复踩同一个坑 |

## 目标结构

```
Orca ──ACP(stdio)──▶ bridge serve --app doubao --bot <id>      每个 bot 一个，很薄：只做协议翻译
                          │  本机命名管道
                          ▼
                    bridge hub --app doubao --instance main     每个应用实例一个，状态的唯一写者
                       ├─ SessionRegistry   会话 ↔ 聊天 ↔ 窗口
                       ├─ WindowRegistry    窗口归属、租约、回收
                       ├─ TurnRunner        一轮对话的状态机
                       ├─ PageAdapter       apps/doubao/page.py   ← 全仓库唯一含选择器的文件
                       └─ Store             state/doubao-main.sqlite3（WAL）

tools/（bot_send / watchdog / queue）──读──▶ bridge status --json   不再翻状态文件、不再看界面文字
```

```
bridge/
  store.py          统一状态存储（已实现，见 tests/test_store.py）
  hub.py            常驻进程：会话登记、窗口登记、轮次调度、事件流水
  acp.py            ACP 协议框架（initialize / session / prompt / set_config_option）
  windows.py        CDP 连接 + 窗口归属与租约（Win32 只在这里出现）
  turn.py           轮次状态机
  prompt.py         Orca 请求解析（从旧仓库 bridge_common.py 搬入，测试一起搬）
  apps/doubao/contract.py   选择器 + 界面文案（唯一会因应用升级而改的文件）
  apps/doubao/page.py       按契约操作页面：填字、发送、读答案、切模型、切环境
  apps/qwenwork/…  apps/workbuddy/…
```

## 设计决定

1. **状态归属必须有唯一权威、互斥必须由内核托管。** 终态目标是一个应用实例一个常驻写者（hub）；在当前 ACP 多进程模型下，12-23 先用「SQLite 单库原子事务（`BEGIN IMMEDIATE`）+ Win32 命名互斥锁（`OsMutex`）」拿到等价性质：归属记录先抢先得不改主、互斥锁随进程退出由内核自动释放，跨进程 `.lock` 文件、陈旧锁、「删不掉的锁」在豆包主桥上已经消除，且不引入常驻 hub 进程的单点故障。
2. **选择器和界面文案只写在 `apps/<app>/contract.py`。** 每一项有名字（如 `EDITOR`、`SEND_BUTTON`、`BUSY_TOAST`、`PERM_ALLOW_ONCE`），`bridge doctor --dom` 逐项在真实页面上校验并报告哪一项失效。应用升级时改一个文件、跑一次自检，不再全仓库 grep。
3. **一轮对话用状态机，不用聊天正文猜。** `IDLE → TYPING → SENT → GENERATING → DONE | BUSY | BLOCKED | QUOTA | ERROR`，每次转移都记事件流水。watchdog 等工具读状态，不读界面文字。
4. **窗口有归属和租约。** 登记里写明 `owner`（会话键）、`target_id`、`hwnd`、`last_used`；只有超过租约（默认 2 小时）没人续的窗口才会被回收。只读路径（读模型清单等）绝不新开窗口；带会话键的路径绝不退回用户主窗口。
5. **部署是带版本的包。** 仓库打 tag → `bridge deploy` 复制并写入 `VERSION` → `bridge status` 显示仓库 / 部署目录 / 运行中进程三处版本，不一致就报。文档不再手记 MD5。
6. **应用无关的逻辑只写一份。** 新接一个应用 = 写 `contract.py` + `page.py`，其余复用。

## 不变的东西（旧桥踩坑换来的红线，新桥照守）

- 不自动杀掉或重启用户正在用的应用；端口不通且应用在跑，直接返回明确错误。
- 豆包：每条会话一个窗口，不抢前台。2026-12-25 晚起本地模式统一用 `Target.createTarget(newWindow:true, background:false)` 开**原生窗口**并放在屏幕外 `y=20000` 保持渲染（**不最小化**，避免 Chromium 后台节流）；只有显式 `DOUBAO_EXEC_MODE=cloud` 才走旧外部窗口分支。
- ~~同一账号「本地电脑」同一时间只能一个会话占用；豆包发送前切「工作 · 云电脑」（2026-12-22 拍板）~~ **已于 2026-12-25 晚实测证伪并废止**：本地单会话限制来自「豆包浏览器」窗口无 `window.neotix` 沙盒接口，改用原生窗口后同账号本地电脑多会话可真正并发，详见下方「12-25 晚：豆包本地电脑多会话真并发」。
- 拉起任何子进程一律无窗口，网络与子进程调用一律带超时。
- Orca 的请求前缀（`[Orca: …]`、`[Your SOUL.md …]`、群聊引用）按旧仓库已验证的规则剥离，测试用例原样搬入。

## 分步走（每一步都能单独上线、单独回退）

| 步 | 内容 | 上线方式 | 回退 |
|---|---|---|---|
| 0 | **地基**：`bridge/store.py` + 测试（已落地，CI 跑 `tests\test_store.py`） | 已在仓库里，尚未接入任何桥 | — |
| 0½ | **去重①**：三份驱动里一字不差、连常量也一字不差的 17 个函数 + 13 个常量 → `bridge/orca_mail.py`（已落地，五处部署） | 已上线；`tools/deploy_doubao.py` 会把 `bridge\` 包随桥部署 | 把各目录的 `*_acp.py.bak-deploy-*` 换回 || 0⅔ | **去重②**：剩余一字不差的 13 个函数 + 4 个等价小函数 + `_sender_map_path` → `bridge/orca_mail.py`；各桥的 `log` 和路径用 `configure()` 注入（已落地，五处部署） | 已上线 | 同上 |
| 0¾ | **去重③**：5 个「一边修了另一边没跟上」的函数统一（`log / rotate_logs / save_catalog / _dump_long_answer / _fix_paths`，前缀、环境变量名、文件锁用 `configure()` 注入）；5 个应用本身不同的保留并注明（`load_catalog / live_current / main / _cwd_key / _hold_from`）。**去重到此完成。**（已落地，五处部署；`tools/check_shared_module.py` 守住共用模块） | 已上线 | 同上 |
| 1 | 豆包线：hub 骨架，接管「会话 ↔ 聊天」映射和窗口登记；页面操作暂由旧 `dbask.py` 执行 | **三座豆包桥并发内核已全部上线**（12-23）：主豆包 / 分身 2 / 分身 3 统一 `doubao/session_core.py`（各自目录下 SQLite `session-registry.db` 的 `chat_owner` 独占认领 + Win32 `OsMutex`），三座桥 `STATE_STORE_MODE` 全为 `""`；`install.ps1` 与 `orca/clone_doubao.py` 已补齐 `session_core.py`、`bridge/` 包、`bridge_common.py` 等依赖，全新安装和「创建豆包分身…」产出的都是新版 | 外部完整备份一键回退：`D:\Backups\doubao-bridge\backup-20261223-081407\rollback.cmd`（退回重设计前旧版）或 `D:\Backups\doubao-bridge\backup-20261223-082836\rollback.cmd`（退回重设计稳定版），也可 `python tools\backup_doubao.py restore <目录>` |
| 2 | 豆包线：`apps/doubao/contract.py`，`dbask.py` 里 49 处 `querySelector` 改读契约；`bridge doctor --dom` | 同上 | 同上 |
| 3 | 豆包线：`TurnRunner` 替换 `busy / finished_marker / looks_done`；事件流水接入 | 同上 | 同上 |
| 4 | 主豆包切到新 hub | 观察 3 天 | 切回 |
| 5 | `tools/`（bot_send / watchdog / queue）改读 `bridge status --json` | 逐个工具切换 | 每个工具保留旧读法开关一个版本 |
| 6 | 千问办公、WorkBuddy 接入同一 hub（它们各只有一个窗口，比豆包简单） | 逐个应用切换 | 切回 |
| 7 | 部署与文档：`install.cmd`、README 瘦身到 200 行内、CHANGELOG 独立 | — | — |

## 12-23 已落地的豆包并发内核（主豆包 + 分身 2 + 分身 3 全部上线，真机器人实测通过）

为什么不直接等常驻 hub 做完再修并发：用户两个用同一豆包桥的机器人（`bot:豆包test`、`bot:豆包2`）当场就要一起跑，
而常驻 hub 涉及 ACP 进程模型、轮次状态机、工具链全部改读 `bridge status`。先把「抢聊天、抢窗口、锁删不掉、权限切不动」
四个根因收进一个可独立部署、可一键回退的模块，改动面最小、收益立现（主豆包先行真机实测通过后，同一版代码已同步部署到分身 2 与分身 3 桥，三座桥 `deploy_doubao.py --check` 全一致；分身 3 早间的 `bridge-state.db` 试运行开关已关闭，`state_store` 全为 `False`）：

**会话生命周期与独占归属规则（12-23 体检后收口）**：
- `session/close` → `session_core.close_session(sid)`：只清 `sessions` 表的当前连接绑定与桥内存里的会话记录，**保留 `chat_owner`**；这样被关闭会话的窗口锁释放后可被正常回收，但聊天 `chat_id` 不会被别的 `sid` 认领走，原 `sid` 重新 `session/load` 仍能从 `cwd` / `.doubao_chat_id` 找回原聊天。
- `session/delete` → `session_core.clear_session(sid)`：同时删除 `sessions` 与 `chat_owner` 名下归属行，是唯一释放聊天独占归属的入口。
- `session_core._conn()` 的表结构初始化（`WAL` + `CREATE TABLE/INDEX`）按 `os.path.abspath(db_path)` 每进程只做一次（`_SCHEMA_LOCK` 保护），避免高频只读查询反复执行 DDL 抢写锁；建库时清理 14 天前的 `events` 事件流水。

**离线测试对 Orca 的零接触纪律（12-23 CI 假绿教训）**：
- 查发件人名字的函数在共用模块 `bridge/orca_mail.py` 内，读的是 `orca_mail` 模块自己的 `SENDER_MAP_FILE` / `SHARED_SENDER_MAP` 全局变量；单测改对照表路径时**必须同时改 `acp.SENDER_MAP_FILE` 与 `acp._orca_mail.SENDER_MAP_FILE` / `SHARED_SENDER_MAP`**（`LOG_FILE`、`SENT_LOG_FILE` 同理），不能只改桥模块里的同名变量。
- `_refresh_sender_map` 支持 `BRIDGE_DISABLE_SENDER_REFRESH=1` 直接返回原 `names`，`tools/run_tests.py` 已对所有测试子进程强制注入该开关与干净临时 `DOUBAO_SENDER_MAP`；测试临时目录一律用 `tempfile.mkdtemp`，禁止复用固定 `%TEMP%` 子目录以免旧 `senders.json` 残留造成假绿。
- `tools/run_tests.py` 失败摘要先列 `FAIL` 断言行再列 stdout 尾部，不再被 stderr 日志淹没。

**安装与新建分身的依赖完整性硬约束（12-23 补齐）**：以后给豆包桥新增「必须随桥部署的模块或子包」，必须同时改三处，否则会在某条路径漏装：
1. `install.ps1` 的 `$layout`（全新安装落地到 `doubao-agent` 与 `db\v2`）；
2. `tools/deploy_doubao.py` 的 `INSTANCES` / 部署逻辑（已有三座桥原地升级）；
3. `orca/clone_doubao.py` 的 `BRIDGE_FILES` 或子包拷贝逻辑（桌面「orca智能体增加」→ `agent_adder.py` → 同目录 `clone_doubao.py` 新建分身；部署根目录下 `orca/clone_doubao.py` 也由 `install.ps1` 同步更新）。
防回归测试：`tests/test_clone_bundle.py`（`tools/run_tests.py` 的 `clone-bundle` 项）会在临时目录模拟安装布局并真实调用 `create_clone`，验证新建分身依赖齐全、端口隔离正确、可正常 import 全部桥依赖。

1. **归属层（`chat_owner`）与互斥层（`OsMutex`）分离**：
   - 归属是长期的「这条豆包聊天归哪个桥 `sessionId`」——落 SQLite，`claim_chat` 原子先抢先得、永不改主；`session/load` 只恢复本 `sid` 的绑定或无人认领的非临时 `cwd` 聊天，冲突时桥自动 `--new` 开新聊天重发。
   - 互斥是短期的「这一刻谁在点发送/谁在操作窗口」——用 Win32 命名互斥锁，进程崩溃/被强杀由内核回收，不留锁文件。锁名只按锁键 md5（`Local\DoubaoBridge_<hash>`）计算，因此 `D:\Tools\doubao-agent` 里的桥与 `D:\Tools\db\v2` 里的 `dbask.py` 天然拿到同一把锁，而数据库路径统一由 `DOUBAO_SESSION_DB` / `DOUBAO_BRIDGE_HOME` 指向桥目录。
2. **窗口生命周期**：窗口仍按会话键隔离（`window.name` + `bridge_windows/*.json` 登记），但回收权收紧——只收 `.json` 登记、用 `_win_in_use` 探测互斥体判断是否在用、且绝不回收 `session_core` 里已有聊天绑定的其他会话窗口。
3. **权限与运行环境**：
   - 「全部允许」权限**首选直设权限 store**（2026-12-25 晚起）：`req("Ccw").R.getState().setMode("always_allow")` + `markAlwaysAllowConfirmed()`，用 `req("Ccw").k()` 校验并回写 `localStorage["doubao-authorization-mode"]`（对应 `sandbox_auth_type=2`），秒级完成；原纯 JS `dispatchEvent` 指针事件点 `button[aria-label="全部允许"|"按需确认"]` 保留作兜底。
   - 「云电脑」模式工具栏没有本地权限下拉，切换时直接跳过（避免每次白等十几秒），生成期间的「允许一次」确认由等待循环每秒 `approve_cloud_confirm()` 处理。
   - **（12-25 晚更新）** 默认「本地电脑」（`DOUBAO_EXEC_MODE` 未设即 `local`）：原生窗口沙盒 READY + `oi` store 写 `LocalPC(2)` 后可多会话本地真并发，不做本地整轮串行（仅显式 `DOUBAO_LOCAL_SERIAL=1` 才加串行兜底）；只有显式 `DOUBAO_EXEC_MODE=cloud` 才走「云电脑」优先 + 5/15/30 秒退避。下方新增专节说明。
4. **验收口径**：不用分身代替、用用户 Orca 里的真机器人并发实测——核对①两端各恢复不同 `chat_id` 且 `chat_owner` 一一对应，②`dbask` 发送与生成时间窗重叠，③Orca `agent read` 新增 `role=assistant` 回复只含各自暗号，`state=done`，④日志无「请稍后再试」、无 `claim_chat` 异常。12-23 08:23 与 08:26 两轮均达标（详见 README 更新记录）。

## 12-25 晚：豆包本地电脑多会话真并发（现行口径，取代 12-22/12-23「云电脑优先」）

用户反馈：Orca 里同一豆包桥建多个机器人干活时，机器人开的窗口只能切「云电脑」，切「本地电脑」就卡住；而豆包本体随便开多少个会话都是本地电脑、互不抢占。要求「像豆包本体一样想开几个开几个、都是本地电脑、同时干活不抢」，并明确分身3 不建机器人（仅代码同步最新）。

### 核心结论：「本地只能 1 会话」是窗口类型伪限制，不是账号限制

| 对比项 | 外部 `Doubao.exe --new-window` 开出来的窗口（旧桥） | 浏览器级 CDP `Target.createTarget({url:"chrome://doubao-chat/chat", newWindow:true, background:false})`（现行桥） |
|---|---|---|
| 窗口形态 | 「豆包浏览器」窗口（初始/部分标题含「豆包浏览器」） | 豆包原生窗口（独立 HWND / `windowId`） |
| `window.neotix` | 不存在 | 存在 |
| 沙盒状态 | `isReady: false`，`isSupportLocalComputer()` 检查失败弹「请稍后再试」 | `isReady: true`（原生沙盒 READY） |
| 可选运行环境 | 容器 SPI 过滤为 `isCloudDevice`，默认 `RuntimeType_Cloud_VM(1)` | 默认就是「本地电脑」（`LocalPC=2`） |
| 多窗口本地并发 | 不能（无沙盒接口只能降级云电脑） | **可以**（多 `chat_id` 各自独立本地工作目录并行） |

旧桥的二次放大：`_busy_toast` 把沙盒未就绪弹出的「请稍后再试」当成「本地电脑被其它会话占用」，按 5/15/30 秒退避死循环重试，让用户看到「一切到本地电脑就卡死」。

### 现行运行链路（默认即本地，Orca 零改动接入）

1. **Orca 新建机器人即新会话**：`session/new` 每次生成新 `sid = "doubao-" + uuid4().hex[:16]`（`first=True, chat_id=None`）；Orca 建机器人前临时读模型的会话会 `session/delete` 且全程懒加载不开窗口。每个真实新机器人首轮发问才懒开一个自己的原生窗口。
2. **原生窗口两阶段短锁**（`_create_native_window_for_key`）：
   - `Target.createTarget` 必须传 `background: False`（`background: True` 会被 Chromium 后台节流，React 正文 12~25 秒 `innerText` 仍为 0）。
   - 全局命名互斥锁 `DoubaoBridgeWinCreate_<port>` **只包住** `createTarget` + `_enum_own_top_hwnds()` 找新 HWND（新窗口前几秒标题为空，不能按标题长度过滤）+ `_show_offscreen_quiet` 挪到屏幕外 `y=20000`（**不最小化**）+ 开焦点仿真，约 1~3 秒即释放。
   - 等 `window.neotix` + `[contenteditable="true"]` 就绪在**锁外并发**做（实测约 8~11 秒），一个慢窗口绝不卡住其它机器人。
   - 本地模式下 `own_window` 不包外层长锁，最多重试 3 次原生开窗，**绝不退回外部 `Doubao.exe --new-window`**（外部进程还会写 `D:\doubao\app\debug.log` 触发系统内置安全策略拦截）。
3. **老会话无感迁移**：本地模式下登记 `native:false` 的旧「豆包浏览器」窗口不再复用（旧窗口保留不动），改用原生窗口打开并通过 `goto_chat` 回到已绑定的原 `chat_id`；因此老机器人不丢上下文即可从云电脑切回本地电脑。
4. **把本地电脑写进草稿作用域**（`Cdp.ensure_local_mode`）：
   - 通过 webpack chunk `push` 取 `req`，用 `req("s").uniParamsManager.getParam("device_id")` 拿本机 `local_device_id`；DI 容器 `req("rU4").N()`（fallback `dc.y()`）+ token `req("Cq").A.RuntimeEnvironment.Service`（fallback `req("nP6").E("agent.runtime-environment.service")`）取 `RuntimeEnvironment` 服务。
   - store 注册器是 **`req("oi")`**（`oi.B(name)` 返回 state 对象，`oi.Q(name)` 返回 zustand store；`Qwv` 仅作兼容兜底）：从 `chatViewCoreStore.currentChatViewConfig` 和 `chatInputStore` 收集 `chatKey`（新草稿形如 `local_...`）、`chatId`、`localChatId` 等作用域。
   - 用 `req("QY").t(scope, {deviceId, runtimeType:2, appId})`、`svc.applySyncedSelection` 与 `await svc.applySelection(primary, sel, {source:"task_runtime_env_button_select"})` 写入；`req("TSj").sandboxEnvironmentController` 未 ready 时限频 30s `requestUpdate()` 并最多等 15s。成功日志形如 `本地电脑已就绪（原生沙盒 READY，runtimeType=2，scope 数 1，chip=本地电脑）`。
5. **权限全部允许**（`ensure_full_allow`）：`req("Ccw").R.getState().setMode("always_allow")` + `markAlwaysAllowConfirmed()`，`req("Ccw").k()` 校验并回写 `localStorage["doubao-authorization-mode"]`，落盘 `sandbox_auth_type=2`。
6. **绝不空发与慢首字会话号补报**：
   - `new_task()` 已在 `/chat` 空草稿任务页（无 `/chat/<id>`、0 回答气泡、有环境 chip、有编辑器）时跳过侧栏点击，避免二次重挂载吞掉紧接着的插字。
   - `_submit()` 插字后最多 5 次（重聚焦 + 清空 + 重插）核对非空白文本长度达标才点发送；不达标直接返回 `no-button` 让上层重试。按钮 click 后草稿未清且非 busy toast 自动按 Enter。
   - 首轮 URL 变 `/chat/<id>` 可能要等首字（`DeepSeek V4.1 Flash / 最高` 实测思考 20~125s），发送后 3.2s 未拿到 `chat_id` 时，必须在 `final` 前补读 `chat_now(cdp)`、执行 `claim_chat` 认领并 `emit({"type":"chat"})`，同时在 `final` 事件与 `--json` 里带 `chat_id`。
7. **并发隔离边界**：
   - 每个会话独立 `chat_id`（`session_core.claim_chat` 原子独占认领，先抢先得永不改主）、独立窗口（`win_key=sid`，`window.name=db-bridge-window:<sid>`）、独立窗口锁（`WindowLock(_window_lock_path(sid))`、`dbask-<key>.lock`、`chat-<id>` `OsMutex`）。同会话第 2 句起钉住同一 `chat_id`。
   - `DOUBAO_EXEC_MODE` 默认 `local`，显式 `cloud` 回退旧云电脑模式；`DOUBAO_LOCAL_SERIAL=1` 是显式串行开关，默认关。
   - 命令行/文件/代码任务并发不冲突；多个会话若同时做桌面 GUI 鼠标键盘点击，物理鼠标仍只有一只，GUI 点击类操作需自行评估。

### 验收证据与回退
- 真机实测证据与回退命令见 `README.md` 的 `2026-12-25` →「豆包默认『本地电脑』+ 原生窗口多会话真并发」。
- 防回归离线测试：`doubao/tests/test_local_native_mode.py`（已加入 `tools/run_tests.py`，纯 mock 不连真豆包）。

## 怎么算成功

- 连续 7 天没有「窗口归属」和「状态文件」两类故障（旧桥 12-22 一天 7 条修复里占 3 条）。
- 应用升级后，从发现到修好只需改 `contract.py` 并通过 `doctor --dom`。
- `python tests/test_store.py` 及后续所有离线测试全绿，CI 每次推送都跑。
- 新增一条踩坑记录时，必须同时新增一条对应的测试；没有测试的坑不算修完。

## 目录说明

```
bridge/            共用底座（应用无关）
bridge/apps/<app>/ 每个应用两份文件：contract.py（选择器与文案）、page.py（按契约操作页面）
tests/             离线测试：不连 Orca、不碰任何应用窗口
docs/DESIGN.md     本文
```


---

## 2026-12-25 深夜：仓库梳理与既有改动的安全收敛记录

本轮在 12-25 白天「本地电脑多会话真并发」（`0b8e2b2`）上线之后做了一次全仓审查，对日间其他智能体提交的补丁做了以下架构性取舍（详细命令与参数见 `README.md`「自检、部署与运维工具说明」一节）：

1. **自动确认弹窗：安全优先于「什么都能点掉」**
   - 明确禁止 `Input.dispatchKeyEvent`（尤其 `Ctrl+Enter`）和 DOM `.focus()`：非模态焦点下这两样动作会把用户正在输入的聊天草稿直接发出去或把豆包窗口抢到前台。
   - 非模态底部按钮不再做坐标兜底点击；坐标点击只保留给 `[role="dialog"]` 模态框内、前面 JS 手段都无效时的第 4 级手段。所有重试必须受弹窗签名 `sig` 的退避冷却约束（冷却期零 CDP 查询）。
   - 外部兜底 `tools/approve_watch.py` **不进任何常驻看门狗/保活脚本**，只作为可选人工手动运行的安全工具；正常路径由桥内 `approve_cloud_confirm` 自己承担。`jail2_watch.ps1` 维持不动、也不负责拉起 `approve_watch`。
2. **多会话并发下，桥进程「数量」不等于「重复」**
   - 本地多会话架构天然是「1 个启动父进程（`doubao.exe --acp`）对应 1 个桥子进程（`doubao_acp.py`）」。N 个机器人/群并发就有 N 个桥，按目录聚合 >2 个判多余是「单窗口单机器人」时代的假设，与现行架构冲突。
   - 因此桥去重判据收敛为拓扑判据：**父进程已死（孤儿）** 或 **同一父进程下同一脚本 >1（重复拉起）**。GUI 自检和 `bridge_doctor.ps1` 共用这一判据。
3. **回执闭环：以「队列版本之后的本机首次见到时间」为准，不看工作树脏不脏**
   - `orca orchestration inbox --json` 消息对象无时间戳字段，所以在 `agent_state.py` 侧维护持久化映射 `message_id -> first_seen` 并原子写 `inbox_receipts.json`。这样同一单号退回重交后，只有晚于本次队列更新时间首次出现的回执才算数。
   - worktree 未跟踪临时文件（如 `.tmp/`、`__pycache__`）几乎永远存在，`$wtDirty.Count -gt 0` 等价于「所有派单恒已落地」，必须删除，不能靠文档提醒规避。
4. **遍历类判据必须有「原地剪枝 + 硬时间预算 + 单实例护栏」三件套**
   - 任何跑在计划任务和 GUI 自检同步路径上的目录扫描，都不能假设磁盘快或目录小。`project_silent_min` 给 4 秒预算 + 1500 目录上限，宁可少看几个深层文件也不能卡死自检；正式运行用命名互斥体保证不叠罗汉；`--dry-run` 保持纯读且不抢锁。
5. **多副本治理策略：权威源唯一、就地收敛、显式 `--check`**
   - 不为老装机的历史路径新建更多平行目录，只把已存在的线上副本用 `sync_ops_scripts.py` 就地同步（覆盖先备份、保留 CRLF/BOM、绝不碰数据文件），并提供 `--check` 做只读漂移告警。
6. **不改公开仓库历史的边界**
   - 仓库历史中的 30.8MB `豆包分身创建器.exe` 虽拖慢 clone，但公开仓库改写历史 + force-push 会破坏所有现有 fork/clone 的 commit 引用。**默认原则仍是不改写公开仓库历史，每次必须主人单独明确批准。** 12-25 白天仅先用 `.gitignore` 防新增；当晚主人审阅清单后明确批准一次性清洗这一个 exe，遂用 `git filter-repo` 仅剔除 `dist/豆包分身创建器.exe` 单一路径（其余 blob 的 SHA-1 逐一断言完全不变），并用 `--force-with-lease=refs/heads/main:<旧SHA>` 安全 force-push（防误覆盖他人并发提交）；改写前完整 `.git` mirror 备份留档于 `D:\Backups\doubao-bridge\pre-history-rewrite-*\repo-mirror.git` 可随时回滚；`stash@{0}` 过期项与本地垃圾文件一律「先备份到 `D:\Backups\` 再移出」，不做不可恢复删除。
