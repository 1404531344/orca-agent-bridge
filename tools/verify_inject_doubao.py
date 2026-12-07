# -*- coding: utf-8 -*-
"""验证 inject_doubao.py：原版备份上重跑并与线上逐字节比对；再确认对线上文件重复执行是空操作。"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8")
PY = sys.executable
ORCA = r"D:\Tools\orca"
BACK = r"D:\Tools\orca\restore-backup-20261206-081138"
LIVE_UNP = os.path.expandvars(r"%LOCALAPPDATA%\Programs\orca\resources\app.asar.unpacked")
LIVE_PAK = os.path.join(ORCA, "asar_packed")
T = tempfile.mkdtemp(prefix="inject-verify-")
NODE_EXE = os.environ.get("NODE_EXE") or os.path.join(
    os.path.expanduser("~"), ".workbuddy", "binaries", "node", "versions",
    "22.23.4-6", "node.exe")
env = dict(os.environ, PYTHONIOENCODING="utf-8", NODE_EXE=NODE_EXE)


def run(*args):
    r = subprocess.run([PY] + list(args), capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    tail = [ln for ln in (r.stdout or "").splitlines() if "[ok]" not in ln and "[skip]" not in ln]
    print("$", os.path.basename(args[0]), "->", "rc=%d" % r.returncode, "|", " / ".join(x.strip() for x in tail[-3:]))
    return r.returncode


def digest(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


rc = 0
pak, unp = os.path.join(T, "packed"), os.path.join(T, "unpacked")
rc |= run(os.path.join(ORCA, "extract_asar.py"), "--asar", os.path.join(BACK, "app.asar"), "--out", pak)
shutil.copytree(os.path.join(BACK, "unpacked_out"), os.path.join(unp, "out"))
rc |= run(os.path.join(ORCA, "inject_doubao.py"), "--packed", pak, "--unpacked", os.path.join(unp, "out"))
rc |= run(os.path.join(ORCA, "patch_orca.py"), "--packed-dir", pak, "--unpacked-dir", unp)
for label, new_root, live_root in (("packed", os.path.join(pak, "out"), os.path.join(LIVE_PAK, "out")),
                                   ("unpacked", os.path.join(unp, "out"), os.path.join(LIVE_UNP, "out"))):
    diffs = []
    n = 0
    for d, _x, files in os.walk(new_root):
        for name in files:
            if ".bak-" in name:
                continue
            p = os.path.join(d, name)
            live = os.path.join(live_root, os.path.relpath(p, new_root))
            n += 1
            if not os.path.exists(live) or digest(p) != digest(live):
                diffs.append(os.path.relpath(p, new_root))
    print("[%s] 共 %d 个文件，与线上不同 %d 个 %s" % (label, n, len(diffs), diffs[:5]))
    rc |= 1 if diffs else 0

print("--- 幂等：对已经打过补丁的临时副本再跑一次 ---")
before = {os.path.relpath(os.path.join(d, f), T): digest(os.path.join(d, f))
          for root in (pak, unp) for d, _x, fs in os.walk(root) for f in fs if ".bak-" not in f}
rc |= run(os.path.join(ORCA, "inject_doubao.py"), "--packed", pak, "--unpacked", os.path.join(unp, "out"))
after = {os.path.relpath(os.path.join(d, f), T): digest(os.path.join(d, f))
         for root in (pak, unp) for d, _x, fs in os.walk(root) for f in fs if ".bak-" not in f}
print("重复执行后内容变化的文件：", [k for k in before if before.get(k) != after.get(k)])
shutil.rmtree(T, ignore_errors=True)
sys.exit(rc)
