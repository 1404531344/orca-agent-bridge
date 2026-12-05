# -*- coding: utf-8 -*-
"""自测：桥上报的 currentValue 是不是豆包的真实值，以及 set_config_option 是否真的切模型。

不发消息到豆包对话里，只开/关模型浮层。
"""
import json
import subprocess
import sys
import time

PY = r"C:\Users\fz\AppData\Local\Programs\Python\Python312\python.exe"
BRIDGE = r"D:\Tools\doubao-agent\doubao_acp.py"


def main():
    p = subprocess.Popen([PY, BRIDGE, "--acp"], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         text=True, encoding="utf-8", bufsize=1)

    def send(obj):
        p.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
        p.stdin.flush()

    def recv():
        line = p.stdout.readline()
        return json.loads(line) if line.strip() else None

    send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1}})
    print("initialize ->", bool(recv()))

    send({"jsonrpc": "2.0", "id": 2, "method": "session/new",
          "params": {"cwd": ".", "mcpServers": []}})
    r = recv()
    opts = (r or {}).get("result", {}).get("configOptions") or []
    for o in opts:
        print("  option %-8s category=%-13s current=%r (%d 项)"
              % (o.get("id"), o.get("category"), o.get("currentValue"), len(o.get("options") or [])))
    sid = (r or {}).get("result", {}).get("sessionId")

    for rid, model in ((3, "DeepSeek V4 Pro"), (4, "MiniMax M4")):
        send({"jsonrpc": "2.0", "id": rid, "method": "session/set_config_option",
              "params": {"configId": "model", "sessionId": sid, "value": model}})
        t0 = time.time()
        r = recv()
        got = [o for o in (r or {}).get("result", {}).get("configOptions") or []
               if o.get("id") == "model"]
        print("  set model=%-16r -> %.1fs reported=%r"
              % (model, time.time() - t0, got[0].get("currentValue") if got else None))

    send({"jsonrpc": "2.0", "id": 9, "method": "session/cancel", "params": {"sessionId": sid}})
    try:
        recv()
    except Exception:
        pass
    p.stdin.close()
    try:
        p.wait(timeout=5)
    except Exception:
        p.kill()


if __name__ == "__main__":
    sys.exit(main())
