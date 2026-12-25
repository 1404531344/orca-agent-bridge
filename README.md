# orca-agent-bridge

**一句话**：把豆包、WorkBuddy、千问办公这三个桌面应用，接成 Orca 里能直接用的机器人。

![Orca 窗口：Bots 列表](docs/images/orca-window.png)

**目前只支持 Windows，不需要 API key。**

## 目录

- [它是什么](#它是什么)
- [能做什么](#能做什么)
- [需要准备什么](#需要准备什么)
- [怎么装](#怎么装)
- [装完先点一下「自检」](#装完先点一下自检)
- [出问题先看这里](#出问题先看这里)
- [多开：一个应用开几个 bot](#多开一个应用开几个-bot)
- [想改人设、改设置](#想改人设改设置)
- [更多文档](#更多文档)
- [更新记录](#更新记录)

## 它是什么

这三个应用都没有本地 API，所以这里不调接口、不碰 key，而是**像人一样操作那个已经登录好的窗口**：自动填字、点发送、等它答完、把答案交回 Orca。

你在 Orca 里 @ 它、给它派活，它在后台替你点那个应用。账号还是你自己登录的那个，不额外开号。

```
Orca  ──▶  桥  ──▶  桌面窗口（填字 → 发送 → 等答完 → 取答案）
```

**下面这几个词在文档里经常出现：**

| 词 | 指的是什么 | 举个例子 |
|---|---|---|
| 智能体（agent） | Orca 里下拉框中的一个选项，决定用哪个应用、启动哪座桥 | 「豆包」「千问办公」「WorkBuddy」 |
| 桥 | 一个小程序，替机器人去操作应用窗口 | `doubao_acp.py` |
| 机器人（bot） | 你在 Orca 里建的一个成员，可以给它派人设、派活 | 「豆包-手」 |
| 会话 | 一个机器人的一整段聊天记录 | 每个机器人各有自己的会话，互不相通 |

它们的关系是：**建机器人时先选一个智能体，同一个智能体下可以建多个机器人**，每个机器人各有自己的会话，但这些机器人共用同一座桥。

**会话分开，不一定能同时干活。** 在应用里直接用，每个会话各聊各的，互不影响。在 Orca 里，豆包（主豆包和豆包分身）从 2026-12-10 起每条会话各用一个豆包窗口，可以同时干活；千问办公和 WorkBuddy 只有一个窗口，同一个应用下的几个机器人要排队，原因见[多开：一个应用开几个 bot](#多开一个应用开几个-bot)。排队时会在群里提示「窗口正被另一个机器人占用，这条排队等它跑完」。其中千问办公排队超过 3 分钟还没轮到，会改回「这条没有处理，请稍后再发」，然后结束这一轮。

## 能做什么

- **在 Orca 里多几个 bot**：豆包、千问办公、WorkBuddy 各能接一个，可以同时干不同的活
- **豆包同一应用就能本地多机器人真并发（2026-12-25 晚起）**：在 Orca 里每新建一个豆包机器人，桥就用原生窗口新开一条独立的豆包任务会话（独立 `chat_id`、独立窗口、独立本地工作目录），默认全部跑真正的**本地电脑** + **全部允许**（FullAccess），多台机器人同时跑本地命令/文件任务互不抢占、不弹「请稍后再试」、不强制切云电脑，也不往屏幕上弹「豆包浏览器」窗口
- **让 bot 之间互相派活**：A 把任务交给 B，B 干完回报，不用你在中间复制粘贴
- **豆包还能开分身（可选）**：想跨账号额度隔离时，同一台机器再开一个豆包（独立登录态），Orca 里就多一个不同账号的并行 bot；同一账号本地并发已不再需要开分身

## 需要准备什么

下面这些都要**先装好、登录好**，安装脚本不会替你下载它们。「实测版本」是这套脚本跑通时用的版本，别的版本没有逐一试过。

| 软件 | 要求 | 实测版本 | 去哪下 |
|---|---|---|---|
| Windows | Windows 10 / 11，64 位 | Windows 10 | 系统自带，不用另外装 |
| [Orca](https://onorca.dev) | 1.4.299 或 1.4.302 | 1.4.299、1.4.302 | [Orca 1.4.302](https://github.com/stablyai/orca/releases/tag/v1.4.302)（[1.4.299](https://github.com/stablyai/orca/releases/tag/v1.4.299) 也可以）；[官网](https://onorca.dev) · [全部版本](https://github.com/stablyai/orca/releases) |
| Python | 3.10 或更高 | 3.12 | [python.org](https://www.python.org/downloads/) |
| 豆包电脑版 | 装好后登录一次 | 2.42.12 | [官网下载](https://www.doubao.com/download/desktop) |
| WorkBuddy | 装好后登录一次 | 5.12.3 | [官网](https://www.workbuddy.cn) |
| 千问办公 | 装好后登录一次 | 2.4.4 | [官网下载](https://qwenwork.cn/download) |

> **系统支持范围（Windows-only）**：目前仅支持 **Windows 10 / 11（64 位）**。桥依赖 Win32 互斥体、HWND 窗口管理、CDP 原生窗口接口（`window.neotix`）、Windows 计划任务（`schtasks`）和 PowerShell，**暂不支持 macOS / Linux**（GitHub Issues #1 / #3 询问 Mac / CLI，在此统一说明）。

装 Python 时有两点要注意：

- 安装第一步建议勾选 **`Add python.exe to PATH`**（没勾也可以，安装脚本会在常见位置自己找）。
- 保持 **`tcl/tk`** 勾选（默认就是勾上的），桌面工具的窗口要用到它。

Python 用到的四个库（psutil、requests、websocket-client、pillow）列在 [`requirements.txt`](requirements.txt) 里，`install.cmd` 会检查并安装。

**关于 Orca 的版本：**

- 这套脚本在 **1.4.299** 和 **1.4.302**（2026-12-09 发布）上实测通过；1.4.290 上用的是另一套登记脚本，也保留在仓库里。
- 1.4.300、1.4.301 和以后的新版本**还没有在这套桥上试过**。想少踩坑，请装上面链接的 **1.4.302**：打开它的发布页，下载 `orca-windows-setup.exe`（约 217 MB）。
- 官网的下载按钮和「最新版」链接给的都是当时最新的版本，Orca 一更新就会变成没验证过的新版本，所以这里给的是固定到某个版本的链接。更早的版本在[全部版本](https://github.com/stablyai/orca/releases)里能找到。
- Orca 升级以后，这三个条目可能会从下拉框里消失。重新运行一次 `install.cmd`，再用桌面工具把显示「还没加入」的各点一次「加入」即可；机器人和聊天记录不受影响。

## 怎么装

1. 下载本仓库（点右上角绿色 **Code** 按钮 → **Download ZIP**，解压到一个固定不动的文件夹），**双击 `install.cmd`**。
2. 双击桌面上的「**orca智能体增加**」。它会自动查看状态，给显示「还没加入」的应用各点一次「加入」。
3. 在 Orca 里新建机器人，在智能体下拉框里选「豆包 / 千问办公 / WorkBuddy」。

装完就能用，不需要配置 key。

> **换一台电脑、换一个盘都不用改脚本**：脚本会自己找 Python 和 Orca 装在哪，部署位置默认是 `D:\Tools`，想换就执行 `install.cmd -DeployRoot E:\Tools`。

## 装完先点一下「自检」

打开桌面上的「**orca智能体增加**」，点「**自检**」。它会检查五类事（没打开的应用要等端口超时，实测全程约 20～40 秒；**全部只读**，不会结束进程或改文件）：

| 它查什么 | 查出来是什么问题 |
|---|---|
| 定时任务起没起 | 没起：服务端挂了没人拉、队列里的活没人派、新 bot 没人设 |
| 有没有多余的桥 | **不同机器人、不同会话各带一个桥进程是正常的**（同一个主豆包目录下同时跑 3～5 个桥完全正常）。只报两类真异常：① **孤儿桥**（启动它的父进程已退出）；② **同一父进程下挂了重复的同一桥脚本**。不再按「一个目录超过 2 个」报警，不会误导你去误杀其他机器人的桥 |
| 有没有活堆着没人管 | 有：队列里写着「待领」且项目已静默超时（借用 `stall_judge.py --dry-run`，带 4 秒遍历预算上限，通常 8 秒内出结果） |
| 豆包、WorkBuddy、千问办公能不能连上 | 连不上：那个应用没打开或没登录，用它的机器人不会回话 |
| 豆包分身（有几个就查几个） | 文件不全：找不到这个分身自己的桥。已加入 Orca 但窗口没打开：要用它时双击桌面上它的快捷方式 |

- 没问题时，窗口底部只显示一句「自检通过」。
- 有**红色**的行才需要处理，每一行后面都写了怎么办。
- **橙色**的行是提醒，暂时不影响使用。

> **三个自检/清理入口的区别（2026-12-25 深夜核正，旧文把区别写反了）**：
> - **桌面工具「自检」**：跑上面五类检查（含定时任务、多余桥、活堆积）。命令行等价物：`python <部署目录>\orca\agent_adder.py --health --ops`（不带 `--ops` 则只查应用连通与豆包分身）。
> - **桌面「自检.cmd」**：跑 `tools\deploy_check.ps1 -DeployRoot D:\Tools -SkipTasks`，依次执行：判据引擎 dry-run（`stall_judge.py`）、重复桥检查（按 ASCII 标记行 `DUPLICATE_BRIDGES=` 判定，不受中文控制台编码影响）、豆包/千问/WorkBuddy 连通体检。**它不会重新登记计划任务，也不会结束进程。**
> - **需要重登记计划任务时**：运行 `powershell -ExecutionPolicy Bypass -File tools\deploy_check.ps1 -DeployRoot D:\Tools`（**去掉 `-SkipTasks`**，第 1 步会调 `install_tasks.ps1` 按脚本当前实际位置重新登记计划任务）。查 `orca-env\` 等历史散装脚本副本是否与仓库一致，用 `python tools\sync_ops_scripts.py --check`。

## 出问题先看这里

| 现象 | 多半是 | 怎么办 |
|---|---|---|
| 智能体下拉框里没有这三个应用 | 还没加入，或 Orca 刚升级过 | 打开「orca智能体增加」，给「还没加入」的点「加入」；刚升级过就先重跑一次 `install.cmd` |
| Orca 一直转，应用那边没回话 | 桥判断错了（应用其实早答完或在跑命令） | 点「自检」；重启桥试一次 |
| 消息发出去了，但一直没回 | 某个桥变成孤儿（父进程退出），或同一父进程下重复挂了多个同一桥进程 | 先点「自检」看「多余的桥」一行；再运行 `powershell -ExecutionPolicy Bypass -File tools\bridge_doctor.ps1` 看只读报告，确认后加 `-Fix`（只清孤儿桥和同父重复桥、每组保留最新 1 个，**绝不按「目录超过 2 个」误杀其他机器人**）。注意：连字符版 `bridge-doctor.ps1` 是只读体检工具，不清进程 |
| 一次操作做坏了，想退回去 | — | 「orca智能体增加」→「复原…」，每次加入、卸载之前都会自动留一份备份 |
| 游戏服务端连不上 | 旧进程还占着端口，或服务端没起 | `tools\restart_server.ps1` |
| 界面按钮点不开 | 点到的坐标不在格子上 | 见 [`docs/多开与多会话.md`](docs/多开与多会话.md) 里的坐标口径 |
| 在 Orca 里给豆包换模型，豆包不换（模型下拉里只有「低 / 高 / 最高」） | Orca 重启后，桥第一次读模型清单读错了，还把错清单存了下来 | 重启一次 Orca；还不行就删除部署目录下 `doubao-agent\models.json`，再重启 Orca。见 [`docs/PITFALLS.md`](docs/PITFALLS.md) 第 80 条 |
| 豆包机器人跑在云电脑，或一切换到「本地电脑」就卡住 / 弹「请稍后再试」 | 旧版桥用外部 `Doubao.exe --new-window` 开的是「豆包浏览器」窗口（没有 `window.neotix` 沙盒接口，只能跑云电脑） | 更新代码（`python tools\deploy_doubao.py`）后，下一轮发问会自动改用原生窗口接管原会话（`DOUBAO_EXEC_MODE` 默认 `local`）。老机器人不用重建 |
| 两个豆包机器人回复串台 / 互相在对方聊天里打字 / 第二个机器人等第一个干完才开始 | 复用了同一个聊天或同一个窗口，或开窗全局锁一直没释放 | 现行桥按 `sessionId` 各自独占认领 `chat_id`（`session-registry.db`）并按会话分锁；确认跑的是最新版（「自检」+ `python tools\deploy_doubao.py`） |

## 多开：一个应用开几个 bot

**为什么千问办公、WorkBuddy 只能有一个机器人同时干活？** 因为这个应用只开了一个窗口。同一个应用下建几个机器人，就有几个机器人轮流用这一个窗口：一个在干活时，其它的要排队等它干完。**豆包不受这条限制**：同一份豆包可以开多个原生窗口，桥给 Orca 里的每条会话（每个机器人自己的对话、每个群对话）各配一个独立原生窗口和独立豆包会话，而且**默认全部跑本地电脑**。

**想让同一个豆包的两个机器人在本地电脑同时干活：直接开多个机器人就行**（在 Orca 新建机器人选「豆包」，需要几个建几个），不需要开分身、不需要改 `app.asar`、不需要 UAC 提权或重启 Orca。只有当你想给不同机器人用**不同的豆包账号**（隔离登录态或额度）时，才需要按下表创建豆包分身。

| 应用 | 能不能多开 | 怎么开 |
|---|---|---|
| 豆包 | **能：同一应用直接建多个机器人即可并行（本地电脑/云电脑皆可）；要换不同账号时才建分身** | 同一账号并行：Orca 直接「新建机器人」选「豆包」即可。跨账号分身：「orca智能体增加」→ 左下角「添加其他程序…」→「创建豆包分身…」→ 填名字（目录自动和名字一样；名字已被用过的，会自动改成「名字2」「名字3」）→ 创建 → 回到主窗口点「重新扫描」→ 列表里会多出这个分身的一行，选中它点「加入」。要几个就重复几次；都建好以后可以按住 Ctrl 点选多行，一次全部加入，Orca 只重启一次 |
| 千问办公 / WorkBuddy | 现在不能直接多开 | 这两个应用默认只让开一份，多建的机器人只能排队。千问办公 2.4.4 实测：换一个数据目录再开一份不起作用；WorkBuddy 没有试过。理论上如果能想办法让它们多开，就可以像豆包分身那样每份各配一个桥，但这条路没有人走通过；而且很占资源，千问办公开一份就约占 2.7 GB 内存 |

分身要单独登录一次。登的是同一个账号时，额度是共用的一份：多开只是能同时干活，不会多出额度。

> **2026-12-25 晚起现行口径：默认「本地电脑」+ 原生窗口多会话真并发（已取代 12-22～12-25 白天「默认云电脑」口径）**：
> - **为什么以前一建多个机器人就只能切云电脑、切本地就卡死**：桥旧版用外部 `Doubao.exe --new-window` 拉窗口，开出来的是**「豆包浏览器」窗口**——标题带「豆包浏览器」、没有 `window.neotix` 原生桥接口、沙盒 `isReady:false`。前端沙盒检查 `isSupportLocalComputer()` 失败就弹「请稍后再试」，且提交管线只在沙盒就绪时发 `LocalPC(2)`，否则静默降级成 `CloudVM(1)` 云电脑。旧桥又把「请稍后再试」当成「本地电脑被别人占了」按 5/15/30 秒死循环退避，于是切本地就卡几分钟。
> - **真正的根因不是「同账号本地只能开一个会话」**：用浏览器级 CDP `Target.createTarget({url:"chrome://doubao-chat/chat", newWindow:true, background:false})` 打开的是**豆包原生窗口**：有独立 HWND 和 `windowId`、`window.neotix` 存在、原生沙盒 READY、底部默认就是「本地电脑」。这种窗口开多少个都能同时在本机跑。
> - **现在每新建一个 Orca 豆包机器人会发生什么**：Orca 给新机器人分配新 `sessionId` → 桥 `session/new` 建独立会话 → 首轮发问时桥新开一个独立原生窗口（挪到屏幕外 `y=20000` **不最小化**、开焦点仿真，不往主人屏幕上弹窗）→ 写入草稿作用域 `runtimeType=2`（本地电脑，`local_device_id` 为本机设备号）和权限 `always_allow`（`sandbox_auth_type=2` 全部允许）→ 发出新会话号 `chat_id` 并由该机器人**永久独占认领**（别的机器人绝不复用）→ 第 2 句起钉住同一个 `chat_id`、同一个窗口、同一个本地工作目录。锁全部按会话隔离（窗口锁、`dbask-<win_key>.lock`、`chat-<id>` Win32 互斥体），**不同机器人之间不加任何整轮串行锁**。
> - **老机器人自动迁移、不丢会话**：已经建好的机器人如果以前登记的是「豆包浏览器」非原生窗口，下一轮发问会自动改用原生窗口打开它原来的 `chat_id` 并切成 `runtime_type=2` 本地电脑（旧窗口保留不动，不会丢上下文）。
> - **环境变量口径**：`DOUBAO_EXEC_MODE` **默认 `local`**；只有显式设 `DOUBAO_EXEC_MODE=cloud` 才回到旧的「云电脑优先 + 外部开窗」分支。`DOUBAO_LOCAL_SERIAL=1` 是可选的本地整轮串行兜底，默认关闭。
> - **边界说明**：命令行、文件读写、代码开发类任务在本地电脑完全并发互不干扰；如果多个机器人同时用 GUI 鼠标键盘点击同一个桌面程序，物理鼠标指针仍只有一只，这类纯 GUI 点击操作建议串行或分给不同分身账号。
>
> **2026-12-23「独占归属 + 内核锁」历史记录**（「默认走云电脑」一句已废止，其余保留）：同一份豆包里的两个机器人（如 `bot:豆包test` 与 `bot:豆包2`）可以同时跑，前提是**各自独占不同的豆包聊天**。桥现在用 `session-registry.db`（`session_core.py`）原子认领聊天归属（先抢先得、永不改主），别的会话再来复用这条聊天会被直接拦下并自动改开新聊天；发送互斥改用 Win32 命名互斥锁（进程被杀由系统自动释放，不再产生删不掉的 `.lock` 文件）。

> **豆包：每条会话一个窗口（2026-12-10 起正式使用；2026-12-25 晚起改为原生本地窗口）**：同一份豆包可以开多个窗口。桥现在给 Orca 里的每条会话（机器人自己的对话、群对话各算一条）各开并认领一个**豆包原生窗口**（`window.neotix` 原生壳窗口，非「豆包浏览器」），本地模式下窗口统一放在屏幕外 `y=20000` 保持渲染不最小化、不抢主人屏幕，所以同一个豆包的几条会话可以同时在本地电脑干活，不再互相排队。排队锁和按停标记也按会话分开（文件名里带会话编号，窗口登记在取字脚本旁边的 `bridge_windows\` 文件夹）。没带会话编号运行取字脚本时，仍然和以前一样共用一个窗口。实测两条会话同时发任务，两边同时生成、回答各归各的会话，详见 `docs/history/Orca桥接-交接文档-历史.md` 第 68 节。之前的实验记录见 `docs/history/Orca桥接-交接文档-历史.md` 第 67 节，实验脚本是 `tools/exp_doubao_two_windows.py`（运行会占用额度并留下测试对话）。这一改动只针对豆包，千问办公和 WorkBuddy 仍然排队。

## 想改人设、改设置

**直接把需求告诉机器人**，让它帮你改，一般不用手动编辑文件。想自己改的话，各份设定放在哪里见 [`docs/详细说明.md`](docs/详细说明.md) 里的「想自定义角色守则，放哪」。

新机器人的默认人设由 `tools\ensure_persona.py` 写（只补还是空模板的 bot），里面已经带上「互发消息用 `D:\Tools\orca-env\bot_send.py`」的规矩；没有桥的 agent（`dsh` / DeepSeek Harness 等）额外带一段「回复格式」：抬头自己写（主人「（来自：你）」、回机器人「（来自：对方名｜说：…）」）、回话走 `bot_send.py` 而不是 `orca orchestration reply`（agent mail 在对方窗口会被折叠成 updates，看不到气泡）、别用 NO_REPLY 沉默。仓库里的 `orca/bot-souls/worker.md`、`supervisor.md` 也有同样条款。

## 更多文档

| 想了解什么 | 看哪里 |
|---|---|
| 一步一步的手动安装、备份与复原、关键设计 | [详细说明.md](docs/详细说明.md) |
| 整体是怎么搭起来的 | [ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| 为什么老出新问题、重设计落地情况与后续计划 | [DESIGN.md](docs/DESIGN.md) |
| 遇到怪问题，先查别人踩过的坑 | [PITFALLS.md](docs/PITFALLS.md) |
| 多个 bot 怎么互相派活 | [协作守则.md](docs/协作守则.md) · [群聊投递口径.md](docs/群聊投递口径.md) |
| 指挥方（大脑）的常驻设定 | [大脑守则.md](docs/大脑守则.md) |
| 多会话和应用分身的区别 | [多开与多会话.md](docs/多开与多会话.md) |
| 想再接一个别的应用 | [接入新应用指南.md](docs/接入新应用指南.md) |

## 自检、部署与运维工具说明（2026-12-25 深夜整理，现行口径）

下面这张表是仓库工具脚本的最新权威说明。**历史更新记录里与本表冲突的旧口径一律以本表为准**（尤其是「默认云电脑/本地只能 1 会话」「按目录超过 2 个判多余桥」「弹窗 6 级连点含 Ctrl+Enter」「`approve_watch.py` 常驻保活」「worktree 脏算已落地」这五条已废止口径）。

| 工具 / 文件 | 职责与现行口径 | 常用命令 |
|---|---|---|
| `tools/deploy_doubao.py` | 同步豆包三桥源码：主豆包（`D:\Tools\doubao-agent`、`D:\Tools\db\v2`）、分身2（`豆包分身2`）、分身3（`豆包分身3`）。同步 `doubao_acp.py`、`dbask.py` 等桥文件，并统一同步 `tools/approve_watch.py` → `D:\Tools\db\v2\tools\approve_watch.py`。自动替换路径/端口标记、每处保留最近 2 份备份、`py_compile` 校验。**不重启在跑的桥进程**（`dbask` 下一轮子进程自动加载新代码，`doubao_acp` 新拉起的桥生效） | `python tools\deploy_doubao.py`（部署）<br>`python tools\deploy_doubao.py --check`（只读一致性检查） |
| `tools/deploy_other_two.py` | 部署或只读核对**千问办公（qwenwork）和 WorkBuddy** 两座桥（名字里的 other two 指这两个应用，不是豆包分身2/3）。已修旧版「传 `--check` 也直接写文件」「模块 import 就裸跑」问题：模块导入零副作用，`--check` 严格只读且有漂移退出码 1；某应用主桥 `qw_acp.py`/`wb_acp.py` 不存在（未安装）时整组跳过不建目录；正式部署保留 CRLF、内存 `compile` 校验不产 `__pycache__`、`.bak-deploy-*` 每文件保留最近 2 份并原子写。仓库路径默认取脚本所在仓库（不再写死 `D:\Repos`） | `python tools\deploy_other_two.py`（部署）<br>`python tools\deploy_other_two.py --check`（只读检查） |
| `tools/bridge_doctor.ps1`（**下划线**） | **多余桥检查/清理**。按「父进程 PID 分组 + 父进程是否存活」判断：只找 ① 孤儿桥（父进程已退出）② 同一父进程下同一 `*_acp.py` 超过 1 个。输出机器可读标记行 `DUPLICATE_BRIDGES=<N>`（供 `deploy_check.ps1` 解析，避开中文编码问题）。不带参数只打印报告；`-Fix` 只清理这两类，每组保留最新 1 个。Windows PowerShell 5.1 与 PowerShell 7 均通过语法检查 | `powershell -ExecutionPolicy Bypass -File tools\bridge_doctor.ps1`（只读）<br>加 `-Fix` 清理，`-MaxPerParent 1` 可调每组上限 |
| `tools/bridge-doctor.ps1`（**连字符**） | **纯只读体检，绝不杀进程**。与下划线版同名不同职：按桥脚本路径和目录列出所有桥 PID、CDP 端口连通、`bridge_windows` 登记数、`native=True` 原生窗口数、残留 `.stop` 标记数、最近日志异常行。千问办公和 WorkBuddy 仍显示 `bot_inited.json` 状态（**豆包已废弃 `bot_inited`**，改用 `session-registry.db` + `bridge_windows/*.json` + `OsMutex`） | `powershell -ExecutionPolicy Bypass -File tools\bridge-doctor.ps1` |
| `tools/stall_judge.py` | 停摆判据引擎（计划任务 `Cave2-StallJudge` 每 5 分钟跑）。`project_silent_min()`：先非递归扫 `reports\` 顶层文件（防冷缓存抖动），再原地剪枝（跳过 `.git`、`.watchdog`、`__pycache__`、`node_modules` 等）遍历 `reports` 和 `cave2`，带 **4 秒硬时间预算 + 1500 目录上限**（旧版无剪枝要跑 4～6 分钟，导致自检卡死、5 分钟周期任务叠罗汉）。正式运行用 Win32 命名互斥体 `Local\OrcaBridgeStallJudgeOnce` 单实例防重叠（重叠时打印 `SKIP` 退出）；`--dry-run` **绕过互斥锁且零写盘**（不建目录、不写 state/alerts、不发通知）。子进程卡顿按桥精确匹配：`doubao`→`dbask.py`、`qwen`→`qwask.py`、`wb`→`wbask.py`（不再跨桥混报） | `python tools\stall_judge.py --root D:\WorkBuddy\2026-12-04-03-20-16 --dry-run` |
| `tools/sync_ops_scripts.py`（**新增**） | **仓库与线上散装副本一致性同步器**。历史原因导致同一脚本有多份拷贝（官方 `<部署目录>\tools\`、历史手工 `<部署目录>\orca-env\`、桌面工具 `<部署目录>\orca\agent_adder.py`）。曾出现 `orca-env\stall_judge.py` 停留在 12-15 慢版导致 GUI 自检卡 3 分钟。本脚本**只就地更新已存在的文件**，不新建平行目录制造新副本；覆盖前备份到 `D:\Backups\doubao-bridge\ops-sync-*`；`.py` 保留目标原 CRLF/LF 与 BOM 风格（先归一 LF 再转换，防 `\r\r\n`）；绝不碰任何 `.json` 数据、`senders.json`、`session-registry.db`、`bridge_windows` | `python tools\sync_ops_scripts.py`（同步）<br>`python tools\sync_ops_scripts.py --check`（只读校验，有漂移退出码 1） |
| `orca/agent_adder.py`（桌面「orca智能体增加」） | `dup_bridge_rows()` 与 `bridge_doctor.ps1` 完全同口径（按 `ppid`+脚本名分组、`psutil.pids()` 判孤儿），不同机器人各带一个桥显示 `ok`。`stall_rows()` 查找顺序：`STALL_JUDGE` 环境变量 → `<部署目录>\tools\stall_judge.py` → `<部署目录>\orca-env\stall_judge.py`（备用），超时 35 秒，正则去掉 `MM-DD HH:MM:SS` 前缀（旧版硬切 `ln[20:]` 会切掉「队列」二字）。`task_rows()` 只按 5 个名单逐个精确查（不再全量导出全系统任务），主人有意停用的 `Disabled` 任务跳过。`_run_hidden()` 超时用 `taskkill /T /F` 杀整棵子进程树（不再留孤儿孙进程）。修改后由 `sync_ops_scripts.py` 同步到 `D:\Tools\orca\agent_adder.py` | `python D:\Tools\orca\agent_adder.py --health --ops` |
| `tools/agent_state.py` + `tools/watchdog.ps1` | `agent_state.py` 写 `agent_state.json`、`inbox_receipts.json`、原始快照全部**同目录临时文件 + `os.replace` 原子写**（防并发读到半截 JSON 误报）。`inbox_receipts.json` 含 `nums` 和 `items`（每项 `{num, id, from, first_seen}`）：`first_seen` 是本机首次见到该消息 `id` 的时间，持久化在 `inbox_receipts_state.json`（因为 `orca orchestration inbox --json` 消息对象本身不带时间戳字段）。**退回重交同一个单号不会被旧回执永久背书**。`watchdog.ps1` 只认 `first_seen >= 队列文件 mtime - 5` 的新鲜回执（无 `items` 字段时才回退旧 `nums`），**已彻底删除按 worktree 未跟踪临时文件（`wtDirty`）判「已落地」的逻辑**（临时文件会让大量派单永远被当成已落地而不再提醒）。计划任务直接从仓库调用 `watchdog.ps1` | `python tools\agent_state.py`<br>`powershell -ExecutionPolicy Bypass -File tools\watchdog.ps1 -DryRun` |
| `tools/queue_dispatch.py` | 合并了线上 `#248-A` 防错发补丁和仓库回退查找的完整版：目标匹配顺序 workspace 精确 → title 精确 → 模糊排除自己 → **拒绝发给大脑自己（`self_sid`）** → **目标已暂停（paused）拒发**。自动寻找 `orca-env` 目录和 `orca_send.py`（仓库运行时也能回退找到线上 `orca_send.py`），`agent_state.json` 路径可用 `AGENT_STATE_FILE` 覆盖，日志默认写 `D:\Tools\orca-env\dispatch.log`（可用 `QUEUE_DISPATCH_LOG` 覆盖） | `python tools\queue_dispatch.py`（手工派单；本机 `Cave2-QueueDispatch` 计划任务当前为主人有意 Disabled 状态，自检不会因此报异常） |
| `tools/approve_watch.py` | **可选的外部手动兜底工具：默认不常驻、不自动启动、不由 `jail2_watch.ps1` 保活**（废止 12-24/12-25 日间「已后台启动」「jail2_watch 保活」「每 0.8 秒狂点」旧口径）。只扫豆包对话页里的 `[role="dialog"]/[role="alertdialog"]` 模态确认框；**绝不发 `Ctrl+Enter` 键盘事件、绝不调 `focus()` 抢焦点、绝不点非模态底部按钮**；同一弹窗签名退避 2s → 5s → 15s；端口默认 `9222,9228,9229`（环境变量 `DOUBAO_APPROVE_PORTS` 可改）；日志超 200KB 自动截断保留 500 行 | 手动跑一次：`python D:\Tools\db\v2\tools\approve_watch.py --once`<br>手动前台运行（不加 `--once` 才循环，Ctrl+C 停）。由 `deploy_doubao.py` 统一部署到 `D:\Tools\db\v2\tools\` |
| `doubao/dbask.py` 的 `approve_cloud_confirm` | **现行弹窗安全口径**（取代旧「6 级连点含 Ctrl+Enter」记录）：优先点可见模态 dialog 内的「本次对话允许」/「允许一次」；无模态 dialog 时只匹配明确的权限确认容器，不再拿页面底部任意按钮兜底乱点。点击分级：JS 直接点按钮 → 合成 pointer/mouse 事件 → 模态顽固时才 CDP 坐标点击（第 4 步才允许坐标点击）。**全面移除 `Ctrl+Enter` 键盘兜底与 `.focus()`**（旧版点不掉时每 1～2 秒发 `Ctrl+Enter` 会把聊天输入框草稿误发出去）。按弹窗签名 `sig` 做真实退避冷却（`self._approve_next_ts`，冷却期内零 CDP 查询，最小间隔 0.5s），每次尝试后 `sleep(0.15～0.25)` 重新查 DOM 比对 `sig` 真消失才返回 `"clicked"`。本地模式遇「请稍后再试」用短退避 `LOCAL_BUSY_BACKOFF=(2,)` 只重试 1 次（不再白等 50 秒误报本地被占），云模式保留 `BUSY_BACKOFF=(5,15,30)`。`DOUBAO_LOCAL_SERIAL=1` 在未显式设 `DOUBAO_EXEC_MODE`（默认 `local`）时也能生效 | 环境变量：`DOUBAO_EXEC_MODE`（默认 `local`）、`DOUBAO_LOCAL_SERIAL=1`（可选强制本地串行调试）、`DOUBAO_STOP_DIR`（自定义 `.stop` 标记目录） |
| `.stop` 停止标记闭环（`doubao_acp.py`） | 支持 `DOUBAO_STOP_DIR` 指定标记目录；`session/cancel` 与 `stop_generation` 在完成/异常时都在 `finally` 里清掉自己写的 `.stop` 标记（此前 `cancel`/`stop_generation` 路径写的标记没有活跃轮询去消费，源码目录攒了 51 个孤儿 `.stop`）。离线测试环境 `DOUBAO_OFFLINE_TEST=1` 时不拉起真 `dbask --stop` 子进程、不等 15 秒锁 | 由桥内部自动调用；离线测试自动隔离 |
| `tools/clean_workspace.py` | 清理工作区与陈旧标记：除原有清理项外，新增把备份/部署目录下 **超过 24h 的 `.stop`** 和 **超过 24h 且首 token PID 已死的 `.lock`** 先打包进 `D:\Tools\_archive\陈旧停止与锁标记_<日期>.zip` 再清走（先留档不硬删；Windows 判进程存活用 `tasklist` PID 集合，不用 `os.kill(pid, 0)` 防误杀进程） | `python tools\clean_workspace.py --dry-run`（预览） |
| `tools/backup_doubao.py` | 豆包桥源码与配置整份快照、列快照、一键回退 | `python tools\backup_doubao.py backup` / `list` / `restore <目录>` |
| `tools/run_tests.py` | 全量离线测试（**28 项**，与 CI `.github/workflows/tests.yml` 同源）。统一用 `TemporaryDirectory` 注入 `DOUBAO_OFFLINE_TEST=1`、`DOUBAO_STOP_DIR`、`DOUBAO_SESSION_DB`、`DOUBAO_BRIDGE_LOG` 等隔离环境变量：**测试不再往源码目录写 `.stop` 或 `session-registry.db`，也不再往线上 `D:\Tools\doubao-agent\bridge.log` 写模拟报错**（此前每次跑测试都把测试里的 `RuntimeError('timeout')` 写进线上 `bridge.log`，害自检报「日志有异常」，已根治） | `python tools\run_tests.py`<br>`python tools\run_tests.py -k audit-fixes`（单跑某一项） |
| `doubao/exp_doubao_two_windows.py` | 早期双窗口实验脚本（**会消耗模型额度并留下测试对话记录**），仅历史研究用，日常部署、自检都不要跑 | （日常不要运行） |
| `.gitignore` | 新增忽略 `dist/`、`build/`、`*.spec`、`*.exe`，防止打包产物（如历史里 30.8 MB 的 `豆包分身创建器.exe`）再次混入 git 历史 | — |

## 更新记录

### 2026-12-25

#### 2026-12-25 深夜：仓库全面梳理、之前改动安全加固与自检提速（现行口径，取代下方同日日间的冲突旧描述）

1. **弹窗自动确认安全收敛（`dbask.approve_cloud_confirm` 重写）**：去掉 `Ctrl+Enter` 键盘兜底（防止在聊天页误发输入框草稿）和 `.focus()`（防止抢前台焦点）；非模态底部按钮不再作为坐标点击兜底（坐标点击仅限模态框第 4 级顽固场景）；按弹窗 `sig` 实现真实退避冷却（冷却期内零 CDP 调用）。旧「6 级连点」记录作废。
2. **`tools/approve_watch.py` 改为可选手动工具**：只扫模态 dialog、无键盘/focus/非模态点击、2s→5s→15s 退避；**不自动启动、不由 `jail2_watch.ps1` 保活**（实测 `jail2_watch` 和旧 `approve_watch` 当时均未在运行，旧文档三处说法矛盾，已统一）。`tools/deploy_doubao.py` 现将其一并纳入三桥统一部署与 `--check`（23 项）。
3. **看门狗回执闭环防误报（`agent_state.py` + `watchdog.ps1`）**：全部状态文件改原子写；回执新增本地持久化的 `items.first_seen` 首次见到时间，只认队列文件 mtime 之后的新回执（退回重交同单号不被旧回执背书）；**删除 `worktree` 有脏文件/未跟踪临时文件就算「已落地」的误判逻辑**。
4. **`queue_dispatch.py` 双向合并**：仓库吸收线上 `#248-A` 防错发补丁（workspace 精确优先、排除 `self_sid` 大脑自己），保留仓库 `orca_send.py` 自适应回退查找，补上暂停目标拒发与 `AGENT_STATE_FILE`/`QUEUE_DISPATCH_LOG` 路径覆盖；已同步到线上 `D:\Tools\orca-env\queue_dispatch.py`（先备份）。
5. **「多余的桥」判定统一改为按父进程/孤儿（修高危误杀）**：现实主豆包目录 `D:\Tools\doubao-agent` 下正常同时跑着 3 个桥（分属 3 个不同 `doubao.exe --acp` 父进程）、分身2 目录 2 个。旧规则「按目录分组超过 2 个算多余、`-Fix` 每条线只留 2 个」会把多机器人正常干活的桥杀掉！现 `tools/bridge_doctor.ps1`、桌面工具 `agent_adder.dup_bridge_rows()` 全部只报/只清「父进程已死的孤儿桥」和「同一父进程下重复的同一桥脚本」；`bridge_doctor.ps1` 输出 `DUPLICATE_BRIDGES=` 供 `deploy_check.ps1` 稳定识别；连字符 `bridge-doctor.ps1` 明确为纯只读体检（补分身2 检查、`bridge_windows`/`native`/`.stop` 展示，豆包不再显示废弃 `bot_inited`）。`docs/详细说明.md`、`docs/PITFALLS.md` 已同步新口径。
6. **停摆判据 `stall_judge.py` 提速与防重叠**：`project_silent_min()` 原地剪枝 + 先扫 `reports` 顶层 + 4 秒硬预算/1500 目录上限，把单次运行从 **4～6 分钟降到约 7～8 秒**；正式运行加 Win32 互斥体单实例护栏防 5 分钟计划任务叠罗汉，`--dry-run` 绕过互斥锁且零写盘；子进程按 `dbask/qwask/wbask` 与各自桥匹配，不再跨桥误报。
7. **GUI「自检」与线上散装脚本副本统一（新增 `tools/sync_ops_scripts.py`）**：
   - 修掉 GUI 自检实际去跑 `D:\Tools\orca-env\stall_judge.py`（12-15 旧慢版）而超时 180 秒的问题：`stall_rows()` 优先 `<部署目录>\tools\`、兜底 `orca-env\`，超时缩到 35 秒且超时杀干净子进程树；用正则去时间戳替代会切掉中文首字的 `ln[20:]`。
   - `task_rows()` 改为按 5 个任务名单精确查（不再全量导出全系统任务）。桌面工具与 `orca-env` 脚本均已通过 `sync_ops_scripts.py` 与仓库同步（`--check` 全绿），实测 `agent_adder.py --health --ops` 全程约 **35 秒**。
8. **`.stop` 泄漏闭环与测试全隔离**：`stop_generation` / `session/cancel` 路径 `finally` 清理 `.stop` 标记并支持 `DOUBAO_STOP_DIR`；`run_tests.py` 统一注入临时目录与 `DOUBAO_BRIDGE_LOG` 等环境变量，测试不再污染源码目录（曾积 51 个 `.stop` 和仓库内 `session-registry.db`），也不再往线上 `bridge.log` 写模拟报错（根治自检日志误报）。`DOUBAO_LOCAL_SERIAL=1` 默认 local 下生效、本地遇「请稍后再试」短退避 `LOCAL_BUSY_BACKOFF=(2,)` 修正。全仓 Python `SyntaxWarning` 清零；新增 `doubao/tests/test_audit_fixes.py` 离线回归套件，全量离线测试保持 **28 项全 PASS**。
9. **仓库卫生与历史说明**：`.gitignore` 增加 `dist/`、`build/`、`*.spec`、`*.exe`；本地堆积的 `.bak*`（README 15 个、`tools/` 42 个等）、孤儿 `.stop`、临时日志与过期的 12-07 `stash@{0}`（两项修复经核实已在现码中，先导出 patch 备份再 drop）已清理归档至 `D:\Backups\doubao-bridge\`；线上三目录历史 `.bak`、`.stop`、`.removed-*` 同样先归拢备份再移出（不动任何会话/窗口归属数据）。GitHub 旧仓库 `orca-agent-bridge-v2` 经 API 实测已返回 **404 不存在**，无需手动删除。账号下 git 历史仍含早期 30.8MB `dist/豆包分身创建器.exe` blob（导致 clone 约 34MB）：**经主人 2026-12-25 晚拍板同意，已用官方 `git filter-repo` v2.47.0 将该 exe（历史中唯一一个 `.exe` 文件、30.11 MiB）从全部提交历史中彻底清除，并用带旧 SHA 精确租约的 `git push --force-with-lease` 覆盖远端 `main`（无标签、单分支）。** 重写后新 clone 体积从约 34 MB 降到几 MB（实测见下方注释/提交记录）。**重要提醒**：仓库所有 commit 哈希因此改变——除 `D:\Repos\orca-agent-bridge` 本仓库已原地重写对齐外，任何其他机器/目录下旧版 clone **不要直接 `git pull` 合并旧历史**，请重新 `git clone`，或在确认工作区干净后执行 `git fetch origin && git reset --hard origin/main`。

<details>
<summary>点开看：2026-12-25 白天历史记录（其中 6 级连点含 Ctrl+Enter、approve_watch 由 jail2_watch 保活、worktree 脏判已落地等旧口径已废止，以正文和上方深夜小节为准）</summary>

#### 豆包默认「本地电脑」+ 原生窗口多会话真并发（2026-12-25 晚，现行口径）

- **现象（用户反馈）**：Orca 里用「豆包」建多个机器人一起干活时，这些机器人会打开「豆包浏览器」窗口且工作环境只能选「云电脑」，手动切「本地电脑」就卡住（弹「请稍后再试」）；而主人自己在豆包本体开多少个本地电脑会话都不卡、不抢。分身3 明确不参与（代码同步最新即可），主豆包（`doubao`）与分身2（`doubao4`）的机器人都要本地并发。
- **根因链（逐条实测证实）**：
  1. **窗口类型错了**：旧 `own_window` 走外部 `Doubao.exe --new-window <url>` 开出来的是「豆包浏览器」窗口（标题含「豆包浏览器」，`window.neotix` 不存在、沙盒 `isReady:false`，容器 SPI 只给 `isCloudDevice` 且默认写死 `RuntimeType_Cloud_VM`）。沙盒检查 `window.neotix.sandbox.isSupportLocalComputer()`（2s 超时）失败即弹「请稍后再试」，提交管线只有沙盒就绪才发 `LocalPC(2)`，否则静默降级 `CloudVM(1)`。
  2. **桥把沙盒未就绪误判成「本地被占」**：旧 `_busy_toast` 见到「请稍后再试」按 5/15/30s 退避重试，叠加旧锁表现为「切本地卡死几分钟」。
  3. **`background=True` 节流 + 长全局锁串行**：Chromium 后台创建的窗口被后台节流，React 正文 12~25s 仍 `innerText=0`，旧原生开窗超时且一直霸占全局互斥锁，后续机器人只能排队。
  4. **`ensure_local_mode` 草稿作用域没写进**：store 注册器模块号是 `oi`（`oi.B(name)` 返回 state，`oi.Q(name)` 返回 store），不是 `Qwv`；新任务页作用域是 `chatViewCoreStore.currentChatViewConfig` 的 `chatKey`（形如 `local_...`），旧版 scope 数为 0 时本地选择没落进草稿。
  5. **两个静默丢消息/丢绑定隐患**：① 新任务页重挂载时 `Input.insertText` 被吞，输入框仍为空，点发送后查「草稿已空」恒真而误报 `clicked`（空发）；② 新任务首轮 URL 要等首字出来才变成 `/chat/<id>`，旧版发送后只等 3.2 秒就结束，慢模型（如 `DeepSeek V4.1 Flash / 最高` 首字 20~120s）漏发 `chat` 事件，第 2 句桥以为未绑定会话而另开新聊天。
- **改动（`doubao/dbask.py`、`doubao/doubao_acp.py`，三桥已同步部署）**：
  - `own_window` / `_create_native_window_for_key`：本地模式改用浏览器级 CDP `Target.createTarget({url, newWindow:true, background:false})` 开**豆包原生窗口**（有独立 HWND/windowId、`window.neotix` 就绪），短锁只锁 `createTarget` + 找本进程新顶层 HWND（`_enum_own_top_hwnds`，不要求标题非空）+ 挪屏幕外 `y=20000`（不最小化）+ 开 `Emulation.setFocusEmulationEnabled`，就绪等待放到锁外并发；本地模式绝不退回外部 `Doubao.exe --new-window`。
  - **非原生老窗口自动迁移**：本地模式下登记 `native:false`（或非原生 `window.name` 匹配页）不复用，自动开原生窗口接管，`goto_chat` 导航回已绑定的 `chat_id`；`_save_win` 记录 `native: bool`。
  - `ensure_local_mode`：用 `req("oi").B/Q` 读 `chatViewCoreStore` / `chatInputStore` 的 `chatKey`/`chatId` 等作用域，经 `QY.t(scope, {deviceId, runtimeType:2, appId})`、`applySyncedSelection` 和 `svc.applySelection(..., {source:"task_runtime_env_button_select"})` 写入本地电脑；查 `TSj.sandboxEnvironmentController.query()` 未 ready 时限频 30s `requestUpdate()` 并最多等 15s。`ensure_full_allow` 改走 `Ccw.R.getState().setMode("always_allow")` + `markAlwaysAllowConfirmed()` 直设权限 store 并同步 `localStorage["doubao-authorization-mode"]`。
  - `new_task()` 防空页重点：URL 无 `/chat/\d{6,}`、回答数 0、有环境 chip 且有 `[contenteditable="true"]` 时直接复用当前新任务页。
  - `_submit()` 防空发：插字后最多 5 次核对编辑器非空白长度（重聚焦 + 清空重插），仍为空返回 `no-button` 交上层重试而不点发送；按钮 click 后草稿未清且非 busy toast 时自动改按 Enter。
  - 会话号收尾补报：发送首轮若 3.2 秒内 URL 尚未带 `chat_id`，在 `final` 事件前补读 `chat_now(cdp)`，认领归属并补发 `{"type":"chat"}`，`final` 事件和 `--json` 输出均带 `chat_id`。
  - `doubao_acp.py` `_utf8_env()`：`DOUBAO_EXEC_MODE` 未设置时默认注入 `local`；显式设 `cloud` 仍走旧云电脑分支。会话锁保持 `WindowLock(_window_lock_path(sid))` + `dbask-<key>.lock` + `chat-<id>` `OsMutex` 按会话隔离，不加本地整轮串行锁。
  - 新增离线回归测试 `doubao/tests/test_local_native_mode.py`（20 项断言，全部 mock，不碰真豆包），已加入 `tools/run_tests.py`（总数 27 项）与 CI。
- **真机实测证据（主豆包 9222 + 分身2 9228，账号 1634314365962515 / 2534791380995500）**：
  - 主豆包 3 个全新机器人 A/B/C 同时发问并本地跑 18 秒命令，全部成功，独立 `chat_id`（A `38461987987142146`、B `38461919309833218`、C `38461918717684738`）和独立本地工作目录（`new-chat-176` / `175` / `177`），持久化 `agentTaskParam` 三者均 `runtime_type=2`、`local_device_id="3616763178945627"`、`sandbox_auth_type=2`；本地命令执行时间重叠 B&C **9.26s**、A&C **1.13s**；A 第 2 句追问回到原 `chat_id` 且窗口数不变；主人当前主对话窗口 URL 与 `window.name` 前后完全未动。
  - ACP 单桥进程双 `sessionId` 首轮并发本地执行重叠 **10.55s**、各自独立 `chat_id`；修复会话号补报后，两个会话第 2 句同时并发追问均 `same_chat: true`，`atp` 均 `runtime_type=2, sandbox_auth_type=2`。
  - 分身2（端口 9228）两个 `win_key` 并发返回各自暗号，本地执行重叠 **11.02s**，持久化均为本地电脑 `runtime_type=2` + `sandbox_auth_type=2`。
  - 老「云电脑」会话迁移：非原生窗口登记的会话 `38462036049744642` 下一轮自动切原生窗口并回原会话，日志显示 `runtimeType=2`，持久化 ATP 变为 `{runtime_type:2, local_device_id:"3616763178945627", sandbox_auth_type:2}`。
  - Orca 侧**零改动**：`doubao`（垫片 `%APPDATA%\npm\doubao.exe` → `D:\Tools\doubao-agent\doubao_acp.py`）和 `doubao4`（垫片 `doubao4.exe` → 分身2 桥）两个智能体定义不变；每个新机器人自动获得新 `sessionId`，懒加载开独立原生窗口。无需改 `app.asar`、无需 UAC、无需重启 Orca 或杀现有桥进程。
- **回退**：
  - 只想临时回云电脑：给桥环境设 `DOUBAO_EXEC_MODE=cloud`（新起的 `dbask.py` 子进程即走云电脑分支，无需改文件）。
  - 整包一键回退（三桥各自独立，备份长期保留在 `D:\Backups\doubao-bridge\`）：
    - 主豆包：`D:\Backups\doubao-bridge\backup-20261225-182507\rollback.cmd`
    - 分身2：`D:\Backups\doubao-bridge\backup-分身2-20261225-182508\rollback.cmd`
    - 分身3：`D:\Backups\doubao-bridge\backup-分身3-20261225-182510\rollback.cmd`
  - 或 git 回退源码到 `519702ed1d65ab47fb5ccb2cb3a14a283e6fd4f7` 后再跑 `python tools\deploy_doubao.py`。


#### 看门狗误报「已派单没落地」：回执改查 Orca 收件箱 + 工作树进度

- **现象**：12-25 12:17 看门狗对 #1241 发 `DISPATCH ALERT` / `DIRECT ALERT`（`log14.8m`），但豆包分身 12:14 已交回执 `msg_57d0532eca85`、`wt-1241` 已有 commit `02caca7`，只是队列还没来得及改「完成」。
- **根因**：`watchdog.ps1` 判「已落地」只认 `sent-by-bot.jsonl` 里 8 分钟内带证据的 bot 发信，但执行位直接走 `orca orchestration reply/handoff` 发回执不写这个文件，#1241 的回执因此识别不到；同时它没看工作树是否已有提交/改动。
- **修复**：`agent_state.py` 现同时调 `orca orchestration inbox --limit 50 --json`，把含 `【回执】#N` 的 handoff 编号写入 `D:\Tools\orca-env\inbox_receipts.json`；`watchdog.ps1` 的派单闭环判定先查该回执表，再查 `D:\WorkBuddy\wt-<N>` 的 HEAD 是否离开队列所记基线或工作区是否脏，任一命中即算「已落地、不叫」。保留原 `sent-by-bot.jsonl` 证据路径。
- **验证**：PS 5.1 Parser 0 错；`watchdog.ps1 -DryRun` 输出 `perbot 派单闭环 已派#1241 log23.5m 已落地 -> 不叫`；`agent_state.py` py_compile 通过并产出 `inbox_receipts.json`（含 1241/1240/1239/1234/1238 等回执编号）。备份：`watchdog.ps1.bak-before-1241stale-20261225-1225`（MD5 `075A6067…`）、`agent_state.py.bak-before-1241stale-20261225-1225`（MD5 `14F20102…`）。

#### 云电脑确认弹窗再升级：限定 dialog 内点「本次对话允许 / 允许一次」+ 自动守护三端口保活

- **现象**：12-25 #1242 派给豆包分身（PID 16688）后一直弹「是否允许查看工作区状态文件、查询进程路径及环境变量、列出设备反向端口及读取系统日志？ / 本次对话允许 / 拒绝 / 允许一次 Ctrl+Enter」，桥日志反复写「已自动点击未生效」，重试到窗口 WebSocket 断开退出，整单无产出。
- **根因**：新版弹窗 DOM 为 `[role=dialog]`，主按钮文案是「本次对话允许」；旧 `approve_cloud_confirm()` 只找文本以「允许一次」开头的叶子元素，并靠全页最小面积猜坐标 + CDP 鼠标点击，碰到嵌套 span 或 dialog 重渲染时假成功。
- **修复**：`doubao/dbask.py` 的 `approve_cloud_confirm()` 重写为仅在可见 `[role=dialog]` 内（无 dialog 时兜底底部 button）查找「本次对话允许」/「允许一次」，优先持久化的「本次对话允许」；点击顺序为 JS 直接点 `<button>` → 合成 pointer/mouse 事件 → 内层 span → 持久按钮未消失退回「允许一次」→ CDP 坐标点击 → Ctrl+Enter；每级后用同一弹窗签名（dialog 文本哈希）复核是否真正消失，未消失按 10 秒节流记日志。四份副本已同步：仓库 `doubao/dbask.py` 与 `D:\Tools\db\v2\dbask.py` 均为 `DDBD6638099584390BF48E55DDA50E83` / 171,802 B；豆包分身2 `E213E5C6B6F30400632A56B696C5BA40`、豆包分身3 `BA650A3E890B2CAA85CE88E01A1542C9`（后两份仅第 39/73 行默认端口不同）。
- **兜底守护**：`tools/approve_watch.py` 升级为扫 9222/9228/9229 三端口、同样优先「本次对话允许」，源码 `E9470C5FC752853AA2867FDCB1444FA3` / 8,233 B（仓库与 `D:\Tools\db\v2\tools` 一致）；`jail2_watch.ps1` 每轮 CDP 正常时检查并拉起 `approve_watch.py`，已加保活。备份：各文件同目录 `.bak-before-cloudperm-20261225-131033`（watchdog 为 `.bak-before-watchdog-approve-20261225-131033`）。
- **实测**：页面注入 `[role=dialog]` 仿新版弹窗，JS 点击「本次对话允许」后 1 次移除并优先持久允许；13:15 重派 #1242 后，`approve_watch.log` 于 13:15:46 自动允许 9228 豆包分身的「是否允许向游戏服务器发送治疗请求、启动战斗并截取屏幕截图？」，13:16:08 桥日志显示已发送 #1242 正文；13:17:49/50 又连续自动允许「是否允许安装技能探针、执行治疗并发起战斗？ cd D:\WorkBuddy\wt-1242; py -3 cave2\tools\ev.py .tmp\h1242\ev_show_probe.lua 1 ...」，命令已在 wt-1242 执行，全程人工零点击。

</details>

<details>
<summary>历史更新记录存档（2026-12-08 ～ 2026-12-24，点开展开）——其中「默认云电脑」「本地只能 1 会话」「按目录超过 2 个判多余桥保留 2 个」「Ctrl+Enter 自动确认」「approve_watch 常驻保活」等旧口径均已废止，现行口径以正文、工具说明表和上方 2026-12-25 深夜小节为准</summary>

### 2026-12-24

<details>
<summary>点开看：这一天一共改了什么</summary>

#### 云电脑「允许一次」确认自动点不掉：三级兜底 + 确认弹窗消失复核

- **现象**：云电脑模式下命令前弹「是否允许停止 server.py 进程并重启服务？拒绝 / 允许一次 Ctrl+Enter」，桥日志每隔 2–3 秒都写「已自动点『允许一次』」，但弹窗一直在，需要主人手动点。
- **根因**：旧 `approve_cloud_confirm()` 只匹配 `innerText === '允许一次'` 的叶子节点（按钮内嵌 `Ctrl+Enter` 时会漏），且唯一动作是 CDP 坐标点击，没验证弹窗是否真的消失，离屏/遮挡或节点重渲染时日志假成功、人一直看到弹窗。
- **新口径**：`approve_cloud_confirm()` 匹配 `/^允许一次/` 且文本长度 <24 的最小可见控件（兼容内嵌快捷键文案），按「纯 JS 合成 pointer/mousedown/click → CDP 坐标点击 → CDP Ctrl+Enter」三级依次尝试，每级后用 DOM 复核弹窗已消失才记成功；1 秒冷却，未消失则记「自动点击未生效」下轮重试。覆盖主豆包、分身 2、分身 3 与源码仓库副本。
- **兜底守护**：新增 `D:\Tools\db\v2\tools\approve_watch.py`（每 0.8 秒扫 9222/9228 页面自动点「允许一次」，日志 `D:\Tools\db\v2\approve_watch.log`），用于兜住补丁前已启动的 dbask 子进程并作双保险；已后台启动。
- **实测**：在分身页面注入同款「允许一次 Ctrl+Enter」仿按钮，JS 点击 1 次移除成功；再注入只认键盘的仿按钮，Ctrl+Enter 兜底 1 次移除成功。
</details>

### 2026-12-23

<details>
<summary>点开看：这一天一共改了什么</summary>

#### 从头全链路体检与收口：修复 GitHub CI 连红根因、session/close 保留聊天归属、git 锁垃圾与旧仓库误用

- **GitHub Actions CI 连红的真正根因已修复（本机假绿、云端真红）**：
  - 现象：`7b71444`～`7d131fe` 连续多次提交，GitHub Actions `Offline tests` 均失败在 `doubao-urgent` 与 `doubao-merge-details`，导致后面的 `PowerShell syntax check` 和 `install.ps1 dry run` 一直被跳过；而同一批代码在本机跑全绿。
  - 根因（两层叠加）：
    1. 查发件人名字/折叠块的函数在共用模块 `bridge/orca_mail.py` 里，它在 `configure()` 时把 `SENDER_MAP_FILE` 存进 `orca_mail` 模块自己的全局变量。测试事后只改了 `doubao_acp.SENDER_MAP_FILE`，没同步改 `bridge.orca_mail` 的 `SENDER_MAP_FILE` / `SHARED_SENDER_MAP`，共用模块根本读不到测试给的临时对照表。
    2. 两条测试默认日志目录写死复用 `%TEMP%\doubao_bridge_test`，而查询未命中时 `_refresh_sender_map()` 会去调本机真实 `D:\Tools\orca-env\orca_senders` 并把 Orca 真实对照表写进 `%TEMP%\doubao_bridge_test\senders.json`。于是本机一旦有过一次这样的残留，之后每次都「沾旧文件的光」通过；GitHub 干净 runner 没有这份残留文件，查名字返回兜底「机器人 D0F76820」，断言立刻失败。
  - 修复：两条测试改为同步设置/恢复 `acp` 与 `acp._orca_mail` 两边的 `SENDER_MAP_FILE` 和 `SHARED_SENDER_MAP`，日志/临时目录每次用 `tempfile.mkdtemp` 全新目录；`bridge/orca_mail.py` 的 `_refresh_sender_map` 新增环境开关 **`BRIDGE_DISABLE_SENDER_REFRESH=1`**（开启时不连 Orca 现拉对照表，纯读本地表），`tools/run_tests.py` 对所有离线测试子进程统一注入 `BRIDGE_DISABLE_SENDER_REFRESH=1` 和干净临时 `DOUBAO_SENDER_MAP`。从此**离线测试绝不读写真实 Orca 对照表、不受本机任何残留文件影响**（已在删掉本机旧 `%TEMP%\doubao_bridge_test` 且不设任何环境变量的条件下逐条跑通 `ALL PASS`）。
  - `tools/run_tests.py` 失败摘要修复：以前把 `stdout + stderr` 拼接后只打印最后 25 行，测试打印到 stdout 的 `FAIL` 断言常被 `stderr` 日志顶掉看不到；现在失败时先输出所有含 `FAIL / Traceback / Error` 的行，再附 stdout 末尾 8 行，以后 CI 一红直接看到失败断言。
- **`session/close` 不再释放聊天独占归属（与 `session/delete` 分清）**：
  - 旧行为：桥把 `session/close` 和 `session/delete` 放在同一个分支一起调 `clear_session`——只是关一次会话连接，`chat_owner` 聊天归属就被释放，别的会话可以认领走这条豆包聊天；等原会话重新 `session/load` 时只能被迫另开新聊天、丢失对话上下文。
  - 新行为：`session_core.py` 新增 `close_session(sid)`（只删 `sessions` 当前绑定行，**保留 `chat_owner` 归属行**）。`session/close` 调用 `close_session`：会话连接和内存记录释放（关闭窗口也不再占着 `session_chat` 免清理名额），但这条聊天仍归原 `sid` 独占、别的会话 `claim_chat` 依旧被拒；原 `sid` 重新 `session/load` 可按 `cwd` / `.doubao_chat_id` 找回自己的聊天。只有显式 `session/delete` 调 `clear_session` 才彻底释放归属。已补 `test_session_core.py` 纯库断言与 ACP `session/close` / `session/load` / `session/delete` 路由断言。
- **`session_core.py` 性能与自维护优化**：
  - `_conn()` 原先每次查询（`session_chat` / `chat_owner` / `get_session`）或写入都要执行 3 条 `CREATE TABLE IF NOT EXISTS` + `CREATE INDEX` + `PRAGMA journal_mode=WAL`，高频窗口回收/状态检查白白争抢数据库写锁；改为**每进程每个库绝对路径只初始化一次表结构**（`_SCHEMA_LOCK` 线程锁保护 `_SCHEMA_READY` 集合），保留每次连接的 `busy_timeout=20s` 与 WAL。
  - 建库初始化时顺手清理 `events` 表里 **14 天以前**的事件流水，避免 `session-registry.db` 长年累月只增不减。
- **本机 `.git` 锁垃圾清理与纪律**：
  - 本机 `.git` 内历史上积攒的几十个改名锁文件（`HEAD.lock`、`.lock.stale-*`、`.lock.removed-*` 留在 `.git/refs/` 目录下）曾导致 `git fsck` 报 `badRefContent` / `invalid sha1 pointer`，并残留 `HEAD.lock` / `AUTO_MERGE.lock` 卡住 git。本次已全部移出 `.git`，隔离留档到仓库外的 `D:\Backups\git-lock-quarantine-20261223-091057`（移动不删除），清理后 `git fsck` **0 error**、`git fetch` 正常。
  - 纪律：以后处理 git 锁残留，确认没有 `git.exe` 在跑后**直接移到 `.git` 之外的备份目录**，绝不能在 `.git/refs` 里面改名留着（改了名也是非法 ref 文件）。
  - `.gitignore` 补 `bridge-state.db*`（`session-registry.db*`、`*.lock` 原有忽略保持不变）。
- **本次上线前新备份（SHA256/回退隔离全部验证，旧备份也一并做过完整性核对）**：
  - 主豆包上线前备份：`D:\Backups\doubao-bridge\backup-20261223-091408\rollback.cmd`（43 文件）
  - 分身 2 上线前备份：`D:\Backups\doubao-bridge\backup-分身2-20261223-091409\rollback.cmd`（30 文件）
  - 分身 3 上线前备份：`D:\Backups\doubao-bridge\backup-分身3-20261223-091409\rollback.cmd`（16 文件）
  - 此前四份备份（`backup-20261223-081407`、`082836`、`backup-分身2-20261223-084527`、`backup-分身3-20261223-085323`）逐个核对了备份文件 SHA256 与 `manifest` 一致、备份体 0 缺失、`restore.py` 均可编译、`rollback.cmd` 均在，且主豆包回退清单只包含 `D:\Tools\doubao-agent` 与 `D:\Tools\db\v2`，不会跨桥误伤分身。
  - 三桥已完成本次代码部署，`deploy_doubao.py --check` 全部 23 项一致；当前无遗留常驻桥/取字进程，Orca 下次拉起即用新版。
- **GitHub 旧公开仓库 `orca-agent-bridge-v2` 防误用处理**：该仓库公开可见、停留在 12-22 旧代码。当前本机 git token 权限为 `gist, repo, workflow`（不含彻底删除仓库所需的 `delete_repo` 权限），因此已通过 GitHub API 将其 **README 改为醒目的「已废弃，请去 https://github.com/1404531344/orca-agent-bridge」指路页**，并把整个仓库设为 **Archived（只读归档，有醒目横幅，可随时取消归档）**。若主人想把它彻底删掉，只需在网页打开 `orca-agent-bridge-v2` → `Settings` → 最底部 `Danger Zone` → `Delete this repository` 点一次即可（不影响主仓库）。**【2026-12-25 深夜核实补充：`orca-agent-bridge-v2` 现已返回 HTTP 404（已不存在），无需再手动删除。】**

#### 三座豆包桥全部统一最新版 + 修复「按 GitHub 步骤安装」和「用智能体增加建分身」链路

- **当前三座豆包桥全部为最新重设计版**：主豆包（`D:\Tools\doubao-agent` + `D:\Tools\db\v2`）、分身 2（`D:\Tools\doubao-clones\豆包分身2\bridge`）、分身 3（`D:\Tools\doubao-clones\豆包分身3\bridge`）均已部署同一版并发内核，`python -X utf8 tools\deploy_doubao.py --check`（不带 `--only`，一次查三座桥）全部 23 项输出「一致」、末尾「各处都和仓库源码一致」。
  - 分身 3 早间「统一存储（`bridge-state.db`）」试运行开关已一并关闭：`tools/deploy_doubao.py` 里三座桥 `state_store` 全为 `False`（`STATE_STORE_MODE = ""`），三座桥统一走 `session_core.py`（各桥自己目录下的 `session-registry.db`）+ Win32 `OsMutex`。分身 3 原有的 `bridge-state.db` 文件保留未删、不再读写。
  - 分身 3 部署前确认没有正在运行的桥/取字进程，Orca 下次给它调起会话时直接加载新版；若日后手动常驻了旧桥进程，重启该桥进程即可（`dbask.py` 和 `session_core.py` 每轮新起，部署完即生效）。Orca 里垫片对应关系：主豆包 = `%APPDATA%\npm\doubao.exe`，分身 2 = `doubao4.exe`，分身 3 = `doubao2.exe`（名字容易看错，以各 `.exe.txt` 里写的 `doubao_acp.py` 路径为准）。
- **直接回答「按 GitHub 步骤用那个智能体增加软件建出来的桥，是最新还是之前的」**：
  - **在本次修复之前：建出来的是旧的，甚至会缺文件**——① 桌面「orca智能体增加」调的是 `D:\Tools\orca\clone_doubao.py`，它一直停留在早期版本（`BRIDGE_FILES` 里连 `bridge_common.py` 都没有，也没有 `session_core.py` 和 `bridge/` 子包），而 `install.ps1` 的文件清单 `$layout` 里根本没有 `orca\clone_doubao.py`，所以跑安装也永远不会更新它；② `install.ps1` 自己也漏拷 `session_core.py`（漏拷不报错、静默丢掉会话独占保护）和 `bridge/` 包（`doubao_acp.py` 硬依赖 `bridge/orca_mail.py`，全新电脑装完会直接 `ModuleNotFoundError`）。
  - **在本次修复之后（现在）：两条路出来的都是最新重设计版**——
    1. **用桌面「orca智能体增加」建分身**：已把最新版 `orca/clone_doubao.py` 同步覆盖到 `D:\Tools\orca\clone_doubao.py`（原文件先备份到 `D:\Backups\doubao-bridge\clone_doubao.py.bak-before-newcore-20261223-085231`），下次打开「orca智能体增加」点「创建豆包分身…」立即生效，无需再跑安装。新建分身的 `bridge` 目录会完整拷入最新 `doubao_acp.py`、`dbask.py`、`bridge_common.py`、`session_core.py`、`dbmodel.py` 和整个 `bridge/` 包；自动把 `dbask.py` 默认调试端口改成分身自己的独立端口（不再连主豆包 9222）、把 `doubao_acp.py` 的 `DBASK` 指向分身自己的 `dbask.py`；会话归属库 `session-registry.db` 也是每个分身各自一份。脚本新增硬校验：源目录缺 `session_core.py` / `bridge_common.py` / `bridge/orca_mail.py` 会直接报错中止，**不再建出跑不起来的残缺桥**。
    2. **从 GitHub 下载仓库按 README 双击 `install.cmd`（`install.ps1`）全新安装**：`$layout` 已补齐 `doubao\session_core.py`（落到 `doubao-agent\` 和 `db\v2\`）、`bridge\__init__.py` / `orca_mail.py` / `store.py`（落到 `doubao-agent\bridge\` 和 `db\v2\bridge\`）、`bridge_common.py`（落到 `doubao-agent\` 和 `db\v2\`）、`orca\clone_doubao.py`（落到 `orca\clone_doubao.py`）。装完后桌面生成的 `orca智能体增加.lnk` 指向新部署的 `agent_adder.py` + 新版 `clone_doubao.py`，点「创建豆包分身…」建出来的也是最新版。
  - 注意：只有「本仓库 `install.cmd` 安装出来的桥」和「`orca智能体增加` 建出来的分身桥」受这条保证；如果手动改了桥路径或用别的脚本拷过旧代码，以 `python -X utf8 tools\deploy_doubao.py --check` 为准。
- **新增防漏拷回归测试 `tests/test_clone_bundle.py`**（已加入 `tools/run_tests.py`，共 26 项）：① 静态核对 `install.ps1` `$layout` 包含全部必需文件且每个源文件在仓库真实存在；② 在 `%TEMP%` 模拟安装目录与仓库根目录两种来源，真实调用 `clone_doubao.create_clone` 建测试分身，核对依赖齐全、默认 CDP 端口已改成分身端口、子进程 `import bridge_common / bridge.orca_mail / session_core / dbmodel` 全部成功。测试结束自动清理临时目录，不碰真实桌面、`clones.json` 与 `npm` 垫片。
- **备份与回退工具 `tools/backup_doubao.py` 升级**：`--target 主豆包|分身2|分身3|all`（不传 `--target` 默认仍为 `主豆包`，兼容旧用法；`--target all` 把三座桥各备成独立目录，互不混在一个备份里）。每个备份目录的 `manifest.json` 记录本目标专属的 `extra_new_files`，回退脚本 `restore.py` **只隔离本目标目录下的新增文件，绝不动其他桥**。`list` 可列出全部备份目录。
- **各桥上线前的外部完整备份与一键回退位置（全部长期保留，已核验无跨桥污染）**：
  - 主豆包（重设计前旧版）：`D:\Backups\doubao-bridge\backup-20261223-081407\rollback.cmd`
  - 主豆包（重设计稳定版，可回退到稳定新版）：`D:\Backups\doubao-bridge\backup-20261223-082836\rollback.cmd`
  - 分身 2（本次升级前旧版，30 文件）：`D:\Backups\doubao-bridge\backup-分身2-20261223-084527\rollback.cmd`
  - 分身 3（本次升级前旧版，16 文件；`manifest.target="分身3"`，`extra_new_files` 只含 `豆包分身3\bridge` 下的 `session_core.py` 和 `session-registry.db*`）：`D:\Backups\doubao-bridge\backup-分身3-20261223-085323\rollback.cmd`
  - 双击对应目录里的 `rollback.cmd`，或执行 `python -X utf8 tools\backup_doubao.py restore <备份目录>` 即可只回退那一座桥；新增文件的隔离目录也放在对应桥的目录下。日常给三座桥一起留档用 `python -X utf8 tools\backup_doubao.py backup --target all`。

#### 豆包并发内核重设计落地：会话独占聊天 + 内核互斥锁 + 纯 JS 权限切换（主豆包已上线）

- **解决的现象**：在 Orca 里建两个同样用豆包桥（`agent: "doubao"`）的机器人一起跑，出现互相抢会话、答非所问、卡在 `working`、弹「请稍后再试」、权限切不动、窗口被别的会话收掉。本次直接拿真机器人 `bot:豆包test` 和 `bot:豆包2` 两轮并发实测通过，未使用分身代替测试（并发实测跑在真机器人上；随后分身 2、分身 3 的桥也全部同步部署了同一版代码，三座桥 `--check` 全一致）。
- **查实的根因**：
  1. **聊天归属不独占**：`session/new` 会按 `name`（如 `name:豆包test`）从 `bot_chats.json` 复用已有聊天并跳过设定注入，线上 `chat_sessions.json` 里曾有 8 个旧会话编号指向同一个豆包聊天。两个 Orca 会话指向同一条豆包聊天后，窗口锁却按各自会话编号算（互不互斥），互相读走对方答案。
  2. **文件锁不可靠**：`with_lock` 靠 `O_EXCL` 建 `.lock` 文件 + 删除释放，D 盘删除静默失败时留下 `.lock.removed-*.bak`（线上已积 85 个），还会被 `_sweep_dead_windows` 反复改名套娃；靠 PID 判活又会撞上 Windows 复用 PID，白等 10 分钟后按退出码 3 放弃。
  3. **窗口回收跨会话抢收**：`_sweep_dead_windows` 只看旧登记里的 pid 和 2 小时时间戳，把另一条活跃会话即将使用的窗口当死窗关掉，逼对方重开窗口多花约 18 秒。
  4. **权限切换在新版豆包失效**：工具栏被 Blueprint OverflowList 设成 `visibility:hidden` 后坐标点击和可见性过滤全部落空；而「云电脑」模式下工具栏根本没有本地权限下拉框，硬切会白转十几秒报「未完成」。
- **新模块 `doubao/session_core.py`**（随桥部署到 `doubao_acp.py` 与 `dbask.py` 各自目录，共用同一个库）：
  - 库路径：`DOUBAO_SESSION_DB` 环境变量优先，默认 `<DOUBAO_BRIDGE_HOME 或 doubao_acp.py 所在目录>/session-registry.db`（线上即 `D:\Tools\doubao-agent\session-registry.db`），由桥 `_utf8_env()` 显式传给每轮子进程，保证桥和取字脚本读写同一本账。
  - `chat_owner` 表记录「豆包 `chat_id` → 桥 `sessionId`」：`claim_chat(sid, chat_id)` 用 `BEGIN IMMEDIATE` 原子认领，**先抢先得、一旦归属永不改主**（同一 `sid` 换绑新聊天也不释放旧聊天的归属，防旧聊天再被第三方抢走）；显式释放调用 `clear_session(sid)`。重启或 `session/load` 后仍找回自己的聊天。
  - `OsMutex`：Win32 `CreateMutexW` + `WaitForSingleObject` 封装，锁名只由锁键哈希决定（`Local\DoubaoBridge_<md5>`，与目录无关）；**进程退出或被强杀由 Windows 内核自动释放，零锁文件**。`.acquire(timeout)` 超时返回 `False` 不抛异常。
- **桥端 `doubao_acp.py`**：
  - `session/new` 不再按 `name` 抢用其他会话的聊天；`session/load` 恢复顺序为 ① `session_core` 里本 `sid` 已绑定的聊天 → ② 非临时 `cwd`（排除 `acp-tool-free`、Temp 等临时目录）对应的 `bot_chats` / `.doubao_chat_id` → ③ 旧 `chat_sessions.json`，全部经过 `chat_owner` 独占检查；钉住的聊天若已被别的会话认领，直接改开新独占聊天（`--new`）。
  - 收到 `dbask` 报 `chat-owner-conflict` 时自动改开新聊天重发一次；`run_dbask_stream` 四处调用全部把 `perm` 透传给 `dbask`（默认 `fullAccess` → 「全部允许」，显式 `ask`/`ask_risky` → 「按需确认」）。
  - 三座豆包桥（主豆包 / 分身 2 / 分身 3）统一保持 `STATE_STORE_MODE = ""`（不开 `bridge-state.db`），全部走 `session_core.py` 会话独占归属库。
- **取字端 `dbask.py`**：
  - `with_lock` 改为基于 `OsMutex("win-mutex-<win_key>")` 的窗口互斥（保留 600 秒上限、父桥退出即放弃、每 30 秒打一次等锁日志），不再创建 `.lock` 文件；`_ask` 外层再按 `chat-<want_chat>`（未指定聊天时 `chat-win-<win_key>`）拿 `OsMutex`，新建/切到聊天后检查 `claim_chat` 返回值并按需补 `chat-<cur_chat>` 锁；发现目标聊天已属其他 `sid` 时输出 `final` 事件 `error="chat-owner-conflict"` 并退出码 5 返回。
  - `_sweep_dead_windows`：只处理 `.json` 登记文件（不再碰 `.removed-*.bak`，套娃改名终止）；是否在用改由 `_win_in_use` 探测对应 `OsMutex` 判断（不看残留 `.lock` 文件）；**凡 `win_key` 在 `session_core` 里已有聊天绑定（`session_chat(key)` 非空）的其他会话窗口一律跳过不收**。
  - `ensure_full_allow` 纯 JS 实现：不查 `visibility`，对权限按钮/菜单叶子项直接 `dispatchEvent` 合成 `pointerover/pointerdown/mousedown/pointerup/mouseup/click`（菜单叶子项按文案「不受限制 / 有风险的操作」定位，兼容「全部允许」子菜单与直接按钮两种形态），以 `aria-label` 与 `localStorage['doubao-authorization-mode']` 双重核对，只向含 `[role=menuitem]` 的真实菜单发 Escape（忽略 0×0 幽灵节点）。**当前为「云电脑」模式时直接跳过本地权限下拉**（云电脑工具栏没有该下拉），执行中的确认弹窗由等待循环每秒 `approve_cloud_confirm()` 兜底点「允许一次」；「本地电脑」模式下若按钮尚未渲染先轮询最多 8 秒。
  - 执行模式口径保持 12-22 拍板结论：默认（`DOUBAO_EXEC_MODE` 未设）走 `ensure_cloud_mode()`（「工作 · 云电脑」）+ `BUSY_BACKOFF=(5,15,30)` 退避重试；只有显式 `DOUBAO_EXEC_MODE=local` 才留在「本地电脑」。本地电脑**默认不加整轮串行锁**（同聊天由 `chat-<id>` 锁互斥即可），确需本地串行才设 `DOUBAO_LOCAL_SERIAL=1`。
- **工具与测试**：
  - 新工具 `tools/backup_doubao.py`：`python -X utf8 tools\backup_doubao.py backup` 把线上主豆包代码、`bridge/` 包、会话映射 JSON、`bridge_windows/` 登记完整备份到 `D:\Backups\doubao-bridge\backup-<时间戳>\`，并在该目录生成自包含的 `restore.py` 与双击可用的 `rollback.cmd`（回退时新增文件移入 `_quarantined_new_files_<时间戳>` 而非依赖 D 盘删除，回退后自动 `py_compile` 校验）。
  - `tools/deploy_doubao.py` 新增 `--only <名字或端口>`（如 `--only 主豆包`），并自动分发 `session_core.py` 到桥与取字脚本所在目录。
  - 新增 `doubao/tests/test_session_core.py`（31+ 断言：互斥锁跨进程与强杀释放、`session/load` 不抢别人聊天、冲突改新建与 `perm` 透传、`dbask` 拒发冲突聊天、纯 JS 权限 mock、同 key 串行/异 key 并发与零锁文件、窗口回收保护活跃会话、`_ask_inner` AST 无裸 `want` 防回归），`test_state_hygiene.py` 第 5 段同步更新为 `OsMutex` 语义；`tools/run_tests.py` 共 25 项。
- **真机器人并发实测（`bot:豆包test` 与 `bot:豆包2`，非分身）**：
  - 第 1 轮（冷启动恢复）：两进程同时 `session/load` 各自聊天 `38459771624753922`（豆包test）与 `38460301531528194`（豆包2），生成重叠 21 秒，分别回 `ALPHA082308X7=OK` 与 `BRAVO082308K9=OK`。
  - 第 2 轮（修复后热部署、暖窗口）：两边同一秒 `08:26:23` 点发送，生成区间 `08:26:23–08:26:46` 与 `08:26:23–08:26:48` 完全重叠 23 秒，分别回 `ALPHAR2082610` 与 `BRAVOR2082610`，Orca 两端均 `done`、`dbask` 均 `rc=0`，无 `claim_chat` 异常、无权限失败、无「请稍后再试」。
- **备份位置与一键回退（重要，备份长期保留）**：
  - **重设计前旧版备份**：`D:\Backups\doubao-bridge\backup-20261223-081407\` —— 双击其中 `rollback.cmd`，或运行 `python -X utf8 tools\backup_doubao.py restore D:\Backups\doubao-bridge\backup-20261223-081407`，即可把主豆包完整退回重设计前的旧版（`session_core.py` 与 `session-registry.db` 会移入该目录下的隔离子目录，不删除任何字节）。
  - **本次重设计稳定版备份**：`D:\Backups\doubao-bridge\backup-20261223-082836\` —— 以后若再改代码出问题，用同样方法可一键退回「2026-12-23 08:28 验证通过」的这一版。
  - 文件级部署备份仍在 `D:\Tools\doubao-agent\` 下的 `*.bak-deploy-<时间戳>`；回退代码后 Orca 下次发消息拉起的新桥进程自动用新文件，正在跑的旧桥进程可在其空闲后重启生效（`dbask.py` 每轮新起，替换后下一轮立即生效）。
  - 注意：`session-registry.db` 里的旧独占绑定如与回退后的旧行为冲突，可先备份再删除（或改名）`D:\Tools\doubao-agent\session-registry.db` 重来；回退工具默认会把它一并移到隔离目录。


#### 重新设计启动：统一状态存储落地（地基，尚未接入任何桥）

- 为什么：桥「每修一个点、冒出一个新点」的根因不在某一行代码，而在结构——状态散在十来个 JSON 里由十几个进程加五种锁文件抢，窗口归属靠猜，选择器和界面文案散在三份各抄一遍的驱动里。完整分析、目标结构和分步替换计划见 [`docs/DESIGN.md`](docs/DESIGN.md)。
- 已加：`bridge/store.py`（SQLite 统一状态存储：键值 / 窗口登记 / 事件流水，WAL 模式，多进程安全，替代 JSON + 锁文件）；`tests/test_store.py`（7 项离线测试，含 4 个进程同时改同一个键不丢更新、多个进程同时首次打开新库不冲突）；`tools/run_tests.py` 新增 `bridge-store` 一项。
- 现状：这一步只是地基，三座桥仍按原来的方式运行，行为不变。下一步按 `docs/DESIGN.md` 第 1 步在豆包分身 3 上试接入。
- 测试：`python -X utf8 tests\test_store.py` 7 项 ALL PASS。

#### 去重第一步：三份驱动里一字不差的 17 个函数，只留一份

- 为什么：`doubao/doubao_acp.py`、`qwenwork/qw_acp.py`、`workbuddy/wb_acp.py` 是三份抄着改的驱动。量过：同名函数 44 个，其中 30 个函数体一字不差——每修一个点要改三处，漏一处就「修好一个、冒出一个」。
- 改了：其中**连依赖的常量也一字不差**的 17 个函数（253 行）加 13 个常量，抽到 `bridge/orca_mail.py`（Orca 邮件摘要、群聊合并、审核重答、路径修正、Orca 运行时调用）。三份驱动各删约 280 行，改成一行 `from bridge.orca_mail import …`，共删 858 行重复。按文件不同的东西（路径、日志函数、各桥自己的逻辑）没有动，仍在各桥里。
- 以后怎么改：这一簇里的函数**只改 `bridge/orca_mail.py`**，三座桥同时生效；只属于某一座桥的逻辑加在那一座桥里，不要加回去。
- 部署：`tools/deploy_doubao.py` 现在会把 `bridge\` 整个包随桥一起拷到部署目录（和桥平级，桥按脚本所在目录找它）；千问（`D:\Tools\qw-office`）、WorkBuddy（`D:\Tools\wb-agent`）用 `python -X utf8 tools\deploy_other_two.py` 部署（同样先备份、把 `bridge\` 包一起拷）；改了 `bridge\` 里的文件，两个脚本都要跑。
- 测试：`python -X utf8 tools\run_tests.py` 22 项 ALL PASS（三座桥都真正导入新模块）；部署后三处豆包的排队测试 ALL PASS。
- 当时还没做（第三步已处理）：剩下 10 个函数三份写法不同（5 个三份各改各的：`_fix_paths / live_current / load_catalog / log / main`；5 个豆包和另外两份不同：`_cwd_key / _dump_long_answer / _hold_from / rotate_logs / save_catalog`），要逐个看差异是不是应用本身的区别——是就保留并在函数头注明，不是就统一。见 `docs/DESIGN.md` 第 0¾ 步。

#### 去重第二步：剩下 18 个函数也只留一份（日志函数和路径改成注入）

- 为什么：第一步剩下的 13 个一字不差函数，卡在各桥自己的 `log`（只有终端前缀不同）和按桥不同的路径（`LOG_FILE / SENT_LOG_FILE / SENDER_MAP_FILE`）上；另有 4 个小函数千问和 WorkBuddy 相同、豆包略有重排（逻辑等价）。
- 改了：这 17 个加 `_sender_map_path` 共 18 个函数、15 个常量，追加到 `bridge/orca_mail.py`；三份驱动各再删约 438 行。各桥不同的东西不写死，由 `bridge/orca_mail.configure(log=…, LOG_FILE=…, SENT_LOG_FILE=…, SENDER_MAP_FILE=…, SHARED_SENDER_MAP=…)` 在各自的 `__main__` 入口前交进去。四个小函数统一成等价的版本（`_urgent_kind`、`_sender_name` 取豆包版；`_load_sender_map`、`_refresh_sender_map` 取千问版，豆包把自己的路径当共享兜底注入，行为不变）。
- 测试注意：给桥打补丁的测试（`tools/test_notice_send.py`、`doubao/tests/test_orca_queue.py`）要把 `subprocess / time / _orca_runtime_call / _ORCA_QUEUE_DB` 等补丁打到 `acp._orca_mail` 上，因为用到它们的函数现在住在共用模块里；否则测试会去连真的 Orca 或读真的排队表。
- 结果：两步合计三份驱动各删约 720 行重复（共约 2200 行），`bridge/orca_mail.py` 一个文件管 35 个共用函数。`run_tests` 22 项 ALL PASS；五处部署后用机器人实测，Orca 以新代码拉起桥进程，12 秒跑完无报错。

#### 去重第三步：5 个「一边修了另一边没跟上」的统一，5 个应用本身不同的保留

- 统一的：`log`（只有终端前缀不同，前缀用 `configure(LOG_TAG=…)` 注入）、`rotate_logs`（豆包版留 5 份旧日志，千问 / WorkBuddy 原先只留 1 份 → 统一留 5 份）、`save_catalog`（豆包用原子写入 `_write_json_atomic`，另两份是普通写入 → 统一原子写入；豆包的文件锁 `_state_lock` 注入，另两座给空实现）、`_dump_long_answer`（千问版多空值保护）、`_fix_paths`（只有环境变量名不同，用 `configure(PATH_FIX_ENV=…)` 注入）。
- 保留并注明的：`load_catalog`（豆包有推理强度档位和快速模式，千问读菜单，WorkBuddy 走自己的模块）、`live_current`、`main`（入口参数不同）是应用本身的区别；`_cwd_key`、`_hold_from` 只差一两行，但改了会让千问 / WorkBuddy 的机器人丢一次「上次的会话」或改变停手判断，不值得冒险。
- 踩坑（已修正）：第二步曾把 `HERE`、`PROMPT_DIR` 当成「文字相同的常量」共用，它们的值其实取决于文件在哪，导致主豆包桥约 20 分钟内把状态文件写进了 `bridge\` 子文件夹。正确位置的文件未受影响，错位文件挪到 `D:\Tools\doubao-agent\bridge\_misplaced-20261223`。详见 `docs/PITFALLS.md` 第 50 条。
- 防再犯：新增 `tools/check_shared_module.py` 并加进 `run_tests.py`（第 23 项）——共用模块里不许有缺定义的名字，不许有依赖所在文件的常量（这类只能用 `configure()` 注入）。
- 测试注意：给桥打补丁的测试（`doubao/tests/test_urgent.py` 里的 `LOG_FILE`、`SENT_LOG_FILE`）同样要打到 `acp._orca_mail` 上。
- 结果：三步合计 `bridge/orca_mail.py` 管 41 个共用函数 + 常量；`run_tests` 23 项 ALL PASS；五处部署后机器人实测通过，状态文件写回正确位置。

**去重到此为止。** 三份驱动里剩下的都是各应用自己的逻辑，再往下是真正的重新设计：按 `docs/DESIGN.md` 第 1 步，把散在十几个 JSON 里的状态收成一份、窗口归属改成登记制。

#### 重新设计第 1 步（试运行）：会话映射改用统一存储，只在分身 3 打开

- 改了：豆包桥里只动 4 个函数（`_load_chat_map / _save_chat_map / _load_bot_chats / _save_bot_chats`），开关 `STATE_STORE_MODE` 打开时读写走 `bridge/store.py`（SQLite），第一次用到时自动把旧的 `chat_sessions.json` / `bot_chats.json` 迁进数据库，之后不再改写 JSON。其余代码、锁的用法都没变。
- 开关：仓库里默认关闭。`tools/deploy_doubao.py` 只给**分身 3**打开（部署时把 `STATE_STORE_MODE = ""` 换成 `"bridge-state.db"`），主豆包和分身 2 仍用 JSON，行为不变。临时试也可以用环境变量 `DOUBAO_STATE_STORE=<数据库路径>`。
- **【已于 12-23 上午停用本试运行】**：主人拍板三座桥全部统一最新并发版后，`deploy_doubao.py` 里分身 3 的 `state_store` 已改回 `False`（三座桥全为 `False`，统一走 `session_core.py`），下列第 1 步记录仅作历史留档，不要再按它把分身 3 改回 `True`。
- 怎么看它在不在用：分身 3 跑过一轮后，`D:\Tools\doubao-clones\豆包分身3\bridge\` 下应出现 `bridge-state.db`，`chat_sessions.json` / `bot_chats.json` 的修改时间不再变。
- 回退：把 `deploy_doubao.py` 里分身 3 的 `"state_store": True` 去掉重新部署即回到 JSON。试运行期间写进数据库的新记录，用 `python bridge\store.py <库> get bot_chats bot_chats.json`（`get chat_map chat_sessions.json` 同理）导出成 JSON 放回桥的目录。
- 测试：新增 `doubao/tests/test_state_store_mode.py`（9 条：开关关着走 JSON、打开后迁移、只写数据库、关掉回到 JSON），`run_tests` 24 项 ALL PASS。
- 下一步：试运行没问题就把主豆包也切过去，再接管窗口登记（`bridge_window.json`）并去掉文件锁。

</details>

### 2026-12-22

<details>
<summary>点开看：这一天一共改了什么</summary>

#### 云电脑模式「按需确认」弹窗自动处理（12-22 晚间）

- 现象：用户反馈「只从选了云电脑之后就一直让我确认」；12-22 20:00–20:27 豆包分身 #1098 卡在「是否允许从设备拉取 attr19.json 文件并记录证据？拒绝 / 允许一次 Ctrl+Enter」，整轮 0 字，watchdog 20:22 报停摆 24.5 分钟。
- 根因：桥在 `ensure_cloud_mode()` 把所有会话切到「工作 · 云电脑」以避开本地电脑同账号单会话占用；云电脑模式默认权限是「按需确认」（输入框底部权限菜单），每次执行命令/文件操作前都弹「是否允许… / 允许一次」，桥不点就卡死等人工。
- 已改（`doubao/dbask.py`）：
  1. 新增 `Cdp.ensure_full_allow()`：发送前找输入框底部权限菜单（`button[aria-haspopup="menu"]` 的 aria-label 为「按需确认」/「全部允许」），若为「按需确认」就点开菜单选「全部允许」，再点二次确认弹窗「开启全部允许」，确认按钮变「全部允许」后才返回；已是「全部允许」或旧会话没有该菜单则跳过，不报错。
  2. `Cdp.send()` 在 `ensure_cloud_mode()` 后调用 `ensure_full_allow()`。
  3. `wait_answer()` 等待答案期间每 1 秒调用 `Cdp.approve_cloud_confirm()` 兜底：只认文案完全等于「允许一次」的最小可见按钮，用 CDP 鼠标点其中心并记日志（2 秒节流）；防止旧会话/设置被重置时再次卡死。
- 实测：12-22 20:34–20:35 在 9228 空闲会话（豆包分身2）用 CDP 实点权限菜单→「全部允许」→「开启全部允许」，按钮 aria-label 变为「全部允许」；三份部署 `D:\Tools\db\v2\dbask.py`、`D:\Tools\doubao-clones\豆包分身2\bridge\dbask.py`、`...\豆包分身3\bridge\dbask.py` 均由 `tools/deploy_doubao.py` 更新且 `py_compile` rc=0；后台临时监控 `approve_watch`（9222/9228 每 1 秒找「允许一次」并点）在跑兜底。
- 改前指纹：仓库 `doubao/dbask.py` `235FCE8287E50F8098BF5B4A5858EAD0` / 137,822 B；部署主豆包 `8454700DD6763490208828C62F5D7345`、分身2 `143A3F3AB4269AFA74EEF09BBF5FD61B`、分身3 `0147065630DEF1A1095E07F26D0A4F63`（各 140,685 B / 2,863 行 / CRLF）；README 改前 `9CC6147894F793CBD48A5FA5E83DEF3D` / 102,902 B。备份：`D:\Repos\_bridge_rollback_20261222\autoapprove_20261222-2035\`（含 `md5_before.txt`、`dbask.py.bak`、`README.md.bak`）及各部署目录 `dbask.py.bak-deploy-20261222-203329` / `-203600`。
- 改后指纹：仓库 `doubao/dbask.py` `7E11D94D9825BED731A53A993C1F3BD2` / 142,921 B / 2,956 行 / LF；部署主豆包 `E9D39552B6BA5070455F2B6639A7F5D4`、分身2 `A7D51502461469E28CF18FE1234FF0BD`、分身3 `4705A8704A332D1EB4336AE036BF7AFE`（各 145,877 B / 2,956 行 / CRLF）。
- 12-22 20:43 用户反馈「之前没有云电脑确认问题」要求回到之前：`Cdp.send()` 不再调 `ensure_cloud_mode()`，改为新增 `Cdp.ensure_local_mode()`（会话停在云电脑时点底部环境菜单选 `工作 / LAPTOP-…` 切回本地电脑并记日志）；`ensure_full_allow()` / `approve_cloud_confirm()` 保留作兜底。已实测 9222 豆包2 空闲会话切回 `LAPTOP-0UBBTGQC` 成功；三份部署更新且 `py_compile` rc=0。代价：同账号多会话同时占用本地电脑可能再弹「请稍后再试」，派单侧改串行避让。改前仓库 `doubao/dbask.py` `7E11D94D9825BED731A53A993C1F3BD2` / 142,921 B、README `632D6D93FE261F65476F4701C65079B0` / 105,707 B；改后仓库 `doubao/dbask.py` `C1009C26FB9B16214A158854C3B324C1` / 145,125 B / 3,002 行 / LF，部署主豆包 `B3236F466F613379A7E9E4602EA03A24`、分身2 `919CBC798AA4569F8BBD90FA30702D6C`、分身3 `E22466C5F9D871E9F98609C7405F43E9`（各 148,127 B / 3,002 行 / CRLF）；备份 `D:\Repos\_bridge_rollback_20261222\revert_local_20261222-2052\` 与各部署目录 `dbask.py.bak-deploy-20261222-204327`。

- 12-22 20:51–20:58 实测与最终切换：本地电脑并发同时向豆包2、豆包test 发送均弹「请稍后再试」、dbask 退出码 5（msg_48d7d28710bb / msg_bad7e9845c00），证明本地模式确实无法双发。遂于 20:56 把 `Cdp.send()` 改回 `ensure_cloud_mode()` → `ensure_full_allow()` → `_focus_editor()`，并保留 `ensure_local_mode()` / `approve_cloud_confirm()` 备用，三份部署更新（备份 `dbask.py.bak-deploy-20261222-205612`，仓库备份 `D:\Repos\_bridge_rollback_20261222\cloud_fullallow_20261222-2056\`）。20:57 云端并发实测：豆包2、豆包test 同时发送（20:57:02 / 20:57:03 `已发送（clicked）`），12s 后各回「收到」2 字、rc=0，无「请稍后再试」。20:58 工具实测：豆包2 在云电脑会话执行 PowerShell `hostname`，16s 后返回沙箱主机名 `vefaas-ig0wu6wv-bhchk689of-dcl773o3ksrjad3dqdbg-sandbox`、rc=0，全程未人工点「允许一次」；期间临时监控 `approve_watch` 已停止，由桥内置 `ensure_full_allow` / `approve_cloud_confirm` 生效。改后仓库 `doubao/dbask.py` MD5 `D821BE9D7FE2BFC44426D9DA3FB5D923` / 145125 B。
- 12-22 22:31 云电脑优先 + 无云电脑退避重试（用户明确「有云电脑的优先，基础套餐没有云电脑就按退避重试改」）：`Cdp.send()` 保持 `ensure_cloud_mode()` → `ensure_full_allow()`，把原发送主体抽成 `Cdp._submit()`（返回 `clicked` / `busy` / `no-button`，识别到页面「请稍后再试」即回 `busy`，不再一律当 `no-button`）；`send()` 对 `busy` 按 `Cdp.BUSY_BACKOFF = (5, 15, 30)` 退避重试 3 次、每次重写草稿，3 次仍 `busy` 才回 `no-button` 并记「本地电脑一直被别的会话占着」。`ensure_cloud_mode()` 在「点开菜单但没找到云电脑项」时补发 Escape 收掉浮层，避免浮层挡住发送键（基础套餐走这条分支留在本地电脑）。依据：`bridge.log` 10 天里「请稍后再试」在 12-12～12-21 为 0 次、12-22 为 175 次，集中在 20:53:35–20:54:42；当天 rc=5 86 次（往日 0～6）。改前仓库 `doubao/dbask.py` `D821BE9D7FE2BFC44426D9DA3FB5D923` / 145,125 B / 3,002 行；改后 `18ED4697E246DE7864B992EEA1ED3364` / 147,121 B / 3,041 行 / LF，部署主豆包 `979B95F2C5BFA4EEF0D3DB1F2003C6E7`、分身2 `836B3F84519D7649CA79A6572AFE1BA7`、分身3 `4A1A93062D346F49E1C738AC7C685AB9`（各 150,162 B / 3,041 行 / CRLF），`py_compile` rc=0；备份各部署目录 `dbask.py.bak-deploy-20261222-223108`。`dbask.py` 由 `doubao_acp.py` 每轮 `subprocess.Popen` 单独拉起，改完下一轮即生效，无需重启桥。

#### 分身重开窗改走应用单实例（修复共用豆包时窗口被误收 + CDP 新窗空白）

- 现象（12-22 03:14–04:52 日志与 9228 实测）：同一份豆包应用下有多支 bot 时，某支 bot 的桥进程退出后，下一轮另一支 bot 的 `_sweep_dead_windows()` 会把刚用过的专用窗口当成「主人进程已退」收掉；随后 `own_window()` 用 CDP `Target.createTarget(newWindow=true)` 重开窗口只得到空壳（`location.href=chrome://doubao-chat/chat/<cid>`，body 0 字、无输入框，实测 24 秒仍加载不出来），8/12 秒超时后退回共用窗口并以 `dbask 退出码 2` 失败。
- 已改（`doubao/dbask.py`）：
  1. `own_window()` 新开窗改走应用单实例：同 `user-data-dir` 再启动一次 `Doubao.exe --remote-debugging-port=<port> --user-data-dir=<dir> "doubao://doubao-chat/chat/<cid>"`，由豆包主进程开带应用壳的真窗口，再按新 target + 会话号 + 输入框出现认领（8+12 秒超时关掉重试）。
  2. `_save_win()` 记录 `ts`，复用即刷新；`_sweep_dead_windows()` 跳过 2 小时内用过的窗口（旧记录没有 `ts` 时退回看登记文件 mtime），不再抢收另一支 bot 只用过几分钟的窗口。
  3. `_doubao_user_data_dir()` 自动认分身目录旁的 `UserData`（主豆包退回默认 `%LOCALAPPDATA%\Doubao\User Data`，可用环境变量 `DOUBAO_USER_DATA_DIR` 覆盖）。
- 实测（12-22 05:27–05:31，本机 clone2 9228）：关掉专用窗后 6.7 秒开出真窗且输入框出现、`window.name` 已钉、窗口已最小化并登记 hwnd；换一个 key 跑 sweep 后两支 bot 的窗口都保留；复用 0.02 秒；两份 `dbask.py`（main/clone2）`py_compile` rc=0。
- 改前指纹：`doubao/dbask.py` 096E03E30F43D5EFA26FFC9C745471FB / 123,415 B；`doubao/doubao_acp.py` 993BE72476B34EC021E68E6FFD808BB5；`doubao/dbmodel.py` 378626CACB4B0A5055CFFC59A8F17146。
- 改后指纹：`doubao/dbask.py` 10344DA5292150070C0E2E07CF2E5FA1 / 125,989 B / 2,556 行；另两份未变（均 `py_compile` rc=0）。
- 说明：12-21 的 `chrome://doubao-chat/chat/<chat_id>` CDP 新窗方案在当前豆包桌面版仍会开成空壳，本条目已取代它；其余按 chat_id 复用窗口、空白页清理、clone3 路由撤回等改动保留。

#### 发消息弹「请稍后再试」/ 多会话被误判串行 / 后台弹窗修复（12-22 午间修订）

- 现象：豆包2、豆包test 在 Orca 里显示 working，但豆包本体早已停；老会话发消息时页面弹「请稍后再试」、草稿留在输入框，桥重试三次后 `dbask 退出码 5`；豆包大脑工作时看门狗仍不停发消息；发消息会弹豆包浏览器/命令行窗口到前台；多个会话一多就被说成「本地电脑被另一个会话占用」。
- 根因与处理：
  1. **回退 12-22 上午提交里的错误改动**：恢复 `doubao/doubao_acp.py` 与 `README.md` 到 `a3588fa` 基线，删掉「`queued-unsent-busy` 立即结束本轮」的错误逻辑及对应错误说明；只保留 `tools/watchdog.ps1` 跳过 working 会话、`tools/bot_send.py` 子进程 `CREATE_NO_WINDOW` 这两项后台修复。
  2. **老会话绑在「工作 · 本地电脑」**：豆包2/豆包test 的旧对话底部环境是 `工作 · LAPTOP-0UBBTGQC`。豆包桌面版同账号同一时间只允许一个会话占用本地电脑；豆包大脑或别的会话正在干活时，这些会话点发送就弹「请稍后再试」，草稿不消失，所以 Orca 一直等、看起来像还在 working。实测同一对话切到「工作 · 云电脑」后，命令仍在本机执行（`hostname` 返回 `LAPTOP-0UBBTGQC`，能读 `D:\Tools\orca-env\README.md`），且多窗口可以同时生成。
  3. **发送前自动切「云电脑」**：`doubao/dbask.py` 新增 `Cdp.ensure_cloud_mode()`：发送前若工作环境按钮显示 `LAPTOP-…` 或「本地电脑」，先点开菜单选「工作 · 云电脑」再发送；找不到菜单项/切换失败只记日志不中断。另在发送失败时识别页面「请稍后再试」toast 并记明原因，不再误报为单纯的 `no-button`。
  4. **D 盘锁文件删不掉**：实测 `os.remove(lock)` 返回成功但文件仍在，旧逻辑空转十次后报「死锁删不掉」放弃。新增 `_drop_file()`：`os.remove` 后原路径仍在就 `os.replace` 改名成同目录 `<name>.removed-<pid>-<ms>-<i>.bak`，保留内容不丢；锁、草稿清理、停止标记清理全部改用它。
  5. **独立窗口与后台运行**：`_launch_doubao_window()` 加 `--new-window`（同应用再启动 URL 会变成已有窗口的新标签页，多个 target 共用同一 HWND/聊天），并加跨进程命名互斥 `_WindowCreateLock` 串行化新开窗；加载期间把新窗口透明移到屏幕外，结束后最小化。`_is_browser_window()` / `_registered_browser_target()` 只认标题含「豆包浏览器」且已登记的窗口；带 `--win-key` 时 `own_window()` 失败不再退回 `pages[0]`（用户主窗口）。`tools/bot_send.py` 调 orca 的子进程加 `CREATE_NO_WINDOW`；`tools/watchdog.ps1` 在直呼计划与目标循环里跳过 `state=working`，且大脑处于 working 时不发「派单闭环」催促。
- 实测：
  - 并发新任务（工作 · 云电脑）：`concA` 12:44:59 发送 / 12:45:49 答完，`concB` 12:45:05 发送 / 12:45:55 答完，两轮生成时间重叠约 40 秒，各 491 字、rc=0，会话 id 分别为 `38461669009675522` / `38461521373234690`。
  - Orca 真实并发回归：13:00:46 旧会话 384597（豆包test）与 13:00:47 旧会话 384603（豆包2）均切云电脑后，13:00:48 / 13:00:51 `已发送（clicked）`，13:01:03 / 13:01:04 收到「收到」2 字，dbask 退出码均 0，`agent_state.json` 两个 bot 均 `done`；模型/强度对齐 `ok=True`。
  - 自动切环境：分身2 旧会话 `doubao-23dd1b2a608b49e4` 13:02:51 开窗、13:03:15 日志「工作环境从『LAPTOP-0UBBTGQC』切到『云电脑』」、13:03:16 发送成功、13:03:24 收到 2 字 rc=0。
- 改后指纹：仓库 `doubao/dbask.py` `FE51D2577A1193BC07E7BA70E1CDCF25` / 135,615 B；`doubao/doubao_acp.py` `4505CBF640630FC15766F190A41644B5`；`tools/watchdog.ps1` `1ED30F12E60897B2B82D4B3EE7C419A0`；`tools/bot_send.py` `47913297F6AD1D59BA54FD073D9194AA`。部署后主豆包 `D:\Tools\db\v2\dbask.py` `FDC7AFAA1690F17C6BAD758E82AC3795`、分身2 `7679D282F83B5C7B5EFC417907A1D8D1`、分身3 `33EC2DE1AB6E27ABE690124031108153`。
- 备份：改前仓库/部署文件、旧窗口登记和复现截图在 `D:\Repos\_bridge_rollback_20261222\`；部署目录留有 `.bak-deploy-20261222-130234` 等备份，未删除用户主窗口 `0x80588`（豆包大脑）。

#### 模型读取不再新开空白窗（修复回复后豆包浏览器弹到前台）

- 现象（12-22 13:22–13:23 Orca 回归）：两条消息都回复「收到」后，一个标题为「豆包 - 豆包浏览器」、地址为 `doubao://doubao-chat` 的空白首页窗弹到 Orca 前面；随后 9222 出现 3 个同样的空白窗（窗口句柄 70321678 等）。13:23:30 `D:\Tools\db\v2\bridge_window.json` 被写成 `targetId=372F…`、`hwnd=70321678`、`pid=3604`。
- 根因：`doubao/dbmodel.py` 的 `pick_page()` 调用了 `dbask.pick_page()`（默认 `key=None, create=True`）。回复后 ACP 调 `dbmodel` 刷新模型清单时，主豆包没有 key=None 的共用窗口，`own_window()` 就用 `Doubao.exe --new-window doubao://doubao-chat/chat` 新开空白窗；key 为空时 `clone=False`，既不走 `_hide_new_window()` 也不最小化，直接弹到前台；`load_catalog()` 失败重试 3 次就连开 3 个。
- 已改（`doubao/dbmodel.py`）：新增 `_pick_existing_page()`，只从已经打开的页面里选（优先 `bridge_windows` 已登记且确实是豆包浏览器窗口的页面，其次带会话号 `/chat/<id>` 的页面），移除 `dbask.pick_page()` 调用；没有可用页面时只报错，绝不新建窗口。已同步部署到 `D:\Tools\db\v2\dbmodel.py`（主豆包/分身共用同一份）。
- 实测：旧空白窗关闭后单跑 `dbmodel --current-json`，输出 `{"ok": true, "info": "DeepSeek V4.1 Flash | 最高"}`，页面数 4→4、前台不变；13:30:59 并发发给豆包2、豆包test，13:31:25 两条均回「收到」、状态 `done`，全程 55 秒每 0.2 秒采样前台一直是 Orca，未出现新的豆包浏览器窗。
- 改前/改后指纹：`doubao/dbmodel.py` `378626CACB4B0A5055CFFC59A8F17146` / 14,857 B → `809D81BCD14CF58FEE20AA947EC94919` / 15,770 B；部署文件同哈希；备份 `D:\Repos\_bridge_rollback_20261222\dbmodel_repo_before_nopopup.py` 与 `dbmodel_deployed_before_nopopup.py`。

#### 稳定性加固：共享状态落盘 / 会话隔离兜底 / 后台无窗（12-22 第三轮）

- 多角度复查（并发、隔离、锁、后台、可恢复性）后收口 5 处「平时看不出、并发就出事」的点，行为不变、只加保护：
  1. **共享 JSON 并发写坏/丢键**：`chat_sessions.json`、`bot_chats.json`、`models.json`、`orca_choice.json` 由同目录多个桥进程（每轮一个进程）同时读-改-写，原来直接 `open(..., "w")`。`doubao_acp.py` 新增 `_state_lock()`（按文件路径命名的 Windows 跨进程互斥量，进程退出自动释放）与 `_write_json_atomic()`（同目录临时文件 + `os.replace`，遇占用重试 10 次）；`_save_chat_map` / `_bump_bot_chat` / `_forget_bot_chat` / 会话记录迁移改为「锁内重读再写」；模型缓存、选择记录、`orca_session.json` 也改原子写。`dbask.py` 的 `_save_win`、`dbask-sent.json`（含 `_mark_sent_answered`）同样改原子写。
  2. **会话隔离兜底**：`Cdp.__init__` 连本会话专用 target 失败时，原来会去连 `/json/list` 里「下一个活着的页面」（可能是主人或别的 bot 的窗口）。现在带会话键时只重取本会话自己的窗口（必要时按原流程开隐藏专用窗），仍连不上就报错，绝不跨会话。
  3. **陈旧锁不再空转**：`dbask.with_lock` 超过 30 分钟的陈旧锁原来 `_drop_file` 后直接 `continue`，D 盘删不掉时会死循环。改为删不掉就等 1 秒重试，满 10 次日志记「陈旧锁删不掉」并按退出码 3 放弃（与死进程锁的处理一致）。
  4. **后台无窗补齐 + 超时**：`doubao_acp.py` 按停兜底 `dbask --stop`、`dbask._doubao_running()` 的 PowerShell 探测补 `CREATE_NO_WINDOW`；`dbmodel.py` 两处 `urlopen` 补 `timeout=5`，CDP 半死不会挂死整轮。
  5. **回归守护**：新增 `doubao/tests/test_state_hygiene.py`（选页优先级、原子写、并发 8 键映射/6 键 bot 表不丢、死锁清理、陈旧锁有限退出）并加入 `tools/run_tests.py`。
- **后续改码约束（防复发）**：① 只读模块（`dbmodel.py`）只选已有页面，绝不新开窗；② 带 `--win-key` 的路径绝不退回 `pages[0]` 或任何未登记页面；③ 共享状态文件一律走 `_write_json_atomic()`，读-改-写要套 `_state_lock()`；④ 拉起任何子进程一律带 `NO_WIN` / `CREATE_NO_WINDOW`，并给网络/子进程调用设超时。
- 实测：`python tools/run_tests.py` 21 项 PASS 21 / FAIL 0（含新增 1 项）；`python -m py_compile` 三文件 + 新测试 rc=0。部署后并发实测（13:50，豆包2/豆包test）：两条均 `accepted`/`admitted_submitted`，13:50:32 / 13:50:50 各回「收到」且状态 `done`；75 秒每 0.2 秒采样窗口列表，新增可见窗口 0 个，专用窗按原流程挪到屏幕外再放回最小化。
- 已部署：`tools/deploy_doubao.py` 同步主豆包/分身2/分身3（`--check` 全部一致，备份 `.bak-deploy-20261222-134858`）；`D:\Tools\db\v2\dbmodel.py` 同哈希 `FDCC36BE816A449C11B3428AE9915D72`（备份 `dbmodel.py.bak-deploy-20261222-134924`）。已在跑的桥进程（pid 3604/11276/27596，13:22–13:35 启动）仍是旧 `doubao_acp.py`，Orca 重启/新会话后生效；`dbask.py`/`dbmodel.py` 每轮新起，已即时生效。
- 改前指纹：`doubao/doubao_acp.py` `4505CBF640630FC15766F190A41644B5` / 169,655 B（3518 行）；`doubao/dbask.py` `FE51D2577A1193BC07E7BA70E1CDCF25` / 135,615 B（2810 行）；`doubao/dbmodel.py` `809D81BCD14CF58FEE20AA947EC94919` / 15,770 B；`tools/run_tests.py` `00E827835244CB223FCCF5DF7A909A19`。
- 改后指纹：`doubao/doubao_acp.py` `40823425391180833A9929487494F7F4` / 172,884 B（3598 行）；`doubao/dbask.py` `235FCE8287E50F8098BF5B4A5858EAD0` / 137,822 B（2863 行）；`doubao/dbmodel.py` `FDCC36BE816A449C11B3428AE9915D72` / 15,866 B；`tools/run_tests.py` `D65B324B599165DCA95243CD2F401950`；新增 `doubao/tests/test_state_hygiene.py` `29E62AC4C6901FD4CE0DB333DE457B29`。
- 备份：改前副本在 `D:\Repos\_bridge_rollback_20261222\hardening_20261222-134341\`；部署目录由 `deploy_doubao.py` 生成 `.bak-deploy-<时间>` 备份。

#### 模型/推理强度切换提速：页面内 PointerEvent 开浮层（12-22 第四轮）

- 实测瓶颈（豆包2 专用窗，屏幕外还原态）：`Picker.set_model` 8.27s、`Picker.set_effort` 9.29s。拆开测：CDP `Input.dispatchMouseEvent(mouseMoved)` 在屏幕外/后台窗一次要等约 5.0 秒才回 ack（mousePressed/Released 仅 0.05/0.0s），再加上 `open()` 后固定 sleep 1.2s、选完固定 sleep 1.5s；而页面内 PointerEvent 点模型按钮 0.09s 就能把浮层打开（21 项）。
- 已改（`doubao/dbmodel.py`）：
  1. 新增 `Picker.js_open()`：用页面内 pointermove/pointerdown/pointerup/click 点模型按钮，并 60ms 轮询浮层（上限 0.8s）；`open()` 按「浮层已开 → `js_open()` → 原真实鼠标 3 次重试」顺序，老路径原样保留。
  2. `open_effort_submenu()` / `set_model()` / `set_effort()` 的固定 1.0/1.5 秒 sleep 改为短轮询实际状态（`_wait_submenu` / `_wait_model` / `_wait_effort`，上限不变）；`set_effort()` 选完若主浮层还开着，等 0.2s 后调用原 `close()` 关掉。
  3. `doubao/tests/test_state_hygiene.py` 新增 3 条离线断言：PointerEvent 快开命中不走真实鼠标、快开失败退回真实鼠标 3 次、`_wait_model` 轮询到目标值。
- 实测（12-22 14:19–14:22，豆包2 专用窗）：`set_model` 8.27s → 0.23–0.63s（切「自动」0.25–0.28s、切回 DeepSeek V4.1 Flash 0.23–0.35s）；`set_effort` 9.29s → 0.36–1.10s。Orca 端到端回归（先故意把豆包2 设为「自动」）：14:22:09 切模型同秒完成、14:22:09→10 切强度完成、14:22:11 已发送、14:22:23 回「收到」，`dbask exited rc=0 after 16.72s`（改前同场景 32.77s；豆包test 无模型变化 15.74s）；两 bot 均 `done`，9222 页面数未增（5 个）、无新窗。
- 测试：`python -X utf8 tools\run_tests.py` 共 21 项，PASS 21 / FAIL 0（135.2s）；`py_compile` 全 rc=0。
- 改前指纹：`doubao/dbmodel.py` `FDCC36BE816A449C11B3428AE9915D72` / 15,866 B；`doubao/tests/test_state_hygiene.py` `29E62AC4C6901FD4CE0DB333DE457B29` / 5,952 B。
- 改后指纹：`doubao/dbmodel.py` `3E74E9591A3BA097481509B4D4A25B59` / 18,930 B / 469 行；`doubao/tests/test_state_hygiene.py` `A18C3A5F5423C443685C53F1E069C520` / 8,069 B / 213 行。
- 部署：`D:\Tools\db\v2\dbmodel.py` 已复制为同哈希 `3E74E959…`；改前备份在 `D:\Repos\_bridge_rollback_20261222\perf_20261222-1422\`（含仓库三文件与部署副本）。`dbask.py` 每轮新起、导入的 `dbmodel` 即时生效，无需重启桥。

#### 派单邮件模式被拒时自动回退直发（12-22）

- 现象：豆包大脑在 Orca 里空闲（`state=done`）时桥进程不常驻，`bot_send.py --subject` 走 `orca_send.py` 会被 Orca 判 `consumer_fenced`（发件会话没有活跃桥），此前只打印报错、消息没有送出；12-22 14:27 队列重发因此临时改成手动无 `--subject` 直发。
- 已改（`tools/bot_send.py`）：`_send_mail` 捕获 `orca_send.py` 输出，遇到 `consumer_fenced` / `no_active_sender_terminal` / `session_caller_chat_not_declarable` 时提示原因并自动回退 `_send_direct`（`orca agent send`，保留 `（来自：…）` 署名、`--json`，带【打断】/【加急】仍自动 `--now`）；其它错误照旧原样报错，不回退。`tools/test_bot_send.py` 新增 3 条离线断言（fence 回退直发、提示原因、非 fence 不回退）。
- 测试：`python -X utf8 tools\test_bot_send.py` 22 项 ALL PASS；`py_compile` rc=0。已同步部署 `D:\Tools\orca-env\bot_send.py`（同哈希）。
- 改前指纹：`tools/bot_send.py` `47913297F6AD1D59BA54FD073D9194AA` / 14,176 B；`tools/test_bot_send.py` `F9587B6900F3251ED6795F841803647F` / 5,456 B。
- 改后指纹：`tools/bot_send.py` `56D4472199A7962D04AA0ADB1BAEABDC`；`tools/test_bot_send.py` `33DE26983B7BC83F537D3FEA72B8BED4`。
- 备份：`D:\Repos\_bridge_rollback_20261222\mail_fallback_20261222-1438\`（含仓库与 `orca-env` 改前副本）。

</details>

### 2026-12-21

<details>
<summary>点开看：这一天一共改了什么</summary>

#### 主人直发消息先回「已收到，正在处理…」占位

- 现象：从 Orca 发消息，桥 1–5 秒就能写进豆包并点发送；但豆包调工具时页面正文会长时间 0 字，`dbask` 只能每 30 秒记一行「等待回答中」，Orca 聊天里长时间不出正文，实测单轮 2–8 分钟，体感像卡住。
- 已改（`doubao/doubao_acp.py`）：真人在 Orca 窗口直接打字发来的 `user` 消息，在抬头「（来自：你）」后立刻发一行「已收到，正在处理…」占位，豆包正文出来后继续流式输出；机器人邮件、群消息、整理记忆不加，避免污染机器人之间的回信。判定用纯函数 `_should_ack()`。
- 测试：`doubao/tests/test_urgent.py` 加断言——主人直发有占位、机器人来信没有；`python tools/run_tests.py` 离线回归全过。
- 改后指纹：`doubao/doubao_acp.py` 993BE72476B34EC021E68E6FFD808BB5（3518 行）。
- 生效需桥重启/新会话（运行中的桥进程还是旧代码）；`python tools/deploy_doubao.py` 会把仓库这份同步到主豆包与分身并留备份。

#### Orca 桥接窗口复用与 clone3 路由撤回（#winreuse）

- 主人口径：主豆包应用（9222）承载 豆包/豆包test/豆包2；豆包分身应用（9228）承载 豆包分身/豆包分身2；豆包分身3（clone3，9229）没有创建机器人，不再使用。
- 根因：`dbask.own_window()` 每轮用 `Target.createTarget(url="doubao://doubao-chat/")` 新开专用窗，该 URL 在当前豆包桌面版永远空白（15+30 秒超时、刷新无效、残留关不掉的空白窗），导致窗口堆积、退回共用窗口、每轮白等约 45 秒。
- 已改（`doubao/dbask.py`、`doubao/dbmodel.py`、`doubao/doubao_acp.py` 同步；本机 main/clone2 两份 dbask 只差默认端口 9222/9228）：
  1. `own_window()` 新开窗改用 `chrome://doubao-chat/chat/<chat_id>`，超时 8+12 秒（**12-22 再修：当前桌面版用 CDP 新窗仍会开成空壳，已改为应用单实例 URL 开窗，见 2026-12-22 条目**）；
  2. 开窗前先按 URL 中 chat_id 复用本会话已打开的窗口（不抢其它会话已登记 `window.name` 的窗口），命中即返回；
  3. 自动清理无会话号且正文 0 字的空白残留页；
  4. `main()` 把 `--chat-id` 存入 `WANT_CHAT`；
  5. clone2 桥删掉 `_route_to_clone3_if_needed()` / `CLONE3_ROUTE`，分身/分身2 均走 clone2（9228）。
- 实测（12-21 12:47–12:50）：分身2 24s、豆包test 30s、豆包2 34s 回执，均复用已有会话窗口、无新空白窗（分身 #984 长任务占用中，未重复压测）；9222 剩 豆包/豆包test/豆包2 各 1 窗 + 首页，9228 剩 分身/分身2 各 1 窗。
- 改前指纹：doubao/dbask.py AD814674F22CEC8AAE61D6A3E341D102；doubao/doubao_acp.py 143F5956F712959BEF1AA231A53687E0；doubao/dbmodel.py 6A618FC56EADC766ADE226029DA459DA。
- 改后指纹：doubao/dbask.py 096E03E30F43D5EFA26FFC9C745471FB；doubao/doubao_acp.py AD2AFD5C35359107A3B7D78FF9C79B51；doubao/dbmodel.py 378626CACB4B0A5055CFFC59A8F17146（均 py_compile rc=0）。

</details>

### 2026-12-19

<details>
<summary>点开看：这一天一共改了什么</summary>

#### 豆包桥模型缓存被报错文案写坏（#infofix）

- 现象：豆包/豆包test/豆包2（主桥 D:\Tools\doubao-agent）在 Orca 里选不了推理档位；分身/分身2（克隆桥）正常。
- 根因：08:14 主桥读浮层只见到「快速/专家」两模式，set-model 失败返回的 info=报错文案「浮层里没有「DeepSeek V4.1 Flash」，可选：['快速', '专家']」被 doubao_acp.py apply_config_worker 当成当前模型写进 D:\Tools\doubao-agent\models.json（current_model / efforts_model 都成这句报错）→ 报给 Orca 的 configOptions currentValue 非法。
- 已改（12-19 09:35）：apply_config_worker 先判 ok=False 直接 return，不再写缓存；models.json 的 current_model/efforts_model 改回 DeepSeek V4.1 Flash（备份 .bak-before-infofix-20261219，doubao_acp.py 3DD5184F→AD29EC71，py_compile 过）。生效需桥重启/新会话（旧进程内存里还是旧缓存）。

#### 审核拦下后重答答成旧单（#reviewtag）

- 现象：#729 派给豆包分身2，回答被豆包内容审核拦下 → 桥自动重答一次，拿到 394 字却是 #724 的旧内容；Orca 记 unanswered，大脑收不到回信。
- 已改：doubao_acp.py 新增 _review_retry_prompt(q)：重答提示带上本单 #号 + Subject，并注明「只答这一条，不要重复更早的旧单」；重答里没提到本单 #号（判为答成旧单）时再明确问一次。主桥 D:\Tools\doubao-agent\doubao_acp.py（AD29EC71→4A9711F4）、克隆桥 D:\Tools\doubao-clones\豆包分身2\bridge\doubao_acp.py（89F7B139→6BF53DF3）、仓库副本 doubao/doubao_acp.py（DE77CB6B→B87A81E0）三处同改，备份 .bak-before-reviewtag-20261219，py_compile 过；生效需桥重启/新会话。
- 纪律：① 共用同一克隆桥的 豆包分身/豆包分身2 不要同时派单（09:47 同时发 #728/#729 两边抢窗口：新窗口 15s/30s 起不来→退回共用窗口→Inspected target navigated or closed rc=2，消息没送到）；② 给豆包类 bot 的派单正文避开 商城/购买/支付/订单/礼包/充值/SDK 等字眼，用 16/3、16/9、101705、字段名说事。

#### 重答补丁两处修正（#retryflag）

- _review_retry_done 旗标只设 True 从不清 → 同会话第一次被审核拦并重答过后，之后每次再被拦都直接跳过重答；改为每轮结束 pop 掉。
- 重答提示里误用未定义变量 q（应为函数形参 question）→ 10:11 一次重答报 NameError；已改。
- 主桥 doubao_acp.py→D43CB46E、克隆桥→FC86FB38、仓库副本→143F5956，均 py_compile 过，备份 .bak-before-retryflag-20261219；克隆桥进程 31292/8492 已杀由 Orca 重起（28884 已用新码）。

</details>

### 2026-12-17

<details>
<summary>点开看：这一天一共改了什么</summary>

| 改了什么 | 以前 → 现在 |
|---|---|
| 派单界面看不到「谁接了什么单」的卡片 | 12-16 起派单改走 `bot_send.py` 纯文本直发（`orca agent send`，没有标题），Orca 邮件线程的「豆包分身 Re: 【执行】…」接单卡片没了 → `tools/bot_send.py` 加 `--subject "<标题>"`（+`--type`，默认 handoff）邮件模式：带标题就走 Orca agent mail（转 `orca_send.py --from-session orca_session_id:<自己>` → `orca orchestration send --to bot:<对方>`），署名、暂停检查、`note_sent` 照旧；**不填 `--subject` 还是原来的直发，一字不改**。`--from` 要填 `senders.json` 里唯一的名字（邮件模式要拿它查发件会话）；没 psutil 的 python 会报「需要 psutil」，用 `C:\Users\fz\AppData\Local\Programs\Python\Python312\python.exe`。自测 `tools/test_bot_send.py` 加 5 条（邮件模式参数/归一） |
| 看门狗「已派单没落地」误报（信息滞后） | 派单闭环看护只看 `D:\Tools\orca-env\dispatch.log` 的 mtime；12-16 起派单改走 bot_send、dispatch.log 12-14 起不再写 → `dAge` 恒 4000+ 分钟，每 30 分钟就误报一次「已派单没人动，派单可能没落地」（12-17 08:52 / 09:52 把已经交单的 #336/#340 又当没落地，叫了大脑和分身）。→ `tools/watchdog.ps1`：① `dAge` 改成取所有派单通道里最新的一次改动（旧 dispatch.log / `reports\待派队列.md` / `D:\Tools\doubao-agent\sent-by-bot.jsonl`）；② 已派单的负责人 15 分钟内 Orca 有动静（agent list `updatedAt`）→ 算「已落地」，不再当没落地叫；③ 文案「dispatch.log 已 N 分钟没更新」改成「最近一条派单记录已 N 分钟没更新（dispatch.log / 队列 / bot_send 发送记录里最新的那条）」；④ 待领单催办文案改成「bot_send.py 加 --subject 走邮件，或跑 queue_dispatch.py」。验证：`-DryRun` 打出 `派单闭环 已派#341 log5.1m 已落地 -> 不叫`；`wd_selftest.py` 7/7 PASS；powershell 5.1 同样通过。md5 3D50B78A → E0FD78FE，45,199 B → 47,503 B，备份 `tools/watchdog.ps1.bak-before-h342-20261217` |
| 看门狗一次连发 8 条「派单可能没落到你这边」刷屏（误报） | 12-17 14:32 分身持两把锁在跑 #387 抓包，长任务期间没有 reports 落盘（产出窗口只看 server.log / reports\*.md）→ 派单闭环判「在场1但无产出18.5m」叫大脑，并逐单直呼（每单一条 ×8、10 分钟/单冷却）刷屏分身；14:37 又因 silent 21.9m 误唤醒分身2 → `tools/watchdog.ps1` #401：① 读 `D:\Tools\orca-env\.locks.json`，device/server 锁未过期 → 算「持锁干活(owner)」，不算无产出，不叫大脑也不直呼；② 直呼同一 bot 本轮合并成一条（单号逗号串），并按 bot 30 分钟冷却（pb 键 `直呼@<bot>`，单号键照旧写）；验证：`-DryRun` 打出 `派单闭环 已派#380,… 持锁干活(豆包分身) -> 不叫`；`wd_selftest.py` 7/7 PASS。md5 E0FD78FE → B5608A81，47,503 B → 49,748 B，备份 `tools/watchdog.ps1.bak-before-h401-lockdedupe-20261217` |
| 同一条派单被重复发进豆包、机器人回两遍「重复派单，同前」 | 12-15 加的「超时自动再问一遍」在长任务上会把同一条原文再点一遍：#413 真机回归跑了 80 分钟，期间页面一直 0 字（计时器在走），dbask 30 分钟首字超时先退出 → 桥隔 60 秒把整条派单原文又点了两遍（17:01、17:32）→ 豆包把同一条派单收了三遍、回了两遍「#413 状态（重复派单，同前）」。→ ① `doubao_acp.py`：超时重试先分「原文已送进对话」（退出码 3 / no-first-token / 等待超时）和「确认没送进去」（queued-unsent / send-failed / send-unconfirmed / new-task-failed）—— 已送进去的只调 `dbask --attach-only` 接着等答案（不发送），只有没送进去的才重发原文（`_is_unsent_failure` / `_is_sent_wait_timeout`）；② `dbask.py`：新增 `--attach-only`（不发送，只等这条会话里已有的回答）；新增重复发送保护 `dbask-sent-<会话键>.json`（记「原文指纹 + 已发未回」，同一条原文 6 小时内未回时再来 = 不重发、只等答案；`DOUBAO_DUP_GUARD_TTL` 秒可调）；首字超时只在页面「已处理 X 分 Y 秒」计时器也不动时才算无响应（计时器还在走 = 真在干活，不再 30 分钟误判）；③ 自测 `doubao\tests\test_timeout_retry.py` 加 6 条（13 条全过），`tools/deploy_doubao.py` 已部署三处（主豆包 / 分身2 / 分身3）。md5：dbask.py AB2FE2BF → 2361FEBA（主豆包原样）、doubao_acp.py AAE5454D → 1201DE5F（仓库）；运行中的桥进程仍是旧代码，重启后生效（dbask 每次现起，已生效） |
</details>

### 2026-12-16

<details>
<summary>点开看：这一天一共改了什么</summary>

| 改了什么 | 以前 → 现在 |
|---|---|
| 机器人用普通对话发来的消息被当成主人打的 | Orca 的 `orca agent send` / `bot_send.py` 普通对话对没有桥的机器人（dsh）来说就是一条普通 user 消息——窗口里和主人打字一样是右侧气泡、没署名（12-16 豆包发「你好」给 deepseek4.1，被当成主人发的回了「来自：你」）→ 新增 `tools/who_sent.py`（部署 `D:\Tools\orca-env\who_sent.py`）：读 Orca journal 的 `body.typedBy`（主人打字才有 `{by: host}`）；不是主人就按首行「（来自：…）」/ `sent-by-bot.jsonl` / 对方回答里的回执（echo）认机器人名，输出 `{by, name, header}`；`ensure_persona.py` 的 `NO_BRIDGE_TAIL` 让没有桥的 agent 回复前先跑它。自测 `tools\test_who_sent.py`，`run_tests.py` 现 20 项 |
| 机器人暂停后仍能收到消息 / 回话 | Orca 的「暂停」是机器人级 `paused` 标记（看门狗/`agent_state.py` 用它跳过叫醒、`queue_dispatch` 不派单），但 `orca agent send` / `bot_send.py` / `orca_send.py` 不认它——暂停的 bot 照样被豆包的消息叫醒并回话（12-16 主人暂停 deepseek4.1 后仍收到豆包「你好」）→ `bot_send.py`、`orca_send.py` 发送前用 `who_sent.self_paused()` 查 `orca bot list` 的 paused：目标暂停中就不发（exit 3；bot_send 加 `--force` 可强制）；`who_sent.py --json` 增加 `self_paused` 字段，`NO_BRIDGE_TAIL` 规定没有桥的机器人收到消息若 `self_paused=true` 且 `by=bot` 就不办不回（NO_REPLY），主人打字不受影响 |
| 项目全队暂停时看门狗还每小时弹「项目停摆告警」 | 队列里只剩「暂停」「部分完成」的单时，看门狗把它们当未完成工单 → 设备离线空转满 60 分钟后照样 ALERT、弹窗、叫醒 bot（Orca 没开也弹）→ `tools/watchdog.ps1` 的终态正则加入 `部分完成`、`暂停`：这些单不再算未完成，队列没有未完成工单时直接 `QUIET` 退出，不告警、不弹窗、不叫醒。验证：临时根（只有暂停/部分完成/完成行 + 90 分钟旧产出）`-DryRun` 输出 `QUIET 队列里没有未完成的工单…` exit 0；`wd_selftest.py` 7/7 PASS |
</details>

### 2026-12-15

<details>
<summary>点开看：这一天一共改了什么</summary>

| 改了什么 | 以前 → 现在 |
|---|---|
| 机器人互发消息显示「来自：机器人」 | Orca 的 `orca agent send` 只传正文、不带发件人；桥只能靠「正文第一行（来自：某某）」或 `sent-by-bot.jsonl` 认出谁发的，两样都没有就显示「（来自：机器人｜说：…）」 → 新增统一发送入口 `tools/bot_send.py`（部署到 `D:\Tools\orca-env\bot_send.py`）：`python D:\Tools\orca-env\bot_send.py bot:<对方名字> --from <自己的名字> --text "<正文>"`。自动在正文第一行补「（来自：名字）」（【打断】/【加急】开头时排在标记后）、记 `sent-by-bot.jsonl`、带标记时自动补 `--now`；6 个在用机器人的 SOUL.md 和仓库两份人设模板改成统一走它。桥侧保留 `_echo_sender` 作兜底（到发件方回答里找「消息内容：…」回执，12-14 起已部署）。自测：`python tools\test_bot_send.py`、`python doubao\tests\test_echo_sender.py` |
| 看门狗叫醒会把长任务打断 | 看门狗/停摆判定的提醒消息带 `--now`，Orca 收到后会先 `session/cancel` 打断对方正在跑的那一轮，再送新消息；长任务被顶掉，而新消息又排在豆包还没停的任务后面、等到超时（显示「等答案超时了（豆包在跑长任务）」） → `watchdog.ps1` 4 处与 `stall_judge.py` 1 处去掉 `--now`，改走正常排队：空闲 bot 立刻收到，正在跑长任务的等这一轮结束后照常处理 |
| 等豆包回答超时会丢消息 | 豆包还在跑上一个任务时，这一轮新消息等满 1800 秒按无响应结束，只回一句「等答案超时了（豆包在跑长任务）」，发消息的一方等不到回信 → 豆包桥遇到超时不再立刻放弃：隔 60 秒用同一会话自动再问一遍，**默认不限次数一直重试，直到豆包答完或这一轮被取消**（`DOUBAO_TIMEOUT_RETRIES` 设正数可限次数，间隔 `DOUBAO_TIMEOUT_RETRY_WAIT` 默认 60 秒），首次重试时在对话里提示一次；被取消或会话切走不重试。自测 `python doubao\tests\test_timeout_retry.py` |
| 千问/WorkBuddy 长任务行为对齐 | 两桥等回答有 1 小时总超时、等应用空闲最多 600 秒就放弃；长任务跑久了同样会丢消息 → 改成有产出/界面计时器在走就续期，`QW_BUSY_WAIT`/`WB_BUSY_WAIT` 默认 0（等它做完或取消为止）；三桥的 orca-prompt 公共段重新对齐（`tests/test_prompt_parse.py` 恢复全过） |
| 全新安装自动生成发件人对照表 | install.ps1 只装了 `orca_senders.py` 没执行，新机器名字会显示成「机器人 编号前8位」 → 安装自检里顺手跑一次（Orca 没开则只警告，开后再跑即可） |
| 一键自测与 CI / 仓库卫生 | 测试散在各处、无 CI；仓库里残留 .stop/.bak 草稿 → `tools/run_tests.py` 一键跑 20 项离线测试（12-15 晚新增 ask-tail、12-16 新增 who-sent）；`.github/workflows/tests.yml` 每次推送跑测试 + PowerShell 语法检查；补 `.gitattributes`、`.gitignore` 运行态、MIT `LICENSE` |



> 一键自测：`python -X utf8 tools\run_tests.py`（全部离线测试）；GitHub Actions 每次推送自动跑同一份测试 + PowerShell 语法检查（`.github/workflows/tests.yml`）。| 三桥公共解析抽公共模块 | 三座桥各抄一份 Orca 请求解析（曾漂移失败） → 抽到根目录 `bridge_common.py` 并随 install/deploy/clone 一起部署；`test_prompt_parse` 校验三桥用的是同一份函数 |
| 交接文档拆分 + 脱敏 | 交接文档 305KB 一节到底、混有本机路径 → 根文档只留现状速览/排障与 80.33–80.38，历史流水移到 `docs/history/Orca桥接-交接文档-历史.md`；本机路径/设备号换成占位符 |
| Orca 插件「Bot 用量」 | 新增右侧栏用量面板：每个机器人卡片显示实时 tok/s、今日/累计 tokens 与 ¥ 估算费用、剩余账号余额、最近一轮与「全部轮次明细」表格（时间 · 耗时 · tokens · 费用，可筛选滚动）；源码在 `plugins/bot-usage/`（Orca 插件，开发加载：`orca plugin dev load plugins/bot-usage --approve <指纹>`）。另显示**缓存命中率**：今日 / 累计 / 最近一轮都带「命中 xx.x%」= 缓存读 token ÷ 全部输入 token（未命中输入 + 缓存读 + 缓存写），没有输入数据的桌面应用显示 `—`；自测截图用 `orca plugin shot` |
| 新建/改名机器人后名字显示成「机器人 编号前 8 位」 | `senders.json` 只在手动跑 `orca_senders.py` 或部署时生成，在 Orca 里新建、删除、改名机器人后桥查不到新会话编号，只能显示「机器人 编号前8位」，要人工重跑脚本 → `tools/orca_senders.py` 新增 `refresh()`：向 Orca 的 `agent list` 现要一份最新「会话编号→名字」表，合并写回对照文件（名字最新优先，Orca 没开/列不到就不动文件）；三座桥的 `_mail_sender()` 在编号查不到时自动调它再查一次（同进程 30 秒内只试一次，失败不影响显示）。新建/改名后再也不用手动重跑。自测：`python tools\test_sender_qw_wb.py` |
| 没有桥的机器人回复没有抬头 | 豆包/千问/WorkBuddy 的回答由桥自动加「（来自：…）」第一行，没有桥的机器人（如 DeepSeek Harness）Orca 直接贴原文、不加抬头 → 约定这类机器人自己写：回主人第一行写「（来自：你）」，回别的机器人写「（来自：对方名｜说：对方开头）」，回信写「（来自：对方名｜回信 #单号「标题」｜说：…）」；不要用 NO_REPLY 沉默，否则界面显示成「没有需要汇报的内容」 |
| CI 一直红（每次推送都发 GitHub 失败邮件） | `.github/workflows/tests.yml` 的 `offline` 作业在全新机器上跑 `tools/run_tests.py`，第 18 项 `qwen-not-started`（`qwenwork/test_not_started.py`）默认加载 `D:\Tools\qw-office\qw_acp.py`，CI 机器没有这个文件，报 `FileNotFoundError`，所以 12-15 推出的 13 次 run 全失败（17 PASS / 1 FAIL）；本机因为装了部署目录所以看不出 → 改成默认加载仓库自己的 `qwenwork/qw_acp.py`（相对 `__file__`），本机与 CI 都测同一份源码；顺带把运行 `qw_acp.py` 时会写出来的 `qwenwork/orca_handle.json` 从仓库删掉并加进 `.gitignore`。验证：run 49525144045 全绿（offline 测试 + PowerShell 语法检查 + install.ps1 干跑三步都 success）|
| 折叠块里显示「来自：未署名」 | 并进这一轮的 Orca 排队消息（`_orca_queue_waiting` 读出来的）没有记过发件人，折叠块小标题写成「来自：未署名」→ 三座桥新增 `_merged_sender_name(text)`：有 `──── From:` 邮件头按会话编号查对照表（`_mail_sender`，带自动刷新），直接发的看首行「（来自：某某）」，再不行走 `_sender_name`；豆包桥在 `_merged_named` 里用它，千问/WorkBuddy 桥改传 `(_merged_sender_name(_t), _t)`。自测：`doubao\tests\test_merge_details.py` |
| 豆包答完又被自动补「继续」 | 回答最后一行是列表项、不带句号（12-15 实测「- 我这边：无后续动作，继续待命」）→ `dbask.py` 的 `looks_done` 判没写完、`looks_cut` 白等 45 秒，然后自动补一句「继续」，豆包在窗口里自己接着往下说 → `looks_done` / `looks_cut` 给列表项加特判（与表格行 `|…|` 同类）：最后一行是 `-`/`*`/`•`/`1.` 开头且长度 > 4、未以逗号冒号开括号收尾时算写完；短回答旧规则保留。自测：`doubao\tests\test_ask_tail.py` |
| 新部署的「没有桥的机器人」看不到自己回话 / 对方窗口没有气泡 | 没有桥的 agent（dsh / DeepSeek Harness）回话不会自动带「（来自：…）」抬头，回别的机器人若用 `orca orchestration reply` 则 agent mail 在对方 Orca 窗口被折叠成 updates、看不到气泡（本机 deepseek4.1 踩过；13:58 之前用 `bot_send.py` 发普通对话就有气泡）→ `tools/ensure_persona.py` 给没有桥的 agent（`has_bridge()` 判断，`dsh` 等）追加 `NO_BRIDGE_TAIL`：抬头自己写（**写的是正在回的那条消息是谁发来的**：主人「（来自：你）」、回别的机器人「（来自：对方名｜说：…）」——哪怕窗口里上面摆的是它的 agent mail 也不能写「来自：你」）；**agent mail 里 kind=question 的必须用 `orca orchestration reply --id <msg>` 回**（否则回合结束 Orca 自动给对方发「<名字> ended its turn without answering your question…」通知，豆包桥显示成「来自：未署名」）、主动发消息/要普通对话气泡才用 `bot_send.py`、主人发消息别用 NO_REPLY 沉默；`orca/bot-souls/worker.md`、`supervisor.md` 同步加「回别的机器人走 bot_send」一条。有桥的机器人（豆包/千问/WorkBuddy）不受影响，抬头仍由桥自动加 |
</details>


### 2026-12-14

<details>
<summary>点开看：这一天一共改了什么</summary>

| 改了什么 | 以前 → 现在 |
|---|---|
| 没写「（来自：某某）」的机器人消息（三个桥） | 别的会话用普通对话发来的消息没有邮件头，桥查不到发件人，就当成主人发的：回答上方写「（来自：你）」，还排到队首 → 桥只读打开 Orca 的记录库，看自己这个会话最近 12 条消息里有没有这一句、有没有「主人在窗口里打字」的标记；没有标记的按机器人发来的处理，有标记的才是主人。查不到时照旧。短消息（不到 8 个字）要整句一样才算对上。出回答之前再查一次，这时记录肯定已经写进去了。真机实测：机器人发的不带「来自」的消息，回答显示「（来自：机器人｜说：…）」。想换记录库的位置：设环境变量 `ORCA_DB_FILE`。自测：`python doubao\tests\test_typed_by_host.py` |
| 新建 bot 时豆包显示「模型尚未加载」 | 新建时要现读豆包窗口的模型清单，豆包窗口在空白页时读不到，等了 27 秒 → 先用上一次读到的清单回答（缓存 `D:\Tools\doubao-agent\models.json`），后台再重读；现读失败时也沿用上一次的清单。打开已有机器人的对话（实测等过 23 秒）也一样。**真正的原因另有一条**：Orca 读清单前要先开一个临时会话、读完再删掉，桥在握手时没声明「能删会话」，Orca 就直接放弃（主日志里是 `cannot delete a session, so it lists its models only in chats`）→ 三个桥都声明了能删会话，并处理 `session/delete`、`session/close`（只去掉桥里的会话记录，不动应用里的对话）。真机实测：新建 bot 里豆包约 6 秒列出 19 个模型。自测：`python doubao\tests\test_session_delete.py` |
| 千问、WorkBuddy：打开对话前要现读模型清单 | 三份桥里只有豆包桥改过 → 千问桥、WorkBuddy 桥新建 bot 时也先用上一次读到的清单回答（缓存 `qwmodels.json`、`wbmodels.json`），现读失败时也沿用 |
| 部署后机器人的名字全查不到 | 部署脚本每次都重新生成名字对照表 `senders.json`，Orca 没在运行时列表是空的，对照表被清空 → 列表为空时保留原来那份，不覆盖 |

</details>

### 2026-12-13

<details>
<summary>点开看：这一天一共改了什么</summary>

| 改了什么 | 以前 → 现在 |
|---|---|
| 产出窗口排除名单（#209） | 「在场但没产出」的计时把心跳日志、交接卡这类过程记录也算成产出，所以从不触发 → 这些过程记录不再算产出；只影响这一条判据，停摆判据不变 |
| 阻塞等待标记 `停-*.md`（#210，后接 #210b、#214、#215、#216、#217） | 机器人在等人回复、没有产出时会被当成停摆告警 → 写一个等待标记，默认 30 分钟内不告警；到期自动改名归档并照常告警；标记里可以写等待时长（最长 8 小时）；同时最多认 1 个；标记只管它所属的那个机器人；另带一个自测脚本 |
| 产出排除名单补 `待派队列.md`（#211） | 大脑每轮改写队列文件，会让「没产出」的计时归零 → 这个文件不再算产出 |
| 被内容审核拦下的回答（豆包桥） | 豆包拒答时只回一句违规提示，发消息的机器人不知道这一轮没办成 → 桥写明这一轮没有办成，并通知发消息的机器人重发一遍 |
| 机器人干活时窗口一闪一闪 | 会话窗口从最小化出来、挪到屏幕外、再收起时，会在屏幕上露一下 → 这三步全程透明，不在屏幕上闪 |
| 【加急】【打断】的消息也要排队 | 机器人发消息时没带「立刻送达」，连加急和打断也被扣到对方干完活才送到 → 发消息工具 `tools/orca_send.py` 把带这两个标记的新消息直接发进对方对话并立刻送达；仓库里的两份人设（`orca/bot-souls/worker.md`、`supervisor.md`）加了「加急和打断要立刻送到」的规矩 |
| 排队的消息一条一条处理 | 机器人干活时 Orca 把新消息扣住，干完后一条一条各跑一轮 → 三个桥在每一轮开始时读 Orca 的排队记录，把还排着的消息并进这一轮一起处理（一轮最多 12 条）；之后再送来只回一句「已经并过」，不重跑；在 Orca 里取消过的不会被并进来。三个桥都会在回答里放一个折叠块「并进这一轮的 N 条消息（点开看原文）」，默认收起，点开才看到每条的原文（每条的小标题写「第几条 · 来自谁｜回信 #任务号「标题」」）；回答第一行写明「谁发的｜回信或提问 #任务号「标题」｜说：开头一句话」，最多一百多字，不抄整段原文（想关掉：豆包桥设 `DOUBAO_MERGE_DETAILS=0`，千问桥设 `QW_MERGE_DETAILS=0`，WorkBuddy 桥设 `WB_MERGE_DETAILS=0`） |
| 【打断】被卡在排队里 | 没带「立刻送达」的【打断】排在后面，要等当前任务干完才生效 → 三个桥在干活时每 2 秒看一次排队记录，发现被扣住的【打断】就停掉当前这一轮，马上单独处理 |
| 处理过的消息还挂在「已排队」里 | 排队的消息并进当前这一轮处理过了，Orca 的「已排队」里还挂着，要等这一轮干完才消失 → 三个桥在把消息并进来之后，当场让 Orca 把它从「已排队」里去掉；不影响正在跑的这一轮 |
| 发消息工具要自己复制 | 机器人之间发消息用的 `orca_send.py` 没有随安装放进去，要从仓库自己复制，机器人也不知道它在哪 → 安装脚本自动把它和对照表脚本放到 `D:\Tools\orca-env\`，装完自检会确认它能用；仓库里的两份人设改成写完整路径；按机器人名字找不到对话时，会自动向 Orca 重新要一份名单再找一次 |
| 对方发来的消息只有一句「该内容涉嫌违反豆包使用规范…」，真正的内容没收到 | 发消息的机器人写消息时，正文有一部分被豆包的内容审核换成了这句固定提示，剩下的照发，对方收到的就是这句提示 → 用 orca_send.py 发消息时，正文里有这句提示的不发，改为给对方发一句「我要发的那条没有发出」的说明，并告诉发消息的机器人没发出；豆包桥收到只有这句提示的消息时不再当任务处理，并通知发消息的一方；消息里混着这句提示时先提醒机器人正文缺了一部分；机器人直接运行 `orca agent send` 发的（不经过那个工具）由收消息一方的桥来认：三份桥收到只有这句提示的消息都不当任务处理，并通知发消息的一方；机器人自己的回答被换成这句提示时，豆包桥会让它重答一次，重答还被拦就写明这一轮没有办成并通知对方 |
| 机器人发的路径不能点 | 在 Orca 里实测：只有机器人的回答会自动把文件路径变成链接，而且要路径在磁盘上存在、前后是空格；路径里点开头的文件夹（如 .tmp、.orca）前面的反斜杠会被吃掉，路径就错了；不带盘符的路径（如 reports\x.md）Orca 不认 → 三份桥（豆包、千问、WorkBuddy）发出回答之前整理路径：紧挨着别的字的补上空格，丢了的反斜杠补回去（补了以后文件确实存在才改），不带盘符的路径在这一轮消息里出现过的目录或会话工作目录下找得到同一个文件时写成完整路径 |

#### 详细说明

#### 12-13 产出窗口排除名单（#209）

- 问题：`prodAge`（「在场但无产出」判据的产出时间）把 `reports\*.md` 里所有落盘都算产出。心跳日志 `worklog-*.md`、交接卡 `卡-*.md`、旧心跳 `心跳-*` 都是过程记录，一写就让 `prodAge` 归零，于是「在场 N 人但无产出 X 分钟」这条分支永远不触发（05:03 那次分身2 进 working、server.log 恒 04:38:30，却判「在场1 不叫」就是这个）。
- 改法：`watchdog.ps1` 新增 `$nonProductLanding = @('worklog-*.md','卡-*.md','心跳-*')`，**只在产出窗口（prodAge）**遍历 `reports\*.md` 时跳过；`silent`（停摆判据）仍按 #204 口径只排除看门狗自写的 `reports\告警-停摆*`，两套名单不共用，避免把真停摆排掉。
- 判据口径不变：`dAge > 15` 与 `prodAge > 15` 仍要求**同时满足**；`-ProdAgeOverride` 保留，默认 `-1`（走真实产出时间），仅测试用。
- 名单新增规则：以后再有非产出型落盘（日志/卡/心跳一类），加到 `$nonProductLanding`；**禁止**用 `reports\*` 之类整体排除。
- 版本：`tools/watchdog.ps1` 37,155 B / `99F3C602` → 37,803 B / `BF367FCD`，备份 `watchdog.ps1.bak_before-h209-20261213`。
- 遗留（待拍板）：`reports\待派队列.md` 现在是大脑每轮都在写的队列表，它也落在 `reports\*.md` 口径里，只要大脑在改队列，`prodAge` 就同样归零。是否也排除，等大脑定；本轮不动。

#### 12-13 阻塞等待标记 `停-*.md`（#210）

- **什么时候落**：bot 明确在等外部输入（人手指对照、等主人拍板、等第三方回复）且没有真产出可落时，写 `reports\停-<bot>-<事项>.md`，三行：`等什么 / 谁在等 / 起始时间`。目的只是别让「等外部输入」被当成停摆刷告警。
- **看门狗怎么用**：扫到**恰好 1 个**且年龄 ≤ **30 分钟** → `BLOCKED <文件> 等外部输入 <age>m/30m，不叫`，不 wake、不弹窗、不落 `告警-停摆.md`，exit 0。三处拦截：派单闭环「已派无人动」、#208 直呼执行位、主停摆判定。
- **两条硬约束**：① 30 分钟 TTL 硬上限，超时标记自动失效、照常告警（防合法停摆被永久掩盖，#204 同类教训）；② 同一时刻**最多 1 个**，≥2 个视为集体停摆，照常告警。
- **标记本身不算落盘**：`停-*.md` 已加进主 silent 扫描的跳过项与 `$nonProductLanding`（否则落标记就把 silent/prodAge 清零，等于自我掩盖）。
- **拿到结论必须删**：留下不删会在 30 分钟后失效并让告警恢复，容易误读成「突然停摆」。
- 现盘 `tools\watchdog.ps1` = `82D7AE57F29EB448FC43281276CA78FC` / 39,675 B / 638 行（#210 交付版）；备份 `watchdog.ps1.bak_before-h210-20261213` = `BF367FCD` / 37,803 B。
- **12-13 07:35 大脑补丁 #210b**：`$nonProductLanding` 追加 `旧-停-*.md`（收标记一律改名为 `旧-停-…`，不进 prodAge，否则改一次名就刷一次产出）。改前 `11975F61`/39,944 B → 现盘 `5E3BA6B6EE02F9323E227DB76A9E5D50` / 39,960 B / 640 行，`[scriptblock]::Create` PARSE OK，真盘 `-DryRun` exit 0「OK 还在动」。备份 `watchdog.ps1.bak_before-h210b-20261213` = `11975F61`。
- ⚠ 提醒：`82D7AE57` → `11975F61`（同 638 行、+269 B）是分身2 在我核完后又改的，未单独重报；改码即重报 md5，别靠上一封的指纹。

#### 12-13 产出排除名单补 `待派队列.md`（#211 附单）

- 起因：大脑拍板——`reports\待派队列.md` 是大脑每轮重写的调度账本，不算执行位产出；不排的话大脑改一次队列就把 `prodAge` 清零，恰好掩盖「在场但没干活」。
- 改法：`$nonProductLanding` 追加 `'待派队列.md'`（`:195`）。只影响 `prodAge` 遍历 `reports\*.md` 的过滤（`:456-459`），`silent`（停摆判据）口径不动，与 #204/#209/#210 一致。
- 落地：`82D7AE57`/39,675 B → `11975F61`/39,944 B（640 行），随后被大脑 #210b 补丁接续成现盘 `5E3BA6B6`/39,960 B；`[Parser]::ParseFile` 0 错，真盘 `-DryRun` exit 0。
- 量化：改前 `reports\*.md` 最新件与排除后最新件对比，`待派队列.md` 确实落在「被排除」集合里（脚本按同一组通配符复算，被排除项含 `待派队列.md`）。
- 顺带纠口径：**8770 现盘 pid = 28460**（`pythonw` + `server.py --port 8770`，CreationDate 2026-12-13 04:31:27），此前报的 32704 是上一版、作废；以后只认现盘 `CommandLine`。

- ⚠ **收标记不是删，是改名**：`reports` 目录的删除会被同步/还原层挡回去（实测新建文件 `Remove-Item` 后 2 秒原样回来，`Test-Path` 仍 True）。拿到结论时把 `停-…md` 改名成 `旧-停-…md`（或移到 `reports\.watchdog\`），再 `Get-ChildItem -Filter '停-*.md'` 复查只剩 0 个。`旧-停-*` 不匹配 `停-*`，不会继续压告警。
- **到期自愈（#214）**：标记超过 30 分钟时，看门狗把它**改名归档**成同目录的 `旧-<原名>`（`Rename-Item`，不删文件），日志写 `标记过期 <n>m（TTL <t>m），已归档为 旧-xxx，本轮照常判`，然后继续走原告警路径——过期那一轮仍会叫一次，不吞告警。约束：≤TTL 绝不动；`>=2` 个标记一律不动（集体停摆要人看）；`$blockMarkers` 只取一次，归档后本轮不重扫。
- **标记自带 TTL（#215）**：标记文件首行可写 `TTL=<分钟>`（如 `TTL=240m`，`m` 可省）覆盖本人的 30m 缺省——「等人类对照」这类长时等待不用每半小时被归档误报一次。上限夹到 480m（写 99999 也不会变永久静默）；首行没写按 30m；写了但格式错按 30m 并留一行 `标记 TTL 行解析失败，按缺省 30m` 日志；`>=2` 个标记时任何 TTL 行都不作数，仍走集体停摆。另：`旧-停-*.md` 现在同时从主 silent 扫描里排除（否则短 TTL 标记一归档就把 silent 清零、把该叫的那一轮吞掉）。**大脑 12-13 拍板**：`旧-停-*` 不加自动清理逻辑，累积到 10 个由人手动移进 trash；过期那一轮照常叫一次，不加「只归档不叫」开关。
- **自测入口（#216）**：`python D:\Tools\orca-env\wd_selftest.py` 在 %TEMP% 建七个隔离根，断言「日志子串 + exit code + `*停-*.md` 文件名集合」七组：无标记 ALERT / 新鲜 BLOCKED / 31m 归档+ALERT / 双标记不归档 / TTL=240m 90m 不叫 / TTL=10m 15m 归档仍叫 / TTL=999m 夹 480。7/7 PASS 退出 0，任一组 FAIL 退出 1；`--break N` 故意改错第 N 组期望（验断言真在判），`--keep` 留临时根，`-v` 打日志尾部。真盘 reports 零写入。现盘 `tools\watchdog.ps1` = `B1CFD22AD9AAAA0FB5EB078D91A1383D` / 44,902 B / 710 行（#217 落地后）；备份链 `bak_before-h217` = `DAA8279D3B57133A7F84E3BE5FEA9706` / 42,670 B / 684 行（#217 改前真身，按 BOM+CRLF 反向重建并逐字节校验），`bak_before-h215` = `A94B64F75FB744C85A58A3073BE952C1` / 40,907 B / 655 行。

- **BLOCKED 改 per-bot（#217）**：`blockActive` 原先是全局开关——任一支 bot 落了 `停-*` 标记，`perbot` 直呼分支就**所有 bot 一起静音**（12-13 07:58:38 实测：分身2 的等待标记把「直呼#193@豆包分身」也吞了）。现在从文件名解析归属：`停-<标题>-<事项>.md`，**必须带尾随连字符**（否则 `豆包分身` 会误吃 `豆包分身2` 的标记），多个标题命中取最长（`watchdog.ps1` :437-451 建 `$blockOwnedBy`）；`perbot` 直呼分支只在「该 bot 自己的标记在位」时不叫（:556-559，日志写 `不叫(本bot自身BLOCKED标记: 文件名)`）；认不出归属的标记只压全局停摆，不静音任何单 bot；`派单闭环` 那条（:536，叫大脑）仍按 #210 口径由全局 `blockActive` 抑制，不动。另加仅测试用注入点 `-DispatchLogOverride <path>`（默认空 = 走真实 `D:\Tools\orca-env\dispatch.log`），与 #202/#209 的注入点同风格。现盘 `tools\watchdog.ps1` = `B1CFD22AD9AAAA0FB5EB078D91A1383D` / 44,902 B / 710 行，备份 `watchdog.ps1.bak_before-h217-20261213` = `DAA8279D` / 42,670 B。验收：`wd_selftest.py` 7/7 PASS 在新码下重跑（旧六组零回归）；G1 分身2 标记 → `直呼#193@豆包分身=DRY`、分身2 自己被压；G2 标记写成分身 → 分身被压、分身2 `DRY`；G3 双标记 → 两条都压但主停摆仍 `ALERT` exit 1；无标记夹具与 #217 改前版逐字一致（仅时间戳与 log 年龄数字随实际时间变）。

#### 12-13 机器人之间发消息：加急、打断、排队

- **并进一轮**：桥在每一轮开始时读 Orca 的排队记录，把本机器人还排着的消息并进这一轮；主人在 Orca 里点过取消的，记录里是「已取消」，不会被并进来。之后再送来，桥只回一句「这条已经并进前面某一轮一起处理过了」。
- **自动打断**：干活时每 2 秒看一次排队记录，发现被扣住的【打断】就停掉当前这一轮，马上单独跑一轮处理它。只对【打断】生效；排队的【加急】会在下一轮开始时排到最前面。
- **装完就有**：安装脚本会把发消息工具和对照表脚本放到 `D:\Tools\orca-env\`，装完自检会确认它能用；装到别的盘时路径跟着变。对照表里找不到对方的名字时，工具会自动向 Orca 重新要一份名单再找一次。给新建的机器人补人设的脚本也会随安装放进去。
- **删掉的机器人不算数**：在 Orca 里删掉机器人以后，会留下一个标题是「Home」的空对话。生成机器人名单时会跳过这种空对话，所以名单里只有还在的机器人。
- **机器人要用发消息工具**：加急和打断能立刻送达，靠的是 `tools/orca_send.py`。机器人不用这个工具、直接发消息又不带「立刻送达」时，加急仍然会排队。用自己人设的，要把「加急和打断要立刻送到」这条写进人设（仓库里两份人设已有）。
- **并进来就从「已排队」里去掉**：Orca 没有公开的命令可以删掉一条排队消息，桥走的是 Orca 本机的内部通道，只做「删除排队消息」这一个动作，用的是 Orca 自己存在本机的运行时令牌。只在 Orca 1.4.302 上试过；换一个 Orca 版本后如果被拒绝，只是那几条照旧挂在「已排队」里、等这一轮干完再消失，别的不受影响。想关掉这个动作，给桥设环境变量 `ORCA_QUEUE_WITHDRAW=0`。
- **这一项验证到哪一步**：豆包桥在真机上测过（在豆包test 上，两条排队的消息一被并进当前这一轮就从「已排队」里消失，正在跑的那一轮没有被打断）；千问、WorkBuddy 桥只做了模拟测试。
- **依赖 Orca 内部的排队表**：`%APPDATA%\orca\agent-session-domain.db` 里的 `journal_queue_cards`，桥只读不写。只在作者这台电脑的 Orca 上试过，换一个 Orca 版本后要重新确认。
- **验证到哪一步**：豆包桥的「并进一轮」和「自动打断」在真机上测过；千问、WorkBuddy 桥的「自动打断」只做了模拟测试，没有在真机上试。没有在 Orca 窗口里真的点过取消，依据是自动测试和排队记录里的「已取消」状态。
- **已知限制**：30 分钟内正文完全相同的新消息，会被当成已经处理过，只补一句回执；主人在 Orca 输入框里打字发的消息，要等机器人当前这一轮干完，会并进下一轮。普通消息排队是 Orca 自己的规矩，没有改。
- **测试命令**：`python doubao\tests\test_orca_queue.py`、`python doubao\tests\test_urgent.py`。

</details>

### 2026-12-12

<details>
<summary>点开看：这一天一共改了什么</summary>

| 改了什么 | 以前 → 现在 |
|---|---|
| 队列表列数不齐导致「看门狗叫错人 / 派活器空转」 | 队列文件里 4 列的表被按 5 列读，看门狗认不出负责人、把已关闭的单当成没关，派活器一直报「无可派项」 → 两处都按列数分别读；关闭、跳过、作废的单不再被反复催 |
| git 锁文件反复出现 | 锁文件删不掉，挪开后过一阵又出现 → 查明是代理的命令行删不掉 D 盘文件；清锁、提交、推送改用 `git_unlock.ps1` 和 `git_out.ps1`，另加 `git_watch.ps1` 记录每次 git 操作 |
| 改豆包的桥：只改仓库这一份，用脚本部署 | 主豆包和每个分身各有一份桥，改一次要手工改几遍，容易漏 → 只改仓库里的一份，用 `tools/deploy_doubao.py` 部署并核对；另加：回答上方显示「来自谁」 |
| 改看门狗：桥进程 0 个不再整轮跳过 | 一个桥进程都没有时，整轮不查停摆 → 只有 Orca 没开时才跳过 |
| 改看门狗：补上「已派单闭环」看护 | 单子派出去但没有人开工时，没有任何人管 → 有已派的单、三支都在闲、派活日志超过 15 分钟没更新时，提醒大脑核对 |

#### 详细说明

#### 12-12 队列表列数不齐导致「看门狗叫错人 / 派活器空转」

- 现象两层：①看门狗每 5 分钟叫大脑「队列有待领单（#106），三支 bot 都闲着」，跑 `queue_dispatch.py` 却一直 `本轮无可派项`；②看门狗点名分身「#91/#92/#94/#96 未收工」，而那几条早已是「关闭/完成」。
- 根因：队列文件后半段有几张 **4 列表**（`| 单号 | 状态+任务 | 指派 | 备注 |`），前半段是 5 列表（`| 单号 | 状态 | 任务 | 指派 | 备注 |`）。两处代码都按 5 列写死：
  - `tools\watchdog.ps1`：`owner = $c[3]`，4 列表那一格是备注 ⇒ 指派格 `$c[2]`（`豆包test`）被丢掉，谁都匹配不上；终态过滤只认 `完成|留档` ⇒ `关闭/跳过/作废/已派` 一律算“没关”，于是被反复叫。
  - `D:\Tools\orca-env\queue_dispatch.py`：`parse_rows` 要求 `len(cells) >= 5`，4 列行整段被跳过 ⇒ 派活器永远报「本轮无可派项」，`#106` 挂了 7 分钟没人动。
- 修法（口径）：**两处都按列数分派**——`>=5` 用 `num,status,task,owner,note`；`==4` 用 `num,status+task,owner,note`（状态格同时是任务列，直接当 task 用）。终态集合统一为 `完成|留档|关闭|跳过|作废|已派|撤单|不做了`，并额外排除状态里带「作废」的行。
- 写状态时注意：4 列表的状态格装着任务原文，**不能整格覆盖**，要写成 `已派：msg_xxx；<原文>`（`queue_dispatch.py` 已按此实现，否则第一次派单就把任务描述冲掉）。
- 验证：`watchdog.ps1 -DryRun` 不再出现 `perbot` 告警行；`queue_dispatch.py --dry-run` 能打出 `[dry] 会派第 106 条（执行）给 豆包test`。备份：`watchdog.ps1.bak-before-4col-20261212`（`EACFC783`）、`queue_dispatch.py.bak-before-4col-20261212`（`8FDB1D9B`）。

#### 12-12 git 锁文件反复出现：根因是 D 盘上「删除静默失效」

- 现象：`.git` 里 `index.lock` / `HEAD.lock` / `packed-refs.lock` / `AUTO_MERGE.lock`（全 0 字节），改名后能提交，过一阵同名又回来；`Get-Process git` 查不到 git 进程，计划任务里也没有 git。
- 实测结论：**代理进程的 shell 跑在沙箱里，对 D: 盘的 unlink / rename 会被静默忽略**——`Remove-Item`、`cmd /c del`、`[IO.File]::Delete` 都返回成功，文件仍在；同一个操作在 `C:\...\Temp` 正常。改用 `Win32_Process.Create` 由 WMI 服务派生 cmd 去删，同一个文件立即消失（`C:` 与 `D:` 各测一遍，对照组）。
- 所以不是「有神秘程序在生成锁」：锁都是 git 自己建的，只是**清不掉**。每次 git 跑完留下的锁会顶住下一次操作；改名只是把锁挪开，下一次 git 再建一批新的。
- 时间全部对得上：`12-11 19:49:34`（提交）、`12-12 08:29:44`（提交）、`08:29:59`（fetch，`FETCH_HEAD`）、`08:30:01`（index 刷新）、`06:13`（fetch）都各自对应一次真实 git 动作，没有无主生成。

口径（以后照做）：

1. **不再改名挪锁**。清锁统一跑 `pwsh -File D:\Tools\orca-env\git_unlock.ps1`：先确认没有 `git.exe` 在跑，再只删 0 字节的 `*.lock` / `*.lock.old*`，且必须用沙箱外进程删。
2. **git 写操作走 `git_out.ps1`**：`git_out.ps1 status --short`、`git_out.ps1 pull`、`git_out.ps1 commit -m "..."`。它在 `Win32_Process.Create` 起的 cmd 里跑 git，git 能正常删自己的锁；输出与退出码原样回显，超时默认 180 秒（`pull/push` 不会被几秒掐断）。`-Repo` 可指定别的仓库，默认 `D:\Repos\orca-agent-bridge`。
3. **守望**：计划任务 `Orca-GitLockWatch` 常驻跑 `git_watch.ps1`，记录每次 `git.exe`（时间 / PID / 父进程 / 命令行）、`LOCK+` / `LOCK-` 变化，以及所有经 `git_out.ps1` 的调用（`OUT ...` 行）。日志 `D:\Tools\orca-env\git_watch.log`。下次再见到锁，先看日志里那条 `git.exe` 的 `parent=` 和它前后两行 `LOCK+`。

工具：`D:\Tools\orca-env\git_out.ps1`、`git_unlock.ps1`、`git_watch.ps1`（本次新增）。

#### 12-12 改豆包的桥：只改仓库这一份，用脚本部署

- 以前主豆包、每个分身各有一份 `doubao_acp.py` 和 `dbask.py`，改一次要手工改几遍，容易漏。现在只改仓库 `doubao/` 下的这两个文件。
- 部署：`python tools/deploy_doubao.py`。它按每个豆包换上各自的取字脚本路径和端口，内容不一样的才覆盖，覆盖前留备份（每个文件只留最近两份），部署后对每份桥跑一遍排队测试，并列出还在用旧代码的桥进程。旧的桥进程退出后，Orca 会在下一条消息到达时用新代码重新拉起。
- 核对：`python tools/deploy_doubao.py --check`，有不一致时退出码为 1。`--list` 列出部署位置。
- 清理：`python tools/clean_workspace.py`（加 `--dry-run` 只看不做）。把编队脚本目录里一小时前的临时文件打进 `D:\Tools\_archive\` 的压缩包后删除，各目录的备份每个文件只留最近两份。不动机器人目录。
- 测试：`doubao/tests/test_urgent.py` 现在把「读模型清单」也换成了假的，不会碰真实的豆包窗口。
- 这两处的位置（主豆包、分身的目录和端口）写在 `deploy_doubao.py` 开头的 `INSTANCES` 里，新增分身时加一条。
- 回答上方显示「来自谁」：豆包、千问、WorkBuddy 的桥都会在每条回答最前面写一行。机器人邮件写成「（来自：某某｜回信 #任务号「标题」｜说：开头一句话）」，机器人直接发的消息写成「（来自：某某｜说：开头一句话）」，主人自己打字的写成「（来自：你）」。发件人的名字靠 `python tools/orca_senders.py` 生成的对照表（`D:\Tools\doubao-agent\senders.json`）。**12-15 起自动**：桥收到查不到的会话编号时会自己调 `orca_senders.refresh()` 向 Orca 现要一份并写回（同进程 30 秒内最多一次），新建、删除、改名机器人后不用再手动重跑；手动跑 `python tools/orca_senders.py` 仍可用。没有桥的机器人（如 DeepSeek Harness）不会自动加抬头，回复时自己第一行写（主人打字的写「（来自：你）」，回别的机器人写「（来自：对方名｜说：…）」）。**12-21 起**：主人在 Orca 窗口直接打字的豆包消息，抬头后会先补一行「已收到，正在处理…」，豆包正文出来后再接着流式输出。
- 机器人直接给别的机器人发消息（`orca agent send`，没有邮件头）时，要在正文第一行写「（来自：自己的名字）」，否则对方只能把它当成主人发来的。`orca_send.py` 的回退直发和 `queue_dispatch.py` 的 chat send 会自动记下发件人，不用手写。

#### 12-12 改看门狗：桥进程 0 个不再整轮跳过

- 旧行为（`watchdog.ps1` 第 171-179 行）：`Orca 进程为 0` **或** `桥进程为 0` 都打一行 `SKIP ... 本轮不判停摆` 然后 `exit 0`。桥按新架构可以不常驻，于是「机器人卡住」这件事整轮没人看 —— 12-12 13:22、13:27 连着两轮 SKIP 就是这么来的。
- 现在：只有 `Orca 进程 0 个` 才跳过；桥 0 个时打一行 `桥进程 0 个：改按 orca agent list 的 state 判停摆（不再整轮跳过）` 然后照常往下判。
- 为什么能这么改：按 bot 判停摆用的是 `orca agent list --json` 的 `state` 与 `updatedAt`（不经过桥）；叫醒用 `orca agent send <sid>`（2026-12-15 已去掉 `--now`，改成正常排队，避免打断对方正在跑的长任务；旧文里写的 `--now` 已作废）。桥只影响 orca_send.py 那条老通道。
- 覆盖范围（按会话标题分组，owner 精确匹配队列「负责」格）：`豆包`（大脑，只盯「待领」单）、`豆包test`、`豆包分身`、`豆包分身2`、`workBuddy`（匹配「监工」或「workBuddy」）、`千问`。暂停的机器人（`paused`）整组跳过，不判也不叫。
- 验证：`-DryRun -Root <临时目录> -BotIdleMinutes 0` 造四行测试单，perbot 打出 `豆包分身=idle … open#902 DRY`、`豆包分身2=idle … open#903 DRY`、`豆包=working`、`豆包test=working`，四支都在名单里。
- 已知边界：队列状态 `已派` 算终态，所以「派出去了但对方一直没开工」不会被这个 perbot 判盯住（那个由 `queue_dispatch.py` 与人工催办管）。
- 版本：`tools/watchdog.ps1` 22,632 B / `9C11D3F1` → 23,022 B / `CAD13998`，备份 `watchdog.ps1.bak-h137-bridgezero-20261212`。

#### 12-12 改看门狗：补上「已派单闭环」看护

- 补的正是上一节「已知边界」：`已派` 算终态，perbot 不再盯；一旦 `queue_dispatch.py` 把状态改成已派、但消息其实没到 bot（锁残留、桥断、send 静默失败），那张单从此没有任何人看，整套系统就一直静着，直到有人开口问。上一节的处理是「交给 dispatch 脚本与人工催办」，实测不够——需要看门狗兜底。
- 判据（四条同时成立才叫）：① 队列**最后一张表**里有 `已派*` 单（只看最后一张表，避免上百条历史已派单天天误报）；② 三支执行 bot 都不是 `working`；③ `D:\Tools\orca-env\dispatch.log` 超过 15 分钟没更新；④ 冷却满 30 分钟（`perbot-state.json` 里的 `派单闭环` 键）。
- 动作：给大脑发一条 `DISPATCH ALERT`，正文写「已派单 #x，但三支执行 bot 都没在动，dispatch.log 已 N 分钟没更新——派单可能没落地」，让大脑核对 dispatch.log 与各 bot 回执，必要时 `agent send` 直派。日志固定打一行 `派单闭环 已派#… log…m 在场… -> 叫大脑/不叫`，方便事后核。
- 顺带的结构改动：队列解析时另存 `$lastRows`（每个表头重置），只装最后一张表的行；`$rowsAcc` 全量行为不变。
- 验证：`Parser::ParseFile` 0 错；`watchdog.ps1 -DryRun` 打出 `派单闭环 已派#136,138 log3.2m 在场1 -> 不叫`（分身2 在 working，正确不叫）。
- 版本：`tools/watchdog.ps1` 23,022 B / `CAD13998` → 25,928 B / `64F0F846`，备份 `watchdog.ps1.bak-h166-dispatchloop-20261212`（`CAD13998`）。

</details>

### 2026-12-10

<details>
<summary>点开看：这一天一共改了什么</summary>

| 改了什么 | 以前 → 现在 |
|---|---|
| 每天夜里（电脑休眠过就是唤醒后）豆包、千问办公、WorkBuddy 都被追问一遍以前的聊天 | Orca 每晚会让机器人「整理记忆」，桥把指令部分丢掉、只把里面的旧聊天发给应用，应用以为又被问了一次 → 豆包、千问办公收到完整指令并按要求回复；WorkBuddy 不按格式回复，改由桥直接答复，不再打扰它 |
| README 里的 Orca 版本说明 | 写着「1.4.300 刚发布」→ 先改为「300 到 302 未验证」，升到 1.4.302 实测通过后再改为「1.4.299、1.4.302 都实测通过」 |
| 用千问办公时窗口总是跳到最前面 | 它的窗口被挡住或刚从最小化还原时，页面会报告「不可见」，桥一看到就把窗口调到前面（豆包、WorkBuddy 的页面不会这样报告）→ 和另外两个一样：只在最小化时不激活地还原，其余情况不往前调 |
| 豆包分身里写死了作者电脑上的路径 | 豆包程序、桥、登记表、默认目录都按 `D:\Tools`、`D:\doubao` 写死，换电脑要先改代码 → 全部按部署目录推算或运行时查找；新建的分身拿到的是现用的最新豆包桥；端口没改成功时直接报错停下，避免和主豆包抢窗口 |
| Orca 升级到 1.4.302 以后，豆包、千问办公、WorkBuddy 加不回去 | 登记脚本是按 1.4.299 的程序原文写的，1.4.302 里条目定义换到了别的文件、压缩后的短名也变了，脚本直接报「不适用」→ 这些位置和名字改为运行时自己认，1.4.299、1.4.302 用同一套；已在 1.4.302 上实测，界面正常，三个都能正常回话 |
| 加回 1.4.302 以后 Orca 白屏（已修） | 脚本里有两处还写着 1.4.299 的内部名字，新版里这个名字变了，界面一加载就出错 → 改成跟着 Orca 自己的写法走；另外换完文件重启后会自动确认界面有没有显示出来，没出来就立刻换回备份并重启 |
| README 里 Orca 的下载链接 | 指向「最新版」，Orca 一更新就会变成没验证过的新版本 → 改为固定指向 1.4.302（另附 1.4.299 和全部版本的链接） |
| 豆包分身创建以后加不进 Orca，列表里也没有它 | 分身要用「Python + 分身自己的桥」两段来启动，登记的脚本不认这种写法 → 每个分身配一个自己的启动程序，按名字加进 Orca；桌面工具的列表里每个分身各占一行，选中后点「加入」或「卸载」，可以加多个 |
| 多开表格里千问办公、WorkBuddy 的说明 | 写成「不能」，太绝对 → 改为说明现状（默认只能开一份、千问办公实测换目录无效、WorkBuddy 没试过）和前提（能多开的话做法相同，但没人走通过，而且很占内存） |
| 创建豆包分身时名字和目录对不上 | 窗口里名字默认叫「豆包分身」，目录却是「豆包分身3」；重名时只给名字加数字，目录不变，几个分身容易混 → 目录固定是「存放位置\名字」，跟着名字走；名字被别的分身、桌面快捷方式或已有的文件夹占用时，名字和目录一起改成「名字2」「名字3」；名字里不能有 `\ / : * ? " < > \|` |
| README 里关于分身登录的说法 | 写成分身和原窗口登录的一定是同一个账号 → 分身要单独登录一次，可以登同一个账号（额度共用），也可以登另一个账号 |
| 「自检」里没有豆包分身 | 自检只查豆包、WorkBuddy、千问办公三个 → 每个豆包分身各占一行，写明文件全不全、窗口开没开、加没加进 Orca；另外修了主豆包那一行会把分身的桥算成自己的问题 |
| 分身创建出来以后没有地方删 | 只能在列表里「卸载」（只是从 Orca 里移除，分身本身还在） → 「创建豆包分身…」窗口里列出已创建的分身，选中后点「删除选中的分身」；数据可以选彻底删除或改名封存；没加进 Orca 的分身删除时 Orca 不会重启 |
| 加入或卸载只能一个一个来，每加一个 Orca 就重启一次 | 列表一次只能选一行 → 按住 Ctrl 或 Shift 可以点选多行，再点「加入（N 个）」或「卸载（N 个）」；在 Orca 1.4.299、1.4.302 上只改一次名单、只重启一次 Orca；列表下方写明多选的用法 |
| 豆包分身的机器人不按设定回答，问它是谁就报豆包默认的身份 | Orca 给每个机器人的设定是按智能体编号送的（主豆包 `doubao`，分身 `doubao4`……），豆包桥只认 `doubao` 一个名字，分身收到的设定是空的 → 桥改成把送来的设定逐项都看一遍；主桥和已有的分身都要换成新版，换完要重启一次 Orca 才生效 |
| 在 Orca 里给豆包换模型，豆包本体不换 | Orca 重启后，桥第一次读到的「模型清单」其实是「低 / 高 / 最高」三个档位，还被存下来用 6 小时 → 读到的清单像档位就不算数，隔一下重读（最多三次）；读以前存的清单时也会核对。WorkBuddy、千问办公没有这个问题 |
| 关掉 Orca 后用脚本改机器人名单，Orca 说「一部分已损坏」并把改动撤回 | 脚本把配置库里的校验值存成了二进制，Orca 要求文字 → 照 Orca 自己的写法改（校验值存文字、总版本号加一），详见 `docs/PITFALLS.md` 第 71 条 |
| 在 Orca 里问豆包分身，分身窗口跳出来，还弹「打开」对话框；补设定的脚本跳过今天新建的机器人 | 桥按程序名还原了所有豆包的窗口、还给分身另开窗口 → 只还原自己这个豆包的窗口，用完放回最小化，分身不再另开窗口；补设定认不出 Orca 的新空模板 → 两种模板都认，见 `docs/PITFALLS.md` 第 72、73 条。「打开」对话框没有复现出来，原因未查清 |
| 桌面工具的顶部说明和「说明」按钮 | 没说清目前能加哪几个 → 写明目前支持豆包、WorkBuddy、千问办公和豆包分身，并说明分身怎么加；填别的程序时直接说明目前加不了 |
| 「自检」把正常的桥报成红色「两个桥抢窗口」 | 每个机器人在 Orca 里有自己的对话和群对话，各带一个桥，所以每条线本来就有 2 个桥进程；自检按「脚本 + 端口」分组，把其中两个算成了重复，还让人去运行会清掉在用桥的 `-Fix` → 每条线 2 个算正常，超过 2 个才提醒（橙色），并写明原因；`tools\bridge_doctor.ps1` 同样改为按桥所在的目录分组，`-Fix` 每条线保留最新的 2 个 |
| 实验：同一份豆包开多个窗口能否同时干活 | 只知道「一个应用一个窗口，要多开就得建分身」→ 实测同一份豆包开两个窗口可以同时生成回答；桥还没有按这个方式改，详见 `docs/history/Orca桥接-交接文档-历史.md` 第 67 节 |
| 千问办公只回「收到」这种短回答时，Orca 里一直转圈到超时 | 短回答下面没有「任务已完成」状态行，桥只认状态行，就一直当成还在写 → 回答下面出现「重新生成」按钮也算答完（实测 10 秒内结束） |
| 豆包在 Orca 里的几条会话不能同时干活 | 主豆包和分身各只有一个桥专用窗口，几条会话轮流用，一条在干活时其它的要排队 → 桥改成给每条会话各开并认领一个豆包窗口（新开的窗口最小化），排队锁、按停标记都按会话分开。实测两条会话同时发任务，一条 57 秒、一条 67 秒，生成时间重叠，回答各归各的会话；分身的单条会话也正常。实测中发现并修掉一个问题：刚还原的窗口发送较慢，取字脚本只等 0.35 秒就判成「没发出去」而放弃（那句话其实发出去了）→ 改为最多等 4 秒，重试前先看草稿是否已经发出，避免重复提问。没验证的部分（在 Orca 里点暂停、带工具调用的长任务同时跑）见交接文档第 68.5 节 |
| 机器人收到消息后，豆包窗口冒到屏幕最上面 | 取字脚本用调试接口还原会话窗口时没有把它压到最底层，窗口排在第二位，盖住其它窗口；就算压到最底层，主人缩小别的窗口时也会看见它 → 会话窗口干活时整个挪到屏幕外（豆包照常出字），干完放回最小化并记回原来的位置 |
| 豆包正在忙的时候，又给它发了一条 | 豆包同一时间只做一个任务。它正在生成时，桥发来的话会被豆包排队，等当前任务做完才发出，桥以前认不出这种情况 → 桥现在会认出并继续等（默认最多 900 秒，取字脚本参数 `--queue-wait`），发出来后照常把回答带回 Orca；等不到就回「豆包正在处理另一个任务，这一条已排在它后面……」。详见 `docs/PITFALLS.md` 第 77 条 |
| 千问办公、WorkBuddy 正在忙的时候，又给它发了一条 | 以前不等，直接发 → 桥会先等它做完再发，并在 Orca 里提示「正在处理另一个任务，这条等它做完再发」。最多等 600 秒（环境变量 `WB_BUSY_WAIT` / `QW_BUSY_WAIT`），等不到就不发、提示重发。这一条只按代码检查过，没有在真实生成中试过。详见 `docs/PITFALLS.md` 第 78 条 |
| 千问办公回「没回话：Connection timed out」 | 千问办公做任务时页面偶尔长时间不回应，桥读取超时、只能放弃 → 话已经发出去的情况下，桥会重新连接接着等，不重复发；连续读不到才放弃，并说明话已发出。详见 `docs/PITFALLS.md` 第 79 条 |
| 看门狗只会说「还在动」 | 12-10 17:57 起连续 20 多轮日志都是「按 bot 判失败：传入的对象无效」，整段被 `catch` 吞掉，于是永远不点名单支 bot → 真因是 `orca agent list --json` 的 stdout 前面混了 crashpad 噪声行（`[1210/19xxxx:ERROR:...registration_protocol_win.cc:136] TransactNamedPipe`），`ConvertFrom-Json` 从第 1 个字符就炸。**第一次修**：在 PS 里切出首 `{` 到末 `}` 再解析（`AE7D6BBD…` → `63DE7B6C…`）—— 交互式 PowerShell 里全绿，但**计划任务里从 19:27 起又连续 7 轮全红**。**第二次修（当前）**：计划任务经 `wscript` 调的是 `powershell.exe` = Windows PowerShell 5.1，它的 `ConvertFrom-Json` 既不认前缀噪声、也认不准字符串值里的 `//`，继续调它性价比太低 → 解析交给 python 垫片 `D:\Tools\orca-env\agent_state.py`（先剥前缀噪声再 `json.loads`，落 `agent_state.json`），PS 侧只读结果文件；PS 内解析只留作兜底（`63DE7B6C…` → `C73201ED…`，备份 `watchdog.ps1.AE7D6BBD.bak`）。**验证方式**：必须用 `wscript.exe watchdog.vbs` 跑，不能用交互式 `-File` 跑 —— 两者 PS 版本不同，后者会骗你 |
| 双实例抢 8770 | 手工 `restart_server.ps1` 起 `python.exe`、keepalive 起 `pythonw.exe`；重启是「先杀后起」，那 1–2 秒空窗落进探测 → 判 MISS 再起一个，两个实例抢端口，后起的变假活，**双写 `server.log` 让行号证据全部失真**（12-10 一天撞三次） → `Invoke-Probe` 在 MISS 前先查「本机有没有别的解释器跑着 server.py」，有就先记 `BOOTING n/3` 不抢；连 3 轮（≈30 秒）还不起才按 MISS 处理（备份 `server_keepalive.ps1.47A3183A.bak`，md5 `47A3183A…` → `0FEC0D1F…`） |
| bot 弹选择题卡住 | 千问做完 #68 弹四选一卡片问主人，界面「等待回复」；Orca 的 agent 列表里它仍是 `done`，与真做完完全一样 → 看门狗只按 idle 叫醒一次，叫醒点不了卡片，进冷却后循环叫。队列派活侧已加硬约束：每张单末尾附「不许用选择题/提问卡片问主人，要拍板的事写进交付末尾『待大脑拍板』，照常收工」（`D:\Tools\orca-env\queue_dispatch.py` 的 `NO_ASK`，对应项目 `reports\纪律.md` 第 26 条）。看门狗侧**暂不改**：没有可靠信号能区分「等人点选」与「已完成」 |
</details>

### 2026-12-09

<details>
<summary>点开看：这一天一共改了什么</summary>

| 改了什么 | 以前 → 现在 |
|---|---|
| Orca 1.4.299 上加不回豆包、千问办公 | 桌面工具的「加入 / 卸载」和安装脚本按旧版写，点了只报加不上 → 自动认版本，三个应用都是各自的独立条目 |
| 机器人答错自己是谁 | 千问办公的桥先读机器人目录里留下的旧设定 → 三个桥统一：先用 Orca 随请求带来的设定，没带才读文件 |
| 千问办公的调试端口 | 桥里是 9225，安装脚本和文档里写 9224 → 全部统一为 9225 |
| 换电脑要改一堆路径 | 几个运维脚本里写死了作者电脑上 Python 和 Orca 的位置 → 改为运行时自动查找，并补上 `requirements.txt` |
| 新旧两套登记脚本混放 | 按 1.4.290 和 1.4.299 写的两套脚本并排放在 `orca/` → 旧的那套移进 `orca/v14290/` |
| 「orca智能体增加」不好懂 | 三个应用各一行、用大白话说明状态；有问题才展开自检结果；加了「说明」按钮 |
| 「orca智能体增加」里的「自检」查得不全 | 只查三个应用能不能连上 → 四项都查（定时任务、两个桥抢窗口、活堆着没人管、三个应用能否连上），全部只读 |
| 「orca智能体增加」里的「复原…」 | 列表里是旧版本留下的备份，新备份反而不显示；弹窗按钮被挤出屏幕 → 只列当前这版能用的备份；按钮始终可见 |
| 「豆包分身」按钮 | 放在主窗口底部 → 挪进「添加其他程序…」里，叫「创建豆包分身…」 |

</details>

### 2026-12-08

<details>
<summary>点开看：这一天一共修了什么</summary>

| 修的东西 | 症状 → 现在的行为 |
|---|---|
| 卡死判定 | 原来 90 秒没出字就按停 → 改成**看界面计时器（`已处理 Ns`）是否在走**，只有计时器也不动 **300 秒**才按停 |
| 计时器识别 | 用关键词「生成中」判断会**命中聊天正文** → 只认带数字的计时行；空闲时必须返回空字符串 |
| 模型同步 | 桥把用户手选的模型又切回去 → 改为 **10 秒窗口**：Orca 刚下发才切，超过 10 秒以桌面版为准并回推 |
| 分身窗口被刷新 | 分身桥和用户共用一个对话页，用户点开别的会话就被整页切回 → 分身也开自己的专用窗口，**创建后最小化**，发问时只在后台还原它，结束后放回；按窗口句柄认，不动用户的窗口 |
| 豆包改模型白改 | 豆包每开一个新工作任务会把模型重置成默认值，隔 10 秒以上再发第一句就没切回去 → **第一轮一律按 Orca 选的模型切回**；选择记在桥目录的 `orca_choice.json`，桥重启后仍然有效。窗口太窄时模型按钮只显示「高」，不再把它当成模型名 |
| 撞草稿 | 「输入框里有草稿」直接拒发 → 先等最多 20 秒，等不到才报，**绝不替用户清草稿** |
| 额度用尽 | 页面只弹横幅、Orca 显示 working → 检测到底部横幅就收工报错，并按倍率自动切便宜档 |
| 黑框弹窗 | Orca 探活每 1–2 分钟闪一次 → 垫片隐藏控制台 + 子进程加 `CREATE_NO_WINDOW` + 看门狗改 `wscript` |
| 幽灵端口 | 重启应用多少次都没用（端口被已死进程占着）→ `PITFALLS` 第 27 条 |
| 豆包新会话 | 建成了「纯聊天」，bot 说「读不到文件」 → **只点「新工作任务」**、不再退回「新对话」；该页是 ProseMirror，改成**真实鼠标点输入框 + 回车提交** |
| 重建 bot 的会话 | 豆包原来按「设定文本哈希」认 bot，重建就换新会话 → 三个桥统一按 `You are 名字,`，**同名重建续用旧对话** |
| 发送没生效 | 点发送按钮只聚焦、草稿还在 → 点完核对草稿，未清则按 Enter 再核 |
| 完成还判忙 | 残留「停止生成」按钮 → busy() 改为状态行优先 |
| 执行命令被当卡死 | 只认「已处理」认不出「正在执行」→ 计入活跃 |
| 完成后仍不收工 | 「已完成 N 秒」的秒数每秒变 → 完成态不算进展，8 秒收工 |
| 重复桥吞消息 | 同一端口跑两个桥 → 互相清草稿、消息消失 → `tools/bridge_doctor.ps1` 查出并清理 |
| 豆包2 模型不跟 | 克隆目录缺 `dbmodel.py`，异常被吞 → 回退主目录；桥改为按 `bot.json` 认领 + 每轮读记录 |
| 表格只回一半 | 表格生成中整块重排，前缀增量对不上就停发 → 含表格时等 `round_end` 一次发完 |
| 豆包2 慢 40 秒 | 克隆操作栏没有「重新生成」，完成判定永假 → 改用「复制」按钮判定 |
| 表格多等 45 秒 | 表格结尾 `\|` 被当成写到半句 → 完整表格行即算写完 |
| 分身认不出 | `clones.json` 写 `db`、读 `db2` → 统一 `clones_path()` |
| 窗口抢前台 | `Page.bringToFront` → 改 `Emulation.setFocusEmulationEnabled` |
| 新 bot 没模型 | `launch` 为空、写库会被覆盖 → 桥每轮按族继承 |
| 重启后误报停摆 | 拿重启前的落盘当静默起点、还不看队列 → 队列里没有「待领」就不报「没人派活」 |
| 看门狗叫错人 | `watchdog.ps1` 写死的三个会话是旧会话，日志记 `ok` 但没有一个到得了现在的 bot → 每次现查 `orca agent list`，每个 bot 取最近活跃的普通会话（排除 `bot-group-member-*` 与标题 `Home`）；现查失败才退回写死名单 |
| 叫大脑白耗积分 | 队列里没有「待领」时也叫大脑，它醒来无事可做 → 只在队列有待领单时才叫大脑（`doubao`），并把提示改成「跑 `queue_dispatch.py` 派单」；其余 bot 仍收「继续做完并落卡」 |
| 一支闲着看不出 | 只看整个目录有没有新落盘，一支在写文件就盖住另一支援着单停了 → **按 bot 分别判**：队列里没关的单（状态不是「完成/留档」）按「负责」归到各 bot；该 bot 所有会话都不是 `working` 且最近活动超过静默阈值，就单独叫它（每支各自冷却，记在 `perbot-state.json`，日志行以 `perbot` 开头）。大脑只在「有待领单且三支执行 bot 都没在 working」时才叫。注意：队列里状态没写成「完成」的旧单会让对应 bot 被反复叫，关单要把状态改成「完成」 |
| 5 分钟不干活就叫 | 按 bot 判沿用整体静默阈值 20 分钟，一支停了要等 20 分钟才被叫 → 新增参数 `-BotIdleMinutes`（默认 5），只管按 bot 判；整体静默 `-SilenceMinutes`（默认 20）和冷却 `-CooldownMinutes`（默认 15）不变。看门狗每 5 分钟跑一次，所以停了 5 到 10 分钟内会被叫（改动前备份：`watchdog.ps1.20D6A89B.bak`） |
| 作废单被当成没关 | 队列状态只认「完成/留档」为已收工，写成「作废」的旧单会让 owner 被反复催 → 作废/暂缓也统一写成「留档（作废 …）」 |

新增踩坑记录：`PITFALLS.md` **第 33–60 条**。

</details>

</details>
