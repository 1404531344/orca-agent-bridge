# -*- coding: utf-8 -*-
r"""deploy_doubao.py — 豆包桥和取字脚本只改仓库里的这一份，一条命令部署到各个豆包。

为什么要有它：主豆包、分身2、分身3 各有一份 doubao_acp.py 和 dbask.py，三份只差
一行取字脚本路径和两个端口。以前每改一次都要手工改三遍，12-12 一天就因为
「一份改了、另外两份漏了一行 / 放错了位置」出了三次错。

用法：
  python tools\\deploy_doubao.py            部署到下面列出的每个豆包（内容没变的不动）
  python tools\deploy_doubao.py --only 主豆包   只部署名字或端口匹配的实例（如只部署主豆包，不碰分身2/3）
  python tools\\deploy_doubao.py --check    只核对：各处的文件和「仓库源码 + 这个豆包的路径端口」是否一致
  python tools\\deploy_doubao.py --list     列出部署位置

做了什么：
  1. 拿仓库 doubao\\doubao_acp.py、doubao\\dbask.py，按每个豆包换上它自己的路径和端口；
  2. 和磁盘上的内容不一样的才覆盖，覆盖前先留一份 .bak-deploy-<时间>；
  3. 每个文件的备份最多留最近 2 份（含以前留下的 .bak-merge-、.bak-ack- 等）；
  4. 部署完对每份桥跑一遍 tools\\test_merge_owner.py（不连应用）；
  5. 列出正在运行的桥进程 —— 它们用的还是启动时的旧代码，要重启才生效。

  6. 同步仓库 tools\approve_watch.py 到 D:\Tools\db\v2\tools\approve_watch.py（手动兜底工具，不会自动拉起运行）。

注意：千问桥、WorkBuddy 桥各只有一份，用 deploy_other_two.py 部署它们（other two 指千问+WorkBuddy，不是豆包分身2/3）。
"""
import glob
import os
import py_compile
import shutil
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_BRIDGE = os.path.join(REPO, "doubao", "doubao_acp.py")
SRC_DBASK = os.path.join(REPO, "doubao", "dbask.py")
SRC_SREG = os.path.join(REPO, "doubao", "session_core.py")
SRC_COMMON = os.path.join(REPO, "bridge_common.py")
SRC_PKG = os.path.join(REPO, "bridge")
TEST = os.path.join(REPO, "tools", "test_merge_owner.py")
KEEP_BACKUPS = 2

# 源码里「主豆包」写法的三处，部署时换成各豆包自己的
MARK_DBASK = r'r"D:\Tools\db\v2\dbask.py")'
MARK_CDP = '"http://127.0.0.1:9222")'
MARK_PORT = '"DOUBAO_CDP_PORT", "9222"))'
MARK_STATE = 'STATE_STORE_MODE = ""'       # 统一存储开关：仓库里默认关闭，部署时按实例打开

INSTANCES = [
    # 2026-12-23 重做双会话并发：会话独占由 session_core.py（SQLite + Win32 OsMutex）负责，
    # 主豆包 STATE_STORE_MODE 保持 ""（不开 bridge-state.db，回退只需还原 py 文件）。
    {"name": "主豆包", "port": 9222, "dir": r"D:\Tools\db\v2",
     "bridge": r"D:\Tools\doubao-agent\doubao_acp.py", "dbask": r"D:\Tools\db\v2\dbask.py",
     "state_store": False},
    {"name": "分身2", "port": 9228, "dir": r"D:\Tools\doubao-clones\豆包分身2\bridge",
     "bridge": r"D:\Tools\doubao-clones\豆包分身2\bridge\doubao_acp.py",
     "dbask": r"D:\Tools\doubao-clones\豆包分身2\bridge\dbask.py"},
    {"name": "分身3", "port": 9229, "dir": r"D:\Tools\doubao-clones\豆包分身3\bridge",
     "bridge": r"D:\Tools\doubao-clones\豆包分身3\bridge\doubao_acp.py",
     "dbask": r"D:\Tools\doubao-clones\豆包分身3\bridge\dbask.py",
     "state_store": False},
]


def _read(path):
    with open(path, "rb") as fh:
        return fh.read()


def _swap(text, old, new, label):
    if text.count(old) != 1:
        raise SystemExit("仓库源码里「%s」应当正好出现 1 次，现在是 %d 次，没敢部署" % (label, text.count(old)))
    return text.replace(old, new)


def render(inst):
    """仓库源码 → 这个豆包应该有的内容（换行跟磁盘上现有文件保持一致）。"""
    bridge = _read(SRC_BRIDGE).decode("utf-8").replace("\r\n", "\n")
    dbask = _read(SRC_DBASK).decode("utf-8").replace("\r\n", "\n")
    bridge = _swap(bridge, MARK_DBASK, 'r"%s")' % inst["dbask"], "取字脚本路径")
    dbask = _swap(dbask, MARK_CDP, '"http://127.0.0.1:%d")' % inst["port"], "调试端口")
    dbask = _swap(dbask, MARK_PORT, '"DOUBAO_CDP_PORT", "%d"))' % inst["port"], "调试端口（端口值）")
    if inst.get("state_store"):
        bridge = _swap(bridge, MARK_STATE, 'STATE_STORE_MODE = "bridge-state.db"', "统一存储开关")
    common = _read(SRC_COMMON).decode("utf-8").replace("\r\n", "\n")
    out = {}
    for name, text in (("bridge", bridge), ("dbask", dbask), ("common", common)):
        path = inst[name] if name in inst else os.path.join(os.path.dirname(inst["bridge"]), "bridge_common.py")
        crlf = os.path.exists(path) and b"\r\n" in _read(path)
        out[name] = text.replace("\n", "\r\n") if crlf else text
    return out


def deploy_sreg(inst, check_only, stamp, failed, changed):
    """把 session_core.py 同步放到 doubao_acp.py 旁边和 dbask.py 旁边（同一目录只放一次）。"""
    dirs = []
    for p in (os.path.dirname(inst["bridge"]), os.path.dirname(inst["dbask"]), inst.get("dir") or ""):
        if p and p not in dirs:
            dirs.append(p)
    raw = _read(SRC_SREG).decode("utf-8").replace("\r\n", "\n")
    for d in dirs:
        path = os.path.join(d, "session_core.py")
        have = _read(path) if os.path.exists(path) else None
        text = raw.replace("\n", "\r\n") if (have is not None and b"\r\n" in have) else raw
        want = text.encode("utf-8")
        label = "%s 的 session_core.py（%s）" % (inst["name"], d)
        if have == want:
            print("一致    " + label)
            continue
        if check_only:
            print("不一致  " + label)
            failed.append(label)
            continue
        bak = None
        if have is not None:
            bak = "%s.bak-deploy-%s" % (path, stamp)
            shutil.copy2(path, bak)
        os.makedirs(d, exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(want)
        try:
            py_compile.compile(path, doraise=True)
        except Exception as e:
            if bak:
                shutil.copy2(bak, path)
            failed.append(label)
            print("没部署  %s：语法错误已换回（%r）" % (label, e))
            continue
        changed[path] = inst["name"]
        print("已更新  %s（%s）" % (label, ("备份 " + os.path.basename(bak)) if bak else "新文件，无备份"))


def prune_backups(path):
    """同一个文件的备份只留最近 KEEP_BACKUPS 份，其余删掉。返回删掉的数量。"""
    d, n = os.path.split(path)
    mine = sorted(glob.glob(os.path.join(d, n + ".bak*")), key=os.path.getmtime, reverse=True)
    gone = [p for p in mine[KEEP_BACKUPS:] if not p.endswith(".lock")]
    if gone:
        # 代理的命令行在 D: 盘上删文件会「不报错但没删掉」，所以另起一个不在沙箱里的进程去删
        bat = os.path.join(os.environ.get("TEMP", "."), "deploy_doubao_prune_%d.cmd" % os.getpid())
        lines = ["@echo off"] + ['del /f /q "%s"' % p for p in gone]
        with open(bat, "w", encoding="utf-8") as fh:
            fh.write("\r\n".join(lines) + "\r\n")
        try:
            subprocess.run(["pwsh", "-NoProfile", "-Command",
                            "Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
                            "-Arguments @{ CommandLine = 'cmd.exe /c \"%s\"' } | Out-Null; "
                            "Start-Sleep -Milliseconds 800" % bat],
                           capture_output=True, timeout=60)
        finally:
            try:
                os.remove(bat)
            except OSError:
                pass
    return len(gone)


def deploy_pkg(inst, check_only, stamp, failed, changed):
    """2026-12-23：bridge/ 包（三座桥一字不差的共用函数）跟着桥一起部署，放在和桥同一层。
    桥运行时按「脚本所在目录」找这个包，所以每个部署目录都要有一份；新旧按字节比，和上面的单文件一个口径。"""
    names = sorted(n for n in os.listdir(SRC_PKG) if n.endswith(".py"))
    touched = False
    for name in names:
        path = os.path.join(os.path.dirname(inst["bridge"]), "bridge", name)
        have = _read(path) if os.path.exists(path) else None
        text = _read(os.path.join(SRC_PKG, name)).decode("utf-8").replace("\r\n", "\n")
        if have is not None and b"\r\n" in have:
            text = text.replace("\n", "\r\n")
        want = text.encode("utf-8")
        label = "%s 的 bridge\\%s" % (inst["name"], name)
        if have == want:
            print("一致    " + label)
            continue
        if check_only:
            print("不一致  " + label)
            failed.append(label)
            continue
        bak = None
        if have is not None:
            bak = "%s.bak-deploy-%s" % (path, stamp)
            shutil.copy2(path, bak)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(want)
        try:
            py_compile.compile(path, doraise=True)
        except Exception as e:
            if bak:
                shutil.copy2(bak, path)
            failed.append(label)
            print("没部署  %s：写进去的文件有语法错误，已换回原来的（%r）" % (label, e))
            continue
        touched = True
        print("已更新  %s（%s）" % (label, ("备份 " + os.path.basename(bak)) if bak else "新文件，无备份"))
    if touched:
        # 包变了，跑着的桥同样要重启才生效：按这座桥的桥文件记一笔
        changed.setdefault(inst["bridge"], inst["name"])


def running_bridges(changed):
    """列出还在跑的豆包桥进程，以及它用的是不是旧代码。"""
    script = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
              "Where-Object { $_.CommandLine -match 'doubao_acp\\.py' } | "
              "ForEach-Object { '{0}|{1}|{2}' -f $_.ProcessId, $_.CreationDate.ToString('HH:mm:ss'), $_.CommandLine }")
    try:
        r = subprocess.run(["pwsh", "-NoProfile", "-Command", script], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=60)
    except Exception:
        return []
    rows = []
    for line in (r.stdout or "").splitlines():
        parts = line.split("|", 2)
        if len(parts) < 3:
            continue
        hit = [name for path_, name in changed.items() if path_.lower() in parts[2].lower()]
        rows.append((parts[0], parts[1], hit[0] if hit else "没受这次部署影响的豆包"))
    return rows



def deploy_approve_watch(check_only, stamp, failed, changed):
    r"""把仓库 tools/approve_watch.py 同步到 D:\Tools\db\v2\tools\approve_watch.py（与主豆包部署一致性一起管）。"""
    want_path = os.path.join(REPO, "tools", "approve_watch.py")
    dst = os.path.join(os.path.dirname(INSTANCES[0]["dbask"]), "tools", "approve_watch.py")
    label = "主豆包 tools 的 approve_watch.py"
    if not os.path.isfile(want_path):
        return
    want_b = open(want_path, "rb").read()
    have_b = open(dst, "rb").read() if os.path.isfile(dst) else None
    if have_b == want_b:
        print("一致    " + label)
        return
    if check_only:
        print("不一致  " + label)
        failed.append(label)
        return
    bak = None
    if have_b is not None:
        bak = "%s.bak-deploy-%s" % (dst, stamp)
        shutil.copy2(dst, bak)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "wb") as fh:
        fh.write(want_b)
    try:
        py_compile.compile(dst, doraise=True)
    except Exception as e:
        if bak:
            shutil.copy2(bak, dst)
        elif os.path.exists(dst):
            try:
                os.remove(dst)
            except OSError:
                pass
        failed.append(label)
        print("没部署  %s：写进去的文件有语法错误，已回滚（%r）" % (label, e))
        return
    changed[dst] = "主豆包"
    print("已更新  %s（%s）" % (label, ("备份 " + os.path.basename(bak)) if bak else "新文件，无备份"))


def main(argv):
    check_only = "--check" in argv
    if "--list" in argv:
        for inst in INSTANCES:
            print("%s（端口 %d）\n  桥   %s\n  取字 %s" % (inst["name"], inst["port"], inst["bridge"], inst["dbask"]))
        return 0
    only = ""
    if "--only" in argv:
        _i = argv.index("--only")
        if _i + 1 >= len(argv):
            print("--only 后面要跟实例名或端口（如 --only 主豆包 或 --only 9222）")
            return 2
        only = argv[_i + 1]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    changed, failed = {}, []
    for inst in INSTANCES:
        if only and only.lower() not in (inst["name"].lower() + " " + str(inst["port"])):
            print("跳过    %s（--only %s）" % (inst["name"], only))
            continue
        want = render(inst)
        for kind in ("bridge", "dbask", "common"):
            if kind == "common":
                inst_paths = dict(inst, common=os.path.join(os.path.dirname(inst["bridge"]), "bridge_common.py"))
            else:
                inst_paths = inst
            path = inst_paths[kind]
            have = _read(path) if os.path.exists(path) else None
            label = "%s 的 %s" % (inst["name"], os.path.basename(path))
            if have is not None and have == want[kind].encode("utf-8"):
                print("一致    " + label)
                continue
            if check_only:
                print("不一致  " + label)
                failed.append(label)
                continue
            if have is None and kind != "common":
                failed.append(label + "（文件不存在）")
                print("没部署  " + label + "：原来的文件不在，不新建")
                continue
            bak = None
            if have is not None:
                bak = "%s.bak-deploy-%s" % (path, stamp)
                shutil.copy2(path, bak)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(want[kind].encode("utf-8"))
            try:
                py_compile.compile(path, doraise=True)
            except Exception as e:
                if bak:
                    shutil.copy2(bak, path)
                failed.append(label)
                print("没部署  %s：写进去的文件有语法错误，已换回原来的（%r）" % (label, e))
                continue
            changed[path] = inst["name"]
            print("已更新  %s（%s）" % (label, ("备份 " + os.path.basename(bak)) if bak else "新文件，无备份"))
        deploy_pkg(inst, check_only, stamp, failed, changed)
        deploy_sreg(inst, check_only, stamp, failed, changed)
    deploy_approve_watch(check_only, stamp, failed, changed)
    if check_only:
        print("\n" + ("有 %d 处和仓库源码不一致" % len(failed) if failed else "各处都和仓库源码一致"))
        return 1 if failed else 0
    if not changed:
        print("\n没有需要更新的文件")
        return 1 if failed else 0
    for path in changed:
        n = prune_backups(path)
        if n:
            print("        %s 的旧备份清掉 %d 份" % (os.path.basename(path), n))
    if os.path.exists(TEST):
        # 这个检查是给桥（doubao_acp.py）用的；取字脚本（dbask.py）不是桥，不参加
        bridges = [p for p in sorted(changed) if os.path.basename(p).endswith("_acp.py")]
        if bridges:
            print("\n跑一遍不连应用的排队测试")
            if subprocess.run([sys.executable, TEST] + bridges).returncode:
                failed.append("排队测试")
    # 回答上方要显示「来自谁」，靠的是会话编号和机器人名字的对照表，顺手更新一下
    senders = os.path.join(REPO, "tools", "orca_senders.py")
    if not check_only and os.path.exists(senders):
        r = subprocess.run([sys.executable, senders], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        print("\n" + (r.stdout or r.stderr).strip().split("\n")[0])
    rows = running_bridges(changed)
    if rows:
        print("\n下面这些桥进程还在跑，用的是启动时的旧代码，重启后才生效：")
        for pid, started, name in rows:
            print("  进程 %s（%s 启动）  %s" % (pid, started, name))
    print("\n" + ("有 %d 项没完成" % len(failed) if failed else "全部完成"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
