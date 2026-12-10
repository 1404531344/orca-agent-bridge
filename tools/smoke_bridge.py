# -*- coding: utf-8 -*-
"""冒烟测试：改完豆包桥 / WorkBuddy 桥后跑一遍，代替手工在 Orca 里点来点去。

    python tools\\smoke_bridge.py              # 快速：身份问答（约 15 秒，会在豆包里新建一条任务）
    python tools\\smoke_bridge.py --full       # 完整：再加「长任务 → 暂停 → 下一轮首发」回归（约 1 分钟）
    python tools\\smoke_bridge.py --bridge workbuddy

走的是 ACP 协议，和 Orca 发消息是同一条路。全部步骤不依赖 Orca 在不在运行。
注意：豆包桌面只有一个窗口，跑的时候桥会把窗口切到测试用的会话。
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = os.environ.get("DOUBAO_PYTHON") or sys.executable

BRIDGES = {
    "doubao": {
        "script": os.environ.get("DOUBAO_ACP") or r"D:\Tools\doubao-agent\doubao_acp.py",
        "status": os.environ.get("DOUBAO_DBASK") or r"D:\Tools\db\v2\dbask.py",
    },
    "workbuddy": {"script": os.environ.get("WB_ACP") or r"D:\Tools\wb-agent\wb_acp.py", "status": None},
    "qwenwork": {"script": os.environ.get("QW_ACP") or r"D:\Tools\qw-office\qw_acp.py", "status": None},
}

SOUL = ("You are 冒烟测试助手, a bot that runs in Orca. 回答尽量简短，不要提问，不要列清单。")
WELCOME = ("hi! what should i start on", "what should i start on")


class Bridge:
    """最小的 ACP 客户端：读线程按 id 把响应分发给各自的等待者，通知先攒起来。

    响应必须按 id 分发而不能几个线程共用一个队列：否则并发时一个线程会取走
    另一个线程等的那条响应，双方都等到超时（第一版就栽在这里）。
    """

    def __init__(self, script, debug=False):
        self.debug = debug
        self.err_fh = open(os.path.join(tempfile.gettempdir(), "smoke-bridge-stderr.log"), "w", encoding="utf-8") \
            if debug else subprocess.DEVNULL
        self.p = subprocess.Popen([PY, script, "--acp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=self.err_fh, text=True, encoding="utf-8", bufsize=1)
        self.results = {}          # id -> 响应
        self.events = {}           # id -> threading.Event
        self.eof = threading.Event()
        self.notes = []
        self.lock = threading.Lock()
        self.nid = 0
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        for line in self.p.stdout:
            line = line.strip()
            if not line:
                continue
            if self.debug:
                sys.stderr.write("    %s <- %s\n" % (time.strftime("%H:%M:%S"), line[:110].replace("\n", " ")))
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            if "id" in msg and "method" not in msg:
                with self.lock:
                    self.results[msg["id"]] = msg
                    ev = self.events.get(msg["id"])
                if ev:
                    ev.set()
            else:
                with self.lock:
                    self.notes.append(msg)
        self.eof.set()
        with self.lock:
            for ev in self.events.values():
                ev.set()

    def _send(self, obj):
        if self.debug:
            sys.stderr.write("    %s -> id=%s %s\n" % (time.strftime("%H:%M:%S"), obj.get("id"), obj.get("method")))
        self.p.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self.p.stdin.flush()

    def notify(self, method, params):
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def call(self, method, params, timeout=60):
        with self.lock:
            self.nid += 1
            rid = self.nid
            ev = threading.Event()
            self.events[rid] = ev
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        if not ev.wait(timeout=timeout):
            raise TimeoutError("%s 等了 %d 秒没有响应" % (method, timeout))
        with self.lock:
            msg = self.results.pop(rid, None)
            self.events.pop(rid, None)
        if msg is None:
            raise RuntimeError("桥进程提前退出（%s）" % method)
        if "error" in msg:
            raise RuntimeError("%s 返回错误：%r" % (method, msg["error"]))
        return msg.get("result") or {}

    def chunks_since(self, mark, sid):
        with self.lock:
            snap = list(self.notes[mark:])
        out = []
        for m in snap:
            if m.get("method") != "session/update":
                continue
            u = (m.get("params") or {}).get("update") or {}
            if (m.get("params") or {}).get("sessionId") not in (sid, None):
                continue
            if u.get("sessionUpdate") == "agent_message_chunk":
                out.append(((u.get("content") or {}).get("text")) or "")
        return "".join(out)

    def ask(self, sid, text, timeout=180):
        """发一句话并等这一轮结束，返回 (回答文本, 结束原因)。"""
        with self.lock:
            mark = len(self.notes)
        t0 = time.time()
        res = self.call("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": text}]},
                        timeout=timeout)
        return self.chunks_since(mark, sid).strip(), res.get("stopReason") or "", time.time() - t0

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(timeout=5)
        except Exception:
            self.p.kill()


def doubao_status(dbask):
    try:
        r = subprocess.run([PY, dbask, "--status", "--json"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=60)
        return json.loads(r.stdout or "{}")
    except Exception as e:  # noqa: BLE001
        return {"error": repr(e)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bridge", choices=sorted(BRIDGES), default="doubao")
    ap.add_argument("--agent-id", default="doubao",
                    help="常驻设定外面那个名字（智能体在 Orca 里的编号）；测豆包分身时填分身自己的，如 doubao4")
    ap.add_argument("--full", action="store_true", help="加「长任务 → 暂停 → 下一轮首发」回归（仅豆包）")
    ap.add_argument("--debug", action="store_true", help="打印每条收发消息的时间戳，桥的 stderr 另存到临时目录")
    a = ap.parse_args()
    cfg = BRIDGES[a.bridge]
    fails = []

    def check(name, ok, detail=""):
        print("  [%s] %s%s" % ("ok" if ok else "FAIL", name, ("  — " + detail) if detail else ""))
        if not ok:
            fails.append(name)

    b = Bridge(cfg["script"], debug=a.debug)
    try:
        b.call("initialize", {"protocolVersion": 1,
                              "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                                     "terminal": False}}, timeout=30)
        check("桥能启动并完成 initialize", True)

        cwd = tempfile.mkdtemp(prefix="smoke-")
        params = {"cwd": cwd, "mcpServers": []}
        if a.bridge == "doubao":
            # 和 Orca 实际发的一样：设定外面那个名字就是智能体的编号。分身的桥如果收不到设定，
            # 就算首轮问答通过，也只是因为它报的是豆包默认的身份，不代表设定生效了。
            params["_meta"] = {a.agent_id: {"systemPrompt": SOUL}}
        sid = b.call("session/new", params, timeout=60).get("sessionId")
        check("新建会话", bool(sid), sid or "")

        text, why, secs = b.ask(sid, "只回复两个字：正常")
        check("首轮问答（带常驻设定）", "正常" in text and not any(w in text.lower() for w in WELCOME),
              "%.0f 秒，%r" % (secs, text[:40].replace("\n", " ")))

        if a.full and a.bridge == "doubao":
            mark_holder = {}
            result = {}

            def long_task():
                try:
                    result["r"] = b.ask(sid, "请写一篇 3000 字的长文，介绍二十四节气，直接开始写，不要提问。", timeout=240)
                except Exception as e:  # noqa: BLE001
                    result["err"] = repr(e)

            with b.lock:
                mark_holder["m"] = len(b.notes)
            th = threading.Thread(target=long_task, daemon=True)
            th.start()
            grew = ""
            deadline = time.time() + 40
            while time.time() < deadline:
                time.sleep(1)
                grew = b.chunks_since(mark_holder["m"], sid)
                if len(grew) >= 40:
                    break
            check("长任务已开始输出", len(grew) >= 40, "暂停前已收到 %d 字" % len(grew))
            b.call("session/cancel", {"sessionId": sid}, timeout=40)
            th.join(timeout=60)
            time.sleep(4)
            s1 = doubao_status(cfg["status"])
            time.sleep(6)
            s2 = doubao_status(cfg["status"])
            grew_after = int(s2.get("answer_chars") or 0) - int(s1.get("answer_chars") or 0)
            check("暂停后豆包停笔", not th.is_alive() and grew_after <= 5 and not s2.get("busy"),
                  "取消后 6 秒内正文又涨了 %d 字" % grew_after)

            text, why, secs = b.ask(sid, "你是谁？只用一句话回答。")
            check("暂停后的下一轮：知道自己是谁", bool(text) and not any(w in text.lower() for w in WELCOME),
                  "%.0f 秒，%r" % (secs, text[:40].replace("\n", " ")))
            text, why, secs = b.ask(sid, "3 加 4 等于几？只回复数字。")
            check("暂停后的下一轮：回答正确", "7" in text, "%.0f 秒，%r" % (secs, text[:40].replace("\n", " ")))
    finally:
        b.close()

    print("结果：%s" % ("全部通过" if not fails else "未通过：" + "、".join(fails)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
