# -*- coding: utf-8 -*-
r"""千问办公、WorkBuddy 两座桥的部署与一致性检查（只认参数，绝不裸跑）。

默认部署目标（固定 2 座应用，不是豆包分身）：
  - D:\Tools\qw-office\（qwenwork/qw_acp.py + bridge/*.py）
  - D:\Tools\wb-agent\ （workbuddy/wb_acp.py + bridge/*.py）

用法：
  python -X utf8 tools\deploy_other_two.py          # 部署：先备份（每文件保留最近 2 份）、原子写、内存 compile 校验，不产 __pycache__
  python -X utf8 tools\deploy_other_two.py --check  # 只读：只比对打印一致/不一致，绝不写任何文件；有漂移返回退出码 1
可选：--repo-root 指定仓库根（默认同脚本所在仓库根）；--deploy-root 改两座桥的父目录（默认 D:\Tools）。
豆包三处不归这里管，用 tools\deploy_doubao.py。
"""
import argparse
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REPO = os.path.dirname(HERE)
DEFAULT_DEPLOY_ROOT = r"D:\Tools"
REL_JOBS = [("qwenwork/qw_acp.py", "qw-office"), ("workbuddy/wb_acp.py", "wb-agent")]
KEEP_BAKS = 2


def _expected_bytes(src_bytes, have):
    text = src_bytes.replace(b"\r\n", b"\n")
    if have is not None and b"\r\n" in have:
        text = text.replace(b"\n", b"\r\n")
    return text


def _prune_baks(dst, keep=KEEP_BAKS):
    folder = os.path.dirname(dst)
    prefix = os.path.basename(dst) + ".bak-deploy-"
    if not os.path.isdir(folder):
        return
    baks = sorted(f for f in os.listdir(folder) if f.startswith(prefix))
    for old in baks[:-keep]:
        try:
            os.remove(os.path.join(folder, old))
        except OSError:
            pass


def put(src_path, dst, allow_new, check=False):
    """处理单个文件，返回 '一致' / '不一致' / '跳过' / '已更新' / '失败'。"""
    src_bytes = open(src_path, "rb").read()
    # 源文件先内存编译校验（不生成 __pycache__），坏代码绝不到线上
    compile(src_bytes, src_path, "exec")
    have = open(dst, "rb").read() if os.path.exists(dst) else None
    want = _expected_bytes(src_bytes, have)
    if have == want:
        print("一致    " + dst, flush=True)
        return "一致"
    if have is None and not allow_new:
        print("跳过    %s：原文件不存在（只部署已安装的桥）" % dst, flush=True)
        return "跳过"
    if check:
        print("不一致  " + dst + ("（线上不存在）" if have is None else "（与仓库有差异）"), flush=True)
        return "不一致"

    if have is not None:
        bak = dst + ".bak-deploy-" + time.strftime("%Y%m%d-%H%M%S")
        shutil.copy2(dst, bak)
        print("已更新  %s（备份 %s）" % (dst, os.path.basename(bak)), flush=True)
    else:
        print("已新增  %s（新文件，无备份）" % dst, flush=True)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + ".tmp_deploy_%d" % os.getpid()
    try:
        with open(tmp, "wb") as fh:
            fh.write(want)
        os.replace(tmp, dst)
        # 写后再内存编译一次落盘字节确认
        compile(open(dst, "rb").read(), dst, "exec")
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    _prune_baks(dst, KEEP_BAKS)
    return "已更新"


def run_deploy(repo_root, deploy_root, check=False):
    root_bridge = os.path.join(repo_root, "bridge")
    bridge_names = sorted(n for n in os.listdir(root_bridge) if n.endswith(".py") and not n.startswith("."))
    stats = {"不一致": 0, "失败": 0}
    for rel, app_dir in REL_JOBS:
        app_root = os.path.join(deploy_root, app_dir)
        dst_acp = os.path.join(app_root, os.path.basename(rel))
        if not os.path.exists(dst_acp):
            print("跳过    %s：未安装 %s（主桥文件不存在，整组跳过）" % (app_root, app_dir), flush=True)
            continue
        jobs = [(os.path.join(repo_root, rel.replace("/", os.sep)), dst_acp, False)]
        for name in bridge_names:
            jobs.append((os.path.join(root_bridge, name), os.path.join(app_root, "bridge", name), True))
        for src, dst, allow_new in jobs:
            if not os.path.exists(src):
                print("不一致  %s（仓库源文件缺失）" % src, flush=True)
                stats["不一致"] += 1
                continue
            try:
                r = put(src, dst, allow_new=allow_new, check=check)
                if r in ("不一致", "失败"):
                    stats["不一致"] += 1
            except Exception as e:
                print("失败    %s：%s" % (dst, e), flush=True)
                stats["失败"] += 1
    if check:
        print("CHECK FAIL：不一致 %d 处" % stats["不一致"] if (stats["不一致"] or stats["失败"]) else "各处都和仓库源码一致", flush=True)
        return 1 if (stats["不一致"] or stats["失败"]) else 0
    print("完成" + ("（有失败项）" if stats["失败"] else ""), flush=True)
    return 1 if stats["失败"] else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="部署/只读核对千问办公与 WorkBuddy 两座桥")
    ap.add_argument("--check", action="store_true", help="只读一致性检查，不修改任何文件；有差异返回退出码 1")
    ap.add_argument("--repo-root", default=DEFAULT_REPO, help="仓库根目录（默认本脚本所在仓库）")
    ap.add_argument("--deploy-root", default=DEFAULT_DEPLOY_ROOT, help="桥应用父目录（默认 D:\\Tools）")
    args = ap.parse_args(argv)
    return run_deploy(args.repo_root, args.deploy_root, check=args.check)


if __name__ == "__main__":
    sys.exit(main())
