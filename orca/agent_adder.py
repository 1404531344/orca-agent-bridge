# -*- coding: utf-8 -*-
"""agent_adder.py —「orca智能体增加」桌面工具。

双击桌面上的「orca智能体增加」，在窗口里填一个程序路径（不填就扫描全部），点「扫描」。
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


def in_orca(agent_id):
    """Orca 的名单里有没有这个智能体（名单写在 Orca 主程序 app.asar 里）。"""
    spec = agent_id[:1].upper() + agent_id[1:] + "AgentSpecOrca="
    return spec.encode() in _read_asar()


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
    return [scan_doubao(), scan_workbuddy(), scan_qwenwork()]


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
    """现用的 Orca 是不是 1.4.299 这一版的写法（智能体条目登记位置变了，要走另一套脚本）。"""
    global _LAYOUT
    if _LAYOUT is None:
        try:
            out = subprocess.run([sys.executable.replace("pythonw.exe", "python.exe"),
                                  os.path.join(HERE, "orca_chain_14299.py"), "list"],
                                 capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120).stdout
            _LAYOUT = "是 1.4.299 的写法" in out
        except Exception:
            _LAYOUT = False
    return _LAYOUT


_LAYOUT = None


def add_to_orca(agent_id, label, command, args, home="", icon=""):
    if is_14299():
        # 1.4.299：从同一版本的原版副本重做一份，名单 = 已有的 + 这一个；会自动备份并重启 Orca
        more = ["add", "--id", json.dumps(agent_id)]
        if agent_id not in ("doubao", "qwenwork", "workbuddy"):
            more += ["--label", json.dumps(label, ensure_ascii=False), "--command", "%s=%s" % (agent_id, command)]
        if not icon and agent_id not in ("doubao", "qwenwork", "workbuddy"):
            return False, "1.4.299 上新加的智能体需要图标（--icon 选一个 png 文件）"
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
        return add_to_orca(agent, row.get("label") or agent, row["command"], row["args"])
    return False, "这一项没有可执行的操作"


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


def _bridge_proc(script):
    """带 --acp 跑着的桥进程。返回 (pid, 起始时间, 脚本完整路径, env) 或 None。"""
    try:
        import psutil
    except ImportError:
        return None
    best = None
    for p in psutil.process_iter(["pid", "cmdline", "create_time"]):
        try:
            argv = p.info.get("cmdline") or []
            hit = [a for a in argv if os.path.basename(a) == script]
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
    """这支桥的部署目录（window.lock / bridge.log 所在）。优先问运行中的进程。"""
    found = _bridge_proc(spec[2])
    if found:
        return os.path.dirname(found[2])
    root = _deploy_root()
    for name in spec[4]:
        p = os.path.join(root, name)
        if os.path.isdir(p):
            return p
    return os.path.join(root, spec[4][0])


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
                           text=True, encoding="utf-8", errors="replace", timeout=60)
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
        found = _bridge_proc(script)
        where = _bridge_dir(spec)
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

    bad = sum(1 for r in rows if r["level"] == "bad")
    add("ok" if bad == 0 else "bad", "结论",
        "全部正常" if bad == 0 else "%d 项需要处理" % bad,
        "" if bad == 0 else "红色的项按说明处理；体检只读，不会卸载或回滚已经加好的智能体")
    return rows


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
    root.geometry("1060x680")
    root.option_add("*Font", ("Microsoft YaHei UI", 10))

    top = ttk.Frame(root, padding=12)
    top.pack(fill="x")
    ttk.Label(top, text="程序路径（不填则扫描全部）").grid(row=0, column=0, sticky="w")
    entry = ttk.Entry(top, width=34)
    entry.grid(row=0, column=1, padx=8)
    ttk.Label(top, text="显示名（可不填）").grid(row=1, column=0, sticky="w", pady=(6, 0))
    label_entry = ttk.Entry(top, width=34)
    label_entry.grid(row=1, column=1, padx=8, pady=(6, 0), sticky="w")

    def browse():
        chosen = filedialog.askopenfilename(title="选择智能体程序",
                                            filetypes=[("程序", "*.exe *.cmd *.bat"), ("所有文件", "*.*")])
        if chosen:
            entry.delete(0, "end")
            entry.insert(0, chosen)

    ttk.Button(top, text="浏览…", command=browse).grid(row=0, column=3, padx=(8, 0), columnspan=2, sticky="w")
    ttk.Button(top, text="豆包分身", command=lambda: open_clone_dialog()).grid(row=1, column=3, padx=(8, 0), pady=(6, 0), columnspan=2, sticky="w")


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

        ttk.Label(frm, text="目录").grid(row=1, column=0, sticky="w", pady=(6, 0))
        base, n = "D:\\Doubao_分身", 2
        while os.path.isdir("%s%d" % (base, n)):
            n += 1
        dir_var = tk.StringVar(value="%s%d" % (base, n))
        ttk.Entry(frm, textvariable=dir_var, width=42).grid(row=1, column=1, padx=8, pady=(6, 0), sticky="w")

        log_box = tk.Text(frm, height=10, width=66, wrap="word")
        log_box.grid(row=3, column=0, columnspan=2, pady=(10, 0))

        def append(msg):
            log_box.insert("end", str(msg) + "\n")
            log_box.see("end")

        def post(msg):
            root.after(0, lambda m=msg: append(m))

        def do_create():
            btn.state(["disabled"])

            def work():
                try:
                    res = cd.create_clone(dir_var.get().strip(), name_var.get().strip(),
                                          do_bridge=True, log=post)
                    post("")
                    post("完成：%s（端口 %s）" % (res.get("name"), res.get("port")))
                    post("启动：%s" % res.get("starter"))
                except Exception as exc:
                    post("失败：%r" % (exc,))
                finally:
                    root.after(0, lambda: btn.state(["!disabled"]))

            threading.Thread(target=work, daemon=True).start()

        btn = ttk.Button(frm, text="创建", command=do_create)
        btn.grid(row=2, column=0, pady=(10, 0), sticky="w")
        ttk.Button(frm, text="关闭", command=dlg.destroy).grid(row=2, column=1, pady=(10, 0), sticky="w")

    columns = ("name", "state", "note")
    table = ttk.Treeview(root, columns=columns, show="headings", selectmode="browse", height=4)
    for col, text, width in (("name", "智能体", 230), ("state", "状态", 120), ("note", "说明", 640)):
        table.heading(col, text=text)
        table.column(col, width=width, anchor="w")
    table.pack(fill="both", expand=True, padx=12)

    # 体检面板：加入 / 卸载之后自动填，也可以随时点「体检」重跑（只读）
    health_box = ttk.LabelFrame(root, text="体检（只读，不改任何状态）", padding=(8, 4, 8, 6))
    health_box.pack(fill="x", padx=12, pady=(8, 0))
    # 体检默认隐藏（对日常使用没价值）：需要时设 ORCA_ADDER_HEALTH=1 再打开
    if os.environ.get("ORCA_ADDER_HEALTH") != "1":
        health_box.pack_forget()
    hbar = ttk.Frame(health_box)
    hbar.pack(fill="x")
    health_status = tk.StringVar(value="还没体检。")
    ttk.Label(hbar, textvariable=health_status).pack(side="left")
    hwrap = ttk.Frame(health_box)
    hwrap.pack(fill="both", expand=True, pady=(4, 0))
    hcols = ("item", "state", "why")
    htable = ttk.Treeview(hwrap, columns=hcols, show="headings", height=6, selectmode="none")
    for col, text, width in (("item", "项目", 180), ("state", "结果", 190), ("why", "说明", 620)):
        htable.heading(col, text=text)
        htable.column(col, width=width, anchor="w")
    htable.tag_configure("bad", foreground="#c00000")
    htable.tag_configure("warn", foreground="#a05a00")
    hsb = ttk.Scrollbar(hwrap, orient="vertical", command=htable.yview)
    htable.configure(yscrollcommand=hsb.set)
    htable.pack(side="left", fill="both", expand=True)
    hsb.pack(side="right", fill="y")

    bottom = ttk.Frame(root, padding=(12, 6, 12, 12))
    bottom.pack(fill="x")
    status = tk.StringVar(value="点「扫描」开始。")
    ttk.Label(bottom, textvariable=status).pack(side="left")

    health_inbox = queue.Queue()

    def health_work():
        try:
            health_inbox.put(("ok", health_rows()))
        except Exception as e:
            health_inbox.put(("err", repr(e)))

    def run_health(note=None):
        health_status.set(note or "正在体检…（只读，逐项查端口 / 窗口锁 / 桥进程 / 身份 / 日志）")
        threading.Thread(target=health_work, daemon=True).start()

    def health_pump():
        try:
            kind, payload = health_inbox.get_nowait()
        except queue.Empty:
            root.after(150, health_pump)
            return
        htable.delete(*htable.get_children())
        if kind == "err":
            htable.insert("", "end", values=("体检出错", "失败", payload), tags=("bad",))
            health_status.set("体检出错：%s" % payload)
        else:
            bad = 0
            for r in payload:
                tags = ()
                if r["level"] == "bad":
                    tags = ("bad",)
                    bad += 1
                elif r["level"] == "warn":
                    tags = ("warn",)
                htable.insert("", "end", values=(r["item"], r["state"], r["why"]), tags=tags)
            health_status.set("体检完成：全部正常。" if bad == 0 else "体检完成：%d 项需要处理（红色）。" % bad)
        root.after(150, health_pump)

    def health_after_action():
        """加入 / 卸载之后 Orca 会重启，等它回来再自动体检；最多盯 3 分钟，可随时手动重跑。"""
        run_health("操作已开始，Orca 重启期间先体检一次，之后自动复查…")

        def loop():
            end = time.time() + 180
            while True:
                try:
                    rows = health_rows()
                except Exception:
                    return
                health_inbox.put(("ok", rows))
                if any(r["level"] == "bad" for r in rows) is False or time.time() >= end:
                    return
                time.sleep(8)

        threading.Thread(target=loop, daemon=True).start()

    health_pump()

    def open_restore():
        """列出每次操作之前留下的备份，选一个就把 Orca 还原成那时的状态。"""
        import backups
        rows = backups.list_backups()
        if not rows:
            messagebox.showinfo("复原", "现在没有可用的备份。\n\n每次「加入」「卸载」之前都会自动留一份，做过一次操作后这里就会有。", parent=root)
            return
        win = tk.Toplevel(root)
        win.title("复原 Orca")
        win.transient(root)
        win.geometry("760x320")
        ttk.Label(win, padding=(12, 12, 12, 6),
                  text="每一次「加入」「卸载」之前的 Orca 都留了一份。选中一份，Orca 会还原成那时的状态。").pack(fill="x")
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
        if row["action"] == "uninstall":
            if not messagebox.askyesno("确认卸载",
                                       "将把「%s」从 Orca 的智能体下拉框里去掉，其余的智能体不受影响。\n\n"
                                       "Orca 会自动关闭并重启，需要几分钟，期间请不要关 Orca。\n"
                                       "卸载前的状态会留一份备份，反悔时可在「复原…」里找回。\n\n是否继续？"
                                       % row["name"], parent=root):
                return
        elif row["action"] == "add":
            how = ""
            if row.get("command"):
                how = "\n\nOrca 以后会用这条命令启动它：\n%s %s" % (row["command"], " ".join(row["args"]))
            if not messagebox.askyesno("确认加入 Orca",
                                       "将把「%s」加入 Orca 的智能体下拉框。\n\n会先备份，过程中 Orca 会自动重启；"
                                       "任何一步出错都会自动还原。%s\n\n是否继续？" % (row["name"], how), parent=root):
                return
        ok, msg = do_action(row)
        status.set(msg or "已在新的命令行窗口中开始，完成后点「重新扫描」。")
        if ok:
            health_after_action()

    action_btn = ttk.Button(bottom, text="加入 / 卸载", command=act, state="disabled")
    action_btn.pack(side="right")
    ttk.Button(bottom, text="复原…", command=open_restore).pack(side="left", padx=(12, 0))

    rows_by_id = {}
    # 扫描在后台线程跑，结果放进队列，由窗口这边定时取（Tk 的界面只能由主线程操作）。
    inbox = queue.Queue()

    def run_scan():
        status.set("正在扫描…")
        path = entry.get().strip().strip('"')
        args = DEFAULT_ARGS          # 启动参数固定用默认值，窗口里不再让用户填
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
        n_ok = sum(1 for r in rows if r["state"] in ("已就绪", "已在 Orca 里"))
        status.set("共 %d 项，已可用 %d 项。选中一项后可执行右侧按钮。" % (len(rows), n_ok))
        action_btn.configure(state="normal" if any(r["action"] for r in rows) else "disabled")

    ttk.Button(top, text="扫描", command=run_scan).grid(row=0, column=5, padx=(8, 0))
    ttk.Button(bottom, text="体检（只读）", command=lambda: run_health()).pack(side="right", padx=8)
    ttk.Button(bottom, text="重新扫描", command=run_scan).pack(side="right", padx=8)
    entry.bind("<Return>", lambda e: run_scan())
    pump()
    run_scan()
    run_health("打开工具先体检一次（只读）；「加入 / 卸载」之后会自动再体检。")
    root.mainloop()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan", nargs="?", const="", help="不开窗口，只扫描")
    ap.add_argument("--health", nargs="?", const=str(HEALTH_MINUTES), type=int,
                    help="不开窗口，只体检（只读）；可跟分钟数，默认 10")
    ap.add_argument("--gui", action="store_true", help="打开窗口（默认）")
    a = ap.parse_args()
    if a.health is not None:
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
        rows = health_rows(a.health or HEALTH_MINUTES)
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
