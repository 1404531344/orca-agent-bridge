# -*- coding: utf-8 -*-
"""test_notice_send.py — 三份桥里「给别的机器人发通知」这一步（_orca_send_now）。
不连 Orca：起进程那一步换成假的，只看它准备发什么、失败以后会不会重试、卡住以后会不会一直等。

用法：python tools/test_notice_send.py      退出码 0 = 全过
"""
import os
import subprocess
import sys

SELF_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SELF_DIR)
BRIDGES = [os.path.join(ROOT, "doubao", "doubao_acp.py"),
           os.path.join(ROOT, "qwenwork", "qw_acp.py"),
           os.path.join(ROOT, "workbuddy", "wb_acp.py")]

RUNNER = r'''
import importlib.util, os, subprocess, sys
from tempfile import mkdtemp
path = sys.argv[1]
tmp = mkdtemp(prefix="bridge_notice_")
for k in ("DOUBAO_BRIDGE_LOG", "QW_BRIDGE_LOG", "WB_BRIDGE_LOG", "DOUBAO_WINDOW_LOCK"):
    os.environ[k] = os.path.join(tmp, k.lower())
os.environ["ORCA_CLI_COMMAND"] = sys.executable          # 只要求这个文件存在，不会真的运行它
os.chdir(tmp)
spec = importlib.util.spec_from_file_location("acp_under_test", path)
m = importlib.util.module_from_spec(spec)
sys.modules["acp_under_test"] = m
spec.loader.exec_module(m)
om = getattr(m, "_orca_mail", m)   # 2026-12-23 去重后 _orca_send_now 住在共用模块里，补丁要打在它身上
om._NOTICE_RETRY_WAIT = (0, 0, 0)
bad = []


def ok(name, cond, detail=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + ("" if cond else "  " + str(detail)[:300]), flush=True)
    if not cond:
        bad.append(name)


calls = []


class FakePopen:
    """假的 orca 命令行：按顺序给出「卡住」「回 ok:false」「回 ok:true」。"""
    plan = []

    def __init__(self, argv, **kw):
        calls.append(list(argv))
        self.n = len(calls)
        self.returncode = 0
        self.killed = False
        self.what = FakePopen.plan[min(self.n - 1, len(FakePopen.plan) - 1)]

    def communicate(self, timeout=None):
        if self.what == "hang":
            raise subprocess.TimeoutExpired("orca", timeout)
        if self.what == "no":
            self.returncode = 1
            return b'{ "ok": false, "error": "journal SQL reader did not open within 10000 ms" }', b""
        return b'{ "ok": true, "result": { "status": "accepted" } }', b""

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        return 0


om.subprocess.Popen = FakePopen
om.time.sleep = lambda s: None
FakePopen.plan = ["hang", "no", "yes"]
calls.clear()
got = m._orca_send_now("aaaa-1", "（来自：测试）\n通知正文")
ok("前两次失败（卡住、对方报错），第三次发出去了 → 返回成功，一共试了 3 次",
   got is True and len(calls) == 3, (got, len(calls)))
ok("命令里带了 --now（不让通知在对方那里排队）和收件人",
   calls and calls[0][1:4] == ["agent", "send", "orca_session_id:aaaa-1"] and "--now" in calls[0]
   and calls[0][4] == "（来自：测试）\n通知正文", calls[:1])
FakePopen.plan = ["no"]
calls.clear()
got = m._orca_send_now("aaaa-1", "通知")
ok("每次都失败：试完为止，返回失败（不无限重试）", got is False and len(calls) == 3, (got, len(calls)))
FakePopen.plan = ["yes"]
calls.clear()
ok("第一次就成功 → 返回成功，只试 1 次", m._orca_send_now("aaaa-1", "通知") is True and len(calls) == 1)
print("ALL PASS" if not bad else "有 %d 项没过" % len(bad), flush=True)
sys.exit(1 if bad else 0)
'''

fails = 0
for b in BRIDGES:
    print(os.path.basename(os.path.dirname(b)))
    r = subprocess.run([sys.executable, "-c", RUNNER, b], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    lines = [ln for ln in (r.stdout or "").splitlines() if ln.strip().startswith(("PASS", "FAIL"))]
    for ln in lines:
        print(ln)
    if r.returncode != 0 or any("FAIL" in ln for ln in lines):
        fails += 1
        print((r.stderr or "")[-600:])
print("ALL PASS" if not fails else "有 %d 份桥没过" % fails)
sys.exit(1 if fails else 0)
