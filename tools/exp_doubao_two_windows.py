# 实验：同一份豆包开两个窗口，能不能同时干活（2026-12-10 实测：能）。
# 做什么：在主豆包里后台新开两个窗口 B、C，各发一句「从 1 数到 400」，
#        每半秒读一次两边回答的字数，字数同时在增长就说明两边在同时生成。做完把两个窗口关掉。
# 用前须知：会占用这个账号的额度，并在对话列表里留下两条测试对话；实验窗口会短暂出现在屏幕上。
# 用法：python tools\exp_doubao_two_windows.py   （默认连 9222，可用环境变量 DOUBAO_CDP 改）
# 依赖：requests、websocket-client（和豆包桥相同）。# 实验四：同一份豆包里开两个新窗口 B、C，各发一句要写一会儿的话，看两个窗口能不能同时生成。
# 会占用一个账号额度（两条短回答），并留下两条测试对话。做完两个窗口都关掉。
import io
import json
import os
import sys
import time

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
import requests  # noqa: E402
import websocket  # noqa: E402

CDP = os.environ.get("DOUBAO_CDP", "http://127.0.0.1:9222")
EDITOR = "!!document.querySelector('[contenteditable=\"true\"],textarea')"
FOCUS = "document.querySelector('[contenteditable=\"true\"],textarea').focus(), 1"
DRAFT = "document.querySelector('[contenteditable=\"true\"],textarea').innerText"
CLICK = ("(()=>{const bs=[...document.querySelectorAll('[data-testid=\"chat_input_send_button\"]')]"
         ".filter(b=>b.offsetParent!==null);const b=bs.length?bs[bs.length-1]:null;"
         "if(b&&!b.disabled){b.click();return 'clicked'}return 'no-button'})()")
STOP = "!!document.querySelector('[data-testid=\"chat_input_stop_button\"]')"
ANSWER = ("(()=>{const a=[...document.querySelectorAll('[data-testid=\"receive_message\"] "
          "[data-testid=\"message_text_content\"]')];return a.length?a[a.length-1].innerText:''})()")
PROMPT = "请从 1 数到 400，每个数字单独占一行，不要写任何别的内容。"


def pages():
    return {t["id"]: t for t in requests.get(CDP + "/json/list", timeout=3).json() if t.get("type") == "page"}


def browser(method, params=None):
    v = requests.get(CDP + "/json/version", timeout=3).json()
    ws = websocket.create_connection(v["webSocketDebuggerUrl"], suppress_origin=True, timeout=15)
    try:
        ws.send(json.dumps({"id": 1, "method": method, "params": params or {}}))
        while True:
            m = json.loads(ws.recv())
            if m.get("id") == 1:
                return m.get("result", m.get("error"))
    finally:
        ws.close()


def call(t, method, params=None):
    ws = websocket.create_connection(t["webSocketDebuggerUrl"], suppress_origin=True, max_size=None, timeout=15)
    try:
        ws.send(json.dumps({"id": 1, "method": method, "params": params or {}}))
        while True:
            m = json.loads(ws.recv())
            if m.get("id") == 1:
                return m
    finally:
        ws.close()


def ev(t, expr):
    try:
        m = call(t, "Runtime.evaluate", {"expression": expr, "returnByValue": True})
        return (m.get("result") or {}).get("result", {}).get("value")
    except Exception as e:
        return "读不到：" + repr(e)[:40]


def enter(t):
    for kind in ("keyDown", "keyUp"):
        call(t, "Input.dispatchKeyEvent", {"type": kind, "key": "Enter", "code": "Enter",
                                           "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13})


def new_window(left):
    r = browser("Target.createTarget", {"url": "doubao://doubao-chat/", "newWindow": True, "background": True,
                                        "width": 560, "height": 400, "left": left, "top": 420}) or {}
    tid = r.get("targetId")
    for _ in range(30):
        time.sleep(0.5)
        t = pages().get(tid)
        if t and ev(t, EDITOR):
            call(t, "Emulation.setFocusEmulationEnabled", {"enabled": True})   # 让页面以为自己有焦点
            return tid
    return tid


before = set(pages())
ids = [new_window(700), new_window(1290)]
try:
    t_send = time.time()
    for name, tid in zip("BC", ids):
        t = pages()[tid]
        ev(t, FOCUS)
        call(t, "Input.insertText", {"text": PROMPT})
        time.sleep(1)
        ev(t, CLICK)
        time.sleep(0.8)
        for _ in range(4):
            if not (ev(t, DRAFT) or "").strip():
                break
            ev(t, FOCUS)
            enter(t)
            time.sleep(1)
        print("窗口 %s：发出用了几秒 %.1f | 草稿 %r" % (name, time.time() - t_send, (ev(t, DRAFT) or "")[:10]))
    timeline = {"B": [], "C": []}
    lens = {"B": [], "C": []}
    done_at = {}
    last = {"B": "", "C": ""}
    for i in range(150):
        time.sleep(0.5)
        line = "第 %2d 秒：" % ((i + 1) / 2)
        for name, tid in zip("BC", ids):
            t = pages().get(tid)
            if not t:
                line += " %s=窗口没了 |" % name
                continue
            busy, ans = bool(ev(t, STOP)), ev(t, ANSWER) or ""
            state = "生成中(%d字)" % len(ans) if busy else ("已答完(%d字)" % len(ans) if ans else "无回答")
            timeline[name].append(state)
            lens[name].append(len(ans))
            if ans and not busy and name not in done_at:
                # 连续两次读到相同内容才算答完
                if last[name] == ans:
                    done_at[name] = (i + 1) / 2
                last[name] = ans
            line += " %s=%s |" % (name, state)
        if i % 4 == 3:
            print(line)
        if len(done_at) == 2:
            break
    # 「还在写」= 回答的字数还在增长的那些时刻
    grow = {}
    for n in "BC":
        g = [(k + 1) / 2 for k in range(1, len(lens[n])) if lens[n][k] > lens[n][k - 1]]
        grow[n] = g
        print("窗口 %s：回答在增长的时刻（秒）= %s ～ %s，共 %d 个 | 答完=%s 秒 | 回答结尾=%r" % (
            n, g[0] if g else None, g[-1] if g else None, len(g), done_at.get(n), (last[n] or "")[-10:]))
    gb, gc = set(grow["B"]), set(grow["C"])
    print("两边回答同时在增长的时刻：", sorted(gb & gc))
    print("结论：两个窗口%s同时生成" % ("能" if gb & gc else "没有"))
finally:
    for i in ids:
        print("关闭：", browser("Target.closeTarget", {"targetId": i}))
    time.sleep(1.5)
    print("两个实验窗口都已消失：", not any(i in pages() for i in ids))
    print("原有的页面都还在：", all(i in pages() for i in before))
