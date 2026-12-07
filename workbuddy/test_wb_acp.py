# -*- coding: utf-8 -*-
"""自测：像 Orca 那样用 stdio 驱动 codebuddy.exe（wb_acp.py）。"""
import json
import os
import subprocess
import sys
import threading
import time

EXE = os.environ.get("CODEBUDDY_EXE") or os.path.join(
    os.path.expanduser("~"), "AppData", "Roaming", "npm", "codebuddy.exe")


def main():
    q = sys.argv[1] if len(sys.argv) > 1 else ""
    p = subprocess.Popen([EXE, "--acp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True, encoding="utf-8", bufsize=1)
    replies = {}
    notes = []
    done = threading.Event()

    def reader():
        for line in p.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                m = json.loads(line)
            except Exception:
                print("  (非 JSON) %s" % line[:160])
                continue
            if m.get("method") == "session/update":
                u = (m.get("params") or {}).get("update") or {}
                su = u.get("sessionUpdate")
                if su == "agent_message_chunk":
                    print("  <chunk> %r" % ((u.get("content") or {}).get("text") or "")[:120])
                else:
                    print("  <%s>" % su)
                notes.append(m)
            elif "id" in m:
                replies[m["id"]] = m
                print("  <reply id=%s> %s" % (m["id"], json.dumps(m, ensure_ascii=False)[:260]))
                if m["id"] == 3:
                    done.set()
            else:
                print("  <%s>" % (m.get("method") or "?"))

    threading.Thread(target=reader, daemon=True).start()

    def send(o):
        p.stdin.write(json.dumps(o, ensure_ascii=False) + "\n")
        p.stdin.flush()

    t0 = time.time()
    send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
          "params": {"protocolVersion": 1, "clientCapabilities": {}}})
    for _ in range(120):
        if 1 in replies:
            break
        time.sleep(0.5)
    print("initialize %.1fs -> %s" % (time.time() - t0, "ok" if 1 in replies else "TIMEOUT"))

    send({"jsonrpc": "2.0", "id": 2, "method": "session/new",
          "params": {"cwd": ".", "mcpServers": []}})
    for _ in range(120):
        if 2 in replies:
            break
        time.sleep(0.5)
    r2 = replies.get(2, {}).get("result", {})
    print("session/new %.1fs sid=%s" % (time.time() - t0, r2.get("sessionId")))
    for o in r2.get("configOptions") or []:
        print("   option %-14s category=%-14s current=%r n=%d"
              % (o.get("id"), o.get("category"), o.get("currentValue"), len(o.get("options") or [])))

    sid = r2.get("sessionId")
    if q and sid:
        send({"jsonrpc": "2.0", "id": 3, "method": "session/prompt",
              "params": {"sessionId": sid, "prompt": [{"type": "text", "text": q}]}})
        done.wait(timeout=180)
        print("prompt %.1fs" % (time.time() - t0))

    p.stdin.close()
    try:
        p.wait(timeout=8)
    except Exception:
        p.kill()
    print("exit code", p.returncode)


if __name__ == "__main__":
    sys.exit(main())
