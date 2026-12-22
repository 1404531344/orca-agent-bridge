# -*- coding: utf-8 -*-
"""bridge/orca_mail.py — 三座桥（豆包 / 千问办公 / WorkBuddy）一字不差的 Orca 协作函数。

2026-12-23 由去重脚本从三份 *_acp.py 抽出：这些函数在三份里函数体完全相同，依赖的常量也相同，
所以只留这一份。按文件不同的东西（路径、日志函数）不在这里，仍在各桥里。
以后改这里的任何函数，三座桥同时生效；要加只属于某一座桥的逻辑，加在那一座桥里，别加在这里。
"""
import json
import os
import re
import time
import uuid


_MERGE_DETAIL_MAX = 2000

_MAIL_TAG_RE = re.compile(r"──── From:[^\n]*?\(\s*([a-z_]+)\s*\)[^\n]*?────")

_MAIL_SUBJ_RE = re.compile(r"(?m)^[ \t]*Subject:[ \t]*(.+?)[ \t]*$")

_LABEL_START_RE = re.compile(r"^[（(]来自[:：]([^）)\n]{1,30})[）)]")

_MAIL_KIND = {"status": "回信", "question": "提问", "handoff": "派单", "escalation": "求救",
              "result": "交结果", "report": "报告"}

_WIN_PATH = r"[A-Za-z]:\\[^\s\"'`<>|，。；、）]*"

_PUNCT = r'!"#$%&\'()*+,\-./:;<=>?@\[\]^_`{|}~'

_path_seen = {}

_ORCA_RUNTIME_JSON = os.environ.get(
    "ORCA_RUNTIME_JSON",
    os.path.join(os.environ.get("APPDATA", r"C:\Users\fz\AppData\Roaming"), "orca", "orca-runtime.json"))

_REVIEW_FRAGS = ("该内容涉嫌违反", "请长按本条消息后点击", "反馈与举报", "若有误判", "进行反馈",
                "豆包使用规范", "使用规范")

_REVIEW_LABEL_RE = re.compile(r"[（(]来自[:：][^）)\n]{0,40}[）)]")

_LABEL_RE = re.compile(
    r"^\s*(?:[\【\[](?:加急|打断)[\】\]]\s*)?[（(]来自[:：]\s*([^）)\n]{1,30})[）)]")

ORCA_DB_FILE = os.environ.get("ORCA_DB_FILE") or os.path.join(
    os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming"),
    "orca", "agent-session-domain.db")


def _pid_alive(pid) -> bool:
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, int(pid))      # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259
        finally:
            k.CloseHandle(h)
    except Exception:
        return False


def _short(text, limit):
    """压成一行并截短：超过 limit 个字时，尽量断在标点处，末尾加「…」。"""
    t = re.sub(r"\s+", " ", (text or "").strip())
    if len(t) <= limit:
        return t
    cut = t[:limit]
    last = None
    for mm in re.finditer(r"[，。；、！？,;!?]", cut[8:]):
        last = mm
    if last:
        return cut[:8 + last.start()] + "…"
    return cut.rstrip("，、；,; ") + "…"


def _digest_parts(name, text):
    """一条收到的消息 → (抬头, 开头那句话的前缀, 开头那句话, 正文)。纯函数，有测试覆盖。

    抬头   ：「来自：豆包分身｜回信 #328「遗忘之穴进洞崩…」」
    前缀   ：对方是在提问就写「问」，其它写「说」
    开头   ：正文第一句，最多 50 个字
    正文   ：去掉邮件头（From / Subject 行）和邮件工具自动加的固定说明以后的原文
    """
    t = (text or "").replace("\r\n", "\n")
    lines = t.split("\n")
    want = (name or "").strip()
    mt = _MAIL_TAG_RE.search(t)
    tag = (mt.group(1).lower() if mt else "")
    ms = _MAIL_SUBJ_RE.search(t)
    subj = (ms.group(1).strip() if ms else "")
    label_at, rest = -1, ""
    for i, ln in enumerate(lines[:8]):
        mm = _LABEL_START_RE.match(ln.strip())
        if mm:
            if not want:
                want = mm.group(1).strip()
            label_at, rest = i, ln.strip()[len(mm.group(0)):].strip()
            break
    start = 0
    if mt:
        start = [k for k, ln in enumerate(lines) if "──── From:" in ln][0] + 1
    if label_at >= start:
        start = label_at + 1
    kept = [rest] if rest else []
    for ln in lines[start:]:
        s = ln.strip()
        if s.startswith("[Reply:") or s.startswith("[Agent mail") or s.startswith("────"):
            break
        if s.startswith("Subject:"):
            continue
        kept.append(ln)
    body = "\n".join(kept).strip()
    replied = False
    while True:
        mm = re.match(r"^(?:Re|RE|回复|答复|回答)\s*[:：]\s*", subj)
        if not mm:
            break
        replied, subj = True, subj[mm.end():].strip()
    subj = re.sub(r"^(?:[\【\[][^\】\]]{1,12}[\】\]]\s*)+", "", subj).strip()
    task = ""
    for src in (subj, body):
        mm = re.search(r"#\d{2,6}", src or "")
        if mm:
            task = mm.group(0)
            break
    kind = ("回信" if replied else _MAIL_KIND.get(tag, tag or ""))
    parts = ["来自：" + (want or "未署名")]
    if kind:
        parts.append(kind + (" " + task if task else ""))
    if subj:
        parts.append("「%s」" % _short(subj, 30))
    lead = "问" if (tag == "question" and not replied) else "说"
    return "｜".join(parts), lead, _short(body, 50), body


def _incoming_line(name, text):
    """回答最前面的那一行：谁发来的、是回信还是提问、关于哪个任务、开头说了什么。主人自己打字的照旧写「你」。"""
    if (name or "").strip() == "你":
        return "（来自：你）"
    head, lead, said, _body = _digest_parts(name, text)
    return ("（%s｜%s：%s）" % (head, lead, said)) if said else ("（%s）" % head)


def _merge_details(named):
    """并进这一轮的几条消息 → 回答里的折叠块。named：[(发件人的名字, 消息原文)]，名字可以是空。
    纯函数，有测试覆盖。"""
    parts = ["<summary>并进这一轮的 %d 条消息（点开看原文）</summary>" % len(named)]
    for i, item in enumerate(named):
        name, text = (item if isinstance(item, (tuple, list)) else ("", item))
        head, _lead, _said, body = _digest_parts(name, text)
        if len(body) > _MERGE_DETAIL_MAX:
            body = body[:_MERGE_DETAIL_MAX] + "\n…（后面还有 %d 字，这里没有显示）" % (len(body) - _MERGE_DETAIL_MAX)
        for tag in ("</details", "<details", "</summary", "<summary"):
            body = re.sub(re.escape(tag), tag[0] + "\u200b" + tag[1:], body, flags=re.I)
        parts.append("**第 %d 条 · %s**\n\n%s" % (i + 1, head, body or "（空）"))
    return "\n\n<details>\n" + parts[0] + "\n\n" + "\n\n".join(parts[1:]) + "\n\n</details>\n\n"


def _path_exists(path):
    if not path or path.startswith("\\\\"):
        return False
    try:
        now = time.time()
        hit = _path_seen.get(path)
        if hit and now - hit[0] < 60:
            return hit[1]
        yes = os.path.exists(path)
        if len(_path_seen) > 5000:
            _path_seen.clear()
        _path_seen[path] = (now, yes)
        return yes
    except Exception:
        return False


def _md_path(path):
    """Orca 按 Markdown 显示回答：反斜杠后面跟着标点时会被当成转义符吃掉，写成两个才留得住一个。"""
    return re.sub(r'\\(?=[%s])' % _PUNCT, r'\\\\', path)


def _path_dirs(*texts):
    """这些文字里出现过的目录（写的是文件就算它所在的目录），按出现先后。只收磁盘上存在的。"""
    dirs = []
    for t in texts:
        if not t:
            continue
        for m in re.finditer(_WIN_PATH, t):
            p = re.sub(r'\\\\(?=[%s])' % _PUNCT, r'\\', m.group())
            d = p if os.path.isdir(p) else os.path.dirname(p)
            if d and os.path.isdir(d) and d.lower() not in [x.lower() for x in dirs]:
                dirs.append(d)
    return dirs


def _out_pieces(text, step=400):
    """长回答分段发出：在空格或换行处断开，免得把一条路径切成两半。"""
    i = 0
    while i < len(text):
        j = min(i + step, len(text))
        if j < len(text):
            k = max(text.rfind(" ", i + step // 2, j), text.rfind("\n", i + step // 2, j))
            if k > i:
                j = k + 1
        yield text[i:j]
        i = j


def _qnorm(s) -> str:
    return re.sub(r"\s+", "", str(s or ""))


def _orca_agent_id() -> str:
    return (os.environ.get("ORCA_AGENT_SESSION_ID") or "").replace("orca_session_id:", "").strip().lower()


def _orca_runtime_call(method, params):
    """向 Orca 本机的内部通道发一次请求（一行一个 JSON），拿回它的结果。
    连接地址和令牌每次都从 Orca 自己写的运行时文件里现读：Orca 重启后这两样都会变。"""
    with open(_ORCA_RUNTIME_JSON, encoding="utf-8-sig") as fh:
        doc = json.load(fh)
    pipe = [t.get("endpoint") for t in doc.get("transports") or [] if t.get("kind") == "named-pipe"][0]
    with open(pipe, "r+b", buffering=0) as f:
        f.write((json.dumps({"id": str(uuid.uuid4()), "method": method, "params": params,
                             "authToken": doc.get("authToken") or ""}) + "\n").encode("utf-8"))
        end = time.time() + 3
        buf = b""
        while time.time() < end and b"\n" not in buf:
            chunk = f.read(65536)
            if chunk:
                buf += chunk
            else:
                time.sleep(0.05)
        reply = json.loads(buf.decode("utf-8", "replace").strip())
    if not reply.get("ok"):
        raise RuntimeError(json.dumps(reply.get("error") or reply.get("result"), ensure_ascii=False)[:200])
    return reply.get("result")


def _has_review_text(text):
    """文字里有没有豆包内容审核的那句提示（整句，或者被截开后的碎片）。"""
    t = text or ""
    return "该内容涉嫌违反" in t or ("若有误判" in t and "反馈与举报" in t)


def _rest_after_review(text):
    """把「来自谁」和内容审核提示的碎片去掉以后剩下的字。"""
    t = _REVIEW_LABEL_RE.sub("", text or "")
    for f in sorted(_REVIEW_FRAGS, key=len, reverse=True):
        t = t.replace(f, "")
    return re.sub(r"[\s“”\"'‘’。，,、；;：:！!（）()]+", "", t)


def _owner_typed(raw: str) -> bool:
    """主人直接在对话里打字发来的消息：不是机器人邮件，也不是群消息。

    群里 @ 的消息认不出当前这句是谁说的，一律不算（照普通优先级）。
    纯函数，有测试覆盖（tests/test_urgent.py）。
    """
    t = raw or ""
    if not t.strip():
        return False
    if "──── From:" in t or "\nSubject:" in t or t.startswith("Subject:"):
        return False
    if "quoted_room_history" in t or re.search(r"Original human instruction\s*\(room message", t, re.I):
        return False
    if "排队等待" in t:
        return False             # 桥自己发的排队提示被原样带了回来，不是主人说的话
    return True


def _typed_by_host(question, db_file=None, session_id=None, wait=1.2, now=None):
    """这一句是不是主人在 Orca 窗口里打字发来的：到 Orca 自己的记录里查。

    12-14 实测：Orca 的记录里，主人打字发的消息上带着 typedBy: {by: host}；机器人用 agent send
    发来的没有这个标记。机器人发消息时没在第一行写「（来自：某某）」、发消息的工具也没留记录的，
    原来只能当成主人发来的，回答上方就写成「（来自：你）」，还排到队首。现在多这一步。
    只读打开数据库。返回 True（主人打字）/ False（不是主人打字）/ ""（记录里还没找到这一句）。
    纯函数，有测试覆盖（tests/test_typed_by_host.py）。
    """
    q = re.sub(r"\s+", "", question or "")
    if len(q) < 2:
        return ""
    sid = (session_id or (os.environ.get("ORCA_AGENT_SESSION_ID") or ""))
    sid = sid.replace("orca_session_id:", "").strip().lower()
    path = db_file or ORCA_DB_FILE
    if not sid or not path or not os.path.exists(path):
        return ""
    try:
        import sqlite3
    except Exception:
        return ""
    tail = q[-120:]
    t0 = time.time() if now is None else now
    while True:
        try:
            con = sqlite3.connect("file:%s?mode=ro" % path.replace("\\", "/"), uri=True, timeout=1)
            try:
                rows = con.execute(
                    "select payload_json from journal_items where session_id=? and message_role='user' "
                    "order by sequence desc limit 12", (sid,)).fetchall()
            finally:
                con.close()
        except Exception:
            return ""
        for (p,) in rows:
            try:
                j = json.loads(p)
            except Exception:
                continue
            body = j.get("body") if isinstance(j, dict) else None
            if not isinstance(body, dict):
                continue
            text = "".join(b.get("text") or "" for b in body.get("blocks") or [] if isinstance(b, dict))
            t = re.sub(r"\s+", "", text)
            if len(q) < 8:
                # 短消息（「继续」「好的」）不能用「谁包含谁」去对，要整句一样才算
                if t == q:
                    return bool(body.get("typedBy"))
                continue
            if len(t) >= 8 and (t[-120:] == tail or t in q or q in t):
                return bool(body.get("typedBy"))
        if time.time() - t0 >= wait:
            return ""
        time.sleep(0.2)


def _label_sender(question):
    """正文第一行是不是机器人自己写的「（来自：某某）」；是就返回名字。"""
    m = _LABEL_RE.match(question or "")
    return m.group(1).strip() if m else ""
