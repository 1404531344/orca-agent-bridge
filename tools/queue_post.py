# -*- coding: utf-8 -*-
"""queue_post.py —— 把待派队列里「待领」的条目打印成群内 @ 派活的现成文案。

背景（2026-12-10 实锤）：同群 bot 之间用 orca orchestration send 会被拒
（You are already in that chat; nothing was sent），所以派活的标准动作是：
  大脑在群里 @目标 bot，并把工单正文写全；队列只做记录。

用法：
  python queue_post.py            # 打印待领项（默认）
  python queue_post.py --all      # 连「进行中 / 已派」一起打印
"""
from __future__ import annotations

import os
import io
import re
import sys

QUEUE = os.environ.get("QUEUE_FILE", r"D:\WorkBuddy\2026-12-04-03-20-16\reports\待派队列.md")
OPEN_STATES = ("待领",)


def rows():
    with io.open(QUEUE, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip().startswith("|"):
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) < 5 or cells[0] in ("#", "---") or set(cells[0]) <= {"-"}:
                continue
            yield cells


def main() -> int:
    show_all = "--all" in sys.argv
    wanted = OPEN_STATES if not show_all else OPEN_STATES + ("已派", "进行中")
    hits = [c for c in rows() if any(c[1].startswith(w) for w in wanted)]
    if not hits:
        print("队列里没有待领项——需要先补单，否则手会没活。")
        return 0
    for num, status, task, owner, note in hits:
        print("@" + owner)
        print("#%s %s" % (num, task))
        print("验收：%s" % (note or "按队列原判据"))
        print("红线：不删文件、不覆盖测试包、不改线上库、不动积分；没真机验过的写 ⚠ 待验。")
        print("")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
