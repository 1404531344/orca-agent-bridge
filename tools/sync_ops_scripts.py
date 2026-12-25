# -*- coding: utf-8 -*-
r"""sync_ops_scripts.py — 把仓库里的运维脚本同步到本机已有的线上副本，并提供 --check 一致性校验。

为什么需要它（2026-12-25 深夜新增）：
这台电脑上有两类目录历史上被手工拷过运维脚本：
  - 官方 install.ps1 布局：<DeployRoot>\tools\stall_judge.py、watchdog.ps1、queue_dispatch.py …
  - 历史手工散装点：      <DeployRoot>\orca-env\{stall_judge.py, agent_state.py, queue_dispatch.py}
  以及桌面工具「orca智能体增加」本体：<DeployRoot>\orca\agent_adder.py。
曾出现 orca-env\stall_judge.py 停留在 12-15 旧慢版（os.walk 不剪枝跑 4~6 分钟），而计划任务和仓库
已经是新版，导致 GUI「自检」跑旧副本卡 3 分钟。本脚本只「就地更新已存在的文件」（不擅自新建平行
目录制造第三份副本），覆盖前先备份到 D:\Backups\doubao-bridge\ops-sync-<时间戳>\，绝不碰任何
.json 数据、senders.json、session-registry.db、bridge_windows 或聊天归属文件。

用法：
  python tools\sync_ops_scripts.py                  # 同步已存在的线上副本（先备份），打印更新清单
  python tools\sync_ops_scripts.py --check          # 只检查：所有已存在的线上副本都与仓库一致才退出码 0
  python tools\sync_ops_scripts.py --deploy-root E:\Tools
"""
import argparse
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
DEFAULT_DEPLOY_ROOT = os.environ.get("BRIDGE_DEPLOY_ROOT") or r"D:\Tools"
DEFAULT_BACKUP_ROOT = os.environ.get("BRIDGE_BACKUP_ROOT") or r"D:\Backups\doubao-bridge"

# 仓库相对路径 -> 线上相对 DeployRoot 的路径（只在这些目标文件已存在时就地更新，绝不新建平行文件）
ORCA_ENV_NAMES = ("stall_judge.py", "agent_state.py", "queue_dispatch.py")
TOOLS_EXISTING_NAMES = (
    "stall_judge.py", "agent_state.py", "queue_dispatch.py", "watchdog.ps1", "watchdog.vbs",
    "server_keepalive.ps1", "server_keepalive.vbs", "restart_server.ps1",
    "bridge_doctor.ps1", "bridge-doctor.ps1", "deploy_check.ps1", "install_tasks.ps1", "ensure_persona.py",
)


def _norm_text(raw):
    """Python 源码比较只看逻辑内容，忽略 CRLF/LF 与 UTF-8 BOM 差异（写盘时保留目标原风格）。"""
    return raw.decode("utf-8-sig").replace("\r\n", "\n")


def _encode_like(src_text, dst_raw):
    src_text = src_text.replace("\r\n", "\n")  # 先归一成 LF，防 CRLF 源再替换出 \r\r\n
    bom = dst_raw.startswith(b"\xef\xbb\xbf")
    crlf = dst_raw.count(b"\r\n") > 0 and dst_raw.count(b"\n") == dst_raw.count(b"\r\n")
    t = src_text.replace("\n", "\r\n") if crlf else src_text
    b = t.encode("utf-8")
    return (b"\xef\xbb\xbf" + b) if bom else b


def build_pairs(deploy_root):
    pairs = []
    # 1. orca\agent_adder.py（桌面工具本体）
    src_aa = os.path.join(REPO, "orca", "agent_adder.py")
    dst_aa = os.path.join(deploy_root, "orca", "agent_adder.py")
    if os.path.isfile(dst_aa):
        pairs.append((src_aa, dst_aa))

    # 2. orca-env\ 下历史散装脚本：只更新已经存在的同名 .py，绝不碰数据文件
    for name in ORCA_ENV_NAMES:
        dst = os.path.join(deploy_root, "orca-env", name)
        if os.path.isfile(dst):
            pairs.append((os.path.join(HERE, name), dst))

    # 3. 官方 tools\ 目录若已存在，则同步其中已存在的运维脚本，保持与仓库一致
    for name in TOOLS_EXISTING_NAMES:
        dst = os.path.join(deploy_root, "tools", name)
        if os.path.isfile(dst):
            pairs.append((os.path.join(HERE, name), dst))
    return pairs


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", help="只检查一致性，不写任何文件")
    ap.add_argument("--deploy-root", default=DEFAULT_DEPLOY_ROOT)
    ap.add_argument("--backup-root", default=DEFAULT_BACKUP_ROOT)
    args = ap.parse_args()

    pairs = build_pairs(args.deploy_root)
    diffs = []
    changed = 0
    for src, dst in pairs:
        if not os.path.isfile(src):
            print("SKIP 仓库源文件不存在: " + src)
            continue
        s_raw = open(src, "rb").read()
        d_raw = open(dst, "rb").read()
        same = (_norm_text(s_raw) == _norm_text(d_raw)) if src.endswith(".py") else (s_raw == d_raw)
        if same:
            print("OK   " + dst)
            continue
        diffs.append(dst)
        if args.check:
            print("DIFF " + dst)
            continue
        # 写前先 py 语法自检（内存 compile，不产 __pycache__）
        if src.endswith(".py"):
            compile(s_raw, src, "exec")
        stamp = time.strftime("%Y%m%d-%H%M%S")
        bk_root = os.path.join(args.backup_root, "ops-sync-" + stamp)
        os.makedirs(bk_root, exist_ok=True)
        bk_file = os.path.join(bk_root, dst.replace(":\\", "_").replace("\\", "_"))
        shutil.copy2(dst, bk_file)
        payload = _encode_like(s_raw.decode("utf-8"), d_raw) if src.endswith(".py") else s_raw
        tmp = dst + ".tmp_sync_ops"
        try:
            open(tmp, "wb").write(payload)
            os.replace(tmp, dst)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        changed += 1
        print("SYNC " + dst + "（原件已备份）")

    print("-" * 50)
    if args.check:
        print("CHECK %s：检查 %d 个已存在的线上副本，不一致 %d 个" % (
            "PASS（全部一致）" if not diffs else "FAIL（有漂移）", len(pairs), len(diffs)))
        return 1 if diffs else 0
    print("SYNC DONE：就地更新 %d 个文件（覆盖原件已备份到 %s\\ops-sync-*）" % (changed, args.backup_root))
    return 0


if __name__ == "__main__":
    sys.exit(main())
