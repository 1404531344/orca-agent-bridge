# -*- coding: utf-8 -*-
"""test_who_sent.py — who_sent.py：判一条 user 消息是主人打字（typedBy: host）还是机器人普通对话发来的。

不连 Orca / 不连真实数据库：在临时目录造一个最小 journal_items 库 + 发送记录 + 对照表再调用脚本。
用法：python tools\\test_who_sent.py      退出码 0 = 全过
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from tempfile import mkdtemp

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "tools", "who_sent.py")
ME = "b4ca0d0c-ea76-4432-a709-0b968ff8d0df"
BAD = []


def ok(name, cond, detail=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + ("" if cond else "  " + str(detail)[:200]))
    if not cond:
        BAD.append(name)


def payload(text, typed=False):
    body = {"blocks": [{"type": "text", "text": text}], "kind": "user", "role": "user"}
    if typed:
        body["typedBy"] = {"by": "host"}
    return json.dumps({"body": body, "observedAt": int(time.time() * 1000)}, ensure_ascii=False)


def main():
    tmp = mkdtemp(prefix="who_sent_")
    db = os.path.join(tmp, "orca.db")
    con = sqlite3.connect(db)
    con.execute("create table journal_items (session_id text, sequence integer, message_role text, payload_json text)")
    now = int(time.time() * 1000)
    # 主人打字
    con.execute("insert into journal_items values (?,?,?,?)", (ME, 1, "user", payload("修复它", True)))
    # 机器人普通对话，带首行署名
    con.execute("insert into journal_items values (?,?,?,?)",
                (ME, 2, "user", payload("（来自：豆包分身）\n在吗")))
    # 机器人普通对话，没署名；靠 sent-by-bot 记录认
    con.execute("insert into journal_items values (?,?,?,?)",
                (ME, 3, "user", payload("这是一条超过八个字的测试消息")))
    # 机器人普通对话，没署名没记录；靠对方会话回答里的回执认（echo）
    p_echo = json.dumps({"body": {"blocks": [{"type": "text",
             "text": "已给 deepseek4.1（b4ca0d0c）回复 “你好”，接口回执 ok。"}]}, "observedAt": now},
             ensure_ascii=False)
    con.execute("insert into journal_items values (?,?,?,?)", (ME, 4, "user", payload("你好")))
    con.execute("insert into journal_items values (?,?,?,?)", ("fbc5cf9a-4d14-472e-8e9c-e5a2380d675d", 9, "assistant", p_echo))
    con.commit()
    con.close()

    sent = os.path.join(tmp, "sent.jsonl")
    with open(sent, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"t": time.time(), "to": ME, "text": "（来自：千问）\n这是一条超过八个字的测试消息",
                             "from": "千问"}, ensure_ascii=False) + "\n")
    smap = os.path.join(tmp, "senders.json")
    with open(smap, "w", encoding="utf-8") as fh:
        json.dump({"fbc5cf9a-4d14-472e-8e9c-e5a2380d675d": "豆包"}, fh, ensure_ascii=False)

    env = dict(os.environ, ORCA_DB_FILE=db, ORCA_SENT_LOG=sent, DOUBAO_SENDER_MAP=smap)

    def run(*args):
        r = subprocess.run([sys.executable, "-X", "utf8", SCRIPT, "--session", ME, "--json"] + list(args),
                           capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=30)
        try:
            return json.loads((r.stdout or "").strip().splitlines()[-1])
        except Exception:
            return {"_raw": r.stdout, "_err": r.stderr, "_rc": r.returncode}

    d = run("--text", "修复它")
    ok("主人打字（typedBy host）→ owner / 你", d.get("by") == "owner" and d.get("name") == "你", d)
    ok("主人的抬头是「（来自：你）」", d.get("header") == "（来自：你）", d)
    d = run("--text", "在吗")
    ok("机器人直接消息带首行「（来自：豆包分身）」→ 认名字", d.get("by") == "bot" and d.get("name") == "豆包分身", d)
    d = run("--text", "这是一条超过八个字的测试消息")
    ok("没署名的机器人消息靠 sent-by-bot 记录认（千问）", d.get("by") == "bot" and d.get("name") == "千问", d)
    d = run("--text", "你好")
    ok("没署名没记录靠对方回答里的回执认（豆包）", d.get("by") == "bot" and d.get("name") == "豆包", d)
    ok("机器人的抬头写「（来自：名字｜说：…）」", str(d.get("header", "")).startswith("（来自：豆包｜说：你好"), d)
    d = run()
    ok("不带 --text：看最新一条（这里是 seq 4 的「你好」）", d.get("name") == "豆包", d)
    print("ALL PASS" if not BAD else "有 %d 项没过" % len(BAD))
    return 1 if BAD else 0


if __name__ == "__main__":
    sys.exit(main())
