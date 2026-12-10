"""queue_dispatch.py —— 底层派活器（不需要任何大模型）

每 2 分钟由计划任务静默调用：
  1. 读待派队列里的「待领」行
  2. 看目标 bot 在 Orca 里是不是 idle（state != working）
  3. 是就发 handoff，并把行状态改成「已派：msg_xxx」

这样「谁闲着、有活就派」变成基础设施，不再占一个机器人。
用法：
  python queue_dispatch.py            # 正常跑
  python queue_dispatch.py --dry-run  # 只看要派什么，不发不改
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time

# 这些脚本由 pythonw 在后台运行；它们再去调命令行程序（orca.exe 等）时，
# 不加这个开关就会弹出一个黑色窗口。
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
# orca.exe 自己会再申请一个新的命令行窗口，光有上面这个开关还不够；
# 再告诉它「窗口按隐藏方式显示」，双保险。
NO_WIN_SI = subprocess.STARTUPINFO()
NO_WIN_SI.dwFlags |= subprocess.STARTF_USESHOWWINDOW
NO_WIN_SI.wShowWindow = 0          # SW_HIDE

HERE = os.path.dirname(os.path.abspath(__file__))
QUEUE = os.environ.get("QUEUE_FILE", r"D:\WorkBuddy\2026-12-04-03-20-16\reports\待派队列.md")
ORCA = os.environ.get("ORCA_CLI") or os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Programs", "orca", "resources", "bin", "orca.exe")
SEND = os.path.join(HERE, "orca_send.py")
LOG = os.path.join(HERE, "dispatch.log")
TAIL = (
    "\n\n1 心跳：每 10 分钟往卡里写一行「在做什么 + 最近一条证据（行号/文件名/落盘时间）」。\n"
    "2 超时自停：同一单超过 20 分钟没有任何落盘进展，停下，写清「卡在哪一步、最后证据、你的判断」，然后投 handoff。\n"
    "3 收工必投 handoff：只在窗口回话等于没报。\n"
)


def log(msg: str) -> None:
    line = "%s  %s\n" % (time.strftime("%m-%d %H:%M:%S"), msg)
    with open(LOG, "a", encoding="utf-8") as fh:
        fh.write(line)


def agent_states() -> dict:
    """title -> state（working / done / ...）"""
    try:
        out = subprocess.run([ORCA, "agent", "list", "--json"], capture_output=True,
                             text=True, encoding="utf-8", errors="replace", timeout=40,
                         creationflags=NO_WIN, startupinfo=NO_WIN_SI).stdout
        data = json.loads(out)
        agents = (data.get("result") or {}).get("agents") or []
        return {a.get("title"): a.get("state") for a in agents if a.get("title")}
    except Exception as exc:
        log("读 agent 列表失败：%r" % (exc,))
        return {}


def read_queue():
    with open(QUEUE, encoding="utf-8") as fh:
        return fh.readlines()


def parse_rows(lines):
    rows = []
    for idx, line in enumerate(lines):
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 5 or cells[0] in ("#", "---") or set(cells[0]) <= {"-"}:
            continue
        rows.append((idx, cells))
    return rows


def main() -> int:
    dry = "--dry-run" in sys.argv
    lines = read_queue()
    states = agent_states()
    changed = 0
    for idx, cells in parse_rows(lines):
        num, status, task, owner, note = cells[:5]
        if status != "待领":
            continue
        # 队列表里写「监工」「豆包2」这种简称也要能对上 Orca 里的全名
        target = owner if owner in states else None
        if target is None:
            cands = [t for t in states if owner and (owner in t or t in owner)]
            if len(cands) == 1:
                target = cands[0]
        if target is None:
            log("第 %s 条派给「%s」，但 Orca 里没有能对上的 bot，跳过" % (num, owner))
            continue
        if states.get(target) == "working":
            log("第 %s 条：%s 正忙，下一轮再看" % (num, target))
            continue
        body = "%s\n\n备注：%s\n%s" % (task, note or "无", TAIL)
        if dry:
            log("[dry] 会派第 %s 条给 %s：%s" % (num, target, task[:40]))
            continue
        try:
            out = subprocess.run(
                [sys.executable, SEND, "--bridge", "qwen", "--to", "bot:" + target,
                 "--type", "handoff", "--subject", task[:40], "--body", body, "--json"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                         creationflags=NO_WIN, startupinfo=NO_WIN_SI).stdout
            mid = ""
            m = re.search(r'"messageId"\s*:\s*"([^"]+)"', out or "")
            if m:
                mid = m.group(1)
            if not mid:
                log("派第 %s 条失败：%s" % (num, (out or "")[:160]))
                continue
            lines[idx] = lines[idx].replace("| 待领 |", "| 已派：%s |" % mid, 1)
            changed += 1
            log("已派第 %s 条 → %s（%s）" % (num, target, mid))
        except Exception as exc:
            log("派第 %s 条异常：%r" % (num, exc))
    if changed and not dry:
        with open(QUEUE, "w", encoding="utf-8", newline="") as fh:
            fh.writelines(lines)
    if not changed:
        log("本轮无可派项")
    return 0


if __name__ == "__main__":
    sys.exit(main())