# -*- coding: utf-8 -*-
"""agent_adder.py —「orca智能体增加」桌面工具。

双击桌面上的「orca智能体增加」：表格里是豆包、WorkBuddy、千问办公三项，显示各自在不在 Orca 里。
要加别的程序，点「添加其他程序…」填路径再扫描；「创建豆包分身…」也在里面。
列表里只列 Orca 原本没有的智能体；Orca 自带的（Claude、Codex、DeepSeek 等）不列。

  * 豆包 / WorkBuddy / 千问办公：检查桥接是否就绪；不在 Orca 下拉框里时可以一键加入。
  * 别的程序：试一下它是否支持 ACP 协议（Orca 和智能体对话用的协议）。
    支持的话可以一键加入 Orca 的智能体下拉框（会先备份，Orca 自动重启；出问题自动还原）。
  * 「复原…」：每次加入之前都会自动留一份备份（每类只保留最近 2 份，旧的后台自动清理）。
    选中一份，Orca 就还原成那次操作之前的状态；「回到原版 Orca」则一次去掉所有后加的智能体。
  * 选中一个已经在 Orca 里的后加智能体（豆包、千问办公等），可以把它单独卸载，其余的不受影响。

命令行（不开窗口）：
    python agent_adder.py --scan              扫描全部
    python agent_adder.py --scan <路径>       只扫描指定路径
    python agent_adder.py --health           自检（只读，含应用连通；加 --ops 再带定时任务/多余桥/活堆积），一个应用一行
    python agent_adder.py --health --detail  自检明细（排障用）
"""
import argparse
import ctypes
import glob
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
APPDATA = os.environ.get("APPDATA", os.path.expanduser("~/AppData/Roaming"))
LOCALAPPDATA = os.environ.get("LOCALAPPDATA", os.path.expanduser("~/AppData/Local"))
NPM_DIR = os.path.join(APPDATA, "npm")
ORCA_ASAR = os.path.join(LOCALAPPDATA, "Programs", "orca", "resources", "app.asar")

# 桥接接入的智能体：id、显示名、启动命令、主页、图标文件（没有就用通用图标）
_QW_ICON = os.path.join(os.path.dirname(HERE), "qw-office", "qwenwork_icon_datauri.txt")
BRIDGED = {
    "doubao": ("豆包", "doubao", "https://www.doubao.com", None),
    "qwenwork": ("千问办公", "qwenwork", "https://qwenwork.cn",
                 _QW_ICON if os.path.exists(_QW_ICON) else os.path.join(HERE, "..", "qwenwork",
                                                                       "qwenwork_icon_datauri.txt")),
    "workbuddy": ("WorkBuddy", "workbuddy", "", None),
}

# 扫描别的程序时用的启动参数：绝大多数智能体都是用 --acp 进入「和 Orca 对话」的模式，
# 所以窗口里不再让用户填，这里固定用默认值。
DEFAULT_ARGS = ("--acp",)


def log(msg):
    if sys.stdout:
        print(msg)


# ---------------------------------------------------------------- 扫描

def _read_asar():
    try:
        with open(ORCA_ASAR, "rb") as fh:
            return fh.read()
    except OSError:
        return b""


def _row(aid, name, state, note, action=None, pkg=None, **extra):
    row = {"id": aid, "name": name, "state": state, "note": note, "action": action, "pkg": pkg}
    row.update(extra)
    return row


_ASAR_CACHE = None


def _asar_data():
    """app.asar 的内容。文件很大，Orca 没换过就沿用上一次读到的。"""
    global _ASAR_CACHE
    try:
        st = os.stat(ORCA_ASAR)
    except OSError:
        return b""
    stamp = (st.st_mtime, st.st_size)
    if _ASAR_CACHE is None or _ASAR_CACHE[0] != stamp:
        _ASAR_CACHE = (stamp, _read_asar())
    return _ASAR_CACHE[1]


def in_orca(agent_id):
    """Orca 的名单里有没有这个智能体（名单写在 Orca 主程序 app.asar 里）。"""
    spec = agent_id[:1].upper() + agent_id[1:] + "AgentSpecOrca="
    return spec.encode() in _asar_data()


def scan_doubao():
    shim = os.path.join(NPM_DIR, "doubao.exe")
    if not in_orca("doubao"):
        return _row("doubao", "豆包", "不在 Orca 里",
                    "可以加入 Orca 的智能体下拉框（会自动备份并重启 Orca）", action="add", agent="doubao")
    if not os.path.exists(shim):
        return _row("doubao", "豆包", "缺少桥接", "运行仓库里的 install.cmd 重新安装桥接")
    return _row("doubao", "豆包", "已在 Orca 里", shim, action="uninstall")


def scan_workbuddy():
    shim = os.path.join(NPM_DIR, "workbuddy.exe")
    if in_orca("workbuddy"):
        if os.path.exists(shim):
            return _row("workbuddy", "WorkBuddy", "已在 Orca 里（独立条目）", shim, action="uninstall")
    elif is_14299() and os.path.exists(shim):
        # 1.4.299：WorkBuddy 是自己的独立条目，不占 CodeBuddy 的位置
        return _row("workbuddy", "WorkBuddy", "不在 Orca 里",
                    "可以加入 Orca 的智能体下拉框（会自动备份并重启 Orca）", action="add", agent="workbuddy")
    ok = all(os.path.exists(os.path.join(NPM_DIR, n)) for n in ("codebuddy.exe", "codebuddy.cmd"))
    if ok:
        return _row("workbuddy", "WorkBuddy", "已就绪", os.path.join(NPM_DIR, "codebuddy.exe"))
    return _row("workbuddy", "WorkBuddy", "缺少桥接", "运行仓库里的 install.cmd 重新安装桥接")


def scan_qwenwork():
    shims = [os.path.join(NPM_DIR, n) for n in ("qwenwork.exe", "qwenwork.cmd")]
    if not in_orca("qwenwork"):
        return _row("qwenwork", "千问办公", "不在 Orca 里",
                    "可以加入 Orca 的智能体下拉框（会自动备份并重启 Orca）", action="add", agent="qwenwork")
    if not all(os.path.exists(p) for p in shims):
        return _row("qwenwork", "千问办公", "缺少桥接",
                    "缺少 %s；按仓库 qwenwork 目录里的 qwenwork_shim.cs 重新编译垫片" % shims[0])
    return _row("qwenwork", "千问办公", "已在 Orca 里", shims[0], action="uninstall")


def agent_id_from(path):
    """用文件名推一个 id：Orca 的名单里它被直接当作代码里的名字用，只能有小写字母、数字、下划线。"""
    stem = re.sub(r"[^a-z0-9_]", "", os.path.splitext(os.path.basename(path))[0].lower())
    return ("agent" + stem) if stem[:1].isdigit() else stem


def launch_spec(path, args):
    """Orca 启动这个程序时要用的 (命令, 参数)。.cmd / .bat 不能直接启动，要经过 cmd /c。"""
    if path.lower().endswith((".cmd", ".bat")):
        return "cmd", ["/c", os.path.abspath(path)] + list(args or [])
    return os.path.abspath(path), list(args or [])


def probe_acp(path, args=("--acp",), timeout=15):
    """启动 <路径> <参数>，发一条 initialize，看它是否按 ACP 协议回话。
    返回 (是否支持, 说明, 对方自称的名字)。"""
    command, argv = launch_spec(path, args)
    try:
        p = subprocess.Popen([command] + argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL)
    except OSError as e:
        return False, "启动失败：%s" % e.strerror, ""
    out = queue.Queue()

    def reader():
        try:
            for line in p.stdout:
                out.put(line)
        except Exception:
            pass

    threading.Thread(target=reader, daemon=True).start()
    try:
        req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                          "params": {"protocolVersion": 1, "clientCapabilities": {}}}) + "\n"
        p.stdin.write(req.encode("utf-8"))
        p.stdin.flush()
    except OSError:
        pass
    deadline = time.time() + timeout
    reply = b""
    while time.time() < deadline:
        try:
            line = out.get(timeout=0.3)
        except queue.Empty:
            if p.poll() is not None:
                break
            continue
        reply += line
        try:
            obj = json.loads(line.decode("utf-8", "replace"))
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("id") == 1:
            p.kill()
            agent = (obj.get("result") or {}).get("agentCapabilities") or {}
            name = (agent.get("name") or "").strip()
            return True, "握手成功，对方自称「%s」" % (name or os.path.basename(path)), name
    p.kill()
    if reply.strip():
        return False, "有回话，但不是 ACP 协议：%s" % reply[:80].decode("utf-8", "replace").strip(), ""
    return False, "15 秒内没有按 ACP 协议回话，不是可用的智能体程序", ""


def scan_custom(path, args=DEFAULT_ARGS, label=""):
    ok, note, agent_name = probe_acp(path, args)
    aid = agent_id_from(path)
    if not ok:
        return _row("custom", os.path.basename(path), "无法识别", note)
    shown = label or agent_name or os.path.splitext(os.path.basename(path))[0]
    if in_orca(aid):
        return _row(aid, shown, "已在 Orca 里", note, action="uninstall")
    if not re.match(r"^[a-z][a-z0-9_]{1,31}$", aid):
        return _row(aid, shown, "支持 ACP", note + "；文件名推不出可用的 id（需要小写字母开头的英文文件名），请改个文件名再扫描")
    return _row(aid, shown, "支持 ACP，未加入 Orca", note + "；可以加入 Orca 的智能体下拉框",
                action="add", agent=aid, label=shown, command=path, args=list(args))


def scan_clones():
    """已创建的豆包分身，每个一行。它们各有自己的窗口和桥，加入 Orca 以后和主豆包互不排队。"""
    try:
        import clone_doubao as cd
        items = cd.load_clones()
    except Exception:
        return []
    rows = []
    for c in items:
        aid, name = c.get("agent") or "", c.get("name") or ""
        if not re.match(r"^[a-z][a-z0-9_]{1,31}$", aid):
            continue
        shown = "%s（豆包分身）" % name
        acp = os.path.join(c.get("bridge") or "", "doubao_acp.py")
        if not os.path.exists(acp):
            rows.append(_row(aid, shown, "分身文件不全",
                             "找不到这个分身自己的桥：%s。用不上了就把它删掉" % acp))
        elif in_orca(aid):
            rows.append(_row(aid, shown, "已在 Orca 里", aid, action="uninstall", clone=True))
        else:
            rows.append(_row(aid, shown, "不在 Orca 里",
                             "选中它，点「加入」（Orca 会自动重启）", action="add", agent=aid, clone=True))
    return rows


def scan_all(path=None, args=DEFAULT_ARGS, label=""):
    if path and os.path.exists(path):
        stem = os.path.splitext(os.path.basename(path))[0].lower()
        if stem in ("doubao", "豆包"):
            return [scan_doubao()]
        if stem in ("workbuddy", "codebuddy"):
            return [scan_workbuddy()]
        if stem in ("qwenwork", "千问办公"):
            return [scan_qwenwork()]
        return [scan_custom(path, args, label)]
    # 只列 Orca 原本没有的；Orca 自带的（Claude、Codex、DeepSeek 等）不列
    return [scan_doubao(), scan_workbuddy(), scan_qwenwork()] + scan_clones()


# ---------------------------------------------------------------- 动作

def _open_console(title, command, env=None):
    """开一个看得见的命令行窗口执行 command，结束后窗口保留，方便看输出。

    命令要作为一整条文字交给命令行，并且在外面再包一层引号：命令行会去掉最外层的
    首尾两个引号，里面的引号保持原样。如果拆成几段分别传入，带引号的命令会启动不了。
    """
    subprocess.Popen('cmd /c start "%s" cmd /k "%s"' % (title, command), env=env,
                     cwd=HERE, creationflags=subprocess.CREATE_NEW_CONSOLE)


def _tool_env():
    """运行登记脚本需要的环境：node 用来做语法校验。"""
    env = dict(os.environ)
    if not env.get("NODE_EXE"):
        hits = glob.glob(os.path.expandvars(r"%USERPROFILE%\.workbuddy\binaries\node\versions\*\node.exe"))
        if not hits:
            return None, "找不到 node.exe，无法重新打包 Orca。"
        env["NODE_EXE"] = sorted(hits)[-1]
    env.setdefault("PWSH", shutil.which("pwsh") or "pwsh")
    return env, ""


def run_orca_tool(title, script, more=()):
    """在新的命令行窗口里运行一个会修改 Orca 的脚本。"""
    path = os.path.join(HERE, script)
    if not os.path.exists(path):
        return False, "找不到 %s" % path
    env, msg = _tool_env()
    if not env:
        return False, msg
    py = sys.executable.replace("pythonw.exe", "python.exe")
    _open_console(title, '"%s" "%s" %s' % (py, path, " ".join(more)), env)
    return True, ""


def is_14299():
    """现用的 Orca 是不是 1.4.299 / 1.4.302 这一版的写法（智能体条目登记位置变了，要走另一套脚本）。"""
    global _LAYOUT
    if _LAYOUT is None:
        try:
            out = subprocess.run([sys.executable.replace("pythonw.exe", "python.exe"),
                                  os.path.join(HERE, "orca_chain_14299.py"), "list"],
                                 capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                                  creationflags=NO_WINDOW).stdout
            _LAYOUT = "写法是 1.4.299 / 1.4.302 这一版，本脚本适用" in out
        except Exception:
            _LAYOUT = False
    return _LAYOUT


_LAYOUT = None


def add_to_orca(agent_id, label, command, args, home="", icon=""):
    if is_14299():
        # 1.4.299：从同一版本的原版副本重做一份，名单 = 已有的 + 这一个；会自动备份并重启 Orca
        more = ["add", "--id", json.dumps(agent_id)]
        other = agent_id not in BRIDGED
        if other:
            more += ["--label", "%s=%s" % (agent_id, label), "--command", "%s=%s" % (agent_id, command)]
        if other and not icon and not agent_id.startswith("doubao"):
            return False, "现在的 Orca（1.4.299 / 1.4.302）还不能从这里加别的程序，目前只能加豆包、WorkBuddy、千问办公和豆包分身"
        return run_orca_tool("把「%s」加入 Orca" % label, "orca_chain_14299.py", more)
    # 参数是 JSON 数组。经过 cmd 再到 python，双引号会被吃掉一层，所以写成 \" 形式
    more = ["--id", json.dumps(agent_id), "--label", json.dumps(label, ensure_ascii=False),
            "--command", json.dumps(command),
            "--args", '"%s"' % json.dumps(list(args), ensure_ascii=False).replace('"', '\\"')]
    if home:
        more += ["--home", home]
    if icon and os.path.exists(icon):
        more += ["--icon", '"%s"' % icon]
    # 每个智能体都是独立加入的：Orca 里有没有别的后加智能体都可以
    return run_orca_tool("把「%s」加入 Orca" % label, "add_agent.py", more)


def uninstall(agent_id, name):
    if is_14299():
        return run_orca_tool("卸载「%s」" % name, "orca_chain_14299.py", ["remove", "--id", json.dumps(agent_id)])
    return run_orca_tool("卸载「%s」" % name, "uninstall_agent.py", ["--id", json.dumps(agent_id)])


def do_action(row):
    if row["action"] == "uninstall":
        return uninstall(row["id"], row["name"])
    if row["action"] == "add":
        agent = row.get("agent")
        if agent in BRIDGED:  # 桥接接入的：参数是固定的
            label, command, home, icon = BRIDGED[agent]
            return add_to_orca(agent, label, command, list(DEFAULT_ARGS), home, icon)
        if row.get("clone"):
            # 豆包分身：先确认它有自己的启动程序（<分身 id>.exe），再按名字加进 Orca
            import clone_doubao as cd
            ent = next((c for c in cd.load_clones() if c.get("agent") == agent), {})
            ok, msg = cd.ensure_shim(agent, ent.get("bridge") or "")
            if not ok:
                return False, msg
            return add_to_orca(agent, row.get("label") or row["name"], agent, list(DEFAULT_ARGS))
        return add_to_orca(agent, row.get("label") or agent, row["command"], row["args"])
    return False, "这一项没有可执行的操作"


def do_action_many(rows):
    """一次处理选中的几项（都是「加入」，或都是「卸载」）。

    Orca 1.4.299 / 1.4.302 上，加入或卸载几个都是改一次名单、重启一次 Orca，比一个一个来快得多。
    更早的版本只能一个一个来，这里按顺序做。
    """
    rows = [r for r in rows if r.get("action") in ("add", "uninstall")]
    if not rows:
        return False, "选中的这几项现在没有可做的操作"
    if len(rows) == 1:
        return do_action(rows[0])
    if not is_14299():
        for r in rows:
            ok, msg = do_action(r)
            if not ok:
                return False, msg
        return True, ""
    import clone_doubao as cd
    if rows[0]["action"] == "add":
        # 豆包分身：先确认它有自己的启动程序（<分身 id>.exe）
        for r in rows:
            if r.get("clone"):
                ent = next((c for c in cd.load_clones() if c.get("agent") == r.get("agent")), {})
                ok, msg = cd.ensure_shim(r.get("agent") or "", ent.get("bridge") or "")
                if not ok:
                    return False, msg
        more = ["add"]
        for r in rows:
            more += ["--id", json.dumps(r["id"])]
            if r["id"] not in BRIDGED:
                label = r.get("label") or r["name"]
                command = r.get("agent") if r.get("clone") else r["command"]
                more += ["--label", "%s=%s" % (r["id"], label), "--command", "%s=%s" % (r["id"], command)]
        return run_orca_tool("把 %d 个加入 Orca" % len(rows), "orca_chain_14299.py", more)
    more = ["remove"]
    for r in rows:
        more += ["--id", json.dumps(r["id"])]
    return run_orca_tool("卸载 %d 个" % len(rows), "orca_chain_14299.py", more)


def _safe_to_wipe(path):
    """彻底删除前的一道保险：只删足够深的具体目录，不碰盘符根目录、用户目录、桌面和本工具所在的地方。"""
    try:
        p = os.path.normcase(os.path.abspath(path))
    except Exception:
        return False
    if not os.path.isabs(path) or len(p) < 12 or p == os.path.normcase(os.path.abspath(os.sep)):
        return False
    desktop = os.path.expanduser("~/Desktop")
    try:
        import clone_doubao as _cd
        desktop = _cd.DESKTOP or desktop
    except Exception:
        pass
    for keep in (os.path.expanduser("~"), desktop, HERE):
        if os.path.normcase(os.path.abspath(keep)) == p:
            return False
    return not os.path.normcase(os.path.abspath(HERE)).startswith(p)


def _wipe_dir(path, log=print):
    """彻底删除一个目录，偶尔有程序占着里面的文件，所以重试几次。"""
    if not path or not os.path.isdir(path):
        return True
    for i in range(4):
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.exists(path):
            log("已彻底删除：%s" % path)
            return True
        time.sleep(1 + i)
    log("没删干净（可能还有程序占着），可以稍后手动删除：%s" % path)
    return False


def remove_clone(entry, wipe=False, log=print):
    """删一个豆包分身（「豆包分身」窗口里的「删除选中的分身」用）。

    做的事：关掉它的豆包窗口和桥 → 加进过 Orca 的从 Orca 里移除（Orca 会重启）→
    移走桌面快捷方式 → 从分身列表里去掉。
    wipe=False：数据目录改名封存，没有真删，以后还能找回；
    wipe=True：数据目录和它自己的那套桥彻底删除。
    返回：删除前它在不在 Orca 里。
    """
    import clone_doubao as cd
    if not entry.get("agent"):
        # 传进来的是创建时的返回结果（里面没有 id）：按数据目录在登记表里找回那一条
        found = next((c for c in cd.load_clones()
                      if entry.get("user_data") and c.get("user_data") == entry.get("user_data")), None)
        if found:
            entry = found
    aid = entry.get("agent") or ""
    was_in = bool(in_orca(aid)) if aid else False
    name = entry.get("name") or aid
    cd.delete_clone(entry, not wipe, log)
    if wipe:
        for d in (entry.get("user_data") or "", entry.get("bridge") or ""):
            if d and _safe_to_wipe(d):
                _wipe_dir(d, log)
            elif d:
                log("这个路径不像分身自己的目录，没有删：%s" % d)
    # 启动脚本；分身文件夹空了就一并去掉（里面还有东西就留着）
    target = os.path.dirname(entry.get("user_data") or "")
    if target and os.path.isdir(target):
        starter = os.path.join(target, "启动%s.bat" % name)
        try:
            if os.path.exists(starter):
                os.remove(starter)
        except OSError:
            pass
        try:
            if not os.listdir(target):
                os.rmdir(target)
        except OSError:
            pass
    return was_in


# ---------------------------------------------------------------- 体检（只读）
# 「加入 / 卸载」之后自动跑一遍，窗口里就能看到结果，用户不用再去敲 bridge-doctor.ps1
# 或 orca_send.py --probe。这里只读：不启停任何进程、不改任何文件。
# 身份这一项只能「验证 + 告知」——agent 自己的 shell 不在桥的进程树里（WO-49 已证），
# 环境变量不继承，所以发消息必须由 bot 在调用时注入（orca_send.py），工具替不了。

HEALTH_MINUTES = 10
# (orca_send 的 --bridge 取值, 显示名, 脚本名, 调试端口, 部署目录候选名)
BRIDGES = (
    ("doubao", "豆包", "doubao_acp.py", 9222, ("doubao-agent", "doubao")),
    ("qwen", "千问办公", "qw_acp.py", 9225, ("qw-office", "qwenwork")),
    ("wb", "WorkBuddy", "wb_acp.py", 9223, ("wb-agent", "workbuddy")),
)
LOG_BAD = re.compile(r"Traceback|ERROR|FAILED|异常|失败|not found")
LOG_TS = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")


def _deploy_root():
    return os.environ.get("ORCA_BRIDGE_DEPLOY_ROOT") or os.path.dirname(HERE)


def _bridge_proc(script, home=""):
    """带 --acp 跑着的桥进程。返回 (pid, 起始时间, 脚本完整路径, env) 或 None。

    给了 home（这支桥自己的部署目录）就只认脚本在 home 下面的进程。豆包分身的桥和主豆包的桥
    同名（都叫 doubao_acp.py），不按路径区分的话，分身的桥会被算到主豆包头上，连带窗口锁、
    身份、日志都查到分身那边去。
    """
    try:
        import psutil
    except ImportError:
        return None
    home = os.path.normcase(os.path.abspath(home)) if home else ""
    best = None
    for p in psutil.process_iter(["pid", "cmdline", "create_time"]):
        try:
            argv = p.info.get("cmdline") or []
            hit = [a for a in argv if os.path.basename(a) == script
                   and (not home or os.path.normcase(os.path.abspath(a)).startswith(home))]
            if not hit:
                continue
            cand = (p.info["create_time"], p.pid, os.path.abspath(hit[0]), p)
            if best is None or cand[0] > best[0]:
                best = cand
        except Exception:
            continue
    if not best:
        return None
    env = {}
    try:
        env = best[3].environ()
    except Exception:
        pass
    return best[1], best[0], best[2], env


def _bridge_dir(spec):
    """这支桥的部署目录（window.lock / bridge.log 所在）：部署目录候选里第一个存在的；
    运行中的进程也只认这个目录下的（见 _bridge_proc）。"""
    root = _deploy_root()
    home = ""
    for name in spec[4]:
        p = os.path.join(root, name)
        if os.path.isdir(p):
            home = p
            break
    home = home or os.path.join(root, spec[4][0])
    found = _bridge_proc(spec[2], home)
    if found and os.path.normcase(os.path.dirname(found[2])) != os.path.normcase(os.path.abspath(home)):
        return os.path.dirname(found[2])
    return home


def _port_open(port, timeout=0.4):
    import socket
    s = socket.socket()
    s.settimeout(timeout)
    try:
        s.connect(("127.0.0.1", int(port)))
        return True
    except OSError:
        return False
    finally:
        try:
            s.close()
        except OSError:
            pass


def _orca_send():
    for p in (os.environ.get("ORCA_SEND"),
              os.path.join(HERE, "..", "tools", "orca_send.py"),
              os.path.join(HERE, "..", "orca-env", "orca_send.py")):
        if p and os.path.exists(p):
            return os.path.abspath(p)
    return None


def probe_identity(key):
    """用 orca_send.py --probe 验本侧身份（只 reply 一个不存在的 id，不发消息）。
    返回 (True / False / None, 一句说明)；None 表示没法验。"""
    script = _orca_send()
    if not script:
        return None, "找不到 orca_send.py，跳过身份探针（仓库 tools/ 或部署目录 orca-env/）"
    py = sys.executable.replace("pythonw.exe", "python.exe")
    try:
        r = subprocess.run([py, script, "--bridge", key, "--probe"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=60,
                           creationflags=NO_WINDOW)
    except Exception as e:
        return None, "探针跑不起来：%s" % e
    text = (r.stdout or "") + (r.stderr or "")
    if "recognized=True" in text:
        return True, "本侧桥的会话身份被 Orca 认了（orca_send.py --probe）"
    if "recognized=False" in text:
        return False, ("身份未识别：agent 的 shell 不在桥进程树里、环境变量不继承；"
                       "发消息要在调用时由 bot 注入（orca_send.py --bridge %s），工具只负责验证" % key)
    if "找不到带 ORCA_AGENT_SESSION_ID" in text:
        return None, "桥进程里没有 ORCA_AGENT_SESSION_ID（多不是 Orca 拉起的那一份）"
    tail = text.strip().splitlines()[-1][:80] if text.strip() else "无输出"
    return False, "探针没给出结论：%s" % tail


def log_bad_lines(d, minutes=HEALTH_MINUTES):
    """最近 N 分钟 bridge.log 里的异常行。返回 (命中行列表 或 None, 说明)。"""
    log_path = os.path.join(d, "bridge.log")
    if not os.path.exists(log_path):
        return None, "没有 bridge.log"
    try:
        with open(log_path, encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()[-800:]
    except OSError as e:
        return None, "读不了 bridge.log：%s" % e
    since = time.time() - minutes * 60
    hits = []
    for line in lines:
        if not LOG_BAD.search(line):
            continue
        m = LOG_TS.match(line)
        if m:
            try:
                if time.mktime(time.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")) < since:
                    continue
            except ValueError:
                pass
        hits.append(line.rstrip())
    return hits, ""


def health_rows(minutes=HEALTH_MINUTES):
    """体检结果：每项一行 {level, item, state, why}，level = ok / warn / bad。只读。"""
    rows = []

    def add(level, item, state, why=""):
        rows.append({"level": level, "item": item, "state": state, "why": why})

    for key, name, script, port, _dirs in BRIDGES:
        spec = (key, name, script, port, _dirs)
        where = _bridge_dir(spec)
        found = _bridge_proc(script, where)
        if found:
            pid, started, path, _env = found
            add("ok", "%s · 桥进程" % name,
                "pid=%s %s" % (pid, time.strftime("%H:%M:%S", time.localtime(started))), path)
        else:
            add("warn", "%s · 桥进程" % name, "未拉起（空闲）",
                "Orca 空闲时桥会自己退出，下次对话会自动拉起，不算故障")
        up = _port_open(port)
        add("ok" if up else "bad", "%s · 端口" % name, "%d %s" % (port, "通" if up else "不通"),
            "" if up else "端口 %d 不通：这个应用不是带 --remote-debugging-port 启动的，Orca 建会话会失败" % port)
        lock = os.path.join(where, "window.lock")
        if os.path.exists(lock):
            add("ok", "%s · 窗口锁" % name,
                "lock %s" % time.strftime("%H:%M:%S", time.localtime(os.path.getmtime(lock))), lock)
        else:
            add("ok", "%s · 窗口锁" % name, "无 lock", "应用第一次打开时会自动建")
        if not found:
            add("warn", "%s · 身份" % name, "没法验证",
                "桥没拉起，验不了身份；发消息仍需 bot 调用时注入（orca_send.py）")
        else:
            ok, why = probe_identity(key)
            if ok:
                add("ok", "%s · 身份" % name, "recognized=True", why)
            elif ok is False:
                add("bad", "%s · 身份" % name, "recognized=False", why)
            else:
                add("warn", "%s · 身份" % name, "没法验证", why)
        hits, why = log_bad_lines(where, minutes)
        if hits is None:
            add("warn", "%s · 最近 %d 分钟日志" % (name, minutes), why)
        elif hits:
            add("bad", "%s · 最近 %d 分钟日志" % (name, minutes), "%d 行异常" % len(hits), hits[-1])
        else:
            add("ok", "%s · 最近 %d 分钟日志" % (name, minutes), "无异常")

    for r in clone_summary():
        rows.append(r)
    bad = sum(1 for r in rows if r["level"] == "bad")
    add("ok" if bad == 0 else "bad", "结论",
        "全部正常" if bad == 0 else "%d 项需要处理" % bad,
        "" if bad == 0 else "红色的项按说明处理；体检只读，不会卸载或回滚已经加好的智能体")
    return rows


# ---------------------------------------------------------------- 自检结果（大白话）
# health_rows() 是给排障用的明细；窗口和「自检.cmd」用下面这份压缩版：一个应用一行，说人话。

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# 端口不通时，每个应用各自的开法
START_HINT = {
    "豆包": "豆包要用带调试端口的方式启动（安装时生成的 start_doubao_cdp.bat）",
    "WorkBuddy": "打开 WorkBuddy 即可（调试端口已经设好）",
}
# 这些应用没打开时，桥会在有对话时自己带着调试端口把它打开，所以端口不通不算问题
IDLE_OK = {"千问办公"}


def health_summary(rows=None, minutes=HEALTH_MINUTES, ops=False):
    """把明细压成大白话：{level, item, state, why}，level = ok / warn / bad。只读。
    ops=True 时再带上整体运转的三项检查（定时任务、多余的桥、活堆着没人管）。"""
    rows = rows if rows is not None else health_rows(minutes)
    out = []

    def add(level, item, state, why=""):
        out.append({"level": level, "item": item, "state": state, "why": why})

    for _key, name, _script, port, _dirs in BRIDGES:
        sub = [r for r in rows if r["item"].startswith(name + " ·")]

        def one(word):
            return next((r for r in sub if r["item"].endswith(word)), None)

        p, proc, ident, lg = one("端口"), one("桥进程"), one("身份"), one("日志")
        if p is None:
            continue
        if p["level"] == "bad":
            if name in IDLE_OK:
                add("ok", name, "没打开（用到时会自动打开）", "属正常")
                continue
            add("bad", name, "没连上", "%s，登录后再点一次「自检」。这台电脑不用这个应用的话，可以忽略。"
                % START_HINT.get(name, "先打开这个应用"))
            continue
        add("ok", name, "已连上",
            "桥正在运行" if (proc and proc["level"] == "ok") else "桥暂未启动：有对话时会自动启动，属正常")
        if ident is not None and ident["level"] == "bad":
            add("warn", "%s：群消息" % name, "机器人暂时不能以它的名义在群里发消息", "不影响它回答问题")
        if lg is not None and lg["level"] == "bad":
            last = str(lg["why"])
            if "Traceback" in last:
                add("bad", "%s：日志" % name, lg["state"], "最近有程序报错，最后一行：" + last[-110:])
            else:
                add("warn", "%s：日志" % name, lg["state"], "最后一行：" + last[-110:])
    if ops:
        out.extend(ops_rows())
    out.extend(clone_summary())
    bad = sum(1 for r in out if r["level"] == "bad")
    warn = sum(1 for r in out if r["level"] == "warn")
    if bad:
        add("bad", "结论", "有 %d 项需要处理" % bad, "看红色那一行的说明")
    elif warn:
        add("ok", "结论", "自检通过，另有 %d 项提醒" % warn, "提醒是橙色的行，暂时不影响使用")
    else:
        add("ok", "结论", "自检通过", "")
    return out


def clone_summary():
    """豆包分身在自检里每个一行：文件齐不齐、窗口开没开、加没加进 Orca。只读。"""
    try:
        import clone_doubao as cd
        items = [c for c in cd.load_clones()
                 if re.match(r"^[a-z][a-z0-9_]{1,31}$", c.get("agent") or "")]
    except Exception:
        return []
    out = []
    for c in items:
        name = c.get("name") or c.get("agent")
        item = "豆包分身「%s」" % name
        if not os.path.exists(os.path.join(c.get("bridge") or "", "doubao_acp.py")):
            out.append({"level": "bad", "item": item, "state": "分身文件不全",
                        "why": "找不到它自己的桥；用不上了就在上面的列表里把它卸载，再删掉这个分身"})
            continue
        joined = in_orca(c.get("agent"))
        where = "已加入 Orca" if joined else "还没加入 Orca（在列表里选中它，点「加入」）"
        try:
            port = int(c.get("port") or 0)
        except (TypeError, ValueError):
            port = 0
        if port and _port_open(port):
            out.append({"level": "ok", "item": item, "state": "已连上", "why": where})
        elif joined:
            out.append({"level": "warn", "item": item, "state": "没打开",
                        "why": "要用它时，双击桌面上的「%s」打开并登录；%s" % (name, where)})
        else:
            out.append({"level": "ok", "item": item, "state": "没打开", "why": where})
    return out
# 原来由「自检.cmd」负责，现在并进工具里的「自检」：定时任务、多余的桥、活堆着没人管。
# 全部只读：不登记任务、不结束进程、不写任何文件。

# 会定时做事的计划任务。这台电脑上没有这些任务时就整项跳过。
TASKS = ("Cave2-Watchdog", "Cave2-ServerKeepalive", "Cave2-StallJudge", "Cave2-QueueDispatch", "OrcaBotPersona")


def _run_hidden(argv, timeout, encoding="utf-8"):
    """在后台跑一个命令并取回输出，不弹黑色窗口。返回 (输出文字, 错误说明)。

    超时时必须杀掉整棵子进程树（taskkill /T /F + p.kill()）：旧版 subprocess.run(timeout=...)
    超时只杀直接子进程，而且外层 python 被终止时孙进程 stall_judge 会留在后台跑好几分钟。"""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    p = None
    try:
        p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             env=env, creationflags=NO_WINDOW)
        out, _err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if p is not None:
            if os.name == "nt":
                try:
                    subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"],
                                   capture_output=True, timeout=10, creationflags=NO_WINDOW)
                except Exception:
                    pass
            try:
                p.kill()
            except Exception:
                pass
            try:
                p.communicate(timeout=5)
            except Exception:
                pass
        return None, ("执行超过 %s 秒超时（已清理子进程树）" % timeout)
    except Exception as e:  # noqa: BLE001
        if p is not None:
            try:
                p.kill()
                p.communicate(timeout=5)
            except Exception:
                pass
        return None, repr(e)[:80]
    return (out or b"").decode(encoding, "replace"), ""


def task_rows():
    """定时任务有没有在正常跑。返回行列表；这台电脑没有这些任务时返回空列表。

    只按 TASKS 名单逐个精确查询（每个约 0.2 秒），不再 schtasks /Query /V 全量导出全系统
    几百个任务（旧版光这一步就要十几秒，拖累 GUI 自检总耗时）。"""
    import csv
    seen, bad = 0, []
    for name in TASKS:
        out, err = _run_hidden(["schtasks", "/Query", "/TN", name, "/FO", "CSV", "/V"], 15, encoding="mbcs")
        if not out or "ERROR" in out[:80].upper() or "错误" in out[:40]:
            continue
        try:
            rows = list(csv.reader(out.splitlines()))
        except Exception:
            continue
        for row in rows:
            if len(row) < 7 or not row[6].strip().lstrip("-").isdigit():
                continue  # 跳过表头行（无论英文 TaskName 还是中文「任务名」，第 7 列都是文字不是结果码）
            # /TN 不带文件夹时第 1 列是任务名（形如 Cave2-Watchdog 或 \Cave2-Watchdog）
            tname = row[1].lstrip("\\") if row[1].lstrip("\\") in TASKS else name
            status, result = row[3].strip(), row[6].strip()
            if "Disabled" in status or "禁用" in status:
                continue                  # 停用的任务是主人有意关的，不算问题
            seen += 1
            if result not in ("0", "267009"):   # 267009：此刻正在运行
                bad.append("%s 上次运行没有成功（代码 %s）" % (tname, result))
            break
    if not seen:
        return []
    if bad:
        return [{"level": "bad", "item": "定时任务", "state": "有 %d 个没在正常跑" % len(bad), "why": "；".join(bad)[:150]}]
    return [{"level": "ok", "item": "定时任务", "state": "都在正常跑（%d 个）" % seen, "why": ""}]


def stall_rows():
    r"""有没有活堆着没人管。借用停摆判定脚本的演练模式，它只读、不发通知、4 秒预算上限。

    查找顺序：STALL_JUDGE 环境变量 → 官方部署目录 tools\ → 历史散装点 orca-env\
    （install.ps1 把 stall_judge.py 部署到 tools\；orca-env\ 只是老装机留下的备用副本，
    必须与仓库同步，由 tools/sync_ops_scripts.py 统一更新）。
    超时 35 秒（修好的 stall_judge --dry-run 实测约 7~8 秒）。"""
    base = os.path.dirname(HERE)
    script = next((p for p in (os.environ.get("STALL_JUDGE"),
                               os.path.join(base, "tools", "stall_judge.py"),
                               os.path.join(base, "orca-env", "stall_judge.py")) if p and os.path.exists(p)), None)
    if not script:
        return []
    out, err = _run_hidden([sys.executable.replace("pythonw.exe", "python.exe"), script, "--dry-run"], 35)
    if out is None:
        return [{"level": "warn", "item": "活有没有堆着", "state": "没能检查", "why": err}]
    alerts = []
    for ln in out.splitlines():
        s = ln.strip()
        if not s or "OK" in s or s.startswith("SKIP"):
            continue
        # 去掉行首 MM-DD HH:MM:SS 时间戳（旧版硬切 ln[20:] 会把「队列有」切掉前两个字）
        s = re.sub(r"^\d{2}-\d{2} \d{2}:\d{2}:\d{2}\s+", "", s).strip()
        if s:
            alerts.append(s)
    if alerts:
        return [{"level": "warn", "item": "活有没有堆着", "state": "有 %d 条提醒" % len(alerts),
                 "why": "；".join(alerts)[:150]}]
    return [{"level": "ok", "item": "活有没有堆着", "state": "没有", "why": ""}]


def dup_bridge_rows():
    """有没有多余的桥（与 tools/bridge_doctor.ps1 完全同一口径）。

    2026-12-25 深夜改：不再按「桥脚本目录分组 >2 个」报警——多机器人同时用豆包时，
    豆包/豆包2/豆包test 各自有独立的启动父进程（doubao.exe --acp），同目录 3~5 个桥都是正常的，
    按目录 >2 报橙色提醒会误导用户去跑 -Fix 杀正常桥。
    现在只统计两类真异常：
      1) 孤儿桥：启动它的父进程（ParentProcessId）已经不在运行进程表里；
      2) 同父重复：同一个父进程下面挂了同一个 *_acp.py 超过 1 个（按启动时间留最新的 1 个）。"""
    try:
        import psutil
    except ImportError:
        return []
    try:
        all_pids = set(int(x) for x in psutil.pids())
        bridges = []
        for p in psutil.process_iter(["pid", "ppid", "cmdline", "create_time"]):
            try:
                argv = p.info.get("cmdline") or []
                scripts = [a for a in argv if str(a).lower().endswith("_acp.py")]
                if not scripts:
                    continue
                sname = os.path.basename(str(scripts[0])).lower()
                bridges.append({
                    "pid": int(p.info["pid"]),
                    "ppid": int(p.info.get("ppid") or 0),
                    "script": sname,
                    "ctime": float(p.info.get("create_time") or 0.0),
                })
            except Exception:  # noqa: BLE001
                continue
        if not bridges:
            return []
        bad_pids = set()
        orphan_n = 0
        for b in bridges:
            if b["ppid"] not in all_pids:
                bad_pids.add(b["pid"])
                orphan_n += 1
        groups = {}
        for b in bridges:
            groups.setdefault((b["ppid"], b["script"]), []).append(b)
        dup_n = 0
        for key, items in groups.items():
            if len(items) <= 1:
                continue
            items.sort(key=lambda x: x["ctime"], reverse=True)
            for extra in items[1:]:
                if extra["pid"] not in bad_pids:
                    bad_pids.add(extra["pid"])
                    dup_n += 1
        n_bad = len(bad_pids)
        if n_bad > 0:
            return [{"level": "warn", "item": "多余的桥",
                     "state": "有 %d 个孤儿桥或同父重复桥" % n_bad,
                     "why": ("孤儿桥 %d 个（启动它的进程已退出）+ 同一父进程下重复 %d 个。不同机器人各带一个桥是正常的，不算多余；"
                             "要清理请先运行 tools\\bridge_doctor.ps1 看报告，确认后加 -Fix（只清孤儿和同父多余，不会误伤其他机器人）"
                             % (orphan_n, dup_n))}]
        distinct_ppid = len({b["ppid"] for b in bridges})
        return [{"level": "ok", "item": "多余的桥", "state": "没有",
                 "why": ("当前 %d 个桥进程分属 %d 个不同启动父进程；不同机器人各带一个桥是正常的" % (len(bridges), distinct_ppid))}]
    except Exception as e:  # noqa: BLE001
        return [{"level": "warn", "item": "多余的桥", "state": "检查未完成",
                 "why": "进程枚举异常：%r" % (e,)}]


def ops_rows():
    """整体运转的三项检查，合成一个函数；任何一项自己出错都只记成一条提醒，不影响其余。"""
    rows = []
    for fn in (task_rows, stall_rows, dup_bridge_rows):
        try:
            rows.extend(fn())
        except Exception as e:  # noqa: BLE001
            rows.append({"level": "warn", "item": "整体运转", "state": "有一项没能检查", "why": repr(e)[:80]})
    return rows


# ---------------------------------------------------------------- 窗口

HELP_TEXT = (
    "这个工具用来把豆包、WorkBuddy、千问办公加进 Orca，或者从 Orca 里去掉。\n\n"
    "• 显示「已在 Orca 里」：新建机器人时，智能体下拉框里就能选它，不用再做什么。\n"
    "• 显示「还没加入」：选中它，点右下角「加入」。过程中 Orca 会自动重启，等它回来即可。\n"
    "• 一次加几个：按住 Ctrl（或 Shift）点选多行，再点「加入」。Orca 只重启一次。卸载也可以多选。\n"
    "• 想去掉某个：选中它，点「卸载」。\n"
    "• 「自检」：只读检查五类事——三个应用能否连上、定时任务是否正常、有没有孤儿/同父重复的桥、队列有没有活堆着没人管、豆包分身状态。有红色或橙色提醒的行会写明怎么处理，自检本身不会结束进程或修改文件。\n"
    "• 想让同一个豆包的几个机器人同时干活（不用排队）：点左下角「添加其他程序…」→「创建豆包分身…」，"
    "可以创建多个。创建后点「重新扫描」，每个分身会在上面的列表里各占一行，选中它点「加入」。\n"
    "• 「其他程序的路径」是给以后加别的程序准备的，现在填了也加不进 Orca。\n"
    "• 想反悔：「复原…」可以把 Orca 还原到上一次操作之前的状态。\n\n"
    "每次加入或卸载之前都会自动备份，机器人和聊天记录不受影响。"
)


def run_gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    root = tk.Tk()
    root.title("orca智能体增加")
    # 打开工具时顺手在后台清掉攒下来的旧备份（每类只保留最近几份）
    try:
        import backups
        backups.rotate_async()
    except Exception:
        pass
    root.geometry("980x540")
    root.minsize(860, 460)
    # 每次都开在屏幕正中间：不然窗口会一次比一次往右下挪，最后底下的按钮跑到屏幕外面
    root.update_idletasks()
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    height = min(540, sh - 80)
    root.geometry("%dx%d+%d+%d" % (min(980, sw - 40), height, max(0, (sw - 980) // 2), max(0, (sh - height) // 2)))
    font = ("Microsoft YaHei UI", 10)
    style = ttk.Style(root)
    style.configure(".", font=font)
    style.configure("Treeview", font=font, rowheight=28, background="white", fieldbackground="white", borderwidth=0)
    style.configure("Treeview.Heading", font=(font[0], 10, "bold"))
    style.map("Treeview", background=[("selected", "#cfe3ff")], foreground=[("selected", "#000000")])

    top = ttk.Frame(root, padding=(12, 10, 12, 2))
    top.pack(fill="x")
    ttk.Label(top, text="目前支持把豆包、WorkBuddy、千问办公和豆包分身加进 Orca，也可以从 Orca 里去掉。加进去以后，在 Orca 里新建机器人时就能选它。").pack(side="left")

    # 「添加其他程序」平时收起来：多数人只用上面这三个
    adv = ttk.Frame(root, padding=(12, 6, 12, 4))
    ttk.Label(adv, text="其他程序的路径").grid(row=0, column=0, sticky="w")
    entry = ttk.Entry(adv, width=40)
    entry.grid(row=0, column=1, padx=8)
    ttk.Label(adv, text="显示名（可不填）").grid(row=1, column=0, sticky="w", pady=(6, 0))
    label_entry = ttk.Entry(adv, width=40)
    label_entry.grid(row=1, column=1, padx=8, pady=(6, 0))

    def browse():
        chosen = filedialog.askopenfilename(title="选择智能体程序",
                                            filetypes=[("程序", "*.exe *.cmd *.bat"), ("所有文件", "*.*")])
        if chosen:
            entry.delete(0, "end")
            entry.insert(0, chosen)

    ttk.Button(adv, text="浏览…", command=browse).grid(row=0, column=2, padx=(8, 0))
    # 豆包分身也归在这里：它不属于上面固定的三个应用，用到的人不多
    ttk.Separator(adv).grid(row=2, column=0, columnspan=3, sticky="ew", pady=(12, 10))
    # 写成 lambda 是因为这个函数在后面才定义，建按钮时还取不到它
    ttk.Button(adv, text="创建豆包分身…", command=lambda: open_clone_dialog()).grid(row=3, column=0, sticky="w")
    ttk.Label(adv, text="复制出一个独立的豆包，可以登录另一个账号，单独和 Orca 对话。").grid(
        row=3, column=1, columnspan=2, padx=(8, 0), sticky="w")

    table = ttk.Treeview(root, columns=("name", "state", "note"), show="headings", selectmode="extended", height=3)
    for col, text, width in (("name", "应用", 140), ("state", "状态", 250), ("note", "说明", 500)):
        table.heading(col, text=text)
        table.column(col, width=width, anchor="w", stretch=(col == "note"))
    table.tag_configure("ok", foreground="#1a7f37")
    table.tag_configure("off", foreground="#a05a00")
    table.tag_configure("bad", foreground="#c00000")
    table.pack(fill="both", expand=True, padx=12, pady=(6, 2))
    # 多选的用法写在列表正下方：不写的话，没人知道可以一次加几个
    ttk.Label(root, text="可以多选：按住 Ctrl 或 Shift 点选几行，再点右下角的「加入」或「卸载」，Orca 只重启一次。",
              foreground="#666").pack(fill="x", padx=14, pady=(0, 4))

    # 自检面板：平时收起，点了「自检」或者查出问题时才展开
    health_box = ttk.LabelFrame(root, text="自检结果", padding=(8, 4, 8, 6))
    hbar = ttk.Frame(health_box)
    hbar.pack(fill="x")
    health_status = tk.StringVar(value="")
    ttk.Label(hbar, textvariable=health_status).pack(side="left")
    ttk.Button(hbar, text="收起", command=lambda: health_box.pack_forget()).pack(side="right")
    htable = ttk.Treeview(health_box, columns=("item", "state", "why"), show="headings", height=5, selectmode="none")
    for col, text, width in (("item", "项目", 150), ("state", "结果", 260), ("why", "说明", 480)):
        htable.heading(col, text=text)
        htable.column(col, width=width, anchor="w", stretch=(col == "why"))
    htable.tag_configure("bad", foreground="#c00000")
    htable.tag_configure("warn", foreground="#a05a00")
    htable.pack(fill="both", expand=True, pady=(4, 0))

    bottom = ttk.Frame(root, padding=(12, 2, 12, 10))
    bottom.pack(fill="x")
    status = tk.StringVar(value="正在查看这几个应用的状态…")
    ttk.Label(bottom, textvariable=status).pack(fill="x", pady=(0, 8))
    bar = ttk.Frame(bottom)
    bar.pack(fill="x")

    health_inbox = queue.Queue()

    def health_work():
        try:
            health_inbox.put(("ok", health_summary(ops=True)))
        except Exception as e:
            health_inbox.put(("err", repr(e)))

    def run_health(note="正在自检…"):
        health_status.set(note)
        threading.Thread(target=health_work, daemon=True).start()

    def show_health(rows):
        htable.delete(*htable.get_children())
        bad = 0
        for r in rows:
            tags = (r["level"],) if r["level"] in ("bad", "warn") else ()
            bad += r["level"] == "bad"
            htable.insert("", "end", values=(r["item"], r["state"], r["why"]), tags=tags)
        final = next((r for r in rows if r["item"] == "结论"), None)
        health_status.set(("自检发现 %d 个问题，看红色的行。" % bad) if bad else (final["state"] + "。") if final else "自检完成。")

    def health_pump():
        try:
            kind, payload = health_inbox.get_nowait()
        except queue.Empty:
            root.after(150, health_pump)
            return
        if kind == "err":
            payload = [{"level": "bad", "item": "自检", "state": "没能完成", "why": payload}]
        if any(r["level"] == "bad" for r in payload):
            health_box.pack(fill="both", expand=True, padx=12, pady=(0, 6))
        show_health(payload)
        root.after(150, health_pump)

    def health_after_action():
        """加入 / 卸载之后 Orca 会重启，等它回来再自动复查；最多盯 3 分钟，可随时手动重跑。"""
        run_health("操作已开始，Orca 重启期间先自检一次，之后自动复查…")

        def loop():
            end = time.time() + 180
            while True:
                try:
                    rows = health_summary(ops=False)
                except Exception:
                    return
                health_inbox.put(("ok", rows))
                if not any(r["level"] == "bad" for r in rows) or time.time() >= end:
                    return
                time.sleep(8)

        threading.Thread(target=loop, daemon=True).start()

    def toggle_adv():
        if adv.winfo_ismapped():
            adv.pack_forget()
            adv_btn.configure(text="添加其他程序…")
        else:
            adv.pack(fill="x", before=table)
            adv_btn.configure(text="收起「其他程序」")

    def open_clone_dialog():
        """豆包分身：只负责复制出一个独立实例，其它（加智能体、设置）不在这里做。"""
        import clone_doubao as cd

        dlg = tk.Toplevel(root)
        dlg.title("豆包分身")
        dlg.transient(root)
        frm = ttk.Frame(dlg, padding=12)
        frm.pack(fill="both", expand=True)

        ttk.Label(frm, text="名字").grid(row=0, column=0, sticky="w")
        name_var = tk.StringVar(value="豆包分身")
        ttk.Entry(frm, textvariable=name_var, width=28).grid(row=0, column=1, padx=8, sticky="w")

        # 目录跟着名字走：固定是「存放位置\名字」，所以这里只填存放位置，目录只显示、不能单独改
        ttk.Label(frm, text="存放位置").grid(row=1, column=0, sticky="w", pady=(6, 0))
        dir_var = tk.StringVar(value=os.path.dirname(cd.default_clone_dir()))
        ttk.Entry(frm, textvariable=dir_var, width=42).grid(row=1, column=1, padx=8, pady=(6, 0), sticky="w")

        ttk.Label(frm, text="目录").grid(row=2, column=0, sticky="w", pady=(6, 0))
        full_var = tk.StringVar()

        def sync_dir(*_a):
            full_var.set(os.path.join(dir_var.get().strip() or "?", name_var.get().strip() or "豆包分身"))

        name_var.trace_add("write", sync_dir)
        dir_var.trace_add("write", sync_dir)
        sync_dir()
        ttk.Label(frm, textvariable=full_var, width=42).grid(row=2, column=1, padx=8, pady=(6, 0), sticky="w")
        ttk.Label(frm, text="目录和名字总是一样的。名字已经被别的分身用了，会自动改成「名字2」「名字3」。",
                  foreground="#666", wraplength=430).grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))

        log_box = tk.Text(frm, height=8, width=66, wrap="word")
        log_box.grid(row=7, column=0, columnspan=2, pady=(10, 0))

        # 已创建的分身：每个一行，选中后可以删除
        ttk.Label(frm, text="已创建的分身", foreground="#666").grid(
            row=4, column=0, columnspan=2, sticky="w", pady=(14, 2))
        clone_box = tk.Listbox(frm, height=4, width=66, font=("Microsoft YaHei UI", 10))
        clone_box.grid(row=5, column=0, columnspan=2, sticky="we")

        def refresh_clones():
            clone_box.delete(0, "end")
            for c in cd.load_clones():
                # 名字后面带上文件夹名：以前建的分身，名字和文件夹可能不一样
                folder = os.path.basename(os.path.dirname(str(c.get("user_data") or "").rstrip("\\/")))
                clone_box.insert("end", "%s    ·    %s" % (c.get("name") or c.get("agent"), folder or "（没有目录）"))
            if not cd.load_clones():
                clone_box.insert("end", "（还没有分身）")

        def append(msg):
            log_box.insert("end", str(msg) + "\n")
            log_box.see("end")

        def post(msg):
            root.after(0, lambda m=msg: append(m))

        def do_delete():
            sel = clone_box.curselection()
            items = cd.load_clones()
            if not sel or sel[0] >= len(items) or not items:
                messagebox.showinfo("请选择", "先在「已创建的分身」里点一个要删除的分身", parent=dlg)
                return
            entry = items[sel[0]]
            name = entry.get("name") or entry.get("agent")
            joined = in_orca(entry.get("agent") or "")
            how = "从 Orca 里移除（Orca 会自动重启，要等一会儿）" if joined else "它没有加进 Orca，Orca 不会重启"
            if not messagebox.askyesno(
                    "确认删除", "删除分身「%s」？\n\n会做这几件事：\n"
                    "1. 关掉它的豆包窗口和桥\n2. %s\n3. 移走它的桌面快捷方式\n"
                    "4. 从分身列表里去掉\n\n是否继续？" % (name, how), parent=dlg):
                return
            wipe = messagebox.askyesnocancel(
                "它的数据怎么处理",
                "「%s」的登录信息、聊天记录和它自己的那套桥：%s\n\n"
                "选「是」：彻底删除，以后找不回来\n"
                "选「否」：改名封存，不真删，以后还能找回\n"
                "选「取消」：不删这个分身" % (name, os.path.dirname(entry.get("user_data") or "")), parent=dlg)
            if wipe is None:
                return
            del_btn.state(["disabled"])

            def work():
                try:
                    remove_clone(entry, bool(wipe), log=post)
                    post("")
                    post("完成：「%s」已删除。" % name)
                    if joined:
                        post("Orca 正在按新的名单重启，稍等一会儿；主窗口点「重新扫描」可以看到最新状态。")
                except Exception as exc:
                    post("删除过程中出错：%s" % (exc,))
                finally:
                    def done():
                        refresh_clones()
                        del_btn.state(["!disabled"])
                        run_scan()
                        if joined:
                            health_after_action()
                    root.after(0, done)

            threading.Thread(target=work, daemon=True).start()

        def do_create():
            btn.state(["disabled"])

            def work():
                try:
                    res = cd.create_clone(full_var.get().strip(), name_var.get().strip(),
                                          do_bridge=True, log=post)
                    post("")
                    post("完成：%s（端口 %s）" % (res.get("name"), res.get("port")))
                    post("目录：%s" % res.get("target"))
                    post("启动：%s" % res.get("starter"))
                    post("接着：关掉这个窗口，在主窗口点「重新扫描」，列表里会多出「%s」一行，选中它点「加入」。" % res.get("name"))
                except Exception as exc:
                    post("失败：%s" % (exc,))
                finally:
                    root.after(0, lambda: btn.state(["!disabled"]))

            threading.Thread(target=work, daemon=True).start()

        btn = ttk.Button(frm, text="创建", command=do_create)
        btn.grid(row=8, column=0, pady=(10, 0), sticky="w")
        del_row = ttk.Frame(frm)
        del_row.grid(row=8, column=1, pady=(10, 0), sticky="w")
        del_btn = ttk.Button(del_row, text="删除选中的分身", command=do_delete)
        del_btn.pack(side="left")
        ttk.Button(del_row, text="关闭", command=dlg.destroy).pack(side="left", padx=(10, 0))
        refresh_clones()

    def open_restore():
        """列出每次操作之前留下的备份，选一个就把 Orca 还原成那时的状态。"""
        import backups
        all_rows = backups.list_backups()
        rows = [r for r in all_rows if r.get("usable", True)]
        if not rows:
            extra = ""
            if all_rows:
                extra = "\n\n另外有 %d 份是旧版 Orca 留下的备份，现在这版 Orca 用不了，所以没有列出来。" % len(all_rows)
            messagebox.showinfo("复原", "现在没有能用的备份。\n\n每次「加入」「卸载」之前都会自动留一份，做过一次操作后这里就会有。" + extra,
                                parent=root)
            return
        win = tk.Toplevel(root)
        win.title("复原 Orca")
        win.transient(root)
        win.update_idletasks()
        ttk.Label(win, padding=(12, 12, 12, 6), wraplength=700,
                  text="每一次「加入」「卸载」之前的 Orca 都留了一份。选中一份，Orca 会还原成那时的状态。").pack(fill="x")
        # 底下的说明和按钮先放好，备份列表再占剩下的空间：这样窗口再小，按钮也不会被挤到屏幕外面
        where = tk.StringVar(value="")
        ttk.Label(win, textvariable=where, padding=(12, 6, 12, 6)).pack(side="bottom", fill="x")
        bar2 = ttk.Frame(win, padding=(12, 6, 12, 12))
        bar2.pack(side="bottom", fill="x")
        lb = tk.Listbox(win, font=font, activestyle="none", height=5)
        lb.pack(fill="both", expand=True, padx=12)
        for r in rows:
            lb.insert("end", "%s    %s" % (r["when"], r["label"] or "（旧备份，没记录是哪次操作）"))
        lb.selection_set(0)
        where.set("备份文件夹：" + os.path.basename(rows[0]["path"]))

        def pick(_e=None):
            sel = lb.curselection()
            if sel:
                where.set("备份文件夹：" + os.path.basename(rows[sel[0]]["path"]))

        lb.bind("<<ListboxSelect>>", pick)

        def go():
            sel = lb.curselection()
            if not sel:
                return
            r = rows[sel[0]]
            if not messagebox.askyesno(
                    "确认复原",
                    "将把 Orca 还原成这次操作之前的状态：\n\n%s    %s\n\n"
                    "Orca 会自动关闭并重启；这次操作之后加入的智能体会从下拉框里消失。\n"
                    "机器人和聊天记录不受影响。\n\n是否继续？" % (r["when"], r["label"] or "（旧备份）"),
                    parent=win):
                return
            win.destroy()
            ok, msg = run_orca_tool("复原 Orca", "backups.py", ["--restore", '"%s"' % r["path"]])
            status.set(msg or "已在新的命令行窗口中开始复原，完成后点「重新扫描」。")

        def back_to_original():
            if not messagebox.askyesno(
                    "确认回到原版",
                    "将把 Orca 还原成原版：所有后加的智能体（豆包、千问办公等）都会从下拉框里消失。\n\n"
                    "Orca 会自动关闭并重启。回退之前的状态会留一份备份，\n想找回时回到这个列表选最上面那份即可。\n\n是否继续？",
                    parent=win):
                return
            win.destroy()
            if is_14299():
                # 1.4.299：从同一版本的原版副本重做一份、名单留空（名单用逗号占位，脚本会当成空）
                ok, msg = run_orca_tool("回到原版 Orca", "orca_chain_14299.py", ["build", "--agents", ","])
            else:
                ok, msg = run_orca_tool("回到原版 Orca", "backups.py", ["--restore-original"])
            status.set(msg or "已在新的命令行窗口中开始，完成后点「重新扫描」。")

        ttk.Button(bar2, text="回到原版 Orca（全部去掉）", command=back_to_original).pack(side="left")
        ttk.Button(bar2, text="复原到选中的状态", command=go).pack(side="right")
        ttk.Button(bar2, text="关闭", command=win.destroy).pack(side="right", padx=8)
        # 窗口大小按内容定，位置在主窗口中间偏上
        win.update_idletasks()
        win.geometry("%dx%d+%d+%d" % (max(760, win.winfo_reqwidth() + 8), win.winfo_reqheight() + 8,
                                      max(0, root.winfo_rootx() + 60), max(0, root.winfo_rooty() + 70)))

    rows_by_id = {}

    def selected_rows():
        """选中的行（可以按住 Ctrl 或 Shift 多选）。"""
        return [rows_by_id[i] for i in table.selection() if i in rows_by_id]

    def selected_row():
        rows = selected_rows()
        return rows[0] if rows else None

    def refresh_action(event=None):
        rows = selected_rows()
        acts = {r.get("action") for r in rows}
        if not rows or len(acts) != 1 or None in acts:
            # 没选，或者选的里面有不能操作的行：按钮不亮
            action_btn.configure(state="disabled", text="加入 / 卸载")
            return
        act_kind = acts.pop()
        if act_kind not in ("add", "uninstall"):
            action_btn.configure(state="disabled", text="加入 / 卸载")
        else:
            word = "加入" if act_kind == "add" else "卸载"
            action_btn.configure(state="normal", text=word if len(rows) == 1 else "%s（%d 个）" % (word, len(rows)))

    def act():
        rows = selected_rows()
        if not rows:
            return
        kinds = {r.get("action") for r in rows}
        if len(kinds) != 1:
            return
        names = "、".join("「%s」" % r["name"] for r in rows)
        many = len(rows) > 1
        if rows[0]["action"] == "uninstall":
            if not messagebox.askyesno("确认卸载",
                                       "将把 %s从 Orca 的智能体下拉框里去掉，其余的智能体不受影响。\n\n"
                                       "Orca 会自动关闭并重启%s，需要几分钟，期间请不要关 Orca。\n"
                                       "卸载前的状态会留一份备份，反悔时可在「复原…」里找回。\n\n是否继续？"
                                       % (names, "一次" if many else ""), parent=root):
                return
        elif rows[0]["action"] == "add":
            how = ""
            cmds = [r for r in rows if r.get("command") and not r.get("clone")]
            if cmds:
                how = "\n\nOrca 以后会用这些命令启动它们：\n" + "\n".join(
                    "%s：%s %s" % (r["name"], r["command"], " ".join(r["args"])) for r in cmds)
            if not messagebox.askyesno("确认加入 Orca",
                                       "将把 %s加入 Orca 的智能体下拉框。\n\n会先备份，过程中 Orca 会自动重启%s；"
                                       "任何一步出错都会自动还原。%s\n\n是否继续？"
                                       % (names, "一次" if many else "", how), parent=root):
                return
        else:
            return
        ok, msg = do_action_many(rows)
        status.set(msg or "已在新的命令行窗口中开始，完成后点「重新扫描」。")
        if ok:
            health_after_action()

    # 底部按钮：右边是常用的三个，左边是不常用的
    action_btn = ttk.Button(bar, text="加入 / 卸载", command=act, state="disabled")
    action_btn.pack(side="right")
    ttk.Button(bar, text="自检", command=lambda: (health_box.pack(fill="both", expand=True, padx=12, pady=(0, 6)), run_health())).pack(side="right", padx=8)
    ttk.Button(bar, text="重新扫描", command=lambda: run_scan()).pack(side="right")
    ttk.Button(bar, text="说明", command=lambda: messagebox.showinfo("这个工具怎么用", HELP_TEXT, parent=root)).pack(side="left")
    adv_btn = ttk.Button(bar, text="添加其他程序…", command=toggle_adv)
    adv_btn.pack(side="left", padx=(0, 8))
    ttk.Button(bar, text="复原…", command=open_restore).pack(side="left")

    table.bind("<<TreeviewSelect>>", refresh_action)
    table.bind("<Double-1>", lambda e: act())

    # 状态一栏的说法：给不懂内部细节的人看
    def shown_state(state):
        s = str(state)
        if s.startswith("已在 Orca 里"):
            return "已在 Orca 里，可以直接用", "ok"
        if s == "已就绪":
            return "已就绪", "ok"
        if s.startswith("不在") or s.startswith("支持 ACP"):
            return "还没加入，选中后点「加入」", "off"
        return "没装好", "bad"

    # 扫描在后台线程跑，结果放进队列，由窗口这边定时取（Tk 的界面只能由主线程操作）。
    inbox = queue.Queue()

    def run_scan():
        status.set("正在查看这几个应用的状态…")
        action_btn.configure(state="disabled")
        path = entry.get().strip().strip('"')
        threading.Thread(target=work, args=(path or None, DEFAULT_ARGS, label_entry.get().strip()), daemon=True).start()

    def work(path, args, label):
        try:
            inbox.put(scan_all(path, args, label))
        except Exception as e:  # 出错也要让窗口知道，不能一直停在「正在查看」
            inbox.put([_row("error", "扫描出错", "失败", repr(e))])

    def pump():
        try:
            show(inbox.get_nowait())
        except queue.Empty:
            root.after(100, pump)

    def show(rows):
        table.delete(*table.get_children())
        rows_by_id.clear()
        added = missing = notin = 0
        for r in rows:
            text, tag = shown_state(r["state"])
            note = str(r["note"])
            if tag == "ok" and str(r["state"]).startswith("已在"):
                note = "新建机器人时，可以在智能体下拉框里选「%s」。" % r["name"]
                added += 1
            elif tag == "ok":
                added += 1
            elif tag == "off":
                notin += 1
            else:
                missing += 1
            rows_by_id[table.insert("", "end", values=(r["name"], text, note), tags=(tag,))] = r
        if missing:
            status.set("有 %d 项没装好：重新运行一次 install.cmd，再点「重新扫描」。" % missing)
        elif notin:
            status.set("已加入 %d 个，还有 %d 个没加入：选中没加入的那几行（按住 Ctrl 可以多选），点「加入」，Orca 只重启一次。" % (added, notin))
        elif added and added == len(rows):
            status.set("%d 个应用都已在 Orca 里，可以直接新建机器人使用。" % added)
        else:
            status.set("共 %d 项" % len(rows))
        kids = table.get_children()
        if kids:
            # 默认选中第一个需要处理的；都处理好了就选中第一行
            first = next((k for k in kids if rows_by_id[k].get("action") == "add"), kids[0])
            table.selection_set(first)
        refresh_action()

    entry.bind("<Return>", lambda e: run_scan())
    pump()
    health_pump()
    # 调试时可以设环境变量 ORCA_ADDER_HEALTH=1，让自检面板一打开就展开
    if os.environ.get("ORCA_ADDER_HEALTH") == "1":
        health_box.pack(fill="both", expand=True, padx=12, pady=(0, 6))
    run_scan()
    # 打开时悄悄自检一次：没问题就不打扰，有问题才把自检面板展开
    run_health("正在自检…")
    root.mainloop()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan", nargs="?", const="", help="不开窗口，只扫描")
    ap.add_argument("--health", nargs="?", const=str(HEALTH_MINUTES), type=int,
                    help="不开窗口，只自检（只读）；可跟分钟数，默认 10")
    ap.add_argument("--detail", action="store_true", help="配合 --health：输出排障用的明细")
    ap.add_argument("--ops", action="store_true", help="配合 --health：再带上整体运转的三项检查")
    ap.add_argument("--gui", action="store_true", help="打开窗口（默认）")
    a = ap.parse_args()
    if a.health is not None:
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
        rows = (health_rows(a.health or HEALTH_MINUTES) if a.detail
                else health_summary(minutes=a.health or HEALTH_MINUTES, ops=a.ops))
        for r in rows:
            log("%-4s %-22s %-16s %s" % (r["level"].upper(), r["item"], r["state"], r["why"]))
        return 0 if all(r["level"] != "bad" for r in rows) else 1
    if a.scan is None:
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
        run_gui()
        return 0
    rows = scan_all(a.scan or None)
    for r in rows:
        log("%-16s %-10s %s" % (r["name"], r["state"], r["note"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
