# Orca 桥接（豆包 / WorkBuddy）交接文档

> 日期：2026-12-05 首版，2026-12-15 更新（最近见 80.37）
> 范围：Orca 客户端把「豆包桌面版」和「WorkBuddy」当作原生聊天 agent 使用的本地桥
> 现状：一键安装见 README；测试 `python tools\run_tests.py`；历史流水（第 10–80.32 节，含 12-06 ～ 12-15 之前的排查过程）已移到 `docs/history/Orca桥接-交接文档-历史.md`（同目录也有 `Orca桥接-交接文档-历史.md` 副本）。文中提到的「第 N 节」若 N < 80.33 请到历史文件查；第 0–9 节和 80.33–80.37 节留在本文件。

## 0. 现状速览（2026-12-14）——接手先看这一页

这一页说的是现在的情况。后面的第 1 到 80 节是按时间记下来的过程，要查某一件事的来龙去脉时再看。第 40 节是 12-07 的旧现状，以这一页为准。

**现在有哪些机器人**：Orca 的机器人名单里是豆包（大脑）、豆包分身、豆包test、豆包分身2、千问、workBuddy，群名「机器人系分队」。12-12 12:54 查的时候，千问和 workBuddy 是暂停状态。

**代码只改一处，改完这样生效**

| 要改的东西 | 改哪里 | 改完做什么 |
| --- | --- | --- |
| 豆包的桥和取字脚本 | 仓库 `doubao\doubao_acp.py`、`doubao\dbask.py` | 运行 `python tools\deploy_doubao.py`，自动部署到主豆包、分身2、分身3；加 `--check` 只核对 |
| 千问桥 | `D:\Tools\qw-office\qw_acp.py` | 直接改；仓库 `qwenwork\` 里有副本，要同步 |
| WorkBuddy 桥 | `D:\Tools\wb-agent\wb_acp.py` | 同上，仓库里是 `workbuddy\` |
| 派单、看门狗、发消息等编队脚本 | `D:\Tools\orca-env\` | 仓库 `tools\` 里有相同的一份，改的时候两边都要更新 |

桥进程用的是启动时的代码：改完桥，要让旧的桥进程退出，Orca 才会在下一条消息到达时用新代码重新拉起。取字脚本每轮都是新起的进程，改完就生效。

重启 Orca 用仓库里的 `orca\restart-orca.ps1`。不要从代理的命令行里直接打开 Orca：那样启动的 Orca 删不掉 D 盘上的文件，取字脚本的锁会删不掉，每一轮都拿不到回答（第 80.8 节）。

**改完怎么验证**（都不连应用）

| 检查什么 | 命令 |
| --- | --- |
| 豆包桥：加急和打断的识别、排队顺序、消息进来后开始跑、模型清单不重复读、日志轮转 | 在 `doubao` 目录下 `python tests\test_urgent.py` |
| 任意一份桥：主人消息识别、排队合并 | 在仓库根目录 `python tools\test_merge_owner.py <桥文件>` |
| 任意一份桥：没写「来自」的消息，是不是按 Orca 的记录认出主人打字的 | 在仓库根目录 `python doubao\tests\test_typed_by_host.py`（三个桥各 10 项） |
| 千问桥、WorkBuddy 桥：消息进来、排队、合并、回执 | `python tools\test_prompt_path.py --bridge <千问桥> --bridge <WorkBuddy 桥>` |
| 三处豆包的桥和取字脚本是不是和仓库一致 | `python tools\deploy_doubao.py --check` |

**提交到 GitHub**：先运行 `D:\Tools\orca-env\git_unlock.ps1`，再用 `D:\Tools\orca-env\git_out.ps1 <git 参数>` 提交和推送（原因见踩坑记录第 44 条）。

**清理**：`python tools\clean_workspace.py` 把 `D:\Tools\orca-env` 一小时前的临时文件打进 `D:\Tools\_archive\` 的压缩包后删除，各目录的备份每个文件只留最近两份。先加 `--dry-run` 可以只看不做。

**现在要知道的几件事**

- 编队脚本：`D:\Tools\orca-env\`（实际在用）和仓库 `tools\` 里的六个脚本内容相同（第 80.7 节）。仓库里还有 `watchdog.ps1`、`server_keepalive.ps1`，`orca-env` 里没有这两份，它们在哪里运行没有核对。
- 旧的机器人目录没有清理：`<用户目录>\.orca\bots` 下有 108 个，名单里只有 6 个机器人在用。Orca 的名单里看不到每个机器人对应哪个目录，所以没有动。
- 千问桥和 WorkBuddy 桥的「排队的消息并成一轮」没有用真实应用跑过（第 79.6 节）。
- 08:22 前后豆包新开的窗口为什么加载得慢，没有查清（第 79.1 节）。

- 回答最前面那一行和折叠块（第 80.28、80.29 节）：三个桥都写成「（来自：某某｜回信 #任务号「标题」｜说：开头一句话）」，机器人直接发的写「（来自：某某｜说：…）」，主人自己打字只写「（来自：你）」。一轮里并进了几条消息时，回答后面带一个默认收起的折叠块，点开才看到每条原文。12-14 11:30 已部署到三份豆包桥和千问、WorkBuddy 桥；带邮件头的那一行在 Orca 窗口里长什么样，没有亲眼确认。
- Orca 命令行发邮件（`orca agent send`、`orca_send.py`）：12-14 上午给豆包test、豆包发带标题的测试邮件都被拒，报 `terminal_not_found: Terminal … has no live pane or durable Run/Dispatch mailbox`；同一天在 Orca 窗口里给豆包打字，桥能正常接住并回答。原因没有查清，要发测试消息先用窗口打字。

**去哪里找**

| 想知道什么 | 看哪里 |
| --- | --- |
| 遇到问题怎么查 | 第 5 节「排障手册」 |
| 哪些事不要做 | 第 4.5 节、`docs\PITFALLS.md` |
| 加急和打断怎么写 | 第 75 到 77 节 |
| 排队、合并、主人消息优先 | 第 78、79 节 |
| 12-12 的五项整理 | 第 80 节 |

---

## 1. 这套东西是什么

Orca 的原生聊天走 ACP 协议（stdin/stdout 上的 ndJSON JSON-RPC）。豆包和 WorkBuddy 都没有对外 API，所以桥的做法是：**用 CDP 驱动它们的桌面版窗口**，把 ACP 的 `session/prompt` 翻译成「往输入框打字 + 点发送 + 轮询抓回复」，再把结果以 `agent_message_chunk` 流回 Orca。

```
Orca (Electron)
  │  ACP / ndJSON over stdio
  ├─ doubao_acp.py ──► dbask.py ──► CDP :9222 ──► 豆包桌面版
  │                      └─ dbmodel.py（读模型浮层）
  └─ wb_acp.py ──────► wbask.py ──► CDP :9223 ──► WorkBuddy
                         └─ wbmodel.py
```

豆包与 WorkBuddy 各有一个调试端口，**只能靠命令行参数开**（没有配置文件开关）：

| 应用 | 启动参数 | 已固化位置 |
| --- | --- | --- |
| 豆包 | `D:\doubao\app\Doubao.exe --remote-debugging-port=9222` | 开始菜单 `豆包.lnk` |
| WorkBuddy | `D:\App\WorkBuddy\WorkBuddy.exe --remote-debugging-port=9223` | 开始菜单 `WorkBuddy.lnk` |

> 风险：从别的入口启动（直接点 exe、自动更新后重启、ArmorWatch 之类的快捷方式）会丢端口。丢端口时桥会明确报「9222 不通」，不会静默卡死。

---

## 2. 文件清单

### 豆包侧

| 文件 | 职责 | 本次是否改动 |
| --- | --- | --- |
| `D:\Tools\doubao-agent\doubao_acp.py` | ACP 服务端（45 KB）。会话管理、真流式转发、模型/档位上报、暂停传导、日志轮转 | 大量改动 |
| `D:\Tools\db\v2\dbask.py` | 发问执行器（37 KB）。CDP 连接、点发送、等答案、补「继续」、按停 | 大量改动 |
| `D:\Tools\db\v2\dbmodel.py` | 模型选择器操作（13 KB）。开浮层、读当前模型/档位、切换 | 中小改动 |
| `D:\Tools\db\v2\dom.json` | 豆包页面的选择器表 | 未改 |
| `D:\Tools\doubao-agent\models.json` | 模型清单缓存（18 个模型 / 5 档强度，TTL 6 小时） | 被真实使用刷新 |
| `D:\Tools\doubao-agent\chat_sessions.json` | **新增** ACP 会话 ID → 豆包会话 ID 的映射（跨进程持久化） | 新增 |
| `D:\Tools\doubao-agent\bridge.log` | 桥日志（>2 MB 自动轮转为 `.log.1`） | — |
| `D:\Tools\db\v2\dbask.lock` | 串行化锁（内容为 pid） | 逻辑改动 |
| `D:\Tools\db\v2\dbask.stop` | **新增** 停止标记文件（毫秒级投递） | 新增 |

### WorkBuddy 侧

| 文件 | 职责 | 改动 |
| --- | --- | --- |
| `D:\Tools\wb-agent\wb_acp.py` | ACP 服务端（36 KB） | 有改动 |
| `D:\Tools\wb\wbask.py` | 发问执行器（8 KB） | 有改动 |
| `D:\Tools\wb\wbmodel.py` | 模型选择器 | 未改 |
| `D:\Tools\wb-agent\bridge.log` | 日志 | — |

### 备份

| 备份文件 | 覆盖范围 |
| --- | --- |
| `dbask.py.bak-20261205-1` | 本轮改动前的 dbask |
| `dbmodel.py.bak-20261205-1` | 本轮改动前的 dbmodel |
| `doubao_acp.py.bak-20261205-1` | 本轮改动前的 doubao_acp |
| `豆包.lnk.bak-20261205` / `WorkBuddy.lnk.bak-20261205` | 快捷方式改端口前 |

> **注意**：`wb_acp.py`、`wbask.py` **没有备份**。要动 WorkBuddy 侧请先手工备份。

---

## 3. 已完成的优化（带验证证据）

### 3.1 性能：每轮 19–20 秒 → 首字 3 秒左右

改动前的实测基线：`session/new` 后要 5–6 秒模型下拉才出现，每次模型切换约 10 秒。

| 问题 | 做法 | 实测 |
| --- | --- | --- |
| 整段答案生成完才返回 | `dbask --stream`：过程以 ndJSON 吐到 stdout（`sent` / `progress` / `round_end` / `final` / `model` / `chat` / `stopped`），人看的日志改走 stderr | chunk 在 3.09 / 3.89 / 4.69 秒逐段到达 |
| `session/new` 同步读模型浮层 | 先回缓存、立刻返回；真实值由 `refresh_async()` 后台读、读完推 `config_option_update` | `session/new` 0.22 秒（原 5–6 秒） |
| 每次读模型都起进程 | `Picker(hook=cdp.call)` 复用调用方连接，`close_ws()` 用 `_own` 判断是否自己开的 | `read_model` **0.00 秒**（原约 0.7 秒） |
| 轮询太粗 | 0.7 秒 → 0.45 秒；`on_progress` 回调节流 0.35 秒 | — |
| 白等收尾 | `finished_marker()`：`preamble-elapsed` 文字变「共用时 …」即判定答完，不等满 idle | — |

### 3.2 正确性：模型切换不生效的根因

原实现是「先切模型 → 再 new_task」，但**新建工作任务会把模型重置成默认值**，切换被冲掉。

修法：`--want-model` / `--want-effort` 下沉到 `dbask`，并且**放在 `new_task()` 之后**执行。

### 3.3 真流式

`doubao_acp.py` 用「按轮记录已发送前缀 + 前缀差分」推送增量：文本被重写/回退时不发增量，等 `round_end` 全文兜底，避免重复文字。多会话用 `prompt_lock` 排队，不会把豆包面板刷乱。

### 3.4 常驻设定固化

首轮把 systemPrompt 前 3000 字内联，整份写进 bot 工作区的 `DOUBAO.local.md`，并附一行指针让 agent 需要细节时自己去读。实测 4019 字完整落盘。WorkBuddy 侧同理，指回 `CODEBUDDY.local.md`（不覆盖 Orca 自己写的同名文件）。

### 3.5 日志轮转

两个桥在 `serve` 启动时把同目录超过 2 MB 的 `*.log` 改名为 `.log.1`（只留一份）。

### 3.6 暂停传导

**链路**：Orca 点暂停 → 发 `session/cancel` → 桥三层响应。

| 层 | 机制 | 生效速度 |
| --- | --- | --- |
| ① 停止标记 | 桥写 `dbask.stop`（1 毫秒），正在跑的 dbask 自己轮询到、自己点停止。不依赖桥还活着 | ≤0.5 秒 |
| ② 热连接 | 桥启动时后台建好 CDP 连接（`_warm_stop_client`），cancel 时直接点，不再起进程 | 几十毫秒 |
| ③ 起进程兜底 | 热连接失败才 `dbask --stop` | 约 1.5 秒 |

**点击逻辑**（`dbask.click_stop`）按顺序尝试：

1. `chat_input_stop_button` + `chat_input_local_break_button`（任务模式右下角的 ■）
2. 按 `aria-label` / `title` / `data-testid` 匹配「停止 / 暂停 / 终止」
3. 按文案匹配叶子节点的「停止生成 / 停止 / 暂停」
4. 全都没命中 → `reload_chat()` 刷新会话兜底

**关键实测结论**：任务模式（「新工作任务」）生成时，**停止键是 `div[data-testid="chat_input_local_break_button"]`，不是 `<button>`**。早先按 `button` 标签遍历所以一直找不到，返回 `none`。修正后实测：
`clicked:1` → 1.6 秒后 `break` 按钮消失、正文长度停止增长（且从 56 缩到 47，即最后一轮被截断，不是正常写完）。

WorkBuddy 侧一直可用，实测日志 `已请求 WorkBuddy 停止生成：'clicked:停止'`，4 秒后 `busy=False`。

### 3.7 会话不串线

**根因**：豆包桌面只有一个窗口，显示谁就是谁。桥原来「往当前页面发」，用户一点开别的对话就被截胡；按停也会点错对话。

**修法**：
- 每个 ACP 会话钉住自己的豆包会话 ID，存 `chat_sessions.json`（桥是每轮一个进程，内存留不住）
- 发问前、按停前都先 `goto_chat()` 切回自己那条，切好了才动
- 新建任务后立刻重读会话 ID 并更新映射

### 3.8 其它修掉的坑

| 坑 | 表现 | 修法 |
| --- | --- | --- |
| 停不死锁 | 暂停时正在跑的 dbask 被连锅端，`finally` 里的删锁没跑，留下 `dbask.lock`，之后每次对话白等 10 分钟 | 锁内写 pid，`_pid_alive()` 判定进程已死就清锁。**Windows 上绝不能用 `os.kill(pid,0)`**，会直接 TerminateProcess，改用 `OpenProcess` + `GetExitCodeProcess` |
| 停止动作自己排队 | 「按停」走同一个发问锁，而锁正被正在生成那一轮握着 → 等一个永远不来的锁 | `--stop` 完全不进 `with_lock` |
| `UnboundLocalError` | 函数内给 `_stop_client` 赋值，Python 视为局部变量，读它时炸；桥在 cancel 时抛异常 = 暂停完全没执行 | 函数首行 `global _stop_client` |
| 内部日志灌进聊天框 | 用户看到「清掉已经死掉的 dbask 留下的锁…」当成豆包的回答 | 失败时只发一句人话，详细日志走 `bridge.log` |
| 发送与按停同一秒 | `chat_id` 在发送后才读，停止判定在发送前 → 每次都误判「刚被暂停」 | 读会话 ID 提到发送之前，发送前先清停止标记 |

---

## 4. 已知问题与限制（务必看）

### 4.1 暂停后的三项保护（已回归）

| 项 | 机制 |
| --- | --- |
| 停止标记残留 | `STOP_FLAG_TTL = 15.0` 过期即弃；每个 dbask 启动时主动 `os.remove(STOP_FLAG)` |
| 首轮设定重注 | 首轮没拿到答案时把 `_sys_prompt_full` 放回 `sess["system_prompt"]` 并 `sess["first"]=True`，下一轮重新注入 |
| 完整回归 | 12-06 用 `tools\smoke_bridge.py --full` 跑通：长任务 → `session/cancel` → 1 秒内确认、之后 6 秒正文 0 字增长 → 下一轮身份与算术回答正确 |

**这三条的背景**：11:29 的日志里出现过「首轮设定刚发出去就被自己按停」（上一轮遗留的 `dbask.stop` 被新一轮消费），连锁导致豆包不知道自己是谁 → 后面那句「写篇600字文章评估」答非所问，用户看到的就是「串消息」。修法就是上面三条，12-06 已用回归脚本验证通过。

### 4.2 刷新兜底会报错

`reload_chat()` 走 `Page.reload`，之后旧 WebSocket 失效，日志会留下：

```
出错：RuntimeError("{'code': -32000, 'message': 'Inspected target navigated or closed'}")
```

功能上不影响（那一轮已经停了），但日志有噪声。**正常路径已不走 reload**（停止键能点中），只有兜底才触发。

### 4.3 豆包窗口会被抢走

桥每次发问/按停都会 `goto_chat` 把豆包窗口切到目标会话。**用户正看着别的对话时窗口会跳走**。这是「不串线」的必要代价——两者不可兼得。

### 4.4 孤儿任务

如果暂停时停止键没命中、刷新也失败，豆包那一轮会继续在服务端跑到结束。它不会再回到 Orca，也不会挡住下一轮（下一轮会新建任务），但会白耗 token。

### 4.5 不要做的事

- **不要杀 `file_utils_host.exe` 来停任务**。实测它确实能让正文停涨，但那是**所有会话共用的执行进程池**（`agent_infra.mojom.AgentInfraProcess` 下挂 7 个），杀它会把用户其它正在跑的任务一起掐掉。已放弃这条路线。
- **不要在桥里剥离 `[Orca: …]` 上下文**。用户明确说过「暂时不要」。那段是 Orca 自己拼的（`app.asar` 里 `ki={max:10, windowMs:1728e5, replyChars:150, titleChars:80}`，即最近 48h 最多 10 个会话标题+回复），不在桥的职责范围。

### 4.6 Orca 侧遗留

`main-lazy-agents` 里的 `dbg-perm` 诊断日志还在，要清需结束 Orca → 重打包 → 重启。用户未确认是否处理。

---

## 5. 排障手册

### 5.1 先看这三样

```powershell
# 1) 日志尾部
Get-Content 'D:\Tools\doubao-agent\bridge.log' -Tail 30     # 豆包
Get-Content 'D:\Tools\wb-agent\bridge.log'    -Tail 30     # WorkBuddy

# 2) 桥进程（CreationDate 必须晚于代码修改时间，否则跑的是旧码）
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -match 'doubao_acp|wb_acp|dbask' } |
  Select-Object ProcessId, CreationDate, CommandLine

# 3) 端口
Invoke-RestMethod 'http://127.0.0.1:9222/json/list' | Select-Object type,title,url
Invoke-RestMethod 'http://127.0.0.1:9223/json/list' | Select-Object type,title,url
```

> **最常见的误判**：改完代码没重启就测试。桥是每轮新起进程，但**正在跑的那个不会热加载**。看到日志里 `serve start` 时间早于代码修改时间，就是跑的旧码。

### 5.2 按日志关键字定位

| 日志 | 含义 | 处理 |
| --- | --- | --- |
| `已请求豆包停止生成（热连接）：'clicked:1'` | 停止键点中 | 正常 |
| `…：'none'` | 没找到停止键 | 检查是否任务模式、页面是否在目标会话 |
| `…：'reloaded:ok'` | 走了刷新兜底 | 可用，但会伴随 `Inspected target navigated or closed` |
| `清掉已经死掉的 dbask 留下的锁（pid N）` | 上一轮被强杀留了死锁，已自动清理 | 正常，可忽略 |
| `已切回会话 <id>` | 会话定位成功 | 正常 |
| `本轮豆包会话：<id>` + `钉住豆包会话：<id>` | 映射已更新 | 正常 |
| `首轮设定没送进去（…），已放回队列` | 首轮失败，下轮重试 | 观察下一轮是否成功 |
| `handler error: UnboundLocalError…` | 旧代码 | 确认进程启动时间，重启桥 |
| `9222 不通` / `豆包正在运行，但这次启动没带调试端口` | 端口丢失 | 用带参数的快捷方式重开豆包 |

### 5.3 常用现场命令

```powershell
# 只看豆包状态，不发消息
python D:\Tools\db\v2\dbask.py --status

# 手动按停（不抢锁，可在生成中直接跑）
python D:\Tools\db\v2\dbask.py --stop

# 手动按停指定会话
python D:\Tools\db\v2\dbask.py --stop --chat-id <doubao-chat-id>

# 读当前真实模型/强度
python D:\Tools\db\v2\dbmodel.py --current-json

# 一次性问一句
python D:\Tools\doubao-agent\doubao_acp.py "问题"
```

### 5.4 清理现场

```powershell
# 杀残留
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -match 'dbask.py|doubao_acp|wb_acp' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }

# 清锁与标记
Remove-Item 'D:\Tools\db\v2\dbask.lock','D:\Tools\db\v2\dbask.stop' -Force -ErrorAction SilentlyContinue
```

### 5.5 Orca 重装或升级后，智能体列表里没有豆包

**判断**：Orca 能正常启动，但新建 bot 时智能体下拉里没有「豆包」。看 `%LOCALAPPDATA%\Programs\orca\resources\app.asar`，修改时间和 `Orca.exe` 一样、文件里搜不到 `doubao`，就是补丁被原版覆盖了（2026-12-06 发生过一次）。

**恢复**：跑 `D:\Tools\orca\restore_doubao.py`。它会先备份原版，再用 `inject_doubao.py` 注入豆包条目、跑 `patch_orca.py` 调整已有条目、逐个文件做语法校验、重打包、重启 Orca；任何一步不过就自动还原并重启。

```powershell
$env:NODE_EXE = (Get-ChildItem "$env:USERPROFILE\.workbuddy\binaries\node\versions\*\node.exe" | Select-Object -First 1).FullName
$env:PWSH = (Get-Process -Id $PID).Path
python D:\Tools\orca\restore_doubao.py
```

恢复的完整顺序是：`inject_doubao.py` → `patch_orca.py` → `repack_asar.py` → `fix_unpacked_header.py` → 重启。

**必须知道的几点**：

1. **`instructions` 段不能删，写法必须正确。** 旧版 `patch_orca.py` 的写法括号位置不对，Orca 启动即崩；12-06 上午改成和 Orca 自带条目一致的结构（`instructions:QM(async({text:e})=>({sessionMeta:{doubao:{systemPrompt:e}},takesSessionMeta:()=>!0}))`）后已入库。如果干脆不写这段，带人设（SOUL）的 bot 会被 Orca 判为「无法接收常驻设定」，显示「启动豆包 … 无法完成设置」而不启动（12-06 08:28 实际发生）。`main.trace.ndjson` 里对应 `AgentSessionPreSpawnError: 豆包 cannot take this chat's standing instructions`。
2. **注入脚本写的是最终结果，可以重复跑。** `inject_doubao.py` 直接写出带语句分隔符的完整条目（条目名 `DoubaoAgentSpecOrca`），文件名按通配符查找，Orca 升级后不用改脚本；已注入时再跑改动 0 个文件。它取代了 12-06 上午的四个脚本（`patch_orca_doubao.py` → `fix_spec_name.py` → `fix_spec_syntax.py` → `fix_doubao_anchors.py`，已移到仓库 `orca\legacy\`）。当时踩过的坑：漏语句分隔符会让 Orca 启动即退出（`bootstrap-fatal.log` 里 `main-startup-….js:2190`）；1.4.290 原版里 main-startup 没有 WorkBuddy 锚点，属正常，脚本把它标成可选。
3. **`inject_doubao.py` 和 `restore_doubao.py` 已在仓库 `orca\` 下，但一键安装 `install.ps1` 还没接入它们**，所以全新的 Orca 仍要手动跑 5.5 的恢复命令，不能只跑 `install.cmd`。
4. `patch_orca.py` 对渲染层文件报的「写入后语法校验失败」是误报：它按 CommonJS 检查 ESM 文件。以 `inject_doubao.py` 自带的校验为准（用备份的原版 asar 重跑一遍，和线上文件逐字节比对，12-06 结果 packed 47/47、unpacked 3785/3785 一致）。
5. `restore_doubao.py` 有两道保护会主动停下（退出码 2）：`asar_packed` 里已经有豆包条目；或者已安装的 Orca 比解包副本新（防止拿旧副本覆盖新版 Orca）。遇到后一种先重跑 `extract_asar.py`。

**备份位置**：`D:\Tools\orca\restore-backup-<时间>\`（原版 `app.asar` 和整个 `app.asar.unpacked\out`，约 181 MB），以及 `resources\app.asar.bak-doubao-<时间>`（原版 `app.asar`，各 24 MB）。12-06 留下了两份，是否清理由用户决定（见第 7 节）。

---

## 6. 关键选择器（改版必查）

### 豆包

| 用途 | 选择器 | 备注 |
| --- | --- | --- |
| 编辑器 | `div[contenteditable="true"]` | 任务流里 id 是 `chat_input_input` |
| 发送 | `button[data-testid="chat_input_send_button"]` | 生成时 `disabled`，**不会变成停止键** |
| 停止（普通对话） | `[data-testid="chat_input_stop_button"]` | 生成中才出现 |
| 停止（任务模式） | `div[data-testid="chat_input_local_break_button"]` | **是 div 不是 button**，右下角圆形 ■ |
| 忙碌标记 | `[data-testid="preamble-elapsed"]` | 收尾时文字变「共用时 …」 |
| 助手消息 | `[data-testid="receive_message"] [data-testid="message_text_content"]` | 必须先收窄到可见的 `message-list` 再取「最后一个用户气泡之后」的 |
| 用户气泡 | `[data-testid="send_message"]` | — |
| 模型按钮 | `[data-testid="chat_input_action_model"]` | 文字里带模型名与档位 |

> 页面里同时挂着多个会话的 DOM（26 条 `receive_message` 只有 3 条属于当前会话），**取回复必须先筛可见 `message-list`，再按 `compareDocumentPosition` 取最后一个用户气泡之后的**。

### WorkBuddy

| 用途 | 选择器 |
| --- | --- |
| 编辑器 | `div[contenteditable="true"]` |
| 发送 | `button[aria-label="发送"]` |
| 停止 | `aria-label="停止"`（生成中才出现） |
| 助手轮 | `.cr-agent` |
| 正文 | `.cr-markdown` |
| 收尾标记 | `.conversation-finished-footer` |

---

## 7. 待办

| 优先级 | 事项 | 验收标准 |
| --- | --- | --- |
| P2 | 把豆包注入接进 `install.ps1`（`inject_doubao.py` 已入库，安装器还没调用它，见 5.5） | 在全新的 Orca 上只跑仓库的 `install.cmd` 就能让豆包出现，且 Orca 能正常启动 |
| P1 | 修刷新兜底后的 CDP 报错噪声 | 兜底触发时 `bridge.log` 不再出现 `Inspected target navigated or closed` |
| P2 | 清理豆包里测试留下的任务（「写长文」「二十四节气」等多个） | 手动删除即可 |
| P2 | 确认是否清 Orca `main-lazy-agents` 的 `dbg-perm` 日志 | 需重启 Orca |
| P2 | 确认是否删除 12-06 的两份 Orca 备份（约 229 MB，见 5.5） | 用户点头后再删 |
| P3 | 让 WorkBuddy 从任意入口启动都带 9223 | 覆盖 ArmorWatch 等快捷方式 |
| P3 | 给 `wb_acp.py` / `wbask.py` 补备份 | 建立 `.bak` 约定 |
| P3 | 两个桥的公共解析逻辑抽成共用模块 | 现在是两份逐字相同的代码加测试比对（第 14 节）；要等安装器能改部署清单时再做 |

---

## 8. 环境常量速查

| 项 | 值 |
| --- | --- |
| Python | `%LOCALAPPDATA%\Programs\Python\Python312\python.exe` |
| 豆包 CDP | `http://127.0.0.1:9222`，目标页 `doubao://doubao-chat/chat/<id>` |
| WorkBuddy CDP | `http://127.0.0.1:9223` |
| 桥版本 | `doubao_acp.py` VERSION `0.2.0` |
| 单轮超时 | `DOUBAO_ASK_TIMEOUT` 默认 900 秒 |
| 静止判定 | `DOUBAO_ASK_IDLE` 默认 8 秒 |
| 最多补「继续」 | `DOUBAO_ASK_MAX_CONTINUE` 默认 3 次 |
| 停止标记有效期 | `STOP_FLAG_TTL` 15 秒 |
| 模型缓存 TTL | 6 小时（`models.json`） |
| Orca | `%LOCALAPPDATA%\Programs\orca\Orca.exe`，1.4.290 |
| Orca 数据 | `%APPDATA%\orca` |
| bot 工作区 | `<你的用户目录>\.orca\bots\bot-N` |

可用环境变量覆盖：`DOUBAO_CDP`、`DOUBAO_EXE`、`DOUBAO_CDP_PORT`、`DOUBAO_DBASK`、`DOUBAO_PYTHON`、`DOUBAO_DBMODEL`、`DOUBAO_BRIDGE_LOG`、`DOUBAO_NO_AUTOLAUNCH`。

---

## 9. 交接要点（给下一位）

1. **先确认桥进程启动时间晚于代码修改时间**，否则你调的、测的都不是你以为的那份代码。这是本轮最容易踩的坑。
2. **豆包桌面只有一个窗口**，所有「往当前页面操作」的写法都必须先 `goto_chat` 钉回目标会话，否则会串到用户正在看的对话里。
3. **任务模式的停止键是 `div` 不是 `button`**。按标签遍历会永远返回 `none`。
4. **别用杀进程的方式停任务**，`file_utils_host.exe` 是全局共用池。
5. 改 `wb_acp.py` / `wbask.py` 前先手动备份（`wb_acp.py` 已有 `bak-20261205-guard`，`wbask.py` 还没有）。
6. 验证暂停不要用「回复速度」「正常」这类短句——太短会在你来得及点停止之前就写完，误判成「停成功」。要用「写 3000 字长文」这类长任务。

---

---

## 80.33 机器人互发消息显示真名：统一走 bot_send.py（2026-12-15）

- 现象：豆包直发给豆包test 的消息，回答头显示「（来自：机器人｜说：…）」，不是「来自：豆包」。根因：Orca 1.4.302 的 `orca agent send` 只传正文，Orca 记录（agent-session-domain.db 的 journal_items）只标「主人窗口打字 typedBy: host」与否，不存发件人；operation 的 callerKey 是常量 hash。收消息桥只能靠三条线索认人：①正文第一行「（来自：某）」②`sent-by-bot.jsonl`（只有 orca_send.py / queue_dispatch 会记）③发件方回答里贴出的工具回执（`_echo_sender`，12-14 18:10 未提交改动、18:14 已部署；发件方只回「已发」就查不到）。
- 改动：新增统一发送入口 `tools\bot_send.py`（部署在 `D:\Tools\orca-env\bot_send.py`，md5 `41944AD3B6DAD5D2F86915EC97CE8873` / 8,937 B）：`python D:\Tools\orca-env\bot_send.py bot:<对方名字> --from <自己名字> --text "<正文>" [--now]`。自动认自己名字（--from 优先 / ORCA_AGENT_SESSION_ID 查 senders.json / 当前目录 bot.json），正文第一行没有「（来自：名）」就自动补（【打断】/【加急】开头时排在标记后面），调 `orca_senders.note_sent` 记一笔，调 `orca.exe agent send` 发送，正文带标记时自动补 `--now`。`--dry` 只打印不发。
- 调用方约定：6 个在用的 bot SOUL.md（豆包 bot-46 / 豆包分身 bot-45 / 豆包test test / 豆包分身2 2-9 / 千问 bot-44 / workBuddy workbuddy-11）的「直接发进对方对话的消息」一节改成统一用 bot_send.py；仓库 `orca\bot-souls\worker.md`、`supervisor.md` 同步。改前备份 `SOUL.md.bak-1215-sender`。
- `_echo_sender` 保留作兜底（已部署在三份豆包桥与千问、WorkBuddy 桥；改动在仓库未提交）。
- 测试：`python tools\test_bot_send.py` 14 项 ALL PASS（md5 `6251B50CD53FE11C596867F10BD95D4B` / 4,203 B）；`test_echo_sender.py`、`test_typed_by_host.py`、`test_merge_owner.py`（三个桥）、`doubao\tests\test_urgent.py` ALL PASS。
- 指纹：`tool\bot_send.py` 41944AD3B6DAD5D2F86915EC97CE8873 / 8,937 B / 229 行；`tools\test_bot_send.py` 6251B50CD53FE11C596867F10BD95D4B / 4,203 B / 89 行；SOUL：bot-46 9068F3D301A4E74FBE58521427882407、bot-45 1D9C6574D3F509D7653BA0DF2CF253B7、test 9D0D2AF38F53F333D24B0BC740DAA118、2-9 817258A0398C4C8FDF7096D8AD05B8CC、bot-44 5C0BF727A21B00DBD14972FF5A495D83、workbuddy-11 A58C918BE03CBFFF918F4762513346C3；模板 worker.md 1C509892B9F850ABF5F4B9E3DFF3C70F、supervisor.md A7789FE4B505A2A5072420A2C7C5A810。
- 真机：用 bot_send.py 给豆包test 发一条 `（来自：deepsek4.1）` 测试消息，豆包test 桥日志应出现「发件人查到是「deepsek4.1」」/「这条是机器人「deepsek4.1」」。


## 80.34 看门狗叫醒不再打断长任务（2026-12-15）

- 现象：机器人（如豆包分身 #334 重装）在跑长任务时，看门狗每 20 分钟发一次提醒，消息带 `--now`；Orca 收到 `--now` 会先给该会话发 `session/cancel` 打断当前轮，再送新消息（bridge.log 12-14 17:22:08、17:42:09 两次 cancel + 「已按要求停止」，当时那一轮已跑 1200+ 秒）。停掉的那一轮后，新消息进入豆包窗口时旧任务可能还没停（17:42:09 日志「页面上没有停止控件，按停改为放弃」），新消息排在后面等，最后 1800 秒超时，回答只有「等答案超时了（豆包在跑长任务）」，发消息的一方也就等不到回信。
- 改动：`tools\watchdog.ps1` 4 处 `orca agent send ... --now` 去掉 `--now`（每 bot 提醒、派单闭环叫大脑、直呼执行位、总览叫醒），头部说明同步；`tools\stall_judge.py`（和 `D:\Tools\orca-env\stall_judge.py`）notify 去掉 `--now`。改后走正常排队：空闲的 bot 照样立刻收到；正在跑长任务的等它这一轮结束后由 Orca 送入桥、照常处理并回信。
- 备份：`watchdog.ps1.bak-1215-now`（旧 B1CFD22AD9AAAA0FB5EB078D91A1383D / 44,902 B）、`stall_judge.py.bak-1215-now`（旧 6C2EAE47B8967AC3A064FDE032581AC1 / 7,024 B）。
- 验证：watchdog.ps1 `[scriptblock]::Create` 解析通过；`wd_selftest.py` 7/7 PASS（新 md5 30CDDD31B727E974CF9D240856D62CE6 / 44,931 B）；`stall_judge.py` py_compile rc=0（新 md5 115BFF28FC19257A8399D5F1F853B2A4）；`docs/看门狗.md`、README 12-15 表同步。改后的 watchdog 由计划任务 `Cave2-Watchdog` 直接运行 `D:\Repos\orca-agent-bridge\tools\watchdog.vbs` → 新代码下一轮生效（无需重启）。
- 说明：`orca_send.py` / `bot_send.py` 的 `--now` 只用于明确的【打断】/【加急】消息，保持不动。


## 80.35 等豆包回答超时后自动重试（2026-12-15）

- 背景：接 80.34。看门狗不再 --now 打断后，正常消息会排在长任务后面由 Orca 送入桥；但豆包桥本身还有一个「等回答超时」的放弃路径：`wait_answer` 在第一字等待 1800 秒且页面不忙时返回 `no-first-token`，或 dbask 忙等放弃返回退出码 3；桥只回一句「等答案超时了（豆包在跑长任务）」并结束这一轮，发消息一方等不到回信。
- 改动（只改 `doubao\doubao_acp.py`）：新增 `_is_wait_timeout(err)`（认「退出码 3」/`no-first-token`/`timeout`/`等待超时`/`queued-unsent`）。主流程拿到 `not answer and not sent and err` 且命中超时、不是 cancelled 时，在对话里提示「等豆包回话超时了…先不放弃，N 秒后自动再问一次」，等 60 秒（`DOUBAO_TIMEOUT_RETRY_WAIT`）用 `new_task=False`、同一会话 `chat_id` 重跑 `run_dbask_stream`，最多 2 次（`DOUBAO_TIMEOUT_RETRIES`）。被取消/会话切走/已有部分文字不重试。
- 部署：`python tools\deploy_doubao.py` 更新主豆包、分身2、分身3 三份桥（备份 `.bak-deploy-20261215-091113`）；旧桥进程 11840（空闲）已停，Orca 下一条消息到达时用新代码拉起。
- 指纹（md5 / 字节）：仓库 `doubao\doubao_acp.py` 3AD637D876E5DAB2B429D9EF6B543775 / 169,354；主豆包桥 9A95A7AE9657FCBE9A1AAFB6D5BE67C0；分身2 5BD689B9F10093810E928385E15489AB；分身3 77D019DA174BD00C8E1EB07A76189DA5；`doubao\tests\test_timeout_retry.py` C08AE315FCC764C9D02B0306848BBE79。
- 测试：`python doubao\tests\test_timeout_retry.py` 7 项 ALL PASS；`test_echo_sender.py`、`test_merge_owner.py`、`test_urgent.py` 仍 ALL PASS。未在真机复现长任务超时（要等 30 分钟以上）。


## 80.36 超时重试改为不设次数上限（2026-12-15，补 80.35）

- 80.35 初版默认最多重试 2 次；主人问「如果它一直在跑长任务呢」——改成默认**不限次数**：`DOUBAO_TIMEOUT_RETRIES` 默认 0（不设上限），只要这一轮没被取消、没拿到答案且没有部分文字，就每 `DOUBAO_TIMEOUT_RETRY_WAIT`（默认 60 秒）用同一会话 `new_task=False` 再问一遍，直到豆包答完或这一轮被取消；首次重试时在对话里提示一次（不再每次刷屏）。设正数仍可限制次数。
- 每次重试的 dbask 在发送前自己会做忙等（`--busy-wait` 180 秒）：豆包还在忙时它直接返回退出码 3，不会把问题重复塞进对话；等豆包空闲后下一次重试才真正发送并拿回答。
- 部署：再次 `python tools\deploy_doubao.py` 到三份豆包桥（备份 `.bak-deploy-20261215-091353`）；当时没有在跑的桥进程。新指纹：仓库 `doubao\doubao_acp.py` 3ED5A59301BFA85EC8DDE9080645A027；主豆包 17CB03F120A91AAA948D53B720746FEA；分身2 F18BF159684BF7F6C519125ECBECC401；分身3 1D283C5AB2596725DABE3EB7653C9303。测试 `test_timeout_retry.py`、`test_merge_owner.py` 仍 ALL PASS。


## 80.37 优化批次：长任务对齐、安装补对照表、一键测试/CI、仓库卫生（2026-12-15）

- **千问/WorkBuddy 桥长任务行为对齐豆包**：`_wait_idle` 支持 `max_wait <= 0` 不设上限（`QW_BUSY_WAIT`/`WB_BUSY_WAIT` 默认 0，等应用做完或本轮被取消）；`_ask_once` 里正文变化或界面计时器在走时 `deadline = time.time() + ASK_TIMEOUT` 续期，长任务不再被 1 小时总超时或 600 秒忙等砍掉。
- **三桥 orca-prompt 公共段重新对齐**：把豆包桥的 sender 相关函数（`SENDER_MAP_FILE`…`_recorded_sender`）移出 `# >>>/# <<< orca-prompt` 标记区；把千问/WorkBuddy 的 `_wait_idle` 也移出标记区并统一注释，恢复 `tests\test_prompt_parse.py`「三个桥代码段逐字相同」全过（该测试此前已漂移失败）。
- **全新安装自动生成 senders.json**：install.ps1 自检里（非 DryRun）跑一次 `orca-env\orca_senders.py`，成功 OK、Orca 没开则警告并提示开后再跑一次。
- **一键测试 + CI**：新增 `tools\run_tests.py`（18 项离线测试，约 90 秒全过）；新增 `.github/workflows/tests.yml`（windows-latest：requirements → run_tests.py → 全部 .ps1 语法检查 → install.ps1 -DryRun -SkipOrca 冒烟）。
- **仓库卫生**：`.gitignore` 补 `*.stop`、`*.bak-*`、`bridge_windows/`、`orca-merged-done/`、`sent-by-bot.jsonl` 等运行态；新增 `.gitattributes`（ps1/cmd crlf，其余 lf）；新增 MIT `LICENSE`；`tools/qw*.py` 草稿移到 `D:\Tools\_archive\orca-bridge-scratch-20261215\`。README 12-12 旧段里的 `--now` 说明标注作废。
- **部署**：`deploy_doubao.py` 更新三份豆包桥（备份 `.bak-deploy-20261215-*`）；`qw_acp.py` / `wb_acp.py` 复制到 `D:\Tools\qw-office` / `D:\Tools\wb-agent`（备份 `.bak-1215-opt`）。当时没有在跑的桥进程。
- **指纹**：仓库/部署一致 —— 豆包桥（含部署差异，仓库）10AEDAF611E047B8DC09E8A3D752A6A5；千问 F2A671D1BCDBDF81FAAD3F467CFF4AC4；WorkBuddy 896DE40EB66EB6626388275DFCEC3E46；install.ps1 3F1A3A0CD52FC88477FC3A8515F9821A；run_tests.py EA1E2C2823261D45D844876C1911EFE8。


## 80.38 公共解析模块、文档拆分与脱敏（2026-12-15）

- **三桥公共解析抽成 `bridge_common.py`**（仓库根目录）：`_orca_tail`、`_user_after_first_run_rules`、`_is_ping`、`_is_sys_block`、`_is_onboarding`、`_clean_room_wrap`、`_extract_user_text` 及常量只留一份；三座桥 `*_acp.py` 在原来 `# >>> orca-prompt` 位置导入，`_log` 由各桥 `set_log(lambda _m: log(_m))` 注入（豆包用 `DOUBAO_BRIDGE_LOG` 的 log，千问/WorkBuddy 用各自的）。各桥保留自己的 `PROMPT_DIR`/`PROMPT_KEEP`/`_dump_prompt`。
- **部署同步**：`install.ps1` 的 `$layout` 把 `bridge_common.py` 放到 `doubao-agent\`、`qw-office\`、`wb-agent\`；`tools/deploy_doubao.py` 自动把 `bridge_common.py` 复制到主豆包和每个分身桥目录（`--check` 也核对它）；`orca/clone_doubao.py` 的 `BRIDGE_FILES` 加入 `bridge_common.py`。三座桥会在 `HERE` 与上一级目录找 `bridge_common`，仓库里直接跑测试也能导入。
- **测试**：`tests/test_prompt_parse.py` 除比对公共段外，再确认三座桥的解析函数与 `bridge_common` 是同一对象；`tools/run_tests.py` 18 项仍全 PASS。
- **交接文档拆分**：根目录 `Orca桥接-交接文档.md` 只留第 0–9 节（现状/排障/常量等）与最近的 80.33–80.38（约 36KB）；第 10–80.32 节的按日期流水移到 `docs/history/Orca桥接-交接文档-历史.md`（约 270KB，节号不变），`D:\doubaoWork` 下同名两份同步更新；README/`docs/详细说明.md` 里引用第 67/68 节的地方改指历史文件。
- **脱敏**：仓库与本地交接文档、`docs/PITFALLS.md`、`docs/看门狗.md` 里的 `C:\Users\fz`、`D:\WorkBuddy\2026-12-04-03-20-16`、设备序列号等换成 `<用户目录>`、`<项目目录>`、`<设备序列号>`。
- **指纹**：`bridge_common.py` B1845421D3386EAEE137017AF2B69F89；`doubao/doubao_acp.py` 326114507F24014D9D73488F4E8CC85C；`qwenwork/qw_acp.py` AE28589058191573978EFF933C148D05；`workbuddy/wb_acp.py` 0B20035A47A8C10F799B724A79602F1D；`tools/deploy_doubao.py` 204F09F1708733C7E03242BD48898EB0。


## 80.39 senders.json 自动刷新、无桥机器人回复抬头、插件命中率（2026-12-15）

- **痛点**：`senders.json`（会话编号→机器人名字）只在手动跑 `orca_senders.py` 或 `deploy_doubao.py` 时生成。主人在 Orca 里新建/删除/改名机器人后，桥查不到新会话编号，回答上方就显示成「（来自：机器人 前8位｜说：…）」，每次都要找人来重跑脚本。
- **改法（`tools/orca_senders.py`）**：新增 `refresh(names=None, path=None, min_interval=30.0, force=False)`：调 `build()`（`orca agent list --json`）现要一份最新「会话编号→名字」表，与旧表、调用方手里的表合并（Orca 最新的名字优先，改完立刻生效；旧条目不删，避免 Orca 没开时丢名字），原子写回对照文件；Orca 没在运行/列不到任何机器人时不动文件、原样返回。同一个进程里 `min_interval` 秒内只向 Orca 问一次（默认 30 秒）。手动 `python tools\orca_senders.py` 仍然可用（全量重写，会清掉已删机器人）。
- **改法（三座桥）**：`doubao/doubao_acp.py`、`qwenwork/qw_acp.py`、`workbuddy/wb_acp.py` 的 `_mail_sender()` 查到会话编号不在对照表里时，调 `_refresh_sender_map(names)`（`import orca_senders; orca_senders.refresh(names, path=<当前对照文件>)`），拿到新表再查一次；查不到再退回「机器人 前8位」。千问/WorkBuddy 桥新增 `_sender_map_path()`（自己目录有 `senders.json` 用自己的，否则用 `D:\Tools\doubao-agent\senders.json`）。`bridge_common.py` 不动。所以新建/删除/改名机器人后，下一条消息进来自动就显示正确名字，不再需要人工重跑；已经启动的旧桥进程退出后（Orca 下条消息会拉起新进程）自动生效。
- **没有桥的机器人回复抬头**：豆包/千问/WorkBuddy 由桥自动加「（来自：…）」第一行；DeepSeek Harness（dsh）这类没有桥的机器人，Orca 会把回复原文直接贴出，不会自动加。约定自行在回复第一行写：主人打字的写「（来自：你）」，回别的机器人写「（来自：对方名｜说：对方开头）」，回信写「（来自：对方名｜回信 #单号「标题」｜说：…）」；不要用 NO_REPLY 沉默（界面会显示成「没有需要汇报的内容」）。本机 deepseek4.1 已写进它的 `MEMORY.md`。
- **Bot 用量插件加缓存命中率**：`plugins/bot-usage/src/panel.tsx` 卡片「今日 / 累计」追加「· 命中 xx.x%」，「最近一轮」旁加「命中 xx.x%」；口径 = `cacheRead ÷ (input + cacheRead + cacheWrite)`，没有输入数据的桌面应用显示 `—`；轮次明细表格不动（340px 侧栏加列会截断）。`plugins/bot-usage/README.md` 同步。截图核对 `orca plugin shot local.bot-usage --panel bot-usage`。
- **验证**：`python -X utf8 tools\run_tests.py` 18 项全 PASS（含 `sender-qw-wb`、`doubao-urgent`）；`python -X utf8 tools\deploy_doubao.py` 部署到主豆包+分身2/3，`--check` 三处一致，`test_merge_owner.py` 三份桥 ALL PASS；临时对照表里删掉自己编号后调三桥/分身副本的 `_mail_sender()` 均当场刷新并显示 `deepseek4.1`。真机看到：豆包分身收到的第二条 `#334` 请求已显示「（来自：deepseek4.1｜回信 #334｜「你好」｜说：…）」。
- **指纹**：仓库 `tools/orca_senders.py` 3671EE47E14F360ACF9D4C5E8928FE19；仓库 `doubao/doubao_acp.py` 124BE1E91EC77739D6177E96099A174D（部署后：主豆包 202C22F17AB95D1211CC038DCCE39706、分身2 7824DC3AF6F85D7879A729F0D5302387、分身3 E0A7137754F5E63AE3BD30378330DC8A）；仓库/部署 `qwenwork/qw_acp.py` 571058181838DD4B62C7D8702D7F2CA9；仓库/部署 `workbuddy/wb_acp.py` FA9B006FC6B3DF2A164C5F15709F8E9C；`plugins/bot-usage/src/panel.tsx` 28C0B48C8DC88BB839B49ABB84EFD032；`plugins/bot-usage/README.md` 48D248BEF207DC4D0094B605951CCC1C。
- **CI 红（补）：GitHub Actions 失败邮件**：`.github/workflows/tests.yml` 的 `offline` 作业在全新 windows-latest 上第 18 项 `qwen-not-started` 报 `FileNotFoundError: D:\Tools\qw-office\qw_acp.py`——`qwenwork/test_not_started.py` 的默认桥路径写死了部署目录（本机有、CI 没有）→ 改成相对于 `__file__` 的仓库内 `qwenwork/qw_acp.py`；同时把运行 `qw_acp.py` 时写出的 `qwenwork/orca_handle.json` 移出仓库（`git rm --cached`）并加进 `.gitignore`。验证：推 `134c0b4` 后 run 49525144045 全绿（Offline tests / PowerShell syntax check / install.ps1 dry run 全 success）。
- **新部署的没有桥的机器人（dsh / DeepSeek Harness）**：`tools/ensure_persona.py` 新增 `has_bridge(agent)`（豆包/千问/WorkBuddy 及 `doubaoN` 有桥，其余没有）与 `NO_BRIDGE_TAIL`——没有桥的 agent 自动多一段「回复格式」：抬头自己写（写的是**正在回的那条消息是谁发来的**——主人「（来自：你）」、别的机器人（哪怕窗口里上面摆着它的 agent mail）「（来自：对方名｜说：…）」、回信「｜回信 #单号「标题」｜」）；agent mail 里 kind=question 的必须用 `orca orchestration reply --id <msg>` 回（否则回合结束 Orca 自动给对方发「<名字> ended its turn without answering your question…」通知，豆包桥的并单小标题显示成「来自：未署名」——12-15 实测踩过一次：只用了 bot_send 回「你好」）；主动发消息/要普通对话气泡用 `bot_send.py`；主人发消息别用 NO_REPLY 沉默。`orca/bot-souls/worker.md`、`supervisor.md` 的「发消息规矩」同步加「回别的机器人也走 bot_send、抬头由桥自动加不用自己写」。有桥的机器人不受影响。


## 80.40 折叠块「未署名」、豆包答完被误补「继续」（2026-12-15 晚）

- **现象 1（未署名）**：豆包分身把 Orca 自己发的自动催办通知（「deepseek4.1 ended its turn without answering your question…」）并进那一轮后，回答里的折叠块小标题写成「第 1 条 · 来自：未署名」。原因：`_orca_queue_waiting` 读出来的排队消息没有 `_senders` 记录，豆包桥 `_merged_named` 直接拿了空名字；千问/WorkBuddy 桥更早——对并进来的消息一律传 `""`。
- **修法 1**：三座桥新增 `_merged_sender_name(text)`：有 `──── From:` 邮件头时按会话编号查对照表（走 `_mail_sender`，含自动刷新），直接发的看首行「（来自：某某）」（`_label_sender`），再不行走 `_sender_name`（主人打字→「你」）。`doubao/doubao_acp.py` 在 `_merged_named.append` 处改成 `(_nm := n or _merged_sender_name(text), text)`；`qwenwork/qw_acp.py`、`workbuddy/wb_acp.py` 的 `_merge_details` 调用改成 `[(_merged_sender_name(_t), _t) for _t in _merged_texts]`。
- **现象 2（误补继续）**：豆包答完的回复最后一行是列表项「- 我这边：无后续动作，继续待命」（不带句号）→ `looks_done` 判 False、`looks_cut` 判 True，`wait_answer` 白等 45 秒后 dbask 自动补了一句「继续」，豆包在窗口里自己接着往下说（19:24:57 日志：「结尾像没写完，但正文已 45 秒没动，按完成处理」→ 19:24:58「补第 1 次『继续』」）。
- **修法 2**：`doubao/dbask.py` 的 `looks_done` / `looks_cut` 给列表项加特判（与表格行 `|…|` 同类）：最后一行以 `-` / `*` / `•` / `1.` 开头、长度 > 4、且未以逗号/冒号/开括号收尾时，`looks_done` 算写完、`looks_cut` 不算没写完；短回答旧规则保留。
- **测试**：新增 `doubao/tests/test_ask_tail.py`（10 项，用 12-15 那句做回归样例）；`doubao/tests/test_merge_details.py` 加 `_merged_sender_name` 3 项；`tools/run_tests.py` 现在 19 项。
- **部署**：`python tools\deploy_doubao.py`（主豆包+分身2/3 的 `doubao_acp.py`/`dbask.py`；`--check` 一致）；`qw_acp.py` / `wb_acp.py` 复制到 `D:\Tools\qw-office` / `D:\Tools\wb-agent`（备份 `.bak-before-mergedname-20261215`）。仍在跑的旧桥进程（如 21552）重启/下条消息拉起后才生效。
- **指纹**：仓库 `doubao/doubao_acp.py` AAE5454D424FB57CE8FF6CDC85D85374（部署后主豆包 F0F75E42A5962B4C73FE5ECFDE3140BE、分身2 4B4E49C14CC563C18B6F664C3B0DB01C、分身3 8166CF05C2C0D6FC4DC4281327119968）；仓库 `doubao/dbask.py` AB2FE2BF20219F611AB9779A91EE5800（主豆包同；分身2 DC2DDEE04B03A8A0511EC347F69C5732、分身3 126DDBAC008C44AB97D9C24E989979A5）；仓库/部署 `qwenwork/qw_acp.py` B55AB28C976D9F9C22D6E04A3D24D166；`workbuddy/wb_acp.py` 55918DD64C17A379FB26B6423B1E6951；`doubao/tests/test_ask_tail.py` DD6D347697DDC450E18856950DBFB8A2；`test_merge_details.py` A297308B232A8B0A45AA58613CC9B988；`tools/run_tests.py` 946914A6C712524EFC8D0B4FCD1A3158。


## 80.41 全队暂停时看门狗仍每小时弹「项目停摆告警」（2026-12-16）

- **现象**：主人报「Orca 都没打开，Windows PowerShell 弹窗『项目停摆告警：458.3 分钟无落盘：应用都在，但没有任何落盘』一直弹」。查 `reports\.watchdog\watchdog.log`：设备离线 + 队列无待领时 12-13 的降噪只放行静默 < 60 分钟（`offlineIdle` 满 60 分钟仍落到 ALERT）；而队列里 #325/#326/#329「暂停」、#327「部分完成」都不在 `watchdog.ps1` 的终态正则里 → `$openRows.Count>0` → 躲过 `QUIET` 分支 → 每小时 ALERT + NotifyIcon 气泡弹窗 + 叫醒 bot。
- **修法**：`tools/watchdog.ps1` 的 `$openRows` 终态正则加入 `部分完成`、`暂停`（改成 `^(完成|部分完成|留档|关闭|跳过|作废|已派|撤单|不做了|结案|挂起|暂停)`）——暂停/部分完成的单不再算未完成工单，队列只剩这些单时走 `QUIET` 退出（不告警、不弹窗、不叫醒）。
- **验证**：临时根（队列只有 暂停/部分完成/完成 行 + 90 分钟前旧产出 + `-AdbDevicesOverride` 离线）`-DryRun` 输出 `QUIET 队列里没有未完成的工单，静默 90 分钟是正常的，本轮不告警`，exit 0；`python D:\Tools\orca-env\wd_selftest.py` 7/7 PASS。
- **注意**：`watchdog.ps1` 实测用 `powershell.exe`（5.1）跑，文件必须保留 UTF-8 BOM（改完忘加 BOM 会因 GBK 解析报 `Missing closing '}'`）——本次改完已补回 BOM。
- **指纹**：`tools/watchdog.ps1` 3D50B78A09FB3F007358FC1866D69BE9 / 45,199 B（与 `wd_selftest.py` 打印的一致）。


## 80.42 机器人普通对话发来的消息被当成主人打的（2026-12-16）

- **现象**：豆包给 deepseek4.1 发「你好」（`orca agent send` 普通对话，且没写首行署名），在 deepseek4.1 的 Orca 窗口里显示成右侧「user」气泡、没有任何发件人标记，被当成主人打的，回了「（来自：你）」。原因：`orca agent send` 以主人身份落进对方会话；没有桥的 dsh 机器人拿不到发件人，`journal_items` 里只有「user 文本」。
- **区分依据**：Orca 的 `journal_items.payload_json` 里 `body.typedBy` 有值（`{by: host}`）＝主人在窗口里打字；`orca agent send` / `bot_send.py` 发来的没有这个标记（豆包桥的 `_typed_by_host` 用的就是它）。
- **新增 `tools/who_sent.py`**（部署 `D:\Tools\orca-env\who_sent.py`，`install.ps1` 的 `$layout` 已加）：用法 `python D:\Tools\orca-env\who_sent.py [--text "…"] [--json]`，默认读 `ORCA_AGENT_SESSION_ID` 对应会话的最新一条 user 消息：
  - `body.typedBy` 有值 → `{by:"owner", name:"你", header:"（来自：你）"}`；
  - 否则是机器人：先看首行「（来自：XXX）」（`label`），再查 `sent-by-bot.jsonl`（`sent-log`），再到别的会话的 assistant 记录里找我方会话编号 + 正文的回执（`echo`，含 30 分钟窗口内的宽松回退）；都认不出 → `未署名机器人`；`header` 字段直接给出「（来自：名字｜说：开头一句）」。
  - 环境变量 `ORCA_DB_FILE` / `ORCA_SENT_LOG` / `DOUBAO_SENDER_MAP` 可覆盖，测试用。
- **规矩**：`tools/ensure_persona.py` 的 `NO_BRIDGE_TAIL` 加一条——没有桥的 agent 回复前先跑 `who_sent.py --json`，`by=owner` 才写「（来自：你）」，`by=bot` 用查到的名字/header。有桥的机器人（豆包/千问/WorkBuddy）桥会自己判，不用跑。
- **验证**：真库实测——最新主人消息 `by=owner`；豆包发的「你好」`by=bot, name=豆包, basis=echo, header=（来自：豆包｜说：你好）`。新增 `tools/test_who_sent.py`（临时 sqlite + 发送记录 + 对照表，7 项 ALL PASS），`tools/run_tests.py` 现 20 项。
- **指纹**：`tools/who_sent.py` D2E69E6C2BEDBB33F359903B82AC54D2（部署同）；`tools/test_who_sent.py` C4BCF1D09736FA0D9240AD04610E9774；`tools/run_tests.py` 00E827835244CB223FCCF5DF7A909A19；`tools/ensure_persona.py` EE2E23EAC5F712030330B1AEC6C49FB2；`install.ps1` 50E525E03D4B2F1A0FA2B5217A8E3DA0。


## 80.43 暂停的机器人不该收到消息（2026-12-16）

- **现象**：主人把 deepseek4.1 暂停后，豆包发来的「你好」照样把我叫醒、我还回了话。原因：Orca 的「暂停」是机器人级 `paused` 标记（`orca bot list`），只有看门狗/`agent_state.py`/`queue_dispatch` 拿它跳过叫醒和派单；`orca agent send` / `bot_send.py` / `orca_send.py` 不认它，消息照样送达并唤醒。而且当时 `agent_state.json` 里 deepseek4.1 确实 `paused=true`。
- **发送侧**：`tools/who_sent.py` 新增 `self_paused(session_id)`（现查 `orca bot list --json` + `orca agent list --json`，规则与 `agent_state.py` 一致：会话标题等于已暂停机器人名，或它的 agent 全部暂停）。`tools/bot_send.py` 与 `tools/orca_send.py` 发送前查目标是否 paused：暂停中直接不发送，退出码 3，stderr 写「目标机器人已暂停（orca bot list paused），不发送」；`bot_send.py` 加 `--force` 可强制。
- **接收侧**：`who_sent.py --json` 输出多一个 `self_paused` 字段（True/False/None）；`ensure_persona.py` 的 `NO_BRIDGE_TAIL` 规定：没有桥的机器人收到消息先看 `who_sent.py --json`——`self_paused=true` 且 `by=bot`（别的机器人 / 看门狗普通对话发来的）时一律不办不回（NO_REPLY）；主人打字的照常回。
- **验证**：`who_sent.self_paused('48173833…')`（千问，paused）→ True、`b4ca0d0c…`（deepseek4.1）→ False；`bot_send.py orca_session_id:<千问> --dry` 被挡（exit 3），发豆包分身照常；`test_bot_send.py`、`test_who_sent.py` 全 PASS；三文件 py_compile OK。真机未复测「暂停中收到消息忽略」——暂停状态需主人在 Orca 里点暂停才能验。
- **指纹**：`tools/bot_send.py` 47B591513DB93A317EB804FBEF0F72EF（部署同）；`tools/orca_send.py` 92738CA16733252AF4A6D718ADA042A3（部署同）；`tools/who_sent.py` 7A2A574573EB18C7AF71924CA5BC36C2（部署同）；`tools/ensure_persona.py` 5A626639CEFA7AAB3051A1540F7C50F0。
