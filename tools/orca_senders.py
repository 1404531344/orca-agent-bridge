# -*- coding: utf-8 -*-
"""orca_senders.py — 生成「会话编号 → 机器人名字」的对照文件。

桥在每条回答的最前面写「（来自：某某）」。Orca 送来的机器人邮件里，发件人写的是会话编号
（ORCA_SESSION_ID:xxxx-…），不是名字，所以要有这份对照。

用法：python tools\\orca_senders.py          重新生成并显示对照表
      python tools\\orca_senders.py --check  只显示现在用的是哪份文件、里面有什么

什么时候要重跑：在 Orca 里新建、删除、改名机器人以后。`deploy_doubao.py` 部署完也会自动跑一次。
查不到的编号，桥会显示成「机器人 编号前 8 位」，不影响收发消息。

2026-12-15 起自动：三处桥（doubao_acp / wb_acp / qw_acp）查到对照表里没有的编号时，
会自动调这里的 refresh() 向 Orca 现要一份最新表并写回，不用再手动重跑；手动重跑也仍然可以。
"""
import json
import os
import subprocess
import sys
import threading
import time

OUT = os.environ.get("DOUBAO_SENDER_MAP") or r"D:\Tools\doubao-agent\senders.json"
# 机器人用「普通对话」方式发出去的消息（没有邮件头），发出之前在这里记一笔，
# 收消息的桥据此在回答上方写明是谁发的。记不到的，桥只能当作主人发来的。
SENT_LOG = os.environ.get("ORCA_SENT_LOG") or os.path.join(os.path.dirname(OUT), "sent-by-bot.jsonl")


def name_of(session_id, names=None):
    """会话编号 → 机器人名字；对照表里没有的显示「机器人 编号前 8 位」。"""
    sid = str(session_id or "").replace("orca_session_id:", "").strip().lower()
    if not sid:
        return ""
    if names is None:
        try:
            with open(OUT, encoding="utf-8") as fh:
                names = json.load(fh)
        except Exception:
            names = {}
    return names.get(sid) or ("机器人 " + sid[:8])


def note_sent(to, text, sender):
    """机器人以普通对话方式发消息之前调用：记下发给谁、发了什么、是谁发的。失败不影响发送。"""
    try:
        os.makedirs(os.path.dirname(SENT_LOG), exist_ok=True)
        rec = {"t": time.time(), "to": str(to or "").replace("orca_session_id:", "").strip().lower(),
               "text": str(text or "")[:4000], "from": str(sender or "")[:40]}
        with open(SENT_LOG, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return True
    except Exception:
        return False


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
        if title.lower() == "home":
            # 标题是「Home」的，是已经删掉的机器人留下的空对话，不算机器人
            continue
        name = title or str(it.get("workspace") or "").strip()
        if name:
            # 同一个机器人有多个对话时，保留先有的名字；没有的才补上
            out.setdefault(sid, name)
    return out


_REFRESH_LOCK = threading.Lock()
_last_refresh_at = [0.0]


def refresh(names=None, path=None, min_interval=30.0, force=False):
    """向 Orca 现要一份最新的「会话编号 → 机器人名字」表，合并写回对照文件，返回合并后的表。

    给桥用：收到某条机器人消息、它的会话编号在对照表里查不到时当场刷新一次，
    新建/删除/改名机器人后不用等谁手动重跑脚本。
    - names：调用方手里现有的表（会并进去）；不传就读 path。
    - path：对照文件路径；默认 OUT（也认环境变量 DOUBAO_SENDER_MAP）。
    - min_interval：同一个进程里两次 refresh 至少隔这么久（秒）；force=True 例外。
    - Orca 没在运行、或没列到任何机器人时，不改文件，原样返回现有的表（可能是空 dict）。
    """
    target = path or OUT
    now = time.time()
    with _REFRESH_LOCK:
        if not force and now - _last_refresh_at[0] < min_interval:
            return dict(names) if names else {}
        _last_refresh_at[0] = now
        try:
            fresh = build() or {}
        except Exception:
            fresh = {}
        if not fresh:
            return dict(names) if names else {}
        merged = {}
        try:
            with open(target, encoding="utf-8") as fh:
                old = json.load(fh)
            if isinstance(old, dict):
                merged.update(old)
        except Exception:
            pass
        if names:
            merged.update(names)
        merged.update(fresh)          # 最新的 Orca 名字优先（改名后立刻生效）
        try:
            os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
            tmp = "%s.%d.tmp" % (target, os.getpid())
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(merged, fh, ensure_ascii=False, indent=1)
            os.replace(tmp, target)
        except Exception:
            pass
        return merged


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
    if not data:
        # 12-14：Orca 没在运行时列表是空的，原来会把已有的对照表清成空的，回答上方的发件人名字就全查不到。
        # 列表为空时保留原来那份，不清空。
        try:
            with open(OUT, encoding="utf-8") as fh:
                old = json.load(fh)
        except Exception:
            old = {}
        if old:
            print("这次没有列到机器人（Orca 没在运行？），保留原来的 %s（%d 条），没有覆盖" % (OUT, len(old)))
            return 1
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
