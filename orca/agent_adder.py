# -*- coding: utf-8 -*-
"""agent_adder.py —「orca智能体增加」桌面工具。

双击桌面上的「orca智能体增加」，在窗口里填一个程序路径（不填就扫描全部），点「扫描」：

  * Orca 自带的智能体（Claude、Codex、DeepSeek 等）：报告装没装。
    没装、而且 Orca 自己给出了 npm 包名的，可以一键安装。
  * 豆包 / WorkBuddy：检查桥接是否就绪；豆包不在 Orca 下拉框里时可以一键修复。
  * 别的程序：试一下它是否支持 ACP 协议（Orca 和智能体对话用的协议）。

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


def _row(aid, name, state, note, action=None, pkg=None):
    return {"id": aid, "name": name, "state": state, "note": note, "action": action, "pkg": pkg}


def scan_builtin(aid, name, cmd, pkg):
    found = shutil.which(cmd)
    if found:
        return _row(aid, name, "已安装", found)
    if pkg:
        return _row(aid, name, "未安装", "可自动安装：npm install -g " + pkg, action="install", pkg=pkg)
    return _row(aid, name, "未安装", "Orca 没有给出安装命令，需要按官方方式安装")


def scan_doubao():
    in_orca = b"DoubaoAgentSpecOrca=" in _read_asar()
    shim = os.path.join(NPM_DIR, "doubao.exe")
    if not in_orca:
        return _row("doubao", "豆包", "下拉框里没有",
                    "需要重新注入到 Orca（会自动备份并重启 Orca）", action="repair")
    if not os.path.exists(shim):
        return _row("doubao", "豆包", "缺少桥接", "运行仓库里的 install.cmd 重新安装桥接")
    return _row("doubao", "豆包", "已就绪", shim)


def scan_workbuddy():
    ok = all(os.path.exists(os.path.join(NPM_DIR, n)) for n in ("codebuddy.exe", "codebuddy.cmd"))
    if ok:
        return _row("workbuddy", "WorkBuddy", "已就绪", os.path.join(NPM_DIR, "codebuddy.exe"))
    return _row("workbuddy", "WorkBuddy", "缺少桥接", "运行仓库里的 install.cmd 重新安装桥接")


def probe_acp(path, timeout=15):
    """启动 <path> --acp，发一条 initialize，看它是否按 ACP 协议回话。返回 (是否支持, 说明)。"""
    argv = [path, "--acp"]
    if path.lower().endswith((".cmd", ".bat")):
        argv = ["cmd", "/c", path, "--acp"]
    try:
        p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError as e:
        return False, "启动失败：%s" % e.strerror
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
            name = agent.get("name") or os.path.splitext(os.path.basename(path))[0]
            return True, "握手成功，对方自称「%s」" % name
    p.kill()
    if reply.strip():
        return False, "有回话，但不是 ACP 协议：%s" % reply[:80].decode("utf-8", "replace").strip()
    return False, "15 秒内没有按 ACP 协议回话，不是可用的智能体程序"


def scan_all(path=None):
    if path and os.path.exists(path):
        stem = os.path.splitext(os.path.basename(path))[0].lower()
        if stem in ("doubao", "豆包"):
            return [scan_doubao()]
        if stem in ("workbuddy", "codebuddy"):
            return [scan_workbuddy()]
        for aid, name, cmd, pkg in BUILTIN:
            if stem == cmd.lower():
                return [scan_builtin(aid, name, cmd, pkg)]
        ok, note = probe_acp(path)
        return [_row("custom", os.path.basename(path), "支持 ACP" if ok else "无法识别", note)]
    return ([scan_builtin(*a) for a in BUILTIN] + [scan_doubao(), scan_workbuddy()])


# ---------------------------------------------------------------- 动作

def _open_console(title, command, env=None):
    """开一个看得见的命令行窗口执行 command，结束后窗口保留，方便看输出。"""
    subprocess.Popen(["cmd", "/c", "start", title, "cmd", "/k", command], env=env,
                     cwd=HERE, creationflags=subprocess.CREATE_NEW_CONSOLE)


def install(pkg):
    npm = shutil.which("npm")
    if not npm:
        return False, "没有找到 npm。需要先安装 Node.js（https://nodejs.org），装完重新扫描。"
    _open_console("安装 " + pkg, "npm install -g %s@latest" % pkg)
    return True, ""


def repair_doubao():
    script = os.path.join(HERE, "restore_doubao.py")
    if not os.path.exists(script):
        return False, "找不到 %s" % script
    env = dict(os.environ)
    if not env.get("NODE_EXE"):
        hits = glob.glob(os.path.expandvars(r"%USERPROFILE%\.workbuddy\binaries\node\versions\*\node.exe"))
        if not hits:
            return False, "找不到 node.exe，无法重新打包 Orca。"
        env["NODE_EXE"] = sorted(hits)[-1]
    env.setdefault("PWSH", shutil.which("pwsh") or "pwsh")
    py = sys.executable.replace("pythonw.exe", "python.exe")
    _open_console("修复 Orca 里的豆包", '"%s" "%s"' % (py, script), env)
    return True, ""


def do_action(row):
    if row["action"] == "install":
        return install(row["pkg"])
    if row["action"] == "repair":
        return repair_doubao()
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
    root.geometry("1060x620")
    root.option_add("*Font", ("Microsoft YaHei UI", 10))

    top = ttk.Frame(root, padding=12)
    top.pack(fill="x")
    ttk.Label(top, text="程序路径（不填则扫描全部）").grid(row=0, column=0, sticky="w")
    entry = ttk.Entry(top, width=34)
    entry.grid(row=0, column=1, padx=8)

    def browse():
        chosen = filedialog.askopenfilename(title="选择智能体程序",
                                            filetypes=[("程序", "*.exe *.cmd *.bat"), ("所有文件", "*.*")])
        if chosen:
            entry.delete(0, "end")
            entry.insert(0, chosen)

    ttk.Button(top, text="浏览…", command=browse).grid(row=0, column=2)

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
        ok, msg = do_action(row)
        status.set(msg or "已在新的命令行窗口中开始，完成后点「重新扫描」。")

    action_btn = ttk.Button(bottom, text="安装 / 修复选中项", command=act, state="disabled")
    action_btn.pack(side="right")

    rows_by_id = {}
    # 扫描在后台线程跑，结果放进队列，由窗口这边定时取（Tk 的界面只能由主线程操作）。
    inbox = queue.Queue()

    def run_scan():
        status.set("正在扫描…")
        path = entry.get().strip().strip('"')
        threading.Thread(target=work, args=(path,), daemon=True).start()

    def work(path):
        try:
            inbox.put(scan_all(path or None))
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
        n_ok = sum(1 for r in rows if r["state"] in ("已安装", "已就绪"))
        status.set("共 %d 项，已就绪 %d 项。选中一项后可执行右侧按钮。" % (len(rows), n_ok))
        action_btn.configure(state="normal" if any(r["action"] for r in rows) else "disabled")

    ttk.Button(top, text="扫描", command=run_scan).grid(row=0, column=3, padx=(8, 0))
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
