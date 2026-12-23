# -*- coding: utf-8 -*-
"""test_merge_details.py — 并进这一轮的几条消息，在回答里放一个可以点开的折叠块；
以及回答最前面那一行「谁发来的、关于哪个任务、开头说了什么」。不连豆包，不连 Orca。

用法：python tests/test_merge_details.py      退出码 0 = 全过
"""
import os
import sys
from tempfile import gettempdir, mkdtemp

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

# 测试不碰正式的日志和锁：都指到临时目录去
_TMP = mkdtemp(prefix="doubao_bridge_test_")  # 每次全新目录，不复用旧 senders.json
os.makedirs(_TMP, exist_ok=True)
os.environ["DOUBAO_BRIDGE_LOG"] = os.path.join(_TMP, "bridge.log")
os.environ["DOUBAO_WINDOW_LOCK"] = os.path.join(_TMP, "window.lock")

import doubao_acp as acp  # noqa: E402

bad = []


def ok(name, cond, detail=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + ("" if cond else "  " + str(detail)[:300]))
    if not cond:
        bad.append(name)


# 一封真实的机器人邮件（2026-12-14 10:48 豆包分身发给豆包的那一封，正文有删减）
MAIL = (
    "【下面一共排了 2 条消息，按先后顺序逐条看完后一并处理。】\n\n"
    "──── From: ORCA_SESSION_ID:D0F76820-F0C5-4C60-B10E-2E8C6803650C (orca_session_id:d0f76820-f0c5-4c60-b10e-2e8c6803650c) (status) ────\n"
    "Subject: Re: 【执行】遗忘之穴进洞崩（客户端 spine 空指针）继续追 + 正门强制入口层（\n"
    "（来自：豆包分身）\n"
    "\n"
    "收到，按这个执行位状态停住：#328 记为收，三条热更补丁不落（`files/m.lua` 属改客户端，等主人点头），60 s 静置统计不做。"
    "当前 server/device 锁已空，我不会再动 `cave2` 下任何文件，也不接新单，停在待命。下一步动作等主人或你派单再起。\n"
    "\n"
    "[Reply: orca orchestration reply --id msg_5a30622d202e --from orca_session_id:fbc5cf9a-4d14-472e-8e9c-e5a2380d675d --body '...']\n"
    "────────────────────────────────────────────────────────────\n"
    "\n"
    "[Agent mail. Status never wakes: put where your work stands on your item (bot) or task (worker), and read theirs there.]\n")

line = acp._incoming_line("豆包分身", MAIL)
ok("回答最前面那一行：写明谁发的、是回信、关于哪个任务、标题",
   line.startswith("（来自：豆包分身｜回信 #328｜「遗忘之穴进洞崩（客户端 spine 空指针）继续追 + 正门…」"), line)
ok("同一行后面带正文开头的一句话，字数到了就截断并以…结尾",
   "｜说：收到，按这个执行位状态停住：#328 记为收" in line and line.endswith("…）"), line)
ok("这一行是短的一行：不换行、不超过 160 个字", "\n" not in line and len(line) <= 160, (len(line), line))
ok("不把邮件头、邮件工具的固定说明抄进这一行", "────" not in line and "Agent mail" not in line and "Subject:" not in line)

head, lead, said, body = acp._digest_parts("", MAIL)
ok("没给名字时，名字取正文第一行的「（来自：…）」", head.startswith("来自：豆包分身"), head)
ok("正文里去掉了邮件头、Reply 指令和固定说明，只留对方写的话",
   body.startswith("收到，按这个执行位状态停住") and "[Reply:" not in body and "Agent mail" not in body
   and "────" not in body and "Subject:" not in body, body)

q = ("──── From: ORCA_SESSION_ID:48173833-798B-4B50-9DD3-1A49892FF981 (question) ────\n"
     "Subject: 要不要先做 60 秒静置统计？\n"
     "（来自：千问）\n"
     "\n"
     "#329 的三条要不要现在定？请主人选一条。\n")
ok("对方是提问、而且不是回信时，写「提问」和「问：」",
   acp._incoming_line("", q) == "（来自：千问｜提问 #329｜「要不要先做 60 秒静置统计？」｜问：#329 的三条要不要现在定？请主人选一条。）",
   acp._incoming_line("", q))

ok("机器人直接发的消息（没有邮件头、没有标题）：只写谁发的和开头一句话",
   acp._incoming_line("", "（来自：豆包）\n#211 请继续追崩溃点，结果写到报告里。")
   == "（来自：豆包｜说：#211 请继续追崩溃点，结果写到报告里。）",
   acp._incoming_line("", "（来自：豆包）\n#211 请继续追崩溃点，结果写到报告里。"))
ok("主人自己打字发来的，照旧只写「（来自：你）」",
   acp._incoming_line("你", "继续") == "（来自：你）")

out = acp._merge_details([("豆包分身", MAIL), ("千问", "#325 不接手"), ("", "#326 第三条")])
lines = out.split("\n")
ok("折叠块：<details> 单独占一行、紧跟 <summary>、</details> 单独占一行，前后各空两行",
   out.startswith("\n\n<details>\n<summary>") and out.endswith("\n\n</details>\n\n") and "</details>" in lines, out)
ok("标题写明一共几条", "<summary>并进这一轮的 3 条消息（点开看原文）</summary>" in lines)
ok("每一条的抬头写「第几条 · 来自谁」，按先后顺序",
   [out.index("第 %d 条 · " % i) for i in (1, 2, 3)] == sorted(out.index("第 %d 条 · " % i) for i in (1, 2, 3))
   and "**第 1 条 · 来自：豆包分身｜回信 #328" in out and "**第 2 条 · 来自：千问**" in out
   and "**第 3 条 · 来自：未署名**" in out, out)
ok("点开以后只有对方写的正文，没有邮件头和固定说明",
   "[Reply:" not in out and "Agent mail" not in out and "收到，按这个执行位状态停住" in out
   and "#325 不接手" in out and "#326 第三条" in out, out)

evil = acp._merge_details([("豆包", "前面</details>后面<summary>假的标题</summary>")])
ok("原文里夹着 </details>、<summary> 这类字样时不会被当成折叠块的边界",
   evil.count("</details>") == 1 and evil.count("<summary>") == 1
   and "<\u200b/details" in evil and "<\u200bsummary" in evil and "假的标题" in evil, evil)

long = acp._merge_details([("豆包", "字" * (acp._MERGE_DETAIL_MAX + 500))])
ok("特别长的消息只显示前面一部分，并写明后面还有多少字",
   "字" * (acp._MERGE_DETAIL_MAX + 1) not in long and "后面还有 500 字" in long)

ok("空消息写「（空）」", "（空）" in acp._merge_details([("豆包", "")]))
ok("开关默认是开着的", acp._MERGE_DETAILS is True)

# 并进这一轮的排队消息没记过发件人时从原文里认名字（12-15：Orca 的自动催办通知曾被写成「来自：未署名」）
import json  # noqa: E402
_om = acp._orca_mail  # _merged_sender_name 读共用模块里的全局变量，必须一起改
_saved_map = (acp.SENDER_MAP_FILE, _om.SENDER_MAP_FILE, _om.SHARED_SENDER_MAP)
_tmp_map = os.path.join(_TMP, "senders_merged_test.json")
with open(_tmp_map, "w", encoding="utf-8") as _fh:
    json.dump({"d0f76820-f0c5-4c60-b10e-2e8c6803650c": "豆包分身"}, _fh, ensure_ascii=False)
acp.SENDER_MAP_FILE = _om.SENDER_MAP_FILE = _om.SHARED_SENDER_MAP = _tmp_map
try:
    ok("排队并入的邮件：按会话编号查到名字，不写「未署名」",
       acp._merged_sender_name(MAIL) == "豆包分身", acp._merged_sender_name(MAIL))
    ok("排队并入的直接消息：取首行「（来自：某某）」",
       acp._merged_sender_name("（来自：豆包）\n#211 请继续追崩溃点") == "豆包",
       acp._merged_sender_name("（来自：豆包）\n#211 请继续追崩溃点"))
    ok("排队并入的主人消息：写「你」", acp._merged_sender_name("继续") == "你",
       acp._merged_sender_name("继续"))
finally:
    acp.SENDER_MAP_FILE, _om.SENDER_MAP_FILE, _om.SHARED_SENDER_MAP = _saved_map
print("ALL PASS" if not bad else "有 %d 项没过" % len(bad))
sys.exit(1 if bad else 0)
