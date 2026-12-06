# 踩坑记录

按「现象 → 根因 → 定位方法」记，方便应用更新后重查。

---

## 一、ACP / Orca 侧

### 1. 会话启动后无限重启（evict 循环）

**现象**：agent 每次启动、握手成功、然后立刻被杀，循环往复。日志里没有任何业务错误。

**根因**：Orca 的越界判定 `Pv()` 读 `child.options.reportedPermissionMode`，再调 `select(category)` 取模式；而 `select()` 按 option 的 **`category` 字段**匹配，不是按 `id`。桥最初只回了 `{id:"mode"}` 没带 `category`，`select('mode')` 返回 null，判定「需要重新获取权限」，于是每轮都判越界重启。

**修复**：mode option 必须带 `"category":"mode"`。

**定位方法**：`%APPDATA%\orca\logs\main.trace.ndjson` 里按 `agentSession.*` 的 span，看 `exit.cause` 和 `attributes`。

---

### 2. 「cannot take this chat's standing instructions」

**现象**：Orca 拒绝建立会话，报该 agent 无法接受常驻指令。

**根因**：Orca 的 agent spec 需要声明 instructions 的传递方式。豆包是自定义 spec，没有 `instructions` 字段。

**修复**：给 spec 加

```js
instructions: {
  launch: async ({text}) => ({
    sessionMeta: { doubao: { systemPrompt: text } },
    takesSessionMeta: () => true,
  })
}
```

桥在首轮 prompt 前把 `_meta.doubao.systemPrompt` 前置注入。**注意**：这段要走 packed 里的 spec 补丁，不在本仓库的桥代码里。

WorkBuddy 不用这个：它的 spec 用的是 `instructionsInWorkspace`，把常驻设定写进工作区文件 `CODEBUDDY.local.md`，桥自己读文件即可。

---

### 3. 模型下拉根本不显示

**现象**：新建 bot 面板里，该 agent 那一行只有权限设置，没有模型选择。

**根因**：spec 里 `modelDiscovery: {kind:'unavailable', reason:'...lists its models only inside a session...'}`。Orca 见到 `unavailable` 就不画模型控件。

**修复**：改成 `{kind:'session', listingNamesConfiguredModel:false}`，模型清单改由 `session/new` 的 configOptions 上报。

**定位方法**：

```powershell
# Orca 把已发现模型缓存在这个库里（value 是 zstd 压缩的 JSON）
python -c "import sqlite3,base64,zstandard; ..."  # 见 docs 末尾脚本
```

---

### 4. 在 Orca 里选模型，应用那边纹丝不动

**现象**：下拉能选，选完也显示新值，但桌面版还是老模型。

**根因**：Orca 的 `adoptSatisfiedWrite`：桥上报的 `currentValue` 已经等于用户选的值时，它认为「已满足」，**不发** `session/set_config_option`。桥如果上报的是缓存值（用户手动在应用里换过模型），就会出现「Orca 以为已经是了 → 跳过下发」。

**修复**：
1. `configOptions()` 每次都现读应用界面上的真实模型
2. 每轮 prompt 前再对齐一次（`sync_model`），不一致就自己补切
3. 应用侧被手动改过时，把真实值用 `config_option_update` 回推给 Orca

---

## 二、DOM / CDP 侧

### 5. 豆包：点不动 radix 菜单

**现象**：CDP 发鼠标事件到菜单项，视觉上有 hover，但不触发选中。

**根因**：radix 的菜单只监听 `PointerEvent`。

**修复**：用 JS 构造 `new PointerEvent('pointerdown', {bubbles:true})` 派发，再补 `pointerup`。

---

### 6. WorkBuddy：模型菜单用 JS click 打不开

**现象**：`document.querySelector('.cr-model-selector__trigger').click()` 返回成功，但菜单不出现。

**根因**：那个 button 只认真实鼠标事件链。

**修复**：拿按钮的 `getBoundingClientRect()` 中心点，走 CDP 的 `Input.dispatchMouseEvent`（`mousePressed` + `mouseReleased`）。

**反例**：菜单**条目**反而吃 JS 的 `.click()`。但如果在条目上先派发 `pointerdown` 再 `click()`，菜单会在 pointerdown 时先关掉，导致 `click()` 落在空气上——所以条目只用 `.click()`，别叠 pointer 事件。

---

### 7. 回答完成后，`.assistant-message` 消失

**现象**：生成中能查到 `.assistant-message`（带 `_loadingMessage_` 类），答完之后 `querySelectorAll` 返回 0，但页面上答案明明还在。

**根因**：答完后该节点被替换/换类名（虚拟列表重建）。

**修复**：改用稳定容器：

| 用途 | 选择器 |
| --- | --- |
| 每轮助手回复 | `.cr-agent` |
| 回复正文 | `.cr-markdown` |
| 收尾标记（只有答完才有） | `.conversation-finished-footer` |
| 用户气泡 | `.cr-self-message` |

**定位方法**：dump 一次 `.cr-document` 里所有元素的 class 统计，别靠猜。

---

### 8. 把进度外壳当答案

**现象**：桥吐给 Orca 的「答案」是 `WorkBuddy / 已处理 3s / 思考中`。

**根因**：生成中 `.cr-agent` 里只有进度外壳，正文容器 `.cr-markdown` 还没挂载；取 `innerText` 兜底就会拿到外壳。

**修复**：`.cr-markdown` 不存在时直接返回空串，不兜底。

---

### 9. 豆包：切会话后旧 DOM 还在，答案取错

**现象**：两次问同样的问题会卡死；或取到的答案属于上一个会话。

**根因**：豆包切会话不是销毁节点，旧会话的 `receive_message` 仍在页面里（26 条里只有 3 条属于当前会话）。

**修复**：先把范围收窄到当前可见的 `[data-testid="message-list"]`，再在其中取「最后一个用户气泡之后」的回复；判定收工不看「文本是否变化」，而看「最后一个用户气泡之后是否出现了新回复」。

---

### 10. 豆包：答完了还要干等 20 秒

**现象**：2 秒就答完了，桥要等 30 秒以上。

**根因**：旧判定是「文本连续 22 秒没变才算说完」。

**修复**：用豆包自己的收尾信号——preamble 文字变成「共用时 …」——加上「文本 2 秒没动」双条件；轮询间隔 1.5s → 0.7s。实测 35s → 11s。

---

### 11. 豆包窗口最小化后 DOM 不刷新

**现象**：send 按钮消失、等待循环把「页面没人动」误判成「一直在 thinking」。

**修复**：动手前先把窗口 `ShowWindow(SW_RESTORE)` 还原一次（`dbask.py: restore_doubao_window()`）。

---

### 12. WebSocket 握手被拒（403）

**现象**：连 CDP 的 `webSocketDebuggerUrl` 报 origin 不被允许。

**修复**：Python 的 `websocket-client` 要传 `suppress_origin=True`；或者给应用加 `--remote-allow-origins`。

---

## 二·补、2026-12-05 串消息 / 吞话专项

这五条都是「看起来像模型抽风，其实是页面与会话状态没对齐」。

### 12.1 输入框残留草稿 → 每轮都回「豆包这次没返回内容」

**现象**：不管问什么，Orca 里 2 秒内回一句「（豆包这次没返回内容，重发一次试试）」，豆包那边什么都没收到。

**根因**：Orca 在 SOUL.md 变化时会把 `[Your SOUL.md was updated; ...]` 写进输入框却不发送；`dbask` 下一轮看到输入框非空（`draft and q not in draft`）就 `rc=4` 整轮放弃。

**修复**：把「自己/Orca 留下的草稿」判定为可覆盖 —— `draft` 以 `[Your SOUL.md` / `[Orca:` 开头，或 `draft in q`，或 `q.startswith(draft[:40])`。

**定位方法**：`bridge.log` 里该轮只有 `ask(stream)`、没有 `已发送（clicked）`，也没有 dbask 的 `第 1 轮`。

---

### 12.2 会话串线：写进别人的会话 / 读到别人的答案

**现象**：A 会话的提问出现在 B 会话里；或者问一句新话，回来的却是另一条会话的旧答案（实测读到 538 字属于别处的回答）。

**根因**：豆包把多条会话的 DOM 同时挂着，`document.querySelector` 取的是**第一个**（往往是隐藏会话）；另外窗口被切走时 `wait_answer` 仍在当前页面上取最后一条消息。

**修复**：所有元素查询改成「取最后一个 `offsetParent !== null` 的」；`goto_chat()` 失败就中止本轮（`error=chat-switch-failed`，退出码 5）；`wait_answer(expect_chat=…)` 每轮采样前校验会话 id，切走就切回，连切 3 次失败则放弃。

---

### 12.3 新任务开场白被当成答案

**现象**：问「你是谁」，Orca 里回 `Hi! What should I start on?`（27 个字符）。

**根因**：`dbask` 新建任务后，豆包会先渲染一句自动开场白；`wait_answer` 只比较「长度变化」，把这句当成了本轮答案。

**修复**：`_WELCOME` 黑名单 + `is_welcome()`（限定 60 字以内），命中就当作还没有答案。

---

### 12.4 Orca 前缀把用户的话一起吞掉

**现象**：同一个问题，有时 19 秒正常回答，有时 0 秒回一句「（已收到这次的设定更新。）」。

**根因**：Orca 会把宿主管控文本拼在用户消息前面，而且是**多层嵌套**：

```
[Your SOUL.md was updated; ...]
<<<SOUL.md
...
>>>

[Orca: if you asked your owner a question in this chat that's clearly still unanswered, ...]

测试五：你是谁          ← 只有这一句是用户说的
```

桥早期「看到前缀就整条丢弃」，用户的话跟着被扔掉。

**修复**：循环剥前缀（SOUL 段按 `>>>` 切，`[Orca:` 段按 `]` 切），剥到不再以标记开头为止；剥完真的是空，才回「已收到」。

**判据**：`bridge.log` 里应出现
`prompt 结构：blocks=1 lens=[1001]` → `剥掉一段 …（1001 字 → 剩 468 字）` → `剥掉一段 …（468 字 → 剩 7 字）` → `ask(stream): 测试五：你是谁`。

---

### 12.5 桥进程常驻，改代码不生效

**现象**：改完 `doubao_acp.py`，在 Orca 里试还是老行为。

**根因**：Orca 复用同一个 `doubao_acp.py --acp` 子进程，Python 已经把代码读进内存。

**修复**：改完先杀进程再试

```powershell
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -like '*doubao_acp*' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
```

Orca 下一次发消息会重新 spawn 一个。

---

## 三、进程 / 启动侧

### 13. 豆包没有环境变量开关

**结论**：把 `Doubao.dll`（340MB）整块扫了一遍，只有 Chromium 标准的 `--remote-debugging-port` 命令行参数，**没有任何 `DOUBAO_*DEBUG*` 之类的环境变量钩子**。所以豆包只能靠「启动时带参数」。

WorkBuddy 相反：主进程里有

```js
let n = process.env.WORKBUDDY_REMOTE_DEBUGGING_PORT;
if (n && /^\d+$/.test(n)) {
  electron.app.commandLine.appendSwitch('remote-debugging-port', n);
  electron.app.commandLine.appendSwitch('remote-allow-origins', ...);
}
```

设一个用户级环境变量就永久生效。

---

### 14. 不要自动强杀重启用户正在用的应用

**教训**：早期看门狗发现「应用在跑但没调试端口」就强杀重启，结果用户主动关掉应用后又被拉起来，任务栏不停冒窗口。

**现在的策略**：
- 应用**没在跑** → 可以带端口拉起
- 应用**在跑但没端口** → 什么都不做，直接返回明确错误，让用户自己决定何时重启

---

## 附：解 Orca 模型缓存的小脚本

```python
import sqlite3, base64, zstandard, os
p = os.path.expandvars(r"%APPDATA%\orca\agent-model-catalog.db")
c = sqlite3.connect("file:" + p + "?mode=ro", uri=True)
for key, seq, val in c.execute("select key, seq, value from rows"):
    agent = key.split("\0")[0]
    if agent not in ("doubao", "codebuddy"):
        continue
    raw = base64.b64decode(val.split(":", 1)[1])
    txt = zstandard.ZstdDecompressor().decompress(raw, max_output_size=200000)
    print(agent, seq, txt.decode("utf-8", "replace")[:800])
```
---

## 15. WorkBuddy 发不出去：字进得去、发送按钮不动

现象：`send()` 之后屏幕上能看见字，`button[aria-label="发送"]` 却一直 `disabled`，
上层只会得到一句「发送按钮点不动」。

根因：5.12.3 的输入框是 Slate.js。`document.execCommand("insertText"/"delete")`
只改 DOM，Slate 的 model 不产生节点 —— `[data-slate-leaf]` 仍然是 0，按钮按 model
判空，所以永远不可点。旧版 `_insert()` 恰好「execCommand 优先、insertText 兜底」，
于是稳定踩中。

正确顺序：

1. `Page.bringToFront` + `Emulation.setFocusEmulationEnabled`。窗口被遮挡/最小化时
   `document.visibilityState === "hidden"`，输入事件根本到不了页面。
2. 用 CDP 真鼠标点在编辑器中心（`Input.dispatchMouseEvent` mousePressed/mouseReleased）。
3. `Input.insertText`（走浏览器输入管线，Slate 通过 beforeinput 能收到）。
4. **判据看 `[data-slate-leaf]` 有节点、且发送按钮 `disabled === false`**；
   不要看 innerText / `data-slate-string` —— DOM 里有字、model 里没有，正是这个坑。
5. 上面都不行，才退回 execCommand。

连带修掉的三处：

- `editor_text()` 要去掉 `\ufeff` / `\u200b`，否则空输入框被判成「还有草稿」，
  发完一条就永远报「点了发送但输入框没清空」。
- 草稿守卫要放行「我们自己上一轮的残留」（`[Orca:` / `[Your SOUL.md` / 常驻设定），
  否则一次失败会永久卡住后面每一轮。
- `new_task()` 点完必须验证真的离开了原会话（`.cr-markdown` 归零），
  否则消息会发进上一条旧对话（12-06 发进过 18 小时前的会话）。

另有一个环境级问题：WorkBuddy 渲染进程会自己重启（实测 05:08 整批进程换新），
WS 直接 `WinError 10053`。`Cdp.call()` 现在断一次就重连再发一次，不让上层看见
「明明还在跑却连不上」。
### 16. 模型下拉里只剩下几个模型（读菜单失败被缓存了 6 小时）

**现象**：Orca 里机器人能选的模型只有 5 个以内，而应用窗口里的模型菜单是全的。`bridge.log` 里能看到某一刻 `catalog: 5 models`（WorkBuddy）或「模型菜单没读到」。

**原因**：桥每隔 6 小时读一次应用的模型菜单，结果存成缓存文件（`wbmodels.json` / `qwmodels.json` / 豆包的模型缓存）。以前的写法是：读不到菜单时改用内置的应急短名单，**并且照样写进缓存文件**，于是这一次失败被当成有效结果用满 6 小时。读菜单失败是偶发的（窗口在后台、应用正忙、菜单没来得及显示）。

**现在的做法**：读不到时短名单只临时用，不写缓存，下一次用到时重读；读菜单最多试三次；缓存文件里如果是以前留下的短名单，也会重读。

**排查**：看缓存文件里 `models` 的个数；看 `bridge.log` 里 `catalog:` 这一行。重新打开机器人后下拉还不全，再按第 3 节清 Orca 自己的模型缓存。
