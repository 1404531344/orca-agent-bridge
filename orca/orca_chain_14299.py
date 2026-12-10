# -*- coding: utf-8 -*-
"""orca_chain_14299.py — 管理 Orca 1.4.299 / 1.4.302 名单里「后加的独立智能体条目」。

每次都是从同一版本的原版副本重新做一份（原版 → 按名单登记 → 重新打包 → 核对 → 换到现用的 Orca），
所以加入、移除、复原走的是同一条路，结果只取决于「名单里要有哪些条目」。

用法：
  python orca_chain_14299.py list                         名单里现在有哪些后加条目、用的是哪份原版副本
  python orca_chain_14299.py add --id doubao [--id qwenwork]
  python orca_chain_14299.py remove --id qwenwork
  python orca_chain_14299.py build --agents doubao,qwenwork,workbuddy    只做出暂存目录，不动现用的 Orca
可选：--command id=启动程序  --label id=显示名  --live <resources 目录>  --pristine <原版 resources 目录>
      --stage <暂存目录>  --no-restart  --dry-run（只列出会怎么做，不改任何东西）

原版副本默认在脚本所在目录下找 pristine_*/…/resources，要求与现用的 Orca 是同一个版本（文件清单一致）。
"""
import argparse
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

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
LIVE_DEFAULT = os.path.expandvars(r"%LOCALAPPDATA%\Programs\orca\resources")
PY = sys.executable
SPEC_RE = re.compile(r"(\w+)AgentSpecOrca=\{agent:`(\w+)`")
# 条目定义所在的打包文件，各版本不同：1.4.299 在 main-startup，1.4.302 在 packed-backend-startup
SPEC_PREFIXES = ("main-startup-", "packed-backend-startup-")
# 「条目表」收尾那一句的写法（压缩后的短名各版本不同，所以用样式来认）
LAYOUT_RE = re.compile(r"\];function [\w$]+\(e\)\{return [\w$]+\.find\(t=>t\.agent===e\)\?\?null\}")


def say(msg):
    print("%s %s" % (time.strftime("%H:%M:%S"), msg))


def run(args):
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (r.stdout or "").strip() + (("\n" + r.stderr.strip()) if r.stderr.strip() else "")
    return r.returncode, out


def unpack(raw):
    head = raw[:16]
    base = 8 + struct.unpack("<I", head[4:8])[0]
    return json.loads(raw[16:16 + struct.unpack("<I", head[12:16])[0]].decode("utf-8")), base


def main_text(raw):
    """包里「条目定义」所在的那个文件的正文。"""
    hdr, base = unpack(raw)
    for name, node in hdr["files"]["out"]["files"]["main"]["files"]["chunks"]["files"].items():
        if name.startswith(SPEC_PREFIXES) and "offset" in node:
            off = base + int(node["offset"])
            text = raw[off:off + int(node["size"])].decode("utf-8")
            if "eachStart:!1,launch" in text:
                return text
    return ""


def layout_ok(raw):
    """现用的 Orca 是不是这一套脚本认得的写法（1.4.299、1.4.302）。"""
    return bool(LAYOUT_RE.search(main_text(raw)))


def tree(raw):
    """asar 的文件清单（不比大小和校验值），用来判断两份程序是不是同一个版本。"""
    out = set()

    def walk(node, prefix):
        for name, sub in node.get("files", {}).items():
            path = prefix + "/" + name
            if "files" in sub:
                walk(sub, path)
            else:
                out.add((path, bool(sub.get("unpacked"))))

    walk(unpack(raw)[0], "")
    return out


def chain_ids(raw):
    seen, order = set(), []
    for name, agent in SPEC_RE.findall(main_text(raw)):
        if agent not in seen:
            seen.add(agent)
            order.append(agent)
    return order


def find_pristine(live_raw, explicit=""):
    if explicit:
        return explicit
    hits = []
    for root in (HERE, os.path.dirname(HERE)):
        for asar in glob.glob(os.path.join(root, "pristine_*", "**", "resources", "app.asar"), recursive=True):
            if tree(open(asar, "rb").read()) == tree(live_raw):
                hits.append(os.path.dirname(asar))
    return hits[0] if hits else ""


def orca_version():
    """已安装的 Orca 版本号（如 1.4.299.0），取不到时返回空。"""
    try:
        import ctypes
        from ctypes import wintypes
        path = os.path.expandvars(r"%LOCALAPPDATA%\Programs\orca\Orca.exe")
        size = ctypes.windll.version.GetFileVersionInfoSizeW(path, None)
        data = ctypes.create_string_buffer(size)
        ctypes.windll.version.GetFileVersionInfoW(path, 0, size, data)
        buf, length = ctypes.c_void_p(), wintypes.UINT()
        ver = ctypes.windll.version.VerQueryValueW
        buf, length = ctypes.c_void_p(), wintypes.UINT()
        ver(data, "\\", ctypes.byref(buf), ctypes.byref(length))
        vals = ctypes.cast(buf, ctypes.POINTER(ctypes.c_uint32))
        return "%d.%d.%d.%d" % (vals[2] >> 16, vals[2] & 0xFFFF, vals[3] >> 16, vals[3] & 0xFFFF)
    except Exception:
        return ""


def keep_pristine(live, current):
    """名单里还没有任何后加条目时，现用的 Orca 就是原版：留一份副本，以后加入、移除都从它重做。"""
    ver = re.sub(r"[.\s]", "", orca_version())
    dst = os.path.join(HERE, "pristine_" + (ver or "unknown"), "resources")
    if current or os.path.exists(os.path.join(dst, "app.asar")):
        return ""
    say("第一次在这个版本上登记：先把现用的 Orca（还没有任何后加条目）留作原版副本 …")
    shutil.copytree(live, dst)
    say("原版副本：%s" % dst)
    return dst


def node_exe():
    return shutil.which("node") or (sorted(glob.glob(os.path.expandvars(
        r"%USERPROFILE%\.workbuddy\binaries\node\versions\*\node.exe"))) or [""])[-1]


CUSTOM = os.path.join(HERE, "custom_agents.json")
BUILTIN = ("doubao", "qwenwork", "workbuddy")


def load_custom():
    """加过的其他条目（如豆包分身）的显示名、启动程序，记在脚本旁边的 custom_agents.json。

    每次加入、移除都是从原版重做一遍，名单里已有的条目也要重新登记；它们的显示名和启动程序
    不在原版里，只能从这里取。没有这份记录的话，加第二个分身时第一个会因为没有图标做不出来。
    """
    try:
        with open(CUSTOM, encoding="utf-8") as fh:
            return json.load(fh) or {}
    except Exception:
        return {}


def save_custom(items):
    with open(CUSTOM, "w", encoding="utf-8") as fh:
        json.dump(items, fh, ensure_ascii=False, indent=1)


def rm_tree(path, tries=6):
    """删掉整个目录。偶尔会有别的程序（杀毒、索引）正好占着里面某个文件，删到一半失败，所以重试几次。"""
    for i in range(tries):
        try:
            shutil.rmtree(path)
            return True
        except OSError as e:
            last = e
            time.sleep(1 + i)
    say("删不掉旧目录 %s：%r" % (path, last))
    return False


def unquote(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


def parse_pairs(items, single=""):
    """「id=值」的列表转成字典。值两头的引号去掉；只加一个条目时，值前面可以不写 id=。"""
    out = {}
    for item in items:
        if "=" in item:
            k, v = item.split("=", 1)
            out[k.strip()] = unquote(v)
        elif single:
            out[single] = unquote(item)
    return out


def fresh_stage(stage):
    """暂存目录每次都要从空的开始。旧目录被别的程序占着删不掉时（12-10 实测：有程序一直开着里面的
    大文件，删了也还在），不卡在这里，换一个带时间的目录名接着做；旧的那个下次运行时再清。"""
    for old in glob.glob(stage + "_[0-9]" * 6):
        rm_tree(old, tries=1)
    if not os.path.isdir(stage):
        return stage
    if rm_tree(stage, tries=3):
        return stage
    alt = "%s_%s" % (stage, time.strftime("%H%M%S"))
    say("旧目录 %s 被别的程序占着，暂时删不掉；这次改用 %s" % (stage, alt))
    return alt


def build(stage, pristine, agents, cmds, labels, dry):
    """原版 → 暂存目录 → 登记 → 重新打包 → 核对。"""
    res = os.path.join(stage, "resources")
    packed = os.path.join(stage, "packed")
    if dry:
        say("演练：会从 %s 复制一份到 %s，再登记 %s" % (pristine, stage, "、".join(agents)))
        return True
    if os.path.isdir(stage) and not rm_tree(stage):
        return False
    shutil.copytree(pristine, res)
    cmd = [PY, os.path.join(HERE, "inject_agent_14299.py"), "--resources", res, "--packed-out", packed,
           "--agents", ",".join(agents)]
    for k, v in cmds.items():
        cmd += ["--command", "%s=%s" % (k, v)]
    for k, v in labels.items():
        cmd += ["--label", "%s=%s" % (k, v)]
    rc, out = run(cmd)
    say(out)
    if rc != 0:
        return False
    rc, out = run([PY, os.path.join(HERE, "repack_asar_14299.py"), "--resources", res, "--packed-out", packed])
    say(out)
    if rc != 0:
        return False
    rc, out = run([PY, os.path.join(HERE, "verify_asar_14299.py"), "--resources", res])
    say("暂存目录核对：" + out.strip().splitlines()[-1])
    if rc != 0:
        return False
    node = node_exe()
    if node:
        files = [os.path.join(dp, f) for dp, _, fs in os.walk(packed) for f in fs if f.endswith(".js")]
        files += [os.path.join(res, r) for r in diff_files(pristine, res) if r.endswith(".js")]
        rc, out = run([PY, os.path.join(HERE, "check_js_syntax.py")] + files)
        say(out.strip().splitlines()[-1])
        if rc != 0:
            say(out)
            return False
    else:
        say("没找到 node.exe，跳过语法检查")
    return True


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def diff_files(a_root, b_root):
    """a、b 两个 resources 目录之间内容不同的文件（相对路径）；a 里没有的文件不算进来。"""
    rels = {"app.asar"} if os.path.isfile(os.path.join(a_root, "app.asar")) else set()
    for sub in ("app.asar.unpacked",):
        base = os.path.join(a_root, sub)
        if os.path.isdir(base):
            for dp, _, fs in os.walk(base):
                for f in fs:
                    rels.add(os.path.relpath(os.path.join(dp, f), a_root))
    out = []
    for rel in rels:
        pa, pb = os.path.join(a_root, rel), os.path.join(b_root, rel)
        if not os.path.isfile(pb) or os.path.getsize(pa) != os.path.getsize(pb) or sha(pa) != sha(pb):
            out.append(rel)
    return sorted(out)


def orca_count():
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Orca.exe"], capture_output=True, text=True,
                         encoding="utf-8", errors="replace").stdout
    return out.lower().count("orca.exe")


def start_orca():
    script = os.path.join(HERE, "restart-orca.ps1")
    if os.path.exists(script):
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    else:
        os.startfile(os.path.expandvars(r"%LOCALAPPDATA%\Programs\orca\Orca.exe"))


def renderer_booted(live):
    """这次启动以后，Orca 的界面有没有加载出来（主进程日志里有「界面已显示」那一条）。

    12-10 实测：登记的文件里有写错的变量名时，Orca 主进程能起来、界面却一直白屏。
    光看「有几个进程」看不出来，要看日志里有没有这一条。
    """
    try:
        p = os.path.join(os.environ.get("APPDATA", ""), "orca", "logs", "main.trace.ndjson")
        with open(p, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 1500000))
            lines = fh.read().decode("utf-8", "replace").splitlines()
        start = max(i for i, x in enumerate(lines) if "main_process_lifecycle_started" in x)
        return any("renderer_bootstrap_rendered" in x for x in lines[start:])
    except Exception:
        return True   # 日志读不到时不误判，按正常处理


def swap(stage, pristine, live, agents, restart, dry):
    res = os.path.join(stage, "resources")
    changed = diff_files(pristine, res)       # 补丁改动或新增的文件
    stale = [r for r in diff_files(pristine, live) if r not in changed]   # 现用目录里与原版不同、新副本里没有的
    plan = ["换上新做的：%s" % r for r in changed] + ["取回原版：%s" % r for r in stale]
    say("要动的文件 %d 个（换新 %d，取回原版 %d）" % (len(plan), len(changed), len(stale)))
    if dry:
        return True
    subprocess.run(["taskkill", "/IM", "Orca.exe", "/F"], capture_output=True)
    for _ in range(20):
        if not orca_count():
            break
        time.sleep(1)
    if orca_count():
        say("关不掉 Orca，停手；什么都没改")
        return False
    backup = os.path.join(HERE, "backup_chain_%s" % time.strftime("%Y%m%d_%H%M%S"))
    try:
        for rel in changed + stale:
            src = os.path.join(live, rel)
            if os.path.isfile(src):
                os.makedirs(os.path.dirname(os.path.join(backup, rel)), exist_ok=True)
                shutil.copy2(src, os.path.join(backup, rel))
        for rel in changed:
            dst = os.path.join(live, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(os.path.join(res, rel), dst)
        for rel in stale:
            shutil.copy2(os.path.join(pristine, rel), os.path.join(live, rel))
        rc, out = run([PY, os.path.join(HERE, "verify_asar_14299.py"), "--resources", live])
        say("现用目录核对：" + out.strip().splitlines()[-1])
        if rc != 0:
            raise RuntimeError("换完以后包头和文件对不上")
    except Exception as e:
        say("出错（%r），把文件换回备份" % (e,))
        for rel in changed + stale:
            src = os.path.join(backup, rel)
            if os.path.isfile(src):
                shutil.copy2(src, os.path.join(live, rel))
            elif os.path.isfile(os.path.join(live, rel)):
                os.remove(os.path.join(live, rel))    # 换之前没有这个文件：删掉它才是换回原样
        if restart:
            start_orca()
        return False
    try:
        sys.path.insert(0, HERE)
        import backups
        backups.note(backup, "add", "调整 Orca 智能体名单（%s）之前" % "、".join(agents), agents[-1] if agents else "")
        backups.rotate_async()
    except Exception as e:
        say("备份记录没有写上（不影响结果）：%r" % (e,))
    say("备份在 %s" % backup)
    if restart:
        say("重启 Orca …")
        start_orca()
        time.sleep(6)
        say("Orca 进程 %d 个" % orca_count())
        for _ in range(8):
            if renderer_booted(live):
                break
            time.sleep(3)
        if not renderer_booted(live):
            say("界面没有加载出来（白屏），把文件换回备份并重启 …")
            for rel in changed + stale:
                src = os.path.join(backup, rel)
                if os.path.isfile(src):
                    shutil.copy2(src, os.path.join(live, rel))
                elif os.path.isfile(os.path.join(live, rel)):
                    os.remove(os.path.join(live, rel))    # 换之前没有这个文件：删掉它才是换回原样
            start_orca()
            say("已换回换之前的文件并重启 Orca；这次登记没有生效")
            return False
    return True


def main():
    ap = argparse.ArgumentParser(description="管理 Orca 1.4.299 / 1.4.302 名单里后加的独立智能体条目")
    ap.add_argument("action", choices=["list", "add", "remove", "build", "rebuild"])
    ap.add_argument("--id", action="append", default=[], help="条目 id，可重复")
    ap.add_argument("--agents", default="", help="build 用：名单全表，逗号分隔")
    ap.add_argument("--command", action="append", default=[], help="id=启动程序")
    ap.add_argument("--label", action="append", default=[], help="id=显示名")
    ap.add_argument("--live", default=LIVE_DEFAULT)
    ap.add_argument("--pristine", default="")
    ap.add_argument("--stage", default=os.path.join(HERE, "stage_chain"))
    ap.add_argument("--no-restart", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--ready", action="store_true", help="暂存目录已经做好（build 通过），不再重做，直接换到现用的 Orca")
    a = ap.parse_args()

    live_raw = open(os.path.join(a.live, "app.asar"), "rb").read()
    current = chain_ids(live_raw)
    pristine = find_pristine(live_raw, a.pristine)
    if a.action == "list":
        say("现用的 Orca %s" % ("写法是 1.4.299 / 1.4.302 这一版，本脚本适用" if layout_ok(live_raw) or current
                                else "写法不是 1.4.299 / 1.4.302 这一版，本脚本不适用"))
        say("名单里的后加条目：%s" % ("、".join(current) or "无"))
        say("同一版本的原版副本：%s" % (pristine or "没找到（把原版 resources 放到脚本目录下的 pristine_<版本>/…/resources）"))
        return 0
    if not layout_ok(live_raw) and not current:
        say("现用的 Orca 写法不是 1.4.299 / 1.4.302 这一版，本脚本不适用；什么都没改")
        return 2
    if a.action == "build":
        agents = [s.strip() for s in a.agents.split(",") if s.strip()]
    else:
        agents = list(current)
        for i in a.id:
            if a.action == "add" and i not in agents:
                agents.append(i)
            if a.action == "remove" and i in agents:
                agents.remove(i)
        if agents == current and a.action != "rebuild":   # rebuild：名单不变，按现在的图标、显示名重做
            say("名单没有变化（%s），不用改" % ("、".join(current) or "无"))
            return 0
    pristine = pristine or keep_pristine(a.live, current)
    if not pristine:
        say("找不到与现用 Orca 同一版本的原版副本，停手；什么都没改")
        return 2
    say("名单：%s → %s" % ("、".join(current) or "无", "、".join(agents) or "无"))
    say("原版副本：%s" % pristine)

    single = a.id[0] if len(a.id) == 1 else ""

    def pairs(items):
        return parse_pairs(items, single)

    # 名单里已有的其他条目（豆包分身等）：显示名、启动程序取上一次记下的，这次命令行给了就用这次的
    saved = load_custom()
    if a.action != "build":
        for i in a.id:
            if i in BUILTIN:
                continue
            if a.action == "remove":
                saved.pop(i, None)
            elif i in agents:
                old = saved.get(i) or {}
                saved[i] = {"label": pairs(a.label).get(i) or old.get("label") or i,
                            "command": pairs(a.command).get(i) or old.get("command") or i}
        if not a.dry_run:
            save_custom(saved)
    cmds = dict((k, v.get("command") or k) for k, v in saved.items())
    cmds.update(pairs(a.command))
    labels = dict((k, v.get("label") or k) for k, v in saved.items())
    labels.update(pairs(a.label))
    if a.dry_run:
        say("演练结束：没有改任何东西。去掉 --dry-run 才会真的做。")
        return 0
    if a.ready:
        say("使用已经做好的暂存目录：%s" % os.path.join(a.stage, "resources"))
    else:
        a.stage = fresh_stage(a.stage)
        if not build(a.stage, pristine, agents, cmds, labels, a.dry_run):
            say("暂存目录没有做好，现用的 Orca 没有被改动")
            return 1
    if a.action == "build":
        say("暂存目录已做好：%s" % os.path.join(a.stage, "resources"))
        return 0
    ok = swap(a.stage, pristine, a.live, agents, not a.no_restart, a.dry_run)
    if ok:
        say("=== 完成：名单里现在是 %s ===" % ("、".join(agents) or "无"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
