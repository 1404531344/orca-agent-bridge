# -*- coding: utf-8 -*-
"""test_path_fix.py — 豆包桥：回答里的文件路径整理成 Orca 认得的写法（不连豆包、不连 Orca）。"""
import importlib.util
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), "doubao_acp.py")
spec = importlib.util.spec_from_file_location("doubao_acp_t", SRC)
mod = importlib.util.module_from_spec(spec)
sys.modules["doubao_acp_t"] = mod
spec.loader.exec_module(mod)

tmp = tempfile.mkdtemp(prefix="pathfix-")
exists = os.path.join(tmp, "check_claims.py")
dot_dir = os.path.join(tmp, "cave2")
os.makedirs(os.path.join(dot_dir, ".tmp", "shot"))
dot_png = os.path.join(dot_dir, ".tmp", "shot", "h271_r1.png")
for p in (exists, dot_png):
    with open(p, "w", encoding="utf-8") as fh:
        fh.write("x")
missing = os.path.join(tmp, "不存在文件xyz.py")
fails = 0


def ok(name, got, want):
    global fails
    good = got == want
    fails += 0 if good else 1
    print("  %s  %s" % ("PASS" if good else "FAIL", name))
    if not good:
        print("        得到 %r\n        应为 %r" % (got, want))


fix = mod._fix_paths
ok("没有路径的文字原样不动", fix("今天做完了，没有别的。"), "今天做完了，没有别的。")
ok("存在的路径，前后有空格：不变", fix("T1 空格 %s 结束" % exists), "T1 空格 %s 结束" % exists)
ok("存在的路径，紧挨着别的字：前后补空格",
   fix("T2 紧挨：%s）" % exists), "T2 紧挨： %s ）" % exists)
ok("不存在的路径：不改",
   fix("T5 不存在 %s 结束" % missing), "T5 不存在 %s 结束" % missing)
ok("点开头的文件夹丢了反斜杠：补回去，并把那个反斜杠写成两个",
   fix("T3 %s" % dot_png.replace("cave2\\.tmp", "cave2.tmp")),
   "T3 %s" % dot_png.replace("cave2\\.tmp", "cave2\\\\.tmp"))
ok("本来就有点开头的文件夹：只把那个反斜杠写成两个",
   fix("已存到：%s" % dot_png), "已存到： %s" % dot_png.replace("cave2\\.tmp", "cave2\\\\.tmp"))
ok("不存在的路径，补了也不存在：不改",
   fix("补了也没有 %s" % os.path.join(tmp, "abc.tmp\\x\\y.png").replace("abc\\.tmp", "abc.tmp")),
   "补了也没有 %s" % os.path.join(tmp, "abc.tmp\\x\\y.png").replace("abc\\.tmp", "abc.tmp"))
ok("一段里有两条路径", fix("甲 %s 乙 %s 丙" % (exists, missing)),
   "甲 %s 乙 %s 丙" % (exists, missing))
os.environ["DOUBAO_PATH_FIX"] = "0"
ok("设了 DOUBAO_PATH_FIX=0：不改", fix("T2 紧挨：%s）" % exists), "T2 紧挨：%s）" % exists)
del os.environ["DOUBAO_PATH_FIX"]

hold = mod._hold_from
ok("最后一个词不是路径：全发", hold("做完了。\n下一"), len("做完了。\n下一"))
ok("最后一个词是路径：先不发", hold("看 %s" % exists), len("看 "))
ok("路径后面出现了空格：后面的词不是路径就全发", hold("看 %s 结" % exists), len("看 %s 结" % exists))
ok("只写到盘符：先不发", hold("路径 D:"), len("路径 "))
ok("网址没写完：先不发", hold("见 https://a.b/c"), len("见 "))

print("ALL PASS" if not fails else "有 %d 项没过" % fails)
sys.exit(1 if fails else 0)
