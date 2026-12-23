# -*- coding: utf-8 -*-
"""test_urgent.py — 「加急 / 打断」标记的识别和带优先级的排队（不连豆包，不连 Orca）。

用法：python tests/test_urgent.py      退出码 0 = 全过
"""
import os
import sys
import threading
import time
from tempfile import gettempdir, mkdtemp

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

# 测试不碰正式的日志和锁：都指到临时目录去
_TMP = mkdtemp(prefix="doubao_bridge_test_")  # 每次全新目录，不复用旧 senders.json
os.makedirs(_TMP, exist_ok=True)
os.environ["DOUBAO_BRIDGE_LOG"] = os.path.join(_TMP, "bridge.log")
os.environ["DOUBAO_WINDOW_LOCK"] = os.path.join(_TMP, "window.lock")

import doubao_acp as acp  # noqa: E402


# 这个测试不连豆包：把「起一个进程去读 / 切模型」换成假的。
# 12-12 踩过：漏了这一句，测试在答完一轮时真的去点了豆包的模型浮层，还给桥新开了一个窗口。
def _no_dbmodel(*args, **kwargs):
    return {"ok": False}


acp._run_dbmodel = _no_dbmodel


def test_prompt_runs():
    """一条消息进来，桥必须真的开始跑这一轮。

    12-12 踩过：改排队入口时，把「启动这一轮」那一行挤进了别的方法。语法检查、排队顺序
    的测试都照常通过，但真实消息进来以后谁也不动，也不报错。
    这里不连豆包：把「跑一轮」换成假的，只看它有没有被叫到、并进来的消息有没有回执。
    """
    import json
    from tempfile import mkdtemp

    srv = acp.AcpServer()
    sent = []
    srv.send = sent.append                             # 桥发给 Orca 的内容都记在这里
    ran = []
    hold = threading.Event()

    def fake_turn(rid, sid, sess, q, first):
        ran.append(q)
        hold.wait(5)
        srv.reply(rid, {"stopReason": "end_turn"})

    srv._run_prompt_turn = fake_turn
    mail = lambda s, b: "──── From: 测试员 (status) ────\nSubject: %s\n%s" % (s, b)  # noqa: E731
    srv.handle({"jsonrpc": "2.0", "id": 1, "method": "session/new", "params": {
        "cwd": mkdtemp(prefix="bridge_t_"), "_meta": {"doubao": {"systemPrompt": "You are bridge-test-bot."}}}})
    sid = [o for o in sent if o.get("id") == 1][-1]["result"]["sessionId"]
    srv.handle({"jsonrpc": "2.0", "id": 2, "method": "session/prompt", "params": {
        "sessionId": sid, "prompt": [{"type": "text", "text": mail("测试一", "只回复：甲")}]}})
    t0 = time.time()
    while not ran and time.time() - t0 < 8:               # 等第一条真的开始跑
        time.sleep(0.05)
    say = lambda i, s, b: srv.handle({"jsonrpc": "2.0", "id": i, "method": "session/prompt", "params": {  # noqa: E731
        "sessionId": sid, "prompt": [{"type": "text", "text": mail(s, b)}]}})
    say(3, "测试二", "只回复：乙")                         # 第一条还没放行：这两条只能排队
    say(4, "测试三", "只回复：丙")
    t0 = time.time()
    gate = srv.turn_gates.setdefault(sid, acp._TurnGate())
    while len(gate.heap) < 2 and time.time() - t0 < 8:       # 等两条都真的排上队
        time.sleep(0.05)
    hold.set()
    time.sleep(1.0)
    stops = {}
    for o in sent:
        if o.get("id") in (2, 3, 4) and "result" in o:
            stops[o["id"]] = (o["result"] or {}).get("stopReason")

    checks = [
        ("消息进来后开始跑了一轮", len(ran) >= 1, "一轮都没跑"),
        ("排队的两条并成一轮（共跑 2 轮）", len(ran) == 2, "实际跑了 %d 轮" % len(ran)),
        ("第二轮发出的话里两条都有", len(ran) == 2 and "只回复：乙" in ran[1] and "只回复：丙" in ran[1],
         "第二轮发出的话：%r" % (ran[1][-80:] if len(ran) > 1 else None)),
        ("三条都收到了办完的回执", all(stops.get(i) == "end_turn" for i in (2, 3, 4)), repr(stops)),
    ]
    bad = 0
    for name, ok, detail in checks:
        print(("  PASS  " if ok else "  FAIL  ") + name + ("" if ok else "  " + detail))
        bad += 0 if ok else 1
    return bad


def room(me, items):
    """拼一段 Orca 群消息的包装：me 是本机器人的名字，items 是 [(发言人, 正文)]。"""
    import json
    hist = json.dumps([{"author": {"kind": "bot", "name": n}, "text": t} for n, t in items],
                      ensure_ascii=False)
    return ('You are responding in the shared group "机器人系分队" as "%s".\n'
            "<quoted_room_history>%s</quoted_room_history>\n\n"
            "Original human instruction (room message abc):\n继续" % (me, hist))


CASES = [
    ("普通消息", "把 #12 做完", ""),
    ("行首打断", "【打断】先别动 server.py", "break"),
    ("方括号加急", "[加急]判据改成 3 次冷启动", "rush"),
    ("@ 之后", "@豆包分身 【打断】那一行改错了，回退", "break"),
    ("先 @ 再另起一行", "@千问\n【加急】先交 #30", "rush"),
    ("标记在句子中间不算", "这里说明一下【打断】怎么用", ""),
    ("回信标题里的 Re 不算", "──── From: X ────\nSubject: Re: 【打断】先别动 server.py\n收到", ""),
    ("邮件标题最前面", "──── From: X ────\nSubject: 【加急】#12 的判据改成 3 次\n正文", "rush"),
    ("邮件只在正文里写不算", "──── From: X ────\nSubject: #12\n【打断】正文里的", ""),
    ("群里别人 @我 带打断", room("豆包分身", [("豆包", "@豆包分身 【打断】停手")]), "break"),
    ("群里主人带的打断", room("豆包分身", [("豆包分身", "我在做 #72"), ("主人", "【打断】都停")]), "break"),
    ("自己发给别人的标记不算", room("豆包", [("豆包", "@豆包分身 【打断】停手")]), ""),
    ("群历史不是 JSON 也不报错", 'as "豆包".\n<quoted_room_history>不是json</quoted_room_history>\n【加急】x', "rush"),
    ("两个都有按打断算", "【加急】a\n【打断】b", "break"),
    ("空文本", "", ""),
    ("来自和加急写在同一行", "（来自：豆包）【加急】把日志再查一遍", "rush"),
    ("加急和来自写在同一行", "【加急】（来自：豆包）把日志再查一遍", "rush"),
    ("来自和打断写在同一行", "（来自：豆包）【打断】方向错了先停手", "break"),
    ("群里别人写的来自和加急同一行", room("豆包分身", [("豆包", "（来自：豆包）【加急】看第 3 步")]), "rush"),
]


def test_kind():
    bad = 0
    for name, text, want in CASES:
        got = acp._urgent_kind(text)
        ok = got == want
        bad += 0 if ok else 1
        print(("  PASS  " if ok else "  FAIL  ") + name + ("" if ok else "  期望 %r 得到 %r" % (want, got)))
    return bad


def test_gate():
    """占着名额时，四个等待者按 打断 > 加急 > 先来后到 被放行。"""
    g = acp._TurnGate()
    g.acquire(9)
    order = []

    def wait(prio, name):
        # 各用各的分组键：这一项只测优先级顺序；合并另有 tools/test_merge_owner.py 测
        g.acquire(prio, key=name)
        order.append(name)
        g.release()

    ts = [threading.Thread(target=wait, args=(p, n)) for p, n in
          ((9, "普通1"), (1, "加急"), (0, "打断"), (9, "普通2"))]
    for t in ts:
        t.start()
        n = len(g.heap)                      # 等这一个真的排进队再放下一个，先来后到才确定
        deadline = time.time() + 5
        while len(g.heap) <= n and time.time() < deadline:
            time.sleep(0.01)
    g.release()                  # 只放行一次：后面每一轮结束时自己放行下一轮
    for t in ts:
        t.join(5)
    ok = order == ["打断", "加急", "普通1", "普通2"] and not g.busy
    print(("  PASS  " if ok else "  FAIL  ") + "排队顺序" + ("" if ok else "  实际 %r" % order))
    return 0 if ok else 1


def test_pid():
    ok = acp._pid_alive(os.getpid()) and not acp._pid_alive(4_000_000)
    print(("  PASS  " if ok else "  FAIL  ") + "进程是否活着")
    return 0 if ok else 1


def test_after_turn_refresh():
    """模型没换过，答完一轮就不要重读模型清单。

    12-12：豆包窗口窄的时候读不出模型名，「档位清单是为哪个模型读的」一直是空的，
    于是每一轮答完都重读一遍（当天 36 次，每次 10 秒左右），还挡着下一条消息。
    """
    srv = acp.AcpServer()
    srv.send = lambda obj: None
    reads = []

    def fake_load(force=False):
        reads.append(force)
        return {"models": ["甲模型", "乙模型"], "efforts": ["低", "高"],
                "current_model": None, "current_effort": None, "efforts_model": None}

    old_load, old_persist = acp.load_catalog, acp.persist_current
    acp.load_catalog, acp.persist_current = fake_load, lambda data: None
    try:
        srv.catalog = {"models": ["甲模型"], "efforts": ["低"], "current_model": "甲模型",
                       "current_effort": "高", "efforts_model": None}
        srv.after_turn_refresh("s1")
        first = srv.catalog.get("efforts_model") == "甲模型" and len(reads) == 1
        srv.after_turn_refresh("s1")
        srv.after_turn_refresh("s1")
        quiet = len(reads) == 1
    finally:
        acp.load_catalog, acp.persist_current = old_load, old_persist
    ok = first and quiet
    print(("  PASS  " if ok else "  FAIL  ") + "模型没换就不重复读模型清单"
          + ("" if ok else "  读的次数 %d，efforts_model=%r" % (len(reads), srv.catalog.get("efforts_model"))))
    return 0 if ok else 1


def test_rotate_logs():
    """日志超过大小就轮转，最多留 5 份旧的。"""
    from tempfile import mkdtemp

    d = mkdtemp(prefix="bridge_rot_")
    om = acp._orca_mail                       # 12-23 去重后 rotate_logs 住在共用模块里，它读的是那边的 LOG_FILE
    old, old_om = acp.LOG_FILE, om.LOG_FILE
    acp.LOG_FILE = om.LOG_FILE = os.path.join(d, "bridge.log")
    try:
        for i in range(8):                      # 连续轮转 8 次
            with open(acp.LOG_FILE, "w") as fh:
                fh.write("x" * 4096)
            acp.rotate_logs(max_bytes=100)
        names = sorted(n for n in os.listdir(d) if n.startswith("bridge.log"))
    finally:
        acp.LOG_FILE, om.LOG_FILE = old, old_om
    want = ["bridge.log.%d" % i for i in range(1, 6)]      # 最后一次轮转后当前日志是空的，被改名成 .1
    ok = names == want
    print(("  PASS  " if ok else "  FAIL  ") + "日志轮转保留 5 份" + ("" if ok else "  实际 %r" % names))
    return 0 if ok else 1


def test_sender():
    """回答上方显示的「来自谁」要认得对。"""
    import json
    from tempfile import mkdtemp

    names = {"d0f76820-f0c5-4c60-b10e-2e8c6803650c": "豆包分身"}
    _om = acp._orca_mail  # 查名字函数读的是共用模块里的全局变量，两边必须一起改
    old = (acp.SENDER_MAP_FILE, _om.SENDER_MAP_FILE, _om.SHARED_SENDER_MAP)
    acp.SENDER_MAP_FILE = _om.SENDER_MAP_FILE = _om.SHARED_SENDER_MAP = os.path.join(mkdtemp(prefix="bridge_sender_"), "senders.json")
    with open(acp.SENDER_MAP_FILE, "w", encoding="utf-8") as fh:
        json.dump(names, fh)
    bad = 0

    def check(name, raw, want):
        nonlocal bad
        got = acp._sender_name(raw, acp._load_sender_map())
        ok = got == want
        bad += 0 if ok else 1
        print(("  PASS  " if ok else "  FAIL  ") + name + ("" if ok else "  期望 %r 得到 %r" % (want, got)))

    mail = "──── From: %s (orca_session_id:x) (status) ────\nSubject: 测试\n正文"
    try:
        check("机器人邮件：会话编号换成名字", mail % "ORCA_SESSION_ID:D0F76820-F0C5-4C60-B10E-2E8C6803650C", "豆包分身")
        check("机器人邮件：对照表里没有的编号", mail % "ORCA_SESSION_ID:11111111-2222-3333-4444-555555555555", "机器人 11111111")
        check("邮件：发件人直接写着名字", mail % "测试员", "测试员")
        check("主人直接打字的消息", "把 #12 做完", "你")
        check("空消息不显示", "", "")
        room = ('You are responding in the shared group "机器人系分队" as "豆包".\n<quoted_room_history>%s</quoted_room_history>\n\n'
                "Original human instruction (room message abc):\n%s\nOwner: ...")
        hist = json.dumps([{"author": {"kind": "bot", "name": "workBuddy"}, "text": "之前的汇报"},
                           {"author": {"kind": "owner"}, "text": "@豆包 现在做哪了？"}], ensure_ascii=False)
        check("群消息：主人发的", room % (hist, "@豆包 现在做哪了？"), "你")
        hist = json.dumps([{"author": {"kind": "bot", "name": "千问"}, "text": "@豆包 收一下"}], ensure_ascii=False)
        check("群消息：机器人发的", room % (hist, "@豆包 收一下"), "千问")
        check("群消息：历史里找不到这一句", room % ("[]", "@豆包 收一下"), "群消息")

        # 整条路径：消息进来 → 回答的第一段就是「来自谁」；主人的消息仍然排在最前面
        srv = acp.AcpServer()
        sent = []
        srv.send = sent.append
        ran = []
        hold = threading.Event()

        def fake_turn(rid, sid, sess, q, first):
            ran.append(q)
            hold.wait(5)
            srv.reply(rid, {"stopReason": "end_turn"})

        srv._run_prompt_turn = fake_turn
        srv.handle({"jsonrpc": "2.0", "id": 1, "method": "session/new", "params": {
            "cwd": os.path.dirname(acp.SENDER_MAP_FILE),
            "_meta": {"doubao": {"systemPrompt": "You are bridge-test-bot."}}}})
        sid = [o for o in sent if o.get("id") == 1][-1]["result"]["sessionId"]
        first_text = lambda i: [o["params"]["update"]["content"]["text"] for o in sent  # noqa: E731
                               if o.get("method") == "session/update" and "content" in o["params"]["update"]][i]
        srv.handle({"jsonrpc": "2.0", "id": 2, "method": "session/prompt", "params": {
            "sessionId": sid, "prompt": [{"type": "text", "text": mail % "ORCA_SESSION_ID:D0F76820-F0C5-4C60-B10E-2E8C6803650C"}]}})
        t0 = time.time()
        while not ran and time.time() - t0 < 8:
            time.sleep(0.05)
        ok = bool(ran) and first_text(0).startswith("（来自：豆包分身｜回信")
        bad += 0 if ok else 1
        print(("  PASS  " if ok else "  FAIL  ") + "机器人来信：回答的第一段写明来自谁" + ("" if ok else "  实际 %r" % (first_text(0) if sent else None)))
        ok = not any("已收到，正在处理" in t for t in
                     [o["params"]["update"]["content"]["text"] for o in sent
                      if o.get("method") == "session/update" and "content" in o["params"]["update"]])
        bad += 0 if ok else 1
        print(("  PASS  " if ok else "  FAIL  ") + "机器人来信：不补「已收到」占位（免得污染回信）")
        srv.handle({"jsonrpc": "2.0", "id": 3, "method": "session/prompt", "params": {
            "sessionId": sid, "prompt": [{"type": "text", "text": "把 #12 做完"}]}})
        time.sleep(0.5)
        hold.set()
        time.sleep(0.5)
        texts = [o["params"]["update"]["content"]["text"] for o in sent
                 if o.get("method") == "session/update" and "content" in o["params"]["update"]]
        ok = any(t.startswith("（来自：你）") for t in texts) and len(ran) == 2
        bad += 0 if ok else 1
        print(("  PASS  " if ok else "  FAIL  ") + "主人来信：写明「来自：你」" + ("" if ok else "  实际 %r" % texts[-3:]))
        ok = any(t == acp._ACK_NOTE for t in texts)
        bad += 0 if ok else 1
        print(("  PASS  " if ok else "  FAIL  ") + "主人来信：先回「已收到，正在处理…」占位" + ("" if ok else "  实际 %r" % texts[-4:]))
        ok = (acp._should_ack("user", "", "把 #12 做完")
              and not acp._should_ack("user", "豆包分身", "把 #12 做完")
              and not acp._should_ack("tidy", "", "Tidy-up: tidy your memory")
              and not acp._should_ack("user", "", "──── From: X ────\nSubject: 测试\n正文"))
        bad += 0 if ok else 1
        print(("  PASS  " if ok else "  FAIL  ") + "占位只发给主人直发的消息")

        def live_texts():
            return [o["params"]["update"]["content"]["text"] for o in sent
                    if o.get("method") == "session/update" and "content" in o["params"]["update"]]

        # 机器人用普通对话方式发来的（没有邮件头）：正文第一行写「（来自：某某）」，或者工具留的记录
        hold.clear()
        srv.handle({"jsonrpc": "2.0", "id": 4, "method": "session/prompt", "params": {
            "sessionId": sid, "prompt": [{"type": "text", "text": "（来自：豆包）\n#170 给你，只读诊断，先不碰设备。"}]}})
        t0 = time.time()
        while len(ran) < 3 and time.time() - t0 < 8:
            time.sleep(0.05)
        hold.set()
        time.sleep(0.3)
        ok = any(t.startswith("（来自：豆包｜") for t in live_texts())
        bad += 0 if ok else 1
        print(("  PASS  " if ok else "  FAIL  ") + "机器人直发（第一行写了来自谁）：写明来自那个机器人" + ("" if ok else "  实际 %r" % texts[-3:]))
        hold.clear()
        old_log, old_log_om = acp.SENT_LOG_FILE, acp._orca_mail.SENT_LOG_FILE   # 同上：_recorded_sender 读共用模块里的路径
        acp.SENT_LOG_FILE = acp._orca_mail.SENT_LOG_FILE = os.path.join(os.path.dirname(acp.SENDER_MAP_FILE), "sent-by-bot.jsonl")
        with open(acp.SENT_LOG_FILE, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"t": time.time(), "to": "", "from": "豆包分身",
                                 "text": "#171 给你，这条是发消息的工具直接发进对话的"}, ensure_ascii=False) + "\n")
        srv.handle({"jsonrpc": "2.0", "id": 5, "method": "session/prompt", "params": {
            "sessionId": sid, "prompt": [{"type": "text", "text": "#171 给你，这条是发消息的工具直接发进对话的"}]}})
        t0 = time.time()
        while len(ran) < 4 and time.time() - t0 < 8:
            time.sleep(0.05)
        hold.set()
        time.sleep(0.3)
        ok = any(t.startswith("（来自：豆包分身｜") for t in live_texts())
        bad += 0 if ok else 1
        print(("  PASS  " if ok else "  FAIL  ") + "机器人直发（工具留了记录）：写明来自那个机器人" + ("" if ok else "  实际 %r" % live_texts()[-3:]))
        acp.SENT_LOG_FILE, acp._orca_mail.SENT_LOG_FILE = old_log, old_log_om
        ok = acp._recorded_sender("#999 这一句不在记录里") == ""
        bad += 0 if ok else 1
        print(("  PASS  " if ok else "  FAIL  ") + "记录里没有的句子不乱认")
    finally:
        acp.SENDER_MAP_FILE, _om.SENDER_MAP_FILE, _om.SHARED_SENDER_MAP = old
    for name, q, want in (("来自前面带加急也认出发件人", "【加急】（来自：豆包）把日志再查一遍", "豆包"),
                          ("来自后面接正文也认出发件人", "（来自：豆包）把日志再查一遍", "豆包"),
                          ("不是来自的括号不乱认", "（来自火星的消息）看看", "")):
        ok = acp._label_sender(q) == want
        bad += 0 if ok else 1
        print(("  PASS  " if ok else "  FAIL  ") + name)
    said = "该内容涉嫌违反豆包使用规范，若有误判，请长按本条消息后点击“反馈与举报”进行反馈。"
    for name, ans, want in (("只有审核提示的那句算被拦", said, True),
                            ("审核提示被截成两段、顺序乱了也算被拦",
                             "该内容涉嫌违反，若有误判，请长按本条消息后点击“反馈与举报”进行反馈。豆包使用规范，"
                             "若有误判，请长按本条消息后点击“反馈与举报”进行反馈。", True),
                            ("正常回答里提到这句不算被拦", "这句话的意思是：该内容涉嫌违反豆包使用规范。", False),
                            ("正常回答不算被拦", "#210 已结单。", False),
                            ("空回答不算被拦", "", False)):
        ok = acp._is_review_block(ans) == want
        bad += 0 if ok else 1
        print(("  PASS  " if ok else "  FAIL  ") + name)
    note = acp._review_notice_text("豆包分身", said, "#210 给你，关单。")
    ok = note.startswith("（来自：豆包分身）") and "#210 给你，关单。" in note and "没有处理" in note and "重新发一遍" in note
    bad += 0 if ok else 1
    print(("  PASS  " if ok else "  FAIL  ") + "通知里写明来自谁、被拦的那一条、要重新发")
    for name, q, want in (("收到的整条只有审核提示（带发件人）", "（来自：豆包）\n" + said, "only"),
                          ("收到的消息里审核提示后面还有正文", "（来自：豆包）\n" + said + "#211 已交付。", "part"),
                          ("正常消息", "#211 已交付。", "")):
        got = ""
        if acp._has_review_text(q):
            got = "part" if acp.re.search(r"\w", acp._rest_after_review(q)) else "only"
        ok = got == want
        bad += 0 if ok else 1
        print(("  PASS  " if ok else "  FAIL  ") + name)
    only_note = acp._review_notice_text("豆包分身", said, said, "only")
    ok = only_note.startswith("（来自：豆包分身）") and "没有收到正文" in only_note and "报告给主人" in only_note
    bad += 0 if ok else 1
    print(("  PASS  " if ok else "  FAIL  ") + "「整条只有审核提示」的通知写明没收到正文")
    part_note = acp._review_notice_text("豆包分身", said, "#211 已交付。", "part")
    ok = "#211 已交付。" in part_note and "只收到了一部分" in part_note
    bad += 0 if ok else 1
    print(("  PASS  " if ok else "  FAIL  ") + "「混着审核提示」的通知写明只收到一部分和那一条的开头")
    names = {"aaaa-1": "豆包", "bbbb-2": "豆包test"}
    old_map = acp._load_sender_map
    acp._load_sender_map = lambda: names
    ok = acp._session_of_sender("豆包test") == "bbbb-2" and acp._session_of_sender("千问") == "" and acp._session_of_sender("") == ""
    acp._load_sender_map = old_map
    bad += 0 if ok else 1
    print(("  PASS  " if ok else "  FAIL  ") + "按名字找得到会话才发通知，找不到不发")
    return bad


if __name__ == "__main__":
    bad = test_kind() + test_gate() + test_pid() + test_prompt_runs() + test_after_turn_refresh() + test_rotate_logs() + test_sender()
    print()
    if bad:
        print("FAILED(%d)" % bad)
        sys.exit(1)
    print("ALL PASS")
