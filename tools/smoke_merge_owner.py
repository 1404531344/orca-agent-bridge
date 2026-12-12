# -*- coding: utf-8 -*-
"""smoke_merge_owner.py — 实测桥的两项：排队的普通消息并成一轮；主人直接打字的消息排最前。

同一个会话连发四条：
  A 普通邮件（长任务，占住这一轮）→ B、C 两封普通邮件（应排队并成一轮）→ D 不带任何标记的短消息（应排在 B、C 前面）。
预期：D 先办完；随后 B、C 合成一轮办完，两条的回执几乎同时到。

用法：python smoke_merge_owner.py --bridge <doubao_acp.py> [--meta doubao] [--log 桥日志路径]
退出码 0 = 全过。会新开一个豆包对话，用完即关，不碰 Orca 里正在用的会话。
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

BRIDGE = LOG = None
META = "doubao"
for i, a in enumerate(sys.argv):
    if a == "--bridge" and i + 1 < len(sys.argv):
        BRIDGE = os.path.abspath(sys.argv[i + 1])
    if a == "--meta" and i + 1 < len(sys.argv):
        META = sys.argv[i + 1]
    if a == "--log" and i + 1 < len(sys.argv):
        LOG = os.path.abspath(sys.argv[i + 1])
if not BRIDGE:
    print("缺 --bridge")
    sys.exit(2)
if not LOG:
    LOG = r"D:\Tools\doubao-agent\bridge.log"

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
        with self.lock:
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


def log_lines(pid, start):
    """这个桥进程在日志里新写的行（日志是几个进程共用的，按进程号筛）。"""
    try:
        with open(LOG, "r", encoding="utf-8", errors="replace") as f:
            lines = f.read().split("\n")[start:]
    except Exception as e:
        return ["（日志读不了：%r）" % (e,)]
    return [ln for ln in lines if ("pid=%d " % pid) in ln]


def main():
    global LOG
    fails = []

    def ok(name, cond, detail=""):
        print(("  PASS  " if cond else "  FAIL  ") + name + ("" if cond else "  " + str(detail)[:300]), flush=True)
        if not cond:
            fails.append(name)

    b = Bridge()
    time.sleep(2)                                # 桥启动时会先清空日志，等它清完再记起点
    log_start = 0
    try:
        with open(LOG, "r", encoding="utf-8", errors="replace") as f:
            log_start = sum(1 for _ in f)          # 只看这次测试新写的日志行
    except Exception:
        pass
    try:
        b.call("initialize", {"protocolVersion": 1, "clientCapabilities": {}}, 30)
        r = b.call("session/new", {"cwd": tempfile.mkdtemp(prefix="bridge_smoke_"),   # 设定文件落在临时目录，不落进当前目录
                                   "_meta": {META: {"systemPrompt": SOUL}}}, 120)
        sid = ((r or {}).get("result") or {}).get("sessionId")
        ok("session/new", bool(sid), r)
        if not sid:
            return 1

        def async_say(text):
            out = {}
            rid_holder = {}

            def run():
                rid = b.call("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": text}]})
                rid_holder["rid"] = rid
                out["r"] = b.wait(rid, 600)
                out["t"] = time.time()
            threading.Thread(target=run, daemon=True).start()
            return out, rid_holder

        def mail(subject, body):
            """机器人邮件的格式：桥只认标题行最前面的标记；这里不带标记，就是普通消息。"""
            return "──── From: 测试员 (status) ────\nSubject: %s\n%s" % (subject, body)

        A, _ = async_say(mail("桥接测试-长任务", "【桥接测试-长任务】用中文写一篇不少于 3000 字的长文，题目《一座小城的二十四小时》，分十二节，每节不少于 250 字。直接在对话里输出全文，不要写文件，不要省略，不要反问。"))
        time.sleep(10)
        ok("长任务还在写（10 秒内没交稿）", "r" not in A)

        t_b = time.time()
        B, rb = async_say(mail("桥接测试-普通一", "【桥接测试-普通一】只回复一个字：乙"))
        time.sleep(1)
        C, rc = async_say(mail("桥接测试-普通二", "【桥接测试-普通二】只回复一个字：丙"))
        time.sleep(1)
        t_d = time.time()
        D, rd = async_say("只回复一个字：丁")          # 不带任何标记：应当按主人的消息排到前面

        for name, o in (("A", A), ("B", B), ("C", C), ("D", D)):
            t0 = time.time()
            while time.time() - t0 < 600 and "r" not in o:
                time.sleep(0.3)
            ok("%s 已办完" % name, ((o.get("r") or {}).get("result") or {}).get("stopReason") == "end_turn", o.get("r"))

        time.sleep(2)
        lines = []
        for _ in range(10):
            lines = log_lines(b.p.pid, log_start)
            if any("并进这一轮" in ln for ln in lines):
                break
            time.sleep(1)
        ok("日志：认出主人直接发来的消息", any("主人直接发来的消息" in ln for ln in lines), lines[-6:])
        ok("日志：两条排队的普通消息并成一轮", any("条消息并进这一轮" in ln for ln in lines), lines[-6:])

        ok("主人的消息先于排队的两条普通消息办完", D.get("t", 9e9) < min(B.get("t", 0), C.get("t", 0)),
           "D %.1f  B %.1f  C %.1f" % (D.get("t", 0), B.get("t", 0), C.get("t", 0)))
        ok("并成一轮的两条几乎同时回执（相差不到 5 秒）", abs(B.get("t", 0) - C.get("t", 0)) < 5,
           "B %.1f  C %.1f" % (B.get("t", 0), C.get("t", 0)))
        tail = b.text_since(t_d)
        ok("回答里有主人的那一条（丁）", "丁" in tail, tail[-200:])
        ok("回答里有并进来的两条（乙、丙）", "乙" in tail and "丙" in tail, tail[-200:])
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
