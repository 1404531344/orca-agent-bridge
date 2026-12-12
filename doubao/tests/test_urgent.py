# -*- coding: utf-8 -*-
"""test_urgent.py — 「加急 / 打断」标记的识别和带优先级的排队（不连豆包，不连 Orca）。

用法：python tests/test_urgent.py      退出码 0 = 全过
"""
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import doubao_acp as acp  # noqa: E402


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
    started = threading.Event()

    def wait(prio, name):
        started.wait()
        # 各用各的分组键：这一项只测优先级顺序；合并另有 tools/test_merge_owner.py 测
        g.acquire(prio, key=name)
        order.append(name)
        g.release()

    ts = [threading.Thread(target=wait, args=(p, n)) for p, n in
          ((9, "普通1"), (1, "加急"), (0, "打断"), (9, "普通2"))]
    for t in ts:
        t.start()
    time.sleep(0.3)
    started.set()
    time.sleep(0.3)                      # 等四个都排进队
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


if __name__ == "__main__":
    bad = test_kind() + test_gate() + test_pid()
    print()
    if bad:
        print("FAILED(%d)" % bad)
        sys.exit(1)
    print("ALL PASS")
