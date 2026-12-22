# -*- coding: utf-8 -*-
"""test_state_hygiene.py — 状态落盘 / 选页 / 锁的离线回归（不连豆包、不连 Orca）。

2026-12-22 稳定性加固的守护测试：
  - 共享 JSON 用「锁 + 临时文件 + os.replace」写：并发不丢键、不留半截文件；
  - dbmodel 选页：已登记专用窗口 > 真实会话页 > 空白页，只选已有页面；
  - dbask.with_lock：死进程的锁自动清掉；陈旧锁删不掉时不再原地空转，试满 10 次返回 3。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # .../doubao
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import dbask          # noqa: E402
import dbmodel        # noqa: E402
import doubao_acp as acp  # noqa: E402

FAILS = []


def ok(name, cond, detail=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + ("" if cond else "  " + str(detail)[:200]))
    if not cond:
        FAILS.append(name)


def main():
    tmp = tempfile.mkdtemp(prefix="doubao-state-")
    try:
        # 1) dbmodel 选页
        pages = [
            {"id": "blank", "url": "doubao://doubao-chat"},
            {"id": "conv", "url": "doubao://doubao-chat/chat/123456789"},
            {"id": "reg", "url": "doubao://doubao-chat/chat/987654321"},
        ]

        class FakeDb:
            @staticmethod
            def _registered_browser_target(tid):
                return tid == "reg"

        ok("选页：优先已登记专用窗口", dbmodel._pick_existing_page(pages, FakeDb).get("id") == "reg")
        ok("选页：没登记时优先真实会话页",
           dbmodel._pick_existing_page(pages[:2]).get("id") == "conv")
        ok("选页：只有空白页也能返回（不新开窗）",
           dbmodel._pick_existing_page([pages[0]]).get("id") == "blank")

        # 2) dbask._write_json_atomic：整文件替换 + 不留 .tmp
        p = os.path.join(tmp, "state.json")
        dbask._write_json_atomic(p, {"a": 1, "cn": "中文"}, indent=1)
        with open(p, encoding="utf-8") as f:
            ok("dbask 原子写：内容可读", json.load(f) == {"a": 1, "cn": "中文"})
        leaks = [n for n in os.listdir(tmp) if ".tmp-" in n]
        ok("dbask 原子写：不留临时文件", not leaks, leaks)

        # 3) doubao_acp：并发 _save_chat_map 不丢键（锁 + 原子写 + 锁内重读）
        old_map = acp.SESSION_MAP
        acp.SESSION_MAP = os.path.join(tmp, "chat_sessions.json")
        try:
            errs = []

            def worker(i):
                try:
                    acp._save_chat_map("sid%d" % i, "chat%d" % i)
                except Exception as e:
                    errs.append(e)

            ts = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
            [t.start() for t in ts]
            [t.join(15) for t in ts]
            with open(acp.SESSION_MAP, encoding="utf-8") as f:
                m = json.load(f)
            ok("并发写会话映射：8 个键都在", len(m) == 8 and not errs, "%d keys, errs=%r" % (len(m), errs))
        finally:
            acp.SESSION_MAP = old_map

        # 4) doubao_acp：并发 _bump_bot_chat 不丢键
        old_bot = acp.BOT_CHATS
        acp.BOT_CHATS = os.path.join(tmp, "bot_chats.json")
        try:
            errs = []

            def bump(i):
                try:
                    acp._bump_bot_chat("k%d" % i, "chat%d" % i)
                except Exception as e:
                    errs.append(e)

            ts = [threading.Thread(target=bump, args=(i,)) for i in range(6)]
            [t.start() for t in ts]
            [t.join(15) for t in ts]
            with open(acp.BOT_CHATS, encoding="utf-8") as f:
                bm = json.load(f)
            ok("并发写 bot 会话表：6 个键都在", len(bm) == 6 and not errs, "%d keys, errs=%r" % (len(bm), errs))
            acp._forget_bot_chat("k0")
            with open(acp.BOT_CHATS, encoding="utf-8") as f:
                bm2 = json.load(f)
            ok("_forget_bot_chat 只删指的那个键", "k0" not in bm2 and len(bm2) == 5, list(bm2))
        finally:
            acp.BOT_CHATS = old_bot

        # 5) dbask.with_lock：死 pid 锁自动清掉
        old_dir = dbask.DIR
        dbask.DIR = tmp
        try:
            pr = subprocess.Popen([sys.executable, "-c", "pass"])
            pr.wait()
            lockp = os.path.join(tmp, "dbask.lock")
            with open(lockp, "w") as f:
                f.write(str(pr.pid))
            called = []

            @dbask.with_lock
            def job(_args):
                called.append(1)
                return 0

            rc = job(object())
            ok("with_lock：死进程的锁被清掉并正常执行", rc == 0 and called == [1], (rc, called))

            # 陈旧锁 + 删不掉：不能原地空转，试满 10 次按等待超时返回 3
            with open(lockp, "w") as f:
                f.write("12345")
            os.utime(lockp, (1, 1))
            old_alive, old_drop, old_sleep = dbask._pid_alive, dbask._drop_file, dbask.time.sleep
            dbask._pid_alive = lambda pid: True
            dbask._drop_file = lambda path: False
            dbask.time.sleep = lambda s: None
            calls = []
            try:
                rc2 = job(object())
            finally:
                dbask._pid_alive, dbask._drop_file, dbask.time.sleep = old_alive, old_drop, old_sleep
            ok("with_lock：陈旧锁删不掉时有限退出（返回 3）", rc2 == 3 and calls == [], (rc2, calls))
        finally:
            dbask.DIR = old_dir

        # 6) dbmodel 模型浮层：页面内 PointerEvent 快开，打不开退回真实鼠标
        old_sleep = dbmodel.time.sleep
        dbmodel.time.sleep = lambda s: None
        try:
            class FastPicker(dbmodel.Picker):
                def __init__(self):
                    self.ws = None
                    self._hook = None
                    self._own = False
                    self.title = ""
                    self.clicks = 0
                    self.n_menu = 0

                def ev(self, expr):
                    return "ok"

                def menu(self):
                    self.n_menu += 1
                    return {"open": self.n_menu > 1, "items": []}

                def click(self, x, y):
                    self.clicks += 1

                def button_rect(self):
                    return {"x": 1, "y": 1}

            fp = FastPicker()
            m = fp.open()
            ok("模型浮层：PointerEvent 快开命中，不走真实鼠标",
               m.get("open") is True and fp.clicks == 0, (m.get("open"), fp.clicks))

            class FallbackPicker(FastPicker):
                def ev(self, expr):
                    return "no-btn"

                def menu(self):
                    return {"open": False, "items": []}

            fb = FallbackPicker()
            m2 = fb.open()
            ok("模型浮层：快开失败退回真实鼠标 3 次",
               m2.get("open") is False and fb.clicks == 3, (m2.get("open"), fb.clicks))

            class CurPicker(FastPicker):
                def __init__(self):
                    FastPicker.__init__(self)
                    self.cur_n = 0

                def current(self):
                    self.cur_n += 1
                    return "旧模型 | 高" if self.cur_n < 3 else "目标模型 | 高"

            cp = CurPicker()
            got = cp._wait_model("目标模型", 1.0)
            ok("模型浮层：_wait_model 轮询到目标值",
               got == "目标模型 | 高" and cp.cur_n == 3, (got, cp.cur_n))
        finally:
            dbmodel.time.sleep = old_sleep
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("ALL PASS" if not FAILS else "有 %d 项没过" % len(FAILS))
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())