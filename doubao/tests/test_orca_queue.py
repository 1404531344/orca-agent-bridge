# -*- coding: utf-8 -*-
"""test_orca_queue.py — Orca 自己扣着的排队消息并进这一轮；取消的不并；之后再送来只补回执。

不连豆包，不连 Orca：用一张临时的排队表代替 Orca 的排队表。
用法：python tests/test_orca_queue.py      退出码 0 = 全过
"""
import json
import os
import sqlite3
import sys
import time
from tempfile import gettempdir, mkdtemp

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

_TMP = os.path.join(gettempdir(), "doubao_bridge_orca_queue_test")
os.makedirs(_TMP, exist_ok=True)
os.environ["DOUBAO_BRIDGE_LOG"] = os.path.join(_TMP, "bridge.log")
os.environ["DOUBAO_WINDOW_LOCK"] = os.path.join(_TMP, "window.lock")
os.environ["ORCA_AGENT_SESSION_ID"] = "orca_session_id:11112222-3333-4444-5555-666677778888"
DB = os.path.join(_TMP, "queue.db")
os.environ["ORCA_QUEUE_DB"] = DB

import doubao_acp as acp  # noqa: E402

acp._run_dbmodel = lambda *a, **k: {"ok": False}      # 这个测试不碰豆包

WITHDREW = []                                         # 桥让 Orca 从「已排队」里去掉的消息编号
# 2026-12-23 去重后，排队相关的函数住在共用模块 bridge/orca_mail.py 里：补丁要打在它身上；
# 驱动里若有直接按名字调用的地方，也一起换成同一个假的。
OM = acp._orca_mail


def _fake_runtime_call(method, params):              # 测试不连 Orca：只记下桥想删哪几条
    WITHDREW.append((method, params["messageId"], params["envelope"]["sessionId"]))
    return {"value": {"deleted": True}}


OM._orca_runtime_call = acp._orca_runtime_call = _fake_runtime_call

AGENT = "11112222-3333-4444-5555-666677778888"
T1 = "（来自：豆包）第一条：只回复甲"
T2 = "（来自：豆包）第二条：只回复乙"
T3 = "（来自：豆包）第三条：只回复丙"
TC = "（来自：豆包）被主人取消的那条：只回复丁"


def card(state, pos, text, hold=None, session=AGENT):
    body = {"kind": "message", "role": "user",
            "blocks": [{"type": "text", "text": text}, {"type": "image", "mimeType": "image/png"}]}
    return (session, "epoch-1", "msg-%s" % pos, 2, state, float(pos), hold,
            json.dumps({"body": body, "holdReason": hold, "deliveryMode": "queue"}))


def build_db(rows):
    if os.path.exists(DB):
        os.remove(DB)
    con = sqlite3.connect(DB)
    con.execute("create table journal_queue_cards (session_id text, epoch text, message_id text, revision int, "
                "state text, position real, hold text, payload_json text)")
    con.executemany("insert into journal_queue_cards values (?,?,?,?,?,?,?,?)", rows)
    con.commit()
    con.close()


def clear_marks():
    d = acp._orca_merged_dir()                           # 每个测试从干净的「已并过」记录开始
    os.makedirs(d, exist_ok=True)
    for f in os.listdir(d):
        os.remove(os.path.join(d, f))


def test_waiting():
    """只读出「还排着」的：已送出 / 已撤回 / 被退回的、别的机器人的、压着没发的都不算。"""
    build_db([
        card("waiting", 41, T3), card("dispatched", 39, T1), card("withdrawn", 40, TC),
        card("waiting", 40.5, T2), card("returned", 38, "退回的那条"),
        card("queued", 42, "压着没发的", hold="Answer the pending request first."),
        card("waiting", 43, "别的机器人的", session="9999aaaa-bbbb-cccc-dddd-eeeeffff0000"),
        card("queued", 44, T2),                                   # 内容重复的只算一条
    ])
    got = acp._orca_queue_waiting(AGENT, T1)
    texts = [t for _p, t in got]
    checks = [
        ("按排队先后读出三条里的两条", texts == [T2, T3], repr(texts)),
        ("主人取消的那条没有读出来", all("取消" not in t for t in texts), repr(texts)),
        ("本轮自己的这一条没有被重复并进来", all("第一条" not in t for t in texts), repr(texts)),
        ("内容重复的只算一条", texts.count(T2) == 1, repr(texts)),
        ("排队表不存在时当作没有", _missing_db_returns_empty(), "读不出"),
    ]
    return report(checks)


def _missing_db_returns_empty():
    old = OM._ORCA_QUEUE_DB
    missing = os.path.join(_TMP, "不存在的表.db")
    OM._ORCA_QUEUE_DB = acp._ORCA_QUEUE_DB = missing
    try:
        return acp._orca_queue_waiting(AGENT, T1) == []
    finally:
        OM._ORCA_QUEUE_DB = acp._ORCA_QUEUE_DB = old


def test_round():
    """第一轮把还排着的两条并进来一起处理；之后 Orca 把这两条送来时只补回执，不再各跑一轮。"""
    clear_marks()
    build_db([card("dispatched", 39, T1), card("waiting", 40, T2), card("waiting", 41, T3),
              card("withdrawn", 42, TC)])
    srv = acp.AcpServer()
    sent = []
    srv.send = sent.append
    ran = []
    acked = []

    def fake_turn(rid, sid, sess, q, first):
        ran.append(q)
        srv.reply(rid, {"stopReason": "end_turn"})

    srv._run_prompt_turn = fake_turn
    srv.handle({"jsonrpc": "2.0", "id": 1, "method": "session/new", "params": {
        "cwd": mkdtemp(prefix="bridge_t_"), "_meta": {"doubao": {"systemPrompt": "You are bridge-test-bot."}}}})
    sid = [o for o in sent if o.get("id") == 1][-1]["result"]["sessionId"]
    say = lambda i, t: srv.handle({"jsonrpc": "2.0", "id": i, "method": "session/prompt", "params": {  # noqa: E731
        "sessionId": sid, "prompt": [{"type": "text", "text": t}]}})
    say(2, T1)                                    # Orca 干完上一轮后放出来的第一条
    _wait(lambda: len(ran) >= 1)
    say(3, T2)                                    # 之后 Orca 把排在后面的第 2 条送来
    _wait(lambda: any(o.get("id") == 3 and "result" in o for o in sent))
    # 第二轮开始时第 3 条 Orca 还没送、也还没标成「已送出」：前面已经并过一次，不能再并第二次
    build_db([card("dispatched", 39, T1), card("dispatched", 40, T2), card("waiting", 41, T3),
              card("dispatched", 45, "（来自：豆包）全新的第四条：只回复戊")])
    say(5, "（来自：豆包）全新的第四条：只回复戊")
    _wait(lambda: len(ran) >= 2)
    say(4, T3)                                    # 这时 Orca 才把第 3 条送来
    _wait(lambda: any(o.get("id") == 4 and "result" in o for o in sent))
    time.sleep(0.3)
    stops = {o.get("id"): (o.get("result") or {}).get("stopReason") for o in sent if "result" in o}
    _wait(lambda: len(WITHDREW) >= 2)
    gone = {m for _method, m, _s in WITHDREW}
    checks = [
        ("并进来的两条，当场让 Orca 从「已排队」里去掉", {"msg-40", "msg-41"} <= gone, repr(sorted(gone))),
        ("主人取消的那条、这一轮自己的那条没有去删", not (gone & {"msg-39", "msg-42"}), repr(sorted(gone))),
        ("只用了「删除排队消息」这一个动作，会话编号是这个机器人的",
         all(m == "agentSession.queuedMessageDelete" and s == AGENT for m, _i, s in WITHDREW), repr(WITHDREW)),
        ("第一轮里把还排着的两条都并进来了", len(ran) >= 1 and "第二条" in ran[0] and "第三条" in ran[0],
         repr(ran[0][-120:] if ran else None)),
        ("主人取消的那条没有被并进来", bool(ran) and "取消" not in ran[0], ""),
        ("并进来的两条之后再送来，没有各跑一轮", len(ran) == 2, "实际跑了 %d 轮" % len(ran)),
        ("第二轮只处理全新的那一条（并过的不并第二次）", len(ran) == 2 and "第四条" in ran[1] and "第二条" not in ran[1]
         and "第三条" not in ran[1],
         repr(ran[1][-120:] if len(ran) > 1 else None)),
        ("四条都收到了办完的回执", all(stops.get(i) == "end_turn" for i in (2, 3, 4, 5)), repr(stops)),
    ]
    return report(checks)


def test_break_watch():
    """干活期间有一条【打断】被扣在 Orca 的排队表里：桥自己发现，停掉正在跑的这一轮，马上单独处理它。"""
    clear_marks()
    long, brk = "（来自：豆包）长任务：慢慢做", "（来自：豆包）【打断】先停手，只回一句话：现在卡在哪"
    build_db([card("dispatched", 50, long)])
    srv = acp.AcpServer()
    sent = []
    srv.send = sent.append
    ran = []

    def fake_turn(rid, sid, sess, q, first):
        ran.append(q)
        if len(ran) == 1:
            _wait(sess["cancelled"].is_set, limit=12)      # 第一轮：一直干到被打断
            srv.reply(rid, {"stopReason": "cancelled"})
        else:
            srv.reply(rid, {"stopReason": "end_turn"})

    srv._run_prompt_turn = fake_turn
    srv.handle({"jsonrpc": "2.0", "id": 1, "method": "session/new", "params": {
        "cwd": mkdtemp(prefix="bridge_t_"), "_meta": {"doubao": {"systemPrompt": "You are bridge-test-bot."}}}})
    sid = [o for o in sent if o.get("id") == 1][-1]["result"]["sessionId"]
    say = lambda i, t: srv.handle({"jsonrpc": "2.0", "id": i, "method": "session/prompt", "params": {  # noqa: E731
        "sessionId": sid, "prompt": [{"type": "text", "text": t}]}})
    say(2, long)
    _wait(lambda: len(ran) >= 1)
    build_db([card("dispatched", 50, long), card("waiting", 51, brk)])      # 这期间【打断】被 Orca 扣住
    _wait(lambda: len(ran) >= 2, limit=12)
    build_db([card("dispatched", 50, long), card("dispatched", 51, brk)])
    say(3, brk)                                             # 之后 Orca 才把它送来
    _wait(lambda: any(o.get("id") == 3 and "result" in o for o in sent))
    time.sleep(0.3)
    stops = {o.get("id"): (o.get("result") or {}).get("stopReason") for o in sent if "result" in o}
    _wait(lambda: any(m == "msg-51" for _method, m, _s in WITHDREW))
    checks = [
        ("这条【打断】也让 Orca 从「已排队」里去掉", any(m == "msg-51" for _method, m, _s in WITHDREW), repr(WITHDREW)),
        ("正在跑的那一轮被打断（没有等它干完）", stops.get(2) == "cancelled", repr(stops)),
        ("打断的内容马上单独跑了一轮", len(ran) == 2 and "先停手" in ran[1] and "已经被停下" in ran[1],
         "实际 %d 轮 %r" % (len(ran), ran[1][:60] if len(ran) > 1 else None)),
        ("之后 Orca 把它送来时没有再跑一遍", len(ran) == 2, "实际 %d 轮" % len(ran)),
        ("三条都收到了回执", all(stops.get(i) for i in (2, 3)), repr(stops)),
        ("没有发出没有编号的回执", all(o.get("id") is not None for o in sent if "result" in o or "error" in o), ""),
    ]
    return report(checks)


def _wait(cond, limit=8):
    t0 = time.time()
    while not cond() and time.time() - t0 < limit:
        time.sleep(0.05)


def report(checks):
    bad = 0
    for name, ok, detail in checks:
        print(("  PASS  " if ok else "  FAIL  ") + name + ("" if ok else "  " + detail))
        bad += 0 if ok else 1
    return bad


if __name__ == "__main__":
    print("只读排队表：")
    bad = test_waiting()
    print("并进一轮：")
    bad += test_round()
    print("干活时来了打断：")
    bad += test_break_watch()
    print("ALL PASS" if not bad else "有 %d 项没过" % bad)
    sys.exit(1 if bad else 0)
