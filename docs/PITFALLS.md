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
