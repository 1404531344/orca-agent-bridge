# -*- coding: utf-8 -*-
"""doubao_acp.py — 让 Orca 把「豆包」当成一个原生聊天智能体（ACP 协议）。

Orca 的 bot / 原生聊天走 ACP（Agent Client Protocol）：stdin/stdout 上的
ndJSON JSON-RPC。本脚本实现最小可用的一版，把 session/prompt 转给
dbask.py（CDP 驱动豆包桌面版），再把答案以 agent_message_chunk 流回去。

用法：
    python doubao_acp.py --acp          # ACP 服务（Orca 用）
    python doubao_acp.py --version      # 版本探测（Orca 检测用）
    python doubao_acp.py "问题"          # 一次性问一句（终端里试）
"""
from __future__ import annotations

import hashlib
import heapq
import json
import os
import re
import sqlite3
import subprocess

# 12-08：子进程一律无窗口启动。dbask / dbmodel 是控制台程序，不加这个会自己
# 创建一个控制台窗口并弹到前台（用户看到「python.exe 黑框一直弹」）。
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
import sys
import threading
import time
import uuid
from contextlib import contextmanager, redirect_stdout

VERSION = "0.2.0"
PROTOCOL_VERSION = 1

# ACP 的协议输出固定走启动时的 stdout。桥会在个别调用里临时把 stdout 改道到 stderr
# （见 stop_generation），不能让协议消息跟着被改走。
_REAL_STDOUT = sys.stdout

HERE = os.path.dirname(os.path.abspath(__file__))


def _pick(env_name, *candidates):
    """环境变量优先，其次取第一个真实存在的候选，最后退回最后一个（保持老路径可用）。

    这样同一个脚本在自己机器上靠默认值就能跑，在别人机器上只要设环境变量，
    或者把 dbask.py 放在桥旁边即可，不用改代码。
    """
    v = os.environ.get(env_name)
    if v:
        return v
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return candidates[-1] if candidates else ""


DBASK = _pick("DOUBAO_DBASK", os.path.join(HERE, "dbask.py"), r"D:\Tools\db\v2\dbask.py")
PYTHON = os.environ.get("DOUBAO_PYTHON") or sys.executable or "python"

# 「停止」标记文件：桥收到 cancel 时先写它（1 毫秒，写完就算桥被连锅端也无所谓），
# 正在生成的那个 dbask 会自己轮询到、自己点停止。
STOP_FLAG = os.path.join(os.path.dirname(DBASK), "dbask.stop")      # 不分会话时的标记
# 2026-12-10 起每个 Orca 会话各用各的豆包窗口（见 dbask.py 的「每个会话一个窗口」）。
# 会话键就是 Orca 的会话编号（sessionId）。锁和停止标记都按它分开，文件名的拼法
# 两边必须一致：原名在扩展名前加上「-会话键」，例如 dbask-doubao-1a2b.lock。
# 不带会话键的调用（人工运行、旧版桥）一切照旧。


def _safe_key(key=None) -> str:
    """会话键只留文件名能用的字符。"""
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(key or ""))


def _side_path(base: str, key=None) -> str:
    k = _safe_key(key)
    if not k:
        return base
    root, ext = os.path.splitext(base)
    return "%s-%s%s" % (root, k, ext)


def _write_stop_flag(key=None) -> None:
    """给这个会话写下停止标记（不带会话键 = 共用方式的那一个）。"""
    try:
        with open(_side_path(STOP_FLAG, key), "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except Exception:
        pass


def _warm_stop_client():
    """后台先把取字脚本读进来（只读模块，不开窗口），按停时能快一点。"""
    def run():
        try:
            d = os.path.dirname(os.path.abspath(DBASK))
            if d not in sys.path:
                sys.path.insert(0, d)
            import dbask as _db
            _db.STREAM = True          # 让它的 log 走 stderr，别污染 ACP 的 stdout
            log("按停用的取字脚本已读入")
        except Exception as e:
            log("预读取字脚本失败（按停时再读）：%r" % (e,))
    threading.Thread(target=run, name="warm-stop", daemon=True).start()

# 一次问句最多等多久（秒）；dbask 自己还会补「继续」
# 一轮最多等多久（秒）。长任务（跑工具、写大文件）一分钟以上很常见，
# 900 秒会被硬砍；给到 1 小时，真正卡死时也可以随时暂停/停止。
ASK_TIMEOUT = int(os.environ.get("DOUBAO_ASK_TIMEOUT", "3600"))
ASK_IDLE = int(os.environ.get("DOUBAO_ASK_IDLE", "8"))
ASK_MAX_CONTINUE = int(os.environ.get("DOUBAO_ASK_MAX_CONTINUE", "3"))

# 群聊回复要短：Orca 群里每个 bot 都能看到彼此的发言，把验证细节、命令、
# 大表格全倒进聊天框，别的 bot 读起来是噪声，长文本过桥也容易卡/被截。
# 规则写进每一轮消息末尾；超长时桥自己落盘，只在群里留结论和文件路径。
REPLY_RULE = os.environ.get("DOUBAO_REPLY_RULE", "0") not in ("0", "off", "false", "no")
REPLY_LIMIT = int(os.environ.get("DOUBAO_REPLY_LIMIT", "1200"))
REPLY_RULE_TEXT = (
    "\n\n【群聊回复要求】你在群里，别把过程倒进聊天框。"
    "只回 3 行以内：① 做了什么 ② 证据在哪（文件全路径 + md5 或日志关键行）"
    "③ 下一步。详细过程、命令、大表格写进工作区文件，群里只给结论和文件路径。"
    "不要复述历史，不要贴大段日志。")


def _dump_long_answer(sess, text):
    """超长回答落盘，返回文件路径。"""
    base = sess.get("cwd") or HERE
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


LOG_FILE = os.environ.get("DOUBAO_BRIDGE_LOG", r"D:\Tools\doubao-agent\bridge.log")

# 豆包桌面只有一个窗口，但 Orca 里每个机器人都是一个独立进程 —— 进程内的
# prompt_lock 挡不住跨进程互抢。实测（21:28）：豆包-大脑正在生成时，豆包-手
# 这边直接切走了会话，两边的回答互相踩，表现就是「干着干着不回了」。
# 这里用文件独占锁把整轮（切会话 → 发问 → 收完）串起来，锁随进程退出自动释放。
WINDOW_LOCK = os.environ.get(
    "DOUBAO_WINDOW_LOCK", os.path.join(os.path.dirname(os.path.abspath(__file__)), "window.lock"))


def _window_lock_path(key=None) -> str:
    """这一轮排哪条队。带会话键时用这个会话自己的锁：每个会话各有一个豆包窗口，
    不同会话不用互相等；同一个会话（比如它被重复打开）仍然一轮一轮来。"""
    return _side_path(WINDOW_LOCK, key)


class _TurnGate:
    """同一个会话一轮一轮来；排队带优先级。

    原来是一把普通锁，谁先等到算谁的。大脑要纠错时，手那儿往往已经排了好几条，
    纠错只能跟着排。现在每条消息按优先级入队：【打断】>【加急】>普通，同级先来先办。
    只管本进程内的排队；跨进程那一层还是按先来后到（见 WindowLock）。
    """

    def __init__(self):
        self.mu = threading.Lock()
        self.busy = False
        self.seq = 0
        self.heap = []           # (优先级, 序号, [Event, item, 并进来的消息, 优先级, 字数, 分组键, 是否已被并进别的轮])

    def acquire(self, prio=9, on_wait=None, item=None, key=None, size=0):
        """等到轮到自己，返回被并进这一轮的其它普通消息的 item 列表（没有就是空表）。

        合并发生在轮到下一条的那一刻：领头是普通消息时，后面排着的、同一个分组的
        普通消息并进同一轮（最多 _MERGE_MAX 条、合计不超过 _MERGE_CHARS 字），
        同一个会话积压的一串旧邮件只占一轮。打断、主人的消息、加急不并，各占一轮。

        返回 None 表示这一条已被并进前面那一轮：调用方不要再自己跑，回执由那一轮补。
        """
        with self.mu:
            if not self.busy:
                self.busy = True
                return []
            self.seq += 1
            me = (prio, self.seq, [threading.Event(), item, [], prio, size, key, False])
            heapq.heappush(self.heap, me)
        if on_wait is not None:
            try:
                on_wait()
            except Exception:
                pass
        me[2][0].wait()          # 被叫醒 = 轮到自己（或已被并进别的轮），名额已经交到自己手上
        return None if me[2][6] else me[2][2]

    def release(self):
        with self.mu:
            if not self.heap:
                self.busy = False
                return
            slot = heapq.heappop(self.heap)[2]
            wake = [slot[0]]
            if slot[3] >= 9:
                # 领头是普通消息：后面排着的普通消息（同一分组）并进这一轮
                total = slot[4]
                while (self.heap and self.heap[0][0] >= 9 and len(slot[2]) < _MERGE_MAX
                       and self.heap[0][2][5] == slot[5]
                       and total + self.heap[0][2][4] <= _MERGE_CHARS):
                    nxt = heapq.heappop(self.heap)[2]
                    slot[2].append(nxt[1])
                    total += nxt[4]
                    nxt[6] = True
                    wake.append(nxt[0])
            for ev in wake:
                ev.set()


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


_URGENT_TAG = re.compile(r"[\【\[](打断|加急)[\】\]]")
_URGENT_PRE = re.compile(r"^(?:[ \t]*@\S+[ \t]+)*")            # 「@某某 【打断】…」
_SUBJECT_TAG = re.compile(r"(?m)^[ \t]*Subject:[ \t]*(?:@\S+[ \t]+)*[\【\[](打断|加急)[\】\]]")
_PRIO = {"break": 0, "owner": 0.5, "rush": 1, "": 9}     # owner = 主人直接打字发来的消息
_MERGE_MAX = 8             # 一轮最多并进多少条排队的普通消息
_MERGE_CHARS = 12000       # 并进一轮的消息合计字数上限
_QUEUE_NOTE = {
    "break": "（打断：正在让这个会话正在跑的那一轮停下，随后立刻处理这条）\n\n",
    "rush": "（加急：这条已排到本会话队列最前面，当前这一轮结束后马上处理）\n\n",
    "": "（这个会话的上一条还没结束，这条排队等待…）\n\n",
}
_QUEUE_NOTE["owner"] = "（这是主人直接发来的消息：已排在所有机器人邮件前面，当前这一轮结束后马上处理）\n\n"
_ACK_NOTE = "已收到，正在处理…\n\n"
_MERGE_NOTE = "（干活时又收到 %d 条消息，已并进这一轮一起处理，不用再排队；内容重复的只按一条处理。）\n\n"
# 12-14：并进来的那几条已经从 Orca 的「已排队」里去掉了，聊天里就看不到它们原来写了什么。
# 所以在回答里放一个折叠块：默认只显示一行标题，点开才看到每条的原文。
# Orca 的回答区认 <details> 折叠块，条件是 <details> 单独占一行、下一行紧跟 <summary>标题</summary>。
# 想关掉：设环境变量 DOUBAO_MERGE_DETAILS=0。
_MERGE_DETAILS = os.environ.get("DOUBAO_MERGE_DETAILS", "1") != "0"
_MERGE_DETAIL_MAX = 2000          # 每条最多显示这么多字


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


_MAIL_TAG_RE = re.compile(r"──── From:[^\n]*?\(\s*([a-z_]+)\s*\)[^\n]*?────")
_MAIL_SUBJ_RE = re.compile(r"(?m)^[ \t]*Subject:[ \t]*(.+?)[ \t]*$")
_LABEL_START_RE = re.compile(r"^[（(]来自[:：]([^）)\n]{1,30})[）)]")
_MAIL_KIND = {"status": "回信", "question": "提问", "handoff": "派单", "escalation": "求救",
              "result": "交结果", "report": "报告"}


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





# ---- 12-13：回答里的文件路径让 Orca 显示成可以点击的链接 ------------------------------------
# 在 Orca 里实测（让豆包test 回显七种写法）：只有机器人的回答会自动变成链接；路径在磁盘上
# 存在、并且前后是空格，才会变成链接。另外，路径里点开头的文件夹（.tmp、.orca）前面的那个
# 反斜杠，在豆包窗口里会被当成排版符号吃掉，路径就错了。
# 这里做两件事：①路径按原样找不到时，在点开头的文件夹前补一个反斜杠再看，补了以后确实存在
# 才改用补好的；②路径前后各留一个空格。其它文字原样不动。想关掉：设环境变量 DOUBAO_PATH_FIX=0。
# ---- 12-13：回答里的文件路径让 Orca 显示成可以点击的链接 ------------------------------------
# 在 Orca 里实测（让豆包test 回显七种写法）：只有机器人的回答会自动变成链接；路径在磁盘上
# 存在、并且前后是空格，才会变成链接。另外，路径里点开头的文件夹（.tmp、.orca）前面的那个
# 反斜杠，在豆包窗口里会被当成排版符号吃掉，路径就错了。
# 这里做三件事：①路径按原样找不到时，在点开头的文件夹前补一个反斜杠再看，补了以后确实存在
# 才改用补好的；②路径前后各留一个空格；③不带盘符的路径（如 reports\x.md）在「同一段文字里
# 出现过的目录、这一轮消息里出现过的目录、会话的工作目录」下面找得到同一个文件时，写成
# 带盘符的完整路径。其它文字原样不动。想关掉：设环境变量 DOUBAO_PATH_FIX=0。
_WIN_PATH = r"[A-Za-z]:\\[^\s\"'`<>|，。；、）]*"
_PATH_TAIL = '）」』，。；：、！？)]};,.:!'
_PUNCT = r'!"#$%&\'()*+,\-./:;<=>?@\[\]^_`{|}~'
# 不带盘符的路径：至少有一层目录；前一个字符不能是字母、数字、点、斜杠（网址、日期不算）
_REL_PATH = r"(?<![\w.:/\\~-）」』，。；：、])[\w\-]+(?:[\\/][\w.\-]+)+"
_ANY_PATH = re.compile("(%s)|(%s)" % (_WIN_PATH, _REL_PATH))
_REL_FILE = re.compile(r"\.[A-Za-z0-9]{1,8}$")      # 最后一部分要像文件名（带扩展名）
_path_seen = {}           # 路径 -> (查过的时刻, 在不在)：同一个路径 60 秒内不重复查盘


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


def _fix_paths(text, bases=()):
    """把一段回答文字里能找到的文件路径整理成 Orca 认得的写法。bases：不带盘符的路径可能相对的目录。"""
    if not text or (":" not in text and "\\" not in text and "/" not in text):
        return text
    if os.environ.get("DOUBAO_PATH_FIX") == "0":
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


def _hold_from(text):
    """流式发送时，最后一个还没写完的词先不发：路径可能正写到一半，切开就没法整条处理。"""
    m = None
    for m in re.finditer(r"\S+", text):
        pass
    if m is None:
        return len(text)
    word = m.group()
    if "\\" in word or "/" in word or "://" in word or re.fullmatch(r"[A-Za-z]:", word):
        return m.start()
    return len(text)



def _hold_from(text):
    """流式发送时，最后一个还没写完的词先不发：路径可能正写到一半，切开就没法整条处理。"""
    m = None
    for m in re.finditer(r"\S+", text):
        pass
    if m is None:
        return len(text)
    word = m.group()
    if "\\" in word or "://" in word or re.fullmatch(r"[A-Za-z]:", word):
        return m.start()
    return len(text)


# ---- 12-13：把 Orca 自己扣着的排队消息并进这一轮 ------------------------------------------
# 机器人干活时新来的消息，Orca 不送给桥，扣在它自己的排队记录里，等这一轮干完才一条一条放出来，
# 于是一条消息占一轮；桥里原有的「排队合并」碰不到这些消息。这里在每一轮开始时只读 Orca 的排队表，
# 把这个机器人还排着、没被主人取消的几条直接并进这一轮；之后 Orca 再把它们一条条送来时只补回执。
# 主人在 Orca 里点过取消的，排队表里的状态会变成「已撤回」，不会并进来，所以取消是连着一起生效的。
_ORCA_QUEUE_DB = os.environ.get(
    "ORCA_QUEUE_DB",
    os.path.join(os.environ.get("APPDATA", r"C:\Users\fz\AppData\Roaming"), "orca", "agent-session-domain.db"))
_ORCA_QUEUE_STATES = ("queued", "waiting", "held", "pending")      # 还排着、没送出来的几种状态
_ORCA_MERGED_MAX = 12                                              # 一轮最多并几条
_ORCA_MERGED_TTL = 1800                                            # 「已并过」的记录留多久（秒）


def _qnorm(s) -> str:
    return re.sub(r"\s+", "", str(s or ""))


def _orca_agent_id() -> str:
    return (os.environ.get("ORCA_AGENT_SESSION_ID") or "").replace("orca_session_id:", "").strip().lower()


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


_ORCA_RUNTIME_JSON = os.environ.get(
    "ORCA_RUNTIME_JSON",
    os.path.join(os.environ.get("APPDATA", r"C:\Users\fz\AppData\Roaming"), "orca", "orca-runtime.json"))
_ORCA_QUEUE_WITHDRAW = os.environ.get("ORCA_QUEUE_WITHDRAW", "1") != "0"   # 设成 0 就不去掉排队里的消息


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


# 12-13：豆包自己的内容审核把这一轮拦下时，回答只有一句固定的话（「该内容涉嫌违反豆包使用规范…」）。
# 只把这一句交回去，发消息的机器人会以为事情已经办了。所以：
#   1. 回答后面写明「这一轮没有办成、没有执行任何内容」；
#   2. 这条消息是别的机器人发来的，就另外给那个机器人发一条通知：没有处理，需要的话重新发一遍。
# 审核本身是豆包那一侧的，桥不改消息内容、不替它重发，只把「没办成」这件事说清楚。
_REVIEW_BLOCK_RE = re.compile(r"^该内容涉嫌违反.{0,8}使用规范")
_REVIEW_BLOCK_NOTE = ("\n\n（这一轮没有办成：豆包自己的内容审核把这条消息拦下了，没有执行任何内容，"
                      "要办的事也没有开始。不要把它当成已经处理过。）")
_REVIEW_NOTICE_MARK = "内容审核把它拦下了"
# 豆包把这一轮的回答换成了内容审核提示时，让它在同一个对话里再答一遍用的话
_REVIEW_RETRY_Q = ("（桥的提示，不是新任务）你刚才的那条回答被豆包的内容审核拦下了，没有送出去，对方什么都没有收到。"
                   "请把刚才要回答的内容再说一遍，用平实的说法，先写结论和下一步。")


def _review_retry_prompt(q):
    """12-19：重答时把这一单的标识（#单号 / Subject）带上，免得豆包答成更早的旧单
    （#729 被审核拦下后重答成了 #724 的旧内容，发件人等不到回信）。"""
    s = re.sub(r"\s+", " ", q or "")
    m = re.search(r"#[0-9]{2,5}", s)
    tag = m.group(0) if m else ""
    subj = re.search(r"Subject:\s*([^\n]{0,50})", q or "")
    sub = re.sub(r"\s+", " ", subj.group(1)).strip() if subj else ""
    out = _REVIEW_RETRY_Q
    if tag or sub:
        out += "只答这一条（%s%s），不要重复更早的旧单。" % (tag, ("，主题 " + sub) if sub else "")
    return out
# 收到的消息本身带着审核提示：发消息的一方要发的正文被它那边的内容审核换掉了一部分
_REVIEW_IN_ONLY_NOTE = ("\n\n（这一条没有正文：发消息的一方的豆包内容审核把它要发的内容换成了那句提示，所以这里什么都没收到。这一条没有处理，不用等回答。）")
_REVIEW_IN_PART_NOTE = ("\n\n（提醒：这一轮收到的消息里混着豆包内容审核的那句提示，说明发消息的一方要发的正文有一部分没有送达。上面回答里涉及缺失部分的内容不要直接当成事实。）")
_REVIEW_IN_PART_Q = ("\n\n（注意：上面这条消息里出现了「该内容涉嫌违反豆包使用规范…」那句提示，那是发消息的一方被它那边的内容审核替换掉的部分，不是任务内容。缺失的部分不要猜、不要当成已经收到；收到的那部分照常处理，并在回答里说明哪一部分没有收到。）")
_review_notice_at = {}          # 对方名字 -> 最近发通知的时刻；同一个对方 10 分钟内最多 3 条，免得来回通知
_REVIEW_NOTICE_MAX = 3


def _has_review_text(text):
    """文字里有没有豆包内容审核的那句提示（整句，或者被截开后的碎片）。"""
    t = text or ""
    return "该内容涉嫌违反" in t or ("若有误判" in t and "反馈与举报" in t)


_REVIEW_FRAGS = ("该内容涉嫌违反", "请长按本条消息后点击", "反馈与举报", "若有误判", "进行反馈",
                "豆包使用规范", "使用规范")
_REVIEW_LABEL_RE = re.compile(r"[（(]来自[:：][^）)\n]{0,40}[）)]")


def _rest_after_review(text):
    """把「来自谁」和内容审核提示的碎片去掉以后剩下的字。"""
    t = _REVIEW_LABEL_RE.sub("", text or "")
    for f in sorted(_REVIEW_FRAGS, key=len, reverse=True):
        t = t.replace(f, "")
    return re.sub(r"[\s“”\"'‘’。，,、；;：:！!（）()]+", "", t)


def _is_review_block(answer):
    """豆包的回答是不是只有内容审核的那句提示（提示被截成几段、顺序错乱的也算）。
    纯函数，有测试覆盖（tests/test_urgent.py）。"""
    t = (answer or "").strip()
    if not t or len(t) > 400 or not _has_review_text(t):
        return False
    return not re.search(r"\w", _rest_after_review(t))


def _review_notice_text(me, raw, question, kind="block"):
    """发给「发消息的那个机器人」的通知正文。第一行写明来自谁（和机器人直发的规矩一样）。
    kind：block＝这一轮的回答被审核拦下；only＝收到的整条消息只有审核提示；part＝收到的消息里混着审核提示。"""
    head = re.sub(r"\s+", " ", question or "").strip()[:80] or "（空）"
    said = re.sub(r"\s+", " ", raw or "").strip() or "（没有取到）"
    if kind == "only":
        return ("（来自：%s）\n"
                "你发来的这一条我没有收到正文：整条消息只有豆包内容审核的那句提示（「该内容涉嫌违反豆包使用规范…」），"
                "说明你要发的内容在发出来之前就被换成了这句提示。这一条没有处理，不要当成已经发过。（这是自动通知，不是任务：你的内容被内容审核把它拦下了。）\n"
                "要办的事还需要办的话，请重新发一遍；重发后还是这样，就不要再重复发了，把这件事报告给主人。\n" % me)
    if kind == "part":
        return ("（来自：%s）\n"
                "你发来的这一条我只收到了一部分：正文里混着豆包内容审核的那句提示（「该内容涉嫌违反豆包使用规范…」），"
                "说明你要发的内容有一部分在发出来之前被换成了这句提示，没有送达。缺的那部分我没有看到，不要当成我已经知道。（这是自动通知，不是任务：你的内容被内容审核把它拦下了。）\n"
                "收到的那一条的开头：%s\n"
                "缺的部分需要我知道的，请重新发一遍；重发后还是这样，就不要再重复发了，把这件事报告给主人。\n"
                % (me, head))
    return ("（来自：%s）\n"
            "你发来的这一条我没有处理：豆包的内容审核把它拦下了，这一轮没有执行任何内容，不要当成已经办过。\n"
            "被拦的那一条的开头：%s\n"
            "豆包的原话：%s\n"
            "要办的事还需要办的话，请重新发一遍；重发后还被拦，就不要再重复发了，把这件事报告给主人。\n"
            % (me, head, said))


def _session_of_sender(name):
    """机器人名字 → 它的会话编号（对照表 senders.json）。查不到或重名就返回空，不发通知。"""
    want = (name or "").strip()
    hits = [k for k, v in _load_sender_map().items() if (v or "").strip() == want]
    return hits[0] if want and len(hits) == 1 else ""


def _own_name():
    me = (os.environ.get("ORCA_AGENT_SESSION_ID") or "").replace("orca_session_id:", "").strip().lower()
    return _load_sender_map().get(me, "")


# 通知发不出去时隔多久再试一次（秒，每次从上一次算起）。12-13 晚上 Orca 命令行发消息
# 坏了将近一个小时，只试一次的话，发消息的机器人就一直不知道自己那条没有送达。
_NOTICE_RETRY_WAIT = (0, 30, 90, 210, 300, 600)      # 前后加起来大约 20 分钟
_NOTICE_TIMEOUT = 25
_OK_TRUE_RE = re.compile(r'"ok"\s*:\s*true')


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


def _notify_review_block(name, question, raw, kind="block"):
    """告诉发消息的机器人「你那一条被豆包的内容审核拦下了，没有处理」。
    用本桥自己的会话身份发。发不出去只记日志，不影响这一轮。"""
    now = time.time()
    recent = [t for t in _review_notice_at.get(name, []) if now - t < 600]
    if len(recent) >= _REVIEW_NOTICE_MAX:
        log("内容审核拦截：给「%s」的通知 10 分钟内已有 %d 条，不再发" % (name, len(recent)))
        return False
    to = _session_of_sender(name)
    if not to:
        log("内容审核拦截：对照表里找不到「%s」对应的会话，没法通知它" % (name,))
        return False
    me = _own_name() or "对方"
    text = _review_notice_text(me, raw, question, kind)
    log("内容审核拦截：准备通知「%s」（会话 %s，%s）" % (name, to[:8], kind))
    ok = _orca_send_now(to, text)
    if not ok:
        log("内容审核拦截：通知「%s」几次都没发出去，不再试" % (name,))
    if ok:
        recent.append(now)
        _review_notice_at[name] = recent
    return ok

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


def _should_ack(kind: str, sent_by: str, raw: str) -> bool:
    """要不要先回一句「已收到，正在处理…」占位。

    只给真人直接在 Orca 里发的消息回；机器人邮件、群消息、整理记忆不加，
    免得把占位文字写进机器人之间的回信。纯函数，有测试覆盖。
    """
    return kind == "user" and not sent_by and _owner_typed(raw)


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


class WindowLock:
    """跨进程独占豆包窗口。拿不到就等，等的时候回调一次提示。"""

    def __init__(self, path=WINDOW_LOCK):
        self.path = _window_lock_path(path) if path == WINDOW_LOCK else path
        self.fh = None

    def acquire(self, on_wait=None, poll=2.0):
        import msvcrt
        said = False
        while True:
            try:
                fh = open(self.path, "a+", encoding="utf-8")
            except Exception as e:
                log("窗口锁打不开（不影响本轮）：%r" % (e,))
                return False
            try:
                # 必须锁固定位置（第 0 字节）。a+ 打开时指针在末尾，
                # 直接 locking 会各锁各的尾部字节，两个进程形同没锁（实测漏过）。
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                try:
                    fh.close()
                except Exception:
                    pass
                if not said and on_wait is not None:
                    said = True
                    try:
                        on_wait()
                    except Exception:
                        pass
                time.sleep(poll)
                continue
            self.fh = fh
            try:
                fh.seek(0)
                fh.truncate()
                fh.write("%d %s\n" % (os.getpid(), time.strftime("%Y-%m-%d %H:%M:%S")))
                fh.flush()
            except Exception:
                pass
            return True

    def release(self):
        import msvcrt
        if not self.fh:
            return
        try:
            self.fh.seek(0)
            msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
        except Exception:
            pass
        try:
            self.fh.close()
        except Exception:
            pass
        self.fh = None

@contextmanager
def _state_lock(path, timeout=10.0):
    """按文件路径命名的跨进程互斥量（Windows）。拿不到/非 Windows 就直接放行，不阻塞主流程。

    12-22：同一个豆包桥目录会被主人/分身/多个 bot 的桥进程（每轮一个进程）共用，
    chat_sessions.json / bot_chats.json / models.json 都是读-改-写；并发落盘会丢更新或
    留下半截 JSON。用命名互斥量把这些读写串起来，进程退出时系统自动释放。
    """
    if os.name != "nt":
        yield
        return
    handle = None
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        k32.CreateMutexW.restype = ctypes.c_void_p
        k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        k32.WaitForSingleObject.restype = ctypes.c_uint
        k32.ReleaseMutex.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        h = hashlib.md5(os.path.normcase(os.path.abspath(path)).encode("utf-8")).hexdigest()[:16]
        handle = k32.CreateMutexW(None, False, "DoubaoBridgeState_" + h)
        if handle:
            r = k32.WaitForSingleObject(handle, int(timeout * 1000))
            if r not in (0, 0x80):             # WAIT_OBJECT_0 / WAIT_ABANDONED
                log("等状态文件锁超时：%s（继续，不阻塞本轮）" % os.path.basename(path))
                k32.CloseHandle(handle)
                handle = None
    except Exception:
        handle = None
    try:
        yield
    finally:
        if handle:
            try:
                import ctypes
                k32 = ctypes.windll.kernel32
                k32.ReleaseMutex(handle)
                k32.CloseHandle(handle)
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


# 会话 → 豆包会话 id 的映射。桥是「每轮一个进程」，内存里的东西留不住，
# 必须落盘，否则下一轮又不知道要切回哪条会话（豆包桌面只有一个窗口，
# 显示的是用户最后点开的那条 —— 不钉住就会把话发进别的对话里）。
SESSION_MAP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "chat_sessions.json")


def _load_chat_map() -> dict:
    try:
        with open(SESSION_MAP, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _save_chat_map(sid: str, chat_id: str) -> None:
    if not chat_id:
        return
    # 跨进程读-改-写：锁住整段，避免两个 bot 同时收尾各写各的、把对方的映射冲掉
    with _state_lock(SESSION_MAP):
        m = _load_chat_map()
        if m.get(sid) != chat_id:
            m[sid] = chat_id
            try:
                _write_json_atomic(SESSION_MAP, m, indent=1)
            except Exception as e:
                log("保存会话映射失败：%r" % (e,))

# ------------------------------------------------------------ bot 会话复用
# 同一个 bot 的常驻设定（system prompt）没变时，没必要每次开新会话都把开头那
# 3000 字重发一遍：直接回到上次那条豆包会话继续聊（实测首轮能省 5-9 秒）。
# 设定变了（hash 不同）或复用到 BOT_CHAT_MAX_TURNS 轮，就重新开一条。
BOT_CHATS = os.path.join(HERE, "bot_chats.json")
# 同一 bot 复用同一条豆包会话的轮数上限。原来写死 12：聊满就换新会话，
# 之前的上下文全丢（12-06 用户报「会创建新的会话、不记得之前的内容」）。
# 现在默认 200 轮，实际只在设定变化时才换；要压低可用环境变量。
BOT_CHAT_MAX_TURNS = int(os.environ.get("DOUBAO_BOT_MAX_TURNS", "200"))


_WINPATH_RE = re.compile(r"[A-Za-z]:\\[^\s\"'*?<>|;,)]+")
_RUNTOK_RE = re.compile(r"\brun-[A-Za-z0-9]+")


def _norm_prompt(s: str) -> str:
    """抹掉每轮都会变的路径，只留真正的设定内容。

    Orca 把当前工作目录写进了 system prompt（如
    `...\\orca\\acp-tool-free\\run-PvkbNH`、`<用户目录>\\.orca\\bots\\bot-17`），
    每次 run 的目录都不一样；直接对整个文本取 hash 会导致「设定每轮都变」，
    永远判成首轮、每轮都重发 3000 字设定。归一化后同一 bot 才稳定命中。
    """
    s = _WINPATH_RE.sub("<PATH>", s or "")
    s = _RUNTOK_RE.sub("<RUN>", s)
    return re.sub(r"\s+", " ", s).strip()


# >>> orca-prompt
# 2026-12-15：公共的 Orca 请求解析已抽到 bridge_common.py（三座桥共用同一份，避免漂移）。
for _p in (HERE, os.path.dirname(HERE)):
    if _p and _p not in sys.path:
        sys.path.insert(0, _p)
import bridge_common as _bridge_common
from bridge_common import (
    _SYS_BLOCK_PREFIXES, _ONBOARD_HINTS, _ORCA_TAIL_MARKERS, _PING_CHARS,
    _orca_tail, _user_after_first_run_rules, _is_ping, _is_sys_block, _is_onboarding,
    _ROOM_RE, _ORIG_ROOM_RE, _clean_room_wrap, _extract_user_text,
)
_bridge_common.set_log(lambda _m: log(_m))
# <<< orca-prompt



PROMPT_DIR = os.environ.get("BRIDGE_PROMPT_DIR") or os.path.join(HERE, "prompts")
PROMPT_KEEP = int(os.environ.get("BRIDGE_PROMPT_KEEP", "300"))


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

SENDER_MAP_FILE = os.environ.get("DOUBAO_SENDER_MAP") or os.path.join(
    os.path.dirname(LOG_FILE) or HERE, "senders.json")
_UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def _load_sender_map():
    try:
        with open(SENDER_MAP_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _refresh_sender_map(names):
    """对照表里查不到这个会话编号时，向 Orca 现要一份最新的（同进程 30 秒内只试一次，见 orca_senders.refresh）。
    拿不到新表就原样返回 names。"""
    try:
        p = r"D:\Tools\orca-env"
        if p not in sys.path:
            sys.path.insert(0, p)
        import orca_senders
        fresh = orca_senders.refresh(names, path=SENDER_MAP_FILE)
        return fresh if fresh else names
    except Exception:
        return names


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
    return re.sub(r"\([^)]*\)", "", head).strip() or ""      # 没有编号：按原来写的名字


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


# 12-12 晚：机器人也可以用「普通对话」的方式给别的机器人发消息（orca agent send，以主人身份落进对方
# 的对话）。这种消息没有邮件头，Orca 传给桥的内容里也不写是谁发的（实测只带 sessionId），
# 桥分不出「主人打字」和「机器人直发」。两种办法认发件人：
#   1. 机器人把「（来自：自己的名字）」写在正文第一行；
#   2. 发消息的工具（orca_send.py 的回退直发、queue_dispatch 的 chat send）发出之前在记录文件里记一笔。
# 两种都没有的，照旧当作主人发来的。
SENT_LOG_FILE = os.environ.get("ORCA_SENT_LOG") or os.path.join(
    os.path.dirname(SENDER_MAP_FILE) or HERE, "sent-by-bot.jsonl")
_LABEL_RE = re.compile(
    r"^\s*(?:[\【\[](?:加急|打断)[\】\]]\s*)?[（(]来自[:：]\s*([^）)\n]{1,30})[）)]")   # 前面带【加急】也认
_LABEL_LEAD = re.compile(r"[（(]来自[:：]\s*[^）)\n]{1,30}[）)]\s*")              # 行首的「（来自：某某）」，认标记时跳过它


ORCA_DB_FILE = os.environ.get("ORCA_DB_FILE") or os.path.join(
    os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming"),
    "orca", "agent-session-domain.db")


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



def _label_sender(question):
    """正文第一行是不是机器人自己写的「（来自：某某）」；是就返回名字。"""
    m = _LABEL_RE.match(question or "")
    return m.group(1).strip() if m else ""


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



def _bot_key(sys_prompt: str) -> str:
    return hashlib.sha1(_norm_prompt(sys_prompt).encode("utf-8")).hexdigest()[:16]

def _bot_name_key(sys_prompt: str) -> str:
    """按 bot 名字算 key（与千问同口径）：重建同名 bot 时沿用同一条豆包会话。
    Orca 的设定里写着 `You are <名字>, a bot that runs in Orca.`"""
    m = re.search(r"You are ([^,\n]{1,40}),", _norm_prompt(sys_prompt) or "")
    return ("name:" + m.group(1).strip().lower()) if m else ""



def _cwd_key(cwd: str) -> str:
    """按 bot 目录记一条「上次用的豆包会话」。

    Orca 用 session/load 重开旧会话时不一定带来 systemPrompt（12-06 实测
    `systemPrompt=0 chars, 落盘=无`），算不出 bot_key 就会当成首轮、去豆包
    新建任务，之前聊的内容全丢。用 cwd（bot 目录）兜一层。
    """
    try:
        return "cwd:" + os.path.normcase(os.path.abspath(cwd or ""))
    except Exception:
        return "cwd:" + str(cwd or "")


def _is_wait_timeout(err: str) -> bool:
    """dbask 的返回像不像「等回答超时 / 被排在别人后面太久」。12-15 加：超时不再直接放弃。"""
    e = err or ""
    low = e.lower()
    return ("退出码 3" in e) or ("timeout" in low) or ("no-first-token" in low) or ("等待超时" in e) or ("queued-unsent" in e)


def _is_unsent_failure(err: str) -> bool:
    """dbask 的返回像不像「这条消息根本没送进豆包对话」。只有确认没送进去才允许重发原文。"""
    low = (err or "").lower()
    return (("queued-unsent" in low) or ("send-failed" in low)
            or ("send-unconfirmed" in low) or ("new-task-failed" in low))


def _is_sent_wait_timeout(err: str) -> bool:
    """原文已经送进豆包对话、只是在等答案时超时（首字超时/等待超时）—— 12-17。

    这种只能接着等答案，不能重发原文：12-17 16:30 派给豆包分身的 #413 真机回归跑了 80 分钟，
    期间页面 0 字，dbask 30 分钟首字超时退出后，桥把整条派单原文又点了两遍（17:01、17:32），
    机器人把同一条派单收了三遍、回了两遍「重复派单，同前」。只有没送进去的才重发。
    """
    e = err or ""
    if _is_unsent_failure(e):
        return False
    return ("退出码 3" in e) or ("no-first-token" in e.lower()) or ("等待超时" in e)


def _why_no_answer(err: str) -> str:
    """把 dbask 的退出码/内部原因翻成用户在 Orca 里能照着做的一句话。

    原来不管什么原因都回「豆包这次没返回内容，重发一次试试」，用户完全不知道
    是草稿挡着、窗口被挡住、还是会话被切走——重发一百次也是同一个结果。
    """
    e = err or ""
    if "queued-unsent" in e:
        return "豆包正在处理另一个任务，这一条已排在它后面，但等了很久还没轮到；稍后在这里重发一次"
    if "草稿" in e:
        return "豆包输入框里有没发出去的草稿，桥已经把它存进 drafts/ 了，正在覆盖重试"
    if "chat-switch" in e or "left-chat" in e:
        return "豆包那边会话被切走了，下一轮会重新新建"
    if "no-button" in e or "no-button" in e.lower() or "发送" in e:
        return "豆包这边没找到发送按钮（窗口是不是被最小化或被别的窗口挡住了？）"
    if "9222" in e or "connect" in e.lower() or "连不上" in e:
        return "连不上豆包（调试端口 9222 没开，需要带 --remote-debugging-port=9222 启动）"
    if "退出码 3" in e or "timeout" in e.lower():
        return "等答案超时了（豆包在跑长任务），稍后重发或者先看豆包窗口"
    if e:
        return "豆包没回话：%s" % e.replace("\n", " ")[:100]
    return "豆包这次没返回内容，重发一次试试"


def _load_bot_chats() -> dict:
    try:
        with open(BOT_CHATS, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _save_bot_chats(m: dict) -> None:
    try:
        _write_json_atomic(BOT_CHATS, m, indent=1)
    except Exception as e:
        log("保存 bot 会话表失败：%r" % (e,))


def _chat_claimed_by_other(cid, cwd=None):
    """12-20 会话隔离：这条豆包会话是否已被别的 bot 目录占用。
    同一个豆包客户端里几个 bot 共用窗口时，绝不允许两条会话绑同一个 chat_id。"""
    if not cid:
        return ""
    try:
        m = _load_bot_chats()
    except Exception:
        return ""
    mine = _cwd_key(cwd) if cwd else ""
    for k, rec in m.items():
        if not k.startswith("cwd:") or k == mine:
            continue
        if "\\acp-tool-free\\" in k or "\\temp\\" in k:
            continue
        if ((rec or {}).get("chat_id") or "") == str(cid):
            return k
    return ""


def _read_bot_chat_id(cwd: str):
    """读 bot 目录里的会话标记（bot_chats.json 被清/换机器时还能找回）。"""
    try:
        with open(os.path.join(cwd, ".doubao_chat_id"), encoding="utf-8") as f:
            return (f.read() or "").strip() or None
    except Exception:
        return None


def _write_bot_chat_id(cwd: str, chat_id: str) -> None:
    if not cwd or not chat_id:
        return
    try:
        with open(os.path.join(cwd, ".doubao_chat_id"), "w", encoding="utf-8") as f:
            f.write(chat_id)
    except Exception as e:
        log("写 bot 目录会话标记失败：%r" % (e,))


def _bump_bot_chat(key, chat_id, cwd="") -> None:
    if not chat_id:
        return
    with _state_lock(BOT_CHATS):
        m = _load_bot_chats()
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        if key:
            rec = m.get(key) or {}
            if rec.get("chat_id") != chat_id:
                m[key] = {"chat_id": chat_id, "turns": 1, "ts": ts}
            else:
                rec["turns"] = int(rec.get("turns") or 0) + 1
                rec["ts"] = ts
                m[key] = rec
        if cwd:
            ck = _cwd_key(cwd)
            crec = m.get(ck) or {}
            if crec.get("chat_id") != chat_id:
                m[ck] = {"chat_id": chat_id, "turns": 1, "ts": ts}
            else:
                crec["turns"] = int(crec.get("turns") or 0) + 1
                crec["ts"] = ts
                m[ck] = crec
            _write_bot_chat_id(cwd, chat_id)
        _save_bot_chats(m)


def _forget_bot_chat(key) -> None:
    if not key:
        return
    with _state_lock(BOT_CHATS):
        m = _load_bot_chats()
        if m.pop(key, None) is not None:
            _save_bot_chats(m)
            log("清掉 bot 会话记录 %s（下次重新开一条）" % key)


# ---------------------------------------------------------------- 模型目录
DBMODEL = _pick("DOUBAO_DBMODEL", os.path.join(HERE, "dbmodel.py"),
                os.path.join(os.path.dirname(DBASK), "dbmodel.py"),
                r"D:\Tools\db\v2\dbmodel.py")
CATALOG_CACHE = os.path.join(HERE, "models.json")
CATALOG_TTL = 6 * 3600

# 兜底清单（dbmodel.py 读不到豆包浮层时用），保证 Orca 里模型下拉始终有内容
FALLBACK_MODELS = [
    "自动", "豆包 2.1 Lite", "豆包 2.1 Pro", "DeepSeek V4.1 Flash", "GLM 5.4",
    "Qwen 4 Max", "Kimi K3.1 Pro", "Kimi K3.1 Pro 高速", "Kimi K3", "GLM 5.3",
    "GLM 5.3 Flash", "DeepSeek V4 Pro", "Qwen 3.8 Max", "Qwen 3.8 Flash",
    "MiniMax M4", "Step 5", "MiMo V2.6 Pro", "MiMo V2.6 Flash",
]
FALLBACK_EFFORTS = ["低", "中", "高", "极高", "最高"]


def _utf8_env():
    """子进程必须显式用 UTF-8 输出。

    Windows 下 Python 的 stdout 默认跟 locale 走（中文机器是 cp936），
    Orca 拉起桥时环境里通常没有 PYTHONUTF8，于是 dbmodel/dbask 打出来的
    中文会是 GBK 字节，父进程按 UTF-8 解就全成了「锟斤拷」。这里两边都钉死。
    """
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    # 12-07 09:36 实测：桥被杀掉时，子进程 dbask 变成孤儿，还握着 dbask.lock，
    # 之后每一轮新提问都要白等 10 分钟才放弃。把父进程 pid 告诉 dbask，
    # 父进程一死它就自己收手并释放锁（见 dbask.py 的 _parent_gone）。
    env["DBASK_DIE_WITH_PARENT"] = "1"
    env["DBASK_PARENT_PID"] = str(os.getpid())
    return env


def _run_dbmodel(args, timeout=45, extra_env=None):
    py = PYTHON if os.path.exists(PYTHON) else "python"
    env = _utf8_env()
    env.update(extra_env or {})
    try:
        proc = subprocess.run([py, DBMODEL] + args, stdin=subprocess.DEVNULL, creationflags=NO_WIN,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=env,
                              text=True, encoding="utf-8", errors="replace",
                              timeout=timeout)
    except Exception as e:
        log("dbmodel %r failed: %r" % (args, e))
        return None
    out = (proc.stdout or "").strip()
    if not out:
        log("dbmodel %r empty (rc=%s) err=%s" % (args, proc.returncode, (proc.stderr or "")[:200]))
        return None
    try:
        return json.loads(out.splitlines()[-1])
    except Exception:
        log("dbmodel %r bad json: %s" % (args, out[:200]))
        return None


NOT_MODEL_WORDS = list(FALLBACK_EFFORTS) + ["自动", "快速", "专家"]


def _looks_like_efforts(names) -> bool:
    """这份「模型清单」是不是其实一个模型名都没有，全是档位或模式。

    推理强度档位是「低 / 中 / 高 / 极高 / 最高 / 自动」；空白的新对话页上，模型按钮
    是「快速 / 专家」两个模式。2026-12-11 实测：共用的那个窗口停在一个空白新对话页上，
    读回来的「模型」就是这两个，被当成有效清单存进缓存，Orca 里模型下拉只剩
    「快速 / 专家」，怎么选都不是模型名。
    """
    ns = [str(n).strip() for n in (names or []) if str(n).strip()]
    if not ns:
        return False
    return all(n in NOT_MODEL_WORDS for n in ns)


CONV_URL = re.compile(r"doubao-chat/chat/\d+")


def _conversation_pages():
    """这个豆包里正在真实对话中的页面编号。空白的新对话页不算：那上面的模型按钮
    是「快速 / 专家」两个模式，读不出模型清单。"""
    cdp = (os.environ.get("DOUBAO_CDP") or "http://127.0.0.1:9222").rstrip("/")
    try:
        import urllib.request
        with urllib.request.urlopen(cdp + "/json/list", timeout=3) as fh:
            tabs = json.load(fh)
    except Exception as e:
        log("catalog: 列不出豆包的页面：%r" % (e,))
        return []
    return [t.get("id") for t in tabs
            if t.get("type") == "page" and CONV_URL.search(t.get("url") or "")]


def load_catalog(force=False, quick=False):

    """返回 {models, efforts, current_model, current_effort}，优先用缓存。

    注意：推理强度档位是**跟着模型走的**（有的模型只有「自动」一档），
    所以缓存里额外记一个 efforts_model；模型变了就得重读。
    """
    _prev = None
    if os.path.exists(CATALOG_CACHE):
        try:
            with open(CATALOG_CACHE, encoding="utf-8") as fh:
                data = json.load(fh)
            if (data.get("models") and not data.get("fallback")
                    and set(data.get("models") or []) != set(FALLBACK_MODELS)
                    and not _looks_like_efforts(data.get("models"))):
                if not force and (quick or time.time() - float(data.get("ts") or 0) < CATALOG_TTL):
                    # 12-14：新建机器人时 Orca 要先拿到模型清单才显示下拉。现读一次要十几秒
                    # （豆包窗口不在对话页时更久），下拉就一直显示「模型尚未加载」。
                    # quick 时先用上一次读到的清单回答，后台再重读（refresh_async）。
                    if quick:
                        log("catalog: 先用上一次读到的清单回答（%d 个模型），后台再重读" % len(data["models"]))
                    return data
                _prev = data
        except Exception:
            _prev = None
    data = {"ts": time.time(), "models": list(FALLBACK_MODELS),
            "efforts": list(FALLBACK_EFFORTS), "current_model": None, "current_effort": None,
            "efforts_model": None}
    # 2026-12-10 22:35：Orca 重启后第一次读清单，豆包浮层还没展开完，读回来的「模型」
    # 是「低 / 高 / 最高」三个档位。这份错清单被当成有效结果缓存 6 小时，Orca 里豆包的
    # 模型下拉就只剩这三项 —— 用户在里面怎么选，豆包都不会换模型（当天日志可查）。
    # 所以读回来先核对：像档位的不算数，隔一下再读，最多三次。
    res = None
    conv = None
    for _try in range(3):
        extra = None
        if _try >= 1:
            # 第 2 次起换到一个正在真实对话里的页面去读：空白新对话页上只有
            # 「快速 / 专家」两个模式，在同一个页面上重读多少次结果都一样。
            if conv is None:
                conv = _conversation_pages()
            if conv:
                extra = {"DOUBAO_CATALOG_PAGE": conv[(_try - 1) % len(conv)]}
        res = _run_dbmodel(["--list"], extra_env=extra)
        _ms = [m["name"] for m in (res or {}).get("models") or [] if m.get("name")]
        if (res or {}).get("ok") and _ms and not _looks_like_efforts(_ms):
            break
        if _ms:
            log("catalog: 读到的模型清单像档位（%s），第 %d 次不算，%s"
                % ("/".join(_ms[:4]), _try + 1,
                   "隔一下再读" if extra is None
                   else "换到对话页 %s 再读" % extra["DOUBAO_CATALOG_PAGE"][:8]))
        time.sleep(1.5)
        res = None
    if res and res.get("ok"):
        models = [m["name"] for m in res.get("models") or [] if m.get("name")]
        efforts = []
        for e in res.get("efforts") or []:
            raw = (e.get("raw") or "").replace("推理强度", "").strip()
            if raw:
                efforts.append(raw)
        if models and not _looks_like_efforts(models):
            data["models"] = models
        elif models:
            data["fallback"] = True
            log("catalog: 连读几次，模型清单都像档位，改用兜底清单（不写缓存，下次重读）")
        if len(efforts) >= 2:
            data["efforts"] = efforts
        cur = (res.get("current") or "").split("|")
        efforts = data.get("efforts") or []
        if cur:
            # 窗口太窄时按钮上只显示推理强度（「高」「快速」），没有模型名字。
            # 这不是模型名，不能当成「当前模型」报给 Orca，否则 Orca 的下拉会乱。
            first = cur[0].strip()
            data["current_model"] = (None if first in efforts or first in NOT_MODEL_WORDS
                                    else (first or None))
        if len(cur) > 1:
            data["current_effort"] = cur[1].strip() or None
        if data["current_model"]:
            data["efforts_model"] = data["current_model"]
        log("catalog refreshed: %d models, %d efforts, current=%s/%s"
            % (len(data["models"]), len(data["efforts"]),
               data["current_model"], data["current_effort"]))
    else:
        # 读不到时用兜底清单，但不写缓存：写了会被当成有效结果用 6 小时
        data["fallback"] = True
        log("catalog: 读不到豆包浮层，用兜底清单（不写缓存，下次重读）")
    if data.get("fallback") and _prev:
        # 这次没读到真的清单：用上一次读到的，不用兜底清单
        log("catalog: 这次没读到清单，沿用上一次读到的（%d 个模型）" % len(_prev.get("models") or []))
        return _prev
    if not data.get("fallback"):
        try:
            _write_json_atomic(CATALOG_CACHE, data, indent=1)
        except Exception:
            pass
    return data


def save_catalog(data):
    try:
        data["ts"] = time.time()
        _write_json_atomic(CATALOG_CACHE, data, indent=1)
    except Exception:
        pass


def persist_current(data):
    """只把「当前模型/档位」写回缓存，不动 ts（否则模型清单永远不会过期重读）。"""
    try:
        _write_json_atomic(CATALOG_CACHE, data, indent=1)
    except Exception:
        pass


def live_current():
    """读豆包桌面版输入框上真正显示的「模型 | 推理强度」。

    Orca 的 options 状态里有一条 adoptSatisfiedWrite：如果我们上报的
    currentValue 已经等于用户在下拉里选的值，Orca 会认为「已经满足」，
    **根本不发 session/set_config_option**。所以上报值必须是豆包的真实值，
    不能用缓存里的旧值——否则用户在 Orca 里选了模型，豆包这边不会动。
    """
    res = _run_dbmodel(["--current-json"], timeout=25)
    if not res or not res.get("ok"):
        return None, None
    parts = [p.strip() for p in (res.get("info") or "").split("|")]
    model = parts[0] if parts and parts[0] else None
    effort = parts[1] if len(parts) > 1 and parts[1] else None
    if model and model in list(FALLBACK_EFFORTS) + ["自动"]:
        # 窄窗口的按钮只显示推理强度，读不到模型名字：按「不知道」处理，别把「高」当成模型
        return None, effort or model
    return model, effort


# Orca 上次给这个机器人选的模型 / 推理强度，记在本桥自己的目录里。
# 为什么要记：Orca 只在「你选的值和桥上报的值不一样」时才发一次改模型；桥进程重启后
# 内存里的记录就没了，Orca 记录里也不一定存着（豆包的机器人就没有）。不记下来的话，
# 下一轮新建工作任务把豆包的模型重置成默认值以后，就没人把它切回去了。
CHOICE_FILE = os.path.join(HERE, "orca_choice.json")


def save_choice(model=None, effort=None):
    try:
        with _state_lock(CHOICE_FILE):
            data = {}
            if os.path.exists(CHOICE_FILE):
                with open(CHOICE_FILE, encoding="utf-8") as fh:
                    data = json.load(fh) or {}
            if model:
                data["model"] = model
            if effort:
                data["effort"] = effort
            data["ts"] = time.time()
            _write_json_atomic(CHOICE_FILE, data, indent=1)
    except Exception:
        pass


def load_choice():
    try:
        with open(CHOICE_FILE, encoding="utf-8") as fh:
            return json.load(fh) or {}
    except Exception:
        return {}



def log(msg: str) -> None:
    try:
        sys.stderr.write("[doubao-acp] %s\n" % msg)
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


SETTINGS_NAME = "DOUBAO.local.md"


def write_settings_file(cwd, text):
    """把 bot 的整份常驻设定落到工作区，首轮只注入开头 + 指路。

    豆包输入框吃不下几万字，之前一律截到 3000 字，后面的设定等于被丢掉；
    落成文件后，豆包（工作任务模式本来就能读写文件）需要细节时自己去读。
    """
    try:
        d = cwd if cwd and os.path.isdir(cwd) else HERE
        path = os.path.join(d, SETTINGS_NAME)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path
    except Exception as e:
        log("写常驻设定文件失败：%r" % (e,))
        return None


def meta_system_prompt(meta):
    """从会话请求的 _meta 里取出 Orca 给的常驻设定。

    Orca 把设定放在 _meta 里，外面的名字就是智能体在 Orca 里的编号：主豆包是 doubao，
    豆包分身是 doubao4、doubao5……以前这里只认 doubao 一个名字，分身的桥收不到设定，
    分身机器人就一直不知道自己是谁，只会报豆包默认的身份（12-10 实测）。
    """
    if not isinstance(meta, dict):
        return ""
    picked = ""
    for key, val in meta.items():
        if not isinstance(val, dict):
            continue
        try:
            text = (val.get("systemPrompt") or "").strip()
        except Exception:
            text = ""
        if not text:
            continue
        if key == "doubao":
            return text
        if not picked:
            picked = text
    return picked


# ---------------------------------------------------------------- dbask 调用

PROFILE_DB = os.path.join(os.environ.get("APPDATA", ""), "orca", "profiles",
                          "local-default", "profile-state.db")


FAMILY = {"doubao2": "doubao"}


def _family(agent):
    a = (agent or "").lower()
    return FAMILY.get(a, a)


def _all_bots():
    import json as _json
    import sqlite3
    con = sqlite3.connect("file:%s?mode=ro" % PROFILE_DB.replace("\\", "/"), uri=True)
    try:
        row = con.execute(
            "select payload from profile_state_documents where domain='botsNewerAgents'"
        ).fetchone()
    finally:
        con.close()
    return _json.loads(row[0]) if row else []


def _me(bots):
    """认领「我是哪个 bot」：桥的 cwd 就是 bot 目录，里面 bot.json 有 id。"""
    me_id, me_folder = None, os.path.basename(os.getcwd())
    bj = os.path.join(os.getcwd(), "bot.json")
    if os.path.isfile(bj):
        try:
            import json as _json
            with open(bj, encoding="utf-8") as fh:
                me_id = (_json.load(fh) or {}).get("id")
        except Exception:
            pass
    for b in bots:
        if me_id and b.get("id") == me_id:
            return b
    for b in bots:
        if b.get("folder") == me_folder:
            return b
    return None


def _launch_value(b, key):
    if not b:
        return None
    launch = b.get("launch") or {}
    if key == "model":
        return launch.get("model")
    if key == "effort":
        return (launch.get("options") or {}).get("effort")
    return None


def bot_setting(session_id, key):
    """读本 bot 的设置；自己没设就去同族原版借。

    为什么要借：Orca 新建 bot 时 launch 是空的，而运行中外部写库会被覆盖
    （写初值只能关掉 Orca，代价是断所有会话）。这里改成每轮开工前现借，
    不写库、不关 Orca，新建分身建好即继承原版的模型和推理强度。
    """
    try:
        bots = _all_bots()
        me = _me(bots)
        if not me:
            return None
        if key == "paused":
            return bool(me.get("paused"))
        val = _launch_value(me, key)
        if val:
            return val
        fam = _family(me.get("agent"))
        donor, score = None, None
        for b in bots:
            if b is me or _family(b.get("agent")) != fam:
                continue
            v = _launch_value(b, key)
            if not v:
                continue
            s = (1 if _launch_value(b, "effort") else 0, b.get("updatedAt") or 0)
            if score is None or s > score:
                donor, score = b, s
        if donor:
            log("本 bot 没设 %s，按同族继承自 %s" % (key, donor.get("folder")))
            return _launch_value(donor, key)
    except Exception as e:
        log("读 Orca 设置失败：%r" % (e,))
    return None


def run_dbask(question: str, new_task: bool, on_chunk=None, cancel_flag=None):
    """调 dbask.py 问豆包，返回 (ok, answer, error)。"""
    if not os.path.exists(PYTHON):
        PY = "python"
    else:
        PY = PYTHON
    args = [PY, DBASK, question, "--json",
            "--timeout", str(ASK_TIMEOUT),
            "--idle", str(ASK_IDLE),
            "--max-continue", str(ASK_MAX_CONTINUE)]
    if new_task:
        args.append("--new")
    log("ask: %s%s" % (question[:80], " (new task)" if new_task else ""))
    t0 = time.time()
    try:
        proc = subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=_utf8_env(),
            creationflags=NO_WIN,
            text=True, encoding="utf-8", errors="replace", bufsize=1)
    except Exception as e:
        return False, "", "启动 dbask 失败：%r" % (e,)
    log("spawned in %.2fs" % (time.time() - t0))

    out_lines = []
    err_lines = []

    def pump(stream, sink, tag):
        for line in stream:
            sink.append(line)
            if tag == "err":
                log("dbask: " + line.rstrip()[:300])

    t_out = threading.Thread(target=pump, args=(proc.stdout, out_lines, "out"), daemon=True)
    t_err = threading.Thread(target=pump, args=(proc.stderr, err_lines, "err"), daemon=True)
    t_out.start()
    t_err.start()

    while proc.poll() is None:
        if cancel_flag is not None and cancel_flag.is_set():
            try:
                proc.terminate()
            except Exception:
                pass
            return False, "", "cancelled"
        time.sleep(0.3)
    log("dbask exited rc=%s after %.2fs" % (proc.returncode, time.time() - t0))
    t_out.join(timeout=5)
    t_err.join(timeout=5)
    log("pumps joined after %.2fs (out=%d err=%d lines)" % (time.time() - t0, len(out_lines), len(err_lines)))

    answer = ""
    ok = False
    for line in reversed(out_lines):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                data = json.loads(line)
            except Exception:
                continue
            answer = data.get("answer") or ""
            ok = bool(data.get("ok")) or bool(answer.strip())
            break
    if not answer:
        tail = "".join(out_lines[-6:])[:400] or "".join(err_lines[-6:])[:400]
        return False, "", "豆包没返回答案（dbask 退出码 %s）：%s" % (proc.returncode, tail.strip())
    return ok, answer, ""


def run_dbask_stream(question: str, new_task: bool, want_model=None, want_effort=None,
                     on_event=None, cancel_flag=None, chat_id=None, win_key=None,
                     attach_only=False):
    """调 dbask --stream：边收事件边回调，返回 (ok, answer, error)。

    跟 run_dbask 的区别只有一个但很要命：不再等整段答案生成完才拿到文本，
    豆包每吐几个字就有一条 progress，桥立刻转给 Orca。

    win_key：Orca 的会话编号。取字脚本按它给这个会话单独开一个豆包窗口、单独排队。
    """
    if not os.path.exists(PYTHON):
        PY = "python"
    else:
        PY = PYTHON
    args = [PY, DBASK, question, "--stream",
            "--timeout", str(ASK_TIMEOUT),
            "--idle", str(ASK_IDLE),
            "--max-continue", str(ASK_MAX_CONTINUE)]
    if new_task:
        args.append("--new")
    if attach_only:
        args.append("--attach-only")
    if want_model:
        args += ["--want-model", str(want_model)]
    if want_effort:
        args += ["--want-effort", str(want_effort)]
    if chat_id:
        args += ["--chat-id", str(chat_id)]
    if win_key:
        args += ["--win-key", _safe_key(win_key)]
    log("ask(stream): %s%s%s" % (question[:80], " (new task)" if new_task else "",
                                 " (attach-only 只等不重发)" if attach_only else ""))
    t0 = time.time()
    try:
        proc = subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=_utf8_env(),
            creationflags=NO_WIN,
            text=True, encoding="utf-8", errors="replace", bufsize=1)
    except Exception as e:
        return False, "", "启动 dbask 失败：%r" % (e,)
    log("spawned in %.2fs" % (time.time() - t0))

    final = {"answer": "", "ok": False}
    err_tail = []

    def read_out():
        for line in proc.stdout:
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            if ev.get("type") == "final":
                final["answer"] = ev.get("answer") or ""
                final["ok"] = bool(ev.get("ok"))
            if on_event is not None:
                try:
                    on_event(ev)
                except Exception as e:
                    log("on_event failed: %r" % (e,))

    def read_err():
        for line in proc.stderr:
            line = line.rstrip()
            if line:
                err_tail.append(line)
                del err_tail[:-8]
                log("dbask: " + line[:300])

    t_out = threading.Thread(target=read_out, daemon=True)
    t_err = threading.Thread(target=read_err, daemon=True)
    t_out.start()
    t_err.start()

    while proc.poll() is None:
        if cancel_flag is not None and cancel_flag.is_set():
            # 暂停要真的传到豆包桌面端：写停止标记 → 等正在跑的 dbask 自己去按停/刷新
            # （它拿到标记后 0.5 秒内动手，整条链路一般 3~5 秒收尾）→ 超时才强杀兜底。
            # 标记按会话分开：只让这一轮停，别的会话照常干活。
            _write_stop_flag(win_key)
            give = time.time() + 12
            while proc.poll() is None and time.time() < give:
                time.sleep(0.2)
            if proc.poll() is None:
                log("dbask 没在 12 秒内自行停止，强制结束")
                try:
                    proc.kill()
                except Exception:
                    pass
            return False, "", "cancelled"
        time.sleep(0.2)
    log("dbask exited rc=%s after %.2fs" % (proc.returncode, time.time() - t0))
    t_out.join(timeout=5)
    t_err.join(timeout=5)

    if final["answer"]:
        return final["ok"] or True, final["answer"], ""
    tail = "".join(err_tail)[:400]
    return False, "", "豆包没返回答案（dbask 退出码 %s）：%s" % (proc.returncode, tail.strip())


# ---------------------------------------------------------------- ACP 服务

class AcpServer:
    def __init__(self):
        self.sessions = {}          # sessionId -> dict
        self.lock = threading.Lock()
        self.write_lock = threading.Lock()
        # 每个 Orca 会话一把：同一个会话一轮一轮来；不同会话各有各的豆包窗口，可以同时跑
        self.prompt_locks = {}
        # 每个会话一个带优先级的排队闸门（见 _TurnGate）：【打断】【加急】排到普通消息前面
        self.turn_gates = {}
        self._senders = {}       # (会话, 请求编号) -> 这条消息是谁发来的
        self._host_seen = {}     # (会话, 请求编号) -> (这一句的原文, 是不是已确认主人打字)
        self.current = None         # 正在跑的 prompt 线程信息
        self.active = 0             # 正在跑的轮数（stdin EOF 时据此决定要不要按停）
        self.mode = "default"       # 当前上报给 Orca 的权限模式（agent 侧取值）
        self.catalog = None
        self.intended = {}          # Orca 明确要求过的 model / effort
        self.reported = {}          # 上一次报给 Orca 的 model / effort

    def get_catalog(self, quick=False):
        if self.catalog is None:
            self.catalog = load_catalog(quick=quick)
        return self.catalog

    def config_options(self, refresh=False, quick=False):
        """当前会话的 configOptions。

        - mode 必须带 category='mode'，否则 Orca 读不到权限模式，会被判成
          「需要重新获取权限」而无限 evict 重启（已踩过）。
        - model / thought_level 分别是 Orca 的模型下拉和思考深度下拉。
        - currentValue 直接用缓存里已知的真实值。**不要在这里现读豆包**：
          每读一次就是一个 dbmodel 进程，缓存过期时还要点开浮层重读菜单（6 秒），
          session/new 会被卡住、模型下拉迟迟不出现。真实值由 refresh_async
          （后台读一次）和每轮 dbask 回报的 model 事件来纠正。
        """
        cat = self.get_catalog(quick=quick)
        models = cat.get("models") or list(FALLBACK_MODELS)
        efforts = cat.get("efforts") or list(FALLBACK_EFFORTS)
        if refresh:
            model, effort = live_current()
            if model:
                cat["current_model"] = model
                if effort:
                    cat["current_effort"] = effort
                persist_current(cat)
        # 读不到真实模型时（窄窗口），报 Orca 给这个机器人选的那个，别随便报列表第一个
        cur_model = (cat.get("current_model") or self.intended.get("model")
                     or load_choice().get("model") or models[0])
        cur_effort = cat.get("current_effort") or efforts[min(2, len(efforts) - 1)]
        if cur_effort not in efforts:
            efforts = list(efforts) + [cur_effort]
        self.reported = {"model": cur_model, "effort": cur_effort}
        mode_options = [
            {"value": "default", "name": "每次询问"},
            {"value": "fullAccess", "name": "完全访问"},
        ]
        if self.mode not in ("default", "fullAccess"):
            mode_options.append({"value": self.mode, "name": self.mode})
        return [
            {
                "id": "mode",
                "name": "权限模式",
                "type": "select",
                "category": "mode",
                "currentValue": self.mode,
                "options": mode_options,
            },
            {
                "id": "model",
                "name": "模型",
                "type": "select",
                "category": "model",
                "currentValue": cur_model,
                "options": [{"value": m, "name": m} for m in models],
            },
            {
                "id": "effort",
                "name": "推理强度",
                "type": "select",
                "category": "thought_level",
                "currentValue": cur_effort,
                "options": [{"value": e, "name": e} for e in efforts],
            },
        ]

    def apply_config(self, cfg_id, value):
        """切模型 / 推理强度：立刻回 Orca，真正切换丢后台。

        切换要起一个 dbmodel 子进程、点一遍豆包浮层，最长 60 秒。以前这里
        是**同步等**的：这期间 serve 主线程不读 stdin，Orca 发来的
        session/cancel 只能躺在管道里 —— 用户看到的就是「点了暂停，过好几秒
        才停」。现在先把 intended 记上、马上返回，后台切完再推一次
        config_option_update 把值纠正成真实值（adoptSatisfiedWrite 要求上报
        值必须等于应用真实值，否则 Orca 下次根本不发 set_config_option）。
        """
        if cfg_id not in ("model", "effort"):
            return True
        val = str(value)
        self.intended[cfg_id] = val
        if cfg_id == "model":
            self.model_ack_at = time.time()
        # 记下 Orca 给这个机器人选的值：桥重启、Orca 不再重发时，下一轮仍按它对齐
        save_choice(model=val if cfg_id == "model" else None,
                    effort=val if cfg_id == "effort" else None)
        # 连点两次下拉时，旧结果不能盖掉新结果
        gen = self._cfg_gen = getattr(self, "_cfg_gen", 0) + 1
        threading.Thread(target=self._apply_config_worker,
                         args=(cfg_id, val, gen), daemon=True).start()
        return True

    def _apply_config_worker(self, cfg_id, value, gen):
        try:
            res = _run_dbmodel(["--set-" + cfg_id, value], timeout=60)
        except Exception as e:
            log("apply %s=%r 异常：%r" % (cfg_id, value, e))
            return
        if gen != getattr(self, "_cfg_gen", 0):
            log("apply %s=%r 结果过期（中间又切过），丢弃" % (cfg_id, value))
            return
        ok = bool(res and res.get("ok"))
        info = (res or {}).get("info") or ""
        log("apply %s=%r ok=%s info=%s" % (cfg_id, value, ok, info))
        if not ok:
            # 12-19：失败时 info 是报错文案（如「浮层里没有…可选：['快速','专家']」），
            # 以前被当「当前值」写进 models.json → Orca 的模型/推理档位失效。
            return
        cat = self.get_catalog()
        if info:
            parts = info.split("|")
            efforts = cat.get("efforts") or list(FALLBACK_EFFORTS)
            if parts[0].strip() and parts[0].strip() not in efforts:
                cat["current_model"] = parts[0].strip()
            if len(parts) > 1 and parts[1].strip():
                cat["current_effort"] = parts[1].strip()
            if cfg_id == "model":
                # 档位清单是跟着模型走的，换了模型先标成未知，等这轮答完再补读
                cat["efforts_model"] = None
            persist_current(cat)
        opts = self.config_options(refresh=False)
        for sid in list(self.sessions.keys()):
            try:
                self.notify("session/update", {
                    "sessionId": sid,
                    "update": {"sessionUpdate": "config_option_update",
                               "configOptions": opts},
                })
            except Exception as e:
                log("apply 推 config_options 失败（%s）：%r" % (sid, e))

    def on_model_event(self, sid, model, effort, switched=None):
        """dbask 每轮开头回报的「豆包此刻真在用哪个模型」，照抄回给 Orca。

        模型对齐本身也搬进 dbask 了（在它 new_task 之后切，否则会被重置），
        这里只负责把真实值写进缓存、推给 Orca 的下拉。
        """
        cat = self.get_catalog()
        efforts = cat.get("efforts") or list(FALLBACK_EFFORTS)
        if model in efforts:
            # 「高」「快速」是推理强度，不是模型名：窗口太窄时按钮上只显示它，读不到模型。
            # 这时按「不知道真实模型」处理：沿用上一次读到的真实值，没有就读 Orca 选的那个，
            # 绝不把「高」当成模型名。
            effort = effort or model
            model = (cat.get("current_model") or self.intended.get("model")
                     or load_choice().get("model"))
            if model in efforts:
                model = None
        if model:
            cat["current_model"] = model
        if effort:
            cat["current_effort"] = effort
        persist_current(cat)
        if cat.get("current_model"):
            self.reported = {"model": cat["current_model"], "effort": cat.get("current_effort")}
            log("model: %r/%r%s" % (cat["current_model"], cat.get("current_effort"),
                                    "（本轮回切过）" if switched else ""))
        self.notify("session/update", {
            "sessionId": sid,
            "update": {
                "sessionUpdate": "config_option_update",
                "configOptions": self.config_options(refresh=False),
            },
        })

    def stop_generation(self, chat_id=None, win_key=None):
        """同步按停豆包桌面版里正在跑的那一轮。

        Orca 点暂停/停止时会发 session/cancel，但豆包自己不会停 —— 早先桥只是
        结束等待，桌面版还在那儿接着生成。**必须同步做**：Orca 发完 cancel 常常
        一秒内就断开 stdin，桥跟着退出，后台线程根本来不及跑。

        win_key：哪个会话要停。每个会话各有各的豆包窗口和停止标记，只停它那一个。
        """
        # ① 先写停止标记（毫秒级）：正在跑的 dbask 会自己轮询到并点停止
        _write_stop_flag(win_key)
        py = PYTHON if os.path.exists(PYTHON) else "python"
        # ② 直接连这个会话的窗口点一下（只找已经开着的窗口，不为按停新开）。
        #    先切回这条会话，否则点的是「当前显示的那个对话」，不是正在生成的那个。
        try:
            d = os.path.dirname(os.path.abspath(DBASK))
            if d not in sys.path:
                sys.path.insert(0, d)
            import dbask as _db
            _db.STREAM = True
            c = None
            try:
                c = _db.Cdp(key=_safe_key(win_key) or None, create=False)
                # dbask 的 emit() 会往 stdout 写内部事件（{"type":"stopped",...}），
                # 那不是 ACP 消息，混进协议流会让宿主读到无法识别的行。改道到 stderr。
                with redirect_stdout(sys.stderr):
                    v = _db.click_stop(c, chat_id=chat_id)
                log("已请求豆包停止生成（直接连接）：%r" % (v,))
                return True
            finally:
                if c is not None:
                    try:
                        c.ws.close()
                    except Exception:
                        pass
        except Exception as e:
            log("直接按停没成功（%r），退回起进程" % (e,))
        # ③ 兜底：起一个 dbask --stop（不抢锁，也不新开窗口）
        try:
            cmd = [py, DBASK, "--stop"]
            if chat_id:
                cmd += ["--chat-id", str(chat_id)]
            if win_key:
                cmd += ["--win-key", _safe_key(win_key)]
            r = subprocess.run(cmd, env=_utf8_env(),
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, timeout=10,
                               creationflags=NO_WIN,
                               text=True, encoding="utf-8", errors="replace")
            log("已请求豆包停止生成：%r" % ((r.stdout or "").strip()[-40:],))
            return True
        except Exception as e:
            log("停止豆包生成失败：%r" % (e,))
            return False

    def refresh_async(self, sid):
        """后台读一次豆包真实模型，读到了再推给 Orca。

        只做只读的 current() 读取，不点浮层（那要 5–6 秒，而且会话刚开始时
        点开会干扰第一条消息）。档位清单等这一轮答完再补。
        """
        def run():
            try:
                model, effort = live_current()
                if not model:
                    return
                cat = self.get_catalog()
                cat["current_model"] = model
                if effort:
                    cat["current_effort"] = effort
                persist_current(cat)
                log("refresh_async: current=%r/%r" % (model, effort))
                self.notify("session/update", {
                    "sessionId": sid,
                    "update": {
                        "sessionUpdate": "config_option_update",
                        "configOptions": self.config_options(refresh=False),
                    },
                })
            except Exception as e:
                log("refresh_async failed: %r" % (e,))

        threading.Thread(target=run, daemon=True).start()

    def after_turn_refresh(self, sid):
        """模型换过之后，档位清单可能不对了（有的模型只有「自动」一档）。

        放到这一轮答完之后再做：重读要真点开浮层，绝不能在豆包正在生成时点。
        """
        cat = self.get_catalog()
        if not cat.get("current_model") or cat.get("efforts_model") == cat.get("current_model"):
            return
        fresh = load_catalog(force=True)
        if not fresh or not fresh.get("models"):
            return
        fresh["current_model"] = cat.get("current_model") or fresh.get("current_model")
        # 12-12：这份档位就是豆包现在这个模型（也就是 Orca 选的那个）的档位，记成「已读」。
        # 以前这里不记：豆包窗口窄的时候读不出模型名，档位清单就一直被当成「还没为当前模型
        # 读过」，于是每一轮答完都重读一遍，每次 10 秒左右，还挡着下一条消息。
        fresh["efforts_model"] = fresh["current_model"]
        if cat.get("current_effort"):
            fresh["current_effort"] = cat["current_effort"]
            if fresh["current_effort"] not in (fresh.get("efforts") or []):
                fresh["efforts"] = list(fresh.get("efforts") or []) + [fresh["current_effort"]]
        self.catalog = fresh
        persist_current(fresh)
        log("after_turn_refresh: %d models / %d efforts for %r"
            % (len(fresh.get("models") or []), len(fresh.get("efforts") or []),
               fresh.get("current_model")))
        self.notify("session/update", {
            "sessionId": sid,
            "update": {
                "sessionUpdate": "config_option_update",
                "configOptions": self.config_options(refresh=False),
            },
        })


    # ---- 传输 ----
    def send(self, obj):
        line = json.dumps(obj, ensure_ascii=False)
        with self.write_lock:
            _REAL_STDOUT.write(line + "\n")
            _REAL_STDOUT.flush()

    def notify(self, method, params):
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def reply(self, rid, result=None, error=None):
        if rid is None:
            return          # 不是 Orca 发来的请求（桥自己发起的那一轮）：没有可回执的对象
        if error is not None:
            self.send({"jsonrpc": "2.0", "id": rid, "error": error})
        else:
            self.send({"jsonrpc": "2.0", "id": rid, "result": result if result is not None else {}})

    # ---- 方法 ----
    def handle(self, msg):
        method = msg.get("method")
        rid = msg.get("id")
        params = msg.get("params") or {}
        if method == "initialize":
            self.reply(rid, {
                "protocolVersion": PROTOCOL_VERSION,
                "agentCapabilities": {
                    "loadSession": True,
                    "promptCapabilities": {
                        "image": False,
                        "audio": False,
                        "embeddedContext": True,
                    },
                    # 12-14：Orca 新建 bot 前会先开一个临时会话读模型清单、读完删掉它。
                    # 桥不声明「能删会话」，Orca 就不读清单（日志：cannot delete a session, so it
                    # lists its models only in chats），下拉里一直是「模型尚未加载」。
                    "sessionCapabilities": {"delete": {}},
                },
                "authMethods": [],
            })
            return
        if method == "authenticate":
            self.reply(rid, {})
            return
        if method == "session/new":
            sid = "doubao-%s" % uuid.uuid4().hex[:16]
            meta = params.get("_meta") or {}
            sys_prompt = meta_system_prompt(meta)
            cwd = params.get("cwd") or os.getcwd()
            settings_file = write_settings_file(cwd, sys_prompt) if sys_prompt else None
            _new_chat = _load_chat_map().get(sid)
            _new_owner = _chat_claimed_by_other(_new_chat, cwd) if _new_chat else ""
            if _new_owner:
                log("!! 会话隔离：%s 已被 %s 占用，新会话 %s 不接管" % (_new_chat, _new_owner, sid))
                _new_chat = None
            with self.lock:
                self.sessions[sid] = {
                    "cwd": cwd,
                    "first": True,
                    "system_prompt": sys_prompt,
                    "settings_file": settings_file,
                    "chat_id": _new_chat,
                    "cancelled": threading.Event(),
                }
            log("session/new -> %s (cwd=%s, systemPrompt=%d chars, 落盘=%s)"
                % (sid, cwd, len(sys_prompt), settings_file or "无"))
            # 先拿缓存立刻回，模型下拉秒出；真实值在后台读到了再推
            self.reply(rid, {"sessionId": sid, "configOptions": self.config_options(quick=True)})
            self.refresh_async(sid)
            return
        if method == "session/load":
            # Orca 会用已保存的 sessionId 重新打开会话；豆包侧无法真正恢复上下文，
            # 这里按同一 sessionId 接管。能认出是哪个 bot 时直接回到它上次那条
            # 豆包会话，不要新开任务（新开就等于把之前的对话全忘了）。
            sid = params.get("sessionId") or ("doubao-%s" % uuid.uuid4().hex[:16])
            meta = params.get("_meta") or {}
            sys_prompt = meta_system_prompt(meta)
            cwd = params.get("cwd") or os.getcwd()
            settings_file = write_settings_file(cwd, sys_prompt) if sys_prompt else None
            _old_chat = _load_chat_map().get(sid)
            if not _old_chat and not sys_prompt:
                # 没带设定（Orca 重开旧会话时常见）：按 bot 目录找回上次的会话
                _old_chat = ((_load_bot_chats().get(_cwd_key(cwd)) or {}).get("chat_id")
                             or _read_bot_chat_id(cwd))
                if _old_chat:
                    log("session/load 没带设定，按目录找回豆包会话 %s" % _old_chat)
            _other_owner = _chat_claimed_by_other(_old_chat, cwd) if _old_chat else ""
            if _other_owner:
                log("!! 会话隔离：%s 已被 %s 占用，%s 不接管（当作新会话）" % (_old_chat, _other_owner, sid))
                _old_chat = None
            with self.lock:
                self.sessions[sid] = {
                    "cwd": cwd,
                    "first": not bool(_old_chat),
                    "system_prompt": sys_prompt,
                    "settings_file": settings_file,
                    "chat_id": _old_chat,
                    "cancelled": threading.Event(),
                }
            log("session/load -> %s (systemPrompt=%d chars, 落盘=%s, 复用=%s)"
                % (sid, len(sys_prompt), settings_file or "无", _old_chat or "无"))
            # 12-14：打开已有机器人的对话也一样，先用上一次读到的清单回答，后台再重读。
            # 实测缓存过期时现读要 23 秒，Orca 在这段时间里不把消息送给桥。
            self.reply(rid, {"configOptions": self.config_options(quick=True)})
            self.refresh_async(sid)
            return
        if method in ("session/delete", "session/close"):
            # 只是忘掉这个会话在桥里的记录，不动应用里的对话
            with self.lock:
                self.sessions.pop(params.get("sessionId"), None)
            self.reply(rid, {})
            return
        if method in ("session/set_mode", "session/set_session_mode"):
            self.reply(rid, {})
            return
        if method == "session/set_model":
            model = params.get("modelId") or params.get("model") or params.get("value")
            if model:
                self.apply_config("model", model)
            self.reply(rid, {"configOptions": self.config_options()})
            return
        # Orca 会发 session/set_config_option（mode / 权限等），必须应答，
        # 且返回的 configOptions 里要有一条 id=该 configId 的项，其 currentValue 必须等于请求值，
        # 否则 Orca 会报 "Permission mode could not be confirmed" 并关掉会话。
        if method in ("session/set_config_option", "session/update_config", "session/config"):
            log("set_config_option: %r" % (params,))
            cfg_id = params.get("configId") or "mode"
            value = params.get("value")
            is_bool = params.get("type") == "boolean" or isinstance(value, bool)
            if cfg_id == "mode":
                # 不同 Orca 槽位的权限值名不同（default/fullAccess/yolo/…），
                # 一律接受并回显，否则 Orca 报 Permission mode could not be confirmed
                if isinstance(value, str) and value:
                    self.mode = value
                self.reply(rid, {"configOptions": self.config_options()})
                return
            if cfg_id in ("model", "effort"):
                self.apply_config(cfg_id, value)
                self.reply(rid, {"configOptions": self.config_options()})
                return
            # 未知 configId：原样回显一条，避免 Orca 判死
            name = str(cfg_id)
            if is_bool:
                option = {"id": cfg_id, "name": name, "type": "boolean",
                          "currentValue": bool(value)}
            else:
                option = {"id": cfg_id, "name": name, "type": "select",
                          "currentValue": value if value is not None else "",
                          "options": [{"value": value, "name": str(value)}] if value is not None else []}
            self.reply(rid, {"configOptions": [option]})
            return
        if method == "session/cancel":
            sid = params.get("sessionId")
            with self.lock:
                sess = self.sessions.get(sid)
            if sess:
                sess["cancelled"].set()
            # 注意：Orca 的 cancel 常常发给一个新拉起的桥进程（那里面还没有这条会话），
            # 所以不能只在 sess 存在时才动手 —— 按停豆包是全局动作，谁收到都该执行。
            log("cancel: %s（本进程%s该会话）" % (sid, "有" if sess else "没有"))
            # 先把停止标记落下：正在跑的 dbask（可能在别的进程里）看到就会去按停/刷新。
            # 按会话分开写，只停这一个会话的那一轮。
            _write_stop_flag(sid)
            # 再直接连它的窗口点一次（不依赖 dbask 活着）
            # 新拉起的桥进程里没有 sess —— 那就回落到 chat_sessions.json 里钉住的会话，
            # 否则 chat_id=None 会去点「当前显示的对话」，把用户正看的那一轮误停掉。
            cancel_chat = (sess or {}).get("chat_id") or _load_chat_map().get(sid)
            if not cancel_chat:
                log("cancel: 没有钉住的豆包会话，按停只作用于这个会话窗口里正在生成的那条")
            self.stop_generation(cancel_chat, win_key=sid)
            # 关键：不能立刻 return —— Orca 发完 cancel 一秒内就关 stdin，桥跟着退出，
            # 而刷新会话要几秒钟才落地。这里守着等 dbask 把停止动作做完（最多 15 秒）。
            if self.active > 0:
                deadline = time.time() + 15
                while self.active > 0 and time.time() < deadline:
                    time.sleep(0.25)
            if rid is not None:
                self.reply(rid, {})
            return
        if method == "session/prompt":
            self.start_prompt(rid, params)
            return
        if rid is not None:
            # 未知但带 id 的方法：回一个空结果而不是报错，避免宿主把会话判死
            log("unknown method (replying {}): %s" % method)
            self.reply(rid, {})

    def start_prompt(self, rid, params):
        sid = params.get("sessionId")
        with self.lock:
            sess = self.sessions.get(sid)
        if not sess:
            self.reply(rid, error={"code": -32602, "message": "unknown sessionId"})
            return
        sess["cancelled"].clear()

        blocks = params.get("prompt") or []
        parts, user_parts = [], []
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text":
                _t = b.get("text") or ""
                parts.append(_t)
                if not _is_sys_block(_t):
                    user_parts.append(_t)
            elif b.get("type") == "resource_link":
                parts.append("[文件] %s" % (b.get("uri") or ""))
            elif b.get("type") == "resource":
                res = b.get("resource") or {}
                if res.get("text"):
                    parts.append(res["text"])
        question = "\n".join(p for p in parts if p).strip()
        log("prompt 结构：blocks=%d lens=%r head=%r tail=%r" % (
            len(parts), [len(x) for x in parts],
            question[:60].replace("\n", "\\n"), question[-60:].replace("\n", "\\n")))
        if not question:
            self.reply(rid, {"stopReason": "end_turn"})
            return
        _dump_prompt(params)
        # 宿主管控前缀的剥离与分类都在 _extract_user_text 里（纯函数，有测试覆盖）。
        # 加急/打断标记要在剥离之前、从原始文本里认（群历史是 JSON，剥完就只剩纯文字）。
        _raw = "\n".join(p for p in parts if p)
        prio = _urgent_kind(_raw)
        if prio:
            log("这条消息带【%s】标记，按优先级 %d 排队" % ("打断" if prio == "break" else "加急", _PRIO[prio]))
        question, _kind = _extract_user_text(parts, user_parts)
        # 是不是机器人用普通对话方式发来的：正文第一行的「（来自：某某）」，或者发消息的工具留的记录
        sent_by = ""
        _host = None
        if _kind == "user" and not ("──── From:" in _raw or "room message" in _raw):
            sent_by = _label_sender(question) or _recorded_sender(_raw)
            if not sent_by:
                _host = _typed_by_host(question)
                if _host is False:
                    # Orca 的记录里找到了这一句，上面没有「主人在窗口里打字」的标记：是别的会话发来的
                    # 再到别的会话的回答里找发消息的回执，能找到就写发件人的名字，找不到才写「机器人」
                    sent_by = "机器人"
                    try:
                        sent_by = _echo_sender(question) or "机器人"
                    except Exception:
                        pass
                    log("Orca 的记录里这一句不是主人打字发来的（没有 typedBy 标记），发件人查到是「%s」" % sent_by)
                elif _host is True:
                    log("Orca 的记录里这一句是主人在窗口里打字的（typedBy: host）")
        if sent_by:
            log("这条是机器人「%s」用普通对话方式发来的，不算主人发来的" % sent_by)
        if _kind == "user" and _orca_merged_done(question):
            # 这条之前还排在 Orca 里的时候，已经并进前面某一轮一起处理过了：只补回执，不重复处理
            log("这条已经并进前面某一轮一起处理过，不重复处理")
            try:
                self.send_chunk(sid, "（这条已经并进前面某一轮一起处理过了。）\n")
            except Exception:
                pass
            self.reply(rid, {"stopReason": "end_turn"})
            return
        if not prio and _kind == "user" and not sent_by and _owner_typed(_raw):
            # 主人直接打字发来的：排在所有机器人邮件（包括加急）前面
            prio = "owner"
            log("主人直接发来的消息，排在机器人邮件前面（优先级 %s）" % _PRIO[prio])
        # 这条是谁发来的：留给这一轮回答的最前面显示（整理记忆那种轮不显示）
        try:
            self._senders[(sid, rid)] = ("" if _kind == "tidy" else
                                         sent_by or _sender_name(_raw, _load_sender_map()))
        except Exception:
            self._senders[(sid, rid)] = ""
        self._host_seen[(sid, rid)] = (question if _kind == "user" else "", _host is True)
        if _kind == "sys_only":
            log("Orca 只发了宿主管控前缀、没有用户话，这一轮不发")
            sess["first"] = False
            self.send_chunk(sid, "（已收到这次的设定更新。）")
            self.reply(rid, {"stopReason": "end_turn"})
            return

        if _kind == "ping":
            log("用户只发了一个标点（%r），不叫豆包" % question)
            self.send_chunk(sid, "（我在，有具体的事直接说就行。）")
            self.reply(rid, {"stopReason": "end_turn"})
            return

        if _kind == "onboarding":
            # 首轮 onboarding：不叫豆包（它只会寒暄），也不消耗 first 标记，
            # 这样下一轮真问题时设定还在，会照常注入。
            log("Orca onboarding 轮（%d 字），不叫豆包" % len(question))
            self.send_chunk(sid, "（我在。直接说要做什么就行。）")
            self.reply(rid, {"stopReason": "end_turn"})
            return

        first = sess["first"] and _kind != "tidy"     # 整理记忆不涉及设定注入
        sess["first"] = False
        sys_prompt = (sess.get("system_prompt") or "").strip()
        if first and not sys_prompt and sess.get("chat_id"):
            # 没有设定可注入，但已经记住了这个 bot 的豆包会话：接着用，别新建。
            first = False
            log("这轮没有设定可注入，沿用已记住的豆包会话 %s" % sess["chat_id"])
        if not first and not sess.get("chat_id"):
            # 12-20 会话隔离：没有钉住的会话绝不能去认领「窗口当前显示的对话」，
            # 那可能是别的 bot 的会话（分身和分身2 就是这样串的）。强制新开一条。
            first = True
            log("!! 会话未钉住：强制新开豆包对话，不认领当前窗口的会话")
            if not sys_prompt and sess.get("_sys_prompt_full"):
                sys_prompt = sess["_sys_prompt_full"]
                sess["system_prompt"] = sys_prompt
        if first and sys_prompt:
            _namek = _bot_name_key(sys_prompt)
            _key = _namek or _bot_key(sys_prompt)
            sess["_bot_key"] = _key
            _rec = _load_bot_chats().get(_key) or {}
            if _namek and not (_rec or {}).get("chat_id"):
                # 迁移：老记录是按设定哈希存的，认到名字后继承过来，避免重建 bot 就换新对话
                _oldk = _bot_key(sys_prompt)
                if _oldk != _key:
                    _oldrec = _load_bot_chats().get(_oldk) or {}
                    if _oldrec.get("chat_id"):
                        _rec = _oldrec
                        with _state_lock(BOT_CHATS):
                            _all = _load_bot_chats()
                            _all[_key] = dict(_oldrec)
                            _save_bot_chats(_all)
                        log("会话记录迁移 %s -> %s" % (_oldk, _key))
            _cid = _rec.get("chat_id")
            if _cid and int(_rec.get("turns") or 0) < BOT_CHAT_MAX_TURNS:
                reuse_chat = _cid
                sess["chat_id"] = _cid
                first = False          # 不新建任务、也不重发设定
                log("设定未变（%s），复用豆包会话 %s（第 %d 轮），跳过注入"
                    % (_key, _cid, int(_rec.get("turns") or 0) + 1))
        if first and sys_prompt:
            # Orca 的 system prompt 里有一大段 `## Tools`（gh / linear / slack / orca CLI 用法）。
            # 豆包跑在浏览器里，既没有 shell 也发不出 orca 命令，这段对它是纯噪声：
            # 内联时裁掉，只保留身份与行为规则（原文照旧留在 settings_file 里指路）。
            _inline = sys_prompt
            _ti = _inline.find("\n## Tools")
            if _ti > 0:
                _nx = _inline.find("\n## ", _ti + 1)
                _inline = _inline[:_ti] + ("" if _nx < 0 else _inline[_nx:])
                log("首轮内联裁掉 Tools 段（%d 字 → %d 字）"
                    % (len(sys_prompt), len(_inline)))
            # 豆包输入框吃不下几万字：前 3000 字照旧内联（身份/职责通常都在开头），
            # 其余部分不丢——整份已落到工作区文件里，给它指路。
            head = _inline
            if len(_inline) > 3000:
                head = _inline[:3000] + "\n……（其余设定已省略）"
            pointer = ""
            if len(sys_prompt) > 3000 and sess.get("settings_file"):
                pointer = ("\n\n【完整常驻设定（共 %d 字）已写入本工作区文件：%s\n"
                           "需要细节时先用文件工具读它，再回答】"
                           % (len(sys_prompt), sess["settings_file"]))
            question = "【以下是你在这个对话里的常驻设定，请严格遵守】\n%s%s\n\n【用户消息】\n%s" % (
                head, pointer, question)
            # 设定原文留着：万一这一轮没送进去，下一轮要原样重注，不能丢
            sess["_sys_prompt_full"] = sys_prompt
            sess["system_prompt"] = ""
            log("首轮注入设定：内联 %d 字 / 全文 %d 字，文件 %s"
                % (len(head), len(sys_prompt), sess.get("settings_file") or "无"))

        if REPLY_RULE and _kind != "tidy" and REPLY_RULE_TEXT not in question:
            question = question + REPLY_RULE_TEXT

        def worker():
            # 同一个会话一轮一轮来（它只有一个豆包窗口）。带优先级：【打断】>【加急】>普通，
            # 同级先来先办。不带标记的和以前完全一样。
            gate = self.turn_gates.setdefault(sid, _TurnGate())
            q = question
            if prio == "break" and self._interrupt_running(sid):
                q = ("【打断】你正在做的那一轮已经被停下，没有做完。先按下面这条纠正处理，"
                     "再决定原来的活接着做、重做还是作废。\n\n" + question)

            def _wait_note():
                try:
                    self.send_chunk(sid, _QUEUE_NOTE[prio])
                except Exception:
                    pass
                log("排队：会话 %s 的上一轮还没结束，本条优先级=%s（pid=%d）"
                    % (sid, prio or "普通", os.getpid()))

            merged = gate.acquire(_PRIO[prio], on_wait=_wait_note,
                                  item=(rid, question.replace(REPLY_RULE_TEXT, "")), size=len(question))
            if merged is None:
                # 这条已并进前面那一轮一起处理，不用再单独跑；回执由那一轮结尾补
                return
            _cards = _orca_queue_waiting(_orca_agent_id(), question, True) if _kind == "user" else []
            _cards = _cards[:_ORCA_MERGED_MAX]
            if _cards:
                # Orca 自己扣着、还没送给桥的几条：直接读出来并进这一轮（主人取消过的不会被读出来）
                log("Orca 里还排着 %d 条发给这个机器人的消息，并进这一轮一起处理（已取消的不算）" % len(_cards))
                _orca_merged_mark([t for _p, t, _m in _cards])
                _orca_withdraw(_orca_agent_id(), [m for _p, _t, m in _cards])
                merged = list(merged or []) + [(None, t) for _p, t, _m in _cards]
            if merged:
                # 前面排着的几条普通消息并进这一轮：只叫醒豆包一次，结尾替它们各补一个回执
                log("排队的 %d 条消息并进这一轮一起处理（会话 %s）" % (len(merged), sid))
                try:
                    self.send_chunk(sid, _MERGE_NOTE % len(merged))
                except Exception:
                    pass
                q = ("【下面一共排了 %d 条消息，按先后顺序逐条看完后一并处理。】\n\n%s" % (
                    len(merged) + 1,
                    "\n\n────────────────\n【下一条排队的消息】\n".join(
                        [q] + [str(m[1]) for m in merged])))
            if prio == "break":
                # 上一轮是被上面按停的，停止标记还留着；这一轮是新的，不能一上来就被停
                sess["cancelled"].clear()

            # 跨进程锁：按会话分开。每个 Orca 会话各有各的豆包窗口，不同会话可以同时
            # 干活，不用互相等；同一个会话如果被重复打开（两个进程），仍然一轮一轮来。
            wl = WindowLock(_window_lock_path(sid))
            noted = []

            def _wait_note2():
                noted.append(1)
                try:
                    self.send_chunk(sid, "（这个会话的豆包窗口正被另一轮占用，这条排队等它跑完…）\n\n")
                except Exception:
                    pass
                log("跨进程锁：这个会话的豆包窗口被占用，排队等待（pid=%d）" % os.getpid())

            # 加急/打断的那一条勤快一点去看锁（0.25 秒一次），别和普通消息一样等 2 秒
            got = wl.acquire(on_wait=_wait_note2, poll=(0.25 if prio else 2.0))
            # 这一轮跑着的时候，盯着 Orca 的排队表：有没有【打断】被扣在里面（发的人没带立刻送达）
            _watch = threading.Event() if _kind == "user" else None
            if _watch is not None:
                threading.Thread(target=self._orca_break_watch, args=(sid, sess, _watch), daemon=True).start()
            sess["_merged_ack"] = list(merged)      # 并进来的那几条，这一轮答完就先替它们回执
            _review_in = ""
            if _has_review_text(q) and _REVIEW_NOTICE_MARK not in q:
                if not re.search(r"\w", _rest_after_review(q.replace(REPLY_RULE_TEXT, ""))):
                    _review_in = "only"         # 整条只有审核提示：没有正文可处理
                else:
                    _review_in = "part"         # 正文里混着审核提示：缺了一部分
            self.active += 1
            # 回答最前面先写这一轮回的是谁发来的消息（并进来的那几条的发件人也列上）
            from_ = []
            _merged_named = []        # 并进来的每一条：(发件人的名字, 原文)，回答里放折叠块用
            for _i, key in enumerate([(sid, rid)] + [(sid, m[0]) for m in merged]):
                n = self._senders.pop(key, "")
                _seen = self._host_seen.pop(key, None)
                if n == "你" and _seen and not _seen[1] and _seen[0]:
                    # 出回答前再查一次 Orca 的记录（这时这一句肯定已经写进去了）
                    try:
                        if _typed_by_host(_seen[0], wait=0) is False:
                            n = "机器人"
                            log("出回答前又查了一次 Orca 的记录：这一句不是主人打字发来的，回答上方不写「来自：你」")
                    except Exception:
                        pass
                if n == "机器人" and _seen and _seen[0]:
                    # 进来时还没找到发件人：出回答前再到别的会话的回答里找一次
                    try:
                        _who = _echo_sender(_seen[0])
                        if _who:
                            n = _who
                            log("出回答前找到了发件人：这一句是「%s」发来的" % _who)
                    except Exception:
                        pass
                if n and n not in from_:
                    from_.append(n)
                if _i:
                    _nm = n or _merged_sender_name(merged[_i - 1][1])
                    _merged_named.append((_nm, merged[_i - 1][1]))
            sess["_from_names"] = list(from_)      # 这一轮是哪些机器人发来的（内容审核拦截时要通知它们）
            if from_:
                self.send_chunk(sid, _incoming_line(from_[0], q) + "\n")
            if _should_ack(_kind, sent_by, _raw):
                # 12-21：豆包跑工具时页面可能长时间 0 字，Orca 里只剩转圈，主人以为没反应。
                # 先发一句占位，正文出来后再继续流式输出；只回主人直发的，不污染机器人邮件。
                try:
                    self.send_chunk(sid, _ACK_NOTE)
                    log("已给主人发占位提示：已收到，正在处理…")
                except Exception as e:
                    log("占位提示没发出去（不影响这一轮）：%r" % (e,))
            if _merged_named and _MERGE_DETAILS:
                try:
                    self.send_chunk(sid, _merge_details(_merged_named))
                except Exception as e:
                    log("并进来的消息折叠块没有发出去（不影响这一轮）：%r" % (e,))
            try:
                if _review_in == "only":
                    log("收到的这条消息只有豆包内容审核的提示，没有正文，不叫醒豆包：%r" % q.strip()[:60])
                    self.send_chunk(sid, _REVIEW_IN_ONLY_NOTE)
                    for _n in [n for n in from_ if n and n != "你"]:
                        threading.Thread(target=_notify_review_block, args=(_n, q, q, "only"), daemon=True).start()
                    self.reply(rid, {"stopReason": "end_turn"})
                    self._ack_merged(sess)
                elif _review_in == "part":
                    log("收到的消息里混着豆包内容审核的提示，正文不完整：%r" % q.strip()[:60])
                    sess["_review_in_part"] = True
                    self.send_chunk(sid, _REVIEW_IN_PART_NOTE)
                    self._run_prompt_turn(rid, sid, sess, q + _REVIEW_IN_PART_Q, first)
                else:
                    self._run_prompt_turn(rid, sid, sess, q, first)
            finally:
                if _watch is not None:
                    _watch.set()
                self.active -= 1
                if got:
                    wl.release()
                gate.release()
                self._ack_merged(sess)              # 正常答完时上面已经回执过，这里只补没回上的

        threading.Thread(target=worker, daemon=True).start()

    def _orca_break_watch(self, sid, sess, stop):
        """这一轮跑着的时候每 2 秒看一眼 Orca 的排队表。

        发消息的机器人如果没带「立刻送达」，【打断】会被 Orca 扣到这一轮干完才送，等于没打断。
        这里一发现就按打断办：记下它（之后 Orca 送来时只补回执）、停掉正在跑的这一轮、单独跑一轮处理它。
        """
        agent = _orca_agent_id()
        if not agent:
            return
        while not stop.wait(2.0):
            try:
                hit = [(t, m) for _p, t, m in _orca_queue_waiting(agent, "", True) if _urgent_kind(t) == "break"]
                if not hit:
                    continue
                text = hit[0][0]
                log("发现一条【打断】还扣在 Orca 的排队表里（发的时候没带立刻送达）：现在就停掉正在跑的这一轮，直接处理它")
                _orca_merged_mark([text])
                _orca_withdraw(agent, [hit[0][1]])
                if self._interrupt_running(sid):
                    threading.Thread(target=self._orca_break_turn, args=(sid, sess, text), daemon=True).start()
                return
            except Exception as e:
                log("盯 Orca 排队表里的【打断】出错，不再盯：%r" % (e,))
                return

    def _orca_break_turn(self, sid, sess, text):
        """排队表里的【打断】：等被打断的那一轮退出后，单独跑一轮处理它。"""
        gate = self.turn_gates.setdefault(sid, _TurnGate())
        gate.acquire(_PRIO["break"])
        sess["cancelled"].clear()          # 上一轮是被按停的，停止位还留着；这一轮是新的
        wl = WindowLock(_window_lock_path(sid))
        got = wl.acquire(poll=0.25)
        self.active += 1
        try:
            q = ("【打断】你正在做的那一轮已经被停下，没有做完。先按下面这条纠正处理，"
                 "再决定原来的活接着做、重做还是作废。\n\n" + text)
            if REPLY_RULE and REPLY_RULE_TEXT not in q:
                q = q + REPLY_RULE_TEXT
            _n = _label_sender(text) or ""
            if _n:
                self.send_chunk(sid, "（来自：%s）\n" % _n)
            log("处理排队表里的【打断】，单独跑一轮（%d 字）" % len(q))
            self._run_prompt_turn(None, sid, sess, q, False)
        except Exception as e:
            log("处理排队表里的【打断】出错：%r" % (e,))
        finally:
            self.active -= 1
            if got:
                wl.release()
            gate.release()

    def _ack_merged(self, sess):
        """并进这一轮的几条消息：内容已随这一轮一起处理，替它们各回执一次（只回一次）。

        12-12：原来要等这一轮答完后的模型清单重读做完才回执，并进来的那几条要多等十几秒。
        """
        for _m in sess.pop("_merged_ack", None) or []:
            if not _m[0]:
                continue          # 从 Orca 排队表里直接并进来的：没有对应的回执编号，不用补
            try:
                self.reply(_m[0], {"stopReason": "end_turn"})
            except Exception:
                pass


    _IMG_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp",
                "image/gif": "gif", "image/bmp": "bmp"}

    def _emit_file(self, sid, ev):
        """豆包的附件卡片：正文里只有文件名，把地址一并给出去。"""
        name = (ev.get("name") or "文件").strip()[:60]
        url = (ev.get("url") or "").strip()
        if not url:
            return
        self.send_chunk(sid, "\n（附件：%s → %s）\n" % (name, url))
        log("附件：%s -> %s" % (name, url))

    def _emit_image(self, sid, sess, ev):
        """豆包回答里的图片：落盘到工作区 images/，再发一段 markdown 图片。

        Orca 的 ACP 客户端只吃 text 内容块（asar 里 `content.type === "text"` 才
        累加），所以图片只能走 markdown。指向本地绝对路径的 `![](D:/…)` 在
        Electron 渲染进程里通常加载不出来（file:// 被拦），所以这里内联 data URL，
        同时把落盘路径写出来备查。
        """
        data = ev.get("data") or ""
        raw, mime = b"", "image/png"
        if data.startswith("data:") and "," in data:
            head, _, b64 = data.partition(",")
            if ";" in head:
                mime = head[5:head.index(";")] or mime
            import base64
            try:
                raw = base64.b64decode(b64)
            except Exception:
                raw = b""
        if not raw:
            src = ev.get("src") or ""
            if src:
                self.send_chunk(sid, "\n\n![图片](%s)\n" % src)
                log("图片只有外链：%s" % src[:120])
            return

        d = os.path.join(sess.get("cwd") or HERE, "images")
        try:
            os.makedirs(d, exist_ok=True)
        except Exception:
            pass
        ext = self._IMG_EXT.get(mime, "png")
        fn = time.strftime("%Y%m%d-%H%M%S") + "-%03d.%s" % (
            int(time.time() * 1000) % 1000, ext)
        path = os.path.join(d, fn)
        try:
            with open(path, "wb") as f:
                f.write(raw)
        except Exception as e:
            log("图片写盘失败：%r" % (e,))
            path = ""
        log("图片落盘：%s（%d 字节，%s）" % (path or "未写", len(raw), mime))

        b64 = data.split(",", 1)[1] if data.startswith("data:") else ""
        size_kb = max(1, len(raw) // 1024)
        dim = "%dx%d" % (int(ev.get("w") or 0), int(ev.get("h") or 0))
        # 默认只给落盘路径：Orca 的聊天面板目前没有图片渲染（renderer 里没有 <img>），
        # 直接内联 data URL 只会甩出一大串 base64。想要它试试内联就设
        # DOUBAO_IMAGE_INLINE=1（小于 ~300KB 的图才内联）。
        if os.environ.get("DOUBAO_IMAGE_INLINE") == "1" and b64 and len(b64) <= 400_000:
            self.send_chunk(sid, "\n\n![图片](data:%s;base64,%s)\n\n（已存为文件：%s）\n"
                            % (mime, b64, path or "未落盘"))
        elif path:
            self.send_chunk(sid, "\n\n（豆包回了张图，%s %s，已存到： %s ）\n"
                            % (dim, "%d KB" % size_kb, _md_path(path)))
        else:
            self.send_chunk(sid, "\n\n（豆包回了张图，%s %s，但没拿到字节）\n"
                            % (dim, "%d KB" % size_kb))

    def send_chunk(self, sid, text):
        if not text:
            return False
        self.notify("session/update", {
            "sessionId": sid,
            "update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": text},
            },
        })
        return True

    def _interrupt_running(self, sid) -> bool:
        """【打断】：让这个会话正在跑的那一轮立刻停下，和 Orca 点暂停走同一条路。

        返回有没有停掉一轮。没停过的话，后面那条消息就当普通消息发，不提「你被打断过」。
        """
        with self.lock:
            sess = self.sessions.get(sid)
        gate = self.turn_gates.get(sid)
        hit = False
        if gate is not None and gate.busy:
            # 本进程里有轮在跑：置停止位（跑着的那一轮 0.2 秒内看到就去按停），再落一个
            # 停止标记兜底 —— 万一这期间又来了条普通消息，它开头会把停止位清掉。
            if sess is not None:
                sess["cancelled"].set()
                sess["_break_hit"] = True
            _write_stop_flag(sid)
            hit = True
        else:
            # 本进程没在跑。同一个会话要是被别的进程重复打开，那一轮在别人手里：
            # 看窗口锁上记的进程号，还活着就写标记、直接连窗口按停。
            holder = 0
            try:
                with open(_window_lock_path(sid), "r", encoding="utf-8", errors="replace") as f:
                    holder = int((f.read().split() or ["0"])[0])
            except Exception:
                holder = 0
            if holder and holder != os.getpid() and _pid_alive(holder):
                _write_stop_flag(sid)
                threading.Thread(
                    target=self.stop_generation, args=((sess or {}).get("chat_id"),),
                    kwargs={"win_key": sid}, daemon=True).start()
                hit = True
        log("打断 %s：%s" % (sid, "已让正在跑的那一轮停下" if hit else "现在没有在跑的轮，按加急处理"))
        return hit

    def _run_prompt_turn(self, rid, sid, sess, question, first):
        """一轮问答：流式转发 + 结束后补档位清单。"""
        sent = {}          # round -> 已经原样发给 Orca 的那段前缀
        first_round = {"v": True}

        _dirs = _path_dirs(question, sess.get("cwd"))     # 不带盘符的路径可能相对的目录
        def push(rnd, text, final=False):
            """把「当前轮的全文」按前缀增量发出去。

            豆包流式输出时文本只会往后长，发增量即可；万一它重写/回退，
            这一版就先不发，等 round_end 的全文兜底，避免出现重复文字。
            """
            if not text:
                return
            prev = sent.get(rnd)
            if prev is None:
                prev = ""
                sent[rnd] = ""
                if not first_round["v"] and rnd > 0:
                    self.send_chunk(sid, "\n\n")
                first_round["v"] = False
            # 表格在生成过程中会整块重排（行/列补齐），前缀必然对不上；
            # 这时边生成边发只会发出半截表头，且把 round_end 的全文也一起丢掉。
            # 所以含表格的回复先不发，等 round_end 一次发完。
            if not final and re.search(r"(?m)^\s*\|", text):
                return
            if not final:
                # 最后一个还没写完的词先不发，等它写完（后面出现空格）或这一轮收尾再发
                text = text[:_hold_from(text)]
            if not text.startswith(prev):
                if not final:
                    return
                # 收尾时仍对不上：按最长公共前缀补发剩余部分，宁可重复也不能丢
                _i, _n = 0, min(len(prev), len(text))
                while _i < _n and prev[_i] == text[_i]:
                    _i += 1
                delta = text[_i:]
                if delta:
                    self.send_chunk(sid, _fix_paths(delta, _dirs))
                    sent[rnd] = text
                return
            delta = text[len(prev):]
            if delta and not sess["cancelled"].is_set():
                self.send_chunk(sid, _fix_paths(delta, _dirs))
                sent[rnd] = text

        def on_event(ev):
            t = ev.get("type")
            try:
                if t in ("progress", "round_end"):
                    push(int(ev.get("round") or 0), ev.get("text") or "",
                         final=(t == "round_end"))
                elif t == "chat":
                    cid = ev.get("chat_id")
                    if cid:
                        _owner = _chat_claimed_by_other(cid, sess.get("cwd"))
                        if _owner:
                            log("!! 会话隔离：拒绝把 %s 钉给 %s（已被 %s 占用）" % (cid, sess.get("cwd") or "?", _owner))
                        else:
                            sess["chat_id"] = cid
                            _save_chat_map(sid, cid)
                            log("钉住豆包会话：%s" % cid)
                elif t == "model":
                    self.on_model_event(sid, ev.get("model"), ev.get("effort"),
                                        ev.get("switched"))
                elif t == "file":
                    self._emit_file(sid, ev)
                elif t == "image":
                    self._emit_image(sid, sess, ev)
            except Exception as e:
                log("on_event failed: %r" % (e,))

        pin_chat = None if first else sess.get("chat_id")
        if not first and not pin_chat:
            # 没有钉住会话（任务模式的 URL 里可能解析不到 id）：不硬拒，
            # 交给 dbask 认领「当前显示的会话」并把 chat 事件带回来。
            # 真正的防线在 dbask：发送前核对会话、切走就切回、点不上就放弃。
            log("本轮还没有钉住的豆包会话，交给 dbask 认领当前会话")
        want_model = (self.intended.get("model")
                      if (time.time() - float(getattr(self, "model_ack_at", 0) or 0)) <= 10
                      else None)
        want_effort = self.intended.get("effort") or bot_setting(sid, "effort")
        if first:
            # 第一轮会「新建工作任务」，豆包会把模型重置成默认值。这一轮不管隔了多久，
            # 都按 Orca 给这个机器人选的模型切回去：先看 Orca 刚发的，再看本桥记下的，
            # 最后看 Orca 机器人记录里的。不这样做的话，改完模型隔一会儿再发第一句，
            # 这一轮就用默认模型跑完了（用户在 Orca 里改的等于白改）。
            choice = load_choice()
            want_model = (want_model or self.intended.get("model") or choice.get("model")
                          or bot_setting(sid, "model"))
            want_effort = want_effort or choice.get("effort") or bot_setting(sid, "effort")
            if want_model:
                log("第一轮按 Orca 选的模型对齐：%r/%r" % (want_model, want_effort))
        if not want_model:
            # Orca 不再推模型时（上报值对不上），按 bot 记录兜底，避免死循环。
            want_model = bot_setting(sid, "model")
        ok, answer, err = run_dbask_stream(
            question, new_task=first,
            want_model=want_model,
            want_effort=want_effort,

            on_event=on_event, cancel_flag=sess["cancelled"],
            chat_id=pin_chat, win_key=sid)
        # 12-15：等豆包回答超时（常见于豆包还在跑上一个长任务）时不要立刻把这条消息丢掉——
        # 过一会儿再接着看；长任务无论跑多久都一直等它答完（默认不设次数上限，
        # 只在这个会话被取消时停）。要设上限可给 DOUBAO_TIMEOUT_RETRIES > 0。
        # 12-17：原文已经送进对话的（首字超时/等待超时）只「接着等答案」，绝不再点一遍发送——
        # 重发原文会让机器人把同一条派单收好几遍、回好几遍（#413 被点了 3 遍、回 2 遍）；
        # 只有确认没送进去的（queued-unsent / send-unconfirmed 等）才重发原文。
        _tries = 0
        _retry_cap = int(os.environ.get("DOUBAO_TIMEOUT_RETRIES", "0") or "0")
        _retry_notified = False
        while ((not answer or not str(answer).strip()) and (not sent) and err
               and _is_wait_timeout(err) and err != "cancelled"
               and (_retry_cap <= 0 or _tries < _retry_cap)
               and not sess["cancelled"].is_set()):
            _tries += 1
            _rw = int(os.environ.get("DOUBAO_TIMEOUT_RETRY_WAIT", "60"))
            _attach = _is_sent_wait_timeout(err)
            if _attach:
                log("等待超时（%s），%d 秒后第 %d 次只等答案、不重发（原文已发进对话，豆包还在跑）" % ((err or "")[:80], _rw, _tries))
            else:
                log("上次没送进去（%s），%d 秒后第 %d 次重发原文" % ((err or "")[:80], _rw, _tries))
            if not _retry_notified:
                _retry_notified = True
                self.send_chunk(sid, "\n\n（等豆包回话超时了，豆包可能还在跑上一个任务；先不放弃，每隔 %d 秒自动再看一次，直到它答完或这一轮被取消…）\n" % _rw)
            _t_end = time.time() + _rw
            while time.time() < _t_end and not sess["cancelled"].is_set():
                time.sleep(0.5)
            if sess["cancelled"].is_set():
                break
            try:
                ok, answer, err = run_dbask_stream(
                    question, new_task=False, want_model=want_model, want_effort=want_effort,
                    on_event=on_event, cancel_flag=sess["cancelled"],
                    chat_id=sess.get("chat_id") or pin_chat, win_key=sid,
                    attach_only=_attach)
            except Exception as _e:
                err = repr(_e)
        # 用户在桌面版换过模型（超过 10 秒）→ 不强制切回，改为读真实值回推给 Orca
        if (time.time() - float(getattr(self, "model_ack_at", 0) or 0)) > 10:
            try:
                self.refresh_async(sid)
            except Exception:
                pass

        # 首轮（带常驻设定的那条）如果没拿到答案，把它补回来：
        # 设定没送进去，后面每一轮豆包都不知道自己是谁，表现就是「串消息 / 答非所问」。
        # 所以这里不放弃 —— 把设定放回队列，下一轮重新注入。
        if first and not answer and err != "cancelled":
            full = sess.get("_sys_prompt_full") or ""
            if full:
                sess["system_prompt"] = full
                sess["first"] = True
                log("首轮设定没送进去（%s），已放回队列，下一轮重新注入" % (err or "")[:80])

        # 豆包把这一轮的回答换成了内容审核提示：等回答的那一方等于什么都没收到。
        # 让豆包在同一个对话里再答一遍（每一轮只补一次）；补的这次还是被拦，就按原来那样
        # 写明这一轮没有办成，并通知发消息的机器人。
        if _is_review_block(answer) and err != "cancelled" and not sess.get("_review_retry_done"):
            sess["_review_retry_done"] = True
            log("回答被内容审核拦下，让豆包重答一次")
            self.send_chunk(sid, "\n\n（豆包的内容审核把刚才这条回答拦下了，对方收不到。让豆包重答一次。）\n\n")
            sent.clear()
            _ans, _err2 = "", ""
            try:
                _ok2, _ans, _err2 = run_dbask_stream(
                    _review_retry_prompt(question), new_task=False, want_model=want_model, want_effort=want_effort,
                    on_event=on_event, cancel_flag=sess["cancelled"],
                    chat_id=sess.get("chat_id") or pin_chat, win_key=sid)
            except Exception as e:
                _err2 = repr(e)
            if _ans and not _is_review_block(_ans) and _err2 != "cancelled":
                answer = _ans
                log("重答拿到了可发的回答（%d 字）" % len(_ans))
                # 12-19：重答里连本单号都没提到（答成旧单）→ 再明确问一次
                _tag = re.search(r"#[0-9]{2,5}", question or "")
                if _tag and _tag.group(0) not in (_ans or ""):
                    log("重答没提到 %s，像是答成了旧单，再明确问一次" % _tag.group(0))
                    sent.clear()
                    _ans3, _err3 = "", ""
                    try:
                        _ok3, _ans3, _err3 = run_dbask_stream(
                            ("（桥的提示，不是新任务）你刚才重答的内容没提到 %s，像是答了更早的旧单。"
                             "请只回答 %s 这一条（%s）的结论和下一步；回信里用包号、字段名说事，避开容易被审核的支付类字眼。")
                            % (_tag.group(0), _tag.group(0), re.sub(r"\s+", " ", (question or ""))[:160]),
                            new_task=False, want_model=want_model, want_effort=want_effort,
                            on_event=on_event, cancel_flag=sess["cancelled"],
                            chat_id=sess.get("chat_id") or pin_chat, win_key=sid)
                    except Exception as e:
                        _err3 = repr(e)
                    if _ans3 and not _is_review_block(_ans3) and _err3 != "cancelled":
                        answer = _ans3
                        log("第二次重答拿到了回答（%d 字）" % len(_ans3))
                    else:
                        log("第二次重答仍未拿到可用回答：%r" % ((_ans3 or _err3 or "")[:80]))
            else:
                log("重答的那一次仍然没有可发的回答：%r" % ((_ans or _err2 or "")[:80]))
                self.send_chunk(sid, "\n\n（重答的那一次也被拦下了。）")
        # 12-19：这个旗标只在本轮有效；以前设了 True 从不清，同会话下一次再被审核拦就不重答了
        sess.pop("_review_retry_done", None)
        if err == "cancelled":
            if sess.pop("_break_hit", False):
                self.send_chunk(sid, "\n\n（这一轮被【打断】消息中止，没有做完；打断的内容马上到，按它处理后再决定这轮的活怎么接着做）")
                if first and sess.get("_sys_prompt_full"):
                    # 停在首轮：设定还没送进去，放回去，下一轮重新注入，否则它不知道自己是谁
                    sess["system_prompt"] = sess["_sys_prompt_full"]
                    sess["first"] = True
            self.reply(rid, {"stopReason": "cancelled"})
            return
        if not answer:
            # 别把桥的内部日志灌进聊天框（用户看到的应该是一句人话）
            log("本轮没拿到答案：%s" % (err or ""))
            if (err or "").strip() == "chat-switch-failed":
                # 12-20 会话隔离：只是切不回钉住的会话（窗口被占用/切走），保留原映射下一轮再试；
                # 不能当成会话丢失去清记录，否则会漂到别人的会话上。
                log("切不到钉住的豆包会话，保留原映射，下一轮重试")
            elif "chat-switch" in (err or "") or "left-chat" in (err or ""):
                # 复用的那条会话已经不在了：把记录清掉，下一轮重新新建并注入
                _forget_bot_chat(sess.get("_bot_key"))
                sess["chat_id"] = ""
                sess["first"] = True
                if sess.get("_sys_prompt_full"):
                    sess["system_prompt"] = sess["_sys_prompt_full"]
            if not sent:
                self.send_chunk(sid, "（%s）" % _why_no_answer(err or ""))
            self.reply(rid, {"stopReason": "end_turn"})
            return
        # 流式没覆盖到的尾巴（最后一轮被重写过 / 事件丢了）在这里补齐
        last = max(sent) if sent else 0
        prev = sent.get(last, "")
        if answer.startswith(prev) and len(answer) > len(prev):
            self.send_chunk(sid, _fix_paths(answer[len(prev):]))
        elif not any(sent.values()):
            for _piece in _out_pieces(answer):
                if sess["cancelled"].is_set():
                    break
                self.send_chunk(sid, _fix_paths(_piece, _dirs))
                time.sleep(0.02)
        # 豆包自己的内容审核把这一轮拦下了：回答后面写明没有办成；是别的机器人发来的，再通知它重发
        blocked = _is_review_block(answer)
        _rv_part = (not blocked) and bool(sess.get("_review_in_part"))
        _rv_kind = "block" if blocked else ("part" if _rv_part else "")
        if blocked:
            log("这一轮被豆包的内容审核拦下，回答只有那句提示：%r" % answer.strip()[:60])
            self.send_chunk(sid, _REVIEW_BLOCK_NOTE)
        elif _rv_part:
            self.send_chunk(sid, _REVIEW_IN_PART_NOTE)
            others = [n for n in (sess.get("_from_names") or []) if n and n != "你"]
            if _rv_kind and others and _REVIEW_NOTICE_MARK not in (q or ""):
                for _n in others:
                    threading.Thread(target=_notify_review_block, args=(_n, q, answer, _rv_kind), daemon=True).start()
            elif _rv_kind and others:
                log("这一条本身就是「被内容审核拦下」的通知，不再回通知，免得来回发")
        sess.pop("_from_names", None)
        sess.pop("_review_in_part", None)
        try:
            _bump_bot_chat(sess.get("_bot_key"), sess.get("chat_id"), sess.get("cwd") or "")
        except Exception as e:
            log("记 bot 会话轮数失败：%r" % (e,))
        self.reply(rid, {"stopReason": "end_turn"})
        self._ack_merged(sess)          # 并进来的几条同时回执，不等下面重读模型清单

        try:
            self.after_turn_refresh(sid)
        except Exception as e:
            log("after_turn_refresh failed: %r" % (e,))

    def serve(self):
        # 注意：不能用 `for line in sys.stdin`——管道下它会预读缓冲，
        # 上一条消息处理完才吐下一条，表现为「发出去的 prompt 迟迟不响应」。
        # readline() 拿到完整一行就返回。
        rotate_logs()
        log("serve start argv=%r" % (sys.argv,))
        _warm_stop_client()
        while True:
            try:
                raw = sys.stdin.buffer.readline()
            except Exception as e:
                log("stdin read error: %r" % (e,))
                return
            if not raw:
                log("stdin EOF -> exit（在跑 %d 轮）" % self.active)
                if self.active > 0:
                    # Orca 关掉桥时豆包不会自己停，走之前先按停，别留个孤儿在写
                    for _s, _st in list(self.sessions.items()):
                        try:
                            self.stop_generation(_st.get("chat_id"), win_key=_s)
                        except Exception as e:
                            log("退出前按停 %s 失败：%r" % (_s, e))
                    # 守着等刷新落地（最多 15 秒），否则进程一退动作就白做了
                    deadline = time.time() + 15
                    while self.active > 0 and time.time() < deadline:
                        time.sleep(0.25)
                return
            line = raw.decode("utf-8", errors="replace").strip()
            log("recv: %s" % line[:160])
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                log("bad json: %s" % line[:200])
                continue
            try:
                self.handle(msg)
            except Exception as e:
                log("handler error: %r" % (e,))
                if msg.get("id") is not None:
                    self.reply(msg["id"], error={"code": -32603, "message": repr(e)[:300]})


# WO-49：Orca 1.4.290 给 ACP 代理发的是「会话 ID」（ORCA_AGENT_SESSION_ID），不是终端句柄。
# agent 侧的 shell 不在本桥进程树里（Doubao 应用另起），拿不到这个变量，于是
# `orca orchestration send/reply` 报 no_active_sender_terminal。这里把会话 ID 落盘，
# 调用端读出来设进同名环境变量即可被识别（实测单这一个变量就够，无需 --from、不冒名）。
SESSION_FILE = os.environ.get("DOUBAO_ORCA_SESSION_FILE") or os.path.join(HERE, "orca_session.json")


def dump_agent_session() -> str:
    sid = os.environ.get("ORCA_AGENT_SESSION_ID") or ""
    try:
        _write_json_atomic(SESSION_FILE, {"agentSessionId": sid,
                                          "cliCommand": os.environ.get("ORCA_CLI_COMMAND") or "",
                                          "pid": os.getpid(),
                                          "writtenAt": time.strftime("%Y-%m-%d %H:%M:%S")},
                           indent=2)
    except Exception:
        pass
    log("orca agentSessionId：%s" % ((sid[:8] + "…") if sid else "空"))
    return sid


def main() -> int:
    argv = sys.argv[1:]
    if "--version" in argv or "-v" in argv:
        print(VERSION)
        return 0
    if "--help" in argv or "-h" in argv:
        print(__doc__)
        return 0
    if "--acp" in argv or "--acp-transport" in argv:
        dump_agent_session()
        AcpServer().serve()
        return 0
    # 一次性问一句
    question = " ".join(a for a in argv if not a.startswith("-")).strip()
    if not question:
        print("用法：python doubao_acp.py --acp | --version | \"问题\"")
        return 2
    ok, answer, err = run_dbask(question, new_task=False)
    if err:
        print(err)
        return 2
    print(answer)
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    sys.exit(main())
