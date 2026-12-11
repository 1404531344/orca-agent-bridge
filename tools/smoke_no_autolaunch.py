# -*- coding: utf-8 -*-
"""smoke_no_autolaunch.py — 千问办公的桥：Orca 打开时恢复会话，不该把应用启动起来。

做法：起一个新的千问桥进程，照 Orca 打开时的顺序发 initialize → session/load →
set_config_option → set_model，然后看千问办公有没有被启动、桥有没有正常回话。
不往千问办公里发任何消息。前提：千问办公事先没开。

用法：python tools/smoke_no_autolaunch.py [--bridge <qw_acp.py 路径>]
退出码 0 = 全过。
"""
import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRIDGE = os.path.join(HERE, "qwenwork", "qw_acp.py")
for i, a in enumerate(sys.argv):
    if a == "--bridge" and i + 1 < len(sys.argv):
        BRIDGE = os.path.abspath(sys.argv[i + 1])
APP = "QwenWorkCN.exe"


def app_running():
    r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq " + APP, "/NH"], capture_output=True,
                       text=True, encoding="gbk", errors="replace", timeout=20)
    return APP.lower() in (r.stdout or "").lower()


class Bridge:
    def __init__(self):
        self.p = subprocess.Popen([sys.executable, BRIDGE, "--acp"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  text=True, encoding="utf-8", errors="replace", bufsize=1)
        self.n = 0
        self.results = {}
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

    def send(self, o):
        self.p.stdin.write(json.dumps(o, ensure_ascii=False) + "\n")
        self.p.stdin.flush()

    def call(self, method, params, wait=60):
        with self.lock:
            self.n += 1
            rid = self.n
        self.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        t0 = time.time()
        while time.time() - t0 < wait:
            with self.lock:
                if rid in self.results:
                    return self.results[rid]
            time.sleep(0.2)
        return None

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(20)
        except Exception:
            self.p.kill()


def main():
    fails = []

    def ok(name, cond, detail=""):
        print(("  PASS  " if cond else "  FAIL  ") + name + ("" if cond else "  " + str(detail)[:300]), flush=True)
        if not cond:
            fails.append(name)

    if app_running():
        print("千问办公已经开着，这个测试要在它没开时做")
        return 2
    b = Bridge()
    try:
        ok("initialize", bool(b.call("initialize", {"protocolVersion": 1, "clientCapabilities": {}})))
        cwd = os.path.join(os.environ["USERPROFILE"], ".orca", "bots", "bot-44")
        r = b.call("session/load", {"sessionId": "qw-smoke-no-launch", "cwd": cwd, "mcpServers": []}) or {}
        opts = (r.get("result") or {}).get("configOptions") or []
        ok("session/load 有回话（带模型下拉）", isinstance(opts, list) and len(opts) >= 2, r)
        t0 = time.time()
        while time.time() - t0 < 8 and not app_running():
            time.sleep(0.5)
        ok("session/load 之后千问办公没有被启动", not app_running())
        sid = "qw-smoke-no-launch"
        ok("set_config_option 有回话",
           "error" not in (b.call("session/set_config_option", {"configId": "mode", "sessionId": sid, "value": "fullAccess"}) or {}))
        ok("set_model 有回话",
           "error" not in (b.call("session/set_model", {"sessionId": sid, "modelId": "标准"}) or {}))
        t0 = time.time()
        while time.time() - t0 < 8 and not app_running():
            time.sleep(0.5)
        ok("切模型之后千问办公仍然没有被启动", not app_running())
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
