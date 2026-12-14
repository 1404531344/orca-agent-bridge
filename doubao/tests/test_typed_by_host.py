# -*- coding: utf-8 -*-
"""test_typed_by_host.py — 机器人用普通对话发来的消息（没写「（来自：某某）」）不再被当成主人打字的。
做法：到 Orca 自己的记录里查这一句有没有「主人在窗口里打字」的标记（typedBy: host）。

用法：python doubao/tests/test_typed_by_host.py      退出码 0 = 全过。不连应用、不连 Orca，数据库是临时建的。
"""
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
from tempfile import mkdtemp

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(HERE)
BRIDGES = [os.path.join(ROOT, "doubao", "doubao_acp.py"), os.path.join(ROOT, "qwenwork", "qw_acp.py"),
           os.path.join(ROOT, "workbuddy", "wb_acp.py")]

RUNNER = r'''
import importlib.util, json, os, sqlite3, sys, time
from tempfile import mkdtemp
path, tmp = sys.argv[1], mkdtemp(prefix="typed_by_host_")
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
ME = "d0f76820-f0c5-4c60-b10e-2e8c6803650c"


def put(seq, text, typed=None):
    # 和 Orca 真实记录一样的形状：{"itemId": …, "body": {"role": "user", "blocks": […], "typedBy": …（只有主人打字的才有）}}
    body = {"kind": "message", "role": "user", "blocks": [{"type": "text", "text": text}]}
    if typed:
        body["typedBy"] = typed
    payload = {"itemId": "orca:%d" % seq, "sequence": seq, "body": body}
    con.execute("insert into journal_items values (?,?,?,?)",
                (ME, seq, "user", json.dumps(payload, ensure_ascii=False)))


# 12-14 13:27:59 实际收到的那条：机器人 A79AF0EB 用普通对话发来的，没写「（来自：…）」
BOT = "#333 续（单号不变，只做两件事：先修黑屏，再验收）。\n\n现状核对（我刚查的，以此为准）：设备 m.lua = b2320c80。\n"
put(6273, BOT)                                                   # 没有 typedBy
put(6275, "现在任务到哪？", typed={"by": "host"})                  # 主人打字的
put(6277, "继续", typed={"by": "host"})
put(6279, "继续追崩溃点，结果写到报告里")                          # 机器人发的短消息，没有标记
con.commit()
con.close()

ok("机器人发的（没有 typedBy 标记）：不是主人打字的",
   m._typed_by_host(BOT, db_file=db, session_id="orca_session_id:" + ME, wait=0) is False)
ok("主人打字的（带 typedBy: host）",
   m._typed_by_host("现在任务到哪？", db_file=db, session_id=ME, wait=0) is True)
ok("正文前面被 Orca 加了别的话时，按结尾也认得出",
   m._typed_by_host("[Orca: 提醒] " + BOT, db_file=db, session_id=ME, wait=0) is False)
ok("记录里还没有这一句：查不到（表示不确定）",
   m._typed_by_host("这一句记录里没有写 #997", db_file=db, session_id=ME, wait=0) == "")
ok("别的会话的记录不算", m._typed_by_host(BOT, db_file=db, session_id="11111111-2222-3333-4444-555555555555", wait=0) == "")
ok("只有一个字的不查", m._typed_by_host("。", db_file=db, session_id=ME, wait=0) == "")
ok("很短的主人消息（两个字）也认得出，要整句一样才算", m._typed_by_host("继续", db_file=db, session_id=ME, wait=0) is True)
ok("数据库文件不存在：查不到", m._typed_by_host(BOT, db_file=os.path.join(tmp, "nope.db"), session_id=ME, wait=0) == "")
ok("不知道自己是哪个会话时：查不到", m._typed_by_host(BOT, db_file=db, session_id="", wait=0) == "")
ok("文件不是数据库：不报错，查不到", m._typed_by_host(BOT, db_file=os.path.join(tmp, "x.txt"), session_id=ME, wait=0) == "")
print("ALL PASS" if not bad else "有 %d 项没过" % len(bad), flush=True)
sys.exit(1 if bad else 0)
'''

fails = 0
for b in BRIDGES:
    print(os.path.basename(os.path.dirname(b)))
    r = subprocess.run([sys.executable, "-c", RUNNER, b], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    lines = [ln for ln in (r.stdout or "").splitlines() if ln.strip().startswith(("PASS", "FAIL", "ALL", "有"))]
    for ln in lines:
        print(ln)
    if r.returncode != 0 or any("FAIL" in ln for ln in lines):
        fails += 1
        print((r.stderr or "")[-600:])
print("ALL PASS" if not fails else "有 %d 份桥没过" % fails)
sys.exit(1 if fails else 0)
