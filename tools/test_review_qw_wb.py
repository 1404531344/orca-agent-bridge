# -*- coding: utf-8 -*-
"""test_review_qw_wb.py — 千问桥、WorkBuddy 桥：收到的消息只有（或混着）豆包内容审核提示时怎么认、怎么通知对方。
不连应用、不连 Orca：发通知那一步换成假的，只看准备发什么。

用法：python test_review_qw_wb.py      退出码 0 = 全过
"""
import os
import subprocess
import sys

SELF_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SELF_DIR)
BRIDGES = [os.path.join(ROOT, "qwenwork", "qw_acp.py"), os.path.join(ROOT, "workbuddy", "wb_acp.py")]

RUNNER = r'''
import importlib.util, json, os, subprocess, sys
from tempfile import mkdtemp
path = sys.argv[1]
tmp = mkdtemp(prefix="bridge_review_")
os.environ["QW_BRIDGE_LOG"] = os.path.join(tmp, "bridge.log")
os.environ["WB_BRIDGE_LOG"] = os.path.join(tmp, "bridge.log")
os.environ["ORCA_AGENT_SESSION_ID"] = "orca_session_id:aaaa-1"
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


m.SENDER_MAP_FILE = os.path.join(tmp, "senders.json")
with open(m.SENDER_MAP_FILE, "w", encoding="utf-8") as fh:
    json.dump({"aaaa-1": "千问", "bbbb-2": "豆包分身"}, fh)

said = "该内容涉嫌违反豆包使用规范，若有误判，请长按本条消息后点击“反馈与举报”进行反馈。"
for name, q, want in (("整条只有审核提示", "（来自：豆包分身）\n" + said, "only"),
                     ("常驻设定在前面、用户消息只有审核提示",
                      "【以下是你在这个对话里的常驻设定】要好好干活。\n\n【用户消息】\n" + said, "only"),
                     ("审核提示后面还有正文", "（来自：豆包分身）\n" + said + "#211 已交付。", "part"),
                     ("正常消息", "#211 已交付。", ""),
                     ("桥自己发的通知不算", "（来自：你）\n你发来的这一条我没有收到正文。（这是自动通知，不是任务：你的内容被内容审核把它拦下了。）\n" + said, "")):
    got = m._review_kind(q)
    ok(name, got == want, "期望 %r 得到 %r" % (want, got))

sent = []


def fake_run(argv, **kw):
    sent.append(list(argv))
    return subprocess.CompletedProcess(argv, 0, "{}", "")


m.subprocess.run = fake_run
ok("整条只有提示：通知发消息的一方，写明来自谁、没收到正文",
   m._notify_review("豆包分身", "only", said) is True and len(sent) == 1
   and sent[0][1:3] == ["agent", "send"] and sent[0][3] == "orca_session_id:bbbb-2"
   and sent[0][4].startswith("（来自：千问）") and "没有收到正文" in sent[0][4], sent)
sent.clear()
ok("混着提示：通知里写明只收到一部分",
   m._notify_review("豆包分身", "part", said + "#211 已交付。") is True and "只收到了一部分" in sent[0][4]
   and "#211 已交付。" in sent[0][4], sent)
sent.clear()
ok("对照表里找不到对方：不发通知，只记日志",
   m._notify_review("没有这个名字", "only", said) is False and not sent, sent)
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
print("ALL PASS" if not fails else "有 %d 个桥没过" % fails)
sys.exit(1 if fails else 0)
