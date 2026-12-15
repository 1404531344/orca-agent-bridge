# Bot 用量（Orca 插件）

右侧栏面板 `Bot 用量`：每个机器人一张卡片，名字下面显示：

- **速度**：最近几条回复的输出 token / 秒（DeepSeek Harness 按每条回复的 step 时间精算）
- **今日 / 累计**：token 总量、估算费用（元）
- **最近一轮**：时间 · 耗时 · 费用
- **全部轮次明细**（每个机器人自己卡片下方）：该机器人的全部轮次可折叠表格（时间 · 耗时 · tokens · 费用），按时间倒序、可滚动，带筛选框
- **DeepSeek 卡片头顶时段条**：DeepSeek 机器人卡片最上方一条像时钟的 24 小时时间轴——橙色=高峰、灰色=低谷（工作日 09:00–12:00、14:00–18:00 为高峰），带每 3 小时刻度和 00/06/12/18/24 时间刻度、当前时间指针；倒计时文字放在右边框，如「平价 · 25 分钟后进入高峰」（高峰时为「高峰 · xx 分钟后进入平价」）。由 worker 生成 PNG 到 `assets/pricebar-*.png`，每 3 秒刷新
- **卡片中间**：显示「剩余 ¥x.xx」——DeepSeek 账号余额（`platform.deepseek.com/api/v0/users/get_user_summary`，读 `~/.dsh/.credentials.yaml` 里账号 token，60 秒缓存）；其他机器人暂时显示「剩余 —」
- **顶部**：只有「Bot 用量」标题和高峰/空闲徽标；合计/账户汇总卡已按要求去掉

## 数据从哪来

- 机器人/工作区列表与状态：Orca 的 `workspace.list`；会话历史与 `totalTokens`：Orca 的 `agent.listSessions`
- DeepSeek Harness：`~/.dsh/sessions/<路径>/<会话id>/session.v4.jsonl.zstd` 里的 `assistant/message.usage` 与 `step/start` 时间
- Claude Code：`~/.claude/projects/**/*.jsonl` 的 `message.usage`
- Codex：`~/.codex/sessions/**/*.jsonl` 的 `token_count` 事件
- 其他 agent（Kimi / GPT / Gemini 等）：先尝试上面的日志；没有就从 Orca 的会话历史拿总 token，用两次刷新之间的增量算速度
- 豆包 / 千问 / WorkBuddy 是桌面应用，没有 API token 数据，卡片会写明

## 费用

目前只内置了 DeepSeek Flash 的官方峰谷价（元/百万 token：缓存命中 0.04/0.02，未命中输入 2/1，输出 8/4；北京时间工作日 9–12、14–18 为高峰，其余空闲）。其他模型先显示 token，费用显示 `—`；要加单价改 `src/worker.ts` 里的 `priceFor()`。

## 改与看

源码 `D:\Tools\orca-bot-usage`，已作为开发插件加载在本机 Orca，编辑保存后自动重载。打开面板：右侧栏图标（仪表盘）或
`orca plugin open local.bot-usage --panel bot-usage`。
