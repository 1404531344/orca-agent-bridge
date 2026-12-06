# -*- coding: utf-8 -*-
"""backups.py — Orca 备份的登记、自动清理和复原。给桌面工具「orca智能体增加」用。

每次「加入」「修复」之前，脚本都会把 Orca 当时的状态存成一个备份目录：

    D:\\Tools\\orca\\agent-backup-<时间>      加入某个智能体之前的状态
    D:\\Tools\\orca\\restore-backup-<时间>    恢复豆包之前的状态

这里管三件事：

  1. 登记   note()      在备份目录里记下「这是哪次操作之前的状态」和当时的登记表
  2. 清理   rotate()    每类目录只保留最近 KEEP 份，旧的后台删掉；Orca 目录下每次
                        操作留下的主程序包备份、每个程序文件旁边的 .bak-* 副本同理。
                        最早的那一份是原版，永远保留。
  3. 复原   restore()   把 Orca 还原成某个备份目录里的状态（主程序包、解包目录、
                        打包工作副本、登记表），然后重启 Orca。

命令行：
    python backups.py --list                列出可用来复原的备份
    python backups.py --rotate              清理旧备份
    python backups.py --restore <备份目录>   复原
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.expandvars(r"%LOCALAPPDATA%\Programs\orca\resources")
ASAR = os.path.join(RES, "app.asar")
UNP_OUT = os.path.join(RES, "app.asar.unpacked", "out")
PACKED = os.path.join(HERE, "asar_packed")
REGISTRY = os.path.join(HERE, "custom-agents.json")
FATAL = os.path.expandvars(r"%APPDATA%\orca\bootstrap-fatal.log")

KEEP = 2                      # 每类备份保留最近几份
DIR_KINDS = ("agent-backup-", "restore-backup-")
ASAR_BAK = "app.asar.bak-doubao-*"
# 文件旁边的副本：<原文件名>.bak-<标签>-<日期>_<时间>，标签如 doubao、agent-qwenwork、bridge
BAK_RE = re.compile(r"^(?P<base>.+?)\.bak-(?P<tag>[A-Za-z0-9_\-]+?)-(?P<stamp>\d{8}_\d{6})$")


def say(tag, msg):
    print("[%s] %s" % (tag, msg))
    sys.stdout.flush()


# ---------------------------------------------------------------- 登记

def note(back, kind, label, agent=""):
    """在备份目录里记下这是哪次操作之前的状态，并顺便存一份当时的登记表。"""
    info = {"kind": kind, "label": label, "agent": agent or "",
            "time": time.strftime("%Y-%m-%d %H:%M:%S")}
    try:
        with open(os.path.join(back, "info.json"), "w", encoding="utf-8") as fh:
            json.dump(info, fh, ensure_ascii=False, indent=1)
        if os.path.exists(REGISTRY):
            shutil.copy2(REGISTRY, os.path.join(back, "custom-agents.json"))
    except OSError as e:
        say("备份", "登记备份信息失败（不影响本次操作）：%r" % (e,))


def load_info(back):
    try:
        with open(os.path.join(back, "info.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return {}


def _stamp_of(name):
    m = re.search(r"(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})$", name)
    return "%s-%s-%s %s:%s:%s" % m.groups() if m else ""


def list_backups():
    """可以用来复原的备份，新的在前。每项：path / kind / when / label。"""
    out = []
    for kind in DIR_KINDS:
        for d in glob.glob(os.path.join(HERE, kind + "*")):
            if not os.path.isdir(d) or not os.path.exists(os.path.join(d, "app.asar")):
                continue
            when = _stamp_of(os.path.basename(d))
            if not when:
                continue
            out.append({"path": d, "kind": kind.rstrip("-"), "when": when,
                        "label": load_info(d).get("label") or ""})
    out.sort(key=lambda r: r["when"], reverse=True)
    return out


# ---------------------------------------------------------------- 清理

def _rmtree(path):
    """先让命令行删（这台机器上比 Python 逐个删快一点），删不掉再由 Python 删。"""
    try:
        subprocess.run(["cmd", "/c", "rd", "/s", "/q", path], capture_output=True, timeout=1800)
    except Exception:  # noqa: BLE001
        pass
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    return not os.path.exists(path)


def rotate(keep=KEEP):
    """每类备份只留最近 keep 份；主程序包备份和每个文件旁边的副本留「最早的一份 + 最近 keep 份」。"""
    n_dir = n_file = 0
    for kind in DIR_KINDS:
        dirs = sorted(d for d in glob.glob(os.path.join(HERE, kind + "*")) if os.path.isdir(d))
        for d in dirs[:max(0, len(dirs) - keep)]:
            if _rmtree(d):
                n_dir += 1
                say("清理", "旧备份目录已删除：%s" % os.path.basename(d))

    def by_stamp(p):
        m = re.search(r"(\d{8})_(\d{6})", os.path.basename(p))
        return m.group(1) + m.group(2) if m else "0"

    # 主程序包备份：最早的一份是没打过补丁的原版，永远保留
    baks = sorted(glob.glob(os.path.join(RES, ASAR_BAK)), key=by_stamp)
    keepset = ({baks[0]} if baks else set()) | set(baks[-keep:])
    for p in baks:
        if p not in keepset:
            try:
                os.remove(p)
                n_file += 1
            except OSError as e:
                say("清理", "删不掉 %s：%r" % (os.path.basename(p), e))

    # 程序文件旁边的副本：按「原文件」分组，每组留最早一份 + 最近 keep 份
    for top in (UNP_OUT, PACKED):
        groups = {}
        for root, _dirs, files in os.walk(top):
            for name in files:
                m = BAK_RE.match(name)
                if m:
                    groups.setdefault(os.path.join(root, m.group("base")), []).append(
                        os.path.join(root, name))
        for items in groups.values():
            items.sort(key=by_stamp)
            keepset = {items[0]} | set(items[-keep:])
            for p in items:
                if p not in keepset:
                    try:
                        os.remove(p)
                        n_file += 1
                    except OSError:
                        pass
    say("清理", "删掉旧备份目录 %d 个、旧备份文件 %d 个；每类保留最近 %d 份" % (n_dir, n_file, keep))
    return n_dir, n_file


def rotate_async():
    """操作结束后在后台清理旧备份，不拖慢命令行窗口里这一次操作。"""
    try:
        subprocess.Popen([sys.executable.replace("pythonw.exe", "python.exe"), __file__, "--rotate"],
                         cwd=HERE, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL,
                         creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
    except OSError:
        pass


# ---------------------------------------------------------------- 复原

def _mirror(src, dst):
    """把 dst 变成和 src 一样：复制有差别的文件，删掉 dst 里 src 没有的文件。
    比「整个删掉再复制一遍」快得多（只有十几个文件有差别）。

    文件名带 .bak- 的副本不在这里删：那是最早的原版副本，以后把 Orca 换回原版要用。
    （robocopy 的 /MIR 会把这类多出来的文件一起删掉，所以多出来的文件由这里自己判断。）"""
    r = subprocess.run(["robocopy", src, dst, "/E", "/R:1", "/W:1",
                        "/NFL", "/NDL", "/NJH", "/NJS", "/NP"], capture_output=True, timeout=3600)
    have = set()
    for root, _dirs, files in os.walk(src):
        for name in files:
            have.add(os.path.normcase(os.path.relpath(os.path.join(root, name), src)))
    removed = 0
    for root, dirs, files in os.walk(dst, topdown=False):
        for name in files:
            if ".bak-" in name:
                continue
            p = os.path.join(root, name)
            if os.path.normcase(os.path.relpath(p, dst)) not in have:
                try:
                    os.remove(p)
                    removed += 1
                except OSError:
                    pass
        for name in list(dirs):
            d = os.path.join(root, name)
            rel = os.path.normcase(os.path.relpath(d, dst))
            if not any(h.startswith(rel + os.sep) for h in have) and not os.listdir(d):
                try:
                    os.rmdir(d)
                except OSError:
                    pass
    say("复原", "解包目录：复制了有差别的文件，删掉多出来的 %d 个" % removed)
    return r.returncode < 8


def _orca_count(pwsh):
    try:
        out = subprocess.run([pwsh, "-NoProfile", "-Command",
                              "(Get-Process Orca -ErrorAction SilentlyContinue | Measure-Object).Count"],
                             capture_output=True, text=True, timeout=60).stdout.strip()
        return int(out or 0)
    except Exception:  # noqa: BLE001
        return 0


def restore(path, pwsh=None):
    pwsh = pwsh or os.environ.get("PWSH") or shutil.which("pwsh") or "pwsh"
    path = os.path.abspath(path.strip('"'))
    info = load_info(path)
    asar = os.path.join(path, "app.asar")
    if not os.path.exists(asar):
        say("复原", "这个目录不是可用的备份（里面没有 app.asar）：%s" % path)
        return 2
    say("复原", "把 Orca 还原成这次操作之前的状态：%s" % (
        info.get("label") or os.path.basename(path)))

    subprocess.run([pwsh, "-NoProfile", "-Command",
                    "Get-Process Orca -ErrorAction SilentlyContinue | ForEach-Object { $_.Kill() }; Start-Sleep 4"],
                   capture_output=True, timeout=60)
    time.sleep(2)
    try:
        fatal0 = sum(1 for _ in open(FATAL, encoding="utf-8", errors="replace"))
    except OSError:
        fatal0 = 0

    shutil.copy2(asar, ASAR)
    say("复原", "主程序包已还原")

    src = os.path.join(path, "unpacked_out")
    if os.path.isdir(src):
        ok = _mirror(src, UNP_OUT)
        say("复原", "解包目录已还原" if ok else "解包目录还原时 robocopy 报了错，请核对")
    # 打包工作副本：优先用备份里的；旧备份没存，就用登记时留在每个文件旁边的副本
    packed_back = os.path.join(path, "packed")
    if os.path.isdir(packed_back):
        n = 0
        for root, _d, files in os.walk(packed_back):
            for name in files:
                s = os.path.join(root, name)
                d = os.path.join(PACKED, os.path.relpath(s, packed_back))
                os.makedirs(os.path.dirname(d), exist_ok=True)
                shutil.copy2(s, d)
                n += 1
        say("复原", "打包工作副本已还原（%d 个文件）" % n)
    elif info.get("agent"):
        n = 0
        for s in glob.glob(os.path.join(PACKED, "**", "*.bak-agent-%s-*" % info["agent"]), recursive=True):
            shutil.copy2(s, s[:s.index(".bak-agent-")])
            n += 1
        say("复原", "已按文件旁边的副本还原打包工作副本 %d 个" % n)

    reg = os.path.join(path, "custom-agents.json")
    if os.path.exists(reg):
        shutil.copy2(reg, REGISTRY)
        say("复原", "登记表已还原")
    elif info.get("agent"):
        try:
            data = json.load(open(REGISTRY, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            data = {}
        if data.get("agents", {}).pop(info["agent"], None) is not None:
            with open(REGISTRY, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=1)
            say("复原", "已从登记表里去掉「%s」" % info["agent"])

    subprocess.run([pwsh, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                    os.path.join(HERE, "restart-orca.ps1")], capture_output=True, timeout=120)
    time.sleep(8)
    cnt = _orca_count(pwsh)
    try:
        fatal1 = sum(1 for _ in open(FATAL, encoding="utf-8", errors="replace"))
    except OSError:
        fatal1 = 0
    say("观察", "Orca 进程数 %d；启动错误记录 %d -> %d" % (cnt, fatal0, fatal1))
    if cnt == 0 or fatal1 > fatal0:
        say("完成", "Orca 已还原并重启，但启动后看起来不正常。可以在工具里再选一个更早的备份复原。")
        return 1
    say("完成", "Orca 已还原为那次操作之前的状态并重新启动。")
    rotate_async()
    return 0


def main():
    if sys.stdout:
        sys.stdout.reconfigure(encoding="utf-8")
    a = sys.argv[1:]
    if not a or a[0] == "--list":
        rows = list_backups()
        if not rows:
            say("备份", "现在没有可用来复原的备份。")
        for r in rows:
            say("备份", "%s  %s%s" % (r["when"], r["label"] or "（旧备份，没记录是哪次操作）", "" if r["label"] else "  " + r["path"]))
        return 0
    if a[0] == "--rotate":
        return 0 if rotate() else 0
    if a[0] == "--restore" and len(a) > 1:
        return restore(a[1])
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
