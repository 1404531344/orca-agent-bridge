# -*- coding: utf-8 -*-
"""test_echo_sender.py — 机器人用 Orca 自带的发消息工具发来的消息，回答上方写发件人的名字，不写「机器人」。
做法：到发件人那个会话的回答里找发消息的回执（「ID: orca_session_id:…」「消息内容：…」）。

用法：python doubao/tests/test_echo_sender.py   退出码 0 = 全过。不连应用、不连 Orca，数据库是临时建的。
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(HERE)
BRIDGES = [os.path.join(ROOT, "doubao", "doubao_acp.py"), os.path.join(ROOT, "qwenwork", "qw_acp.py"),
           os.path.join(ROOT, "workbuddy", "wb_acp.py")]

RUNNER = r"""
import importlib.util, json, os, sqlite3, sys, time
from tempfile import mkdtemp
path, tmp = sys.argv[1], mkdtemp(prefix="echo_sender_")
os.environ["QW_BRIDGE_LOG"] = os.environ["WB_BRIDGE_LOG"] = os.environ["DOUBAO_BRIDGE_LOG"] = os.path.join(tmp, "bridge.log")
os.environ["DOUBAO_WINDOW_LOCK"] = os.path.join(tmp, "window.lock")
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


db = os.path.join(tmp, "orca.db")
con = sqlite3.connect(db)
con.execute("create table journal_items(session_id text, sequence int, message_role text, payload_json text)")
ME = "8727795e-0697-421f-b3d4-e1f74c1b2b6a"        # 豆包test
BRAIN = "fbc5cf9a-4d14-472e-8e9c-e5a2380d675d"     # 豆包
OTHER = "c5c220cd-530c-444a-b628-2499c7581f03"     # 豆包分身2
now = int(time.time() * 1000)
con.execute("insert into journal_items values (?,?,?,?)", (ME, 1, "user", json.dumps({"observedAt": now})))

def put(session, seq, text, at=None):
    payload = {"sequence": seq, "observedAt": now - 30000 if at is None else at,
               "body": {"kind": "message", "role": "assistant", "blocks": [{"type": "text", "text": text}]}}
    con.execute("insert into journal_items values (?,?,?,?)", (session, seq, "assistant", json.dumps(payload, ensure_ascii=False)))
    con.commit()                                            # 桥是用另一个连接只读打开的，要先落盘

# 12-14 实际的记录：豆包 发完「你好」后它回答里的那几行
put(BRAIN, 2, "（来自：你）\n已发送给 豆包 test，状态已转为 working。\nID: orca_session_id:8727795e-0697-421f-b3d4-e1f74c1b2b6a\n消息内容：你好\n#334 的重装仍在进行中。")
names = {BRAIN: "豆包", OTHER: "豆包分身2"}

ok("短消息：在豆包的回答里找到「消息内容：你好」→ 发件人是豆包",
   m._echo_sender("你好", db_file=db, session_id=ME, names=names) == "豆包")
ok("同样是两个字、但不是这一句：不算", m._echo_sender("好的", db_file=db, session_id=ME, names=names) == "")
put(BRAIN, 3, "已发送给 豆包 test。\nID: orca_session_id:8727795e-0697-421f-b3d4-e1f74c1b2b6a\n消息内容：#334 续：先核对三份文件的指纹，再跑一遍真机回归，结果写进报告。\n")
ok("长消息：开头对得上就算",
   m._echo_sender("#334 续：先核对三份文件的指纹，再跑一遍真机回归，结果写进报告。", db_file=db, session_id=ME, names=names) == "豆包")
put(OTHER, 4, "刚跟豆包 test 说过了，它那边没问题。")       # 提到了豆包test 的名字、但没有回执
con.commit()                                              # 另一个连接只读打开，要先落盘
ok("别的会话只是提到对方、没有回执：不算", m._echo_sender("再跑一遍", db_file=db, session_id=ME, names=names) == "")
ok("对照表里没有这个名字：写「机器人 加会话编号前 8 位」",
   m._echo_sender("你好", db_file=db, session_id=ME, names={}) == "机器人 " + BRAIN[:8])
put(BRAIN, 5, "已发送给 豆包 test。\nID: orca_session_id:%s\n消息内容：两个钟点以前发的那一句\n" % ME, at=now - 2 * 3600 * 1000)
ok("回执是两个钟点以前的：不算（只看最近半小时）",
   m._echo_sender("两个钟点以前发的那一句", db_file=db, session_id=ME, names=names) == "")
ok("只有一个字的不查", m._echo_sender("好", db_file=db, session_id=ME, names=names) == "")
ok("没有自己的会话编号：查不了", m._echo_sender("你好", db_file=db, session_id="", names=names) == "")
ok("数据库不存在：不报错", m._echo_sender("你好", db_file=db + ".nope", session_id=ME, names=names) == "")
con.close()
print("ALL PASS" if not bad else "FAILED %d" % len(bad))
sys.exit(0 if not bad else 1)
"""

if __name__ == "__main__":
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    rc = 0
    for bridge in BRIDGES:
        print("==", os.path.basename(os.path.dirname(bridge)), os.path.basename(bridge))
        r = subprocess.run([sys.executable, "-c", RUNNER, bridge], env=env)
        rc |= r.returncode
    sys.exit(rc)
