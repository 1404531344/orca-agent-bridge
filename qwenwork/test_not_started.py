# -*- coding: utf-8 -*-
"""test_not_started.py — 千问桥「等了很久没见到这条消息」那一段的模拟测试（不连应用）。

三种情况：
  1. 状态行变了样、消息晚一点才显示出来 → 不放弃，正常拿到回答
  2. 状态行一直没变（只有秒数在走）→ 照旧按「没发出去」结束
  3. 状态行变了样、但到上限也没显示出来 → 到上限才结束
用法：python test_not_started.py [qw_acp.py 路径]
"""
import importlib.util
import os
import sys
import threading
import time

BRIDGE = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "qw_acp.py")
os.environ["QW_NOT_STARTED_TIMEOUT"] = "4"
os.environ["QW_NOT_STARTED_BUSY_TIMEOUT"] = "12"

spec = importlib.util.spec_from_file_location("qw_acp_under_test", BRIDGE)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class FakeCdp:
    def __init__(self, statuses, show_at):
        self.t0 = time.time()
        self.statuses = statuses          # [(从第几秒起, 状态行)]
        self.show_at = show_at            # 第几秒起这条消息才显示出来；None = 永远不显示
        self.last_error = ""

    def _status(self):
        d = time.time() - self.t0
        st = self.statuses[0][1]
        for since, s in self.statuses:
            if d >= since:
                st = s
        return st

    def busy(self):
        return False

    def buttons(self):
        return []

    def progress_text(self):
        return ""

    def turn_status(self):
        return self._status()

    def current_chat(self):
        return mod.qwask.target_chat()

    def send(self, text):
        return True

    def _locate(self, question):
        if self.show_at is None or time.time() - self.t0 < self.show_at:
            return None
        return {"found": True, "answer": "丙", "done": True, "status": self._status()}

    def answer_images(self):
        return []


class FakeSelf:
    def __init__(self):
        self.replies = []
        self.out = []

    def reply(self, rid, obj):
        self.replies.append(obj)

    def _emit_media(self, cdp, emit, sess):
        pass

    def _reply_cancelled(self, rid, emit, sess, first):
        self.replies.append({"stopReason": "cancelled"})


def run(name, statuses, show_at, want_stop, want_text, want_note, max_wait):
    fake = FakeCdp(statuses, show_at)
    mod.CDP = lambda: fake
    mod.qwask.target_chat = lambda: "chat-1"
    fs = FakeSelf()
    t = time.time()
    mod.LocalAcp._ask_once(fs, "【测试】只回复一个字：丙", False, fs.out.append,
                           threading.Event(), 1, {"_key": ""}, {})   # _key 留空：不往 bot_inited.json 里记东西
    took = time.time() - t
    stop = (fs.replies or [{}])[-1].get("stopReason")
    text = "".join(fs.out)
    ok = (stop == want_stop) and (want_text in text) and (want_note in text)
    print("  %s  %s  用时 %.1fs  stop=%s  回话=%r" % ("PASS" if ok else "FAIL", name, took, stop, text[:60]))
    return ok


def main():
    done = "任务已完成 1 分 39 秒"
    print("状态行去掉数字：%r / %r" % (mod._status_phase(done), mod._status_phase("任务已完成 3 分 02 秒")))
    fails = 0
    fails += not run("状态行变了、消息 8 秒后才显示 → 不放弃",
                     [(0, done), (2, "思考已完成"), (6, "任务已完成 8 秒")], 8, "end_turn", "丙", "", 60)
    fails += not run("状态行没变（秒数在走）→ 按没发出去结束",
                     [(0, done), (1, "任务已完成 1 分 40 秒"), (3, "任务已完成 1 分 42 秒")], None,
                     "end_turn", "", "请重发", 60)
    fails += not run("状态行变了、但一直没显示 → 到上限才结束",
                     [(0, done), (2, "思考已完成")], None, "end_turn", "", "请重发", 60)
    print("FAILED %d" % fails if fails else "ALL PASS")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
