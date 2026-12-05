# Orca 桥接（豆包 / WorkBuddy）交接文档

> 日期：2026-12-05
> 范围：Orca 客户端把「豆包桌面版」和「WorkBuddy」当作原生聊天 agent 使用的本地桥
> 状态：性能与控制链路主体已完成并验证；**暂停传导的最后两处修复（停止标记残留、首轮设定重注）已改码、未做端到端复测**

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

### 4.1 已改码、未复测

| 项 | 改了什么 | 为什么还没验 |
| --- | --- | --- |
| 停止标记残留 | `STOP_FLAG_TTL = 15.0` 过期即弃；每个 dbask 启动时主动 `os.remove(STOP_FLAG)` | 改完只过了编译检查 |
| 首轮设定重注 | 首轮没拿到答案时把 `_sys_prompt_full` 放回 `sess["system_prompt"]` 并 `sess["first"]=True`，下一轮重新注入 | 同上 |

**这两条的背景**：11:29 的日志里出现过「首轮设定刚发出去就被自己按停」（上一轮遗留的 `dbask.stop` 被新一轮消费），连锁导致豆包不知道自己是谁 → 后面那句「写篇600字文章评估」答非所问，用户看到的就是「串消息」。修法就是上面两条，**需要一次完整回归**。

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
| P0 | 停止标记 TTL + 启动清标记 + 首轮设定重注，跑一次完整回归 | Orca 发长任务 → 暂停 → 豆包停笔；下一轮首发正常，不出现「答非所问」 |
| P1 | 修刷新兜底后的 CDP 报错噪声 | 兜底触发时 `bridge.log` 不再出现 `Inspected target navigated or closed` |
| P2 | 清理豆包里本轮测试留下的任务（「写长文」「二十四节气」等多个） | 手动删除即可 |
| P2 | 确认是否清 Orca `main-lazy-agents` 的 `dbg-perm` 日志 | 需重启 Orca |
| P3 | 让 WorkBuddy 从任意入口启动都带 9223 | 覆盖 ArmorWatch 等快捷方式 |
| P3 | 给 `wb_acp.py` / `wbask.py` 补备份 | 建立 `.bak` 约定 |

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

## 10. 2026-12-06 追加（本地已实现、GitHub 已同步）

- 4.1 的三项都已经在代码里：`STOP_FLAG_TTL = 15.0`、每个 dbask 启动先 `os.remove(dbask.stop)`、首轮没拿到答案时把常驻设定放回并重置 `first`。**仍然缺的是一次完整回归**（长任务→暂停→下一轮首发），不是缺实现。
- 首轮慢：`dbask --new` 之后只探 1.5 秒会话 id，拿不到就先发、发完再补取，省掉最多 8 秒。实测那一轮 25 秒里有 9 秒耗在死等 URL 上。
- 按停慢：`apply_config`（切模型 / 推理强度）改成后台线程。原来在主线程同步等 dbmodel（最长 60 秒），期间 stdin 不被读，`session/cancel` 只能排在管道里，表现就是「点了暂停要等好几秒」。
- WorkBuddy「发送按钮点不动」（12-06 截图那次）：根因是输入框是 Slate.js。`execCommand('insertText')` 只改 DOM、Slate 的 model 不产生节点，按钮按 model 判空，于是永远 disabled。改成「真鼠标点编辑器中心 → `Input.insertText` → 校验 `[data-slate-leaf]` 有节点且按钮可点」，execCommand 只当兜底。
- 连带两处：`new_task()` 点完必须验证真的离开了原会话（`.cr-markdown` 归零），否则会发进上一条旧对话（当天真发进过 18 小时前的会话）；`Cdp.call()` 遇 WS 断开自动重连一次（WorkBuddy 渲染进程会自己重启，`WinError 10053`）。
- 细节写进仓库 `docs/PITFALLS.md` 第 15 节。
- 仓库里新增但 install.ps1 部署清单还没包含的：`tests/selftest_acp.py`、`tools/prune_bot_chats.py`。

## 11. 2026-12-06 05:25 追加：Orca 里两个 bot 卡在「正在回复」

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


## 15. 2026-12-06 07:05 追加：群聊监工模式（WorkBuddy 指挥豆包）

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
