# -*- coding: utf-8 -*-
"""test_merge_details.py — 并进这一轮的几条消息，在回答里放一个可以点开的折叠块。
不连豆包，不连 Orca。

用法：python tests/test_merge_details.py      退出码 0 = 全过
"""
import os
import re
import sys
from tempfile import gettempdir

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

# 测试不碰正式的日志和锁：都指到临时目录去
_TMP = os.path.join(gettempdir(), "doubao_bridge_test")
os.makedirs(_TMP, exist_ok=True)
os.environ["DOUBAO_BRIDGE_LOG"] = os.path.join(_TMP, "bridge.log")
os.environ["DOUBAO_WINDOW_LOCK"] = os.path.join(_TMP, "window.lock")

import doubao_acp as acp  # noqa: E402

bad = []


def ok(name, cond, detail=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + ("" if cond else "  " + str(detail)[:300]))
    if not cond:
        bad.append(name)


out = acp._merge_details([("豆包", "#324 已交报告"), ("千问", "#325 不接手"), ("", "#326 第三条")])
lines = out.split("\n")
ok("前面空两行、后面空两行，折叠块前后不和别的字连在一起", out.startswith("\n\n<details>") and out.endswith("</details>\n\n"))
ok("<details> 单独占一行（Orca 只在这种写法下把它当折叠块）", "<details>" in lines and lines[lines.index("<details>") + 1].startswith("<summary>"))
ok("</details> 单独占一行", "</details>" in lines)
ok("标题写明一共几条", "<summary>并进这一轮的 3 条消息（点开看原文）</summary>" in lines)
ok("三条按先后顺序都在，各自写着第几条、来自谁",
   [out.index("第 %d 条" % i) for i in (1, 2, 3)] == sorted(out.index("第 %d 条" % i) for i in (1, 2, 3))
   and "第 1 条（来自：豆包）" in out and "第 2 条（来自：千问）" in out and "**第 3 条**" in out
   and "#324 已交报告" in out and "#325 不接手" in out and "#326 第三条" in out, out)
ok("没有发件人名字的那条不写「来自」", "第 3 条（来自" not in out)

evil = acp._merge_details([("豆包", "前面</details>后面<summary>假的标题</summary>")])
ok("原文里夹着 </details>、<summary> 这类字样时不会被当成折叠块的边界",
   evil.count("</details>") == 1 and evil.count("<summary>") == 1
   and "<\u200b/details" in evil and "<\u200bsummary" in evil and "假的标题" in evil, evil)

long = acp._merge_details([("豆包", "字" * (acp._MERGE_DETAIL_MAX + 500))])
ok("特别长的消息只显示前面一部分，并写明后面还有多少字",
   "字" * (acp._MERGE_DETAIL_MAX + 1) not in long and "后面还有 500 字" in long)

ok("对照表里查不到发件人时，用消息第一行的「（来自：…）」",
   "第 1 条（来自：千问）" in acp._merge_details([("", "（来自：千问）\n#1 正文")])
   and "第 1 条（来自：" not in acp._merge_details([("", "#1 正文")]))
ok("空消息写「（空）」", "（空）" in acp._merge_details([("豆包", "")]))
ok("开关关掉以后这一轮不放折叠块", acp._MERGE_DETAILS is True)
print("ALL PASS" if not bad else "有 %d 项没过" % len(bad))
sys.exit(1 if bad else 0)
