# -*- coding: utf-8 -*-
"""test_ask_tail.py — dbask 收尾时「像没像说完了 / 像不像写到一半」的判断（不连豆包、不连 Orca）。

用法：python tests/test_ask_tail.py      退出码 0 = 全过
"""
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import dbask  # noqa: E402

bad = []


def ok(name, cond, detail=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + ("" if cond else "  " + str(detail)[:200]))
    if not cond:
        bad.append(name)


# 12-15 实测：豆包答完的列表最后一条不带句号（「- 我这边：无后续动作，继续待命」），
# 被 looks_done 判成没写完 → dbask 自动补了一句「继续」，豆包在窗口里自己接着说下去了。
ANSWER = ("对方已经回复了「你好」，你要的这件事已完成。\n\n"
          "另外收到 Orca 的一条提示，说深索这轮没回答我的问题，需要我自己处理或转告你。\n\n"
          "这条提示与事实不符：你好 已经作为邮件回到我这里，内容就是「你好」。只向你转达：\n\n"
          "- 我发出的问题：msg_855b2b76151f\n"
          "- 对方回复：你好\n"
          "- 我这边：无后续动作，继续待命")
ok("列表最后一条不带句号：算说完了", dbask.looks_done(ANSWER) is True)
ok("列表最后一条不带句号：不算写到一半", dbask.looks_cut(ANSWER) is False)

# 旧保护不能被改坏
ok("短回答半句（句中有逗号、结尾没句号）：仍算没写完", dbask.looks_done("…A 方案里，电脑承担") is False)
ok("短回答半句：仍算写到一半", dbask.looks_cut("…A 方案里，电脑承担") is True)
ok("表格最后一行 |…|：算说完了", dbask.looks_done("| a | b |\n| - | - |") is True)
ok("表格最后一行 |…|：不算写到一半", dbask.looks_cut("| a | b |\n| - | - |") is False)
ok("结尾是「接下来：」：算没写完", dbask.looks_done("下面分三步做，接下来：") is False)
ok("结尾是逗号：算没写完", dbask.looks_done("先这样做完，") is False)
ok("代码块没闭合：算没写完", dbask.looks_done("看这个：\n```python\nprint(1)\n") is False)
ok("空文本：算没写完", dbask.looks_done("") is False)

print("ALL PASS" if not bad else "有 %d 项没过" % len(bad))
sys.exit(1 if bad else 0)
