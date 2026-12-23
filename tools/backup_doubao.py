# -*- coding: utf-8 -*-
r"""backup_doubao.py — 豆包桥上线前的完整外部备份与一键回退（独立于 .bak-deploy-* 文件级备份）。

用法：
  python tools\backup_doubao.py backup [--target 主豆包|分身2|分身3|all]   # 建完整外部备份（默认只备主豆包；分身备份目录名为 backup-分身2-<时间戳>）
  python tools\backup_doubao.py list              # 列出已有备份
  python tools\backup_doubao.py restore <备份目录>  # 回退到某次备份（也可直接跑备份目录里的 rollback.cmd）

为什么回退可靠（针对 D 盘沙箱「删除文件不报错但没删掉」的坑）：
  1. 恢复全部走「直接覆盖写原文件字节」，不依赖先删再拷；
  2. 备份之后才新出现的文件（如 session_core.py、session-registry.db）不硬删，
     统一移动到备份目录下的 _quarantined_new_files\ 隔离区（os.replace 同盘改名，必定生效）；
     旧代码本身不 import session_core、不读 session-registry.db，双保险；
  3. 每个备份目录都自带独立的 restore.py 与 rollback.cmd，不依赖仓库还在原地。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time

DEFAULT_ROOT = r"D:\Backups\doubao-bridge"

# 在用豆包桥目标：bridge_dir 放 doubao_acp.py 与桥侧状态，dbask_dir 放 dbask.py
TARGETS = {
    "主豆包": {
        "bridge_dir": r"D:\Tools\doubao-agent",
        "dbask_dir": r"D:\Tools\db\v2",
    },
    "分身2": {
        "bridge_dir": r"D:\Tools\doubao-clones\豆包分身2\bridge",
        "dbask_dir": r"D:\Tools\doubao-clones\豆包分身2\bridge",
    },
    "分身3": {
        "bridge_dir": r"D:\Tools\doubao-clones\豆包分身3\bridge",
        "dbask_dir": r"D:\Tools\doubao-clones\豆包分身3\bridge",
    },
}


def _rel_key(abs_path: str) -> str:
    drive, rest = os.path.splitdrive(abs_path)
    drive = drive.replace(":", "")
    return os.path.join(drive + "_", rest.lstrip("\\/"))


def extra_new_files_for(target):
    cfg = TARGETS[target]
    dirs = []
    for d in (cfg["bridge_dir"], cfg["dbask_dir"]):
        if d not in dirs:
            dirs.append(d)
    out = []
    for d in dirs:
        out.append(os.path.join(d, "session_core.py"))
        for suffix in ("", "-wal", "-shm"):
            out.append(os.path.join(d, "session-registry.db" + suffix))
    return out


def collect_files(target="主豆包"):
    cfg = TARGETS[target]
    bdir, ddir = cfg["bridge_dir"], cfg["dbask_dir"]
    paths = []
    for d in (bdir, ddir):
        for fn in ("doubao_acp.py", "dbask.py", "bridge_common.py", "bridge_state_store.py"):
            fp = os.path.join(d, fn)
            if os.path.isfile(fp) and fp not in paths:
                paths.append(fp)
        for sub in ("bridge_windows", "bridge"):
            sd = os.path.join(d, sub)
            if os.path.isdir(sd):
                for fn in sorted(os.listdir(sd)):
                    fp = os.path.join(sd, fn)
                    if not os.path.isfile(fp) or ".bak" in fn.lower():
                        continue
                    if (sub == "bridge_windows" and fn.endswith(".json")) or (sub == "bridge" and fn.endswith(".py")):
                        if fp not in paths:
                            paths.append(fp)
        if os.path.isdir(d):
            for fn in sorted(os.listdir(d)):
                fp = os.path.join(d, fn)
                if os.path.isfile(fp) and fn.endswith(".json") and ".bak" not in fn.lower() and fp not in paths:
                    paths.append(fp)
    return paths


RESTORE_PY = r'''# -*- coding: utf-8 -*-
"""自包含回退脚本：把本备份目录里的文件原样写回线上原位置。直接运行本脚本即可。"""
import json, os, py_compile, shutil, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))

def main():
    with open(os.path.join(HERE, "manifest.json"), encoding="utf-8") as fh:
        man = json.load(fh)
    qdir = os.path.join(HERE, "_quarantined_new_files_" + time.strftime("%Y%m%d-%H%M%S"))
    restored, failed = 0, []
    for item in man["files"]:
        dst = item["path"]
        src = os.path.join(HERE, "files", item["rel"])
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(src, "rb") as f1, open(dst, "wb") as f2:
                f2.write(f1.read())
            if dst.lower().endswith(".py"):
                py_compile.compile(dst, doraise=True)
            restored += 1
        except Exception as e:
            failed.append((dst, repr(e)))
    # 备份之后才新增的文件：移到隔离目录（不依赖 D 盘删除；清单来自 manifest，只动本目标的文件）
    extras = man.get("extra_new_files")
    if extras is None:
        extras = [r"D:\Tools\doubao-agent\session_core.py", r"D:\Tools\db\v2\session_core.py",
                  r"D:\Tools\doubao-agent\session-registry.db", r"D:\Tools\db\v2\session-registry.db"]
    for extra in extras:
        if os.path.isfile(extra):
            try:
                os.makedirs(qdir, exist_ok=True)
                tgt = os.path.join(qdir, extra.replace(":", "").replace("\\", "_"))
                os.replace(extra, tgt)
            except Exception:
                pass  # 旧代码不引用这些文件，留在原地也不影响旧逻辑
    print("回退完成：恢复 %d 个文件，失败 %d 个" % (restored, len(failed)))
    for dst, err in failed:
        print("  失败：%s -> %s" % (dst, err))
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main())
'''


def do_backup(root=DEFAULT_ROOT, target="主豆包"):
    if target not in TARGETS:
        raise SystemExit("未知目标 %r，可选：%s / all" % (target, "、".join(TARGETS)))
    stamp = time.strftime("%Y%m%d-%H%M%S")
    folder = ("backup-" + stamp) if target == "主豆包" else ("backup-%s-%s" % (target, stamp))
    bdir = os.path.join(root, folder)
    os.makedirs(bdir, exist_ok=True)
    files_meta = []
    for p in collect_files(target):
        rel = _rel_key(p)
        dst = os.path.join(bdir, "files", rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(p, dst)
        with open(p, "rb") as fh:
            data = fh.read()
        files_meta.append({
            "path": p,
            "rel": rel,
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        })
    manifest = {
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "target": target,
        "extra_new_files": extra_new_files_for(target),
        "files": files_meta,
    }
    with open(os.path.join(bdir, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)
    with open(os.path.join(bdir, "restore.py"), "w", encoding="utf-8") as fh:
        fh.write(RESTORE_PY)
    with open(os.path.join(bdir, "rollback.cmd"), "w", encoding="gbk") as fh:
        fh.write('@echo off\r\nchcp 65001 >nul\r\n"C:\\Users\\fz\\AppData\\Local\\Programs\\Python\\Python312\\python.exe" -X utf8 "%~dp0restore.py"\r\npause\r\n')
    latest_name = "latest.txt" if target == "主豆包" else ("latest-%s.txt" % target)
    with open(os.path.join(root, latest_name), "w", encoding="utf-8") as fh:
        fh.write(bdir + "\n")
    print("备份完成[%s]：%s（%d 个文件）" % (target, bdir, len(files_meta)))
    print("一键回退：运行 %s" % os.path.join(bdir, "rollback.cmd"))
    return bdir


def _parse_target(argv):
    if "--target" in argv:
        i = argv.index("--target")
        if i + 1 >= len(argv):
            raise SystemExit("--target 后面要跟 主豆包 / 分身2 / 分身3 / all")
        return argv[i + 1]
    return "主豆包"


def main(argv):
    cmd = argv[1] if len(argv) > 1 and not argv[1].startswith("--") else "backup"
    if cmd == "backup":
        t = _parse_target(argv)
        targets = list(TARGETS) if t.lower() == "all" else [t]
        for one in targets:
            do_backup(target=one)
        return 0
    if cmd == "list":
        if os.path.isdir(DEFAULT_ROOT):
            for name in sorted(os.listdir(DEFAULT_ROOT)):
                if name.startswith("backup-"):
                    print(os.path.join(DEFAULT_ROOT, name))
        return 0
    if cmd == "restore" and len(argv) >= 3:
        import subprocess
        r = subprocess.run([sys.executable, "-X", "utf8", os.path.join(argv[2], "restore.py")])
        return r.returncode
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
