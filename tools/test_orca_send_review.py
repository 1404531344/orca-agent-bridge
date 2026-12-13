# -*- coding: utf-8 -*-
"""test_orca_send_review.py — orca_send.py：正文里有豆包内容审核提示时不发，改为告诉对方（不真的发消息）。"""
import importlib.util
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("orca_send_t", os.path.join(HERE, "orca_send.py"))
mod = importlib.util.module_from_spec(spec)
sys.modules["orca_send_t"] = mod
spec.loader.exec_module(mod)

said = "该内容涉嫌违反豆包使用规范，若有误判，请长按本条消息后点击“反馈与举报”进行反馈。"
fails = 0


def ok(name, cond):
    global fails
    fails += 0 if cond else 1
    print("  %s  %s" % ("PASS" if cond else "FAIL", name))


ok("整句审核提示认得出", mod._review_hit(said))
ok("被截开的碎片认得出", mod._review_hit("豆包使用规范，若有误判，请长按本条消息后点击“反馈与举报”进行反馈。"))
ok("正常正文不误认", not mod._review_hit("#211 已交付，报告在 reports\\x.md。"))

calls = []


def fake_run(argv, **kw):
    calls.append(list(argv))
    return subprocess.CompletedProcess(argv, 0, "{}", "")


real_run, real_argv = subprocess.run, sys.argv
try:
    mod.subprocess.run = fake_run
    mod.find_bridge = lambda kind: (0, 1, {"ORCA_AGENT_SESSION_ID": "orca_session_id:cccc-1"})
    sys.argv = ["orca_send.py", "--to", "orca_session_id:dddd-2", "--subject", "#211 关单",
                "--body", "（来自：豆包）\n" + said]
    rc = mod.main()
    ok("带审核提示的正文：不按原样发，退出码 3", rc == 3)
    ok("只发了一条，是给对方的说明，不是原正文", len(calls) == 1 and calls[0][1:3] == ["agent", "send"]
       and "--now" in calls[0] and "没有发出去" in calls[0][4] and "#211 关单" in calls[0][4]
       and calls[0][3] == "orca_session_id:dddd-2")
    ok("说明的第一行写明来自谁", calls[0][4].startswith("（来自："))

    calls.clear()
    sys.argv = ["orca_send.py", "--to", "bot:没有这个名字", "--body", said]
    rc = mod.main()
    ok("找不到对方的对话：同样不发，只报没发出",
       rc == 3 and not any(c[1:3] == ["agent", "send"] for c in calls))

    calls.clear()
    sys.argv = ["orca_send.py", "--to", "orca_session_id:dddd-2", "--body", "正文正常。"]
    mod.find_bridge = lambda kind: None
    rc = mod.main()
    ok("正文正常：不拦（后面找不到桥是另一回事，这里退出码 2）", rc == 2 and not calls)
finally:
    subprocess.run, sys.argv = real_run, real_argv

print("ALL PASS" if not fails else "有 %d 项没过" % fails)
sys.exit(1 if fails else 0)
