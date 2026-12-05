# 架构

## 整体链路

Orca 的 bot / 原生聊天走 ACP（Agent Client Protocol）：`stdin/stdout` 上的 ndJSON JSON-RPC。它对 agent 的要求只有几件事：

1. `initialize` 返回协议版本和能力
2. `session/new` / `session/load` 返回 `sessionId` 和 `configOptions`
3. `session/prompt` 收问题、以 `session/update` 流式吐 `agent_message_chunk`、最后回 `stopReason`
4. `session/set_config_option` 接受权限模式 / 模型 / 思考深度的切换

桥就是把 (3)(4) 这两件事翻译成「操作桌面窗口」。

```
Orca main process
  │  启动 agent 命令（CreateProcess，无 shell）
  ▼
doubao.exe / codebuddy.exe        ← C# 垫片，只做句柄继承
  │
  ▼
*_acp.py                          ← ACP 服务端 + 会话状态 + configOptions
  │  CDP JSON/WebSocket
  ▼
豆包 / WorkBuddy 渲染进程          ← 真实登录态、真实模型、真实回答
```

## 为什么需要 C# 垫片

Orca 用 Node 的 `child_process.spawn`（Windows 上是 `CreateProcess`）直接拉起 agent，**不经过 cmd.exe**。所以：

- `.cmd` / `.bat` 垫片不可用——不是可执行映像，CreateProcess 拉不起来
- `.ps1` 同理

`doubao_shim.cs` / `wb_shim.cs` 做的事：`CreateProcess` 起 Python，用 `STARTF_USESTDHANDLES` 把自己的 stdin/stdout/stderr 原样传给子进程。ACP 是长连接双向流，句柄必须直通，任何中间层缓冲都会把协议卡死。

WorkBuddy 那边还有个例外：Orca 对 `codebuddy` 这个 id 实际会解析到 `%APPDATA%\npm\codebuddy.cmd`（npm 全局 bin 里的 shim），由 cmd.exe 拉起，参数还带引号。所以那个 `.cmd` 里的分支判断必须用 `%~1` 而不是 `%1`——用 `%1` 匹配不上带引号的参数，表现是静默 fallback 到真 CLI 然后立刻退出。

## ACP 会话模型

```
session/new
  ├─ 生成 sessionId
  ├─ 读工作区的 CODEBUDDY.local.md / CLAUDE.md（Orca 把 bot 常驻设定写在里面）
  └─ 返回 configOptions（mode / model / effort）

session/prompt（首轮）
  ├─ 注入常驻设定（截断到 3000 字，桌面版输入框吃不下几万字）
  ├─ 新建一个对话（豆包：新工作任务；WorkBuddy：新建任务）
  └─ 发问 → 轮询 → 收尾 → 分片回吐

session/prompt（后续轮）
  └─ 直接在同一个对话里继续问
```

桌面版没有「按 sessionId 恢复上下文」的能力，所以 `session/load` 只做接管：接受 Orca 传来的 id，下一次 prompt 时新开一个对话。

## configOptions 的字段约定

Orca 用 `category` 区分这三类，字段名必须是这几个：

| category | id 建议 | 作用 |
| --- | --- | --- |
| `mode` | `mode` | 权限模式下拉 |
| `model` | `model` | 模型下拉 |
| `thought_level` | `effort` | 思考深度下拉 |

```jsonc
{
  "id": "model",
  "name": "模型",
  "type": "select",
  "category": "model",          // 必须
  "currentValue": "Hy4 flash",  // 必须是应用此刻的真实值
  "options": [{"value": "Hy4 flash", "name": "Hy4 flash"}]
}
```

豆包额外报 `effort`（低/中/高/极高/最高），WorkBuddy 不报（它没有这个维度）。

## 模型切换的真实链路

```
Orca 下拉选中 "MiniMax-M4"
  → session/set_config_option {configId:"model", value:"MiniMax-M4"}
  → 桥调用 wbmodel.set_model()
  → CDP 打开模型菜单 → 点条目 → 读输入框显示文字校验
  → 回 configOptions（currentValue 已是新值）
```

模型菜单的触发器只认真实鼠标事件，JS 的 `element.click()` 打不开——这一点在 `PITFALLS.md` 里详述。

## 失败与降级

- 端口不通且应用没在跑：桥按需带端口拉起（豆包侧实现了，WorkBuddy 靠环境变量常开）
- 端口不通但应用在跑：**绝不强杀重启**——那会打断用户正在进行的对话；直接返回明确错误
- CDP 连接异常：`reset_cdp()` 丢弃连接，下一次自动重连
