# orca-agent-bridge

把 **豆包（Doubao 桌面版）**、**WorkBuddy（CodeBuddy 桌面版）** 和 **千问办公（QwenWork 桌面版）** 接成 [Orca](https://github.com/) 里的原生聊天智能体。

这几个应用都没有可用的本地 API：豆包没有对外 API，WorkBuddy 的 CLI 需要云端凭证校验（当前服务端 504，无法通过），千问办公自带的 `qwenwork` 命令只是管理工具。所以这套桥的路线是 **不开 API、不碰 key、直接 CDP 驱动已经登录好的桌面窗口**，再用 ACP（Agent Client Protocol）把它包装成 Orca 认识的 agent。

```
Orca  ──stdio ndJSON(ACP)──▶  *_acp.py  ──CDP(127.0.0.1)──▶  桌面版窗口
                                  │
                                  └── 驱动脚本：填字 → 点发送 → 等落定 → 取答案
```

## 目录

| 目录 | 内容 |
| --- | --- |
| `install.cmd` | 一键入口：双击或 CMD 里跑，内部调用系统自带 PowerShell |
| `install.ps1` | 一键安装 / 修复 / 体检（`-DryRun` `-Doctor` `-SkipOrca`） |
| `doubao/` | 豆包桥：ACP 服务、CDP 问答器、模型切换器、C# stdio 垫片 |
| `workbuddy/` | WorkBuddy 桥：ACP 服务（本地 CDP 模式 + 旧 HTTP 网关模式）、CDP 问答器、模型切换器 |
| `qwenwork/` | 千问办公桥：ACP 服务、CDP 问答器、C# stdio 垫片、给快捷方式加调试端口的脚本 |
| `orca/` | Orca 侧的一组脚本。`agent_adder.py` 是桌面工具「orca智能体增加」（扫描、安装、加入、复原），`backups.py` 管备份的自动清理和复原，`restore_chain.py` / `add_agent.py` / `inject_agent.py` 负责把智能体加进 Orca，其余是解包、打补丁、重打包 |
| `tools/` | 冒烟与校验（`smoke_bridge.py`、`verify_inject_doubao.py`），运行期工具：`inbox-post.ps1`（任务落盘 + 群消息模板）、`bridge-doctor.ps1`（三个桥一键体检）、`orca_send.py`（用本侧桥的会话身份发/回 orchestration 消息） |
| `docs/` | 架构说明、踩坑记录、`群聊投递口径.md`（多 bot 协作怎么派活），以及给新应用写桥的 `接入新应用指南.md` |

## 三个桥的能力对照

| | 豆包 | WorkBuddy | 千问办公 |
| --- | --- | --- | --- |
| 传输 | stdio ACP | stdio ACP | stdio ACP |
| 驱动方式 | CDP 9222 | CDP 9223 | CDP 9224 |
| 模型下拉 | 18 个 | 19 个（含「快速/均衡/极致」三档） | 15 个（标准、高级 + 13 个指定模型，名字后带积分消耗） |

> 模型数量以**应用界面实际显示**为准：12-06 实测豆包 18、WorkBuddy 22、千问 15，应用更新后会变；桥每次都现读界面，不写死。
| 推理强度 | 5 档（低/中/高/极高/最高） | 无（该应用没有这个维度） | 无（该应用没有这个维度） |
| 切模型是否真的生效 | 是（写回应用） | 是（写回应用） | 是（在应用的模型菜单里点选） |
| 权限模式 | 每次询问 / 完全访问 | 每次询问 / 完全访问 | 每次询问 / 完全访问 |
| 没带调试端口时 | 手动用带端口的脚本启动 | 直接启动即可 | 桥自动关掉重开；快捷方式可改成自带端口 |

## 安装

分两步：第 1 步装桥接程序（一条命令），第 2 步用桌面工具把智能体加进 Orca。

### 第 1 步：安装桥接和垫片（一条命令）

在 **CMD 或 PowerShell** 里都行，也可以直接双击 `install.cmd`：

```bat
git clone https://github.com/1404531344/orca-agent-bridge.git
cd orca-agent-bridge
install.cmd
```

> 必须**分三行**执行（不是一行）。`install.cmd` 会自己调用系统自带的 Windows PowerShell 5.1，不需要装 PowerShell 7，也不需要改执行策略。

就这样。脚本会自己做完下面这些事，并且是幂等的——重跑只补没做的部分：

| 阶段 | 做什么 |
| --- | --- |
| 探测 | Python / Node / csc / Orca / 豆包 / WorkBuddy / 千问办公 的实际路径 |
| 部署 | 把三个应用和桌面工具要用的脚本按实际路径改写后放到部署目录（默认 `D:\Tools`，可用 `-DeployRoot` 换），下面是 `doubao-agent`、`db\v2`、`wb-agent`、`wb`、`qw-office`、`orca` |
| 垫片 | 编译 `doubao.exe`、`codebuddy.exe`、`qwenwork.exe` 到 `%APPDATA%\npm`，并生成 `codebuddy.cmd`、`qwenwork.cmd` |
| 参数 | 设 `WORKBUDDY_REMOTE_DEBUGGING_PORT=9223` 并广播环境块变更 |
| 补丁 | 解包 Orca 的 `app.asar` → 打补丁 → 重打包 → 修 unpacked 头 → 重启 Orca |
| 快捷方式 | 在桌面创建「orca智能体增加」（已经有了就不动） |
| 自检 | 探 9222 / 9223、跑三个桥的 `--version` |

常用开关（跟在 `install.cmd` 后面）：

```bat
install.cmd -DryRun       rem 只报告要做什么，不落盘、不杀进程
install.cmd -Doctor       rem 只体检
install.cmd -SkipOrca     rem 不碰 Orca（只装桥和垫片）
install.cmd -NoRestart    rem 打完补丁不自动重启 Orca
install.cmd -DeployRoot E:\Tools   rem 换部署位置
```

想直接用 PowerShell 调也可以（5.1 及以上）：

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -DryRun
```

补丁是按**内容特征**定位的，不依赖 Orca 文件名里的哈希，所以 Orca 小版本升级后直接重跑即可；大版本若改写了锚点，脚本会报 `[FAIL]` 且**不动** Orca，不会留下半截状态。

> **Orca 重装或升级以后**：下拉框里的豆包、千问办公会消失，机器人和聊天记录不受影响。找回它们分两步：先重新运行一次 `install.cmd`，再打开桌面工具「orca智能体增加」，显示「不在 Orca 里」的各点一次「加入 / 卸载」。这条流程是按升级的情况写的，还没有遇到过真实的 Orca 升级，没有实测过。

### 第 2 步：把智能体加进 Orca —— 桌面工具「orca智能体增加」

桥接装好以后，智能体出现在 Orca 下拉框里、Orca 重装或升级后把它们找回来、出了问题复原，都只用这一个工具，不需要再敲命令。

**打开方式**：双击桌面上的「orca智能体增加」，这个图标由 `install.cmd` 自动创建。桌面上没有时，在仓库目录里执行一次下面的命令就会创建（需要 Python 3，安装时勾选 tcl/tk）：

```powershell
powershell -ExecutionPolicy Bypass -File .\orca\make_desktop_shortcut.ps1
```

也可以不开窗口，直接在命令行里扫描：`python orca\agent_adder.py --scan`。

| 在工具里做什么 | 结果 |
| --- | --- |
| 路径留空，点「扫描」 | 列出豆包、WorkBuddy、千问办公的状态（Orca 自带的 Claude、Codex 等不列） |
| 豆包或千问办公显示「不在 Orca 里」，选中它点「加入 / 卸载」 | 把它加进下拉框，Orca 会自动重启。每个智能体都是单独加入的，先加哪个都可以，不要求先有豆包 |
| 填一个程序的路径再扫描 | 认得出豆包、WorkBuddy、千问办公；别的程序会试一次 ACP 握手 |
| 扫描结果显示「支持 ACP，未加入 Orca」，点「加入 / 卸载」 | 确认后把它加进下拉框，Orca 会自动重启。「显示名」不填就用文件名 |
| 选中一个已经在 Orca 里的后加智能体（豆包、千问办公等），点「加入 / 卸载」 | **卸载它**：Orca 先回到原版，再自动把其余的智能体重新加入，其余的互不影响。Orca 会重启几次，需要几分钟 |
| 点「复原…」，选中一份，点「复原到选中的状态」 | Orca 还原成那次操作之前的状态并自动重启，见下一节 |
| 点「复原…」，再点「回到原版 Orca（全部去掉）」 | **一键回到原版**：豆包、千问办公等所有后加的智能体全部从下拉框消失，Orca 自动重启一次，约 1 分钟 |

**关于「启动参数」**：它是 Orca 以后启动这个程序时要带上的一个参数，作用是让智能体进入「和 Orca 对话」的模式。几乎所有智能体用的都是同一个值 `--acp`，所以窗口里不再显示这一栏，工具自动用默认值。「显示名」只对「填了程序路径、扫描一个别的程序」有用，不填就用文件名。

**能把 Orca 名单里没有的智能体加进去，但有一个条件**：这个程序本身必须支持 ACP 协议，工具靠握手来判断。握手成功的可以加；握手失败的会显示「无法识别」。像千问办公这种需要靠调试端口操作界面的桌面应用没法通用添加，每一个都要单独写桥。写法见 `docs/接入新应用指南.md`，把那份说明和本仓库一起交给 AI，照着做即可。

安装用的包名取自 Orca 程序文件里的更新表。Orca 自带的智能体（Claude、Codex 等）用 Orca 自己的方式安装，这个工具不管它们。

#### 备份和复原

每次「加入」「卸载」之前，工具都会先把 Orca 当时的状态存成一个备份，放在部署目录的 `orca\` 下（默认 `D:\Tools\orca`；`agent-backup-<时间>`、`restore-backup-<时间>`）。任何一步出错，脚本会自动还原，不会留下改了一半的 Orca。

- **复原**：在工具里点「复原…」，列表里是每一次操作之前的状态（新的在前，并注明是「加入某个智能体之前」还是「恢复豆包之前」）。选中一份确认即可。复原会关掉并重启 Orca，之后加入的智能体会从下拉框里消失，机器人和聊天记录不受影响。
- **备份不会越攒越多**：每类备份只保留最近 2 份，更早的在操作结束后后台自动删除，不用手动清理。Orca 目录下每次操作留下的主程序包备份、程序文件旁边的 `.bak-*` 副本同理（保留最早的一份和最近 2 份）。**最早的那一份是没有打过补丁的原版，永远保留**，所以随时能回到原版。
- **一键回到原版**：点「复原…」里的「回到原版 Orca（全部去掉）」。原版 Orca 的完整状态保存在部署目录的 `orca\original-backup`（默认 `D:\Tools\orca\original-backup`），永久保留。Orca 升级后它的文件会变，所以每次给「还没有豆包的 Orca」恢复豆包时，会自动把当时的 Orca 记为新的原版。
- **卸载一个智能体**：在列表里选中它，点「加入 / 卸载」。Orca 的名单直接写在程序文件里，单独改掉一条不稳妥，所以做法是「回到原版，再把其余的自动加回来」，每加一个 Orca 重启一次（约 2 分钟）。每个后加的智能体都是独立的一项：去掉豆包，千问办公照常保留；去掉千问办公，豆包照常保留。
- WorkBuddy 不在其中：它用的是 Orca 自带的 CodeBuddy 条目，不在 Orca 里「加入」或「卸载」，只取决于桥接程序装没装（`install.cmd`）。Orca 自带的智能体（Codex 等）用 `npm uninstall -g <包名>` 卸载。

- 等价的命令行（把 `<部署目录>` 换成你 `-DeployRoot` 用的值，默认 `D:\Tools`）：`python <部署目录>\orca\backups.py --list` 列出备份，`--restore <备份目录>` 复原到某次操作之前，`--restore-original` 回到原版；`python <部署目录>\orca\uninstall_agent.py --id <智能体id>` 卸载某个智能体。

**还没有做的**：在 Orca 的「新建 bot」窗口里加「手动添加」按钮（已决定不做）。

### 千问办公

千问办公和豆包一样：`install.cmd` 装好桥接程序以后，打开桌面工具「orca智能体增加」，选中千问办公点「加入 / 卸载」，就加进了下拉框。不需要单独的步骤。

千问办公平时从快捷方式打开时不带调试端口，这种情况下 Orca 第一次找它，桥会把它关掉再带端口重新打开。想免去这一步，可以运行一次 `qwenwork\set_shortcut_port.ps1`，给千问办公的快捷方式加上端口参数（公共桌面和开始菜单的快捷方式需要管理员权限，会弹一次确认）。

千问办公按积分计费，「标准」免费，指定模型按积分消耗高低分档；每次冒烟测试会真实发一句话。

### 加入仓库里还没有的新应用

分两种情况，先用下面的方法判断属于哪一种。

**第 1 种：这个程序本身支持和 Orca 对话（支持 ACP）**，不用写任何代码：

1. 打开桌面工具「orca智能体增加」。
2. 在「程序路径」里填这个程序的 exe 路径，点「扫描」。
3. 显示「支持 ACP，未加入 Orca」时，在「显示名」里填中文名，点「加入 / 卸载」并确认。

**第 2 种：像千问办公这样的桌面聊天应用**，要为它写一个桥。写法已经整理成一份说明：`docs/接入新应用指南.md`。操作方法是把整个仓库和这份说明一起交给 AI，让它照着做：

1. AI 会先检查这个应用能不能打开调试端口，打不开就会停下来告诉你。
2. 能打开的话，它会把千问办公的三个文件复制一份来改，每一步都有检查。
3. 做完后 AI 会交代用的端口、文件放在哪、应用升级后要改哪里。
4. 最后按说明第 8 步的七条逐项验收，再按第 7 步用桌面工具加入 Orca。

这个办法还没有拿一个全新的应用从头到尾试过，第一次用请留意结果，出错就点工具里的「复原…」。

### 装完之后

打开 Orca → 新建 bot → 智能体下拉选「豆包」「WorkBuddy」或「千问办公」。模型下拉会跟着应用里真实显示的模型走。

两个应用必须先各启动一次并且已登录；豆包用 `start_doubao_cdp.bat` 启动（带 9222），WorkBuddy 直接启动即可（环境变量已固化 9223）。

### 桌面工具「orca智能体增加」：加入即体检

双击桌面「orca智能体增加」→ 选中一项 → 加入 / 卸载，工具会**自动跑一次体检**，结果直接列在窗口里：每个桥五行（桥进程 / CDP 端口 / 窗口锁 / 身份 `recognized` / 最近 10 分钟日志异常），失败项标红并给一句人话原因。底部「体检（只读）」按钮可以随时重跑，只读、不改任何状态；**体检红了也不会动已加入的智能体**（不自动卸载、不回滚）。

体检里的「身份 recognized」是这一侧**能不能发消息**的判据。工具只验证、不代发——agent 自己的 shell 不在桥进程树里（见 `docs/PITFALLS.md` 四·17–19），身份必须由 bot 在调用时注入，固定一行用法：

```powershell
python <部署目录>\orca-env\orca_send.py --bridge doubao --to bot:<目标> --type handoff --subject "标题" --body-file <UTF8 正文文件> --json
```

命令行等价物：`python <部署目录>\orca\agent_adder.py --health`（逐行 `LEVEL 项目 结果 说明`，全 ok 退出 0，否则 1；可选参数是回看日志的分钟数，默认 10）。

### 跑起来以后：稳定跑群聊的三条前提

装好只是第一步。多个 bot 在同一个 Orca 群里协作时，真正决定稳定的是下面三条（全文见 `docs/群聊投递口径.md`）：

1. **一个应用只开一个 bot。** 同一个桌面应用只有一个窗口，桥用 `window.lock` 跨进程互斥，同应用两个 bot 是严格排队，不是并行。多开只是把队列拉长；要并行只能跨应用（豆包 9222 / WorkBuddy 9223 / 千问办公 9224 三个窗口）。
2. **群只传「路径 + md5 + 下一步」，正文 ≤200 字；长活走文件信箱。** 已经排队的桥会往群里发「（…窗口正被另一个机器人占用，这条排队等它跑完…）」——看到这句是排队，不是故障。
3. **结论只认磁盘。** 任务输出目录与报告目录的 mtime / md5、`stdout.*` 才算数；聊天框和 Orca 的 `state=working/done` 只代表消息送达。

运行期有两个工具，在仓库 `tools/` 下；复制到任意目录都能跑，脚本里不写死项目路径：

```powershell
.\bridge-doctor.ps1        # 三个桥：进程、CDP 端口、窗口锁、首轮/续用标记、最近 10 分钟日志异常
.\inbox-post.ps1 -To 手 -Subject 走位复测 -BodyFile <你的单子.md> -Inbox <项目>\reports\inbox
```

- `bridge-doctor.ps1` 只读。桥进程由 Orca 按需拉起、空闲就退出，所以「未拉起（空闲）」不是故障；**端口不通才是**。
- 桌面工具「orca智能体增加」的体检和它同源（同样只读），区别是不用敲命令：加入 / 卸载后自动跑，窗口里逐项显示，失败标红给一句人话原因。
- `inbox-post.ps1` 按 `<Inbox>\<收件人>\NNNN-<主题>.md` 编号落盘（不给 `-Inbox` 时自动找当前目录下的 `reports\inbox`，再没有就报错，不猜），收件人处理完写 `NNNN.ack`，原件不删；同主题未 ack 会拒绝重投（`-Force` 可强制）。
- `bridge-doctor.ps1` 换过部署位置的机器加 `-DeployRoot <部署目录>`；默认与 `install.cmd` 的 `D:\Tools` 一致。

> 改桥接代码或文档后，记得同步更新本 README（工具、口径、路径变了这里要跟着变）。

---

## 手动安装（分步版，排查时用）

<details>
<summary>展开查看原始 6 步流程</summary>

### 0. 前置

- Windows 10/11
- Python 3.12
- Orca（Electron 应用）
- 豆包桌面版、WorkBuddy 桌面版，均已登录

### 1. 打开 CDP 调试端口

**豆包**：只认命令行参数，桌面版没有环境变量开关。

```bat
start "" "<豆包安装目录>\app\Doubao.exe" --remote-debugging-port=9222
```

> `<豆包安装目录>\Doubao.exe` 是 launcher。用 `app\Doubao.exe` 直接起更稳；路径按你自己的安装位置改。

**WorkBuddy**：主进程读环境变量，设一次就永久生效（推荐）。

```powershell
[Environment]::SetEnvironmentVariable('WORKBUDDY_REMOTE_DEBUGGING_PORT','9223','User')
```

设完重启 WorkBuddy。之后不管从快捷方式、更新器还是看门狗启动，都会自动开 9223 并配好 `remote-allow-origins`。

### 2. 放置脚本

默认路径（`install.cmd -DeployRoot` 可换；手工放置时脚本里的路径常量要同步改，否则桥找不到驱动模块）：

```
D:\Tools\doubao-agent\      ← doubao/
D:\Tools\db\v2\             ← doubao/dbask.py, dbmodel.py, dom.json
D:\Tools\wb-agent\          ← workbuddy/
D:\Tools\wb\                ← workbuddy/wbask.py, wbmodel.py（wb_acp.py 会 sys.path 引用）
D:\Tools\qw-office\         ← qwenwork/（千问办公桥；启动壳编译成 %APPDATA%\npm\qwenwork.exe）
D:\Tools\orca\              ← orca/
```

### 3. 装 stdio 垫片

Orca 用 `CreateProcess` 直接拉子进程，不经过 shell，所以 `.cmd` 垫片不行，要 `.exe`：

```bat
csc /target:exe /out:"%APPDATA%\npm\doubao.exe"   doubao\doubao_shim.cs
csc /target:exe /out:"%APPDATA%\npm\codebuddy.exe" workbuddy\wb_shim.cs
```

垫片的作用：用 `STARTF_USESTDHANDLES` 把自己的 std 句柄原样交给 Python 桥，保证 ACP 的 ndJSON 能双向流动。

WorkBuddy 另外需要 `codebuddy.cmd`（Orca 实际会走它）：把 `--acp` / `--acp-transport` 分支转到桥，其余参数交给真 CLI。

### 4. 给 Orca 打补丁

```powershell
python orca\extract_asar.py                              # 解包 app.asar（首次）
python orca\patch_orca.py                                # 全部补丁，按内容定位
python orca\repack_asar.py                               # 重新打包 app.asar
python orca\fix_unpacked_header.py                       # 同步 unpacked 条目的 integrity
pwsh -File orca\restart-orca.ps1                         # 重启 Orca
```

> `orca\legacy\` 里是开发过程中的原始补丁，已被 `patch_orca.py` 和 `inject_doubao.py` 取代，只作历史参考，不要直接运行。

> 没打过补丁的 Orca 上要先有豆包条目，`patch_orca.py` 才有东西可调整：这一步由 `orca\inject_doubao.py` 完成（幂等，文件名按通配符查找，Orca 升级后不用改脚本）；`orca\restore_doubao.py` 把「备份 → 注入 → 调整 → 校验 → 重打包 → 重启」串成一条命令。

## 改完代码怎么验证

```powershell
python tests\test_prompt_parse.py          # 两个桥对 Orca 请求的解析，离线、几秒钟
python tools\smoke_bridge.py               # 快速冒烟：真的问豆包一句（约 15 秒）
python tools\smoke_bridge.py --full        # 完整回归：长任务 → 暂停 → 下一轮首发（约 1 分钟）
python tools\smoke_bridge.py --bridge workbuddy
python tools\verify_inject_doubao.py       # 注入脚本重跑后与线上文件逐字节比对（需要原版备份）
```

`smoke_bridge.py` 走的是 ACP 协议，和 Orca 发消息是同一条路；它会真的向智能体发一句话，问豆包时用的是桥自己的专用窗口（豆包里会多出一个小窗口，不影响你正在用的那个）。桥会把每条请求的原文存到各自目录的 `prompts\` 下（默认保留最近 300 条），排查「答非所问」时先看那里。

`orca/` 里的脚本默认按 `%LOCALAPPDATA%\Programs\orca` 和 `D:\Tools\orca\asar_packed` 布局写，换机器改顶部常量或直接用 `install.ps1`。

</details>

## 关键设计

**为什么必须让桥上报「真实」的当前模型值**

Orca 的 config option 状态里有一条 `adoptSatisfiedWrite`：如果 agent 上报的 `currentValue` 已经等于用户在下拉里选的值，它判定「已经满足」，**根本不发 `session/set_config_option`**。所以桥每次生成 configOptions 都必须现读应用界面上真实显示的模型，否则在 Orca 里选模型不会产生任何动作。

**为什么 mode 选项必须带 `category: "mode"`**

Orca 的越界判定用 `child.options.reportedPermissionMode → select(category)`，而 `select()` 是按 option 的 `category` 字段匹配、不是按 id。桥如果不带 `category`，`select('mode')` 返回 null，Orca 判定「需要重新获取权限」，然后每轮启动完立刻 evict，表现为无限重启。

**为什么先发完再一次性分片，而不是边生成边推**

桌面版在生成过程中，消息容器里除了正文还有「WorkBuddy / 已处理 Ns / 思考中」这类进度外壳，直接读 `innerText` 会把这些当答案推给用户。等收尾标记出现、正文稳定后再分片推送，代价只是几秒的首字延迟，换来干净的输出。

更多细节见 `docs/ARCHITECTURE.md` 与 `docs/PITFALLS.md`。

**为什么 `orca_handle.json` 有了文件却没解决 `no_active_sender_terminal`（2026-12-07 实测）**

`5acbf93` 在 `serve` 启动时把环境变量 `ORCA_TERMINAL_HANDLE` 落到 `<桥目录>\orca_handle.json`（`terminalHandle` / `pid` / `writtenAt`）。但**它照抄的是本进程的 env**：如果拉起桥的那一端没有把句柄传进来，文件照样会生成，`terminalHandle` 却是空串。

诊断只看 `bridge.log` 里的这一行，不必猜：

```
orca 终端句柄：未拿到（ORCA_TERMINAL_HANDLE 为空）      ← 句柄没传进来
orca 终端句柄：已写入 D:\Tools\qw-office\orca_handle.json ← 正常
```

`orca_handle.json` 每次 `serve` 启动都会重写（长会话 + 每个一次性的 `qwenwork --acp` 调用都会写），所以它的 `pid`/`writtenAt` 只代表**最后一次写入者**，不代表当前在服务的那一支。

**重启解不了这一类**：本项目 2026-12-07 的实例里，从 09:22 部署修复到 14:23，长会话（12:30、13:51）和一次性调用（14:05/14:15/14:16/14:17/14:19/14:23）共 8 次 spawn **全部**报「未拿到」，因为句柄在启动上下文里就不存在；部署文件与仓库 HEAD 逐字节一致，杀掉重启也只会再写一份空句柄。要么让 Orca 以带句柄的方式拉起终端，要么由拿到句柄的一方显式传给桥——桥不自己猜、也不冒用别人的句柄。



- 仓库里**不含**任何 API key、token、cookie、账号信息。
- 桥不使用、不存储、不转发应用的登录凭证；它只操作已经登录好的窗口界面。
- CDP 端口只监听 `127.0.0.1`。

## WO-49 更正（2026-12-07）：身份是 agent session，不是终端句柄

上一节的前提（"Orca 没给 `ORCA_TERMINAL_HANDLE`，所以发不出去"）只是**一半**对。实测结论：

- `ORCA_TERMINAL_HANDLE` 在 Orca 1.4.290 的 **ACP 代理**里根本不存在——它是 pty 终端的机制。桥拿不到它写空串，属正常。
- Orca 给 ACP 代理的是**会话身份**三件套：`ORCA_AGENT_SESSION_ID`、`ORCA_AGENT_SESSION_SPAWN_TOKEN`、`ORCA_BOT_TOOLS_TOKEN`（外加 `ORCA_CLI_COMMAND` 等）。三支桥（工作流的 codebuddy、豆包、千问）启动环境里**都有**。
- **最小可用子集只要 `ORCA_AGENT_SESSION_ID`**：把它注入调用端 shell 后，`orca orchestration reply --id <不存在的 id>` 的报错从 `no_active_sender_terminal` 变成 `Message not found`，即"身份被接受"；`send` 直接成功（实测拿到 `messageId`）。
- 因此"重启桥解不了"这句仍然成立，但原因要改写：**不是 Orca 不给，而是 agent 的 shell 不在桥的进程树里**（桌面应用另起 shell），env 在这一跳断掉；`orca.cmd` / 开关那个垫片是干净的，改垫片没用。
- 修法（本仓库已含）：桥把自己那份 `ORCA_AGENT_SESSION_ID` 落盘（`qwenwork/qw_acp.py` 写进 `orca_handle.json` 的 `agentSessionId` 字段），调用端读出来设成同名环境变量再调 `orca.exe`。**不要**把别的 pane 的 id 或 `--from` 硬塞——那等于冒名。
- 注意：`--from` 只收终端句柄；把会话 ID 传给 `--from` 会被拒 `session_caller_chat_not_declarable`。

### 怎么用：`tools/orca_send.py`

桥把身份落盘只是「有了那份东西」，**调用端还得把它注入自己这一跳**，否则仍然发不出去。仓库里的 `tools/orca_send.py` 就是这一步：

```powershell
# 1) 先探针，确认本侧桥的身份能被 Orca 认出来（不发消息）
python tools\orca_send.py --bridge doubao --probe

# 2) 正式发：正文含中文时用 --body-file（UTF-8），别用 --body 内联
python tools\orca_send.py --bridge doubao --to bot:<对方 bot 名> `
    --type handoff --subject "…" --body-file D:\tmp\body.txt --json
```

- **依赖**：Python 3.12 + `psutil`（`pip install psutil`）。`orca.exe` 的定位顺序：`ORCA_EXE` → `ORCA_CLI_COMMAND` → `%LOCALAPPDATA%\Programs\orca\resources\bin\orca.exe` → `PATH`。
- **`--bridge doubao|qwen|wb`**：选哪一支桥的身份（它按 argv 精确匹配 `doubao_acp.py` / `qw_acp.py` / `wb_acp.py` 且必须带 `--acp`，还会在多个进程里挑 `create_time` 最新的、且真的带 `ORCA_AGENT_SESSION_ID` 的那个）。
- **`--probe`**：只 reply 一个不存在的 id，看报错是不是从 `no_active_sender_terminal` 变成 `Message not found`——是就说明身份被接受。三支桥都该是 `recognized=True`。
- **`--fallback-agent <session_id>`**：身份仍被拒时才回退 `orca agent send`。两者语义不同（前者进群、后者只是塞进某个会话），默认不启用。
- **它解决什么问题**：把「Orca 的识别单位是 agent session」这件事落到可执行的一步上——只注入调用端子进程，用的是**自己那份**身份，不伪造、不借别人的 pane。
- 只读不需要身份（`orca bot list`），**写才需要**（`send` / `reply`）。详见 `docs/PITFALLS.md` 的「四、通道身份专项」。

## 免责
这是对闭源桌面应用的界面自动化，属于非官方集成。应用更新可能改动 DOM 结构或内部实现，届时需要按 `docs/PITFALLS.md` 里的方法重新定位选择器。请自行确认符合相关软件的使用条款。
