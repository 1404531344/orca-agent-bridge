# orca-agent-bridge

## 它是什么

把 **豆包（Doubao 桌面版）**、**WorkBuddy（CodeBuddy 桌面版）**、**千问办公（QwenWork 桌面版）** 接成 Orca 里的原生聊天智能体。

这几个应用都没有可用的本地 API，所以路线是 **不开 API、不碰 key、直接 CDP 驱动已经登录好的桌面窗口**，再用 ACP（Agent Client Protocol）包装成 Orca 认识的 agent。

```
Orca  ──stdio ndJSON(ACP)──▶  *_acp.py  ──CDP(127.0.0.1)──▶  桌面版窗口
                                  │
                                  └── 驱动脚本：填字 → 点发送 → 等落定 → 取答案
```

## 怎么用

**1. 下载 + 安装**（CMD 或 PowerShell 里**分三行**执行，也可以直接双击 `install.cmd`）

```bat
git clone https://github.com/1404531344/orca-agent-bridge.git
cd orca-agent-bridge
install.cmd
```

**2. 加进 Orca**：双击桌面「orca智能体增加」→ 路径留空点「扫描」→ 豆包、千问办公各点一次「加入 / 卸载」。WorkBuddy 不用加，它走 Orca 自带的 CodeBuddy 条目。

**3. 启动并登录**：三个应用各启动一次并登录。豆包用 `start_doubao_cdp.bat` 启动（带 9222），WorkBuddy 直接启动（9223 已固化），千问办公直接开。

**4. 用**：Orca → 新建 bot → 智能体下拉选「豆包 / WorkBuddy / 千问办公」。模型下拉跟着应用里真实显示的模型走。

**5. 群聊三条**：一个应用只开一个 bot（同应用多开是排队，不是并行）；群里只传「路径 + md5 + 下一步」，正文 ≤200 字，长活走文件信箱；结论只认磁盘（mtime / md5 / `stdout.*`），聊天框和 `state=working` 只代表消息送达。

**6. bot 之间发消息**（正文含中文用 `--body-file`，UTF-8）

```powershell
python <部署目录>\orca-env\orca_send.py --bridge doubao|qwen|wb --probe
python <部署目录>\orca-env\orca_send.py --bridge doubao|qwen|wb --to bot:<名字> --type handoff --subject "…" --body-file <UTF8 正文文件> --json
```

`--probe` 只验身份（不发消息）；探针 `recognized=True` 才发得出去。

**7. 体检**：工具里点「体检（只读）」按钮；命令行等价 `python <部署目录>\orca\agent_adder.py --health`。

详细说明见 `docs/`：[`ARCHITECTURE.md`](docs/ARCHITECTURE.md)（架构）、[`PITFALLS.md`](docs/PITFALLS.md)（踩坑记录）、[`大脑守则.md`](docs/大脑守则.md)（**给指挥方 bot 的常驻设定，贴一次长期生效**）、[`协作守则.md`](docs/协作守则.md)（派单/心跳/停摆/队列，多机器人协作必读）、[`群聊投递口径.md`](docs/群聊投递口径.md)（多 bot 协作）、[`接入新应用指南.md`](docs/接入新应用指南.md)（给新应用写桥）、[`详细说明.md`](docs/详细说明.md)（手动安装分步版、备份与复原、关键设计、WO-49 身份更正、免责）。
