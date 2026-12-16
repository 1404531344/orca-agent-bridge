# -*- coding: utf-8 -*-
"""who_sent.py — 这条“用户消息”是主人在 Orca 窗口里打的，还是别的机器人用普通对话（agent send / bot_send）发来的？

为什么需要：Orca 的 `orca agent send` 普通对话进来时，对没有桥的机器人（dsh / DeepSeek Harness 等）来说
就是一条普通 user 消息——窗口里和主人打字一样显示在右侧、没有署名。12-16 实测：豆包发给 deepseek4.1
的「你好」被当成主人发的，回了「（来自：你）」。
Orca 的记录里其实分得清：主人打字的消息 body 里带 `typedBy: {by: host}`，agent send 发来的没有。
这个脚本读 Orca 的 journal，告诉你这条是谁发的（主人 / 哪个机器人），便于写对回复抬头。

用法：
  python D:\\Tools\\orca-env\\who_sent.py                 # 看当前会话最新一条 user 消息（会话 id 取环境变量 ORCA_AGENT_SESSION_ID）
  python D:\\Tools\\orca-env\\who_sent.py --session <id>
  python D:\\Tools\\orca-env\\who_sent.py --text "你好"   # 用给的文本在最近 20 条 user 消息里找
  python D:\\Tools\\orca-env\\who_sent.py --json          # 机器可读：{by, name, text, header, basis, session}
输出（默认）：`owner\t你` 或 `bot\t豆包` 或 `bot\t未署名机器人`；找不到记录时退出码 1。

环境变量（测试/部署可覆盖）：ORCA_DB_FILE、ORCA_SENT_LOG、DOUBAO_SENDER_MAP。
"""
import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

ORCA_DB_FILE = os.environ.get("ORCA_DB_FILE") or os.path.join(
    os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming"),
    "orca", "agent-session-domain.db")
SENT_LOG = os.environ.get("ORCA_SENT_LOG") or os.path.join(HERE, "sent-by-bot.jsonl")
if not os.path.exists(SENT_LOG):
    _alt = r"D:\Tools\doubao-agent\sent-by-bot.jsonl"
    if os.path.exists(_alt):
        SENT_LOG = _alt
SENDER_MAP = os.environ.get("DOUBAO_SENDER_MAP") or r"D:\Tools\doubao-agent\senders.json"

_LABEL_RE = re.compile(
    r"^\s*(?:[\【\[](?:加急|打断)[\】\]]\s*)?[（(]来自[:：]\s*([^）)\n]{1,40})[）)]")


def _q(s):
    return re.sub(r"\s+", "", s or "")


def _strip_label(t):
    t = (t or "").strip()
    m = _LABEL_RE.match(t)
    if not m:
        return t
    rest = t[m.end():]
    return rest.lstrip("\n\r ").strip() if rest.strip() else ""


def _label_name(t):
    m = _LABEL_RE.match((t or "").strip())
    return m.group(1).strip() if m else ""


def _names():
    try:
        with open(SENDER_MAP, encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _name_of(sid, names=None):
    sid = str(sid or "").replace("orca_session_id:", "").strip().lower()
    if not sid:
        return ""
    names = names if names is not None else _names()
    return names.get(sid) or ("机器人 " + sid[:8])


def latest_user_item(session_id, want_text=None, limit=20):
    """读 Orca journal 里本会话最近的 user 消息，返回 (text, typed_by, observed_at)；找不到 None。"""
    if not session_id or not os.path.exists(ORCA_DB_FILE):
        return None
    try:
        con = sqlite3.connect("file:%s?mode=ro" % ORCA_DB_FILE.replace("\\", "/"), uri=True, timeout=2)
        try:
            rows = con.execute(
                "select sequence, payload_json from journal_items where session_id=? and message_role='user' "
                "order by sequence desc limit ?", (session_id, limit)).fetchall()
        finally:
            con.close()
    except Exception:
        return None
    q = _q(want_text) if want_text else ""
    for _seq, p in rows:
        try:
            j = json.loads(p or "{}")
        except Exception:
            continue
        body = j.get("body") if isinstance(j, dict) and isinstance(j.get("body"), dict) else {}
        text = "".join(b.get("text") or "" for b in (body.get("blocks") or []) if isinstance(b, dict))
        if q:
            t = _q(text)
            if len(q) < 8:
                if t != q and _q(_strip_label(text)) != q:
                    continue
            elif not (t == q or q in t or t in q):
                continue
        typed = body.get("typedBy")
        return text, bool(typed), j.get("observedAt") or 0
    return None


def from_sent_log(text, session_id):
    """bot_send.py 会记一笔 {t,to,text,from}；按收件人 + 正文（去掉首行署名后）对。"""
    try:
        with open(SENT_LOG, encoding="utf-8") as fh:
            lines = fh.readlines()[-500:]
    except OSError:
        return ""
    me = session_id.replace("orca_session_id:", "").strip().lower()
    qt = _q(_strip_label(text))
    qraw = _q(text)
    for line in reversed(lines):
        try:
            r = json.loads(line)
        except Exception:
            continue
        if str(r.get("to") or "").strip().lower() != me:
            continue
        rt = _q(_strip_label(r.get("text") or ""))
        if not rt:
            continue
        if len(rt) < 8:
            if rt != qt and rt != qraw:
                continue
        elif not (rt == qt or rt in qt or qt in rt or rt in qraw):
            continue
        name = str(r.get("from") or "").strip()
        if name and name != "机器人":
            return name
    return ""


def from_echo(text, session_id, observed_at, names=None, span_ms=1800_000):
    """到别的会话的回答里找发消息回执（`消息内容：…` + 我的会话编号）→ 发件人名字。"""
    if not session_id or not os.path.exists(ORCA_DB_FILE):
        return ""
    q = _q(text)
    if len(q) < 2:
        return ""
    try:
        con = sqlite3.connect("file:%s?mode=ro" % ORCA_DB_FILE.replace("\\", "/"), uri=True, timeout=2)
        try:
            rows = con.execute(
                "select session_id, payload_json from journal_items where message_role='assistant' "
                "and session_id<>? order by rowid desc limit 800", (session_id,)).fetchall()
        finally:
            con.close()
    except Exception:
        return ""
    names = names if names is not None else _names()
    sid_short = session_id[:8].lower()
    now_ms = int(time.time() * 1000)
    ref = observed_at or now_ms
    loose = ""
    for other, p in rows:
        if sid_short not in (p or "").lower() and session_id.lower() not in (p or "").lower():
            continue
        try:
            j = json.loads(p)
        except Exception:
            continue
        at = j.get("observedAt") or 0
        if at and ref and abs(at - ref) > span_ms:
            continue
        body = j.get("body") if isinstance(j.get("body"), dict) else {}
        t = "".join(b.get("text") or "" for b in (body.get("blocks") or []) if isinstance(b, dict))
        nt = _q(t)
        if len(q) < 8:
            if re.search(r"消息内容[:：]" + re.escape(q) + r"(?:\n|$)", t):
                return _name_of(other, names)
            if not loose and q in nt:
                loose = _name_of(other, names)
        else:
            if nt.find(q[:40]) >= 0:
                return _name_of(other, names)
    return loose


def classify(session_id, want_text=None):
    got = latest_user_item(session_id, want_text)
    if not got:
        return None
    text, typed, observed_at = got
    if typed:
        return {"by": "owner", "name": "你", "text": text, "observed_at": observed_at, "basis": "typedBy"}
    # 机器人用普通对话 / bot_send 发来的
    name = _label_name(text)
    basis = "label"
    if not name:
        name = from_sent_log(text, session_id)
        basis = "sent-log"
    if not name:
        name = from_echo(text, session_id, observed_at)
        basis = "echo" if name else "unknown"
    if not name:
        name = "未署名机器人"
    return {"by": "bot", "name": name, "text": text, "observed_at": observed_at, "basis": basis}


def _orca_exe():
    c = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "orca", "resources", "bin", "orca.exe")
    return c if os.path.isfile(c) else "orca"


def _orca_json(args, timeout=25):
    """调 orca 命令行并解析 JSON（剥掉前面偶发的 crashpad 噪声行）。失败返回 {}。"""
    try:
        p = subprocess.run([_orca_exe()] + args, capture_output=True, timeout=timeout)
        raw = (p.stdout or b"").decode("utf-8", "replace")
    except Exception:
        return {}
    i, j = raw.find("{"), raw.rfind("}")
    if i < 0 or j <= i:
        return {}
    try:
        return json.loads(raw[i:j + 1])
    except Exception:
        return {}


def self_paused(session_id):
    """这个会话对应的机器人现在是不是「暂停」状态（orca bot list 的 paused）。
    规则与 agent_state.py 一致：会话标题等于某个已暂停机器人的名字，或它那个 agent 的机器人全都暂停了。
    返回 True / False；Orca 没开或查不到返回 None。"""
    sid = (session_id or "").replace("orca_session_id:", "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", sid):
        return None
    bots = (_orca_json(["bot", "list", "--json"]).get("result") or {}).get("bots") or []
    agents = (_orca_json(["agent", "list", "--json"]).get("result") or {}).get("agents") or []
    if not bots and not agents:
        return None
    paused_names = set(str(b.get("name") or "") for b in bots if isinstance(b, dict) and b.get("paused"))
    by_agent = {}
    for b in bots:
        if not isinstance(b, dict):
            continue
        a = str(b.get("agent") or "")
        by_agent.setdefault(a, [0, 0])
        by_agent[a][0 if b.get("paused") else 1] += 1
    agent_paused = set(a for a, (p, n) in by_agent.items() if p > 0 and n == 0)
    for a in agents:
        if str(a.get("orcaSessionId") or "").strip().lower() == sid:
            return bool(str(a.get("title") or "") in paused_names or str(a.get("agent") or "") in agent_paused)
    return None


def suggest_header(info):
    text = (info.get("text") or "").strip()
    if info.get("by") == "owner":
        return "（来自：你）"
    head_name = info.get("name") or "未署名机器人"
    m = _LABEL_RE.match(text)
    body = _strip_label(text)
    body = re.sub(r"\s+", " ", body).strip()
    lead = "说" if body else ""
    short = body[:24] + ("…" if len(body) > 24 else "")
    if head_name == "未署名机器人":
        head_name = "机器人"
    return ("（来自：%s｜%s：%s）" % (head_name, lead, short)) if body else ("（来自：%s）" % head_name)


def main(argv=None):
    ap = argparse.ArgumentParser(description="这条 user 消息是主人打的还是机器人（agent send / bot_send）发的？")
    ap.add_argument("--session", default=os.environ.get("ORCA_AGENT_SESSION_ID", "").replace("orca_session_id:", "").strip())
    ap.add_argument("--text", default="")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    sid = (a.session or "").replace("orca_session_id:", "").strip().lower()
    if not sid:
        sys.stderr.write("[who_sent] 没有会话 id：设 ORCA_AGENT_SESSION_ID 或加 --session\n")
        return 2
    info = classify(sid, a.text or None)
    if not info:
        sys.stderr.write("[who_sent] 在 Orca 记录里没找到 %s 的 user 消息（Orca 没开/还没写进库？）\n" % sid[:8])
        return 1
    info["session"] = sid
    info["header"] = suggest_header(info)
    info["self_paused"] = self_paused(sid)
    if a.json:
        print(json.dumps(info, ensure_ascii=False))
    else:
        print("%s\t%s\t%s" % (info["by"], info["name"], info["header"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
