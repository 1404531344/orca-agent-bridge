# -*- coding: utf-8 -*-
"""test_wb_local.py — 像 Orca 一样用 stdio 驱动 wb_acp.py 的本地 CDP 模式。"""
import json
import os
import tempfile
import subprocess
import sys
import threading
import time

PY = os.environ.get("WB_PY") or sys.executable
BRIDGE = r"D:\Tools\wb-agent\wb_acp.py"

sid_holder = {"sid": None}
answers = []
results = {}


def main():
    q1 = sys.argv[1] if len(sys.argv) > 1 else "只回复两个字：本地"
    q2 = sys.argv[2] if len(sys.argv) > 2 else None
    proc = subprocess.Popen([PY, BRIDGE, "--acp"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            text=True, encoding="utf-8", errors="replace", bufsize=1)

    def pump():
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                m = json.loads(line)
            except Exception:
                continue
            if m.get("id") == "new":
                sid_holder["sid"] = (m.get("result") or {}).get("sessionId")
                print("sessionId:", sid_holder["sid"])
                for c in (m.get("result") or {}).get("configOptions") or []:
                    print("  - %s(%s) %s current=%r options=%s"
                          % (c.get("name"), c.get("category"), c.get("id"),
                             c.get("currentValue"),
                             [o["value"] for o in (c.get("options") or [])][:20]))
            if m.get("method") == "session/update":
                u = (m.get("params") or {}).get("update") or {}
                if u.get("sessionUpdate") == "agent_message_chunk":
                    answers.append((u.get("content") or {}).get("text") or "")
                    print("chunk:", repr((u.get("content") or {}).get("text") or ""))
            if m.get("id") in ("prompt", "prompt2"):
                results[m["id"]] = m.get("result") or m.get("error")
                print(m["id"], "result:", results[m["id"]])

    threading.Thread(target=pump, daemon=True).start()

    def send(obj):
        proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
        proc.stdin.flush()

    def wait(key, timeout=180):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if key in results:
                return True
            if proc.poll() is not None:
                print("bridge died rc=%s" % proc.returncode)
                return False
            time.sleep(0.5)
        return False

    send({"jsonrpc": "2.0", "id": "init", "method": "initialize",
          "params": {"protocolVersion": 1, "clientCapabilities": {}}})
    send({"jsonrpc": "2.0", "id": "new", "method": "session/new",
          "params": {"cwd": os.path.join(tempfile.gettempdir(), "wb-local-test"), "mcpServers": []}})
    time.sleep(3)
    if not sid_holder["sid"]:
        print("没有拿到 sessionId")
        proc.kill()
        return 1

    t0 = time.time()
    send({"jsonrpc": "2.0", "id": "prompt", "method": "session/prompt",
          "params": {"sessionId": sid_holder["sid"],
                     "prompt": [{"type": "text", "text": q1}]}})
    wait("prompt")
    print("round1 %.1fs" % (time.time() - t0))

    if q2:
        answers.clear()
        t1 = time.time()
        send({"jsonrpc": "2.0", "id": "prompt2", "method": "session/prompt",
              "params": {"sessionId": sid_holder["sid"],
                         "prompt": [{"type": "text", "text": q2}]}})
        wait("prompt2")
        print("round2 %.1fs" % (time.time() - t1))

    time.sleep(0.5)
    proc.kill()
    print("ANSWERS:", [a for a in answers if a.strip()])
    return 0


if __name__ == "__main__":
    sys.exit(main())
