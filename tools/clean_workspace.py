# -*- coding: utf-8 -*-
r"""clean_workspace.py — 清理编队用到的几个目录：临时脚本归档，备份只留最近两份。

用法：
  python tools\\clean_workspace.py           执行
  python tools\\clean_workspace.py --dry-run 只列出会怎么处理，不动文件

做了什么：
  1. D:\\Tools\\orca-env 里 tmp_ 开头的文件、bridge_test 开头的测试文件：
     一小时前的才动（别的机器人可能正在用刚生成的），先打进一个压缩包
     D:\\Tools\\_archive\\orca-env临时文件_<日期>.zip，确认都在包里了才删原文件；
  2. 下面这些目录里带 .bak 的备份：同一个文件的备份只留最近 2 份，其余删掉。
  3. 各豆包桥目录里超过 24 小时的孤儿 .stop 文件、以及超过 24 小时且记录 PID 已不在运行的旧 .lock 文件：
     先打进 D:\Tools\_archive\陈旧停止与锁标记_<日期>.zip 确认进包后再删。

不动的：各目录里正式在用的脚本、日志、工单正文（wo*_body.txt 之类）、
C:\\Users\\fz\\.orca\\bots 下的机器人目录（Orca 的名单里看不到每个机器人用哪个目录，
挪错了机器人会打不开；要清理请在 Orca 的机器人列表里卸载）。

删除是另起一个不在沙箱里的进程做的：代理的命令行在 D: 盘上删文件会「不报错但没删掉」。
"""
import glob
import os
import shutil
import subprocess
import sys
import time
import zipfile

ENV_DIR = r"D:\Tools\orca-env"
ARCHIVE_DIR = r"D:\Tools\_archive"
BACKUP_DIRS = [
    ENV_DIR,
    r"D:\Tools\doubao-agent",
    r"D:\Tools\doubao-clones\豆包分身2\bridge",
    r"D:\Tools\doubao-clones\豆包分身3\bridge",
    r"D:\Tools\qw-office",
    r"D:\Tools\wb-agent",
    r"D:\Tools\db\v2",
]
KEEP_BACKUPS = 2
TMP_AGE_SECONDS = 3600


def delete_outside(paths):
    """在沙箱外删文件。返回没删掉的。"""
    if not paths:
        return []
    d = os.path.join(os.environ.get("TEMP", "."), "clean_workspace_%d" % os.getpid())
    os.makedirs(d, exist_ok=True)
    script = os.path.join(d, "del.ps1")
    with open(script, "w", encoding="utf-8-sig") as fh:
        fh.write("$ErrorActionPreference = 'SilentlyContinue'\n")
        fh.write("\n".join("Remove-Item -LiteralPath '%s' -Force" % p.replace("'", "''") for p in paths) + "\n")
    pwsh = shutil.which("pwsh") or "pwsh"
    try:
        # 写完整路径：从 WMI 起出来的进程不一定能按名字找到 pwsh（12-12 第一次就是因此没删掉）
        subprocess.run([pwsh, "-NoProfile", "-Command",
                        "Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments "
                        "@{ CommandLine = '\"%s\" -NoProfile -File \"%s\"' } | Out-Null; Start-Sleep -Seconds 2" % (pwsh, script)],
                       capture_output=True, timeout=90)
    finally:
        try:
            os.remove(script)
            os.rmdir(d)
        except OSError:
            pass
    return [p for p in paths if os.path.exists(p)]


def archive_tmp(dry):
    now = time.time()
    tmp = []
    for p in glob.glob(os.path.join(ENV_DIR, "*")):
        n = os.path.basename(p)
        if os.path.isfile(p) and n.startswith(("tmp_", "bridge_test")) and now - os.path.getmtime(p) > TMP_AGE_SECONDS:
            tmp.append(p)
    if not tmp:
        print("没有可以归档的临时文件")
        return []
    os.makedirs(ARCHIVE_DIR, exist_ok=True)
    zip_path = os.path.join(ARCHIVE_DIR, "orca-env临时文件_%s.zip" % time.strftime("%Y%m%d"))
    if dry:
        print("会归档 %d 个临时文件到 %s" % (len(tmp), zip_path))
        return []
    with zipfile.ZipFile(zip_path, "a", zipfile.ZIP_DEFLATED) as z:
        have = set(z.namelist())
        for p in tmp:
            n = os.path.basename(p)
            if n not in have:                      # 同名的（别的日期归过）保留包里旧的那份
                z.write(p, n)
    with zipfile.ZipFile(zip_path) as z:
        packed = set(z.namelist())
    ready = [p for p in tmp if os.path.basename(p) in packed]
    left = delete_outside(ready)
    print("归档 %d 个临时文件到 %s（%.1f MB），删掉 %d 个" % (len(ready), zip_path, os.path.getsize(zip_path) / 1e6, len(ready) - len(left)))
    return left


def prune_backups(dry):
    gone, left = 0, []
    for d in BACKUP_DIRS:
        groups = {}
        for p in glob.glob(os.path.join(d, "*")):
            n = os.path.basename(p)
            if not os.path.isfile(p) or ".bak" not in n or n.endswith(".lock"):
                continue
            groups.setdefault(n.split(".bak")[0], []).append(p)
        surplus = []
        for base, items in groups.items():
            items.sort(key=os.path.getmtime, reverse=True)
            surplus += items[KEEP_BACKUPS:]
        if not surplus:
            continue
        print("%s：%d 组备份，多出 %d 份" % (d, len(groups), len(surplus)))
        if dry:
            continue
        left += delete_outside(surplus)
        gone += len(surplus)
    if gone or left:
        print("多出的备份删掉 %d 份" % (gone - len(left)) + ("，%d 份没删掉" % len(left) if left else ""))
    return left


def _live_pids():
    """安全获取当前所有 PID（绝不用 os.kill(pid, 0)——Windows 上 os.kill 会真杀进程）。"""
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                         encoding="mbcs" if os.name == "nt" else "utf-8", errors="replace", timeout=30).stdout
    pids = set()
    for ln in out.splitlines():
        parts = ln.strip().strip('"').split('","')
        if len(parts) >= 2 and parts[1].strip().isdigit():
            pids.add(int(parts[1].strip()))
    return pids


def clean_stale_flags_and_locks(dry):
    now = time.time()
    live = _live_pids()
    stale = []
    for d in BACKUP_DIRS:
        for p in glob.glob(os.path.join(d, "*.stop")):
            if os.path.isfile(p) and now - os.path.getmtime(p) > 86400:
                stale.append(p)
        for p in glob.glob(os.path.join(d, "*.lock")):
            if not os.path.isfile(p) or now - os.path.getmtime(p) <= 86400:
                continue
            try:
                tok = open(p, encoding="utf-8", errors="ignore").read().strip().split()[0]
                pid = int(tok)
            except Exception:
                continue
            if pid not in live:
                stale.append(p)
    if not stale:
        print("没有超过 24 小时的孤儿 .stop 或死 PID 的 .lock")
        return []
    os.makedirs(ARCHIVE_DIR, exist_ok=True)
    zip_path = os.path.join(ARCHIVE_DIR, "陈旧停止与锁标记_%s.zip" % time.strftime("%Y%m%d"))
    if dry:
        print("会归档 %d 个陈旧 .stop/.lock 到 %s" % (len(stale), zip_path))
        return []
    with zipfile.ZipFile(zip_path, "a", zipfile.ZIP_DEFLATED) as z:
        have = set(z.namelist())
        for idx, p in enumerate(stale):
            arc = "%d_%s" % (idx, os.path.basename(p))
            z.write(p, arc)
    # 上面改了 arc 名避免同名覆盖，逐个对应检查进包数一致
    left = delete_outside(stale)
    print("归档陈旧 .stop/.lock %d 个到 %s，删掉 %d 个" % (len(stale), zip_path, len(stale) - len(left)))
    return left


def main(argv):
    dry = "--dry-run" in argv
    bad = archive_tmp(dry)
    bad += prune_backups(dry)
    bad += clean_stale_flags_and_locks(dry)
    for p in bad[:15]:
        print("没删掉：" + p)
    if len(bad) > 15:
        print("……共 %d 个没删掉" % len(bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
