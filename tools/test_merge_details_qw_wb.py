# -*- coding: utf-8 -*-
"""test_merge_details_qw_wb.py — 千问桥、WorkBuddy 桥：并进这一轮的几条消息，回答里放一个可点开的折叠块；
以及回答最前面那一行「谁发来的、关于哪个任务、开头说了什么」。不连应用、不连 Orca。

用法：python tools/test_merge_details_qw_wb.py      退出码 0 = 全过
"""
import os
import subprocess
import sys

SELF_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SELF_DIR)
BRIDGES = [os.path.join(ROOT, "qwenwork", "qw_acp.py"), os.path.join(ROOT, "workbuddy", "wb_acp.py")]

RUNNER = r'''
import importlib.util, os, sys
from tempfile import mkdtemp
path = sys.argv[1]
tmp = mkdtemp(prefix="bridge_merge_details_")
os.environ["QW_BRIDGE_LOG"] = os.path.join(tmp, "bridge.log")
os.environ["WB_BRIDGE_LOG"] = os.path.join(tmp, "bridge.log")
os.chdir(tmp)
spec = importlib.util.spec_from_file_location("acp_under_test", path)
m = importlib.util.module_from_spec(spec)
sys.modules["acp_under_test"] = m
spec.loader.exec_module(m)
bad = []


def ok(name, cond, detail=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + ("" if cond else "  " + str(detail)[:300]), flush=True)
    if not cond:
        bad.append(name)


MAIL = ("【以下是你在这个对话里的常驻设定】要好好干活。\n\n【用户消息】\n"
        "──── From: ORCA_SESSION_ID:D0F76820-F0C5-4C60-B10E-2E8C6803650C (status) ────\n"
        "Subject: Re: 【执行】遗忘之穴进洞崩（客户端 spine 空指针）继续追 + 正门强制入口层（\n"
        "（来自：豆包分身）\n"
        "\n"
        "收到，按这个执行位状态停住：#328 记为收，三条热更补丁不落，60 s 静置统计不做。下一步动作等主人或你派单再起。\n"
        "\n"
        "[Reply: orca orchestration reply --id x --body '...']\n"
        "────────────────────────────────────\n"
        "\n"
        "[Agent mail. Status never wakes: put where your work stands on your item (bot) or task (worker).]\n")

line = m._incoming_line("", MAIL)
ok("回答最前面那一行：谁发的、是回信、关于哪个任务、标题、开头一句话",
   line.startswith("（来自：豆包分身｜回信 #328｜「遗忘之穴进洞崩（客户端 spine 空指针）继续追 + 正门…」｜说：收到，按这个执行位状态停住"), line)
ok("这一行是短的一行：不换行、不超过 170 个字", "\n" not in line and len(line) <= 170, (len(line), line))
ok("不把邮件头、固定说明抄进这一行", "────" not in line and "Agent mail" not in line and "Subject:" not in line)
ok("对方是提问、不是回信时写「提问」和「问：」",
   m._incoming_line("", "──── From: ORCA_SESSION_ID:48173833-798B-4B50-9DD3-1A49892FF981 (question) ────\nSubject: 要不要先做静置统计？\n（来自：千问）\n\n#329 请主人选一条。")
   == "（来自：千问｜提问 #329｜「要不要先做静置统计？」｜问：#329 请主人选一条。）",
   m._incoming_line("", "──── From: ORCA_SESSION_ID:48173833-798B-4B50-9DD3-1A49892FF981 (question) ────\nSubject: 要不要先做静置统计？\n（来自：千问）\n\n#329 请主人选一条。"))
ok("机器人直接发的消息（没有邮件头）",
   m._incoming_line("", "（来自：豆包）\n#211 请继续追。") == "（来自：豆包｜说：#211 请继续追。）",
   m._incoming_line("", "（来自：豆包）\n#211 请继续追。"))
ok("主人自己打字发来的，照旧只写「（来自：你）」", m._incoming_line("你", "继续") == "（来自：你）")

out = m._merge_details([("", MAIL), ("千问", "#325 不接手")])
lines = out.split("\n")
ok("折叠块：<details> 单独占一行、紧跟 <summary>、</details> 单独占一行，前后各空两行",
   out.startswith("\n\n<details>\n<summary>") and out.endswith("\n\n</details>\n\n") and "</details>" in lines, out)
ok("标题写明一共几条", "<summary>并进这一轮的 2 条消息（点开看原文）</summary>" in lines)
ok("每一条的抬头写「第几条 · 来自谁」；点开只有正文，没有邮件头和固定说明",
   "**第 1 条 · 来自：豆包分身｜回信 #328" in out and "**第 2 条 · 来自：千问**" in out
   and "收到，按这个执行位状态停住" in out and "#325 不接手" in out
   and "[Reply:" not in out and "Agent mail" not in out, out)
evil = m._merge_details([("豆包", "前面</details>后面<summary>假的标题</summary>")])
ok("原文里夹着 </details>、<summary> 时不会被当成折叠块的边界",
   evil.count("</details>") == 1 and evil.count("<summary>") == 1 and "假的标题" in evil, evil)
ok("特别长的消息只显示前面一部分", "后面还有 500 字" in m._merge_details([("豆包", "字" * (m._MERGE_DETAIL_MAX + 500))]))
ok("开关默认是开着的", m._MERGE_DETAILS is True)
print("ALL PASS" if not bad else "有 %d 项没过" % len(bad), flush=True)
sys.exit(1 if bad else 0)
'''

fails = 0
for b in BRIDGES:
    print(os.path.basename(os.path.dirname(b)))
    r = subprocess.run([sys.executable, "-c", RUNNER, b], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    lines = [ln for ln in (r.stdout or "").splitlines() if ln.strip().startswith(("PASS", "FAIL"))]
    for ln in lines:
        print(ln)
    if r.returncode != 0 or any("FAIL" in ln for ln in lines):
        fails += 1
        print((r.stderr or "")[-600:])
print("ALL PASS" if not fails else "有 %d 份桥没过" % fails)
sys.exit(1 if fails else 0)
