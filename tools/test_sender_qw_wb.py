# -*- coding: utf-8 -*-
"""test_sender_qw_wb.py — 千问桥、WorkBuddy 桥「回答最前面显示这条消息是谁发来的」（不连应用，不连 Orca）。

用法：python test_sender_qw_wb.py            退出码 0 = 全过
两个桥文件在单独的进程里导入；导入后把「发给应用」和「窗口锁」换成假的，只走桥自己的排队和回话路径。
"""
import os
import subprocess
import sys

SELF_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SELF_DIR)
BRIDGES = [os.path.join(ROOT, "qwenwork", "qw_acp.py"), os.path.join(ROOT, "workbuddy", "wb_acp.py")]

RUNNER = r'''
import importlib.util, json, os, sys, threading, time
from tempfile import mkdtemp
path = sys.argv[1]
tmp = mkdtemp(prefix="bridge_sender_")
os.environ["QW_BRIDGE_LOG"] = os.path.join(tmp, "bridge.log")
os.environ["WB_BRIDGE_LOG"] = os.path.join(tmp, "bridge.log")
os.chdir(tmp)
spec = importlib.util.spec_from_file_location("acp_under_test", path)
m = importlib.util.module_from_spec(spec)
sys.modules["acp_under_test"] = m
spec.loader.exec_module(m)
m._dump_prompt = lambda params: None
m.WindowLock = lambda *a, **k: type("L", (), {"acquire": lambda self, **kw: True, "release": lambda self: None})()
bad = []

def ok(name, cond, detail=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + ("" if cond else "  " + str(detail)[:300]), flush=True)
    if not cond:
        bad.append(name)

names = {"d0f76820-f0c5-4c60-b10e-2e8c6803650c": "豆包分身"}
m.SENDER_MAP_FILE = os.path.join(tmp, "senders.json")
with open(m.SENDER_MAP_FILE, "w", encoding="utf-8") as fh:
    json.dump(names, fh)
ok("读得到对照文件", m._load_sender_map() == names, m._load_sender_map())

def check(name, raw, want):
    got = m._sender_name(raw, m._load_sender_map())
    ok(name, got == want, "期望 %r 得到 %r" % (want, got))

mail = "──── From: %s (orca_session_id:x) (status) ────\nSubject: 测试\n正文"
check("机器人邮件：会话编号换成名字", mail % "ORCA_SESSION_ID:D0F76820-F0C5-4C60-B10E-2E8C6803650C", "豆包分身")
check("机器人邮件：对照表里没有的编号", mail % "ORCA_SESSION_ID:11111111-2222-3333-4444-555555555555", "机器人 11111111")
check("邮件：发件人直接写着名字", mail % "测试员", "测试员")
check("主人直接打字的消息", "把 #12 做完", "你")
check("空消息不显示", "", "")
room = ('You are responding in the shared group "机器人系分队" as "我".\n<quoted_room_history>%s</quoted_room_history>\n\n'
        "Original human instruction (room message abc):\n%s\nOwner: ...")
hist = json.dumps([{"author": {"kind": "bot", "name": "豆包"}, "text": "之前的汇报"},
                   {"author": {"kind": "owner"}, "text": "@我 现在做哪了？"}], ensure_ascii=False)
check("群消息：主人发的", room % (hist, "@我 现在做哪了？"), "你")
hist = json.dumps([{"author": {"kind": "bot", "name": "千问"}, "text": "@我 收一下"}], ensure_ascii=False)
check("群消息：机器人发的", room % (hist, "@我 收一下"), "千问")
check("群消息：历史里找不到这一句", room % ("[]", "@我 收一下"), "群消息")

# 整条路径：消息进来 → 回答的第一段就是「来自谁」
srv = m.LocalAcp()
sent = []
srv.notify = lambda method, params: sent.append(params)
srv.reply = lambda rid, result=None, error=None: None
srv.sync_model = lambda sid: None
ran, hold = [], threading.Event()
def fake_ask(q, first, emit, cancelled, rid, sess=None):
    ran.append(q)
    hold.wait(5)
    emit("回答")
    emit("\n\n（工作 %d 秒）" % 3)
srv._ask = fake_ask
sid = "s1"
srv.sessions[sid] = {"first": False, "cancelled": threading.Event(), "system_prompt": "", "_key": "k"}

def texts():
    return [u["update"]["content"]["text"] for u in sent
            if (u.get("update") or {}).get("sessionUpdate") == "agent_message_chunk"]

def run(n, text):
    srv.start_prompt(n, {"sessionId": sid, "prompt": [{"type": "text", "text": text}]})

run(1, mail % "ORCA_SESSION_ID:D0F76820-F0C5-4C60-B10E-2E8C6803650C")
t0 = time.time()
while not ran and time.time() - t0 < 8:
    time.sleep(0.05)
time.sleep(0.2)
ok("机器人来信：回答的第一段写明来自谁", bool(ran) and len(texts()) >= 1 and texts()[0].startswith("（来自：豆包分身｜"), texts()[:3])

# 第二条是主人直接打字的：排队等上一轮，轮到它时写明「来自：你」
run(2, "把 #12 做完")
time.sleep(0.4)
hold.set()
t0 = time.time()
while len(ran) < 2 and time.time() - t0 < 8:
    time.sleep(0.05)
hold.set()
time.sleep(0.3)
ok("主人来信：写明「来自：你」", len(ran) == 2 and any(t.startswith("（来自：你）") for t in texts()), texts())
ok("两条都处理完了，没有剩下的发件人记录", not srv._senders, srv._senders)

# 机器人用普通对话方式发来的（没有邮件头）：正文第一行写「（来自：某某）」，或者工具留的记录
def wait_ran(n):
    t0 = time.time()
    while len(ran) < n and time.time() - t0 < 8:
        time.sleep(0.05)
    time.sleep(0.2)

run(3, "（来自：豆包）\n#170 给你，只读诊断，先不碰设备。")
wait_ran(3)
ok("机器人直发（第一行写了来自谁）：写明来自那个机器人", any(t.startswith("（来自：豆包｜") for t in texts()), texts())
m.SENT_LOG_FILE = os.path.join(tmp, "sent-by-bot.jsonl")
with open(m.SENT_LOG_FILE, "w", encoding="utf-8") as fh:
    fh.write(json.dumps({"t": time.time(), "to": "", "from": "豆包分身",
                         "text": "#171 给你，这条是发消息的工具直接发进对话的"}, ensure_ascii=False) + "\n")
run(4, "#171 给你，这条是发消息的工具直接发进对话的")
wait_ran(4)
ok("机器人直发（工具留了记录）：写明来自那个机器人", any(t.startswith("（来自：豆包分身｜") for t in texts()), texts())
ok("记录里没有的句子不乱认", m._recorded_sender("#999 这一句不在记录里") == "")
print("FAILED(%d)" % len(bad) if bad else "ALL PASS")
sys.exit(1 if bad else 0)
'''


def main():
    fails = 0
    for path in BRIDGES:
        print(os.path.basename(os.path.dirname(path)) + "\\" + os.path.basename(path), flush=True)
        try:
            r = subprocess.run([sys.executable, "-c", RUNNER, path], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=120)
        except subprocess.TimeoutExpired:
            print("  FAIL  导入或测试超时（120 秒）")
            fails += 1
            continue
        print(r.stdout.rstrip())
        if r.returncode != 0:
            fails += 1
            if r.stderr.strip():
                print(r.stderr.rstrip()[-800:])
    print()
    print("FAILED(%d 个文件)" % fails if fails else "ALL PASS")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
