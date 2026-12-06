# -*- coding: utf-8 -*-
"""add_qwenwork.py — 把「千问办公」登记进当前已装好豆包的 Orca，并重启 Orca。

步骤：前置检查 -> 备份 -> 关 Orca -> inject_qwenwork.py -> 语法校验 -> 重打包
      -> 修整解包头 -> 校验 asar -> 重启 Orca -> 观察进程与启动错误。
任何一步不过：还原备份、重启 Orca、退出 1。

    python add_qwenwork.py
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

PWSH = os.environ.get("PWSH") or "pwsh"
ORCA = r"D:\Tools\orca"
RES = os.path.expandvars(r"%LOCALAPPDATA%\Programs\orca\resources")
ASAR = os.path.join(RES, "app.asar")
UNP_OUT = os.path.join(RES, "app.asar.unpacked", "out")
FATAL = os.path.expandvars(r"%APPDATA%\orca\bootstrap-fatal.log")
NODE = os.environ["NODE_EXE"]
PACKED = os.path.join(ORCA, "asar_packed")
BACK = os.path.join(ORCA, "qwenwork-backup-" + time.strftime("%Y%m%d-%H%M%S"))


def say(tag, msg):
    print("[%s] %s" % (tag, msg))
    sys.stdout.flush()


def run(label, args, timeout=300):
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    say("运行", "%s  退出码=%s" % (label, r.returncode))
    for line in out.splitlines()[-6:]:
        print("      " + line[:180])
    return r.returncode, out


def read(p):
    with open(p, "r", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        return fh.read()


def syntax_ok(path):
    tmp = path + ".syntaxcheck.mjs"
    shutil.copy2(path, tmp)
    try:
        r = subprocess.run([NODE, "--check", tmp], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=120)
        return r.returncode == 0, (r.stderr or "").strip()[-200:]
    finally:
        os.remove(tmp)


def fatal_count():
    try:
        return sum(1 for _ in open(FATAL, encoding="utf-8", errors="replace"))
    except OSError:
        return 0


def orca_count():
    out = subprocess.run([PWSH, "-NoProfile", "-Command",
                          "(Get-Process Orca -ErrorAction SilentlyContinue | Measure-Object).Count"],
                         capture_output=True, text=True, timeout=60).stdout.strip()
    return int(out or 0)


def start_orca():
    run("重启 Orca", [PWSH, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                      os.path.join(ORCA, "restart-orca.ps1")], timeout=120)


def rollback(reason):
    say("回滚", reason)
    shutil.copy2(os.path.join(BACK, "app.asar"), ASAR)
    if os.path.isdir(UNP_OUT):
        shutil.rmtree(UNP_OUT)
    shutil.copytree(os.path.join(BACK, "unpacked_out"), UNP_OUT)
    start_orca()
    say("回滚", "已还原为登记前的 Orca 并重启；备份目录保留：" + BACK)
    sys.exit(1)


# ---------------------------------------------------------------- 0 前置
def one(pattern):
    hits = [p for p in glob.glob(pattern) if ".bak-" not in os.path.basename(p)]
    return hits[0] if len(hits) == 1 else None


MAIN = one(os.path.join(PACKED, "out", "main", "chunks", "main-startup-*.js"))
LAZY = one(os.path.join(PACKED, "out", "main", "chunks", "main-lazy-misc-*.js"))
EXPECTED_PACKED = {"out/preload/index.js"}
for p in (MAIN, LAZY):
    if p:
        EXPECTED_PACKED.add(os.path.relpath(p, PACKED).replace("\\", "/"))
if not MAIN or not LAZY:
    say("前置", "解包目录里主进程文件不是各 1 个，停止")
    sys.exit(2)
if "DoubaoAgentSpecOrca" not in read(MAIN):
    say("前置", "解包目录里没有豆包条目，说明它不是当前状态，停止")
    sys.exit(2)
if "QwenworkAgentSpecOrca" in read(MAIN):
    say("前置", "解包目录里已经有千问办公条目，不重复登记")
    sys.exit(0)
if os.path.getmtime(ASAR) > os.path.getmtime(MAIN) + 60:
    say("前置", "已安装的 Orca 比解包副本新（可能升级过），停止")
    sys.exit(2)
if not os.path.exists(os.path.join(os.environ["APPDATA"], "npm", "qwenwork.exe")):
    say("前置", "垫片缺失：%APPDATA%\\npm\\qwenwork.exe")
    sys.exit(2)
say("前置", "检查通过：豆包已在、千问办公未登记、垫片就位")

# ---------------------------------------------------------------- 1 备份
os.makedirs(BACK)
shutil.copy2(ASAR, os.path.join(BACK, "app.asar"))
shutil.copytree(UNP_OUT, os.path.join(BACK, "unpacked_out"))
say("备份", "app.asar 与解包目录已备份 -> %s" % BACK)

# ---------------------------------------------------------------- 2 关 Orca
subprocess.run([PWSH, "-NoProfile", "-Command",
                "Get-Process Orca -ErrorAction SilentlyContinue | ForEach-Object { $_.Kill() }; Start-Sleep 4"],
               capture_output=True, text=True, timeout=60)
time.sleep(2)
fatal0 = fatal_count()
say("关闭", "Orca 已关闭；启动错误记录现有 %d 条" % fatal0)

# ---------------------------------------------------------------- 3 登记
t0 = time.time()
rc, _ = run("登记千问办公", [sys.executable, os.path.join(ORCA, "inject_qwenwork.py"),
                             "--packed", PACKED, "--unpacked", UNP_OUT])
if rc != 0 or "QwenworkAgentSpecOrca={agent:`qwenwork`" not in read(MAIN):
    rollback("登记未完成（有位置没找到）")

# ---------------------------------------------------------------- 4 校验
bad = []
for rel in sorted(EXPECTED_PACKED):
    ok, err = syntax_ok(os.path.join(PACKED, rel.replace("/", os.sep)))
    say("校验", "打包文件 %-44s 语法%s" % (rel, "通过" if ok else "失败 " + err))
    if not ok:
        bad.append(rel)
n = 0
for root, _d, files in os.walk(UNP_OUT):
    for name in files:
        if ".bak" in name:
            continue
        p = os.path.join(root, name)
        if os.path.getmtime(p) < t0:
            continue
        n += 1
        if name.endswith(".js"):
            ok, err = syntax_ok(p)
            if not ok:
                bad.append(os.path.relpath(p, UNP_OUT))
                say("校验", "解包文件语法失败 %s %s" % (os.path.relpath(p, UNP_OUT), err))
say("校验", "解包目录本次改动 %d 个文件" % n)
if n < 15:
    bad.append("解包目录改动文件数异常少")
if bad:
    rollback("校验未通过：" + "; ".join(bad[:6]))

# ---------------------------------------------------------------- 5 重打包
rc, out = run("重打包", [sys.executable, os.path.join(ORCA, "repack_asar.py")])
touched = set()
if "patched bundles: [" in out:
    touched = {s.strip().strip("'\"") for s in out.split("patched bundles: [", 1)[1].split("]")[0].split(",")}
say("校验", "重打包实际替换的文件：%s" % sorted(touched))
if rc != 0 or touched != EXPECTED_PACKED:
    rollback("重打包替换的文件与预期不一致")
run("修整解包头", [sys.executable, os.path.join(ORCA, "fix_unpacked_header.py")])
rc, out = run("校验 asar", [sys.executable, os.path.join(ORCA, "verify_asar.py")])
if rc != 0 or "integrity hash ok: True" not in out or "main has doubao spec: True" not in out:
    rollback("asar 校验不通过")

# ---------------------------------------------------------------- 6 启动观察
start_orca()
time.sleep(8)
cnt, fatal1 = orca_count(), fatal_count()
say("观察", "Orca 进程数 %d；启动错误记录 %d -> %d" % (cnt, fatal0, fatal1))
if cnt == 0 or fatal1 > fatal0:
    rollback("Orca 启动后没有进程或出现新的启动错误")
say("完成", "千问办公已登记进 Orca。登记前的备份保留在 %s（确认没问题后可删）" % BACK)
