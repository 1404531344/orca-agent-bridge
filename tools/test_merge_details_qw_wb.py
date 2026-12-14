# -*- coding: utf-8 -*-
"""test_merge_details_qw_wb.py — 千问桥、WorkBuddy 桥：并进这一轮的几条消息，回答里放一个可点开的折叠块。
不连应用、不连 Orca。

用法：python tools/test_merge_details_qw_wb.py      退出码 0 = 全过
"""
import os
import subprocess
import sys

SELF_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SELF_DIR)
BRIDGES = [os.path.join(ROOT, "qwenwork", "qw_acp.py"), os.path.join(ROOT, "workbuddy", "wb_acp.py")]

RUNNER = r'''
import importlib.util, os, sys
from tempfile import mkdtemp
path = sys.argv[1]
tmp = mkdtemp(prefix="bridge_merge_details_")
os.environ["QW_BRIDGE_LOG"] = os.path.join(tmp, "bridge.log")
os.environ["WB_BRIDGE_LOG"] = os.path.join(tmp, "bridge.log")
os.chdir(tmp)
spec = importlib.util.spec_from_file_location("acp_under_test", path)
m = importlib.util.module_from_spec(spec)
sys.modules["acp_under_test"] = m
spec.loader.exec_module(m)
bad = []


def ok(name, cond, detail=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + ("" if cond else "  " + str(detail)[:300]), flush=True)
    if not cond:
        bad.append(name)


out = m._merge_details([("", "（来自：豆包）\n#324 已交报告"), ("", "#325 不接手")])
lines = out.split("\n")
ok("<details> 单独占一行、紧跟 <summary>、</details> 单独占一行，前后各空两行",
   out.startswith("\n\n<details>\n<summary>") and out.endswith("\n\n</details>\n\n") and "</details>" in lines, out)
ok("标题写明一共几条", "<summary>并进这一轮的 2 条消息（点开看原文）</summary>" in lines)
ok("两条按先后顺序都在；名字为空时用消息第一行的「（来自：…）」",
   "**第 1 条（来自：豆包）**" in out and "**第 2 条**" in out and "#324 已交报告" in out and "#325 不接手" in out, out)
evil = m._merge_details([("豆包", "前面</details>后面<summary>假的标题</summary>")])
ok("原文里夹着 </details>、<summary> 时不会被当成折叠块的边界",
   evil.count("</details>") == 1 and evil.count("<summary>") == 1 and "假的标题" in evil, evil)
ok("特别长的消息只显示前面一部分", "后面还有 500 字" in m._merge_details([("豆包", "字" * (m._MERGE_DETAIL_MAX + 500))]))
ok("开关默认是开的", m._MERGE_DETAILS is True)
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
