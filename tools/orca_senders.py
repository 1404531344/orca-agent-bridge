# -*- coding: utf-8 -*-
"""orca_senders.py — 生成「会话编号 → 机器人名字」的对照文件。

桥在每条回答的最前面写「（来自：某某）」。Orca 送来的机器人邮件里，发件人写的是会话编号
（ORCA_SESSION_ID:xxxx-…），不是名字，所以要有这份对照。

用法：python tools\\orca_senders.py          重新生成并显示对照表
      python tools\\orca_senders.py --check  只显示现在用的是哪份文件、里面有什么

什么时候要重跑：在 Orca 里新建、删除、改名机器人以后。`deploy_doubao.py` 部署完也会自动跑一次。
查不到的编号，桥会显示成「机器人 编号前 8 位」，不影响收发消息。
"""
import json
import os
import subprocess
import sys

OUT = os.environ.get("DOUBAO_SENDER_MAP") or r"D:\Tools\doubao-agent\senders.json"


def find_orca():
    p = os.path.join(os.environ.get("LOCALAPPDATA") or "", "Programs", "orca", "resources", "bin", "orca.exe")
    return p if os.path.isfile(p) else "orca"


def call(args):
    env = dict(os.environ)
    env.pop("ELECTRON_RUN_AS_NODE", None)       # 带着这个变量 orca.exe 不会按命令行方式工作
    raw = subprocess.run([find_orca()] + args, capture_output=True, timeout=60, env=env)
    text = raw.stdout.decode("utf-8", "ignore")
    i = text.find("{")                          # 输出前面可能混进 crashpad 的报错行
    if i < 0:
        raise RuntimeError("Orca 命令行没有返回内容")
    doc, _ = json.JSONDecoder().raw_decode(text[i:])
    return doc.get("result")


def build():
    res = call(["agent", "list", "--json"])
    items = res if isinstance(res, list) else (
        (res or {}).get("agents") or (res or {}).get("sessions") or (res or {}).get("items") or [])
    out = {}
    for it in items:
        sid = str(it.get("orcaSessionId") or "").strip().lower()
        if not sid:
            continue
        title = str(it.get("title") or "").strip()
        name = title if title and title.lower() != "home" else str(it.get("workspace") or "").strip()
        if name:
            # 同一个机器人有多个对话时，保留先有的名字；没有的才补上
            out.setdefault(sid, name)
    return out


def main(argv):
    if "--check" in argv:
        try:
            with open(OUT, encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception as e:
            print("读不到对照文件 %s：%r" % (OUT, e))
            return 1
        print("对照文件：" + OUT)
        for k, v in data.items():
            print("  %s  →  %s" % (k, v))
        return 0
    data = build()
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, OUT)
    print("已生成 %s，共 %d 条：" % (OUT, len(data)))
    for k, v in data.items():
        print("  %s  →  %s" % (k, v))
    return 0 if data else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
