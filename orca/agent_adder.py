# -*- coding: utf-8 -*-
"""agent_adder.py —「orca智能体增加」桌面工具。

双击桌面上的「orca智能体增加」，在窗口里填一个程序路径（不填就扫描全部），点「扫描」：

  * Orca 自带的智能体（Claude、Codex、DeepSeek 等）：报告装没装。
    没装、而且 Orca 自己给出了 npm 包名的，可以一键安装。
  * 豆包 / WorkBuddy / 千问办公：检查桥接是否就绪；不在 Orca 下拉框里时可以一键修复（重新加入）。
    Orca 里还没有豆包时，会先自动加入豆包，再加入千问办公。
  * 别的程序：试一下它是否支持 ACP 协议（Orca 和智能体对话用的协议）。
    支持的话可以一键加入 Orca 的智能体下拉框（会先备份，Orca 自动重启；出问题自动还原）。
  * 「复原…」：每次加入、修复之前都会自动留一份备份（每类只保留最近 2 份，旧的后台自动清理）。
    选中一份，Orca 就还原成那次操作之前的状态；「回到原版 Orca」则一次去掉所有后加的智能体。
  * 选中一个已经在 Orca 里的后加智能体（豆包、千问办公等），可以把它单独卸载，其余的自动重新加入。

命令行（不开窗口）：
    python agent_adder.py --scan              扫描全部
    python agent_adder.py --scan <路径>       只扫描指定路径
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
}

# Orca 自带的智能体：id、显示名、启动命令、Orca 给出的 npm 包名（None = Orca 没给安装命令）。
# 包名取自 Orca 程序文件里的智能体更新表，和 Orca「检查更新」用的是同一份。
BUILTIN = [
    ("claude", "Claude", "claude", None),
    ("codex", "Codex", "codex", "@openai/codex"),
    ("copilot", "GitHub Copilot", "copilot", "@github/copilot"),
    ("cursor", "Cursor", "cursor-agent", None),
    ("antigravity", "Antigravity", "agy", None),
    ("dsh", "DeepSeek Harness", "dsh", "@deepseek-ai/dsh"),
    ("qwen-code", "Qwen Code", "qwen", "@qwen-code/qwen-code"),
    ("kimi", "Kimi Code", "kimi", "@moonshot-ai/kimi-code"),
    ("kilo", "Kilo Code", "kilo", "@kilocode/cli"),
    ("aug", "Augment", "auggie", "@augmentcode/auggie"),
    ("mimo-code", "MiMo Code", "mimo", "@mimo-ai/cli"),
    ("opencode", "OpenCode", "opencode", "@opencode/cli"),
    ("omp", "Oh My Pi", "omp", "@oh-my-pi/pi-coding-agent"),
    ("grok", "Grok", "grok", "@xai-official/grok"),
    ("goose", "Goose", "goose", None),
    ("hermes", "Hermes", "hermes", None),
    ("droid", "Factory Droid", "droid", None),
    ("cline", "Cline", "cline", None),
    ("devin", "Devin", "devin", None),
]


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


def scan_builtin(aid, name, cmd, pkg):
    found = shutil.which(cmd)
    if found:
        return _row(aid, name, "已安装", found)
    if pkg:
        return _row(aid, name, "未安装", "可自动安装：npm install -g " + pkg, action="install", pkg=pkg)
    return _row(aid, name, "未安装", "Orca 没有给出安装命令，需要按官方方式安装")


def in_orca(agent_id):
    """Orca 的名单里有没有这个智能体（名单写在 Orca 主程序 app.asar 里）。"""
    spec = agent_id[:1].upper() + agent_id[1:] + "AgentSpecOrca="
    return spec.encode() in _read_asar()


def scan_doubao():
    shim = os.path.join(NPM_DIR, "doubao.exe")
    if not in_orca("doubao"):
        return _row("doubao", "豆包", "下拉框里没有",
                    "需要重新注入到 Orca（会自动备份并重启 Orca）", action="repair")
    if not os.path.exists(shim):
        return _row("doubao", "豆包", "缺少桥接", "运行仓库里的 install.cmd 重新安装桥接")
    return _row("doubao", "豆包", "已就绪", shim, action="uninstall")


def scan_workbuddy():
    ok = all(os.path.exists(os.path.join(NPM_DIR, n)) for n in ("codebuddy.exe", "codebuddy.cmd"))
    if ok:
        return _row("workbuddy", "WorkBuddy", "已就绪", os.path.join(NPM_DIR, "codebuddy.exe"))
    return _row("workbuddy", "WorkBuddy", "缺少桥接", "运行仓库里的 install.cmd 重新安装桥接")


def scan_qwenwork():
    shims = [os.path.join(NPM_DIR, n) for n in ("qwenwork.exe", "qwenwork.cmd")]
    if not in_orca("qwenwork"):
        if not in_orca("doubao"):
            return _row("qwenwork", "千问办公", "下拉框里没有",
                        "Orca 里还没有豆包；加入时会先自动加入豆包，再加入千问办公（Orca 会重启两次）",
                        action="add", agent="qwenwork")
        return _row("qwenwork", "千问办公", "下拉框里没有",
                    "需要重新加入 Orca（会自动备份并重启 Orca）", action="add", agent="qwenwork")
    if not all(os.path.exists(p) for p in shims):
        return _row("qwenwork", "千问办公", "缺少桥接",
                    "缺少 %s；按仓库 qwenwork 目录里的 qwenwork_shim.cs 重新编译垫片" % shims[0])
    return _row("qwenwork", "千问办公", "已就绪", shims[0], action="uninstall")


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


def scan_custom(path, args, label=""):
    ok, note, agent_name = probe_acp(path, args)
    aid = agent_id_from(path)
    if not ok:
        return _row("custom", os.path.basename(path), "无法识别", note)
    shown = label or agent_name or os.path.splitext(os.path.basename(path))[0]
    if in_orca(aid):
        return _row(aid, shown, "已加入 Orca", note, action="uninstall")
    if not re.match(r"^[a-z][a-z0-9_]{1,31}$", aid):
        return _row(aid, shown, "支持 ACP", note + "；文件名推不出可用的 id（需要小写字母开头的英文文件名），请改个文件名再扫描")
    return _row(aid, shown, "支持 ACP，未加入 Orca", note + "；可以加入 Orca 的智能体下拉框",
                action="add", agent=aid, label=shown, command=path, args=list(args))


def scan_all(path=None, args=("--acp",), label=""):
    if path and os.path.exists(path):
        stem = os.path.splitext(os.path.basename(path))[0].lower()
        if stem in ("doubao", "豆包"):
            return [scan_doubao()]
        if stem in ("workbuddy", "codebuddy"):
            return [scan_workbuddy()]
        if stem in ("qwenwork", "千问办公"):
            return [scan_qwenwork()]
        for aid, name, cmd, pkg in BUILTIN:
            if stem == cmd.lower():
                return [scan_builtin(aid, name, cmd, pkg)]
        return [scan_custom(path, args, label)]
    return ([scan_builtin(*a) for a in BUILTIN]
            + [scan_doubao(), scan_workbuddy(), scan_qwenwork()])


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


def install(pkg):
    npm = shutil.which("npm")
    if not npm:
        return False, "没有找到 npm。需要先安装 Node.js（https://nodejs.org），装完重新扫描。"
    _open_console("安装 " + pkg, "npm install -g %s@latest" % pkg)
    return True, ""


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


def repair_doubao():
    # 经 restore_chain.py：工作副本不对时它会先重新解包，再去恢复豆包
    return run_orca_tool("修复 Orca 里的豆包", "restore_chain.py")


def add_to_orca(agent_id, label, command, args, home="", icon=""):
    # 参数是 JSON 数组。经过 cmd 再到 python，双引号会被吃掉一层，所以写成 \" 形式
    more = ["--id", json.dumps(agent_id), "--label", json.dumps(label, ensure_ascii=False),
            "--command", json.dumps(command),
            "--args", '"%s"' % json.dumps(list(args), ensure_ascii=False).replace('"', '\\"')]
    if home:
        more += ["--home", home]
    if icon and os.path.exists(icon):
        more += ["--icon", '"%s"' % icon]
    # 新智能体要接在豆包后面；Orca 里还没有豆包时，restore_chain.py 会先把它加进去
    script = "add_agent.py" if in_orca("doubao") else "restore_chain.py"
    return run_orca_tool("把「%s」加入 Orca" % label, script, more)


def uninstall(agent_id, name):
    return run_orca_tool("卸载「%s」" % name, "uninstall_agent.py", ["--id", json.dumps(agent_id)])


def do_action(row):
    if row["action"] == "install":
        return install(row["pkg"])
    if row["action"] == "repair":
        return repair_doubao()
    if row["action"] == "uninstall":
        return uninstall(row["id"], row["name"])
    if row["action"] == "add":
        agent = row.get("agent")
        if agent in BRIDGED:  # 桥接接入的：参数是固定的
            label, command, home, icon = BRIDGED[agent]
            return add_to_orca(agent, label, command, ["--acp"], home, icon)
        return add_to_orca(agent, row.get("label") or agent, row["command"], row["args"])
    return False, "这一项没有可执行的操作"


# ---------------------------------------------------------------- 窗口

def run_gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    root = tk.Tk()
    root.title("orca智能体增加")
    # 打开工具时顺手在后台清掉攒下来的旧备份（每类只留最近几份）
    try:
        import backups
        backups.rotate_async()
    except Exception:
        pass
    root.geometry("1060x620")
    root.option_add("*Font", ("Microsoft YaHei UI", 10))

    top = ttk.Frame(root, padding=12)
    top.pack(fill="x")
    ttk.Label(top, text="程序路径（不填则扫描全部）").grid(row=0, column=0, sticky="w")
    entry = ttk.Entry(top, width=34)
    entry.grid(row=0, column=1, padx=8)
    ttk.Label(top, text="启动参数").grid(row=1, column=0, sticky="w", pady=(6, 0))
    args_entry = ttk.Entry(top, width=34)
    args_entry.insert(0, "--acp")
    args_entry.grid(row=1, column=1, padx=8, pady=(6, 0))
    ttk.Label(top, text="显示名（可不填）").grid(row=1, column=3, sticky="e", pady=(6, 0))
    label_entry = ttk.Entry(top, width=16)
    label_entry.grid(row=1, column=4, sticky="w", padx=8, pady=(6, 0))

    def browse():
        chosen = filedialog.askopenfilename(title="选择智能体程序",
                                            filetypes=[("程序", "*.exe *.cmd *.bat"), ("所有文件", "*.*")])
        if chosen:
            entry.delete(0, "end")
            entry.insert(0, chosen)

    ttk.Button(top, text="浏览…", command=browse).grid(row=0, column=3, padx=(8, 0), columnspan=2, sticky="w")

    columns = ("name", "state", "note")
    table = ttk.Treeview(root, columns=columns, show="headings", selectmode="browse")
    for col, text, width in (("name", "智能体", 230), ("state", "状态", 120), ("note", "说明", 640)):
        table.heading(col, text=text)
        table.column(col, width=width, anchor="w")
    table.pack(fill="both", expand=True, padx=12)

    bottom = ttk.Frame(root, padding=(12, 6, 12, 12))
    bottom.pack(fill="x")
    status = tk.StringVar(value="点「扫描」开始。")
    ttk.Label(bottom, textvariable=status).pack(side="left")

    def open_restore():
        """列出每次操作之前留下的备份，选一个就把 Orca 还原成那时的状态。"""
        import backups
        rows = backups.list_backups()
        if not rows:
            messagebox.showinfo("复原", "现在没有可用的备份。\n\n每次「加入」「修复」之前都会自动留一份，做过一次操作后这里就会有。", parent=root)
            return
        win = tk.Toplevel(root)
        win.title("复原 Orca")
        win.transient(root)
        win.geometry("760x320")
        ttk.Label(win, padding=(12, 12, 12, 6),
                  text="每一次「加入」「修复」之前的 Orca 都留了一份。选中一份，Orca 会还原成那时的状态。").pack(fill="x")
        lb = tk.Listbox(win, font=("Microsoft YaHei UI", 10), activestyle="none")
        lb.pack(fill="both", expand=True, padx=12)
        for r in rows:
            lb.insert("end", "%s    %s" % (r["when"], r["label"] or "（旧备份，没记录是哪次操作）"))
        lb.selection_set(0)
        where = tk.StringVar(value=rows[0]["path"])
        ttk.Label(win, textvariable=where, padding=(12, 6, 12, 6)).pack(fill="x")

        def pick(_e=None):
            sel = lb.curselection()
            if sel:
                where.set(rows[sel[0]]["path"])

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
            ok, msg = run_orca_tool("复原 Orca", "restore_backup.py", ['"%s"' % r["path"]])
            status.set(msg or "已在新的命令行窗口中开始复原，完成后点「重新扫描」。")

        def back_to_original():
            if not messagebox.askyesno(
                    "确认回到原版",
                    "将把 Orca 还原成原版：所有后加的智能体（豆包、千问办公等）都会从下拉框里消失。\n\n"
                    "Orca 会自动关闭并重启。回退之前的状态会留一份备份，\n想找回时回到这个列表选最上面那份即可。\n\n是否继续？",
                    parent=win):
                return
            win.destroy()
            ok, msg = run_orca_tool("回到原版 Orca", "backups.py", ["--restore-original"])
            status.set(msg or "已在新的命令行窗口中开始，完成后点「重新扫描」。")

        bar = ttk.Frame(win, padding=(12, 6, 12, 12))
        bar.pack(fill="x")
        ttk.Button(bar, text="回到原版 Orca（全部去掉）", command=back_to_original).pack(side="left")
        ttk.Button(bar, text="复原到选中的状态", command=go).pack(side="right")
        ttk.Button(bar, text="关闭", command=win.destroy).pack(side="right", padx=8)

    def act():
        sel = table.selection()
        if not sel:
            return
        row = table.item(sel[0])["values"] and rows_by_id.get(sel[0])
        if not row:
            return
        if row["action"] == "install":
            cmd = "npm install -g %s@latest" % row["pkg"]
            if not messagebox.askyesno("确认安装", "将执行：\n\n%s\n\n是否继续？" % cmd, parent=root):
                return
        elif row["action"] == "repair":
            if not messagebox.askyesno("确认修复",
                                       "将重新把豆包注入 Orca。\n\n会先备份原版，过程中 Orca 会自动重启。是否继续？",
                                       parent=root):
                return
        elif row["action"] == "uninstall":
            more = ""
            if row["id"] == "doubao" and in_orca("qwenwork"):
                more = "\n\n注意：千问办公是接在豆包后面的，会提示不能单独卸载豆包。\n要全部去掉请用「复原…」里的「回到原版 Orca」。"
            if not messagebox.askyesno("确认卸载",
                                       "将把「%s」从 Orca 的智能体下拉框里去掉，其余的智能体会自动重新加入。\n\n"
                                       "Orca 会自动关闭并重启几次，需要几分钟，期间请不要关 Orca。\n"
                                       "卸载前的状态会留一份备份，反悔时可在「复原…」里找回。%s\n\n是否继续？"
                                       % (row["name"], more), parent=root):
                return
        elif row["action"] == "add":
            extra = "" if in_orca("doubao") else "\n\nOrca 里还没有豆包，会先自动加入豆包再加入它，Orca 会重启两次。"
            how = ""
            if row.get("command"):
                how = "\n\nOrca 以后会用这条命令启动它：\n%s %s" % (row["command"], " ".join(row["args"]))
            if not messagebox.askyesno("确认加入 Orca",
                                       "将把「%s」加入 Orca 的智能体下拉框。\n\n会先备份，过程中 Orca 会自动重启；"
                                       "任何一步出错都会自动还原。%s%s\n\n是否继续？" % (row["name"], extra, how), parent=root):
                return
        ok, msg = do_action(row)
        status.set(msg or "已在新的命令行窗口中开始，完成后点「重新扫描」。")

    action_btn = ttk.Button(bottom, text="安装 / 修复 / 加入 / 卸载", command=act, state="disabled")
    action_btn.pack(side="right")
    ttk.Button(bottom, text="复原…", command=open_restore).pack(side="left", padx=(12, 0))

    rows_by_id = {}
    # 扫描在后台线程跑，结果放进队列，由窗口这边定时取（Tk 的界面只能由主线程操作）。
    inbox = queue.Queue()

    def run_scan():
        status.set("正在扫描…")
        path = entry.get().strip().strip('"')
        args = tuple(a for a in args_entry.get().split() if a) or ("--acp",)
        label = label_entry.get().strip()
        threading.Thread(target=work, args=(path, args, label), daemon=True).start()

    def work(path, args, label):
        try:
            inbox.put(scan_all(path or None, args, label))
        except Exception as e:  # 出错也要让窗口知道，不能一直停在「正在扫描」
            inbox.put([_row("error", "扫描出错", "失败", repr(e))])

    def pump():
        try:
            show(inbox.get_nowait())
        except queue.Empty:
            root.after(100, pump)

    def show(rows):
        table.delete(*table.get_children())
        rows_by_id.clear()
        for r in rows:
            rows_by_id[table.insert("", "end", values=(r["name"], r["state"], r["note"]))] = r
        n_ok = sum(1 for r in rows if r["state"] in ("已安装", "已就绪", "已加入 Orca"))
        status.set("共 %d 项，已就绪 %d 项。选中一项后可执行右侧按钮。" % (len(rows), n_ok))
        action_btn.configure(state="normal" if any(r["action"] for r in rows) else "disabled")

    ttk.Button(top, text="扫描", command=run_scan).grid(row=0, column=5, padx=(8, 0))
    ttk.Button(bottom, text="重新扫描", command=run_scan).pack(side="right", padx=8)
    entry.bind("<Return>", lambda e: run_scan())
    pump()
    run_scan()
    root.mainloop()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan", nargs="?", const="", help="不开窗口，只扫描")
    ap.add_argument("--gui", action="store_true", help="打开窗口（默认）")
    a = ap.parse_args()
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
