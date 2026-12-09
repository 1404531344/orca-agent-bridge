# -*- coding: utf-8 -*-
"""check_js_syntax.py — 只读：把一批 JS 文件逐个交给 node 做语法检查。

界面那一类文件是按「模块」写的（开头有 import），直接 node --check 会按普通脚本报错，
所以先按普通脚本查，报的是 import/export 类错误时，再复制成 .mjs 按模块查一次。

用法：python check_js_syntax.py <文件> [<文件> ...]     有语法错误时退出码为 1
"""
import os
import shutil
import subprocess
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8")


def check(path):
    r = subprocess.run(["node", "--check", path], capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    if r.returncode == 0:
        return ""
    err = r.stderr or ""
    if "Cannot use import statement" in err or "Cannot use export statement" in err or "\"export\"" in err \
            or "Unexpected token 'export'" in err:
        tmp = os.path.join(tempfile.gettempdir(), "syntax_check_" + str(abs(hash(path))) + ".mjs")
        shutil.copy2(path, tmp)
        try:
            r2 = subprocess.run(["node", "--check", tmp], capture_output=True, text=True, encoding="utf-8",
                                errors="replace")
        finally:
            os.remove(tmp)
        return "" if r2.returncode == 0 else (r2.stderr[-600:])
    return err[-600:]


bad = 0
for p in sys.argv[1:]:
    e = check(p)
    if e:
        bad += 1
        print("语法错误", p)
        print("   ", e.replace("\n", " ")[:600])
print("语法检查 %d 个文件，错误 %d 个" % (len(sys.argv) - 1, bad))
sys.exit(1 if bad else 0)
