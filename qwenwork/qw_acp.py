"""qw_acp.py — 让 Orca 把「千问办公」当成原生聊天智能体（ACP over stdio）。

用 CDP 直接驱动千问办公桌面版（调试端口 9225），和 WorkBuddy、豆包那条路同构：
Orca 的 session/prompt → 往输入框打字 + 点发送 → 等回答 → 以 agent_message_chunk 流回 Orca。

本文件以 wb_acp.py 为底稿改写，结构一致；处理 Orca 请求的 orca-prompt 代码段
与另外两个桥逐字相同（tests/test_prompt_parse.py 会比对）。

模型：读输入框旁的模型菜单（标准 / 高级 / 指定模型），Orca 里选哪个就在菜单里点哪个，
显示名后面带积分消耗（如「Qwen3.8-Flash（积分极低）」「标准（免费）」）。
启动：千问办公没开就带调试端口启动；开着但没带端口就关掉重开（平时用的
快捷方式可以用 set_shortcut_port.ps1 改成自带端口，就不需要这一步）。
"""
from __future__ import annotations

import glob
import heapq
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
import uuid

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

VERSION = "0.1.0"
PROTOCOL_VERSION = 1
HERE = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.environ.get("QW_BRIDGE_LOG", os.path.join(HERE, "bridge.log"))

# 同一个 bot（按 cwd 区分）只在第一次新建对话，之后续用当前对话。
# 否则 Orca 每次拉起机器人都发 session/new，桥一律 first=True →
# 每次都在应用里新开一个对话，上一轮的上下文全丢（12-07 用户实测 wb 一直开新会话）。
INIT_STATE = os.path.join(HERE, "bot_inited.json")


def _cwd_key(cwd):
    return "cwd:" + (cwd or "").replace("\\", "/").rstrip("/").lower()


def _bot_key_of(instr, src, cwd):
    """按 bot 身份算 key：设定里的 "You are 名字," 最稳（千问的 cwd 是临时目录）。"""
    m = re.search(r"You are ([^,\n]{1,40}),", instr or "")
    if m:
        return "bot:" + m.group(1).strip().lower()
    if src and src != "sessionMeta":
        return "src:" + src.replace("\\", "/").lower()
    return "cwd:" + (cwd or "").replace("\\", "/").rstrip("/").lower()


def _read_inited():
    try:
        with open(INIT_STATE, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _mark_inited(key):
    if not key:
        return
    m = _read_inited()
    if m.get(key):
        return
    m[key] = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        with open(INIT_STATE, "w", encoding="utf-8") as f:
            json.dump(m, f, ensure_ascii=False, indent=1)
        log("记 bot 初始化：%s" % key)
    except Exception as e:
        log("记 bot 初始化失败：%r" % (e,))


# 群聊回复要短：Orca 群里每个 bot 都能看到彼此的发言，把验证细节、命令、
# 大表格全倒进聊天框，别的 bot 读起来是噪声，长文本过桥也容易卡/被截。
REPLY_RULE = os.environ.get("QW_REPLY_RULE", "0") not in ("0", "off", "false", "no")
REPLY_LIMIT = int(os.environ.get("QW_REPLY_LIMIT", "1200"))
REPLY_RULE_TEXT = (
    "\n\n【群聊回复要求】你在群里，别把过程倒进聊天框。"
    "只回 3 行以内：① 做了什么 ② 证据在哪（文件全路径 + md5 或日志关键行）"
    "③ 下一步。详细过程、命令、大表格写进工作区文件，群里只给结论和文件路径。"
    "不要复述历史，不要贴大段日志。")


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


class _TurnGate:
    """这个应用一轮一轮来；本进程里的排队带优先级。

    原来只靠跨进程的窗口锁，谁先抢到算谁的。大脑要纠错时，手那儿往往已经排了几条，
    纠错只能跟着排。现在每条消息按优先级入队：【打断】>【加急】>普通，同级先来先办。
    只管本进程内的排队；跨进程那一层（WindowLock）仍然先来后到。
    与豆包桥里的同名类相同。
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
    "break": "（打断：正在让正在跑的那一轮停下，随后立刻处理这条）\n\n",
    "rush": "（加急：这条已排到队列最前面，当前这一轮结束后马上处理）\n\n",
    "": "（上一条还没结束，这条排队等待…）\n\n",
}
_QUEUE_NOTE["owner"] = "（这是主人直接发来的消息：已排在所有机器人邮件前面，当前这一轮结束后马上处理）\n\n"
# ---- 12-13：回答里的文件路径让 Orca 显示成可以点击的链接 ------------------------------------
# 在 Orca 里实测（让豆包test 回显七种写法）：只有机器人的回答会自动变成链接；路径在磁盘上
# 存在、并且前后是空格，才会变成链接。另外，路径里点开头的文件夹（.tmp、.orca）前面的那个
# 反斜杠，在聊天窗口里会被当成排版符号吃掉，路径就错了。
# 这里做三件事：①路径按原样找不到时，在点开头的文件夹前补一个反斜杠再看，补了以后确实存在
# 才改用补好的；②路径前后各留一个空格；③不带盘符的路径（如 reports\x.md）在「同一段文字里
# 出现过的目录、这一轮消息里出现过的目录、会话的工作目录」下面找得到同一个文件时，写成
# 带盘符的完整路径。其它文字原样不动。想关掉：设环境变量 QW_PATH_FIX=0。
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
    if os.environ.get("QW_PATH_FIX") == "0":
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

# ---- 12-13：收到的消息里混着豆包内容审核的提示 ------------------------------------------------
# 发消息的一方（豆包那边的机器人）要发的正文，被它那边的内容审核换成了「该内容涉嫌违反…」那句提示，
# 剩下的部分照样发了过来。这里先说明一句，免得把缺的那部分当成事实。
_REVIEW_NOTICE_MARK = "内容审核把它拦下了"
_REVIEW_IN_PART_NOTE = ("\n\n（提醒：这一轮收到的消息里混着豆包内容审核的那句提示，说明发消息的一方要发的正文"
                        "有一部分没有送达。上面回答里涉及缺失部分的内容不要直接当成事实。）")
_REVIEW_IN_PART_Q = ("\n\n（注意：上面这条消息里出现了「该内容涉嫌违反豆包使用规范…」那句提示，"
                     "那是发消息的一方被它那边的内容审核替换掉的部分，不是任务内容。缺失的部分不要猜、"
                     "不要当成已经收到；收到的那部分照常处理，并在回答里说明哪一部分没有收到。）")


_REVIEW_FRAGS = ("该内容涉嫌违反", "请长按本条消息后点击", "反馈与举报", "若有误判", "进行反馈",
                "豆包使用规范", "使用规范")
_REVIEW_LABEL_RE = re.compile(r"[（(]来自[:：][^）)\n]{0,40}[）)]")
_REVIEW_IN_ONLY_NOTE = ("\n\n（这一条没有正文：发消息的一方的豆包内容审核把它要发的内容换成了那句提示，"
                        "所以这里什么都没收到。这一条没有处理，不用等回答。）")


def _rest_after_review(text):
    """把「来自谁」和内容审核提示的碎片去掉以后剩下的字。"""
    t = _REVIEW_LABEL_RE.sub("", text or "")
    for f in sorted(_REVIEW_FRAGS, key=len, reverse=True):
        t = t.replace(f, "")
    return re.sub(r"[\s“”\"'‘’。，,、；;：:！!（）()]+", "", t)


def _review_kind(question):
    """收到的这条消息和内容审核提示的关系：""＝没关系；only＝整条只有提示；part＝混着提示。
    只看最后一条【用户消息】后面的部分（前面可能带着常驻设定）。"""
    if not _has_review_text(question) or _REVIEW_NOTICE_MARK in (question or ""):
        return ""
    body = (question or "").rsplit("【用户消息】", 1)[-1]
    return "part" if re.search(r"\w", _rest_after_review(body)) else "only"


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


def _notify_review(name, kind, question):
    """告诉发消息的机器人：你发来的这一条只有（或混着）内容审核提示，正文没有完整送达。
    用本桥自己的会话身份发。发不出去只记日志。"""
    try:
        names = _load_sender_map()
        want = (name or "").strip()
        hits = [k for k, v in names.items() if (v or "").strip() == want]
        to = hits[0] if len(hits) == 1 else ""
        me = names.get((os.environ.get("ORCA_AGENT_SESSION_ID") or "").replace("orca_session_id:", "").strip().lower()) or "对方"
    except Exception:
        to, me = "", "对方"
    if not to:
        log("内容审核提示：对照表里找不到「%s」对应的会话，没法通知它" % (name,))
        return False
    head = re.sub(r"\s+", " ", question or "").strip()[-120:] or "（空）"
    if kind == "only":
        text = ("（来自：%s）\n"
                "你发来的这一条我没有收到正文：整条消息只有豆包内容审核的那句提示（「该内容涉嫌违反豆包使用规范…」），"
                "说明你要发的内容在发出来之前就被换成了这句提示。这一条没有处理，不要当成已经发过。（这是自动通知，不是任务：你的内容被内容审核把它拦下了。）\n"
                "要办的事还需要办的话，请重新发一遍；重发后还是这样，就不要再重复发了，把这件事报告给主人。\n" % me)
    else:
        text = ("（来自：%s）\n"
                "你发来的这一条我只收到了一部分：正文里混着豆包内容审核的那句提示（「该内容涉嫌违反豆包使用规范…」），"
                "说明你要发的内容有一部分在发出来之前被换成了这句提示，没有送达。缺的那部分我没有看到，不要当成我已经知道。（这是自动通知，不是任务：你的内容被内容审核把它拦下了。）\n"
                "收到的那一条的结尾：%s\n"
                "缺的部分需要我知道的，请重新发一遍；重发后还是这样，就不要再重复发了，把这件事报告给主人。\n"
                % (me, head))
    ok = _orca_send_now(to, text)
    log("内容审核提示：通知「%s」（%s）%s" % (name, kind, "已发出" if ok else "几次都没发出去"))
    return ok



def _has_review_text(text):
    """文字里有没有豆包内容审核的那句提示（整句，或者被截开后的碎片）。"""
    t = text or ""
    return "该内容涉嫌违反" in t or ("若有误判" in t and "反馈与举报" in t)


_MERGE_NOTE = "（干活时又收到 %d 条消息，已并进这一轮一起处理，不用再排队；内容重复的只按一条处理。）\n\n"

# 12-14：并进来的那几条（尤其是从 Orca 的「已排队」里去掉的那几条）在聊天里看不到原文，
# 所以在回答里放一个折叠块：默认只显示一行标题，点开才看到每条的原文。
# Orca 的回答区认 <details> 折叠块，条件是 <details> 单独占一行、下一行紧跟 <summary>标题</summary>。
# 想关掉：设环境变量 QW_MERGE_DETAILS=0。
_MERGE_DETAILS = os.environ.get("QW_MERGE_DETAILS", "1") != "0"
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





# ---- 12-13：把 Orca 自己扣着的排队消息并进这一轮（做法和豆包桥相同）----------------------
# 机器人干活时新来的消息，Orca 不送给桥，扣在它自己的排队记录里，等这一轮干完才一条一条放出来，
# 于是一条消息占一轮。这里在每一轮开始时只读 Orca 的排队表，把这个机器人还排着、没被主人取消的
# 几条直接并进这一轮；之后 Orca 再把它们一条条送来时只补回执。主人在 Orca 里点过取消的，
# 排队表里的状态会变成「已撤回」，不会并进来，所以取消是连着一起生效的。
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
            continue                                   # 前面某一轮已经并过，不再并第二次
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


# 12-12：回答最前面显示「这条消息是谁发来的」，做法与豆包桥里的同名函数相同。
# Orca 聊天窗口里的灰色消息是谁发的，桥改不了，只能在回答上方写一行。
# 发件人的名字从一个对照文件里查（会话编号 → 机器人名字），对照文件由
# tools\orca_senders.py 生成；查不到就显示会话编号的前 8 位。
# 对照文件先找自己目录下的 senders.json，没有就用豆包主桥目录里那一份（三处桥共用）。
SENDER_MAP_FILE = os.environ.get("ORCA_SENDER_MAP") or os.path.join(
    os.path.dirname(LOG_FILE) or HERE, "senders.json")
SHARED_SENDER_MAP = r"D:\Tools\doubao-agent\senders.json"
_UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def _load_sender_map():
    path = SENDER_MAP_FILE
    if not os.path.exists(path) and os.path.exists(SHARED_SENDER_MAP):
        path = SHARED_SENDER_MAP
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _mail_sender(raw, names):
    """机器人邮件的头部写着发件人的会话编号，换成名字。"""
    m = re.search(r"──── From:\s*(.+?)\s*────", raw or "")
    head = (m.group(1) if m else "").strip()
    if not head:
        return ""
    uid = _UUID_RE.search(head)
    if uid:
        return names.get(uid.group(0).lower()) or ("机器人 " + uid.group(0)[:8])
    return re.sub(r"\([^)]*\)", "", head).strip() or ""      # 没有编号：按原来写的名字


def _sender_name(raw, names):
    """这条消息是谁发来的。返回 "" 表示不用显示。纯函数，有测试覆盖（tools/test_sender_qw_wb.py）。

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
        m = re.search(r"Original human instruction\s*\(room message[^)]*\)\s*:\s*", t, re.I)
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


# 12-12 晚：机器人用「普通对话」方式发来的消息没有邮件头，Orca 也不告诉桥是谁发的。
# 认发件人的两种办法（与豆包桥相同）：正文第一行的「（来自：某某）」；
# 或者发消息的工具（orca_send.py、queue_dispatch.py）发出之前在记录文件里记的一笔。
SENT_LOG_FILE = os.environ.get("ORCA_SENT_LOG") or os.path.join(
    os.path.dirname(SHARED_SENDER_MAP), "sent-by-bot.jsonl")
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
    m = _LABEL_RE.match(question or "")
    return m.group(1).strip() if m else ""


def _recorded_sender(raw):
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


def _urgent_kind(raw: str) -> str:
    """这条消息有没有带「加急 / 打断」标记：返回 "break"（打断）、"rush"（加急）或 ""。

    标记由发消息的一方写，两个地方认，别处写了不算：
      - 机器人邮件：标题最前面，Subject: 【打断】xxx。回信的「Re:」不算，
        否则对方一回「Re: 【打断】…」，自己这边就被打断了。
      - 普通对话和群消息：单独一行最前面，或紧跟在 @某某 后面。
    群历史里别的机器人的发言按发言人和原文逐条看，并且跳过自己发的，
    这样大脑 @别人 时带的标记不会反过来把大脑自己打断。
    与豆包桥里的同名函数相同。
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
        for m in _SUBJECT_TAG.finditer(raw):
            found.add(m.group(1))
    else:
        rest = _ROOM_RE.sub(room, raw)
        rest = re.sub(r"</?quoted_room_history>", "", rest)
        for ln in rest.split("\n"):
            line_kind(ln.strip())
    return "break" if "打断" in found else ("rush" if "加急" in found else "")


def _cdp_port_up():
    """应用的调试端口现在通不通。只探一下，不启动应用。"""
    import urllib.request
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/json/version" % CDP_PORT, timeout=2) as r:
            return 200 <= r.status < 300
    except Exception:
        return False


# 千问办公 桌面也只有一个窗口，Orca 里同一个应用加两个机器人就是两个进程，
# 会互相切会话、互相打断（豆包那边 21:28 实测过）。用文件独占锁整轮串行。
WINDOW_LOCK = os.environ.get(
    "QW_WINDOW_LOCK", os.path.join(HERE, "window.lock"))

# 等窗口锁的上限（秒）。超时就明确回一句「这条没处理」，不让消息悄悄消失。
BUSY_MAX_WAIT = int(os.environ.get("QW_BUSY_MAX_WAIT", "180"))


class WindowLock:
    """跨进程独占 千问办公 窗口。拿不到就等，等的时候回调一次提示。"""

    def __init__(self, path=WINDOW_LOCK):
        self.path = path
        self.fh = None

    def acquire(self, on_wait=None, poll=2.0, max_wait=None):
        """拿窗口锁。

        max_wait 给一个上限：不加上限的话，等锁的线程会一直挂着——Orca 把这一轮
        收走时进程一停，等待就白等，消息只剩那句「排队」，等于丢了
        （12-07 晚群消息就是这样卡了 9 小时）。超时返回 False，让上层明确回一句
        「这条没处理」。
        """
        import msvcrt
        said = False
        t0 = time.time()
        last_log = 0.0
        while True:
            try:
                fh = open(self.path, "a+", encoding="utf-8")
            except Exception as e:
                log("窗口锁打不开（不影响本轮）：%r" % (e,))
                return False
            try:
                # 必须锁固定位置（第 0 字节）。a+ 打开时指针在末尾，
                # 直接 locking 会各锁各的尾部字节，两个进程形同没锁。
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
                waited = time.time() - t0
                if waited - last_log >= 60:
                    last_log = waited
                    log("窗口锁被占用，已等 %.0fs" % waited)
                if max_wait is not None and waited >= max_wait:
                    log("窗口锁等待超时 %.0fs，本轮放弃（消息未处理）" % waited)
                    return False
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


WBDIR = os.environ.get("QW_ASK_DIR", r"D:\Tools\qw-office")
if WBDIR not in sys.path:
    sys.path.insert(0, WBDIR)

CATALOG_CACHE = os.path.join(HERE, "qwmodels.json")
CATALOG_TTL = 6 * 3600
ASK_TIMEOUT = int(os.environ.get("QW_ASK_TIMEOUT", "3600"))
STALL_TIMEOUT = int(os.environ.get("QW_STALL_TIMEOUT", "300"))   # 5 分钟无进展才按停
# 12-09：HARD_EMPTY 原写死 90s，实测 DeepSeek-V4.1-Flash 一轮 75s 才收尾，
# 90s 窗口会在「刚要出字」时把这一轮砍掉（Orca 里表现为「90 秒没取到正文」）。
# 改成可配、放宽到 240s，并且必须「不忙」才收工——还在生成就不算空。
HARD_EMPTY_TIMEOUT = int(os.environ.get("QW_HARD_EMPTY_TIMEOUT", "600"))
# 12-11：发出去多久没见到「这条的用户消息」算没开始。应用刚写完一篇很长的回答时，
# 下一条常常要等一两分钟才显示出来（实测加急那条它做了 1 分 54 秒），60 秒就放弃会把
# 明明在办的消息说成「没发出去」。所以：状态行和发出去那一刻不一样了，就多等到这个上限。
NOT_STARTED_TIMEOUT = int(os.environ.get("QW_NOT_STARTED_TIMEOUT", "60"))
NOT_STARTED_BUSY_TIMEOUT = int(os.environ.get("QW_NOT_STARTED_BUSY_TIMEOUT", "300"))
_STATUS_NUM = re.compile(r"\d+")


def _status_phase(st):
    """状态行去掉数字后的样子：「任务已完成 1 分 54 秒」和「任务已完成 3 分 02 秒」算同一种。"""
    return _STATUS_NUM.sub("#", (st or "").strip())
CDP_PORT = int(os.environ.get("QW_CDP_PORT", "9225"))

# 读不到应用里的模型菜单时先用这份名单（2026-12-06 从千问办公 2.4.4 的菜单里抄下来的）
FALLBACK_MODELS = ["标准", "高级", "Qwen4-Max", "Qwen3.8-Max", "Qwen3.8-Flash", "MiniMax-M4", "Step-5",
                   "GLM-5.4", "Ling-3.1-Flash", "DeepSeek-V4.1-Flash", "Deepseek-V4-Pro", "GLM-5.3",
                   "GLM-5.3-Flash", "Kimi-K3.1-Pro", "MiniMax-M3.1-Flash"]
# 菜单里除了模型名以外的字都是计费/活动提示（免费、极低、首发上线、限时1折……），原样带进显示名
_COST_WORDS = ("免费", "极低", "较低", "适中", "较高", "很高", "首发上线", "限时")


def log(msg: str) -> None:
    try:
        sys.stderr.write("[qw-acp] %s\n" % msg)
        sys.stderr.flush()
    except Exception:
        pass
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write("%s pid=%d %s\n"
                     % (time.strftime("%Y-%m-%d %H:%M:%S"), os.getpid(), msg))
    except Exception:
        pass


# Orca 只把「调用方终端句柄」发给自己拉起的进程（环境变量 ORCA_TERMINAL_HANDLE）。
# 千问办公是被桥用 CDP 驱动的另一个进程，它里面的 shell 拿不到这个变量，
# 于是 agent 侧跑 `orca orchestration send/reply` 会报 no_active_sender_terminal。
# 这里把句柄落到文件，agent 需要时读出来设成同名环境变量再调用（只读自己的句柄，不冒名）。
HANDLE_FILE = os.environ.get("QW_ORCA_HANDLE_FILE") or os.path.join(HERE, "orca_handle.json")


def dump_orca_handle(extra=None):
    """把本进程拿到的 Orca 终端句柄写进 HANDLE_FILE；返回句柄（没有则空串）。"""
    h = os.environ.get("ORCA_TERMINAL_HANDLE") or ""
    # WO-49：Orca 1.4.290 对 ACP 代理发的是「会话 ID」而不是终端句柄（--from 不收会话 ID）。
    # 调用端把它设进 ORCA_AGENT_SESSION_ID 即可被识别（实测 ID 单独就够），无需 --from、不冒名。
    data = {"terminalHandle": h, "pid": os.getpid(),
            "writtenAt": time.strftime("%Y-%m-%d %H:%M:%S"),
            "agentSessionId": os.environ.get("ORCA_AGENT_SESSION_ID") or ""}
    if extra:
        data.update(extra)
    try:
        with open(HANDLE_FILE, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
    except Exception as e:
        log("写 %s 失败：%r" % (HANDLE_FILE, e))
    return h


def rotate_logs(max_bytes=2 * 1024 * 1024):
    """日志轮转：超过 2MB 改名成 *.log.1，只留一份旧的（serve 启动时做）。"""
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
            old = p + ".1"
            if os.path.exists(old):
                os.remove(old)
            os.replace(p, old)
        except Exception as e:
            log("rotate %r 失败：%r" % (name, e))


# ============================================================ 本地 CDP 模式
try:
    import qwask  # noqa: E402
except Exception as _e:  # pragma: no cover
    qwask = None
    log("导入 qwask 失败：%r" % (_e,))


def _menu_opened(cdp):
    """菜单是否已打开（打开后页面上会出现 role=menu）。"""
    return bool(cdp.js("Array.from(document.querySelectorAll('[role=\"menu\"]')).length > 0"))


def _open_menu(cdp):
    """打开输入框旁的模型菜单。它只认指针事件，不认 click：先在页面里派发一遍
    按下/松开，没打开再用调试接口发真实鼠标事件。返回是否打开。"""
    cdp.js(_JS_MENU_OPEN)
    time.sleep(0.6)
    if _menu_opened(cdp):
        return True
    rect = cdp.js(_JS_MENU_RECT)
    if rect:
        for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
            cdp.call("Input.dispatchMouseEvent", {
                "type": kind, "x": rect["x"], "y": rect["y"], "button": "left",
                "clickCount": 1 if kind == "mouseReleased" else 0})
        time.sleep(0.6)
    return _menu_opened(cdp)


def _close_menu(cdp):
    if not _menu_opened(cdp):
        return
    for kind in ("keyDown", "keyUp"):
        cdp.call("Input.dispatchKeyEvent", {"type": kind, "key": "Escape", "code": "Escape",
                                           "windowsVirtualKeyCode": 27})
    time.sleep(0.3)


def _menu_items(cdp):
    """[(模型名, 显示名)]；没打开菜单时返回 []。"""
    raw = cdp.js(_JS_MENU_ITEMS) or []
    out = []
    for text in raw:
        words = text.split()
        if not words:
            continue
        name, rest = words[0], words[1:]
        if any(name == n for n, _ in out):
            continue
        tag = "，".join(w if w in ("免费", "首发上线", "限时1折") else "积分" + w
                        for w in rest if any(w.startswith(c) for c in _COST_WORDS))
        out.append((name, "%s（%s）" % (name, tag) if tag else name))
    return out


def _menu_choose(cdp, name):
    """在已打开的菜单里点模型名为 name 的那一项。"""
    return cdp.js(_JS_MENU_CHOOSE.replace("__NAME__", json.dumps(name)))


def read_model_menu():
    """打开模型菜单读一遍名单再关掉，返回 [(模型名, 显示名)]。"""
    # 应用没开就不读：CDP() 连不上时会顺手把千问办公启动起来。Orca 一打开就会恢复
    # 每个机器人的会话并来读模型，已经暂停的机器人不该因此被拉起来（2026-12-11）。
    if not _port_up():
        log("千问办公没开：不为了读模型菜单去启动它")
        return []
    cdp = CDP()
    try:
        if not _open_menu(cdp):
            log("模型菜单打不开（当前页面可能不是对话页）")
            return []
        return _menu_items(cdp)
    finally:
        _close_menu(cdp)


def load_catalog(force=False):
    """{models:[...], names:{模型名:显示名}, current:'标准', ts:...}

    读不到菜单时返回内置短名单并标上 fallback：这种结果不写缓存，下次会重读
    （读菜单偶尔会失败一次，短名单不能被当成有效结果缓存 6 小时）。
    """
    cached = None
    if os.path.exists(CATALOG_CACHE):
        try:
            with open(CATALOG_CACHE, encoding="utf-8") as fh:
                data = json.load(fh)
            if (data.get("models")
                    and not data.get("fallback")
                    and set(data.get("models") or []) != set(FALLBACK_MODELS)):
                if not force and time.time() - float(data.get("ts") or 0) < CATALOG_TTL:
                    return data
                cached = data       # 过期了，但仍是上一次读到的有效清单：现读失败时沿用
        except Exception:
            pass
    data = {"ts": time.time(), "models": list(FALLBACK_MODELS), "names": {}, "current": None}
    items = []
    try:
        for _ in range(3):      # 菜单偶尔一次打不开（窗口没显示、应用正忙），多试两次
            items = read_model_menu()
            if items:
                break
    except Exception as e:  # noqa: BLE001
        log("读模型菜单失败：%r" % (e,))
        reset_cdp()
        items = []
    if not items and cached:
        log("catalog: 这次没读到模型菜单，沿用上一次读到的清单（%d 个模型）" % len(cached["models"]))
        return cached
    if items:
        data["models"] = [n for n, _ in items]
        data["names"] = dict(items)
    else:
        data["fallback"] = True
        log("模型菜单没读到，先用内置名单（不写缓存，下次重读）")
    if not data.get("fallback"):
        save_catalog(data)
    log("catalog: %d models, current=%r" % (len(data["models"]), data["current"]))
    return data


def save_catalog(data):
    try:
        with open(CATALOG_CACHE, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
    except Exception:
        pass


_CDP = None
_CDP_LOCK = threading.RLock()


APP_GLOB = os.environ.get("QW_APP_GLOB", r"C:\Program Files\QwenWorkCN\*\QwenWorkCN.exe")
LAUNCHER = os.environ.get("QW_LAUNCHER", r"C:\Program Files\QwenWorkCN\Launcher.exe")
APP_EXE = "QwenWorkCN.exe"


def _running():
    """千问办公主程序是否在运行（看进程名）。"""
    try:
        r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq " + APP_EXE, "/NH"], capture_output=True,
                           text=True, encoding="gbk", errors="replace", timeout=15)
        return APP_EXE.lower() in (r.stdout or "").lower()
    except Exception:
        return False


def _cmdlines():
    """拿千问办公主进程的命令行（排除 --type= 的子进程）。拿不到就返回空列表。"""
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='%s'\" | "
          "Where-Object { $_.CommandLine -notmatch '--type=' } | "
          "ForEach-Object { $_.CommandLine }" % APP_EXE)
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=25)
    except Exception:
        return []
    return [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip()]


def _has_port_arg():
    """已经在跑的主进程是否本来就带着调试端口参数。"""
    want = "--remote-debugging-port=%d" % CDP_PORT
    return any(want in ln for ln in _cmdlines())


def _port_up():
    """千问办公的调试端口现在通不通。只探一下，不启动应用。"""
    import urllib.request
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/json/version" % CDP_PORT, timeout=2) as r:
            return 200 <= r.status < 300
    except Exception:
        return False


def _close_app():
    """先正常关闭，关不掉再强制结束（Electron 应用点关闭常常只是缩到托盘）。
    强制结束必须连进程树一起杀（/T）并清掉崩溃上报进程：只杀主进程会留下子进程占着
    单实例锁，新起的实例因此不肯绑调试端口，于是陷入「杀掉→重开→还是连不上」的循环。"""
    subprocess.run(["taskkill", "/IM", APP_EXE, "/T"], capture_output=True, timeout=20)
    for _ in range(5):
        if not _running():
            return "正常关闭"
        time.sleep(1)
    subprocess.run(["taskkill", "/IM", APP_EXE, "/T", "/F"], capture_output=True, timeout=20)
    subprocess.run(["taskkill", "/IM", "qwenworkhelper.exe", "/T", "/F"], capture_output=True, timeout=20)
    for _ in range(5):
        if not _running():
            return "强制结束"
        time.sleep(1)
    return "没关掉"


def _wait_ready(cdp, timeout=45):
    """等界面加载完（输入框和「新建任务」按钮都出现）。刚启动的头几秒它们还没有。"""
    probe = ("!!(document.querySelector('[role=\"textbox\"][contenteditable=\"true\"]')"
             " && document.querySelector('[aria-label=\"新建任务\"]'))")
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if cdp.js(probe):
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


def _launch_with_port():
    args = ["--remote-debugging-port=%d" % CDP_PORT, "--remote-allow-origins=*"]
    if os.path.exists(LAUNCHER):  # 启动器会认最新版本目录，Orca 升级千问办公后也不用改这里
        exe, cwd = LAUNCHER, os.path.dirname(LAUNCHER)
    else:
        apps = sorted(glob.glob(APP_GLOB.replace("\\", os.sep)))
        if not apps:
            raise RuntimeError("找不到千问办公的主程序（%s）。" % APP_GLOB)
        exe, cwd = apps[-1], os.path.dirname(apps[-1])
    log("带调试端口启动千问办公：%s %s" % (exe, " ".join(args)))
    subprocess.Popen([exe] + args, cwd=cwd, creationflags=subprocess.DETACHED_PROCESS)
    deadline = time.time() + 60
    while time.time() < deadline:
        time.sleep(1.5)
        try:
            cdp = qwask.Cdp(port=CDP_PORT)
            break
        except RuntimeError:
            continue
    else:
        raise RuntimeError("千问办公启动后 60 秒内调试端口 %d 仍连不上。" % CDP_PORT)
    if not _wait_ready(cdp):
        log("警告：千问办公启动 45 秒后界面仍未就绪")
    return cdp


def _connect_cdp():
    """连千问办公的调试端口。连不上时分两种情况处理（都能用 QW_NO_AUTOLAUNCH 关掉）：
    没开      -> 带端口启动；
    开着但没带端口（从别的入口打开的）-> 关掉再带端口打开。"""
    try:
        return qwask.Cdp(port=CDP_PORT)
    except RuntimeError as e:
        first = e
    if os.environ.get("QW_NO_AUTOLAUNCH"):
        raise first
    if _running():
        time.sleep(3)  # 可能只是刚启动还没就绪
        try:
            return qwask.Cdp(port=CDP_PORT)
        except RuntimeError:
            pass
        if _has_port_arg():
            # 参数已经带对了却连不上：再关窗口重开通常还是一样，而且会打断用户正在用的窗口。
            raise RuntimeError(
                "千问办公已带调试端口 %d 启动，但端口连不上（%s）。"
                "再自动重启窗口通常无效，请手动完全退出千问办公后重新打开。" % (CDP_PORT, first))
        log("千问办公已经开着，但没带调试端口（%s）——关掉后带端口重新打开" % first)
        log("关闭结果：%s" % _close_app())
        time.sleep(1.5)
    else:
        log("千问办公没开（%s），现在启动" % first)
    return _launch_with_port()


def CDP():
    """整个进程共用一条 CDP 连接（千问办公 只有一个页面 target）。"""
    global _CDP
    with _CDP_LOCK:
        if _CDP is None:
            _CDP = _connect_cdp()
        return _CDP


def _close(cdp):
    try:
        cdp.ws.close()
    except Exception:
        pass


def reset_cdp():
    global _CDP
    with _CDP_LOCK:
        if _CDP is not None:
            _close(_CDP)
        _CDP = None


def live_current():
    """应用里当前选中的模型（输入框旁那个按钮上的字）；找不到按钮返回 None。

    应用没开时返回 None，不去启动它（原因见 read_model_menu）。
    """
    if not _port_up():
        return None
    return CDP().js(_JS_MENU_CURRENT)


# 模型菜单在输入框右侧：按钮文字就是当前模型（标准 / 高级 / 模型名），带 aria-haspopup="menu"。
_JS_FIND_BTN = ("Array.from(document.querySelectorAll('button[aria-haspopup=\"menu\"]'))"
                ".find(function(x){return /^(标准|高级|[A-Za-z][A-Za-z0-9.\\-]*)$/.test((x.innerText||'').trim());})")
_JS_MENU_CURRENT = "(function(){var b=" + _JS_FIND_BTN + ";return b?(b.innerText||'').trim():null;})()"
_JS_MENU_OPEN = ("(function(){var b=" + _JS_FIND_BTN + ";if(!b)return 'no button';"
                 "var r=b.getBoundingClientRect();"
                 "var o={bubbles:true,cancelable:true,button:0,buttons:1,pointerId:1,pointerType:'mouse',isPrimary:true,"
                 "clientX:r.x+r.width/2,clientY:r.y+r.height/2};"
                 "b.dispatchEvent(new PointerEvent('pointerdown',o));b.dispatchEvent(new MouseEvent('mousedown',o));"
                 "b.dispatchEvent(new PointerEvent('pointerup',o));b.dispatchEvent(new MouseEvent('mouseup',o));"
                 "return 'sent';})()")
_JS_MENU_RECT = ("(function(){var b=" + _JS_FIND_BTN + ";if(!b)return null;var r=b.getBoundingClientRect();"
                 "return {x:r.x+r.width/2,y:r.y+r.height/2};})()")
_JS_MENU_ITEMS = ("(function(){var ms=Array.from(document.querySelectorAll('[role=\"menu\"]'));var m=ms[ms.length-1];"
                  "if(!m)return null;"
                  "return Array.from(m.querySelectorAll('[role=\"menuitem\"],[role=\"menuitemradio\"],"
                  "[role=\"menuitemcheckbox\"],[role=\"option\"]'))"
                  ".map(function(i){return (i.innerText||'').replace(/\\s+/g,' ').trim().slice(0,60);});})()")
_JS_MENU_CHOOSE = ("(function(){var ms=Array.from(document.querySelectorAll('[role=\"menu\"]'));var m=ms[ms.length-1];"
                   "if(!m)return 'no menu';var want=__NAME__;"
                   "var it=Array.from(m.querySelectorAll('[role=\"menuitem\"],[role=\"menuitemradio\"],"
                   "[role=\"menuitemcheckbox\"],[role=\"option\"]'))"
                   ".find(function(i){var t=(i.innerText||'').replace(/\\s+/g,' ').trim();"
                   "return t===want||t.indexOf(want+' ')=== 0;});"
                   "if(!it)return 'no item';var r=it.getBoundingClientRect();"
                   "var o={bubbles:true,cancelable:true,button:0,buttons:1,pointerId:1,pointerType:'mouse',isPrimary:true,"
                   "clientX:r.x+r.width/2,clientY:r.y+r.height/2};"
                   "it.dispatchEvent(new PointerEvent('pointerdown',o));it.dispatchEvent(new MouseEvent('mousedown',o));"
                   "it.dispatchEvent(new PointerEvent('pointerup',o));it.dispatchEvent(new MouseEvent('mouseup',o));"
                   "it.click();return 'clicked';})()")


def read_instructions(cwd):
    """Orca 把 bot 的常驻设定写进工作区里的 QWENWORK.local.md（与 WorkBuddy 的
    CODEBUDDY.local.md 同一约定）。CLI 会自己读这个文件，我们走 CDP 就得自己带。"""
    for name in ("QWENWORK.local.md", "AGENTS.md", "CODEBUDDY.local.md"):
        try:
            p = os.path.join(cwd or "", name)
            if cwd and os.path.exists(p):
                with open(p, encoding="utf-8", errors="replace") as fh:
                    txt = fh.read().strip()
                if txt:
                    return txt, p
        except Exception:
            continue
    return "", ""


def instructions_for(params):
    """常驻设定：Orca 随请求带来了机器人设定（_meta.qwenwork.systemPrompt）就先用它，
    这样每个机器人用的是自己登记的设定；没带再读工作区里的 QWENWORK.local.md 等文件。
    （与 WorkBuddy、豆包两个桥一致。12-09：之前是文件优先，机器人换过智能体或借用
    别的机器人目录时，会读到目录里留下的旧设定，答错自己是谁。）"""
    for holder in ((params or {}).get("_meta"), (params or {}).get("sessionMeta")):
        if isinstance(holder, dict) and isinstance(holder.get("qwenwork"), dict):
            text = (holder["qwenwork"].get("systemPrompt") or "").strip()
            if text:
                return text, "sessionMeta"
    return read_instructions((params or {}).get("cwd"))


def _im_sig(im):
    """图片指纹：src + data 前缀（有的图只有 data、没有 src）。"""
    return (im.get("src") or "") + "|" + (im.get("data") or "")[:64]


# >>> orca-prompt
# 下面这一段（直到 <<< orca-prompt）与 wb_acp.py 里的同名段落逐字相同：
# 两个桥对同一条 Orca 请求必须得出同样的判断，tests/test_prompt_parse.py 会比对两段代码。

# Orca 会分块发 prompt：一块是宿主管控文本（[Orca: …] / [Your SOUL.md …]），
# 另一块才是用户话。新建 bot 的第一轮只有前者，里面写的是「你刚被创建，
# 做首次设置」——把它当问题发给豆包，豆包只会回 "Hi! What should I start on?"。
_SYS_BLOCK_PREFIXES = ("[Orca:", "[Your SOUL.md")
_ONBOARD_HINTS = ("first-run setup", "you were just created", "start your first-run")


_ORCA_TAIL_MARKERS = ("Start your first-run setup.", "start your first-run setup.",
                      "Explain a feature when it comes up.", "explain a feature when it comes up.")
_PING_CHARS = set("？?！!。.~～…，,、 \t\n")


def _orca_tail(text: str) -> str:
    """从「[Orca: 一大段规则] 用户的话」里取出用户的话。

    实测有两种写法：规则以 `]` 收尾（直接切），或者根本没写 `]`、规则一路铺到
    最后一句（"…Explain a feature when it comes up." / "…Start your first-run setup."），
    用户的话紧跟在后面。后一种按「结束句」切，不能整段当规则丢掉。

    还有一种：`## First run` 规则正文和结尾那句 Orca 提示之间夹着用户的话，
    交给 _user_after_first_run_rules 处理。
    """
    t = (text or "").strip()
    cand = t
    if t.startswith("[Orca:"):
        cand = ""
        i = t.find("]")
        if 0 < i < len(t) - 1:
            rest = t[i + 1:].strip()
            if rest and not rest.startswith("[Orca:"):
                cand = rest
        if not cand:
            cut = -1
            for m in _ORCA_TAIL_MARKERS:
                j = t.rfind(m)
                if j >= 0:
                    cut = max(cut, j + len(m))
            if cut > 0:
                cand = t[cut:].strip()
    if "## First run" in cand:
        return _user_after_first_run_rules(cand)
    return cand


def _user_after_first_run_rules(text: str) -> str:
    """首轮规则与结尾提示之间夹着用户的话时，把中间那段取出来。

    2026-12-06 实测（blocks=2 lens=[1908, 56]）：
        [Orca: …] ## First run\\n\\n- 规则条目…\\n…Explain a feature when it comes up.
        你是谁？
        Orca: you were just created. Start your first-run setup.
    用户的话在规则之后、结尾那句 Orca 提示之前；按「最后一句提示之后」切会把它一起丢掉，
    整轮被当成设置轮，Orca 里就多出一句「（我在。直接说要做什么就行。）」。
    """
    t = (text or "").strip()
    if "## First run" not in t:
        return ""
    lines = t.split("## First run", 1)[1].split("\n")
    i = 0
    while i < len(lines) and (not lines[i].strip() or lines[i].lstrip().startswith("-")):
        i += 1
    rest = [ln for ln in lines[i:] if not ln.lstrip().startswith("Orca:")]
    return "\n".join(rest).strip()


def _is_ping(text: str) -> bool:
    """只有一个问号/句号这类标点：没有可答的内容，不值得开一轮豆包。"""
    t = (text or "").strip()
    return 0 < len(t) <= 3 and all(c in _PING_CHARS for c in t)


def _is_sys_block(text: str) -> bool:
    return (text or "").lstrip().startswith(_SYS_BLOCK_PREFIXES)


def _is_onboarding(text: str) -> bool:
    low = (text or "").lower()
    return any(k in low for k in _ONBOARD_HINTS)


# 请求原文落盘目录：bridge.log 每行只留前 300 字，出问题时看不到请求全貌
# （2026-12-06 首轮「多回一句」就只能靠 Orca 源码反推）。每轮一个文件，只留最近 N 个。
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


_ROOM_RE = re.compile(r"<quoted_room_history>(.*?)</quoted_room_history>", re.S)
_ORIG_ROOM_RE = re.compile(r"Original human instruction\s*\(room message[^)]*\)\s*:\s*", re.I)

# 12-12：回答最前面显示「这条消息是谁发来的」。Orca 聊天窗口里的灰色消息是谁发的，桥改不了，
# 只能在回答上方写一行。发件人的名字从一个对照文件里查（会话编号 → 机器人名字），
# 对照文件由 tools\orca_senders.py 生成；查不到就显示会话编号的前 8 位。
def _clean_room_wrap(text: str) -> str:
    """把 Orca 群聊的包装换成应用看得懂的普通文字。

    12-06 实测：给群发消息时 Orca 会在用户那句前面塞 `<quoted_room_history>[JSON]`
    和 `Original human instruction (room message ...):`。原来的剥离只认
    `[Orca: ...]` 前缀，这段会原样送进应用，它接不住话，群里就「都停下来了」。

    12-07：群历史只留提到自己名字（含 @）的发言；另外无论有没有点到自己，
    都兜底带上最后一条 —— 群里很多是广播式汇报，不点名但决定下一步。
    """
    t = text or ""
    _m = re.search(r'as "([^"]+)"', t)
    me = _m.group(1) if _m else ""

    def _repl(m):
        raw = (m.group(1) or "").strip()
        try:
            data = json.loads(raw)
        except Exception:
            return "\n"
        if isinstance(data, dict):
            data = [data]
        items = [it for it in (data if isinstance(data, list) else []) if isinstance(it, dict)]
        lines = []
        last_line = ""
        for idx, it in enumerate(items):
            au = it.get("author") or {}
            if au.get("kind") == "owner":
                name = "主人"
            else:
                name = au.get("name") or au.get("id") or "群成员"
            body = (it.get("text") or "").strip()
            if not body:
                continue
            line = "%s：%s" % (name, body)
            if me and me not in body:
                if idx == len(items) - 1:
                    last_line = line
                continue
            lines.append(line)
        if last_line and (not lines or lines[-1] != last_line):
            lines.append("（最新一条，供参考）" + last_line)
        if not lines:
            return "\n（群里最近没有与你相关的发言）\n"
        return "\n【群里最近与你相关的发言】\n" + "\n\n".join(lines) + "\n\n"

    t = _ROOM_RE.sub(_repl, t)
    t = re.sub(r"</?quoted_room_history>", "", t)
    t = _ORIG_ROOM_RE.sub("", t)
    return t.strip()


def _extract_user_text(parts, user_parts):
    """从 Orca 发来的 prompt 块里取出用户真正说的话，返回 (用户话, 类型)。

    类型四种：user（正常提问）、sys_only（只有宿主管控文本）、ping（只有一个标点）、
    onboarding（新建 bot 的首轮设置指令）。只做判断、没有副作用，
    tests/test_prompt_parse.py 直接测它；遇到新格式时先往那里加一条用例。

    Orca 会在 prompt 前面塞宿主管控前缀：`[Orca: ...]`（first-run 规则、上下文提醒）
    或 `[Your SOUL.md was updated; ...]`，而**用户这句话常常就拼在前缀后面**。
    原样发给豆包会答非所问（回「Hi! What should I start on?」）；整条丢掉又会把
    用户的话一起吞掉。实测过的几种形状（都收录在测试里）：
      "[Orca: ...] 你是谁？"
      "[Your SOUL.md was updated; ...] <<<SOUL.md ... >>>\\n[Orca: ...]\\n测试四：你是谁"
      "[Orca: 规则一路铺到最后一句，没有 ]Explain a feature when it comes up. 你是谁？"
      "[Orca: ...] ## First run\\n- 规则条目…\\n你是谁？\\nOrca: you were just created. ..."
    """
    question = "\n".join(p for p in parts if p).strip()
    # Orca 每晚的「整理记忆」：整段都是要机器人照着做的指令，后面还带着以前的聊天当资料。
    # 按下面的规则剥前缀，会只剩资料里的旧话，应用就把它当成又问了一遍（12-07 起每晚如此）。
    # 这种请求不剥：去掉开头那段「其他聊天一览」，其余原样交给应用。
    _ti = question.find("Tidy-up: tidy your memory")
    if _ti >= 0:
        log("Orca 的整理记忆指令（%d 字）：去掉开头的其他聊天一览，其余原样发出（%d 字）"
            % (len(question), len(question) - _ti))
        return question[_ti:].strip(), "tidy"
    # 多条前缀会串在一起发，循环剥，直到剩下的不再以 [Orca: / [Your SOUL.md 开头。
    for _ in range(4):
        if question.startswith("[Your SOUL.md"):
            _tag = "SOUL 变更提醒"
        elif question.startswith("[Orca:"):
            _tag = "宿主管控指令"
        else:
            break
        if _tag == "SOUL 变更提醒" and ">>>" in question:
            _cut = question.rfind(">>>") + 3          # SOUL 正文以 >>> 收尾
        elif question.rfind("]") >= 0:
            _cut = question.rfind("]") + 1            # 指令以 ] 收尾
        elif "## First run" in question:
            _cut = 0          # 没有 ] 的首轮规则：不能整条丢掉，交给 _orca_tail 按规则结束句切
        else:
            _cut = len(question)
        if _cut >= len(question):
            _cut = len(question)
        _before = question
        question = question[_cut:].strip()
        log("剥掉一段 Orca 的%s（%d 字 → 剩 %d 字）" % (_tag, len(_before), len(question)))
    if not question or _is_onboarding(question):
        # 分块发的那一半：把「不是 [Orca: 开头」的块捞回来当用户话。
        _uo = "\n".join(user_parts).strip()
        if _uo and not _is_onboarding(_uo):
            log("从独立块取到用户话（%d 字）" % len(_uo))
            question = _uo
    if _is_onboarding(question):
        # 用户的话可能夹在规则正文和结尾那句 Orca 提示之间，先从中间抠出来再判断。
        _tail = _orca_tail(question)
        if _tail and not _is_onboarding(_tail):
            log("从 onboarding 文本里取到用户话（%d 字）" % len(_tail))
            question = _tail
    if not question:
        return "", "sys_only"
    question = _clean_room_wrap(question)
    if not question:
        return "", "sys_only"
    if _is_ping(question):
        return question, "ping"
    if _is_onboarding(question):
        return question, "onboarding"
    return question, "user"
# <<< orca-prompt
def _wait_idle(cdp, cancelled, max_wait, name, emit) -> bool:
    """应用里有没有任务正在生成；有就先等它做完。True = 可以发了，False = 等不到。

    12-15：max_wait <= 0 表示不设上限，一直等到它做完或这条被取消（长任务可能跑很久）。
    """
    try:
        if not cdp.busy():
            return True
    except Exception:
        return True
    t0 = time.time()
    log("%s 正在处理另一个任务，等它做完再发%s" % (name, ("（最多 %d 秒）" % max_wait) if max_wait > 0 else "（不设上限）"))
    emit("（%s 正在处理另一个任务，这条等它做完再发……）\n\n" % name)
    while (max_wait <= 0) or (time.time() - t0 < max_wait):
        if cancelled.is_set():
            return False
        time.sleep(2.0)
        try:
            if not cdp.busy():
                time.sleep(1.5)
                log("另一个任务做完了，用了 %.0f 秒" % (time.time() - t0))
                return True
        except Exception:
            return True
    log("等了 %d 秒还在忙，这一条不发出" % max_wait)
    emit("（%s 正在处理另一个任务，等了 %d 秒还没做完，这一条没有发出；稍后重发。）" % (name, max_wait))
    return False




class LocalAcp:
    """ACP 服务：JSON-RPC 走 stdin/stdout，问题交给 千问办公 桌面版回答。"""

    def __init__(self):
        self.sessions = {}
        self.lock = threading.Lock()
        self.write_lock = threading.Lock()
        self.mode = "default"
        self.active = 0             # 正在跑的轮数（stdin EOF 时据此决定要不要按停）
        # 排队闸门（见 _TurnGate）：【打断】【加急】排到普通消息前面
        self.turn_gate = _TurnGate()
        self._senders = {}          # (会话, 请求编号) -> 这条消息是谁发来的，留给回答的最前面显示
        self._host_seen = {}     # (会话, 请求编号) -> (这一句的原文, 是不是已确认主人打字)
        self.running = {}         # 正在跑的轮：会话 id -> 是否首轮（带着设定）
        self.catalog = None
        self.intended = {}
        self.reported = {}

    # ---------------- 目录 / 选项 ----------------
    def get_catalog(self):
        if self.catalog is None:
            self.catalog = load_catalog()
        return self.catalog

    def config_options(self, refresh=True, quick=False):
        """configOptions：mode（必须带 category='mode'）、model（category='model'）。
    quick=True（新建 bot 时）：不现读应用，先用上一次读到的清单回答。

        currentValue 一定现读应用里的真实模型——Orca 有 adoptSatisfiedWrite：
        上报值等于用户选的值时它会跳过 set_config_option，只有真实值才能让
        「在 Orca 里换模型 → 千问办公 真的换」成立。
        """
        cat = self.get_catalog()
        if refresh and not quick and cat.get("fallback"):
            # 上次没读到菜单：现在重读一次，别让内置短名单一直占着模型下拉
            self.catalog = cat = load_catalog(force=True)
        models = list(cat.get("models") or FALLBACK_MODELS)
        names = cat.get("names") or {}
        cur = None
        if refresh and not quick:
            try:
                cur = live_current()
            except Exception as e:
                log("读当前模型失败：%r" % (e,))
                reset_cdp()
        if cur:
            cat["current"] = cur
            if not cat.get("fallback"):
                save_catalog(cat)
        cur = cur or cat.get("current") or "标准"
        if cur not in models:
            models.append(cur)
        self.reported = {"model": cur}
        return [
            {
                "id": "mode",
                "name": "权限模式",
                "type": "select",
                "category": "mode",
                "currentValue": self.mode,
                "options": [
                    {"value": "default", "name": "每次询问"},
                    {"value": "fullAccess", "name": "完全访问"},
                ],
            },
            {
                "id": "model",
                "name": "模型",
                "type": "select",
                "category": "model",
                "currentValue": cur,
                "options": [{"value": m, "name": names.get(m) or m} for m in models],
            },
        ]

    def apply_model(self, value):
        """真的去 千问办公 的模型菜单里切。"""
        value = str(value)
        if value == "默认":  # 早期版本只上报过一个「默认」，机器人记录里可能还存着它
            value = "标准"
        self.intended["model"] = value
        self.model_ack_at = time.time()
        try:
            ok, info = self._switch_model(value)
        except Exception as e:
            log("set_model %r 失败：%r" % (value, e))
            reset_cdp()
            ok, info = False, repr(e)
        log("apply model=%r ok=%s info=%r" % (value, ok, info))
        if not ok:
            return False
        cat = self.get_catalog()
        cat["current"] = value
        save_catalog(cat)
        return True

    def _switch_model(self, value):
        """打开千问办公的模型菜单点选 value，再读按钮上的字确认。

        应用没开就不切、不启动：Orca 恢复会话时会补发一次「用某个模型」，
        那不是真的要发消息，不值得为它把应用拉起来。
        """
        if not _port_up():
            log("千问办公没开：不为了切模型 %r 去启动它" % (value,))
            return False, "千问办公没开"
        with _CDP_LOCK:
            cdp = CDP()
            if not _open_menu(cdp):
                return False, "模型菜单打不开"
            try:
                r = _menu_choose(cdp, value)
                time.sleep(0.6)
            finally:
                _close_menu(cdp)
            cur = cdp.js(_JS_MENU_CURRENT)
        if r != "clicked" or cur != value:
            log("切模型 %r 未生效：选择=%r，应用当前=%r" % (value, r, cur))
            return False, "应用里现在是 %r" % (cur,)
        return True, cur

    def sync_model(self, sid):
        """发问前对齐：用户可能在桌面版手动换过模型。"""
        try:
            cur = live_current()
        except Exception as e:
            log("sync 读模型失败：%r" % (e,))
            reset_cdp()
            return
        want = self.intended.get("model")
        # 12-08 与 WorkBuddy 同规则：Orca 刚下发（10 秒内）才以 Orca 为准；
        # 超过 10 秒的差异视为用户在桌面版手动换的，以应用为准并回推，别抢。
        fresh = (time.time() - float(getattr(self, "model_ack_at", 0) or 0)) <= 10
        if want and cur and cur != want:
            if fresh:
                log("sync: Orca 刚下发 %r，应用是 %r -> 切回去" % (want, cur))
                self.apply_model(want)
                cur = live_current() or want
            else:
                log("sync: 应用侧 %r 与 Orca 记录 %r 不同 -> 以应用为准" % (cur, want))
                self.intended["model"] = cur
        if cur and cur != self.reported.get("model"):
            log("sync: 应用侧已变成 %r，回推给 Orca" % (cur,))
            cat = self.get_catalog()
            cat["current"] = cur
            save_catalog(cat)
            self.notify("session/update", {
                "sessionId": sid,
                "update": {
                    "sessionUpdate": "config_option_update",
                    "configOptions": self.config_options(refresh=False),
                },
            })

    # ---------------- 传输 ----------------
    def send(self, obj):
        line = json.dumps(obj, ensure_ascii=False)
        with self.write_lock:
            sys.stdout.write(line + "\n")
            sys.stdout.flush()

    def notify(self, method, params):
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def reply(self, rid, result=None, error=None):
        if rid is None:
            return          # 不是 Orca 发来的请求（桥自己发起的那一轮）：没有可回执的对象
        if error is not None:
            self.send({"jsonrpc": "2.0", "id": rid, "error": error})
        else:
            self.send({"jsonrpc": "2.0", "id": rid,
                       "result": result if result is not None else {}})

    # ---------------- 方法 ----------------
    def handle(self, msg):
        method = msg.get("method")
        rid = msg.get("id")
        params = msg.get("params") or {}

        if method == "initialize":
            self.reply(rid, {
                "protocolVersion": PROTOCOL_VERSION,
                "agentCapabilities": {
                    "loadSession": True,
                    "promptCapabilities": {"image": False, "audio": False,
                                           "embeddedContext": True},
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
            sid = "qw-%s" % uuid.uuid4().hex[:16]
            instr, src = instructions_for(params)
            _key = _bot_key_of(instr, src, params.get("cwd"))
            _first = not bool(_read_inited().get(_key))
            with self.lock:
                self.sessions[sid] = {"first": _first, "system_prompt": instr,
                                      "settings_path": src, "_key": _key,
                                      "cancelled": threading.Event()}
            log("session/new -> %s（%s，instructions %d 字，来自 %s）"
                % (sid, "首轮" if _first else "续用当前对话", len(instr), src or "无"))
            self.reply(rid, {"sessionId": sid, "configOptions": self.config_options(quick=True)})
            return
        if method == "session/load":
            sid = params.get("sessionId") or ("qw-%s" % uuid.uuid4().hex[:16])
            instr, src = instructions_for(params)
            _key = _bot_key_of(instr, src, params.get("cwd"))
            _first = not bool(_read_inited().get(_key))
            with self.lock:
                self.sessions[sid] = {"first": _first, "system_prompt": instr,
                                      "settings_path": src, "_key": _key,
                                      "cancelled": threading.Event()}
            log("session/load -> %s（%s，instructions %d 字）"
                % (sid, "首轮" if _first else "续用当前对话", len(instr)))
            self.reply(rid, {"configOptions": self.config_options()})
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
                self.apply_model(model)
            self.reply(rid, {"configOptions": self.config_options()})
            return
        if method in ("session/set_config_option", "session/update_config", "session/config"):
            log("set_config_option: %r" % (params,))
            cfg_id = params.get("configId") or "mode"
            value = params.get("value")
            if cfg_id == "mode":
                if value in ("default", "fullAccess"):
                    self.mode = value
                self.reply(rid, {"configOptions": self.config_options()})
                return
            if cfg_id == "model":
                self.apply_model(value)
                self.reply(rid, {"configOptions": self.config_options()})
                return
            is_bool = params.get("type") == "boolean" or isinstance(value, bool)
            if is_bool:
                option = {"id": cfg_id, "name": str(cfg_id), "type": "boolean",
                          "currentValue": bool(value)}
            else:
                option = {"id": cfg_id, "name": str(cfg_id), "type": "select",
                          "currentValue": value if value is not None else "",
                          "options": [{"value": value, "name": str(value)}]
                          if value is not None else []}
            self.reply(rid, {"configOptions": [option]})
            return
        if method == "session/cancel":
            sid = params.get("sessionId")
            with self.lock:
                sess = self.sessions.get(sid)
            if sess:
                sess["cancelled"].set()
            # Orca 的 cancel 经常落到一个新拉起的桥进程上（里面没有这条会话），
            # 所以按停 千问办公 要无条件执行 —— 它本来就是个全局动作。
            log("cancel: %s（本进程%s该会话）" % (sid, "有" if sess else "没有"))
            self._stop_generation()
            if rid is not None:
                self.reply(rid, {})
            return
        if method == "session/prompt":
            self.start_prompt(rid, params)
            return
        if rid is not None:
            log("unknown method (replying {}): %s" % method)
            self.reply(rid, {})

    # ---------------- 提问 ----------------
    def _interrupt_running(self):
        """【打断】：让这个应用里正在跑的那一轮停下，和 Orca 点暂停走同一条路。

        返回有没有停掉一轮。没停过的话，后面那条消息就当普通消息发，不提「你被打断过」。
        """
        hit = False
        with self.lock:
            running = list(self.running)
        for s in running:
            with self.lock:
                r = self.sessions.get(s)
            if r is not None:
                r["cancelled"].set()
                r["_break_hit"] = True
            hit = True
        if not hit:
            # 本进程没在跑。同一个应用被别的桥进程占着时，那一轮在别人手里：
            # 看窗口锁上记的进程号，还活着就算有人在跑。
            holder = 0
            try:
                with open(WINDOW_LOCK, "r", encoding="utf-8", errors="replace") as f:
                    holder = int((f.read().split() or ["0"])[0])
            except Exception:
                holder = 0
            if holder and holder != os.getpid() and _pid_alive(holder):
                hit = True
        if hit and _cdp_port_up():
            # 应用没开就不去点停止（点了也没有，而且连接本身可能把应用拉起来）
            self._stop_generation()
        log("打断：%s" % ("已让正在跑的那一轮停下" if hit else "现在没有在跑的轮，按加急处理"))
        return hit

    def _before_turn(self, sess, prio, question, emit, item=None, key=None):
        """排队入口：带优先级的闸门，【打断】的先去停掉正在跑的那一轮。

        返回 (这一轮真正发出去的话, 并进这一轮的其它消息的 item 列表)。
        打断的会在开头加一句说明；排队的几条普通消息（同一个会话的）会并进同一轮。
        """
        hit = self._interrupt_running() if prio == "break" else False
        _extra = {"item": item, "key": key, "size": len(question)}
        if prio == "break":
            merged = self.turn_gate.acquire(_PRIO[prio], on_wait=lambda: emit(_QUEUE_NOTE["break"]), **_extra)
            # 上一轮是被上面按停的，停止位还留着；这一轮是新的，不能一上来就被停
            sess["cancelled"].clear()
        elif prio:
            merged = self.turn_gate.acquire(_PRIO[prio], on_wait=lambda: emit(_QUEUE_NOTE[prio]), **_extra)
        else:
            merged = self.turn_gate.acquire(_PRIO[""], **_extra)
        if merged is None:
            # 这条已并进前面那一轮一起处理，不用再单独跑；回执由那一轮结尾补
            return None, []
        merged = [m for m in merged if isinstance(m, tuple)]
        if merged:
            emit(_MERGE_NOTE % len(merged))
            question = ("【下面一共排了 %d 条消息，按先后顺序逐条看完后一并处理。】\n\n%s" % (
                len(merged) + 1,
                "\n\n────────────────\n【下一条排队的消息】\n".join(
                    [question] + [str(m[2]) for m in merged])))
        if hit:
            question = ("【打断】你正在做的那一轮已经被停下，没有做完。先按下面这条纠正处理，"
                        "再决定原来的活接着做、重做或作废。\n\n" + question)
        return question, merged

    def _orca_break_watch(self, sid, sess, emit, stop):
        """这一轮跑着的时候每 2 秒看一眼 Orca 的排队表（做法和豆包桥相同）。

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
                if self._interrupt_running():
                    threading.Thread(target=self._orca_break_turn, args=(sid, sess, emit, text),
                                     daemon=True).start()
                return
            except Exception as e:
                log("盯 Orca 排队表里的【打断】出错，不再盯：%r" % (e,))
                return

    def _orca_break_turn(self, sid, sess, emit, text):
        """排队表里的【打断】：等被打断的那一轮退出后，单独跑一轮处理它。"""
        self.turn_gate.acquire(_PRIO["break"])
        sess["cancelled"].clear()          # 上一轮是被按停的，停止位还留着；这一轮是新的
        wl = WindowLock()
        got = wl.acquire(poll=0.25)
        self.active += 1
        try:
            q = ("【打断】你正在做的那一轮已经被停下，没有做完。先按下面这条纠正处理，"
                 "再决定原来的活接着做、重做还是作废。\n\n" + text)
            if REPLY_RULE and REPLY_RULE_TEXT not in q:
                q = q + REPLY_RULE_TEXT
            _n = _label_sender(text) or ""
            if _n:
                emit("（来自：%s）\n" % _n)
            log("处理排队表里的【打断】，单独跑一轮（%d 字）" % len(q))
            try:
                self._ask(q, False, emit, sess["cancelled"], None, sess)
            except Exception as e:
                log("处理排队表里的【打断】出错：%r" % (e,))
                reset_cdp()
                emit("（没回话：%s）" % (e,))
        finally:
            self.active -= 1
            if got:
                wl.release()
            self.turn_gate.release()

    def _take_senders(self, sid, rid, merged):
        """取出这一轮（连同并进来的那几条）各自的发件人，名字去重、按先后排。"""
        out = []
        for key in [(sid, rid)] + [(m[1], m[0]) for m in merged if isinstance(m, tuple) and len(m) > 2]:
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
            if n and n not in out:
                out.append(n)
        return out

    def _reply_cancelled(self, rid, emit, sess, first):
        """这一轮被停掉了。是【打断】造成的就在 Orca 里说明一句；停在首轮的把设定放回去。"""
        if (sess or {}).pop("_break_hit", False):
            try:
                emit("\n\n（这一轮被【打断】消息中止，没有做完；打断的内容马上到，按它处理后再决定这轮的活怎么接着做）")
            except Exception:
                pass
            if first and sess.get("_sys_prompt_full"):
                # 停在首轮：设定还没送进去，放回去，下一轮重新注入，否则它不知道自己是谁
                sess["system_prompt"] = sess["_sys_prompt_full"]
                sess["first"] = True
        self.reply(rid, {"stopReason": "cancelled"})

    def _stop_generation(self):
        """按停 千问办公 桌面版里正在生成的那一轮（同步做）。

        Orca 暂停/停止会发 session/cancel，但应用自己不会停 —— 早先桥只结束等待，
        千问办公 还在接着写。必须同步：Orca 发完 cancel 常常一秒内就断开 stdin。
        这里用一条独立连接去点停止按钮，不抢正在用的那条。
        """
        try:
            c = _connect_cdp()
            res = c.stop()
            log("已请求 千问办公 停止生成：%r" % (res,))
            return res
        except Exception as e:
            log("停止 千问办公 生成失败：%r" % (e,))
            return None

    def start_prompt(self, rid, params):
        sid = params.get("sessionId")
        with self.lock:
            sess = self.sessions.get(sid)
        if not sess:
            self.reply(rid, error={"code": -32602, "message": "unknown sessionId"})
            return
        sess["cancelled"].clear()

        parts = []
        for b in params.get("prompt") or []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text":
                parts.append(b.get("text") or "")
            elif b.get("type") == "resource_link":
                parts.append("[文件] %s" % (b.get("uri") or ""))
            elif b.get("type") == "resource":
                res = b.get("resource") or {}
                if res.get("text"):
                    parts.append(res["text"])
        question = "\n".join(p for p in parts if p).strip()
        if not question:
            self.reply(rid, {"stopReason": "end_turn"})
            return

        _dump_prompt(params)
        user_parts = [p for p in parts if not _is_sys_block(p)]
        # 与豆包桥同一段解析（见文件上方 orca-prompt 段）：先取出用户真正说的话
        # 加急/打断标记要在剥离之前、从原始文本里认（群历史是 JSON，剥完就只剩纯文字）
        _raw = question
        prio = _urgent_kind(question)
        if prio:
            log("这条消息带【%s】标记，按优先级 %d 排队"
                % ("打断" if prio == "break" else "加急", _PRIO[prio]))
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
            self.notify("session/update", {
                "sessionId": sid,
                "update": {"sessionUpdate": "agent_message_chunk",
                           "content": {"type": "text", "text": "（这条已经并进前面某一轮一起处理过了。）\n"}},
            })
            self.reply(rid, {"stopReason": "end_turn"})
            return
        if not prio and _kind == "user" and not sent_by and _owner_typed(_raw):
            # 主人直接打字发来的：排在所有机器人邮件（包括加急）前面
            prio = "owner"
            log("主人直接发来的消息，排在机器人邮件前面（优先级 %s）" % _PRIO[prio])
        if _kind in ("sys_only", "ping", "onboarding"):
            if _kind == "sys_only":
                sess["first"] = not bool(_read_inited().get(sess.get("_key")))
            text = {"sys_only": "（已收到开机设定，等你的消息。）",
                    "ping": "（我在，有具体的事直接说就行。）",
                    "onboarding": "（我在。直接说要做什么就行。）"}[_kind]
            self.notify("session/update", {
                "sessionId": sid,
                "update": {"sessionUpdate": "agent_message_chunk",
                           "content": {"type": "text", "text": text}},
            })
            self.reply(rid, {"stopReason": "end_turn"})
            log("这一轮没有可答的用户话（%s），本地回一句，不打扰 千问办公" % _kind)
            return

        # 这条是谁发来的：留给这一轮回答的最前面显示（整理记忆那种轮不显示）
        try:
            self._senders[(sid, rid)] = ("" if _kind == "tidy" else
                                         sent_by or _sender_name(_raw, _load_sender_map()))
        except Exception:
            self._senders[(sid, rid)] = ""
        self._host_seen[(sid, rid)] = (question if _kind == "user" else "", _host is True)
        first = sess["first"] and _kind != "tidy"     # 整理记忆不涉及设定注入
        sess["first"] = False
        sys_prompt = (sess.get("system_prompt") or "").strip()
        if first and sys_prompt:
            # 输入框吃不下几万字：前 3000 字内联，其余靠指回原文件补齐
            head = sys_prompt
            if len(sys_prompt) > 3000:
                head = sys_prompt[:3000] + "\n……（其余设定已省略）"
            pointer = ""
            if len(sys_prompt) > 3000 and sess.get("settings_path"):
                pointer = ("\n\n【完整设定（共 %d 字）在 %s\n"
                           "需要细节时先读这个文件，再回答】"
                           % (len(sys_prompt), sess["settings_path"]))
            question = ("【以下是你在这个对话里的常驻设定，请严格遵守】\n%s%s\n\n【用户消息】\n%s"
                        % (head, pointer, question))
            sess["system_prompt"] = ""
            log("首轮已注入常驻设定 %d 字（全文 %d 字，文件 %s）"
                % (len(head), len(sys_prompt), sess.get("settings_path") or "无"))

        if first and sys_prompt:
            sess["_sys_prompt_full"] = sys_prompt     # 首轮被打断时要放回去
        def emit(text):
            if not text:
                return
            self.notify("session/update", {
                "sessionId": sid,
                "update": {"sessionUpdate": "agent_message_chunk",
                           "content": {"type": "text", "text": text}},
            })

        if REPLY_RULE and _kind != "tidy" and REPLY_RULE_TEXT not in question:
            question = question + REPLY_RULE_TEXT

        def worker():
            # 同一个应用加两个机器人时，窗口只能一轮一轮来（跨进程锁）
            q, merged = self._before_turn(sess, prio, question, emit,
                                          item=(rid, sid, question.replace(REPLY_RULE_TEXT, "")), key=sid)
            if q is None:
                # 这条已并进前面那一轮一起处理，不用再单独跑；回执由那一轮结尾补
                return
            _cards = _orca_queue_waiting(_orca_agent_id(), question, True)[:_ORCA_MERGED_MAX] if _kind == "user" else []
            if _cards:
                # Orca 自己扣着、还没送给桥的几条：直接读出来并进这一轮（主人取消过的不会被读出来）
                log("Orca 里还排着 %d 条发给这个机器人的消息，并进这一轮一起处理（已取消的不算）" % len(_cards))
                _orca_merged_mark([t for _p, t, _m in _cards])
                _orca_withdraw(_orca_agent_id(), [m for _p, _t, m in _cards])
                emit(_MERGE_NOTE % len(_cards))
                q = ("【下面一共排了 %d 条消息，按先后顺序逐条看完后一并处理。】\n\n%s" % (
                    len(_cards) + 1,
                    "\n\n────────────────\n【下一条排队的消息】\n".join(
                        [q] + [str(t) for _p, t, _m in _cards])))
            _rv = _review_kind(q)
            if _rv == "part":
                log("收到的消息里混着豆包内容审核的提示，正文不完整：%r" % q.strip()[:60])
                q = q + _REVIEW_IN_PART_Q
            elif _rv == "only":
                log("收到的这条消息只有豆包内容审核的提示，没有正文，不叫醒应用：%r" % q.strip()[:60])
            # 回答最前面先写这一轮回的是谁发来的消息（并进来的那几条的发件人也列上）
            from_ = self._take_senders(sid, rid, merged)
            wl = WindowLock()
            got = wl.acquire(
                on_wait=lambda: emit("（千问办公窗口正被另一个机器人占用，这条排队等它跑完…）\n\n"),
                poll=(0.25 if prio else 2.0),
                max_wait=BUSY_MAX_WAIT)
            if from_:
                emit(_incoming_line(from_[0], question) + "\n")
            # 并进这一轮的几条消息：回答里放一个可点开的折叠块（点开才看到每条的原文）
            try:
                _merged_texts = [str(m[2]) for m in merged] + [str(t) for _p, t, _m in _cards]
                if _merged_texts and _MERGE_DETAILS:
                    emit(_merge_details([("", _t) for _t in _merged_texts]))
            except Exception as e:
                log("并进来的消息折叠块没有发出去（不影响这一轮）：%r" % (e,))
            if not got:
                # 等不到锁：宁可明说没处理，也不要让消息悄悄消失
                emit("（千问办公窗口被另一个会话占用超过 %d 分钟，**这条没有处理**，请稍后再发一次。）\n"
                     % max(1, BUSY_MAX_WAIT // 60))
                self.reply(rid, {"stopReason": "end_turn"})
                log("等锁超时，已回执未处理 rid=%s" % rid)
                for _m in merged:
                    self.reply(_m[0], {"stopReason": "end_turn"})
                self.turn_gate.release()
                return
            self.active += 1
            self.running[sid] = first
            # 这一轮跑着的时候，盯着 Orca 的排队表：有没有【打断】被扣在里面（发的人没带立刻送达）
            _watch = threading.Event() if _kind == "user" else None
            if _watch is not None:
                threading.Thread(target=self._orca_break_watch, args=(sid, sess, emit, _watch),
                                 daemon=True).start()
            try:
                try:
                    self.sync_model(sid)
                except Exception as e:
                    log("sync_model 失败：%r" % (e,))
                if _rv == "only":
                    emit(_REVIEW_IN_ONLY_NOTE)
                    self.reply(rid, {"stopReason": "end_turn"})
                else:
                    try:
                        self._ask(q, first, emit, sess["cancelled"], rid, sess)
                    except Exception as e:
                        log("ask 异常：%r" % (e,))
                        reset_cdp()
                        emit("（千问办公 没回话：%s）" % (e,))
                self.reply(rid, {"stopReason": "end_turn"})
                if _rv == "part":
                    emit(_REVIEW_IN_PART_NOTE)
                if _rv:
                    for _n in [n for n in from_ if n and n != "你"]:
                        threading.Thread(target=_notify_review, args=(_n, _rv, q), daemon=True).start()
            finally:
                if _watch is not None:
                    _watch.set()
                self.active -= 1
                self.running.pop(sid, None)
                if got:
                    wl.release()
                self.turn_gate.release()
                for _m in merged:
                    # 并进来的那几条：内容已在上面一起处理，这里替它们回执
                    try:
                        self.reply(_m[0], {"stopReason": "end_turn"})
                    except Exception:
                        pass

        threading.Thread(target=worker, daemon=True).start()

    _IMG_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp",
                "image/gif": "gif", "image/bmp": "bmp"}

    def _emit_media(self, cdp, emit, sess):
        """答完之后补发图片与附件链接。

        Orca 的 ACP 客户端只累加 text 块，图只能落盘给路径；附件同理。
        """
        base = os.path.dirname((sess or {}).get("settings_path") or "") or \
            os.path.join(os.path.expanduser("~"), ".qwenwork", "bridge-media")
        d = os.path.join(base, "images")
        imgs = cdp.answer_images()
        for im in imgs:
            data = im.get("data") or ""
            raw = b""
            mime = "image/png"
            if data.startswith("data:") and "," in data:
                head, _, b64 = data.partition(",")
                if ";" in head:
                    mime = head[5:head.index(";")] or mime
                import base64
                try:
                    raw = base64.b64decode(b64)
                except Exception:
                    raw = b""
            dim = "%dx%d" % (int(im.get("w") or 0), int(im.get("h") or 0))
            if not raw:
                src = im.get("src") or ""
                if src:
                    emit("\n\n（千问办公 回了张图，%s，地址：%s）\n" % (dim, src))
                continue
            try:
                os.makedirs(d, exist_ok=True)
                fn = time.strftime("%Y%m%d-%H%M%S") + "-%03d.%s" % (
                    int(time.time() * 1000) % 1000, self._IMG_EXT.get(mime, "png"))
                path = os.path.join(d, fn)
                with open(path, "wb") as f:
                    f.write(raw)
            except Exception as e:
                log("图片写盘失败：%r" % (e,))
                continue
            emit("\n\n（千问办公 回了张图，%s %d KB，已存到： %s ）\n"
                 % (dim, max(1, len(raw) // 1024), _md_path(path)))
            log("图片落盘：%s（%d 字节）" % (path, len(raw)))
        for f in cdp.answer_files():
            emit("\n（附件：%s → %s）\n" % ((f.get("name") or "文件")[:60], f.get("url") or ""))

    def _ask(self, question, first, emit, cancelled, rid, sess=None):
        """发问并等回答。等回答期间页面长时间不响应时，重新连接后接着等，不重复发。

        2026-12-10：桥和页面之间只有一条连接，每次读取最多等 40 秒（连不上会再试一次）。
        千问办公做长任务时，页面有时会一分多钟不回应，这时这一轮就被整轮放弃，
        Orca 里看到「千问办公 没回话：Connection timed out」—— 可那句话已经发出去了，
        千问办公也在做，只是回答没人取（当天日志里出现了十几次）。
        现在：已经发出去的，读超时就重新连接接着等；连续几次都读不到才放弃，并说明话已发出。
        """
        state = {"sent": False}
        for attempt in range(4):
            try:
                return self._ask_once(question, first, emit, cancelled, rid, sess, state)
            except qwask.websocket.WebSocketTimeoutException:
                if not state["sent"]:
                    raise            # 还没发出去就断开了：照旧报错，这一轮没有发
                reset_cdp()
                if cancelled.is_set() or attempt == 3:
                    break
                log("等回答时页面没响应（第 %d 次），重新连接后接着等" % (attempt + 1))
                time.sleep(3)
        raise RuntimeError("这一条已经发给千问办公，但它的页面一直没响应，读不到回答；"
                           "稍后到千问办公窗口里看结果，或等它空闲后重发")

    def _ask_once(self, question, first, emit, cancelled, rid, sess, state):
        _resume = bool(state.get("sent"))
        t0 = time.time()
        log("ask(first=%s)%s: %s" % (first, "（接着等）" if _resume else "",
                                    question[:80].replace("\n", " ")))
        dump_orca_handle()
        with _CDP_LOCK:
            cdp = CDP()
            if _resume:
                first = False
            if first:
                r = cdp.new_task()
                # 「按钮还没出现」多半是界面没加载完，等一等人再点；其他失败不重复点
                for _ in range(3):
                    if r != "no-btn":
                        break
                    time.sleep(3)
                    _wait_ready(cdp, 10)
                    r = cdp.new_task()
                if r != "clicked":
                    # 点「新建任务」没真的切走就发出去，消息会落进上一条旧对话
                    # （12-06 踩过：发进了 18 小时前那个会话）。宁可这轮不发。
                    log("new_task failed: %s" % r)
                    emit("（千问办公 切不到新任务：%s，这轮没发。）" % r)
                    self.reply(rid, {"stopReason": "end_turn"})
                    return
                time.sleep(1.2)
            # 按「这句话对应的那条用户消息」定位本轮，不用条数：切换任务时上一个
            # 对话的页面不会立刻撤掉，条数会一会儿多一会儿少（12-06 实测因此等到超时）。
            before = 0
            before_ans = ""
            before_imgs = set()
            # 2026-12-10：应用里另有一个任务正在生成时，这时发进去的话可能被应用排队，
            # 等它做完才发出；桥容易在这中间判成「没发出去」。所以先等它做完再发。
            # 豆包那边当天踩过（PITFALLS 第 77 条）。
            if _resume:
                pass
            elif not _wait_idle(cdp, cancelled, int(os.environ.get("QW_BUSY_WAIT", "0")),
                                "千问办公", emit):
                self.reply(rid, {"stopReason": "end_turn"})
                return
            if _resume:
                log("已重新连上千问办公，接着等这一轮的回答")
            elif not cdp.send(question):
                self.reply(rid, {"stopReason": "end_turn"})
                emit("（千问办公 没发出去：%s）" % (getattr(cdp, "last_error", "") or "未知原因"))
                return
            else:
                log("sent in %.1fs" % (time.time() - t0))
            state["sent"] = True
            # 记下发出去那一刻的状态行：它属于上一轮。空正文收工必须
            # 看到状态行变了，否则会把上一条的「已完成」当成本条。
            status_at_send = "" if _resume else (cdp.turn_status() or "").strip()
            saw_busy = False   # 这一轮是否亲眼见过「生成中」

            sent_text = ""
            best_text = ""   # 见过的最长正文：界面是渐进渲染，末尾那次读可能只读到开头
            last_change = time.time()
            _pg_next = time.time() + 2
            _pg_last = ""
            # 12-09（借豆包 dbask 的做法）：等的时候每 30 秒报一次进站，
            # 以及盯住窗口有没有被切到别的会话——切走了就永远读不到这条的回答。
            _hb_next = time.time() + 30
            _want_chat = qwask.target_chat()
            _chat_next = time.time() + 5
            _chat_strikes = 0
            _ns_note = False
            deadline = time.time() + ASK_TIMEOUT
            started = False
            held = False
            while time.time() < deadline:
                if cancelled.is_set():
                    self._reply_cancelled(rid, emit, sess, first)
                    return
                if time.time() >= _hb_next:
                    _hb_next = time.time() + 30
                    log("等待回答中：已等 %.0fs，当前 %d 字"
                        % (time.time() - t0, len(sent_text or "")))
                _ft = int(os.environ.get("QW_FIRST_TOKEN_TIMEOUT", "1800"))
                if (not started) and (not sent_text.strip()) and (time.time() - t0 >= _ft) and (not cdp.busy()):
                    log("first token timeout %.0fs -> abort" % (time.time() - t0))
                    emit("（千问办公 %.0f 秒没有任何回应，按无响应结束；可能是额度/限流或页面阻塞。）"
                         % (time.time() - t0))
                    self.reply(rid, {"stopReason": "end_turn"})
                    return
                loc = cdp._locate(question) or {}
                now_cnt = 1 if loc.get("found") else 0
                if now_cnt > before:
                    started = True
                cur = loc.get("answer") or ""
                # 生成中的「千问办公 / 已处理 Ns / 思考中」这类外壳不算正文，
                # 只累计真正的 markdown 文本；答完再一次性分片发出去。
                if cur != sent_text:
                    if len(cur or "") > len(best_text):
                        best_text = cur
                    sent_text = cur
                    last_change = time.time()
                    deadline = time.time() + ASK_TIMEOUT   # 12-15：有产出就续期，长任务不因总时长被砍
                # 「这一轮有了新内容」有两种表现：多出一条 .cr-agent（常见），
                # 或者还是同一个气泡但正文变了（消息续在原轮里）。早先只看条数，
                # 第二种情况会一直 started=False，硬等满 ASK_TIMEOUT —— 表现就是
                # 在 Orca 里暂停/停止一次之后，千问办公 再也不回话。
                fresh = started or (sent_text.strip() and sent_text != before_ans)
                # 纯图片/纯附件回复：正文是空的，下面的 fresh 永远不成立，
                # 会硬等到 ASK_TIMEOUT。没有文字但有图，就按答完处理。
                _media_new = False
                if (not sent_text.strip()) and time.time() - last_change >= 3.0:
                    try:
                        _media_new = any(
                            _im_sig(im) not in before_imgs
                            for im in cdp.answer_images())
                    except Exception:
                        _media_new = False
                if _media_new:
                    log("done in %.1fs（只有图片，没有文字）" % (time.time() - t0))
                    try:
                        self._emit_media(cdp, emit, sess)
                    except Exception as e:
                        log("media failed: %r" % (e,))
                    self.reply(rid, {"stopReason": "end_turn"})
                    return
                _busy = cdp.busy()
                if _busy:
                    saw_busy = True
                if _want_chat and time.time() >= _chat_next:
                    _chat_next = time.time() + 5
                    try:
                        _cur_chat = cdp.current_chat()
                    except Exception:
                        _cur_chat = ""
                    if _cur_chat and _cur_chat != _want_chat:
                        _chat_strikes += 1
                        log("取答案时窗口被切走（现在=%s，应为=%s），第 %d 次"
                            % (_cur_chat, _want_chat, _chat_strikes))
                        if _chat_strikes >= 2:
                            emit("（取答案期间千问办公被切到别的会话（%s），这条读不到了，请重发。）"
                                 % _cur_chat)
                            self.reply(rid, {"stopReason": "end_turn"})
                            return
                    else:
                        _chat_strikes = 0
                # 12-08：长任务几十秒不出正文是常态。先看界面计时器（已处理 Ns）有没有在走，
                # 在走就说明还活着，刷新 last_change；只有计时器也不动 300 秒才按停。
                if time.time() >= _pg_next:
                    _pg_next = time.time() + 2
                    try:
                        _pg = cdp.progress_text()
                    except Exception:
                        _pg = ""
                    if _pg and _pg != _pg_last:
                        _pg_last = _pg
                        last_change = time.time()
                        deadline = time.time() + ASK_TIMEOUT   # 12-15：界面计时器在走就续期
                idle_ok = (time.time() - last_change >= 1.0 and not _busy)
                # 12-08 实测：应用会卡在「生成中」但一个字都不出（界面一直转，Orca 显示 done）。
                # 以前用「20 秒没变化就算完成」兜底，把卡死当成了答完。现在改成：仍在生成 +
                # 超过 _stall 秒没输出 → 按停并报错，别再假装完成。
                if _busy and (time.time() - last_change >= STALL_TIMEOUT):
                    log("stall: busy 但 %.0fs 无输出 -> 按停" % (time.time() - last_change))
                    try:
                        self._stop_generation()
                    except Exception:
                        pass
                    emit("（生成卡住：界面一直显示在写，但 %.0f 秒没有任何输出。已按停，请重发这条。）"
                         % (time.time() - last_change))
                    self.reply(rid, {"stopReason": "end_turn"})
                    return
                # HARD_EMPTY：等了一整段时间“一个字没有 + 界面不忙 + 连计时器都不动”，才收工。
                # 12-09 修正：原来从发送时刻 t0 起算，长任务（十几分钟）必被误杀。
                # 现在从 last_change 起算（正文、计时器每次刷新都会顶它），
                # 只要界面还在推进——哪怕 10 分钟没出正文——就不算空。
                if (time.time() - last_change >= HARD_EMPTY_TIMEOUT
                        and not (sent_text or "").strip() and not _busy
                        and time.time() - t0 > 30):
                    log("HARD_EMPTY idle=%.0fs total=%.0fs, status=%r"
                        % (time.time() - last_change, time.time() - t0, cdp.turn_status()))
                    emit("（这一轮 %.0f 秒没有任何推进，先结束；详情看桥日志。）" % (time.time() - last_change))
                    self.reply(rid, {"stopReason": "end_turn"})
                    return

                if idle_ok and fresh and sent_text.strip() and qwask.looks_cut(sent_text) \
                        and time.time() - last_change < qwask.CUT_WAIT:
                    # 结尾像没写完（冒号、半个词收尾）：应用可能分几段写，先不收工，
                    # 最多再等 CUT_WAIT 秒；它接着写了就继续正常等待，没写就按完成处理。
                    if not held:
                        held = True
                        log("这一段显示结束了，但结尾像没写完，再等千问办公接着写（最多 %d 秒）"
                            % qwask.CUT_WAIT)
                elif idle_ok and started and saw_busy and not (sent_text or "").strip() and "完成" in (cdp.turn_status() or "") and (cdp.turn_status() or "").strip() != status_at_send and time.time() - t0 > 8:
                    # 应用已宣告完成，但这一轮没有新正文（只执行了命令/回复与上轮相同）。
                    # 老逻辑要求 fresh+非空，于是一直等到 ASK_TIMEOUT（实测 6 分钟+）。
                    log("done(empty) in %.1fs, status=%r" % (time.time() - t0, cdp.turn_status()))
                    emit("（这一轮应用没有文字输出，已结束。）")
                    self.reply(rid, {"stopReason": "end_turn"})
                    return
                elif idle_ok and not started and time.time() - t0 > NOT_STARTED_TIMEOUT:
                    # 12-11 新增的例外：状态行和发出去那一刻相比变了样（比如从「任务已完成」
                    # 变成「思考已完成」），说明应用接了新活、只是还没把这条显示出来。
                    # 这时不放弃，最多再等到 NOT_STARTED_BUSY_TIMEOUT。
                    if (_status_phase(cdp.turn_status()) != _status_phase(status_at_send)
                            and time.time() - t0 <= NOT_STARTED_BUSY_TIMEOUT):
                        if not _ns_note:
                            _ns_note = True
                            log("这条 %.0f 秒还没显示出来，但应用的状态行已经变了（%r），接着等（最多 %d 秒）"
                                % (time.time() - t0, cdp.turn_status(), NOT_STARTED_BUSY_TIMEOUT))
                    else:
                        # 应用压根没开始这一轮（状态行还停在上一条）：消息可能没发出去。
                        # 12-09：原来写死 25s，实测同一窗口里人也在打字时，25s 内界面还没回显
                        # 就被判「没发出去」，锁一放，下一条 prompt 直接把输入框覆盖掉——这一轮就丢了。
                        log("not-started in %.1fs, status=%r" % (time.time() - t0, cdp.turn_status()))
                        emit("（千问办公 %.0f 秒还没开始回应这条，可能没发出去；请重发。）" % (time.time() - t0))
                        self.reply(rid, {"stopReason": "end_turn"})
                        return
                elif idle_ok and fresh and sent_text.strip():
                    # 收工前再读一次：界面渐进渲染，状态先变「完成」、正文后补齐，
                    # 直接拿最后一次读到的 sent_text 会交出去半句（实测只交了 2 个字）。
                    time.sleep(1.2)
                    tail = (cdp._locate(question) or {}).get("answer") or ""
                    out_text = tail if len(tail) > len(best_text) else best_text
                    if len(out_text) < len(sent_text):
                        out_text = sent_text
                    if held:
                        log("等到了后续内容：%d chars" % len(out_text))
                    log("done in %.1fs, %d chars" % (time.time() - t0, len(out_text)))
                    _mark_inited((sess or dict()).get("_key"))
                    step = 400
                    _dirs = _path_dirs(question, (sess or {}).get("cwd"))   # 不带盘符的路径可能相对的目录
                    for _piece in _out_pieces(out_text):
                        if cancelled.is_set():
                            self._reply_cancelled(rid, emit, sess, first)
                            return
                        emit(_fix_paths(_piece, _dirs))
                        time.sleep(0.02)
                    try:
                        self._emit_media(cdp, emit, sess)
                    except Exception as e:
                        log("media failed: %r" % (e,))
                    self.reply(rid, {"stopReason": "end_turn"})
                    return
                time.sleep(0.5)
        log("timeout after %.0fs" % (time.time() - t0))
        # 超时也要说话：空 turn 在 Orca 里只是"没内容"，用户完全不知道发生了什么。
        emit("（千问办公 %.0f 秒没给完答案，这轮先停在这里。）" % (time.time() - t0))
        self.reply(rid, {"stopReason": "end_turn"})

    def serve(self):
        rotate_logs()
        log("local serve start argv=%r" % (sys.argv,))
        while True:
            try:
                raw = sys.stdin.buffer.readline()
            except Exception as e:
                log("stdin 读失败：%r" % (e,))
                return
            if not raw:
                log("stdin EOF -> exit（在跑 %d 轮）" % self.active)
                if self.active > 0:
                    # Orca 关掉桥时 千问办公 不会自己停，走之前先按停
                    self._stop_generation()
                return
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            log("recv: %s" % line[:160])
            try:
                msg = json.loads(line)
            except Exception:
                log("bad json: %s" % line[:200])
                continue
            try:
                self.handle(msg)
            except Exception as e:
                log("handler 出错：%r" % (e,))
                if msg.get("id") is not None:
                    self.reply(msg["id"], error={"code": -32603, "message": repr(e)[:300]})


def main() -> int:
    argv = sys.argv[1:]
    if "--version" in argv or "-v" in argv:
        print(VERSION)
        return 0
    if "--help" in argv or "-h" in argv:
        print(__doc__)
        return 0
    if "--acp" not in argv and "--acp-transport" not in argv:
        sys.stderr.write("qwenwork.exe（Orca 桥）只支持 --acp / --version\n")
        return 2
    _h = dump_orca_handle()
    log("orca 终端句柄：%s ｜ agentSessionId：%s" % (
        "已写入 " + HANDLE_FILE if _h else "未拿到（ORCA_TERMINAL_HANDLE 为空）",
        (os.environ.get("ORCA_AGENT_SESSION_ID") or "空")[:8]))
    LocalAcp().serve()
    return 0


if __name__ == "__main__":
    sys.exit(main())
