# Orca 桥接（豆包 / WorkBuddy）交接文档

> 日期：2026-12-05 首版，2026-12-06 多次更新（最近一次 09:20）
> 范围：Orca 客户端把「豆包桌面版」和「WorkBuddy」当作原生聊天 agent 使用的本地桥
> 状态：暂停传导、首轮设定、请求解析均已通过完整回归（第 14 节）；**一键安装还没接入豆包注入，全新 Orca 需手动跑 5.5**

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
| Python | `C:\Users\fz\AppData\Local\Programs\Python\Python312\python.exe` |
| 豆包 CDP | `http://127.0.0.1:9222`，目标页 `doubao://doubao-chat/chat/<id>` |
| WorkBuddy CDP | `http://127.0.0.1:9223` |
| 桥版本 | `doubao_acp.py` VERSION `0.2.0` |
| 单轮超时 | `DOUBAO_ASK_TIMEOUT` 默认 900 秒 |
| 静止判定 | `DOUBAO_ASK_IDLE` 默认 8 秒 |
| 最多补「继续」 | `DOUBAO_ASK_MAX_CONTINUE` 默认 3 次 |
| 停止标记有效期 | `STOP_FLAG_TTL` 15 秒 |
| 模型缓存 TTL | 6 小时（`models.json`） |
| Orca | `C:\Users\fz\AppData\Local\Programs\orca\Orca.exe`，1.4.290 |
| Orca 数据 | `C:\Users\fz\AppData\Roaming\orca` |
| bot 工作区 | `C:\Users\fz\.orca\bots\bot-N` |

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

## 10. 2026-12-06 补记（本轮改动与状态修正）

- 第 4.1 节那三条（停止标记 TTL、dbask 启动清标记、首轮失败把设定放回去）**代码已经在位**，状态从「已改码未复测」更正为「已实现 / 待真机回归」。
- 12-06 同批落地的还有：system prompt 路径归一化（Orca 每轮把 `run-XXXX` 写进设定，不归一化就每轮都当首轮、重复灌 3000 字）＋首轮裁掉 `## Tools` 段；`wb_acp/wbask` 的取消与 stdin EOF 按停、日志轮转、草稿保护、发送三道防线、`--stop`。这些都已推到 GitHub（提交 `1907808`）。
- 本轮两处改动：
  1) `dbask.py`：`--new` 之后不再死等会话 id（`20×0.4s` → `5×0.3s`），拿不到就先发送、发完用原有的 `8×0.4s` 补取。首轮最多省 8 秒；命中时会打日志「新建任务后还没拿到会话 id，先发送、发完再补取」。
  2) `doubao_acp.py`：`apply_config` 改成后台线程。原来在主线程同步等 dbmodel（最长 60 秒），期间 stdin 不被读，`session/cancel` 只能排队——表现就是「点了暂停要等好几秒」。单测结果：调用 1 毫秒返回，0.8 秒后补推 `config_option_update`。
- 仍未做：真机跑一轮「长任务 → 暂停 → 下一轮首发」的完整回归；首轮实际省几秒要等下一轮对话看 `bridge.log` 的时间戳。
- 交接要点第 5 条更新：`wb_acp.py` 现有 `wb_acp.py.bak-20261205-guard`；`wbask.py` 仍无备份，改前请手动复制。

---

## 11. 2026-12-06 追加（本地已实现、GitHub 已同步）

- 4.1 的三项都已经在代码里：`STOP_FLAG_TTL = 15.0`、每个 dbask 启动先 `os.remove(dbask.stop)`、首轮没拿到答案时把常驻设定放回并重置 `first`。**仍然缺的是一次完整回归**（长任务→暂停→下一轮首发），不是缺实现。
- 首轮慢：`dbask --new` 之后只探 1.5 秒会话 id，拿不到就先发、发完再补取，省掉最多 8 秒。实测那一轮 25 秒里有 9 秒耗在死等 URL 上。
- 按停慢：`apply_config`（切模型 / 推理强度）改成后台线程。原来在主线程同步等 dbmodel（最长 60 秒），期间 stdin 不被读，`session/cancel` 只能排在管道里，表现就是「点了暂停要等好几秒」。
- WorkBuddy「发送按钮点不动」（12-06 截图那次）：根因是输入框是 Slate.js。`execCommand('insertText')` 只改 DOM、Slate 的 model 不产生节点，按钮按 model 判空，于是永远 disabled。改成「真鼠标点编辑器中心 → `Input.insertText` → 校验 `[data-slate-leaf]` 有节点且按钮可点」，execCommand 只当兜底。
- 连带两处：`new_task()` 点完必须验证真的离开了原会话（`.cr-markdown` 归零），否则会发进上一条旧对话（当天真发进过 18 小时前的会话）；`Cdp.call()` 遇 WS 断开自动重连一次（WorkBuddy 渲染进程会自己重启，`WinError 10053`）。
- 细节写进仓库 `docs/PITFALLS.md` 第 15 节。
- 仓库里新增但 install.ps1 部署清单还没包含的：`tests/selftest_acp.py`、`tools/prune_bot_chats.py`。

## 12. 2026-12-06 05:25 追加：Orca 里两个 bot 卡在「正在回复」

现象：Orca 里 `豆包` 与 `WorkBuddy` 两个 bot 都挂「正在回复」；豆包桌面上那条常驻设定被当成用户消息，回了
`Hi! What should I start on?`；用户原话「怎么越改越差，之前都能连接的」。

两个真因（都已修）：

1. **开场白判定把真答案吞了**。`dbask.is_welcome()` 认 `hi! what should i start on`，而 `wait_answer()`
   里 `if cur and is_welcome(cur): cur = ""`；豆包这次真的回了这 27 个字符，于是 `last` 恒空，
   `if watch_quiet and (last or "").strip() and not busy` 永远不成立 → 进程一直等，还占着全局锁
   （`dbask --status` 也会跟着卡住）。改为**只在开跑 6 秒内**把开场白当噪声。
2. **Orca 的 onboarding 文本被当成用户问题**。新建 bot 的第一轮，Orca 只发「你刚被创建，做首次设置」这类
   宿主管控文本（实测 `blocks=2 lens=[1908, 56]`，剥完还剩 1778 字）。把它当问题发给豆包，豆包只能寒暄。
   现在按**块粒度**分类（`[Orca:` / `[Your SOUL.md` 开头的不算用户话），只有宿主管控、没有真实问题的轮次
   不叫豆包，直接回「（我在。直接说要做什么就行。）」，并保留 `first` 标记，下一轮真问题照常注入设定。

顺带加固：`wait_answer` 增加兜底——`busy` 卡在 thinking（任务模式没有「共用时」）时，正文 20 秒没动也按完成收工；
`wb_acp._ask` 同样加了 20 秒文本稳定兜底，不再依赖 `not cdp.busy()` 单一判据。

验证（ACP 层，等价于 Orca 发消息）：
- onboarding 轮 → 0.0 秒本地回复，不碰豆包；
- 豆包真问题 → 11.5 秒正确回答（`我是豆包，你可以理解为…`）；
- WorkBuddy 真问题 → 10.0 秒 `2+2 等于 4。`；
- `dbask.py` 直连 → 12 秒 `1+1 等于 2。`。
补充（同一天 05:26）：Orca 的 first-run 规则**不一定带 `]` 收尾**，实测 prompt 是「…Explain a feature when it comes up.\n\n？」。
按 `rfind("]")` 只切掉 187 字，剩下的规则连同用户的「？」被整段当成宿主管控丢掉，用户看到两条
「（我在。直接说要做什么就行。）」。现在改成：先按 `]` 切，切不动就按规则的最后一句
（`Start your first-run setup.` / `Explain a feature when it comes up.`）切，把用户的话从尾部抠出来；
只有一个标点（`？`、`...`）的轮次直接本地回一句，不再白开一轮豆包（实测那轮要 13 秒，豆包只会回
「当前目录是空的，不确定你想问什么」）。
表格不显示（12-06 05:40，用户反馈）：豆包/WorkBuddy 的答案是**真 HTML `<table>`**，桥直接读 `innerText`
会退化成「制表符分隔的一堆文字」，在 Orca 里就是一坨段落。现在取答案时先克隆节点，把每个 `table` 转成
markdown 竖线表（`| a | b |` + `| --- |` 分隔行），并保证表格前留一个空行（GFM 要求，否则不解析）。
`dbask.last_answer()` 与 `wbask.last_answer()` 都做了同样处理，实测输出 `表格\n\n| 格式 | 优点 / 缺点 |\n| --- | --- |`。


## 13. 2026-12-06 07:05 追加：群聊监工模式（WorkBuddy 指挥豆包）

Orca 的群聊可以让两个 bot 真正配合：一个当监工、一个当执行手，不需要外挂脚本。

**已经跑通的链路**（群「联通」，成员 豆包 + workBuudy）：
豆包写 `D:\Temp\orca-collab\step1.txt` 并回「第1步完成 → 路径」→ workBuudy 核对文件内容后回「@豆包 第1步已核对通过。第2步：写 step2.txt……」→ 豆包照做并回「@workBuudy 第3步完成 → 路径」→ workBuudy 8 秒后给出「三步核对全部通过」的汇总。老板只在第三步开头说了一句，其余全是两个 bot 自己对答。

**三条硬规则**（缺一条就断）：
1. 只有 `@名字` 才会唤醒对方，不 @ 只是贴在群里；而且按文本匹配，说明性文字里出现 `@豆包` 也会触发派发。
2. 催活必须给具体指令，豆包会拒绝空催：「没有第二步可做：这里没有任务定义……你反复催我也不会变出活来」。
3. 群消息对同伴是 150 字摘要（`replyChars`），长报告一律落盘，群里只传路径 + 三行结论。

**身份规则放在各 bot 的 SOUL.md**（`~/.orca/bots/<name>/SOUL.md`），模板见仓库 `orca/bot-souls/supervisor.md` 与 `worker.md`；注意 Orca 默认 SOUL 写的是「只读、只报告、不改任何东西」，不改掉执行手根本不会动手。

**新增第三个 agent 的三步**：
1. 入口：写成能 `--acp` 跑 stdio ndJSON 的程序（实现 initialize / session/new / session/prompt 即可）。已有 CLI 且 Orca 认识的 id（claude / codex / copilot / cursor / antigravity / dsh / opencode）直接装好放 PATH，不用改 Orca。
2. 垫片：Windows 的 CreateProcess 不能直接起 .cmd，用 C# 编一个转发 stdin/stdout 的 exe，再把 `<name>.cmd` 放到 `%APPDATA%\npm`（参考 `doubao/doubao_shim.cs`、`workbuddy/wb_shim.cs`）。
3. 注册：Orca 的 agent 名单在 `app.asar` 的 `...AgentSpecOrca=` 段里，需要补 spec（id/label/command/args）、启动选择器白名单与渲染层判定，脚本见 `orca/patch_orca.py`；改完重启 Orca，新建 bot 时就能选到。

---

## 14. 2026-12-06 09:20 追加：项目整理（请求解析、回归脚本、注入链、目录）

**背景**：07:52 Orca 被重装，豆包从智能体列表里消失，已按 5.5 恢复并推送 GitHub。之后用户反馈「问你是谁时多了一个回答」，原因是 Orca 把首轮设置指令和用户的话拼在同一条请求里，桥把两段都当成了问题。已修。

**1. 请求解析加固（两个桥）**
- 解析逻辑收成纯函数 `_extract_user_text(parts, user_parts)`，返回 `(用户的话, 类型)`，类型有 user / sys_only / ping / onboarding 四种。代码在两个桥里用 `# >>> orca-prompt` … `# <<< orca-prompt` 标出，**两份必须逐字相同**，`tests\test_prompt_parse.py` 会比对。
- 修掉一个会吞掉问题的缺陷：Orca 的 first-run 规则前缀没有 `]` 收尾时，旧代码把整条请求当成宿主管控丢掉，用户的话一起没了。
- 桥现在把每条请求的原文存到各自目录的 `prompts\` 下（默认保留最近 300 条，可用 `BRIDGE_PROMPT_DIR` / `BRIDGE_PROMPT_KEEP` 改）。再出现「答非所问」，先看这里的原文，判断是 Orca 没发对还是桥没解析对。

**2. 暂停时输出串进了协议通道**
- `dbask.emit()` 在流式模式下把 `{"type":"stopped","result":"clicked:1"}` 打到了 ACP 的 stdout，Orca 会把它当成一条协议消息。现在桥的 `send()` 固定写启动时保存的 `_REAL_STDOUT`，按停时的输出改道 stderr。

**3. 回归脚本**
- `tools\smoke_bridge.py`：走 ACP 协议直接和桥对话，与 Orca 发消息是同一条路。`--full` 依次跑「首轮问答 → 长任务 → 暂停 → 下一轮身份与算术」，`--bridge workbuddy` 换成 WorkBuddy，`--debug` 打印收发时间戳。
- 12-06 结果：豆包桥 `--full` 全部通过（首轮 14 秒；暂停 1 秒内确认，之后 6 秒正文没有增长；下一轮身份、算术都正确）；WorkBuddy 桥快速冒烟通过（10 秒）。

**4. 注入链合并**
- `D:\Tools\orca\inject_doubao.py` 取代原来的四个脚本，见 5.5。`tools\verify_inject_doubao.py` 用原版备份在临时目录重跑一遍，和线上逐字节比对。

**5. 目录整理**
- 本机 `D:\Tools` 下 103 个一次性探针脚本移到了 `D:\Tools\_attic\`（按 orca / doubao-agent / db-v2 / wb 分组，里面有 `说明.txt`），需要时移回原目录即可。正式流程用到的脚本都没动。
- 仓库里被取代的旧补丁移到了 `orca\legacy\`，README 已标注不要直接运行。
- 没有归档、仍留在原目录的：`patch_dbg_perm.py`、`patch_native_chat.py`、`patch_rows.py`（`D:\Tools\orca`），`jail2*`（`D:\Tools\db\v2`，正在运行），以及各目录下的 `test_*.py`、`fake_dbask.py`、`make_icon.py`。

**没有做的**：`install.ps1` 按用户要求本轮不动；备份是否删除等用户确认（第 7 节）。

---

## 15. 2026-12-06 10:30 追加：桌面工具「orca智能体增加」

**用户的设想**：桌面放一个「orca智能体增加」，双击后填路径、扫描；遇到 Claude、DeepSeek 这类 Orca 自带的智能体就处理，遇到豆包、WorkBuddy 这类就按桥接的方式建机器人。原设想还要在「新建 bot」的智能体下拉框里加一个「手动添加」按钮。

**这次做了第一步（桌面工具），按钮留到以后**。原因：Orca 的智能体名单写死在安装文件里（主进程 `var Ubr=[…]`，没有配置文件入口），下拉框里的按钮本身也要靠改 Orca 安装文件才能加上，Orca 每次升级都会被覆盖；而且第一次必须先在桌面运行工具，按钮才会出现。

**文件**
- `D:\Tools\orca\agent_adder.py`（仓库 `orca\agent_adder.py`）：tkinter 窗口。`python agent_adder.py --scan [路径]` 可以不开窗口直接扫描。
- 桌面快捷方式「orca智能体增加」（`D:\App\OneDive\OneDrive\桌面\orca智能体增加.lnk`）：目标 `pythonw.exe` + 上述脚本，图标用 Orca 的。它不在仓库里，换电脑要手动再建一个。

**扫描与动作**
- Orca 自带智能体 19 个，按启动命令在 PATH 上查找。没装且 Orca 给了 npm 包名的 12 个可以一键安装（确认后开命令行窗口执行 `npm install -g <包名>@latest`）；其余 8 个（Claude、Cursor、Antigravity、Goose、Hermes、Factory Droid、Cline、Devin）Orca 没给安装命令，只报告状态。
- 豆包：读 `app.asar` 判断有没有 `DoubaoAgentSpecOrca=`，没有则可一键运行 `restore_doubao.py`；有条目但缺 `%APPDATA%\npm\doubao.exe` 则提示跑 `install.cmd`。WorkBuddy 同理，检查 `codebuddy.exe` / `codebuddy.cmd`。
- 填了路径：文件名能对上自带智能体或豆包、WorkBuddy 的，只报那一项；别的程序用 `<路径> --acp` 发一条 `initialize`，15 秒内按 ACP 回话就显示「支持 ACP」。

**验证情况**
- `--scan` 的五种输入（全部、WorkBuddy.exe、桥的 exe、记事本、claude）结果都正确；12-06 本机扫出 21 项、已就绪 5 项（Claude、Codex、DeepSeek Harness、豆包、WorkBuddy）。
- 窗口显示已截图确认。修过一个缺陷：后台线程扫描完直接通知窗口会卡在「正在扫描」，已改成窗口定时取结果。
- **「安装」按钮没有完整跑通过一次**：测试时它确实打开了命令行窗口并开始执行 `npm install -g @github/copilot@latest`，随即被我中止，Copilot 没有装上。第一次真实使用时请留意命令行窗口里的输出。
- 「修复」入口在豆包正常的情况下会停在「已经注入过」的提示上，不会动 Orca。

**踩坑**：测试安装入口时要手动改成不会真装的命令，`do_action` 走的是真实安装。Tk 界面只能由主线程操作，后台线程的结果要经队列传回。窗口宽度不够时右侧按钮会被挤出可见范围。

## 16. 2026-12-06 11:30 追加：千问办公接入 Orca（第三个桥）

用户决定不做下拉框里的「手动添加」按钮，改为把千问办公（QwenWork 桌面版）作为一个实例做通；之后又提出两点：启动不该要求带调试端口、要能像豆包和 WorkBuddy 一样选模型。本节三件事都已完成并验证。

**文件**（本机 `D:\Tools\qw-office\`，仓库 `qwenwork\`）
- `qw_acp.py`：ACP 桥，调试端口 9224。处理 Orca 请求的代码段与另外两个桥逐字相同（`tests\test_prompt_parse.py` 现在比对三个桥）。
- `qwask.py`：界面操作脚本（`--status` / `--stop` / `--new`，直接带一句问话）。
- `qwenwork_shim.cs` → `%APPDATA%\npm\qwenwork.exe`；`qwenwork.cmd` 把 `--acp` 转给桥。图标 `qwenwork_icon_datauri.txt`。
- `set_shortcut_port.ps1`：给千问办公的快捷方式加 `--remote-debugging-port=9224 --remote-allow-origins=*`。原快捷方式备份在 `D:\Tools\qw-office\shortcut-backup\`。
- `D:\Tools\orca\inject_agent.py`（登记，22 处，幂等，可 `--dry-run`）和 `add_agent.py`（总流程：备份 → 关 Orca → 登记 → 语法校验 → 重打包 → 重启，失败自动还原）。这两个是后来改写成的通用版本，原来的 `inject_qwenwork.py` / `add_qwenwork.py` 已被取代并从仓库移除。仓库在 `orca\` 下。

**登记进 Orca**
- 智能体条目名 `QwenworkAgentSpecOrca`，id 和命令都是 `qwenwork`；位置与豆包条目一一对应（主进程名单、显示名、配置表、权限名单、bot 可用名单、渲染层目录 / 图标 / 启动名单，以及豆包那 5 处「走原生聊天」的判定）。
- 常驻设定：Orca 随 `session/new` 请求用 `_meta.qwenwork.systemPrompt` 带过来（豆包也是走 `_meta`），桥同时认 `_meta` 和 `sessionMeta` 两种位置，工作区里有 `QWENWORK.local.md` 时优先用它。
- 结果：Orca 重启后进程 7 个、无新增启动错误；用户已在 Orca 里建好名为「qw」的机器人并正常对话。登记前的备份在 `D:\Tools\orca\qwenwork-backup-20261206-105211\`。

**模型选择**
- 入口是输入框右侧的按钮，按钮文字就是当前选择。菜单里有「标准（免费）」「高级」和 13 个指定模型，每项后面带积分消耗（极低 / 较低 / 适中 / 较高）或活动提示。
- 这个菜单只认指针按下 / 松开，不认 `click`：先在页面里派发指针事件，没打开再用调试接口发真实鼠标事件。读完后按 Esc 关闭。
- 模型选择是应用级的，新建任务后仍然保留，所以桥在每次发问前对齐一次即可。
- 显示名形如「Qwen3.8-Flash（积分极低）」「标准（免费）」。早期只上报过一个「默认」，机器人记录里如果还存着它，会自动对应到「标准」。
- 验证：读到 15 个选项；选 Qwen3.8-Flash 后应用里确实变成它（约 2.5 秒），再选回「标准」也成功。切换本身不发消息、不消耗积分。

**启动**
- 千问办公的启动器 `Launcher.exe` 会把参数原样传给主程序，所以给两个快捷方式加上端口参数即可；它们在公共桌面和开始菜单，改的时候需要管理员权限。
- 桥的兜底：千问办公没开就带端口启动（通过启动器，升级版本后路径也不用改）；开着但没带端口就关掉重开。关的时候先正常关闭，关不掉再强制结束（Electron 应用点关闭常常只是缩到托盘）。
- 刚启动的头几秒界面还没加载完，此时找不到「新建任务」按钮。桥在启动后等界面就绪（最长 45 秒），发问时如果按钮还没出现会再等三轮。
- 验证：故意用不带端口的方式打开千问办公，再按 Orca 的方式发一句话——桥自动关掉重开，20 秒后答出「正常」，整个过程约 80 秒。

**回归**：`smoke_bridge.py` 三个桥全部通过（豆包含长任务暂停）；`test_prompt_parse.py` 三个桥用例全部通过、代码段一致。

**还没做的**
- 桌面工具「orca智能体增加」里还没有千问办公这一项。（已在第 17 节完成）
- `add_qwenwork.py` 是针对千问办公写死的；要把别的新智能体加进下拉框，需要把登记步骤做成通用的。（已在第 17 节完成）
- 备份清理仍等用户确认：除第 14 节列出的约 229 MB 外，又多了 `qwenwork-backup-20261206-105211`（约 177 MB）和 Orca 目录下两个各约 24 MB 的 `app.asar` 备份。

**踩坑**：用 `querySelectorAll` 找弹出菜单时，侧边栏已展开的面板也带 `role="menu"`，会干扰判断——要在点击前后各记一次，只看新出现的那个，或取最后一个。千问办公按积分计费，测试会真实消耗积分，能只切换菜单验证的就不用发消息。

## 17. 2026-12-06 12:30 追加：把 Orca 名单里没有的智能体加进下拉框

目标有两个：桌面工具「orca智能体增加」里出现千问办公这一项；这个工具能把 Orca 自带名单里没有的智能体加进下拉框。两项都已完成。界面本身的布局没能用眼睛核对（桌面控制处于暂停状态），只验证了窗口能启动、不报错，以及扫描结果和命令行传递。

**通用登记脚本**（本机 `D:\Tools\orca\`，仓库 `orca\`）
- `inject_agent.py`：把原来针对千问办公写死的登记步骤改成通用的。参数是 id、显示名、启动命令、参数、主页、图标。
- 新条目自动接在名单里最后一个自定义智能体后面。这个「上一个」是从 Orca 主程序里读出来的（名单末尾的条目名），它的显示名和主页从登记表 `custom-agents.json` 里查，豆包和千问办公这两个是脚本里内置的。
- id 只能用小写字母、数字、下划线，并且以字母开头。原因是 Orca 的名单里 id 被直接当成代码里的名字用，带连字符会出错。
- 每一处要改的原文必须恰好出现一次，否则这个文件不动并报出来。

**总流程脚本** `add_agent.py`
- 前置检查 → 备份 → 关 Orca → 登记 → 对改动的脚本做语法检查 → 重打包 → 修解包头 → 校验 → 重启 Orca 并观察进程数和启动错误 → 写登记表。任何一步不过就自动还原。
- `--dry-run` 只试登记，不改任何东西。`--undo <备份目录>` 撤销一次添加。
- 备份一共三份：Orca 主程序包、解包目录、打包用的工作副本。

**实测**
- 真实添加一个叫 `acptest` 的条目：22 处登记、语法检查、重打包全部通过，Orca 重启后进程 7 个、没有新增启动错误，主程序条目、界面目录条目、显示名都正确。
- 接着试运行添加 `acptest2`，工具判断出应该接在 `acptest` 后面，说明可以一个接一个地加。
- 用 `--undo` 撤销 `acptest` 成功：主程序包和工作副本里都查不到它了，千问办公条目还在，登记表清空。过程中 Orca 重启了两次。

**桌面工具的改动**（`agent_adder.py`）
- 扫描结果里多了千问办公这一项（显示名、命令、主页和豆包一样是固定的）。
- 界面多了两个输入框：「启动参数」（默认 `--acp`）和「显示名（可不填）」。按钮改名为「安装 / 修复 / 加入 Orca」。
- 填一个程序路径再扫描时，会先试一次协议握手：
  - 握手成功且 Orca 里还没有它 → 显示「支持 ACP，未加入 Orca」，点按钮会先弹确认，再运行 `add_agent.py`，Orca 自动重启。
  - 握手成功且已经在 Orca 里 → 显示「已加入 Orca」，不重复添加。
  - 握手失败 → 15 秒后显示「无法识别」。
- 工具会自己找 `node.exe`，不用另外设置环境变量。
- 验证：扫描全部时豆包、WorkBuddy、千问办公都是「已就绪」；指定千问办公的 `.exe` 或 `.cmd` 路径都能认出；指定记事本显示「无法识别」；窗口启动 5 秒无报错。
- 这里的验证不完整，第 18 节用原版 Orca 重新测过，发现并修掉了 4 个问题（见第 18 节）。其中「工具生成的命令试运行通过」那一条当时是换了一种执行方式测的，没有测到工具真正打开命令行窗口的那一步。

**能做到的范围（重要）**
- 通用添加只对**本身支持 ACP 协议**的程序有效，判断标准是握手能成功。
- 像千问办公这种要靠调试端口去操作界面的桌面应用，没法通用添加，每一个都要单独写桥。工具对这类程序只会显示「无法识别」。
- 要撤销一次添加，在命令行里运行：`python add_agent.py --undo <备份目录> --undo-id <id>`。备份目录在添加时会打印出来。

**踩坑**
- Orca 名单里的几个 id 是连着排的（`codebuddy,dsh,doubao,qwenwork`），定位时只认「名单末尾是上一个 id」这种形式，不能把中间的 id 写死。
- 「按内容查找」的检查必须先限定在 Orca 的程序目录里，否则会命中一千多个无关文件。
- `.cmd` / `.bat` 启动命令要写成 `cmd /c <绝对路径>` 加参数；传给命令行的启动参数要写成 `"[\"--acp\"]"`，否则引号会被吃掉。

**还没做的 / 待确认**
- 界面新增的两个输入框和按钮的实际样子没有人眼核对过，桌面控制恢复后看一眼。
- 备份清理仍等用户确认：除第 16 节列出的以外，又多了 `agent-backup-20261206-114200`（约 177 MB）。

## 18. 2026-12-06 12:50 追加：用原版 Orca 实测桌面工具，修掉 4 个问题

用户要求拿一个「正常的 Orca」测试「orca智能体增加」能不能真的成功。结论：**现在能成功**，但第一次测试是失败的，过程中发现并修掉了 4 个问题，其中 1 个会让窗口里的按钮完全不起作用。

**怎么造出正常的 Orca（不用下载安装包）**
- 原版的主程序包还在：`resources\app.asar.bak-doubao-20261206_081230`（里面搜不到豆包，是 1.4.290 的原版）。**不要删它**，以后再测还要用。
- 原版的外部文件（`app.asar.unpacked\out`）：Orca 的主程序包头部记录了每个外部文件的大小和 SHA-256。拿原版主程序包的头部当标准，逐个对照当前目录：没改过的直接用，改过的在同目录的 `.bak-*` 备份里找校验值一致的那一份。实测 3788 个没改过、27 个从备份还原、全部对得上。这些 `.bak-*` 文件也**不要删**。
- 换回原版：关闭 Orca，复制原版主程序包，把 `out` 目录换成还原出来的那份。启动后进程 7 个、没有新的启动错误，就是一个正常的 Orca。机器人、聊天记录、登录信息不在这些文件里，不受影响。
- 测试前的状态先整体备份（主程序包、外部文件目录、工作副本里的主程序文件、登记表），失败时可以还原。

**第一次测试的结果**
- 桌面工具扫描：豆包和千问办公都显示「下拉框里没有」，正确。
- 加豆包这一步成功：工具自动重新解包 → 注入 → 校验 → 重打包 → 重启，全部通过。
- 加千问办公这一步失败：22 处里有 5 处找不到位置，脚本自动还原，Orca 正常重启，没有留下半截状态。

**修掉的 4 个问题**
1. **窗口里的「修复」「加入 Orca」按钮之前实际上不会执行任何东西。** 工具打开命令行窗口时，把命令拆成几段分别传入，命令里只要带引号，程序就启动不了。这两个按钮的命令都带引号；「安装」按钮的命令不带引号，所以没受影响。之前的验证是换了一种方式执行命令，没有测到这一步。修法：把整条命令作为一段文字传入，并在外面再包一层引号。
2. **全新的 Orca 上加不了千问办公。** 登记脚本要找的文字，是按「上一个条目是千问办公」的情况写的；上一个条目是豆包时（全新 Orca 就是这种情况），有 5 处的实际写法不同。之前的测试只覆盖了前一种情况。
3. **登记时把豆包从主程序的智能体名单里换掉了。** 名单末尾那一段应该是在后面追加新条目，脚本却做成了替换，结果名单变成只有千问办公、没有豆包。之前的验证只看了「新条目在不在」，没看「上一个条目还在不在」。现在总流程脚本登记完会检查名单里两个条目都在，否则自动还原。
4. **登记中途失败时的自动还原漏了一半。** 它还原了 Orca 的程序文件，但没有还原打包用的工作副本，而登记是一个文件一个文件写的，工作副本可能已经改了一部分。现在一并还原。

**另外加的一个功能**
- Orca 里还没有豆包时，点「加入千问办公」（或加入别的智能体）会自动先加豆包、再加它，不用手动分两步。新脚本 `restore_chain.py` 负责这件事：工作副本不对就先重新解包，再恢复豆包，最后登记新智能体。豆包的「修复」按钮也改走这个脚本，所以 Orca 升级后豆包消失时，直接点「修复」即可。
- 新增脚本 `D:\Tools\orca\restore_chain.py`（仓库 `orca\` 下有）。

**修完后的验证**
- 把 Orca 再换回原版，通过工具的动作执行「加入千问办公」：自动加豆包、再加千问办公，全部校验通过，用时约 3 分半，Orca 重启两次。
- 工具打开命令行窗口这一步，用它真实的写法实测：中文和带引号的参数都原样收到。
- 最后一次「加入千问办公」是按窗口里点按钮的实际路径执行的（工具自己的代码打开命令行窗口），约 2 分钟完成。
- 结果和测试前的状态逐个文件对比：3785 个外部文件内容全部相同；主程序文件长度相同，唯一差别是参数 `--acp` 的引号写法（程序里等价）；名单里豆包和千问办公都在。
- 豆包和千问办公各发一句话，都回答「正常」（20 秒、37 秒）；三个桥的请求解析用例全部通过。
- 在内存里检查过「再添加第三个智能体」时 22 条规则要找的文字在当前状态下都能找到。

**没有测到的**
- 「修完后的全部修复，从原版 Orca 一口气跑到底」没有再整体跑一次：加豆包那一段是用修复前的脚本从原版跑通的（那段没有改动），加千问办公那一段是用修复后的脚本单独跑通的。
- 在 Orca 窗口里新建机器人、看下拉框、发消息这一步没有人眼确认（桌面控制暂停）。建议用户自己看一眼下拉框里有没有「豆包」和「千问办公」。
- 「再添加第三个支持 ACP 的智能体」只做了试运行和内存检查，没有真实添加。

**踩坑**
- 测试时把工具生成的命令写进批处理文件执行，中文显示名变成了乱码并真的被登记了进去。原因是批处理文件的编码和命令行当时使用的编码不一致，这是测试方法的问题，工具本身传中文没问题。发现后撤销并重新添加。以后测试带中文的命令，要用工具真实的启动方式。
- 文件名里的哈希容易看混（`tab-presentation-ChJWytQO.js`，前面是连字符），手打路径会找不到文件，按通配符找更稳。

**备份（等用户确认后再删）**
- `D:\Tools\orca\` 下：`agent-backup-*` 4 个（各 158 MB）、`restore-backup-20261206-120905` 和 `-121907`（各 127 MB）、`fresh-test-backup-20261206-120557`（203 MB，测试前的完整状态）。
- Orca 目录下的 `app.asar.bak-doubao-*`：16 个，共约 380 MB。其中 `app.asar.bak-doubao-20261206_081230` 是原版，要保留。

## 19. 2026-12-06 追加：被问到时不再把 WorkBuddy（和千问办公）的窗口弹到前面

用户反馈：「我问 WorkBuddy 的时候它会弹到主页面，不会在后台」。

**原因（两处）**
- `wbask.py` 每次发问前都无条件执行「把窗口调到最前」，不管窗口当时能不能正常工作。
- WorkBuddy 处于最小化时，脚本把它还原用的是「还原并激活」方式，还原的同时 WorkBuddy 就成了最前面的窗口。

**改法**
- `workbuddy\wbask.py`：
  - 发问前只打开「焦点模拟」；读页面报告的可见状态，**只有页面说自己不可见时**才把窗口调到最前（兜底，正常情况下走不到）。
  - 最小化时改为「还原但不激活」，并把窗口放到最底层，不遮挡用户正在看的窗口。
- `qwenwork\qwask.py`：写法相同（每次无条件调到最前），一并改成同样的判断。豆包的 `dbask.py` 本来就没有这一步，没动。
- 部署位置：`D:\Tools\wb\wbask.py`、`D:\Tools\qw-office\qwask.py`，与仓库里的两份内容相同。

**验证（冒烟：每次真实发一句「只回复两个字：正常」）**

| 智能体 | 发问前窗口状态 | 结果 | 发问后它是不是最前面的窗口 |
|---|---|---|---|
| WorkBuddy | 在别的窗口后面 | 通过，10 秒 | 否 |
| WorkBuddy | 最小化 | 连跑 2 遍都通过，9–10 秒 | 否 |
| 千问办公 | 在别的窗口后面 | 通过，32 秒 | 否 |

改动前对照：WorkBuddy 最小化时回答正确，但发问后它是最前面的窗口（2 次都复现）。

**要知道的**
- 改动只对新启动的桥进程生效。Orca 里已经打开的 WorkBuddy、千问办公会话用的还是旧代码，**重启 Orca（或新开会话）后才生效**。
- 没有测到的：千问办公在最小化状态下的表现（千问办公的桥没有「还原窗口」这一步）；WorkBuddy 最小化时有过 1 次失败（62 秒，回答成了自我介绍，没有答「正常」），当时还原方式还没改；之后共跑了 4 遍都正常，那次失败的原因未确定。

## 20. 2026-12-06 追加：豆包有任务时不再锁住你的会话

用户反馈：「db 有 Orca 的任务时，会一直锁定那个会话，我点不了其他会话」。

**原因**
- 豆包桌面原本只有一个窗口，桥和用户共用。桥只认「当前显示的那个会话」来发问和读答案，所以等答案期间只要用户点到别的会话，它每半秒就把窗口切回自己那条会话。

**改法：让桥用自己的窗口**
- `doubao\dbask.py`：连接豆包时优先找「桥专用窗口」；没有就在豆包里另开一个窗口（后台打开，不抢焦点），窗口编号记在 `D:\Tools\db\v2\bridge_window.json`，窗口内也留了标记 `window.name = "db-bridge-window"`。豆包重启、专用窗口被关掉后，下一次发问会自动再开一个。
- `doubao\dbmodel.py`：切换模型时连的是同一个窗口，不再自己另挑页面。
- 专用窗口最小化时，桥会把它还原，但还原时不激活，并放到最底层（原来的写法会顺手把豆包调到最前面）。
- 新开窗口失败时自动退回原来的方式（共用一个窗口、发问时切回桥的会话），并在日志里写明。设置环境变量 `DOUBAO_OWN_WINDOW=0` 可以强制用回原来的方式。

**验证**

| 场景 | 结果 |
|---|---|
| 第一次发问 | 自动新开专用窗口，19 秒答「正常」 |
| 桥等答案时，在用户窗口里点到另一个会话 | 用户窗口停在用户点的那个会话，被拽回 0 次；桥照常拿到 207 字的回答 |
| 专用窗口被最小化 | 桥还原它但没有激活，17 秒答「正常」，最前面的仍是用户自己的窗口 |
| 通过完整桥路径冒烟（Orca 实际用的那条路） | 通过，24 秒；用的是已有的专用窗口，没有多开 |

**使用上要知道的**
- 豆包里会多出一个小窗口（约 760×560，标题带「豆包浏览器」），那是桥在工作。可以移动、最小化，关掉也没事（下次自动再开）。想看它在做什么，可以直接看这个窗口。
- 桥每轮都是新起一个进程，所以这个改动**不需要重启 Orca**，下一次给豆包机器人发消息就生效。
- 没有测到的：Orca 里同时有多个豆包机器人并行干活时专用窗口的表现（它们共用这一个窗口，和以前共用一个窗口是同一种情况）；Orca 窗口里实际点其他会话的操作没有人眼确认，是用脚本模拟点击侧栏会话来验证的。

## 21. 2026-12-06 追加：备份自动清理、工具里加「复原」、安装说明重写

用户提出三件事：GitHub 上的安装说明过时（没体现桌面工具「orca智能体增加」）；备份每次操作都新增一份、还要自己手动清；工具里没有复原功能。

**1. 备份不再攒着**
- 新增 `D:\Tools\orca\backups.py`（仓库 `orca\` 下有）。每次「加入」「修复」结束后，在后台自动清理，不拖慢当次操作；打开桌面工具时也会清一次。
- 规则：`agent-backup-*`、`restore-backup-*` 两类目录各保留最近 2 份；Orca 目录下的主程序包备份 `app.asar.bak-doubao-*`、程序文件旁边的 `.bak-*` 副本，保留「最早的一份 + 最近 2 份」。**最早的主程序包备份是原版，永远保留。**
- 这台机器删除小文件很慢（每个备份目录约 3,800 个文件，约每秒 50 个，一个目录要一分多钟），所以清理放在后台做。

**2. 工具里加了「复原…」**
- 窗口左下角的按钮。点开是一个列表，列出每次操作之前的状态（新的在前，注明「加入「千问办公」之前」「恢复豆包之前」），选中一份确认后，Orca 关闭、还原、重启。
- 复原的内容：主程序包、解包目录、打包工作副本、登记表 `custom-agents.json`。机器人和聊天记录不在这些文件里，不受影响。
- `add_agent.py` 和 `restore_doubao.py` 在做备份时，会在备份目录里写 `info.json`（哪次操作、智能体 id）并存一份当时的登记表。
- 复原解包目录时只复制有差别的文件、只删备份里没有的普通文件，不整个删掉重拷，所以快（实测 45 秒）；`.bak-*` 副本不删。
- 命令行等价用法：`python D:\Tools\orca\backups.py --list`、`--restore <备份目录>`。原来的 `add_agent.py --undo` 还在，没有改。

**3. 安装说明**
- README 的「安装」改成两步：第 1 步 `install.cmd` 装桥接和垫片，第 2 步用桌面工具把智能体加进 Orca（打开方式、每个操作的结果、备份和复原）。
- 新增 `D:\Tools\orca\make_desktop_shortcut.ps1`：在桌面创建「orca智能体增加」快捷方式。README 里写了用法。
- 冒烟测试的说明改成「问豆包时用桥的专用窗口」。

**验证**
- 清理规则：造了假的备份目录、假的主程序包备份、假的文件副本来验证。结果：目录只留最近 2 份；文件副本留「最早 + 最近 2 份」；真实的原版主程序包备份和已有副本没有被误删。
- 复原（真实操作）：加入一个测试条目 `zztest`（131 秒）→ 用复原功能撤销（45 秒）。撤销后主程序包与操作前逐字节相同，测试条目消失，登记表与操作前相同，解包目录 3,830 个文件与备份逐个比对无差别，Orca 正常启动（7 个进程，没有新的启动错误）。
- 复原时「不删 `.bak-*` 副本」的逻辑：第一次真实测试时发现备份之后新产生的副本被一并删掉了（结果碰巧无害）。已改成由脚本自己判断要删的文件，并在小目录上单独验证：有差别的文件被还原、多出来的普通文件被删、两份 `.bak-` 副本都保留。改完后没有再跑一遍完整的「加入 → 复原」。
- 工具窗口：用桌面快捷方式指向的程序启动，6 秒后仍在运行，没有报错。**「复原…」的窗口本身没有人眼看过**（桌面控制暂停），列表内容和按钮没有实际点过。

**踩坑**
- `make_desktop_shortcut.ps1` 第一次运行时，把快捷方式指到了豆包自带的 Python 运行时（在助手的运行环境里，「python」先找到的是它）。已改成只选「自带 tkinter、且不在 `sandbox_runtime`、`WindowsApps` 目录下」的 Python，并重新生成快捷方式，确认指回 `C:\Users\fz\AppData\Local\Programs\Python\Python312\pythonw.exe`，用它启动工具正常。
- Windows 自带的 PowerShell 5.1 读不带 BOM 的 UTF-8 脚本会按 GBK 解析，中文一多就语法错。`.ps1` 文件要存成带 BOM 的 UTF-8。

**留下的东西**
- 测试留下的备份目录 `D:\Tools\orca\agent-backup-20261206-134704`（内容是「加入测试条目之前」，也就是现在的状态），下次操作后会被自动清掉。
- 没有做的：「一键回到原版 Orca」。原版主程序包和原版副本都保留着，需要时可以按第 18 节的方法手动换回。

## 22. 2026-12-06 追加：一键回到原版、卸载单个智能体（第 21 节末尾「没有做的」已在这里做完）

用户提出：装了豆包、千问办公后，想回到正常的 Orca 要按好几次复原；应该有「卸载某某」和「一键复原」。另外问「启动参数」是做什么的、被改了会怎样。

**做法**
- **原版基准** `D:\Tools\orca\original-backup`（永久保留，不参与自动清理）：里面有原版主程序包、原版的解包目录（3,815 个文件）、空的登记表。
  - 第一次是重建出来的：`python D:\Tools\orca\backups.py --make-original`。原版主程序包（Orca 目录下最早的 `app.asar.bak-doubao-*`）的头部记着每个外部文件的校验值：现在磁盘上就是原样的 3,788 个直接用，被改过的 27 个从旁边的 `.bak-*` 副本里按校验值找回。清单里另有 3,427 个条目安装时本来就不落盘，不用管。
  - 以后自动更新：`restore_doubao.py` 给「还没有豆包的 Orca」打补丁前，会调用 `backups.keep_original()`，把那时的 Orca 记为原版（与已有的相同时不动）。Orca 升级后走这一步就会换新。
- **一键回到原版**：工具「复原…」窗口里的「回到原版 Orca（全部去掉）」，或 `backups.py --restore-original`。先把当前状态备份一份，再还原成原版并重启 Orca（约 1 分钟）。
- **卸载一个智能体**：表格里已经在 Orca 里的后加智能体（豆包、千问办公、加入的 ACP 程序）现在带「卸载」动作，和安装共用一个按钮（按钮改名为「安装 / 修复 / 加入 / 卸载」）。背后是新脚本 `D:\Tools\orca\uninstall_agent.py --id <id>`：
  1. 备份当前状态（标签「卸载「X」之前」）；
  2. 回到原版；
  3. 自动把其余的重新加回来（先豆包，再按登记表顺序）。
  Orca 每加一个重启一次。**这一条限制已在第 23 节去掉**：现在每个后加智能体都是独立的一项，卸载豆包时其余的照常保留。
- `add_agent.py` 登记时多存一项 `icon`，卸载后重新加入时图标不会丢。
- 加入别的程序时，确认框里会写明「Orca 以后会用这条命令启动它」。
- README：第 2 步的表格加了「卸载」「回到原版」两行和「关于启动参数和显示名」一段；「备份和复原」补了这两项。

**验证（都是真实操作）**
- 重建原版基准：成功，3,815 个文件，主程序包里没有豆包条目。
- 卸载千问办公：备份 → 回到原版（Orca 正常启动，7 个进程，没有新的启动错误；**这是重建出来的原版第一次被真正装上运行**）→ 自动重新加入豆包（重新解包、注入、校验、重打包，全部通过）。结果：千问办公不在 Orca 里，豆包在。
- 之后用 `add_agent.py` 把千问办公加回去（76 秒），豆包和千问办公冒烟各答「正常」（20 秒、36 秒）。当前状态与测试前相同。
- 改了「卸载时不再重复留两份备份」之后，没有再跑一遍完整的卸载。
- 工具窗口能启动；**卸载的确认框、「复原…」里的新按钮没有人眼看过、没有实际点过**。

**踩坑**
- 卸载的第一版会留两份内容相同的备份（卸载前一份、回到原版前一份），而且每类只留 2 份，前一份马上会被挤掉。已改成卸载时只留一份（`restore_original(with_snapshot=False)`）。
- 重建原版时踩了两个错：把「安装时本来就不落盘」的 3,427 个条目当成了找不到文件；清单里的路径自带 `out/` 前缀，又拼了一次。
- 这台机器上每个备份目录的复制约 1 分钟，卸载一次的总时长约为：备份 1 分钟 + 回到原版 1 分钟 + 每个重新加入约 2 分钟。

**现在的备份**（都是这次测试留下的，标签准确，会随以后的自动清理被换掉）：「卸载「千问办公」之前」「恢复豆包之前」「加入「千问办公」之前」。

## 23. 2026-12-06 15:20 追加：后加的智能体各自独立（第 22 节的限制已去掉）、工具列表精简、启动参数栏拿掉

**用户要的**
- 「卸载豆包有限制：千问办公这类智能体都挂在豆包后面，分开啊」「本来就应该分开的」。
- 「orca智能体增加里面之前 Orca 里面有的就不要显示了，像豆包、WorkBuddy 这些没有的才显示」。
- 「启动参数有什么用，小白不懂的就把它删了或者隐藏」。

**原因**：加千问办公时图省事，直接借用了豆包那条已经打通的路，把它「接在豆包后面」写进 Orca，`inject_agent.py` 的每条规则都拿「上一个条目是豆包」当定位依据，所以豆包一去千问办公就立不住。这是当时的设计欠账，没有提前告诉用户。

**改法（都在 `D:\Tools\orca\`，仓库 `orca\` 下同名）**
- `inject_agent.py` 重写：不再认「上一个条目」，改为 `--chain-json` 传入「Orca 名单里已有的后加智能体，按顺序」。名单为空时新条目是第一个，用原版 Orca 的锚点（原 `inject_doubao.py` 那一套：`codebuddy`、`dsh` 结尾）；不为空时接在最后一个后面。「走原生聊天」的 5 处判定按整条名单拼文字（例如 `e===\`qwenwork\`` 后面再加 `||e===\`doubao\``）。22 条规则对「第一个」和「接在后面」两种情况各有一套原文。
- `add_agent.py`：去掉「请先加入豆包」的前置要求；从工作副本里读出名单（`chain_of`），并核对工作副本和已安装的 Orca 是否一致（`installed_ids`），不一致就先重新解包；加完后核对名单 = 原名单 + 新条目。要加的是豆包且它是第一个时，仍走 `restore_chain.py`（原来那条验证最充分的路）；豆包不是第一个时，登记完再跑一次 `patch_orca.py`（它只做没做过的部分）。`--label`、`--command` 改为可不填（加豆包时用默认值）。
- `uninstall_agent.py`：去掉「有别的后加智能体时拒绝卸载豆包」。其余智能体按它们在 Orca 名单里的先后顺序重新加入，全部经 `add_agent.py`（豆包也是），去重后再算。
- `restore_chain.py`：Orca 里已经有别的后加智能体、只缺豆包时，改为经 `add_agent.py --id doubao` 把豆包接在后面，不再去跑只适用于干净 Orca 的 `restore_doubao.py`。
- `agent_adder.py`（桌面工具）：
  - 不再列出 Orca 自带的 19 个智能体，也不再有「安装」功能；列表只有豆包、WorkBuddy、千问办公，以及填了路径扫描出来的程序。
  - 「启动参数」一栏拿掉，固定用默认值 `--acp`（`DEFAULT_ARGS`）。「显示名（可不填）」保留。
  - 状态文字改成「不在 Orca 里 / 已在 Orca 里 / 已就绪 / 缺少桥接」；按钮改名为「加入 / 卸载」。
  - 「复原…」里「复原到选中的状态」原来调用的脚本名写错了（`restore_backup.py`，不存在），改为 `backups.py --restore <目录>`。
- README：第 2 步的表格、「关于启动参数」「卸载一个智能体」同步改写。

**验证（都是真实操作，每次出错都由脚本自动还原，Orca 没有停留在坏状态）**
1. 原版 Orca → 只加千问办公（它排第一）：22 个文件改动，语法全部通过；千问办公问答 40 秒答「正常」。
2. 再加豆包（接在千问办公后面）：成功；豆包问答 15 秒答「正常」。
3. 卸载豆包：豆包消失，千问办公保留，千问办公问答 41 秒答「正常」。**这就是用户要的结果。**
4. 之后把豆包加回去，现在 Orca 名单里的顺序是「千问办公、豆包」（和之前的「豆包、千问办公」相反，不影响使用）。
5. 过程中脚本自己拦下过三次错误并还原：主页地址表漏逗号、候选名单的文字位置写错、「原生聊天开关」多一个括号；另有一次是解包目录里留着上一次被打断时写入的一半豆包，试登记时发现后按原版基准对齐。

**没做 / 没验证的**
- 桌面工具的窗口没有人眼看过：改动后只跑了不带窗口的扫描（`--scan`，列出三项）和语法检查。「加入 / 卸载」按钮、确认框、「复原…」里的按钮都没有实际点过。
- 没有在 Orca 界面里亲手选「千问办公」建机器人核对显示和图标；只核对了它出现在名单文件里、桥的问答正常。
- 三个以上后加智能体（名单里有第三项）的情况没有实测，规则是按同样的写法拼的。
- `agent_adder.py` 里 `_row()` 的 `pkg` 参数已经没人用，留着没删。
