# 设计：Orca 桥重新设计

> 2026-12-22 定稿，12-23 并入本仓库。现有实现继续在生产上跑；按本文的步骤逐步替换。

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

1. **一个应用实例只有一个写者（hub）。** ACP 进程只翻译协议；所有会话/窗口/轮次状态由 hub 在内存里持有并落到 SQLite。跨进程锁文件、陈旧锁、「删不掉的锁」整类消失。
2. **选择器和界面文案只写在 `apps/<app>/contract.py`。** 每一项有名字（如 `EDITOR`、`SEND_BUTTON`、`BUSY_TOAST`、`PERM_ALLOW_ONCE`），`bridge doctor --dom` 逐项在真实页面上校验并报告哪一项失效。应用升级时改一个文件、跑一次自检，不再全仓库 grep。
3. **一轮对话用状态机，不用聊天正文猜。** `IDLE → TYPING → SENT → GENERATING → DONE | BUSY | BLOCKED | QUOTA | ERROR`，每次转移都记事件流水。watchdog 等工具读状态，不读界面文字。
4. **窗口有归属和租约。** 登记里写明 `owner`（会话键）、`target_id`、`hwnd`、`last_used`；只有超过租约（默认 2 小时）没人续的窗口才会被回收。只读路径（读模型清单等）绝不新开窗口；带会话键的路径绝不退回用户主窗口。
5. **部署是带版本的包。** 仓库打 tag → `bridge deploy` 复制并写入 `VERSION` → `bridge status` 显示仓库 / 部署目录 / 运行中进程三处版本，不一致就报。文档不再手记 MD5。
6. **应用无关的逻辑只写一份。** 新接一个应用 = 写 `contract.py` + `page.py`，其余复用。

## 不变的东西（旧桥踩坑换来的红线，新桥照守）

- 不自动杀掉或重启用户正在用的应用；端口不通且应用在跑，直接返回明确错误。
- 豆包：每条会话一个窗口，窗口在后台/最小化，不抢前台。
- 同一账号「本地电脑」同一时间只能一个会话占用；豆包发送前切「工作 · 云电脑」并把权限设为「全部允许」（2026-12-22 拍板）；基础套餐没有云电脑时按 5 / 15 / 30 秒退避重试，仍忙才报「本地电脑被占」。
- 拉起任何子进程一律无窗口，网络与子进程调用一律带超时。
- Orca 的请求前缀（`[Orca: …]`、`[Your SOUL.md …]`、群聊引用）按旧仓库已验证的规则剥离，测试用例原样搬入。

## 分步走（每一步都能单独上线、单独回退）

| 步 | 内容 | 上线方式 | 回退 |
|---|---|---|---|
| 0 | **地基**：`bridge/store.py` + 测试（已落地，CI 跑 `tests\test_store.py`） | 已在仓库里，尚未接入任何桥 | — |
| 0½ | **去重①**：三份驱动里一字不差、连常量也一字不差的 17 个函数 + 13 个常量 → `bridge/orca_mail.py`（已落地，五处部署） | 已上线；`tools/deploy_doubao.py` 会把 `bridge\` 包随桥部署 | 把各目录的 `*_acp.py.bak-deploy-*` 换回 || 0⅔ | **去重②**：剩余一字不差的 13 个函数 + 4 个等价小函数 + `_sender_map_path` → `bridge/orca_mail.py`；各桥的 `log` 和路径用 `configure()` 注入（已落地，五处部署） | 已上线 | 同上 |
| 0¾ | **去重③**：5 个「一边修了另一边没跟上」的函数统一（`log / rotate_logs / save_catalog / _dump_long_answer / _fix_paths`，前缀、环境变量名、文件锁用 `configure()` 注入）；5 个应用本身不同的保留并注明（`load_catalog / live_current / main / _cwd_key / _hold_from`）。**去重到此完成。**（已落地，五处部署；`tools/check_shared_module.py` 守住共用模块） | 已上线 | 同上 |
| 1 | 豆包线：hub 骨架，接管「会话 ↔ 聊天」映射和窗口登记；页面操作暂由旧 `dbask.py` 执行 | **会话映射已接入**（12-23）：`STATE_STORE_MODE` 开关，只在分身 3 打开试运行；窗口登记和去锁待做 | Orca 里把分身 3 的智能体切回旧桥；或去掉部署脚本里的 `state_store` 重新部署 |
| 2 | 豆包线：`apps/doubao/contract.py`，`dbask.py` 里 49 处 `querySelector` 改读契约；`bridge doctor --dom` | 同上 | 同上 |
| 3 | 豆包线：`TurnRunner` 替换 `busy / finished_marker / looks_done`；事件流水接入 | 同上 | 同上 |
| 4 | 主豆包切到新 hub | 观察 3 天 | 切回 |
| 5 | `tools/`（bot_send / watchdog / queue）改读 `bridge status --json` | 逐个工具切换 | 每个工具保留旧读法开关一个版本 |
| 6 | 千问办公、WorkBuddy 接入同一 hub（它们各只有一个窗口，比豆包简单） | 逐个应用切换 | 切回 |
| 7 | 部署与文档：`install.cmd`、README 瘦身到 200 行内、CHANGELOG 独立 | — | — |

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
