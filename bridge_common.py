# -*- coding: utf-8 -*-
"""bridge_common.py — 三座桥（豆包 / 千问办公 / WorkBuddy）共用的 Orca 请求解析。

2026-12-15：原来这段在三个 *_acp.py 里各抄一份，靠 tests/test_prompt_parse.py 比对
是否漂移；已经漂过一次（公共段被各自塞进私有函数）。现在只留这一份，三座桥都从这里导入。
`_log` 由各桥在启动时用 `set_log(自己的 log 函数)` 注入。
"""
import os
import re

_log = None


def set_log(fn):
    """各桥把自己的 log 函数接进来；没接就静默。"""
    global _log
    _log = fn


def _logmsg(msg):
    if _log is not None:
        try:
            _log(msg)
        except Exception:
            pass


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
        _logmsg("Orca 的整理记忆指令（%d 字）：去掉开头的其他聊天一览，其余原样发出（%d 字）"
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
        _logmsg("剥掉一段 Orca 的%s（%d 字 → 剩 %d 字）" % (_tag, len(_before), len(question)))
    if not question or _is_onboarding(question):
        # 分块发的那一半：把「不是 [Orca: 开头」的块捞回来当用户话。
        _uo = "\n".join(user_parts).strip()
        if _uo and not _is_onboarding(_uo):
            _logmsg("从独立块取到用户话（%d 字）" % len(_uo))
            question = _uo
    if _is_onboarding(question):
        # 用户的话可能夹在规则正文和结尾那句 Orca 提示之间，先从中间抠出来再判断。
        _tail = _orca_tail(question)
        if _tail and not _is_onboarding(_tail):
            _logmsg("从 onboarding 文本里取到用户话（%d 字）" % len(_tail))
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
