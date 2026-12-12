# -*- coding: utf-8 -*-
"""test_prompt_path.py — 不连应用，检查千问桥 / WorkBuddy 桥「消息进来 → 排队 → 并成一轮 → 回执」这条路。

三条消息先后进来，第一条还在办：后两条应当并成一轮（一共只办 2 轮），三条都收到办完的回执。
「办一轮」换成假的，所以不会打开千问办公或 WorkBuddy，也不占额度。

用法：python tools/test_prompt_path.py --bridge D:\\Tools\\qw-office\\qw_acp.py [--bridge 再一份]
退出码 0 = 全过。
"""
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time

BRIDGES = [os.path.abspath(sys.argv[i + 1]) for i, a in enumerate(sys.argv) if a == "--bridge"]
TMP = os.path.join(tempfile.gettempdir(), "bridge_path_test")
os.makedirs(TMP, exist_ok=True)
for k in ("QW_BRIDGE_LOG", "WB_BRIDGE_LOG"):        # 测试的日志不写进正式的桥日志
    os.environ[k] = os.path.join(TMP, k + ".log")
FAILED = []


class DummyLock:
    """替掉跨进程的窗口锁：测试里不占任何窗口。"""

    def acquire(self, on_wait=None, poll=2.0, max_wait=None):
        return True

    def release(self):
        pass


def load(path):
    for name in ("qw_acp", "wb_acp"):
        sys.modules.pop(name, None)
    spec = importlib.util.spec_from_file_location("bridge_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["bridge_under_test"] = mod
    try:
        spec.loader.exec_module(mod)
    except Exception as e:
        raise RuntimeError("加载不了 %s：%r" % (path, e))
    mod.WindowLock = DummyLock
    return mod


def check(name, ok, detail=""):
    print(("  PASS  " if ok else "  FAIL  ") + name + ("" if ok else "  " + str(detail)[:200]))
    if not ok:
        FAILED.append(name)


def run(path):
    print(os.path.basename(os.path.dirname(path)) + " / " + os.path.basename(path))
    mod = load(path)
    srv = mod.LocalAcp()
    sent = []
    srv.send = sent.append
    srv.sync_model = lambda sid: None
    if hasattr(mod, "_dump_prompt"):
        mod._dump_prompt = lambda params: None          # 不往正式目录里留测试消息
    ran, hold = [], threading.Event()

    def fake_ask(q, first, emit, cancelled, rid, sess):
        ran.append(q)
        hold.wait(5)
        srv.reply(rid, {"stopReason": "end_turn"})

    srv._ask = fake_ask
    mail = lambda s, b: "──── From: 测试员 (status) ────\nSubject: %s\n%s" % (s, b)  # noqa: E731

    def call(i, method, params):
        srv.handle({"jsonrpc": "2.0", "id": i, "method": method, "params": params})

    call(1, "session/new", {"cwd": tempfile.mkdtemp(prefix="bridge_t_")})
    sid = [o for o in sent if o.get("id") == 1][-1]["result"]["sessionId"]

    def say(i, s, b):
        call(i, "session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": mail(s, b)}]})

    say(2, "测试一", "只回复：甲")
    t0 = time.time()
    while not ran and time.time() - t0 < 8:
        time.sleep(0.05)
    say(3, "测试二", "只回复：乙")
    say(4, "测试三", "只回复：丙")
    t0 = time.time()
    gate = getattr(srv, "turn_gate", None)
    while time.time() - t0 < 8:
        queued = len(gate.heap) if gate is not None else len(srv.turn_gates[sid].heap)
        if queued >= 2:
            break
        time.sleep(0.05)
    hold.set()
    time.sleep(1.0)

    stops = {}
    for o in sent:
        if o.get("id") in (2, 3, 4) and "result" in o:
            stops[o["id"]] = (o["result"] or {}).get("stopReason")
    check("消息进来后开始跑了一轮", len(ran) >= 1, "一轮都没跑")
    check("排队的两条并成一轮（共办 2 轮）", len(ran) == 2, "实际办了 %d 轮" % len(ran))
    check("第二轮发出的话里两条都有",
          len(ran) == 2 and "只回复：乙" in ran[1] and "只回复：丙" in ran[1],
          ran[1][-80:] if len(ran) > 1 else None)
    check("三条都收到了办完的回执", all(stops.get(i) == "end_turn" for i in (2, 3, 4)), stops)


if __name__ == "__main__":
    if not BRIDGES:
        print("用法：test_prompt_path.py --bridge <qw_acp.py 或 wb_acp.py> [--bridge ...]")
        sys.exit(2)
    for b in BRIDGES:
        try:
            run(b)
        except Exception as e:
            check("测试跑完", False, repr(e))
    print()
    if FAILED:
        print("FAILED(%d): %s" % (len(FAILED), ", ".join(FAILED)))
        sys.exit(1)
    print("ALL PASS")
