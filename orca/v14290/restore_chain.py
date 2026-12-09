# -*- coding: utf-8 -*-
"""restore_chain.py — 把 Orca 恢复到「有豆包」的状态；需要的话再把新智能体接在豆包后面。

给桌面工具「orca智能体增加」用。Orca 里还没有豆包时要做三步，这里串成一次：

    1. 工作副本不对就重新解包（没有工作副本、工作副本里已经有豆包、
       或者已安装的 Orca 比工作副本新）
    2. restore_doubao.py   注入豆包、校验、重打包、重启 Orca（失败自动还原）
       （Orca 里已经有别的后加智能体时，改由 add_agent.py 把豆包接在它们后面加入）
    3. add_agent.py <参数> 把新智能体登记进 Orca（不带参数时跳过这一步）

Orca 里已经有豆包时，只做第 3 步。每个后加的智能体都是独立的一项，不依赖豆包。

    python restore_chain.py                          # 只恢复豆包
    python restore_chain.py --id myagent --label 我的智能体 --command myagent.exe
"""
import glob
import os
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.expandvars(r"%LOCALAPPDATA%\Programs\orca\resources")
ASAR = os.path.join(RES, "app.asar")
PACKED = os.path.join(HERE, "asar_packed")
DOUBAO = b"DoubaoAgentSpecOrca="


def doubao_installed():
    """已安装的 Orca 里有没有豆包条目。"""
    try:
        with open(ASAR, "rb") as fh:
            return DOUBAO in fh.read()
    except OSError:
        return False


def customs_installed():
    """已安装的 Orca 里有没有豆包以外的后加智能体。"""
    try:
        with open(ASAR, "rb") as fh:
            return b"AgentSpecOrca={agent:`" in fh.read().replace(b"DoubaoAgentSpecOrca={agent:`", b"")
    except OSError:
        return False


def packed_state():
    """工作副本（asar_packed）能不能直接拿来注入豆包。返回 (可用, 原因)。"""
    hits = [p for p in glob.glob(os.path.join(PACKED, "out", "main", "chunks", "main-startup-*.js"))
            if ".bak-" not in os.path.basename(p)]
    if not hits:
        return False, "还没有工作副本，需要先解包"
    main = hits[0]
    with open(main, "rb") as fh:
        if DOUBAO in fh.read():
            return False, "工作副本里已经有豆包条目，需要重新解包"
    if os.path.getmtime(ASAR) > os.path.getmtime(main) + 60:
        return False, "已安装的 Orca 比工作副本新，需要重新解包"
    return True, ""


def run(label, args):
    print()
    print("==== %s ====" % label)
    sys.stdout.flush()
    rc = subprocess.run(args).returncode
    print("---- %s 结束，退出码 %d ----" % (label, rc))
    sys.stdout.flush()
    return rc


def main():
    env = os.environ
    if not env.get("NODE_EXE"):
        nodes = glob.glob(os.path.expandvars(r"%USERPROFILE%\.workbuddy\binaries\node\versions\*\node.exe"))
        if nodes:
            os.environ["NODE_EXE"] = sorted(nodes)[-1]
    if not os.environ.get("PWSH"):
        import shutil
        os.environ["PWSH"] = shutil.which("pwsh") or "pwsh"
    py = sys.executable
    tool = lambda name: os.path.join(HERE, name)  # noqa: E731

    if not doubao_installed():
        if customs_installed():
            # Orca 里已经有别的后加智能体：豆包接在它们后面加入即可，它们各管各的
            if run("加入豆包", [py, tool("add_agent.py"), "--id", "doubao"]):
                print("[失败] 加入豆包没有成功。")
                return 1
            print("[完成] 豆包已在 Orca 里。")
        else:
            ok, why = packed_state()
            if not ok:
                print("[解包] %s" % why)
                if run("重新解包", [py, tool("extract_asar.py")]) != 0:
                    print("[失败] 解包没有成功，Orca 没有被改动。")
                    return 2
            rc = run("恢复豆包", [py, tool("restore_doubao.py")])
            if rc != 0:
                print("[失败] 恢复豆包没有成功（退出码 %d）。" % rc)
                return rc
            print("[完成] 豆包已在 Orca 里。")
    elif not sys.argv[1:]:
        print("Orca 里已经有豆包，不需要恢复。")

    if sys.argv[1:]:
        return run("加入新智能体", [py, tool("add_agent.py")] + sys.argv[1:])
    return 0


if __name__ == "__main__":
    sys.exit(main())
