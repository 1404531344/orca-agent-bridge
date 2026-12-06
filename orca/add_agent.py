# -*- coding: utf-8 -*-
"""add_agent.py — 把一个 Orca 名单里没有的智能体加进下拉框，并重启 Orca。

每个后加的智能体都是独立的一项：Orca 里还没有别的后加智能体时，它就是第一个；
已有的时候，它接在名单里最后一个的后面。都不依赖豆包。
（要加的正好是豆包、而且它是第一个时，改走 restore_doubao.py 那条路。）

步骤：前置检查 -> （解包副本和 Orca 不一致时重新解包）-> 备份 -> 关 Orca -> inject_agent.py
      -> 语法校验 -> 重打包 -> 修整解包头 -> 校验 asar -> 重启 Orca -> 观察进程与启动错误。
任何一步不过：还原备份、重启 Orca、退出 1。

    python add_agent.py --id myagent --label 我的智能体 --command D:\\path\\myagent.exe
    python add_agent.py ... --home https://example.com --icon icon.png --dry-run   # 只试登记，不改任何东西
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
PWSH = os.environ.get("PWSH") or "pwsh"
RES = os.path.expandvars(r"%LOCALAPPDATA%\Programs\orca\resources")
ASAR = os.path.join(RES, "app.asar")
UNP_OUT = os.path.join(RES, "app.asar.unpacked", "out")
FATAL = os.path.expandvars(r"%APPDATA%\orca\bootstrap-fatal.log")
NODE = os.environ.get("NODE_EXE")
PACKED = os.path.join(HERE, "asar_packed")
REGISTRY = os.path.join(HERE, "custom-agents.json")

# 这两个是仓库自带脚本加进去的，不一定登记在 custom-agents.json 里
KNOWN = {
    "doubao": {"label": "豆包", "home": "https://www.doubao.com"},
    "qwenwork": {"label": "千问办公", "home": "https://qwenwork.cn"},
}

import backups  # noqa: E402  同目录：备份的登记、自动清理、复原


def say(tag, msg):
    print("[%s] %s" % (tag, msg))
    sys.stdout.flush()


def run(label, args, timeout=300):
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    say("运行", "%s  退出码=%s" % (label, r.returncode))
    for line in out.splitlines()[-4:]:
        print("      " + line[:180])
    return r.returncode, out


def read(p):
    with open(p, "r", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        return fh.read()


def syntax_ok(path):
    if not NODE:
        return False, "没有设置 NODE_EXE"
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
                      os.path.join(HERE, "restart-orca.ps1")], timeout=120)


def one(pattern):
    hits = [p for p in glob.glob(pattern) if ".bak-" not in os.path.basename(p)]
    return hits[0] if len(hits) == 1 else None


def chain_of(main_text):
    """Orca 名单里已有的后加智能体，按名单顺序：[id]。没有则 []。"""
    m = re.search(r"var Ubr=\[[\s\S]*?\];", main_text)
    if not m:
        return []
    out = []
    for name in re.findall(r"(\w+AgentSpecOrca)", m.group(0)):
        spec = re.search(re.escape(name) + r"=\{agent:[`\"]([\w\-]+)[`\"]", main_text)
        if spec:
            out.append(spec.group(1))
    return out


def installed_ids():
    """已安装的 Orca（app.asar）里有哪些后加智能体。读不到时返回 None。"""
    try:
        with open(ASAR, "rb") as fh:
            blob = fh.read()
    except OSError:
        return None
    ids = set(KNOWN) | set(load_registry().get("agents", {}))
    return {i for i in ids if (spec_name(i) + "={agent:`" + i + "`").encode() in blob}


def spec_name(agent_id):
    return re.sub(r"[^A-Za-z0-9]", "", agent_id)[:1].upper() + re.sub(r"[^A-Za-z0-9]", "", agent_id)[1:] + "AgentSpecOrca"


def is_registered(main_text, agent_id):
    return re.search(re.escape(spec_name(agent_id)) + r"=\{agent:", main_text) is not None


def load_registry():
    try:
        with open(REGISTRY, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {"agents": {}}


def save_registry(reg, agent_id, info):
    reg.setdefault("agents", {})[agent_id] = info
    with open(REGISTRY, "w", encoding="utf-8") as fh:
        json.dump(reg, fh, ensure_ascii=False, indent=1)


def command_exists(command):
    if os.path.sep in command or "/" in command:
        return os.path.exists(command)
    return shutil.which(command) is not None


def undo(back, agent_id):
    """撤销一次添加：Orca 主程序、解包目录、打包工作副本都还原到备份里的状态，然后重启 Orca。"""
    asar = os.path.join(back, "app.asar")
    if not os.path.exists(asar):
        say("撤销", "备份里没有 app.asar：%s" % back)
        return 2
    subprocess.run([PWSH, "-NoProfile", "-Command",
                    "Get-Process Orca -ErrorAction SilentlyContinue | ForEach-Object { $_.Kill() }; Start-Sleep 4"],
                   capture_output=True, text=True, timeout=60)
    time.sleep(2)
    shutil.copy2(asar, ASAR)
    say("撤销", "已还原 app.asar")
    src = os.path.join(back, "unpacked_out")
    if os.path.isdir(src):
        if os.path.isdir(UNP_OUT):
            shutil.rmtree(UNP_OUT)
        shutil.copytree(src, UNP_OUT)
        say("撤销", "已还原解包目录")
    # 打包工作副本：优先用备份里的；旧备份没存，就用登记时留在每个文件旁边的副本
    packed_back = os.path.join(back, "packed")
    if os.path.isdir(packed_back):
        for root, _d, files in os.walk(packed_back):
            for name in files:
                src = os.path.join(root, name)
                rel = os.path.relpath(src, packed_back)
                os.makedirs(os.path.dirname(os.path.join(PACKED, rel)), exist_ok=True)
                shutil.copy2(src, os.path.join(PACKED, rel))
        say("撤销", "已还原打包工作副本")
    elif agent_id:
        n = 0
        for src in glob.glob(os.path.join(PACKED, "**", "*.bak-agent-%s-*" % agent_id), recursive=True):
            shutil.copy2(src, src[:src.index(".bak-agent-")])
            n += 1
        say("撤销", "已按文件旁的副本还原打包工作副本 %d 个" % n)
    start_orca()
    time.sleep(8)
    say("观察", "Orca 进程数 %d；启动错误记录 %d 条" % (orca_count(), fatal_count()))
    if agent_id:
        reg = load_registry()
        if reg.get("agents", {}).pop(agent_id, None) is not None:
            with open(REGISTRY, "w", encoding="utf-8") as fh:
                json.dump(reg, fh, ensure_ascii=False, indent=1)
            say("撤销", "已从登记表里去掉「%s」" % agent_id)
    say("完成", "已还原为添加前的 Orca。备份目录仍保留：%s" % back)
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--id")
    ap.add_argument("--label", default="")
    ap.add_argument("--command", default="")
    ap.add_argument("--args", default='["--acp"]')
    ap.add_argument("--home", default="")
    ap.add_argument("--icon", default="")
    ap.add_argument("--dry-run", action="store_true", help="只试登记，不备份、不关 Orca、不改文件")
    ap.add_argument("--undo", metavar="备份目录", help="撤销一次添加：还原到这个备份目录的状态")
    ap.add_argument("--undo-id", default="", help="撤销时同时从登记表里去掉的 id")
    a = ap.parse_args()
    if a.undo:
        return undo(a.undo, a.undo_id)
    if not a.id:
        ap.error("添加时需要 --id（加豆包时其余参数可以不填）")

    main_path = one(os.path.join(PACKED, "out", "main", "chunks", "main-startup-*.js"))
    lazy = one(os.path.join(PACKED, "out", "main", "chunks", "main-lazy-misc-*.js"))
    if not main_path or not lazy:
        say("前置", "找不到解包目录里的主进程文件（%s）。需要先解包 Orca（extract_asar.py）。" % PACKED)
        return 2
    # 解包副本必须和已安装的 Orca 一致，否则按旧副本改出来的东西会把 Orca 里已有的智能体弄丢
    have = installed_ids()
    if have is not None and set(chain_of(read(main_path))) != have:
        say("前置", "解包副本和已安装的 Orca 不一致，重新解包。")
        if a.dry_run:
            return 2
        if subprocess.run([sys.executable, os.path.join(HERE, "extract_asar.py")]).returncode != 0:
            say("前置", "重新解包没有成功，Orca 没有被改动。")
            return 2
    text = read(main_path)
    if is_registered(text, a.id):
        say("前置", "「%s」已经在 Orca 名单里，不用重复添加。" % a.id)
        return 0
    chain = chain_of(text)
    if a.id == "doubao":
        a.label, a.command = a.label or KNOWN["doubao"]["label"], a.command or "doubao"
        a.home = a.home or KNOWN["doubao"]["home"]
        a.icon = a.icon or os.path.join(os.path.dirname(HERE), "doubao-agent", "doubao_icon_datauri.txt")
        if not chain:
            # 豆包是第一个：走原来那条已经反复验证过的路（inject_doubao + patch_orca）
            if a.dry_run:
                say("前置", "豆包将是 Orca 里的第一个后加智能体（由 restore_doubao.py 加入）")
                return 0
            return subprocess.run([sys.executable, os.path.join(HERE, "restore_chain.py")]).returncode
    reg = load_registry().get("agents", {})
    chain_info = []
    for i in chain:
        info = dict(KNOWN.get(i, {}), **reg.get(i, {}))
        chain_info.append({"id": i, "label": info.get("label", i), "cmd": info.get("command") or i,
                           "home": info.get("home") or ""})
    say("前置", "名单里已有的后加智能体：%s；「%s」%s" % (
        "、".join(c["label"] for c in chain_info) or "无", a.label,
        "接在「%s」后面" % chain_info[-1]["label"] if chain_info else "将是第一个（不依赖豆包）"))
    if not command_exists(a.command):
        say("前置", "找不到要登记的程序：%s" % a.command)
        return 2
    if not a.dry_run:
        if not NODE:
            say("前置", "没有设置 NODE_EXE（用来做语法校验）")
            return 2
        if os.path.getmtime(ASAR) > os.path.getmtime(main_path) + 60:
            say("前置", "已安装的 Orca 比解包副本新（可能升级过），停止")
            return 2

    cmd = [sys.executable, os.path.join(HERE, "inject_agent.py"), "--chain-json",
           json.dumps(chain_info, ensure_ascii=False),
           "--id", a.id, "--label", a.label,
           "--command", a.command, "--args", a.args, "--home", a.home or "", "--icon", a.icon or "",
           "--packed", PACKED, "--unpacked", UNP_OUT]
    if a.dry_run:
        cmd.append("--dry-run")
        return subprocess.run(cmd).returncode

    back = os.path.join(HERE, "agent-backup-%s" % time.strftime("%Y%m%d-%H%M%S"))
    expected = {"out/preload/index.js"} | {os.path.relpath(p, PACKED).replace("\\", "/") for p in (main_path, lazy)}

    def rollback(reason):
        say("回滚", reason)
        shutil.copy2(os.path.join(back, "app.asar"), ASAR)
        if os.path.isdir(UNP_OUT):
            shutil.rmtree(UNP_OUT)
        shutil.copytree(os.path.join(back, "unpacked_out"), UNP_OUT)
        # 登记是一个文件一个文件写的，失败时打包工作副本可能已经改了一部分，也要还原
        for rel in expected:
            dst = os.path.join(PACKED, rel.replace("/", os.sep))
            shutil.copy2(os.path.join(back, "packed", rel.replace("/", os.sep)), dst)
        say("回滚", "已还原 app.asar、解包目录和打包工作副本")
        start_orca()
        say("回滚", "已还原为添加前的 Orca 并重启；备份目录保留：" + back)
        backups.rotate_async()
        sys.exit(1)

    # 1 备份
    os.makedirs(back)
    shutil.copy2(ASAR, os.path.join(back, "app.asar"))
    shutil.copytree(UNP_OUT, os.path.join(back, "unpacked_out"))
    for rel in expected:  # 打包工作副本也备一份，撤销时才能完整还原
        dst = os.path.join(back, "packed", rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(os.path.join(PACKED, rel.replace("/", os.sep)), dst)
    say("备份", "app.asar、解包目录、打包工作副本已备份 -> %s" % back)
    backups.note(back, "add", "加入「%s」之前" % a.label, a.id)

    # 2 关 Orca
    subprocess.run([PWSH, "-NoProfile", "-Command",
                    "Get-Process Orca -ErrorAction SilentlyContinue | ForEach-Object { $_.Kill() }; Start-Sleep 4"],
                   capture_output=True, text=True, timeout=60)
    time.sleep(2)
    fatal0 = fatal_count()
    say("关闭", "Orca 已关闭；启动错误记录现有 %d 条" % fatal0)

    # 3 登记
    t0 = time.time()
    rc, _ = run("登记 " + a.id, cmd)
    if rc == 0 and a.id == "doubao":
        # 豆包接在别的后面加入时，条目行为的调整和 WorkBuddy 显示名仍由 patch_orca.py 负责（已做过的不重复做）
        rc2, _ = run("调整豆包条目", [sys.executable, os.path.join(HERE, "patch_orca.py"), "--packed-dir", PACKED])
        rc = rc or rc2
    # 新条目要登记上，名单里原有的后加智能体也都要还在
    # （曾经出过把名单末尾的上一个条目换成新条目、导致上一个条目从名单里掉掉的错）
    after = chain_of(read(main_path))
    kept = after == chain + [a.id]
    if rc != 0 or not is_registered(read(main_path), a.id) or not kept:
        rollback("登记未完成（新条目没登记上，或名单变了：%s -> %s）" % (chain, after))

    # 4 校验
    bad = []
    for rel in sorted(expected):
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

    # 5 重打包
    rc, out = run("重打包", [sys.executable, os.path.join(HERE, "repack_asar.py")])
    touched = set()
    if "patched bundles: [" in out:
        touched = {s.strip().strip("'\"") for s in out.split("patched bundles: [", 1)[1].split("]")[0].split(",")}
    say("校验", "重打包实际替换的文件：%s" % sorted(touched))
    if rc != 0 or touched != expected:
        rollback("重打包替换的文件与预期不一致")
    run("修整解包头", [sys.executable, os.path.join(HERE, "fix_unpacked_header.py")])
    rc, out = run("校验 asar", [sys.executable, os.path.join(HERE, "verify_asar.py")])
    if rc != 0 or "integrity hash ok: True" not in out:
        rollback("asar 校验不通过")

    # 6 启动观察
    start_orca()
    time.sleep(8)
    cnt, fatal1 = orca_count(), fatal_count()
    say("观察", "Orca 进程数 %d；启动错误记录 %d -> %d" % (cnt, fatal0, fatal1))
    if cnt == 0 or fatal1 > fatal0:
        rollback("Orca 启动后没有进程或出现新的启动错误")

    save_registry(load_registry(), a.id, {"label": a.label, "home": a.home, "command": a.command,
                                          "args": json.loads(a.args), "icon": a.icon or "",
                                          "added": time.strftime("%Y-%m-%d %H:%M")})
    say("完成", "「%s」已加入 Orca 下拉框。想撤销时在桌面工具「orca智能体增加」里点「复原」。添加前的备份：%s" % (a.label, back))
    backups.rotate_async()
    return 0


if __name__ == "__main__":
    sys.exit(main())
