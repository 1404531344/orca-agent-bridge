# -*- coding: utf-8 -*-
"""smoke_urgent_qw_wb.py — 实测千问办公桥 / WorkBuddy 桥的「加急插队 / 打断」。

做法与豆包桥的 tools/smoke_urgent.py 相同：新起一个桥进程，同一会话连发三条 ——
  A 普通长任务 → B 普通短消息（应排队）→ C 带【打断】（或【加急】）的短消息。

用法：python smoke_urgent_qw_wb.py --bridge <wb_acp.py|qw_acp.py> --meta workbuddy|qwenwork [--rush]
退出码 0 = 全过。
"""
import json
import os
import subprocess
import sys
import threading
import time

BRIDGE = None
META = "workbuddy"
RUSH = "--rush" in sys.argv
for i, a in enumerate(sys.argv):
    if a == "--bridge" and i + 1 < len(sys.argv):
        BRIDGE = os.path.abspath(sys.argv[i + 1])
    if a == "--meta" and i + 1 < len(sys.argv):
        META = sys.argv[i + 1]
if not BRIDGE:
    print("缺 --bridge")
    sys.exit(2)

SOUL = "You are smoke-test-bot, a bridge test robot. Keep answers short and do as told."


class Bridge:
    def __init__(self):
        self.p = subprocess.Popen([sys.executable, BRIDGE, "--acp"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  text=True, encoding="utf-8", errors="replace", bufsize=1)
        self.n = 0
        self.results = {}
        self.events = []
        self.lock = threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.p.stdout:
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                o = json.loads(line)
            except Exception:
                continue
            if "method" in o and "id" in o:
                self.send({"jsonrpc": "2.0", "id": o["id"], "result": {}})
                continue
            with self.lock:
                if o.get("id") is not None and "method" not in o:
                    self.results[o["id"]] = o
                u = (o.get("params") or {}).get("update") or {}
                if u.get("sessionUpdate") == "agent_message_chunk":
                    c = u.get("content") or {}
                    if c.get("text"):
                        self.events.append((time.time(), c["text"]))

    def send(self, o):
        self.p.stdin.write(json.dumps(o, ensure_ascii=False) + "\n")
        self.p.stdin.flush()

    def call(self, method, params, wait=None):
        with threading.Lock():
            self.n += 1
            rid = self.n
        self.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        if wait is None:
            return rid
        return self.wait(rid, wait)

    def wait(self, rid, limit):
        t0 = time.time()
        while time.time() - t0 < limit:
            with self.lock:
                if rid in self.results:
                    return self.results[rid]
            time.sleep(0.2)
        return None

    def text_since(self, t0):
        with self.lock:
            return "".join(t for ts, t in self.events if ts >= t0)

    def close(self):
        try:
            self.p.stdin.close()
        except Exception:
            pass
        try:
            self.p.wait(20)
        except Exception:
            self.p.kill()


def main():
    fails = []

    def ok(name, cond, detail=""):
        print(("  PASS  " if cond else "  FAIL  ") + name + ("" if cond else "  " + str(detail)[:300]), flush=True)
        if not cond:
            fails.append(name)

    b = Bridge()
    try:
        b.call("initialize", {"protocolVersion": 1, "clientCapabilities": {}}, 30)
        r = b.call("session/new", {"_meta": {META: {"systemPrompt": SOUL}}}, 120)
        sid = ((r or {}).get("result") or {}).get("sessionId")
        ok("session/new", bool(sid), r)
        if not sid:
            return 1

        def say(text):
            rid = b.call("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": text}]})
            return b.wait(rid, 900)

        def async_say(text):
            out = {}

            def run():
                out["r"] = say(text)
                out["t"] = time.time()
            threading.Thread(target=run, daemon=True).start()
            return out

        t_a = time.time()
        A = async_say("【桥接测试-普通长任务】用中文写一篇不少于 8000 字的长文，题目《一座小城的二十四小时（第 %d 版）》，分十二节，每节不少于 700 字。直接在对话里输出全文，不要写文件，不要省略，不要反问。" % int(time.time()))
        # 这两个桥是整段写完才一次性往外发，中途看不到字；所以按时间判断「它还在写」
        t0 = time.time()
        while time.time() - t0 < 12 and "r" not in A:
            time.sleep(0.5)
        ok("长任务还在写（12 秒内没交稿）", "r" not in A, A.get("r"))
        B = async_say("【桥接测试-普通短消息】只回复一个字：丙")
        time.sleep(1)
        t_c = time.time()
        if RUSH:
            C = async_say("【加急】【桥接测试-加急】先回一个字：急，再接着数")
        else:
            C = async_say("【打断】【桥接测试-打断】别数了。只回复一个字：停")

        t0 = time.time()
        while time.time() - t0 < 600 and "r" not in A:
            time.sleep(0.3)
        ra = (A.get("r") or {}).get("result") or {}
        if RUSH:
            ok("加急不打断：长任务照常做完（stopReason=end_turn）", ra.get("stopReason") == "end_turn", ra)
        else:
            ok("长任务被打断（stopReason=cancelled）", ra.get("stopReason") == "cancelled",
               "%s，打断后 %.1f 秒结束" % (ra, time.time() - t_c))

        t0 = time.time()
        while time.time() - t0 < 240 and "r" not in C:
            time.sleep(0.3)
        rc = (C.get("r") or {}).get("result") or {}
        ok(("加急" if RUSH else "打断") + "消息已办完", rc.get("stopReason") == "end_turn", rc)

        t0 = time.time()
        while time.time() - t0 < 300 and "r" not in B:
            time.sleep(0.3)
        rb = (B.get("r") or {}).get("result") or {}
        ok("排队的普通消息随后办完", rb.get("stopReason") == "end_turn", rb)
        ok("带标记的消息先于普通消息办完", C.get("t", 9e9) < B.get("t", 0),
           "C %.0f  B %.0f" % (C.get("t", 0), B.get("t", 0)))
        if not RUSH:
            tail = b.text_since(t_c)
            ok("被打断那一轮的说明里提到打断", "打断" in tail, tail[-200:])
    finally:
        b.close()

    print()
    if fails:
        print("FAILED(%d): %s" % (len(fails), ", ".join(fails)))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
