# -*- coding: utf-8 -*-
r"""千问办公、WorkBuddy 两座桥的部署：把仓库的 qw_acp.py / wb_acp.py 和 bridge/ 包拷到各自的目录。

用法：python -X utf8 tools\deploy_other_two.py        （先备份 *.bak-deploy-时间，换行跟磁盘上现有文件一致；一致的不动）
豆包三处不归这里管，用 tools\deploy_doubao.py。
"""
import os, shutil, time, py_compile
ROOT = r"D:\Repos\orca-agent-bridge"
STAMP = time.strftime("%Y%m%d-%H%M%S")
JOBS = [("qwenwork/qw_acp.py", r"D:\Tools\qw-office\qw_acp.py"), ("workbuddy/wb_acp.py", r"D:\Tools\wb-agent\wb_acp.py")]

def put(src, dst, allow_new):
    text = open(os.path.join(ROOT, src), "rb").read().replace(b"\r\n", b"\n")
    have = open(dst, "rb").read() if os.path.exists(dst) else None
    if have is not None and b"\r\n" in have:
        text = text.replace(b"\n", b"\r\n")
    if have == text:
        print("一致    " + dst); return
    if have is None and not allow_new:
        print("没部署  " + dst + "：原文件不存在"); return
    if have is not None:
        bak = dst + ".bak-deploy-" + STAMP
        shutil.copy2(dst, bak)
        print("已更新  %s（备份 %s）" % (dst, os.path.basename(bak)))
    else:
        print("已更新  %s（新文件，无备份）" % dst)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "wb") as fh:
        fh.write(text)
    py_compile.compile(dst, doraise=True)

for rel, dst in JOBS:
    put(rel, dst, allow_new=False)
    for name in sorted(os.listdir(os.path.join(ROOT, "bridge"))):
        if name.endswith(".py"):
            put("bridge/" + name, os.path.join(os.path.dirname(dst), "bridge", name), allow_new=True)
print("完成")
