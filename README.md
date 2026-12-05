# orca-agent-bridge

把 **豆包（Doubao 桌面版）** 和 **WorkBuddy（CodeBuddy 桌面版）** 接成 [Orca](https://github.com/) 里的原生聊天智能体。

两个应用都没有可用的本地 API：豆包没有对外 API，WorkBuddy 的 CLI 需要云端凭证校验（当前服务端 504，无法通过）。所以这套桥的路线是 **不开 API、不碰 key、直接 CDP 驱动已经登录好的桌面窗口**，再用 ACP（Agent Client Protocol）把它包装成 Orca 认识的 agent。

```
Orca  ──stdio ndJSON(ACP)──▶  *_acp.py  ──CDP(127.0.0.1)──▶  桌面版窗口
                                  │
                                  └── 驱动脚本：填字 → 点发送 → 等落定 → 取答案
```

## 目录

| 目录 | 内容 |
| --- | --- |
| `doubao/` | 豆包桥：ACP 服务、CDP 问答器、模型切换器、C# stdio 垫片 |
| `workbuddy/` | WorkBuddy 桥：ACP 服务（本地 CDP 模式 + 旧 HTTP 网关模式）、CDP 问答器、模型切换器 |
| `orca/` | 给 Orca 打补丁用的一组脚本（重打包 asar、修 unpacked 头、各功能补丁） |
| `docs/` | 架构说明与踩坑记录 |

## 两个桥的能力对照

| | 豆包 | WorkBuddy |
| --- | --- | --- |
| 传输 | stdio ACP | stdio ACP |
| 驱动方式 | CDP 9222 | CDP 9223 |
| 模型下拉 | 18 个 | 19 个（含「快速/均衡/极致」三档） |
| 推理强度 | 5 档（低/中/高/极高/最高） | 无（该应用没有这个维度） |
| 切模型是否真的生效 | 是（写回应用） | 是（写回应用） |
| 权限模式 | 每次询问 / 完全访问 | 每次询问 / 完全访问 |

## 安装

### 0. 前置

- Windows 10/11
- Python 3.12
- Orca（Electron 应用）
- 豆包桌面版、WorkBuddy 桌面版，均已登录

### 1. 打开 CDP 调试端口

**豆包**：只认命令行参数，桌面版没有环境变量开关。

```bat
start "" "D:\doubao\app\Doubao.exe" --remote-debugging-port=9222
```

> `D:\doubao\Doubao.exe` 是 launcher。用 `app\Doubao.exe` 直接起更稳。

**WorkBuddy**：主进程读环境变量，设一次就永久生效（推荐）。

```powershell
[Environment]::SetEnvironmentVariable('WORKBUDDY_REMOTE_DEBUGGING_PORT','9223','User')
```

设完重启 WorkBuddy。之后不管从快捷方式、更新器还是看门狗启动，都会自动开 9223 并配好 `remote-allow-origins`。

### 2. 放置脚本

默认路径（脚本里是硬编码的，改了要同步改路径常量）：

```
D:\Tools\doubao-agent\      ← doubao/
D:\Tools\db\v2\             ← doubao/dbask.py, dbmodel.py, dom.json
D:\Tools\wb-agent\          ← workbuddy/
D:\Tools\wb\                ← workbuddy/wbask.py, wbmodel.py（wb_acp.py 会 sys.path 引用）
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
python orca\patch_doubao_models.py      # 豆包：把 modelDiscovery 从 unavailable 改成 session
python orca\patch_wb_models.py          # WorkBuddy：同上
python orca\repack_asar.py              # 重新打包 app.asar
python orca\fix_unpacked_header.py      # 修 unpacked 头（改了 unpacked 文件才需要）
powershell -File orca\restart-orca.ps1  # 重启 Orca
```

`orca/` 里的脚本默认按 `%LOCALAPPDATA%\Programs\orca` 和 `D:\Tools\orca\asar_packed` 布局写，换机器要改顶部常量。

## 关键设计

**为什么必须让桥上报「真实」的当前模型值**

Orca 的 config option 状态里有一条 `adoptSatisfiedWrite`：如果 agent 上报的 `currentValue` 已经等于用户在下拉里选的值，它判定「已经满足」，**根本不发 `session/set_config_option`**。所以桥每次生成 configOptions 都必须现读应用界面上真实显示的模型，否则在 Orca 里选模型不会产生任何动作。

**为什么 mode 选项必须带 `category: "mode"`**

Orca 的越界判定用 `child.options.reportedPermissionMode → select(category)`，而 `select()` 是按 option 的 `category` 字段匹配、不是按 id。桥如果不带 `category`，`select('mode')` 返回 null，Orca 判定「需要重新获取权限」，然后每轮启动完立刻 evict，表现为无限重启。

**为什么先发完再一次性分片，而不是边生成边推**

桌面版在生成过程中，消息容器里除了正文还有「WorkBuddy / 已处理 Ns / 思考中」这类进度外壳，直接读 `innerText` 会把这些当答案推给用户。等收尾标记出现、正文稳定后再分片推送，代价只是几秒的首字延迟，换来干净的输出。

更多细节见 `docs/ARCHITECTURE.md` 与 `docs/PITFALLS.md`。

## 安全说明

- 仓库里**不含**任何 API key、token、cookie、账号信息。
- 桥不使用、不存储、不转发应用的登录凭证；它只操作已经登录好的窗口界面。
- CDP 端口只监听 `127.0.0.1`。

## 免责

这是对闭源桌面应用的界面自动化，属于非官方集成。应用更新可能改动 DOM 结构或内部实现，届时需要按 `docs/PITFALLS.md` 里的方法重新定位选择器。请自行确认符合相关软件的使用条款。
