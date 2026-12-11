# -*- coding: utf-8 -*-
"""smoke_urgent.py — 实测「加急插队 / 打断」（会真的往豆包里发三句话，约 1~2 分钟）。

做法：起一个新的桥进程，同一个会话里连发三条 ——
  A 普通长任务（从 1 数到 3000）→ B 普通短消息（应该排队）→ C 带【打断】的短消息。
期望：A 被停下（stopReason=cancelled），C 紧接着办完，B 排在 C 后面。

用法：python tools/smoke_urgent.py [--bridge <doubao_acp.py 路径>]
退出码 0 = 全过。
"""
import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PYEXE = sys.executable
BRIDGE = os.path.join(HERE, "doubao_acp.py")
for i, a in enumerate(sys.argv):
    if a == "--bridge" and i + 1 < len(sys.argv):
        BRIDGE = os.path.abspath(sys.argv[i + 1])

SOUL = "你是桥接测试机器人，回答尽量短、照做。"
RUSH = "--rush" in sys.argv          # --rush：测「加急」（不打断），默认测「打断」


class Bridge:
    def __init__(self):
        self.p = subprocess.Popen([PYEXE, BRIDGE, "--acp"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  text=True, encoding="utf-8", errors="replace", bufsize=1)
        self.n = 0
        self.results = {}          # id -> 结果
        self.events = []           # (时间, 文本)  按收到的顺序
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
            if "method" in o and "id" in o:          # 桥反过来的请求，一律答应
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
        r = b.call("session/new", {"_meta": {"doubao": {"systemPrompt": SOUL}}}, 90)
        sid = ((r or {}).get("result") or {}).get("sessionId")
        ok("session/new", bool(sid), r)
        if not sid:
            return 1

        def say(text):
            rid = b.call("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": text}]})
            return b.wait(rid, 900)

        def async_say(text):
            out = {}
            done = {}

            def run():
                done["r"] = say(text)
                done["t"] = time.time()
            th = threading.Thread(target=run, daemon=True)
            th.start()
            return done

        t_a = time.time()
        A = async_say("【桥接测试-普通长任务】从 1 数到 3000，每个数字单独一行，不要省略，不要解释。")
        t0 = time.time()
        while time.time() - t0 < 60 and len(b.text_since(t_a)) <= 300:   # 等它真的开始写
            time.sleep(0.5)
        ok("长任务已在输出", len(b.text_since(t_a)) > 300, "已收到 %d 字" % len(b.text_since(t_a)))
        B = async_say("【桥接测试-普通短消息】只回复一个字：丙")
        time.sleep(1)
        t_c = time.time()
        if RUSH:
            C = async_say("【加急】【桥接测试-加急】先回一个字：急，再接着数")
            t0 = time.time()
            while time.time() - t0 < 240 and "r" not in A:
                time.sleep(0.3)
            ra = (A.get("r") or {}).get("result") or {}
            ok("加急不打断：长任务照常做完（stopReason=end_turn）", ra.get("stopReason") == "end_turn", ra)
            ok("长任务数到了 3000", "\n3000" in b.text_since(t_a), "共收到 %d 字" % len(b.text_since(t_a)))
        else:
            C = async_say("【打断】【桥接测试-打断】别数了。只回复一个字：停")

        t0 = time.time()
        while time.time() - t0 < 60 and "r" not in A:
            time.sleep(0.3)
        ra = (A.get("r") or {}).get("result") or {}
        if RUSH:
            pass
        else:
            ok("长任务被打断（stopReason=cancelled）", ra.get("stopReason") == "cancelled",
               "%s，打断后 %.1f 秒结束" % (ra, time.time() - t_c))
            ok("被打断的那一轮没有数完", "\n3000" not in b.text_since(t_a) and len(b.text_since(t_a)) < 12000,
               "共收到 %d 字" % len(b.text_since(t_a)))

        t0 = time.time()
        while time.time() - t0 < 120 and "r" not in C:
            time.sleep(0.3)
        rc = (C.get("r") or {}).get("result") or {}
        ok("打断消息随后办完", rc.get("stopReason") == "end_turn", rc)

        t0 = time.time()
        while time.time() - t0 < 120 and "r" not in B:
            time.sleep(0.3)
        rb = (B.get("r") or {}).get("result") or {}
        ok("排队的普通消息排在打断消息之后办完", rb.get("stopReason") == "end_turn", rb)
        ok("打断消息先于普通消息办完", C.get("t", 9e9) < B.get("t", 0), "C %.0f  B %.0f" % (C.get("t", 0), B.get("t", 0)))
        tail = b.text_since(t_c)
        if not RUSH:
            ok("打断消息里带「你被打断过」的说明", "打断" in tail and "停" in tail, tail[-200:])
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
