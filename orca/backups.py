# -*- coding: utf-8 -*-
r"""backups.py — Orca 备份的登记、自动清理和复原。给桌面工具「orca智能体增加」用。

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
    python backups.py --list                 列出可用来复原的备份
    python backups.py --rotate               清理旧备份
    python backups.py --restore <备份目录>    复原到某次操作之前
    python backups.py --restore-original     回到原版 Orca（去掉所有后加的智能体）
    python backups.py --make-original        重建原版基准（一般用不到，缺失时会自动重建）

「原版 Orca」存在 D:\Tools\orca\original-backup 里，永久保留。第一次从最早的主程序包备份重建；
以后每次给「还没有豆包的 Orca」恢复豆包时，会顺手把当时的 Orca 记为新的原版（Orca 升级后文件会变）。
"""
import glob
import hashlib
import json
import os
import re
import shutil
import struct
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
DIR_KINDS = ("agent-backup-", "restore-backup-", "backup_chain_")   # 最后一种：Orca 1.4.299 的做法留下的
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
    m = re.search(r"(\d{4})(\d{2})(\d{2})[-_](\d{2})(\d{2})(\d{2})$", name)
    return "%s-%s-%s %s:%s:%s" % m.groups() if m else ""


def asar_version(path):
    """主程序包 app.asar 里记着的 Orca 版本号；读不出来返回空串。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
            hsize, jlen = struct.unpack("<I", head[4:8])[0], struct.unpack("<I", head[12:16])[0]
            node = json.loads(fh.read(jlen).decode("utf-8", "replace"))["files"]["package.json"]
            fh.seek(8 + hsize + int(node["offset"]))
            return str(json.loads(fh.read(node["size"]).decode("utf-8", "replace")).get("version", ""))
    except Exception:  # noqa: BLE001
        return ""


def is_chain_backup(path):
    """这份备份是不是 Orca 1.4.299 的做法留下的（只存了那次操作动过的文件）。"""
    return os.path.basename(os.path.abspath(path.strip('"'))).startswith("backup_chain")


def list_backups(usable_only=False):
    """可以用来复原的备份，新的在前。每项：path / kind / when / label / usable。
    usable：是不是现用这版 Orca 留下的。旧版本的主程序包不能换回去，否则 Orca 会起不来。"""
    out = []
    live = asar_version(ASAR)
    for kind in DIR_KINDS:
        for d in glob.glob(os.path.join(HERE, kind + "*")):
            if not os.path.isdir(d) or not os.path.exists(os.path.join(d, "app.asar")):
                continue
            when = _stamp_of(os.path.basename(d))
            if not when:
                continue
            ver = asar_version(os.path.join(d, "app.asar"))
            usable = bool(live) and bool(ver) and ver == live or not live or not ver
            out.append({"path": d, "kind": kind.rstrip("-_"), "when": when,
                        "label": load_info(d).get("label") or "", "version": ver, "usable": usable})
    out.sort(key=lambda r: r["when"], reverse=True)
    if usable_only:
        out = [r for r in out if r["usable"]]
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


# ---------------------------------------------------------------- 原版

ORIGINAL = os.path.join(HERE, "original-backup")     # 永久保留，不参与自动清理
BAK_RE_STAMP = re.compile(r"(\d{8})_(\d{6})")


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _asar_unpacked(path):
    """从主程序包的头部读出「解包到磁盘」的文件清单：{相对路径: sha256}。"""
    with open(path, "rb") as fh:
        head = fh.read(16)
        n = struct.unpack("<I", head[12:16])[0]
        tree = json.loads(fh.read(n).decode("utf-8"))
    out = {}

    def walk(node, rel):
        for name, child in node.get("files", {}).items():
            p = rel + "/" + name if rel else name
            if "files" in child:
                walk(child, p)
            elif child.get("unpacked"):
                out[p] = ((child.get("integrity") or {}).get("hash") or "").lower()

    walk(tree, "")
    return out


def _write_original_meta():
    with open(os.path.join(ORIGINAL, "info.json"), "w", encoding="utf-8") as fh:
        json.dump({"kind": "original", "label": "原版 Orca（没有任何后加的智能体）",
                   "agent": "", "time": time.strftime("%Y-%m-%d %H:%M:%S")}, fh, ensure_ascii=False, indent=1)
    with open(os.path.join(ORIGINAL, "custom-agents.json"), "w", encoding="utf-8") as fh:
        json.dump({"agents": {}}, fh, ensure_ascii=False, indent=1)


def _swap_in(tmp):
    if os.path.isdir(ORIGINAL):
        _rmtree(ORIGINAL)
    os.replace(tmp, ORIGINAL)
    _write_original_meta()


def _bak_key(path):
    m = BAK_RE_STAMP.search(os.path.basename(path))
    return "".join(m.groups()) if m else "0"


def make_original(asar_path=None):
    """重建「原版 Orca」的完整状态，存在 original-backup 里。

    原版主程序包还在（Orca 目录下最早的那份 app.asar.bak-doubao-*）。它头部记着每个外部
    文件的校验值：磁盘上的文件和它一致的直接用；被改过的，到同目录的 .bak-* 副本里找
    校验值一致的那一份。返回 (是否成功, 说明)。"""
    if not asar_path:
        cands = sorted(glob.glob(os.path.join(RES, ASAR_BAK)), key=_bak_key)
        with open(cands[0], "rb") as fh:
            asar_path = cands[0] if b"DoubaoAgentSpecOrca" not in fh.read() else None
        if not asar_path:
            return False, "Orca 目录下最早的主程序包备份里已经有豆包条目，找不到原版"
    with open(asar_path, "rb") as fh:
        if b"DoubaoAgentSpecOrca" in fh.read():
            return False, "%s 里已经有豆包条目，不是原版" % os.path.basename(asar_path)
    want = _asar_unpacked(asar_path)
    tmp = ORIGINAL + ".tmp"
    if os.path.isdir(tmp):
        _rmtree(tmp)
    os.makedirs(os.path.join(tmp, "unpacked_out"))
    shutil.copy2(asar_path, os.path.join(tmp, "app.asar"))
    same = found = 0
    missing = []
    absent = 0     # 清单里有、但安装时本来就不会写到磁盘上的条目
    for rel, h in want.items():
        # 清单里的路径自带 out/ 前缀
        cur = os.path.join(os.path.dirname(UNP_OUT), rel.replace("/", os.sep))
        dst = os.path.join(tmp, "unpacked_out", rel[len("out/"):].replace("/", os.sep))
        src = cur if (h and os.path.exists(cur) and _sha(cur) == h) else None
        if src:
            same += 1
        else:
            for cand in glob.glob(cur + ".bak-*"):
                if h and _sha(cand) == h:
                    src = cand
                    found += 1
                    break
        if not src:
            if os.path.exists(cur) or glob.glob(cur + ".bak-*"):
                missing.append(rel)      # 磁盘上有这个文件，却找不到原版的那一份
            else:
                absent += 1
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
    if missing or same < 1000:
        _rmtree(tmp)
        return False, ("有 %d 个原版文件找不到（例如 %s），没有生成原版备份" % (len(missing), missing[:3])
                       if missing else "磁盘上的文件和原版对不上（一致的只有 %d 个）" % same)
    _swap_in(tmp)
    return True, ("原版 Orca 已保存到 %s（磁盘上的外部文件 %d 个：现在就是原样的 %d 个，从旁边的副本找回 %d 个；"
                  "另有 %d 个条目安装时本来就不落盘，不用管）"
                  % (ORIGINAL, same + found, same, found, absent))


def keep_original(back):
    """给「还没有豆包的 Orca」打补丁之前调用：那时的 Orca 就是原版，留一份永久的。
    Orca 升级后它的文件会变，所以和已有的原版不一样时替换掉。"""
    src_asar = os.path.join(back, "app.asar")
    try:
        with open(src_asar, "rb") as fh:
            if b"DoubaoAgentSpecOrca" in fh.read():
                return
        cur = os.path.join(ORIGINAL, "app.asar")
        if os.path.exists(cur) and _sha(cur) == _sha(src_asar):
            return
        tmp = ORIGINAL + ".tmp"
        if os.path.isdir(tmp):
            _rmtree(tmp)
        # 备份目录里的文件以后不会再被改写，用硬链接即可：不占空间，也不用再复制几千个文件
        shutil.copytree(back, tmp, copy_function=os.link,
                        ignore=shutil.ignore_patterns("info.json", "custom-agents.json", "packed"))
        _swap_in(tmp)
        say("原版", "已把这次的原版 Orca 记为还原基准：" + ORIGINAL)
    except OSError as e:
        say("原版", "记录原版失败（不影响本次操作）：%r" % (e,))


def snapshot(label, agent=""):
    """把 Orca 现在的状态存成一个备份（主程序包、解包目录、打包工作副本、登记表）。"""
    back = os.path.join(HERE, "agent-backup-" + time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(back)
    shutil.copy2(ASAR, os.path.join(back, "app.asar"))
    shutil.copytree(UNP_OUT, os.path.join(back, "unpacked_out"))
    rels = {"out/preload/index.js"}
    for pat in ("main-startup-*.js", "main-lazy-misc-*.js"):
        rels |= {os.path.relpath(p, PACKED).replace("\\", "/")
                 for p in glob.glob(os.path.join(PACKED, "out", "main", "chunks", pat))
                 if ".bak-" not in os.path.basename(p)}
    for rel in rels:
        dst = os.path.join(back, "packed", rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(os.path.join(PACKED, rel.replace("/", os.sep)), dst)
    note(back, "snapshot", label, agent)
    say("备份", "当前状态已备份 -> %s" % back)
    return back


def restore_original(with_snapshot=True):
    """回到原版 Orca：去掉所有后加的智能体。先给现在的状态留一份备份
    （调用方已经留过时传 with_snapshot=False，避免留两份一样的）。"""
    if not os.path.exists(os.path.join(ORIGINAL, "app.asar")):
        ok, msg = make_original()
        say("原版", msg)
        if not ok:
            return 2
    old, live = asar_version(os.path.join(ORIGINAL, "app.asar")), asar_version(ASAR)
    if old and live and old != live:
        say("原版", "手里存的原版是 Orca %s 的，现用的是 %s，不能换：换回去 Orca 会起不来。什么都没改。" % (old, live))
        return 2
    if with_snapshot:
        snapshot("回到原版之前")
    return restore(ORIGINAL)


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


def _wait_orca_closed():
    for _ in range(20):
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Orca.exe"], capture_output=True, text=True,
                             encoding="utf-8", errors="replace").stdout
        if "orca.exe" not in out.lower():
            return True
        time.sleep(1)
    return False


def restore_chain(path, pwsh=None):
    """复原 Orca 1.4.299 的做法留下的备份。这种备份里只有那次操作动过的文件（相对 Orca 的
    resources 目录）：先给现在的状态再留一份，然后把这些文件逐个换回去，核对无误后重启 Orca。"""
    path = os.path.abspath(path.strip('"'))
    files = []
    for root, _d, names in os.walk(path):
        for name in names:
            rel = os.path.relpath(os.path.join(root, name), path)
            if rel.lower() != "info.json":
                files.append(rel)
    if os.path.join("app.asar") not in files:
        say("复原", "这个目录不是可用的备份（里面没有 app.asar）：%s" % path)
        return 2
    info = load_info(path)
    say("复原", "把 Orca 还原成这次操作之前的状态：%s" % (info.get("label") or os.path.basename(path)))
    subprocess.run(["taskkill", "/IM", "Orca.exe", "/F"], capture_output=True)
    if not _wait_orca_closed():
        say("复原", "关不掉 Orca，停手；什么都没改")
        return 2
    # 先留一份现在的，复原本身也能再撤回
    now = os.path.join(HERE, "backup_chain_" + time.strftime("%Y%m%d_%H%M%S"))
    for rel in files:
        src = os.path.join(RES, rel)
        if os.path.isfile(src):
            os.makedirs(os.path.dirname(os.path.join(now, rel)), exist_ok=True)
            shutil.copy2(src, os.path.join(now, rel))
    note(now, "restore", "复原之前（还原到「%s」之前的状态）" % (info.get("label") or os.path.basename(path)))
    py = sys.executable.replace("pythonw.exe", "python.exe")
    try:
        for rel in files:
            dst = os.path.join(RES, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(os.path.join(path, rel), dst)
        say("复原", "已换回 %d 个文件" % len(files))
        check = os.path.join(HERE, "verify_asar_14299.py")
        if os.path.exists(check):
            r = subprocess.run([py, check, "--resources", RES], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=600)
            say("核对", (r.stdout or r.stderr).strip().splitlines()[-1] if (r.stdout or r.stderr).strip() else "没有输出")
            if r.returncode != 0:
                raise RuntimeError("换完以后包头和文件对不上")
    except Exception as e:  # noqa: BLE001
        say("复原", "出错（%r），把文件换回复原之前的样子" % (e,))
        for rel in files:
            src = os.path.join(now, rel)
            if os.path.isfile(src):
                shutil.copy2(src, os.path.join(RES, rel))
        _restart_orca(pwsh)
        return 1
    _restart_orca(pwsh)
    say("完成", "Orca 已还原为那次操作之前的状态并重新启动。")
    rotate_async()
    return 0


def _restart_orca(pwsh=None):
    subprocess.run([pwsh or os.environ.get("PWSH") or shutil.which("pwsh") or "pwsh", "-NoProfile",
                    "-ExecutionPolicy", "Bypass", "-File", os.path.join(HERE, "restart-orca.ps1")],
                   capture_output=True, timeout=120)


def restore(path, pwsh=None):
    pwsh = pwsh or os.environ.get("PWSH") or shutil.which("pwsh") or "pwsh"
    path = os.path.abspath(path.strip('"'))
    if is_chain_backup(path):
        return restore_chain(path, pwsh)
    info = load_info(path)
    asar = os.path.join(path, "app.asar")
    if not os.path.exists(asar):
        say("复原", "这个目录不是可用的备份（里面没有 app.asar）：%s" % path)
        return 2
    old, live = asar_version(asar), asar_version(ASAR)
    if old and live and old != live:
        say("复原", "这份备份是 Orca %s 时留下的，现用的是 %s，不能用：换回去 Orca 会起不来。什么都没改。" % (old, live))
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
            if not r["usable"]:
                say("备份", "%s  %s  —— Orca %s 时留下的，现用的这版不能用" % (r["when"], r["label"] or "（旧备份）", r["version"] or "旧版"))
                continue
            say("备份", "%s  %s%s" % (r["when"], r["label"] or "（旧备份，没记录是哪次操作）", "" if r["label"] else "  " + r["path"]))
        return 0
    if a[0] == "--rotate":
        rotate()
        return 0
    if a[0] == "--restore" and len(a) > 1:
        return restore(a[1])
    if a[0] == "--restore-original":
        return restore_original()
    if a[0] == "--make-original":
        ok, msg = make_original()
        say("原版", msg)
        return 0 if ok else 2
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
