# -*- coding: utf-8 -*-
"""uninstall_agent.py — 从 Orca 的智能体下拉框里去掉一个后加的智能体，其余的自动重新加入。

Orca 的名单是直接写在程序文件里的，「去掉一个」没有稳妥的改法，所以这里换一种做法：

    1. 把 Orca 现在的状态备份一份（想反悔时在桌面工具的「复原…」里能找回）
    2. 回到原版 Orca（没有任何后加的智能体）
    3. 自动把其余的智能体重新加回来（按原来在名单里的顺序）

每个后加的智能体都是独立的一项：去掉哪一个，其余的照常保留。
每加一个 Orca 会重启一次。任何一步失败都会停下并说明做到哪一步，用「复原…」还原即可。

    python uninstall_agent.py --id qwenwork
"""
import json
import os
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import backups  # noqa: E402

KNOWN = {"doubao": {"label": "豆包", "home": "https://www.doubao.com", "command": "doubao",
                    "args": ["--acp"], "icon": ""},
         "qwenwork": {"label": "千问办公", "home": "https://qwenwork.cn", "command": "qwenwork",
                      "args": ["--acp"],
                      "icon": os.path.join(os.path.dirname(HERE), "qw-office", "qwenwork_icon_datauri.txt")}}


def say(tag, msg):
    print("[%s] %s" % (tag, msg))
    sys.stdout.flush()


def in_orca(agent_id):
    """Orca 的名单里有没有这个智能体。"""
    try:
        with open(backups.ASAR, "rb") as fh:
            blob = fh.read()
    except OSError:
        return False
    name = "".join(ch for ch in agent_id if ch.isalnum())[:1].upper() + \
        "".join(ch for ch in agent_id if ch.isalnum())[1:] + "AgentSpecOrca"
    return name.encode() in blob


def registry():
    try:
        with open(backups.REGISTRY, encoding="utf-8") as fh:
            return (json.load(fh).get("agents") or {})
    except Exception:  # noqa: BLE001
        return {}


def info_of(agent_id):
    reg = dict(registry().get(agent_id) or {})
    icon = reg.pop("icon", "")
    base = dict(KNOWN.get(agent_id, {}))
    base.update({k: v for k, v in reg.items() if v})
    base.setdefault("label", agent_id)
    base.setdefault("command", agent_id)
    base.setdefault("args", ["--acp"])
    base.setdefault("icon", "")
    if not base["icon"]:
        base["icon"] = icon
    return base


def run(label, args):
    print()
    print("==== %s ====" % label)
    sys.stdout.flush()
    rc = subprocess.run(args).returncode
    print("---- %s 结束，退出码 %d ----" % (label, rc))
    sys.stdout.flush()
    return rc


def main():
    if len(sys.argv) < 3 or sys.argv[1] != "--id":
        print(__doc__)
        return 2
    aid = sys.argv[2]
    name = info_of(aid)["label"]
    if not in_orca(aid):
        say("卸载", "「%s」不在 Orca 的下拉框里，不用卸载。" % name)
        return 0
    # 其余还在 Orca 里的后加智能体，按它们在 Orca 名单里的先后顺序（重新加入后下拉框里的顺序不变）
    with open(backups.ASAR, "rb") as fh:
        blob = fh.read()
    def pos(i):
        return blob.find(("AgentSpecOrca={agent:`%s`" % i).encode())
    others = sorted(dict.fromkeys(i for i in list(KNOWN) + list(registry()) if i != aid and in_orca(i)), key=pos)
    minutes = 1 + len(others)
    infos = {i: info_of(i) for i in others}      # 回到原版后登记表会被清空，先把信息记下来
    names = lambda ids: "、".join(infos[i]["label"] for i in ids) or "无"  # noqa: E731
    say("卸载", "将把「%s」从 Orca 的下拉框里去掉。做法：回到原版 Orca，再自动重新加入其余的智能体（%s），它们各自独立、互不影响。"
        % (name, names(others)))
    say("卸载", "Orca 会自动重启 %d 次，大约需要 %d 分钟。请让 Orca 开着，不要手动关闭这个窗口。"
        % (1 + len(others), minutes))

    backups.snapshot("卸载「%s」之前" % name, aid)
    rc = backups.restore_original(with_snapshot=False)
    if rc != 0 or in_orca(aid):
        say("卸载", "回到原版这一步没有成功，已停下。Orca 当前可能不完整，请在桌面工具里用「复原…」还原到「卸载「%s」之前」。" % name)
        return rc or 1

    py = sys.executable
    env = os.environ
    if not env.get("NODE_EXE"):
        import glob
        nodes = glob.glob(os.path.expandvars(r"%USERPROFILE%\.workbuddy\binaries\node\versions\*\node.exe"))
        if nodes:
            os.environ["NODE_EXE"] = sorted(nodes)[-1]
    if not os.environ.get("PWSH"):
        import shutil
        os.environ["PWSH"] = shutil.which("pwsh") or "pwsh"
    for i in others:
        inf = infos[i]
        if i == "doubao":
            more = ["--id", "doubao"]          # 显示名、主页、图标用脚本里的默认值
        else:
            more = ["--id", i, "--label", inf["label"], "--command", inf["command"],
                    "--args", json.dumps(inf["args"], ensure_ascii=False), "--home", inf.get("home") or ""]
            if inf.get("icon") and os.path.exists(inf["icon"]):
                more += ["--icon", inf["icon"]]
        rc = run("重新加入「%s」" % inf["label"], [py, os.path.join(HERE, "add_agent.py")] + more)
        if rc != 0 or not in_orca(i):
            say("卸载", "重新加入「%s」时没有成功，已停下。已经加回去的：%s。"
                "想要全部恢复，请在桌面工具里用「复原…」还原到「卸载「%s」之前」。"
                % (inf["label"], names(others[:others.index(i)]), name))
            return 1

    say("完成", "「%s」已从 Orca 的下拉框里去掉；现在下拉框里的后加智能体：%s。" % (name, names(others)))
    say("完成", "如果又想要它，在桌面工具里选中它，点「加入 / 卸载」即可。")
    backups.rotate_async()
    return 0


if __name__ == "__main__":
    sys.exit(main())
