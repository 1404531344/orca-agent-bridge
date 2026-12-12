# -*- coding: utf-8 -*-
"""test_merge_owner.py — 「排队的普通消息并成一轮」「主人直接打字的消息排最前」（不连应用，不连 Orca）。

用法：python test_merge_owner.py <桥文件> [<桥文件> ...]      退出码 0 = 全过
每个桥文件在单独的进程里导入，导入后只调用纯函数和排队闸门，不会启动应用。
"""
import importlib.util
import os
import subprocess
import sys

SELF = os.path.abspath(__file__)

RUNNER = r'''
import importlib.util, os, sys, threading, time
path = sys.argv[1]
os.chdir(os.path.dirname(os.path.abspath(path)))
spec = importlib.util.spec_from_file_location("acp_under_test", path)
m = importlib.util.module_from_spec(spec)
sys.modules["acp_under_test"] = m
spec.loader.exec_module(m)
bad = []

def ok(name, cond, detail=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + ("" if cond else "  " + str(detail)[:300]), flush=True)
    if not cond:
        bad.append(name)

def room(me, text):
    import json
    hist = json.dumps([{"author": {"kind": "bot", "name": "豆包"}, "text": "之前的话"}], ensure_ascii=False)
    return ('You are responding in the shared group "机器人系分队" as "%s".\n<quoted_room_history>%s</quoted_room_history>\n\n'
            'Original human instruction (room message abc):\n%s' % (me, hist, text))

owner = m._owner_typed
ok("主人直接打字的消息", owner("把 #12 做完") is True)
ok("带宿主管控前缀的主人消息", owner("[Orca: some rule] 你是谁？") is True)
ok("机器人邮件不算主人", owner("──── From: X ────\nSubject: #12\n正文") is False)
ok("群消息不算主人", room("豆包分身", "【打断】都停") and owner(room("豆包分身", "【打断】都停")) is False)
ok("空文本不算主人", owner("") is False and owner(None) is False)
ok("带着桥自己的排队提示的不算主人", owner("（这个会话的上一条还没结束，这条排队等待…）\n\n他刚才说的是对的") is False)
p = m._PRIO
ok("优先级：打断 < 主人 < 加急 < 普通", p["break"] < p["owner"] < p["rush"] < p[""])

g = m._TurnGate()
order, got, lk = [], {}, threading.Lock()

def wait(prio, name, key="s1"):
    r = g.acquire(prio, item=(name, "正文" + name), key=key)
    with lk:
        got[name] = "merged" if r is None else [x[0] for x in r]
        if r is not None:
            order.append(name)
    if r is None:
        return
    time.sleep(0.05)
    g.release()

ok("没人占着时直接开始，返回空表", g.acquire(9) == [])
ts = []
for prio, name, key in ((9, "普通1", "s1"), (9, "普通2", "s1"), (9, "普通3", "s1"),
                        (9, "别的会话", "s2"), (m._PRIO["rush"], "加急", "s1"), (m._PRIO["owner"], "主人", "s1")):
    t = threading.Thread(target=wait, args=(prio, name, key))
    t.start()
    ts.append(t)
time.sleep(0.4)
g.release()
for t in ts:
    t.join(5)
ok("主人排在加急和普通前面", order[:2] == ["主人", "加急"], order)
ok("普通消息领头的一轮把同会话排队的普通消息并进来", got.get("普通1") == ["普通2", "普通3"], got)
ok("被并进去的那几条不再单独占一轮", got.get("普通2") == "merged" and got.get("普通3") == "merged", got)
ok("别的会话的消息不并，仍然单独一轮", got.get("别的会话") == [] and order[-1] == "别的会话", (order, got))
ok("每条都只出现一次，顺序正确", order == ["主人", "加急", "普通1", "别的会话"], order)
ok("一轮一轮来，最后闸门空了", not g.busy and not g.heap)

g2 = m._TurnGate()
g2.acquire(9)
got2 = {}
def wait2(name, key):
    r = g2.acquire(9, item=(name, "x" * 5000), key=key, size=5000)
    got2[name] = "merged" if r is None else [x[0] for x in r]
    if r is not None:
        g2.release()
t1 = threading.Thread(target=wait2, args=("A", "s")); t2 = threading.Thread(target=wait2, args=("B", "s"))
t3 = threading.Thread(target=wait2, args=("C", "s")); t4 = threading.Thread(target=wait2, args=("D", "s"))
for t in (t1, t2, t3, t4):
    t.start()
time.sleep(0.4)
g2.release()
for t in (t1, t2, t3, t4):
    t.join(5)
ok("合计超过字数上限的不并（领头的 5000 + 5000 + 5000 超过 12000）", got2.get("A") == ["B"], got2)
ok("没并进去的留给下一轮", got2.get("C") == ["D"], got2)
ok("字数上限这一组最后闸门空了", not g2.busy and not g2.heap)

print("FAILED(%d)" % len(bad) if bad else "ALL PASS")
sys.exit(1 if bad else 0)
'''


def main():
    fails = 0
    for path in sys.argv[1:]:
        print(os.path.basename(os.path.dirname(path)) + "\\" + os.path.basename(path), flush=True)
        try:
            r = subprocess.run([sys.executable, "-c", RUNNER, os.path.abspath(path)],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        except subprocess.TimeoutExpired:
            print("  FAIL  导入或测试超时（120 秒）")
            fails += 1
            continue
        print(r.stdout.rstrip())
        if r.returncode != 0:
            fails += 1
            if r.stderr.strip():
                print(r.stderr.rstrip()[-600:])
    print()
    if fails:
        print("FAILED(%d 个文件)" % fails)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
