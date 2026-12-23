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
import ctypes
import hashlib
import sqlite3
import subprocess
import sys
import threading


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


# ===================== 去重②（2026-12-23）=====================
# 下面这些函数在三份驱动里也一字不差，只是用到了「各桥自己的」日志函数和路径。
# 它们不写死，由每座桥在启动时用 configure() 交进来（在各自 *_acp.py 的 __main__ 入口前）。
from bridge_common import _ORIG_ROOM_RE
from bridge_common import _ROOM_RE
LOG_TAG = None  # 由各桥 configure() 注入
HERE = None  # 值取决于所在文件：由各桥 configure() 注入，不能共用
PROMPT_DIR = None  # 值取决于所在文件：由各桥 configure() 注入，不能共用
PATH_FIX_ENV = None  # 由各桥 configure() 注入
CATALOG_CACHE = None  # 由各桥 configure() 注入
_state_lock = None  # 由各桥 configure() 注入
LOG_FILE = None  # 由各桥 configure() 注入
SENT_LOG_FILE = None  # 由各桥 configure() 注入
SENDER_MAP_FILE = None  # 由各桥 configure() 注入
SHARED_SENDER_MAP = None  # 由各桥 configure() 注入

def configure(**kw):
    """每座桥启动时（常量定义完就调用）：LOG_TAG=终端日志前缀，PATH_FIX_ENV=路径修正开关的环境变量名，
    LOG_FILE / CATALOG_CACHE / SENT_LOG_FILE / SENDER_MAP_FILE / SHARED_SENDER_MAP=自己的路径。"""
    g = globals()
    for k, v in kw.items():
        if k not in ['LOG_FILE', 'SENT_LOG_FILE', 'SENDER_MAP_FILE', 'SHARED_SENDER_MAP', 'LOG_TAG', 'PATH_FIX_ENV', 'CATALOG_CACHE', '_state_lock', 'HERE', 'PROMPT_DIR']:
            raise NameError("configure 不认识 %s" % k)
        g[k] = v


_URGENT_TAG = re.compile(r"[\【\[](打断|加急)[\】\]]")

_URGENT_PRE = re.compile(r"^(?:[ \t]*@\S+[ \t]+)*")

_SUBJECT_TAG = re.compile(r"(?m)^[ \t]*Subject:[ \t]*(?:@\S+[ \t]+)*[\【\[](打断|加急)[\】\]]")

_ORCA_QUEUE_DB = os.environ.get(
    "ORCA_QUEUE_DB",
    os.path.join(os.environ.get("APPDATA", r"C:\Users\fz\AppData\Roaming"), "orca", "agent-session-domain.db"))

_ORCA_QUEUE_STATES = ("queued", "waiting", "held", "pending")

_ORCA_MERGED_TTL = 1800

_ORCA_QUEUE_WITHDRAW = os.environ.get("ORCA_QUEUE_WITHDRAW", "1") != "0"

_NOTICE_RETRY_WAIT = (0, 30, 90, 210, 300, 600)

_NOTICE_TIMEOUT = 25

_OK_TRUE_RE = re.compile(r'"ok"\s*:\s*true')


PROMPT_KEEP = int(os.environ.get("BRIDGE_PROMPT_KEEP", "300"))

_UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")

_LABEL_LEAD = re.compile(r"[（(]来自[:：]\s*[^）)\n]{1,30}[）)]\s*")

def _orca_merged_dir() -> str:
    return os.path.join(os.path.dirname(LOG_FILE) or HERE, "orca-merged-done",
                        _orca_agent_id()[:8] or "none")

def _orca_queue_waiting(agent_id, skip_text, with_id=False):
    """Orca 排队表里这个机器人还排着的消息：[(排队序号, 正文)]，按先后。只读；读不到就当没有。"""
    import sqlite3
    out, seen = [], set()
    if not agent_id or not os.path.exists(_ORCA_QUEUE_DB):
        return out
    try:
        con = sqlite3.connect("file:%s?mode=ro" % _ORCA_QUEUE_DB.replace("\\", "/"), uri=True, timeout=2)
        try:
            rows = con.execute(
                "select state, position, payload_json, message_id from journal_queue_cards where session_id = ? "
                "order by position", (agent_id,)).fetchall()
        finally:
            con.close()
    except Exception as e:
        log("读 Orca 的排队表没成功，这一轮不并排队的消息：%r" % (e,))
        return out
    _skip = _qnorm(skip_text)
    for state, _pos, payload, _mid in rows:
        if (state or "") not in _ORCA_QUEUE_STATES:
            continue                                   # 已送出 / 已撤回 / 被退回的都不算
        try:
            card = json.loads(payload or "{}")
        except Exception:
            continue
        if card.get("holdReason"):
            continue                                   # Orca 因为别的原因压着没发的，不替它做主
        text = "\n".join(str(b.get("text") or "") for b in (card.get("body") or {}).get("blocks") or []
                         if isinstance(b, dict)).strip()
        _t = _qnorm(text)
        if not _t or _t in seen or (_skip and (_t == _skip or _t in _skip or _skip in _t)):
            continue                                   # 就是本轮这一条，或者内容重复的
        if _orca_merged_seen(text):
            continue                                   # 前面某一轮已经并过：Orca 还没把它标成「已送出」，不再并第二次
        seen.add(_t)
        out.append((_pos, text, _mid or "") if with_id else (_pos, text))
    # 带【加急】的排在最前面，其余按排队先后
    out.sort(key=lambda x: (0 if _urgent_kind(x[1]) == "rush" else 1, x[0] or 0))
    return out

def _orca_merged_mark(texts):
    """记下「这几条已经并进某一轮处理过」，之后 Orca 把它们送来时只补回执、不重复处理。"""
    try:
        d = _orca_merged_dir()
        os.makedirs(d, exist_ok=True)
        now = time.time()
        for f in os.listdir(d):
            p = os.path.join(d, f)
            try:
                if now - os.path.getmtime(p) > _ORCA_MERGED_TTL:
                    os.remove(p)                       # 太久的记录不再用来认重复
            except OSError:
                pass
        for t in texts:
            p = os.path.join(d, hashlib.md5(_qnorm(t).encode("utf-8")).hexdigest() + ".ts")
            try:
                with open(p, "x", encoding="utf-8") as fh:
                    fh.write(str(now))
            except FileExistsError:
                pass
    except Exception as e:
        log("记「已并进前面某一轮」没成功：%r" % (e,))

def _orca_merged_seen(text) -> bool:
    """这条是不是已经并进过某一轮（只看，不作废记录）。"""
    p = os.path.join(_orca_merged_dir(), hashlib.md5(_qnorm(text).encode("utf-8")).hexdigest() + ".ts")
    try:
        return time.time() - os.path.getmtime(p) <= _ORCA_MERGED_TTL
    except OSError:
        return False

def _orca_queue_withdraw(session_id, message_id, _call=None):
    """让 Orca 把一条排队消息从「已排队」里去掉。只动排队记录，不影响正在跑的这一轮。

    Orca 没有公开的命令可以做这件事，这里走的是它本机的内部通道，只做「删除排队消息」这一个动作，
    用的是 Orca 自己存在本机的运行时令牌。12-13 在 Orca 1.4.302 上试通了。
    Orca 升级后这一步如果被拒绝，只是排队里那几条照旧挂着、等这一轮干完再逐条消失，别的不受影响。
    """
    if not _ORCA_QUEUE_WITHDRAW or not session_id or not message_id:
        return False
    try:
        fields = {"messageId": message_id}
        # Orca 要求随请求带上「内容的校验值」：把方法和参数按固定格式排好再算 sha256
        fingerprint = hashlib.sha256(json.dumps(
            {"method": "agentSession.queuedMessageDelete", "sessionId": session_id, "fields": fields},
            sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
        result = (_call or _orca_runtime_call)("agentSession.queuedMessageDelete", {
            "messageId": message_id,
            "envelope": {"sessionId": session_id,
                         "clientOperationId": "%d-%s" % (int(time.time() * 1000), uuid.uuid4().hex),
                         "expectedRuntimeFence": None,
                         "payloadFingerprint": fingerprint}})
        return bool(((result or {}).get("value") or {}).get("deleted"))
    except Exception as e:
        log("让 Orca 把一条排队消息从「已排队」里去掉没成功（不影响这一轮）：%r" % (e,))
        return False

def _orca_withdraw(session_id, message_ids):
    """并进这一轮的几条已经一并处理了，不用再挂在 Orca 的「已排队」里：让 Orca 把它们去掉。
    放在后台做，不耽误这一轮开始干活。"""
    message_ids = [m for m in (message_ids or []) if m]
    if not _ORCA_QUEUE_WITHDRAW or not session_id or not message_ids:
        return

    def _run():
        done = sum(1 for m in message_ids if _orca_queue_withdraw(session_id, m))
        log("并进这一轮的 %d 条排队消息，已让 Orca 从「已排队」里去掉 %d 条" % (len(message_ids), done))

    threading.Thread(target=_run, daemon=True).start()

def _orca_merged_done(text) -> bool:
    p = os.path.join(_orca_merged_dir(), hashlib.md5(_qnorm(text).encode("utf-8")).hexdigest() + ".ts")
    try:
        if time.time() - os.path.getmtime(p) > _ORCA_MERGED_TTL:
            return False
        os.remove(p)                                   # 认过一次就作废
    except OSError:
        return False
    return True

def _sender_map_path():
    """现在实际读的那份对照表：自己目录下有就读自己的，没有就用豆包主桥目录里共用的那份。"""
    if not os.path.exists(SENDER_MAP_FILE) and os.path.exists(SHARED_SENDER_MAP):
        return SHARED_SENDER_MAP
    return SENDER_MAP_FILE

def _load_sender_map():
    path = _sender_map_path()
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}

def _refresh_sender_map(names):
    """对照表里查不到这个会话编号时，向 Orca 现要一份最新的（同进程 30 秒内只试一次，见 orca_senders.refresh）。
    拿不到新表就原样返回 names。
    BRIDGE_DISABLE_SENDER_REFRESH=1 时不连 Orca 现拉（离线测试与纯本地排查用，不碰外部 Orca 目录）。"""
    if os.environ.get("BRIDGE_DISABLE_SENDER_REFRESH") == "1":
        return names
    try:
        p = r"D:\Tools\orca-env"
        if p not in sys.path:
            sys.path.insert(0, p)
        import orca_senders
        fresh = orca_senders.refresh(names, path=_sender_map_path())
        return fresh if fresh else names
    except Exception:
        return names

def _orca_send_now(to, text):
    """用本桥的会话身份给「to」发一条通知，带 --now（不在对方那里排队）。发成功返回 True，几次都失败返回 False。

    12-13 踩过：用 subprocess.run(..., capture_output=True, timeout=60) 发，Orca 命令行卡住超时以后，
    Python 在 Windows 上杀掉进程还会接着等它的输出管道；管道被 Orca 带起来的别的进程拿着，这一等就没有底。
    结果是通知没发出去、日志里也一个字没有。所以这里自己管进程：超时就结束，不再读它的输出。
    纯逻辑部分有测试覆盖（tools\\test_notice_send.py）。"""
    orca = os.environ.get("ORCA_CLI_COMMAND") or os.path.join(
        os.environ.get("LOCALAPPDATA") or "", "Programs", "orca", "resources", "bin", "orca.exe")
    if not os.path.exists(orca):
        log("通知没发出去：找不到 Orca 命令行 %s" % orca)
        return False
    env = dict(os.environ)
    env.pop("ELECTRON_RUN_AS_NODE", None)
    argv = [orca, "agent", "send", "orca_session_id:" + to, text, "--now", "--json"]
    for i, wait in enumerate(_NOTICE_RETRY_WAIT):
        if wait:
            time.sleep(wait)
        try:
            p = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            out, _ = p.communicate(timeout=_NOTICE_TIMEOUT)
        except subprocess.TimeoutExpired:
            p.kill()
            try:
                p.wait(timeout=5)
            except Exception:
                pass
            log("通知第 %d 次没发出去：Orca 命令行 %d 秒没有回话" % (i + 1, _NOTICE_TIMEOUT))
            continue
        except Exception as e:
            log("通知第 %d 次没发出去：%r" % (i + 1, e))
            continue
        s = (out or b"").decode("utf-8", "replace")
        ok = p.returncode == 0 and (_OK_TRUE_RE.search(s) is not None if '"ok"' in s else True)
        if ok:
            if i:
                log("通知第 %d 次发出去了" % (i + 1))
            return True
        log("通知第 %d 次没发出去：%s" % (i + 1, re.sub(r"\s+", " ", s)[-160:]))
    return False

def _urgent_kind(raw: str) -> str:
    """这条消息有没有带「加急 / 打断」标记：返回 "break"（打断）、"rush"（加急）或 ""。

    标记由发消息的一方写，两个地方认，别处写了不算：
      - 机器人邮件：标题最前面，Subject: 【打断】xxx。回信的「Re:」不算，
        否则对方一回「Re: 【打断】…」，自己这边就被打断了。
      - 普通对话和群消息：单独一行最前面，或紧跟在 @某某 后面。
    群历史里别的机器人的发言按发言人和原文逐条看，并且跳过自己发的，
    这样大脑 @别人 时带的标记不会反过来把大脑自己打断。

    纯函数，有测试覆盖（tests/test_urgent.py）。
    """
    found = set()
    raw = raw or ""

    def line_kind(line):
        m = _URGENT_PRE.match(line)
        if not m:
            return
        m2 = _URGENT_TAG.match(line, m.end())
        if not m2:
            # 「（来自：某某）【加急】…」写在同一行：跳过前面的「来自」再认标记
            m3 = _LABEL_LEAD.match(line, m.end())
            if m3:
                m2 = _URGENT_TAG.match(line, m3.end())
        if m2:
            found.add(m2.group(1))

    def mail_subject(text):
        for m in _SUBJECT_TAG.finditer(text):
            found.add(m.group(1))

    me = ""
    m = re.search(r'as "([^"]+)"', raw)
    if m:
        me = m.group(1)

    def room(m):
        try:
            data = json.loads((m.group(1) or "").strip())
        except Exception:
            return ""
        if isinstance(data, dict):
            data = [data]
        for it in (data if isinstance(data, list) else []):
            if not isinstance(it, dict):
                continue
            au = it.get("author") or {}
            name = au.get("name") or au.get("id") or ""
            if me and name == me and au.get("kind") != "owner":
                continue                     # 自己说的，不算
            for ln in str(it.get("text") or "").split("\n"):
                line_kind(ln.strip())
        return ""

    if "──── From:" in raw or "\nSubject:" in raw or raw.startswith("Subject:"):
        mail_subject(raw)
        return "break" if "打断" in found else ("rush" if "加急" in found else "")

    rest = _ROOM_RE.sub(room, raw)
    rest = re.sub(r"</?quoted_room_history>", "", rest)
    for ln in rest.split("\n"):
        line_kind(ln.strip())
    return "break" if "打断" in found else ("rush" if "加急" in found else "")

def _dump_prompt(params: dict) -> None:
    try:
        os.makedirs(PROMPT_DIR, exist_ok=True)
        name = "%s-%s.txt" % (time.strftime("%Y%m%d-%H%M%S"), (params.get("sessionId") or "nosid")[-8:])
        with open(os.path.join(PROMPT_DIR, name), "w", encoding="utf-8") as fh:
            fh.write("time=%s pid=%d sessionId=%s\n"
                     % (time.strftime("%Y-%m-%d %H:%M:%S"), os.getpid(), params.get("sessionId")))
            for i, b in enumerate(params.get("prompt") or []):
                if not isinstance(b, dict):
                    continue
                body = b.get("text")
                if body is None:
                    res = b.get("resource") or {}
                    body = res.get("text") or ("[uri] %s" % (b.get("uri") or ""))
                fh.write("\n===== block %d type=%s chars=%d =====\n%s\n"
                         % (i + 1, b.get("type"), len(body or ""), body or ""))
        old = sorted(f for f in os.listdir(PROMPT_DIR) if f.endswith(".txt"))[:-PROMPT_KEEP]
        for f in old:
            try:
                os.remove(os.path.join(PROMPT_DIR, f))
            except OSError:
                pass
    except Exception as e:
        log("请求原文落盘失败：%r" % (e,))

def _mail_sender(raw, names):
    """机器人邮件的头部写着发件人的会话编号，换成名字。"""
    m = re.search(r"──── From:\s*(.+?)\s*────", raw or "")
    head = (m.group(1) if m else "").strip()
    if not head:
        return ""
    uid = _UUID_RE.search(head)
    if uid:
        sid = uid.group(0).lower()
        name = names.get(sid)
        if not name:
            # 新建/改名机器人后对照表可能是旧的：当场向 Orca 现要一份（节流，失败不影响显示）
            names = _refresh_sender_map(names) or {}
            name = names.get(sid)
        return name or ("机器人 " + uid.group(0)[:8])
    return re.sub(r"\([^)]*\)", "", head).strip() or ""

def _sender_name(raw, names):
    """这条消息是谁发来的。返回 "" 表示不用显示。

    纯函数，有测试覆盖（tests/test_urgent.py）：
      - 机器人邮件：看头部的会话编号，到对照表里换成机器人名字；
      - 群消息：到群历史里找这一句是谁说的，主人发的写「你」；
      - 其它（主人直接在对话里打字的）：写「你」。
    """
    t = raw or ""
    if not t.strip():
        return ""
    if "──── From:" in t:
        return _mail_sender(t, names)
    if re.search(r"Original human instruction\s*\(room message", t, re.I):
        m = _ORIG_ROOM_RE.search(t)
        said = (t[m.end():] if m else "").strip()
        if "──── From:" in said:
            return _mail_sender(said, names)
        hist = re.search(r"<quoted_room_history>(.*?)</quoted_room_history>", t, re.S)
        try:
            data = json.loads((hist.group(1) if hist else "").strip() or "[]")
        except Exception:
            data = []
        items = [it for it in (data if isinstance(data, list) else []) if isinstance(it, dict)]
        for it in reversed(items):
            body = (it.get("text") or "").strip()
            if not body or (said and body not in said and said not in body):
                continue
            au = it.get("author") or {}
            if au.get("kind") == "owner":
                return "你"
            return au.get("name") or au.get("id") or "群成员"
        return "群消息"
    return "你"

def _echo_sender(question, db_file=None, session_id=None, span=1800, now=None, names=None):
    """这一句是哪个机器人发来的：到别的会话的回答里找发消息的回执。

    12-14 实测：机器人用 Orca 自带的「给别的机器人发消息」工具发消息时，Orca 的记录里只写「这个会话
    收到了这一句」，不写是谁发的；但发消息的那个机器人，它的回答里会带上工具给它的回执——
    「ID: orca_session_id:<对方的会话编号>」和「消息内容：<发出去的原文>」。所以拿自己的会话编号和
    收到的这一句，到别的会话的回答里找：都写得上的那个会话就是发件人。
    返回发件人的名字（对照表里没有这个名字就写「机器人 加会话编号前 8 位」），找不到返回 ""。
    只读打开数据库。纯函数，有测试覆盖（tests/test_echo_sender.py）。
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
        con = sqlite3.connect("file:%s?mode=ro" % path.replace("\\", "/"), uri=True, timeout=1)
        try:
            rows = con.execute(
                "select session_id, payload_json from journal_items where message_role='assistant' "
                "and session_id<>? order by rowid desc limit 600", (sid,)).fetchall()
        finally:
            con.close()
    except Exception:
        return ""
    since = (time.time() * 1000 if now is None else now) - span * 1000
    names = names if names is not None else _load_sender_map()
    for other, p in rows:
        if sid not in (p or "").lower():
            continue
        try:
            j = json.loads(p)
        except Exception:
            continue
        if not isinstance(j, dict) or (j.get("observedAt") or 0) < since:
            continue
        body = j.get("body") if isinstance(j.get("body"), dict) else {}
        text = "".join(b.get("text") or "" for b in body.get("blocks") or [] if isinstance(b, dict))
        if len(q) < 8:
            # 短消息要整句一样才算（「消息内容：你好」后面就得换行或结束）
            if not re.search(r"消息内容[:：]" + re.escape(q) + r"(?:\n|$)", text):
                continue
        elif re.sub(r"\s+", "", text).find(q[:40]) < 0:
            continue
        return names.get(other) or ("机器人 " + other[:8])
    return ""

def _merged_sender_name(text):
    """并进这一轮的排队消息没记过发件人：从原文里认名字，别让折叠块写成「未署名」。
    邮件看头部会话编号（走对照表）；直接发的看首行「（来自：某某）」；都没有再按主人/机器人规则认。"""
    t = text or ""
    try:
        names = _load_sender_map()
        if "──── From:" in t:
            n = _mail_sender(t, names)
            if n:
                return n
        n = _label_sender(t)
        if n:
            return n
        n = _sender_name(t, names)
        if n:
            return n
    except Exception:
        pass
    return ""

def _recorded_sender(raw):
    """发消息的工具留的记录里有没有这一句（半小时内、发给本会话的）。纯函数，有测试覆盖。"""
    try:
        with open(SENT_LOG_FILE, encoding="utf-8") as fh:
            lines = fh.readlines()[-300:]
    except OSError:
        return ""
    me = (os.environ.get("ORCA_AGENT_SESSION_ID") or "").replace("orca_session_id:", "").strip().lower()
    flat = re.sub(r"\s+", "", raw or "")
    now = time.time()
    found = ""
    for line in lines:
        try:
            r = json.loads(line)
        except Exception:
            continue
        try:
            if now - float(r.get("t") or 0) > 1800:
                continue
        except (TypeError, ValueError):
            continue
        to = str(r.get("to") or "").replace("orca_session_id:", "").strip().lower()
        if me and to and to != me:
            continue
        text = re.sub(r"\s+", "", str(r.get("text") or ""))
        if len(text) < 8 or text not in flat:
            continue
        found = str(r.get("from") or "")
    return found


# ===================== 去重③（2026-12-23）=====================
# 下面这几个原先三份写法不同，其实是一边修了另一边没跟上：统一成修过的那一版。
# log 的终端前缀、_fix_paths 的环境变量名按桥不同，由 configure() 注入。

_PATH_TAIL = '）」』，。；：、！？)]};,.:!'

_REL_PATH = r"(?<![\w.:/\\~-）」』，。；：、])[\w\-]+(?:[\\/][\w.\-]+)+"
_ANY_PATH = re.compile("(%s)|(%s)" % (_WIN_PATH, _REL_PATH))

_REL_FILE = re.compile(r"\.[A-Za-z0-9]{1,8}$")


def _no_state_lock(path, timeout=10.0):
    """千问 / WorkBuddy 没有文件锁：原子写入是先写临时文件再改名，不加锁也不会写出半截文件。"""
    import contextlib
    return contextlib.nullcontext()

def log(msg: str) -> None:
    try:
        sys.stderr.write("%s %s\n" % (LOG_TAG, msg))
        sys.stderr.flush()
    except Exception:
        pass
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write("%s pid=%d %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), os.getpid(), msg))
    except Exception:
        pass

def rotate_logs(max_bytes=2 * 1024 * 1024, keep=5):
    """日志轮转：超过 2MB 就改名成 *.log.1，最多留 `keep` 份旧的（.1 最新）。

    放在 serve 启动时做（此刻没人握着旧句柄），bridge.log 和 shim 写的
    exe-invocations.log 都在同一个目录，一并处理，不用去改 C# shim。
    12-12：以前只留一份旧的。排查问题时常常要翻到上一份，所以改成留 5 份。
    """
    d = os.path.dirname(LOG_FILE) or HERE
    try:
        names = [n for n in os.listdir(d) if n.endswith(".log")]
    except Exception:
        return
    for name in names:
        p = os.path.join(d, name)
        try:
            if os.path.getsize(p) < max_bytes:
                continue
            if os.path.exists(p + ".%d" % keep):   # 最旧的那份先腾地方
                os.remove(p + ".%d" % keep)
            for i in range(keep - 1, 0, -1):          # .4 → .5 …… .1 → .2
                src, dst = "%s.%d" % (p, i), "%s.%d" % (p, i + 1)
                if os.path.exists(src):
                    os.replace(src, dst)
            os.replace(p, p + ".1")
        except Exception as e:
            log("rotate %r 失败：%r" % (name, e))

def save_catalog(data):
    try:
        data["ts"] = time.time()
        _write_json_atomic(CATALOG_CACHE, data, indent=1)
    except Exception:
        pass

def _write_json_atomic(path, data, indent=None):
    """先写同目录临时文件再 os.replace；写的过程拿同路径的跨进程锁。"""
    with _state_lock(path, timeout=5.0):
        d = os.path.dirname(os.path.abspath(path)) or "."
        try:
            os.makedirs(d, exist_ok=True)
        except Exception:
            pass
        tmp = "%s.tmp-%d-%d" % (path, os.getpid(), time.time_ns())
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=indent)
                try:
                    fh.flush()
                    os.fsync(fh.fileno())
                except Exception:
                    pass
            last = None
            for _i in range(10):
                try:
                    os.replace(tmp, path)
                    return
                except OSError as e:
                    last = e
                    time.sleep(0.05 * min(_i + 1, 4))
            raise last or OSError("os.replace 失败")
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass

def _dump_long_answer(sess, text):
    """超长回答落盘，返回文件路径。"""
    base = (sess or dict()).get("cwd") or HERE
    d = os.path.join(base, "answers")
    try:
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, time.strftime("%Y%m%d-%H%M%S") + ".md")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p
    except Exception as e:
        log("落盘超长回答失败：%r" % (e,))
        return ""

def _fix_paths(text, bases=()):
    """把一段回答文字里能找到的文件路径整理成 Orca 认得的写法。bases：不带盘符的路径可能相对的目录。"""
    if not text or (":" not in text and "\\" not in text and "/" not in text):
        return text
    if os.environ.get(PATH_FIX_ENV) == "0":
        return text
    dirs = _path_dirs(text)
    for b in bases:
        if b and b.lower() not in [x.lower() for x in dirs]:
            dirs.append(b)
    out, pos, last = [], 0, ""
    for m in _ANY_PATH.finditer(text):
        whole = m.group()
        core = whole.rstrip(_PATH_TAIL)
        tail = whole[len(core):]
        if m.group(1) is None:
            # 不带盘符的路径：在这些目录下面找得到同一个文件，才写成完整路径
            if not dirs or not _REL_FILE.search(core):
                continue
            hit = ""
            for d in dirs:
                cand = os.path.normpath(os.path.join(d, core))
                if _path_exists(cand):
                    hit = cand
                    break
            if not hit:
                continue
            core = hit
        elif not _path_exists(core):
            fixed = re.sub(r'(?<!\\)\.(?=[^\\]*\\)', r'\\.', core)
            if fixed == core or not _path_exists(fixed):
                continue
            core = fixed
        piece = text[pos:m.start()]
        out.append(piece)
        if piece:
            last = piece[-1]
        new = _md_path(core)
        if last and not last.isspace():
            new = " " + new
        after = text[m.end():]
        if tail:
            new += " " + tail
        elif after and not after[0].isspace():
            new += " "
        out.append(new)
        last = new[-1]
        pos = m.end()
    if not out:
        return text
    out.append(text[pos:])
    return "".join(out)
