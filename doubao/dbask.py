# -*- coding: utf-8 -*-
"""dbask.py — 让别的程序（WorkBuddy / DSH / 你自己）指挥豆包。

豆包没有对外 API，这里走它自己的 CDP 页面（9222）：填字 → 点发送 → 等答案落定。
「豆包老是停下来」由本脚本兜：检测到它不再输出就补一句「继续」，连续补两轮没长进才停手。

用法
  python dbask.py --status                     # 只看状态，不发消息
  python dbask.py "问题"                        # 发问 + 等完整答案（默认最多补 3 次继续）
  python dbask.py "问题" --json                 # 同上，输出机器可读 JSON
  python dbask.py "问题" --no-continue          # 停了也不补
  python dbask.py "问题" --timeout 300 --max-continue 5 --idle 25
  python dbask.py "问题" --new                  # 先开新工作任务（任务模式，能读写文件）
  python dbask.py "问题" --attach-only          # 只等这条会话里已经在跑的回答（超时重试专用，不发送）

退出码：0 有答案；2 环境/连接问题；3 没等到答案；4 输入框有别人的草稿；6 额度用尽（豆包回了「积分已用完」）
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import requests
import websocket

CDP = os.environ.get("DOUBAO_CDP", "http://127.0.0.1:9222")
DIR = os.path.dirname(os.path.abspath(__file__))
# 2026-12-23 双会话并发底座：聊天独占登记（SQLite）+ Win32 命名互斥锁。
# 部署时 deploy_doubao.py 会把 session_core.py 同时放进 dbask 目录和桥目录。
for _sp in (DIR, os.environ.get("DOUBAO_BRIDGE_HOME") or ""):
    if _sp and os.path.isdir(_sp) and _sp not in sys.path:
        sys.path.insert(0, _sp)
try:
    import session_core as _sreg
except Exception as _sreg_err:
    _sreg = None
    try:
        sys.stderr.write("[dbask] session_core 未加载（退回仅文件锁）：%r\n" % (_sreg_err,))
    except Exception:
        pass

# 权限模式：fullAccess -> 切「全部允许」；其它（default 等）-> 切「按需确认」（云电脑确认由 approve_cloud_confirm 自动点允许一次）
PERM_MODE = "fullAccess"
# 本地电脑互斥锁的命名空间：同一台机器不同豆包分身各用各的电脑配额，主豆包与分身之间不互斥
_LOCAL_HOME_TAG = hashlib.md5(DIR.lower().encode("utf-8")).hexdigest()[:10]

DOM = json.load(open(os.path.join(DIR, "dom.json"), encoding="utf-8"))

SEL_EDITOR = DOM["editor"]
SEL_SEND = DOM["send"]
SEL_STOP = DOM["stop"]
SEL_BUSY = DOM["busy"]

# ---- 调试端口按需拉起 ----------------------------------------------------
# 豆包只认命令行 --remote-debugging-port（没有 WorkBuddy 那种环境变量开关），
# 快捷方式又不带参数。所以这里做一件事：**只有在有人真要用豆包、而豆包恰好
# 没在跑时**，才带端口把它拉起来。豆包已经在跑但没端口 → 绝不强杀重启
# （那会打断你正在进行的对话）。
DOUBAO_EXE = os.environ.get("DOUBAO_EXE", r"D:\doubao\app\Doubao.exe")
DOUBAO_PORT = int(os.environ.get("DOUBAO_CDP_PORT", "9222"))
AUTOLAUNCH = os.environ.get("DOUBAO_NO_AUTOLAUNCH", "").strip().lower() not in (
    "1", "true", "yes", "on")


def _cdp_alive() -> bool:
    try:
        requests.get(CDP + "/json/version", timeout=2)
        return True
    except Exception:
        return False


def _doubao_running() -> bool:
    """豆包主程序是否在跑（排除 npm 里那个同名的 doubao.exe 桥）。"""
    if os.name != "nt":
        return False
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='Doubao.exe'\" | "
             "Where-Object { $_.ExecutablePath -like 'D:\\doubao\\app*' } | "
             "Select-Object -First 1 -ExpandProperty ProcessId"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            encoding="utf-8", errors="replace", timeout=25,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
        return bool(out)
    except Exception:
        return False


def ensure_doubao_with_port(wait=90) -> bool:
    """确保 9222 可用。返回 True=可用，False=需要你手动重启豆包。"""
    if _cdp_alive():
        return True
    if _doubao_running():
        return False          # 在跑但没端口：不碰它
    if not AUTOLAUNCH or not os.path.exists(DOUBAO_EXE):
        return False
    try:
        flags = (getattr(subprocess, "DETACHED_PROCESS", 0)
                 | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        subprocess.Popen(
            [DOUBAO_EXE, "--remote-debugging-port=%d" % DOUBAO_PORT],
            cwd=os.path.dirname(DOUBAO_EXE), creationflags=flags,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL)
    except Exception:
        return False
    t0 = time.time()
    while time.time() - t0 < wait:
        if _cdp_alive():
            return True
        time.sleep(1.5)
    return False


def _drop_file(path: str) -> bool:
    """释放一个运行时文件：先 os.remove；本机对 D 盘删除可能返回成功但文件还在，
    这时改名成同目录的 .removed-*.bak（内容保留），确保原路径能被重新占用。"""
    try:
        os.remove(path)
    except OSError:
        pass
    if not os.path.exists(path):
        return True
    for _i in range(3):
        dst = "%s.removed-%d-%d-%d.bak" % (path, os.getpid(), int(time.time() * 1000), _i)
        try:
            os.replace(path, dst)
        except OSError:
            pass
        if not os.path.exists(path):
            return True
        time.sleep(0.1)
    return not os.path.exists(path)


def _write_json_atomic(path: str, data, indent=None) -> None:
    """先写同目录临时文件再 os.replace：读写并发/进程被杀时不会留下半截 JSON。"""
    d = os.path.dirname(os.path.abspath(path)) or "."
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    tmp = "%s.tmp-%d-%d" % (path, os.getpid(), time.time_ns())
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=indent)
            try:
                f.flush()
                os.fsync(f.fileno())
            except Exception:
                pass
        last = None
        for _i in range(10):
            try:
                os.replace(tmp, path)
                return
            except OSError as e:
                last = e
                time.sleep(0.05 * min(_i + 1, 4))
        raise last or OSError("os.replace 失败")
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


# ---- 桥专用窗口 ----------------------------------------------------------
# 豆包桌面本来只有一个窗口，桥和你共用它：桥每次发问、等答案时都要把窗口钉回
# 自己那条会话，你点到别的会话就会被拽回来（2026-12-06 用户反馈「一直锁定那个
# 会话，点不了其他会话」）。现在桥自己另开一个豆包窗口干活，你的窗口随你怎么点。
# 环境变量 DOUBAO_OWN_WINDOW=0 可退回原来的共用窗口方式。
OWN_WINDOW = os.environ.get("DOUBAO_OWN_WINDOW", "1").strip().lower() not in (
    "0", "false", "no", "off")
WIN_FILE = os.path.join(DIR, "bridge_window.json")
WIN_NAME = "db-bridge-window"
# ---- 每个会话一个窗口（2026-12-10）-------------------------------------------------
# 上面说的「桥专用窗口」整条线只有一个，几个桥（机器人的对话、群对话）轮流用它。
# 实测同一份豆包可以开多个窗口、同时生成，所以改成：桥用 --win-key 告诉本轮属于哪个
# 会话，每个会话各开、各认各的窗口，锁和停止标记也按会话分开，互不排队。
# 没传 --win-key（人工运行、旧版桥）时一切照旧：共用原来那一个窗口、原来那把锁。
WIN_KEY = ""                                   # 本轮属于哪个会话；空 = 共用方式
WANT_CHAT = ""                                 # 本轮要钉的豆包会话号（--chat-id）
WIN_DIR = os.path.join(DIR, "bridge_windows")  # 各会话窗口的登记，一个会话一个文件


def _target_owner_key(target_id, current_key="") -> str:
    """这个浏览器标签页 targetId 是不是已经登记在**别的会话**名下（且对方桥进程还活着）。

    2026-12-23 串会话根因之一：窗口的 window.name 为空时，_find_chat_page 按 URL 里的 chat_id
    找窗口，会把另一个会话正开着的窗口抢过来并改登记成自己的名字。
    """
    tid = str(target_id or "").strip()
    if not tid:
        return ""
    cur = ""
    if current_key:
        cur = os.path.normcase(os.path.abspath(
            os.path.join(WIN_DIR, _safe_key(current_key) + ".json")))
    try:
        for fp in glob.glob(os.path.join(WIN_DIR, "*.json")):
            if cur and os.path.normcase(os.path.abspath(fp)) == cur:
                continue
            try:
                with open(fp, encoding="utf-8") as f:
                    rec = json.load(f) or {}
            except Exception:
                continue
            if str(rec.get("targetId") or "") != tid:
                continue
            pid = int(rec.get("pid") or 0)
            if not pid or _pid_alive(pid):
                return os.path.basename(fp)[:-5]
    except Exception:
        pass
    return ""


def _safe_key(key=None) -> str:
    """会话键只留文件名能用的字符。不传就用本轮的 WIN_KEY。"""
    k = WIN_KEY if key is None else key
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(k or ""))


def _win_file(key=None) -> str:
    k = _safe_key(key)
    return os.path.join(DIR, "bridge_window.json") if not k else os.path.join(WIN_DIR, k + ".json")


def _win_name(key=None) -> str:
    k = _safe_key(key)
    return WIN_NAME if not k else "%s:%s" % (WIN_NAME, k)


def _side_file(name: str, key=None) -> str:
    """按会话分开的文件（锁、停止标记）。共用方式用原名；分会话的在扩展名前加会话键。"""
    k = _safe_key(key)
    if not k:
        return os.path.join(DIR, name)
    root, ext = os.path.splitext(name)
    return os.path.join(DIR, "%s-%s%s" % (root, k, ext))


def _is_clone() -> bool:
    """这份取字脚本是不是给「豆包分身」用的：看它连的调试端口是不是主豆包的 9222。

    分身和主豆包的程序名、窗口样子完全一样，只有端口不同。分身那个豆包本来就是
    给机器人用的，不需要再替桥单独开一个窗口；主豆包是人在用的，桥要另开一个
    窗口才不会把人正在看的对话拽走。
    """
    if os.environ.get("DOUBAO_CLONE", "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    m = re.search(r":(\d+)\s*$", CDP)
    return bool(m) and m.group(1) != "9222"


def _chat_pages():
    return [t for t in requests.get(CDP + "/json/list", timeout=3).json()
            if t.get("type") == "page" and "doubao-chat" in (t.get("url") or "")]


def _eval_on(t, expr, timeout=8):
    ws = websocket.create_connection(t["webSocketDebuggerUrl"], suppress_origin=True,
                                     max_size=None, timeout=timeout)
    try:
        ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate",
                            "params": {"expression": expr, "returnByValue": True}}))
        while True:
            m = json.loads(ws.recv())
            if m.get("id") == 1:
                return (m.get("result") or {}).get("result", {}).get("value")
    finally:
        ws.close()


def _browser_call(method, params):
    v = requests.get(CDP + "/json/version", timeout=3).json()
    ws = websocket.create_connection(v["webSocketDebuggerUrl"], suppress_origin=True, timeout=15)
    try:
        ws.send(json.dumps({"id": 1, "method": method, "params": params}))
        while True:
            m = json.loads(ws.recv())
            if m.get("id") == 1:
                if "error" in m:
                    raise RuntimeError(str(m["error"])[:200])
                return m.get("result") or {}
    finally:
        ws.close()


def _save_win(tid: str, hwnd: int | None = None, key=None, native=None) -> None:
    """记下这个会话的窗口。pid 是拉起本轮的桥：桥不在了、又没人用着，这个窗口就可以收掉。

    native=True 表示这是用浏览器级 Target.createTarget 开的「豆包原生窗口」（标题是「豆包」或
    「<会话名> - 豆包」，不带「豆包浏览器」字样），靠登记文件 + 进程 PID 归属识别，不碰用户主窗口。
    """
    path = _win_file(key)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        old = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                old = json.load(f) or {}
        try:
            owner = int(os.environ.get("DBASK_PARENT_PID") or 0) or os.getpid()
        except Exception:
            owner = os.getpid()
        nat = bool(old.get("native")) if native is None else bool(native)
        data = {"targetId": tid, "hwnd": old.get("hwnd") if hwnd is None else hwnd, "pid": owner,
                "ts": time.time(), "native": nat}
        _write_json_atomic(path, data)
    except Exception:
        pass


def _is_own_pid_hwnd(hwnd: int) -> bool:
    """这个窗口句柄属于当前调试端口对应的豆包实例（防止句柄被系统回收后误认别的程序窗口）。"""
    if os.name != "nt" or not hwnd:
        return False
    try:
        import ctypes
        from ctypes import wintypes
        u32 = ctypes.windll.user32
        if not u32.IsWindow(wintypes.HWND(hwnd)):
            return False
        pid = wintypes.DWORD(0)
        u32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        own = _own_pids()
        return bool(own and pid.value in own)
    except Exception:
        return False


def _registered_hwnds(exclude_key=None) -> set:
    """其它会话已经登记占用的有效窗口句柄集合，新开窗口挑句柄时绝不选到这些。"""
    out = set()
    if os.name != "nt":
        return out
    try:
        import ctypes
        from ctypes import wintypes
        u32 = ctypes.windll.user32
        skip = (_safe_key(exclude_key) + ".json") if exclude_key is not None else None
        for fn in os.listdir(WIN_DIR):
            if not fn.endswith(".json") or fn == skip:
                continue
            try:
                with open(os.path.join(WIN_DIR, fn), encoding="utf-8") as f:
                    rec = json.load(f) or {}
                h = int(rec.get("hwnd") or 0)
                if h and u32.IsWindow(wintypes.HWND(h)):
                    out.add(h)
            except Exception:
                continue
    except Exception:
        pass
    return out


def _sweep_dead_windows(pages) -> None:
    """收掉已经没人用的会话窗口。

    一个会话窗口登记里的桥已经退出、而且没有哪一轮正在用它（它自己的锁没人握着），
    就把这个窗口关掉、登记删掉。Orca 重启后同一个会话会换一个新的桥进程，
    这种窗口会被当成没人用而关掉，下次发问再开一个，不影响使用。
    """
    if not _safe_key():
        return
    try:
        names = os.listdir(WIN_DIR)
    except Exception:
        return
    by_id = {t.get("id"): t for t in pages}
    for fn in names:
        if not fn.endswith(".json"):
            continue          # 跳过 .removed-*.bak 历史残留，绝不反复改名套娃
        try:
            if fn == _safe_key() + ".json":
                continue                        # 自己的这个不动
            with open(os.path.join(WIN_DIR, fn), encoding="utf-8") as f:
                rec = json.load(f) or {}
            tid = rec.get("targetId") or ""
            if _sreg is not None and fn[:-5] != _safe_key():
                try:
                    if _sreg.session_chat(fn[:-5]):
                        continue   # 别的活跃会话在 session_core 里有独占聊天绑定，绝不跨会话收它的窗口
                except Exception:
                    pass
            if not tid or tid not in by_id:
                _drop_file(os.path.join(WIN_DIR, fn))   # 窗口早就没了，只清登记
                continue
            try:
                ts = float(rec.get("ts") or 0)
            except Exception:
                ts = 0.0
            if not ts:                       # 旧记录没有 ts，退回看登记文件最近修改时间
                try:
                    ts = os.path.getmtime(os.path.join(WIN_DIR, fn))
                except Exception:
                    ts = 0.0
            if ts and time.time() - ts < 7200:
                continue                        # 最近用过的窗口不抢收（共用一座豆包时别把另一支 bot 的窗口收掉）
            if _win_in_use(fn[:-5]):
                continue                        # 有一轮正在用它
            if _pid_alive(int(rec.get("pid") or 0)):
                continue                        # 它的桥还在
            _browser_call("Target.closeTarget", {"targetId": tid})
            _drop_file(os.path.join(WIN_DIR, fn))
            log("收掉没人用的会话窗口：%s" % fn[:-5])
        except Exception as e:
            log("收会话窗口 %s 没成功：%r" % (fn, e))


def _win_hwnds():
    """这个豆包（或分身）自己的所有顶层窗口句柄。查不到进程编号时返回空列表。"""
    if os.name != "nt":
        return []
    try:
        import ctypes
        from ctypes import wintypes

        u32 = ctypes.windll.user32
        own = set(_own_pids())
        if not own:
            return []
        out = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, _lp):
            pid = wintypes.DWORD(0)
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in own and u32.GetWindowTextLengthW(hwnd):
                out.append(hwnd)
            return True

        u32.EnumWindows(_cb, 0)
        return out
    except Exception:
        return []


def _win_title(hwnd: int) -> str:
    if os.name != "nt" or not hwnd:
        return ""
    try:
        import ctypes
        from ctypes import wintypes
        u32 = ctypes.windll.user32
        buf = ctypes.create_unicode_buffer(256)
        u32.GetWindowTextW(wintypes.HWND(hwnd), buf, 256)
        return buf.value
    except Exception:
        return ""


def _is_browser_window(hwnd: int) -> bool:
    """只有标题带「豆包浏览器」的才是桥专用窗口；用户主豆包窗口不带这个后缀。"""
    return bool(hwnd) and "豆包浏览器" in _win_title(hwnd)


def _registered_browser_target(tid: str) -> bool:
    """这个页面是不是已经登记在 bridge_windows 里、且登记窗口确实是豆包浏览器窗口。"""
    if not tid:
        return False
    try:
        for fn in os.listdir(WIN_DIR):
            if not fn.endswith(".json"):
                continue
            try:
                with open(os.path.join(WIN_DIR, fn), encoding="utf-8") as f:
                    rec = json.load(f) or {}
                if (rec.get("targetId") or "") != tid:
                    continue
                hwnd = int(rec.get("hwnd") or 0)
                if hwnd and (_is_browser_window(hwnd) or (rec.get("native") and _is_own_pid_hwnd(hwnd))):
                    return True
            except Exception:
                continue
    except Exception:
        pass
    return False


def _app_busy(cdp) -> bool:
    """这个豆包里有没有任务正在生成。

    cdp.busy() 只看桥连着的那个页面。生成中的任务如果显示在别的窗口（用户自己开的
    那个），桥这个页面上就没有停止按钮，会被当成空闲。所以再把这个豆包的其他对话页
    也看一遍（只读）。

    本轮有自己的会话窗口时不用看别的窗口：别的窗口在生成，不影响这一轮（实测两边
    可以同时生成）；照老办法看的话，会把「别的会话在忙」错当成「我这句话被排队了」。
    """
    try:
        if cdp.busy():
            return True
    except Exception:
        pass
    if _safe_key():
        return False
    try:
        mine = getattr(cdp, "tid", "") or ""
        for t in _chat_pages():
            if t.get("id") == mine:
                continue
            if _eval_on(t, "!![...document.querySelectorAll(%r)].filter(b=>b.offsetParent!==null).length"
                        % SEL_STOP):
                return True
    except Exception:
        pass
    return False


def _minimize_own_window(tid: str, hwnd: int) -> None:
    """把桥自己的专用窗口最小化，不激活、不抢前台。"""
    try:
        wid = _browser_call("Browser.getWindowForTarget", {"targetId": tid}).get("windowId")
        if wid:
            _browser_call("Browser.setWindowBounds",
                          {"windowId": wid, "bounds": {"windowState": "minimized"}})
    except Exception as e:
        log("最小化专用窗口（调试接口）没成功：%r" % (e,))
    if hwnd and os.name == "nt":
        try:
            import ctypes

            for _ in range(10):            # 窗口可能还没显示出来，最多等 3 秒
                if ctypes.windll.user32.IsIconic(hwnd):
                    return
                ctypes.windll.user32.ShowWindow(hwnd, 7)      # SW_SHOWMINNOACTIVE
                time.sleep(0.3)
        except Exception as e:
            log("最小化专用窗口没成功（会出现在屏幕上）：%r" % (e,))


def _own_hwnd(cdp) -> int | None:
    """桥专用窗口的系统窗口句柄；桥这次连的不是专用窗口时返回 None。"""
    try:
        import ctypes

        with open(_win_file(), encoding="utf-8") as f:
            saved = json.load(f) or {}
        tid = saved.get("targetId") or ""
        if not tid or tid != (getattr(cdp, "tid", "") or ""):
            return None
        hwnd = int(saved.get("hwnd") or 0)
        return hwnd if hwnd and ctypes.windll.user32.IsWindow(hwnd) else None
    except Exception:
        return None


def _blank_page_cleanup(pages):
    """收掉历史上「新开窗口」失败残留的空白豆包页（URL 无会话号且正文 0 字）。

    2026-12-25 保护：正在加载（document.body 尚未生成）的新窗口绝不收；已登记在 bridge_windows
    或 window.name 以桥专用前缀开头的窗口绝不收（防止并发多机器人把彼此刚开的新窗口当残留关掉）。
    """
    reg_tids = set()
    try:
        for fn in os.listdir(WIN_DIR):
            if not fn.endswith(".json"):
                continue
            try:
                with open(os.path.join(WIN_DIR, fn), encoding="utf-8") as f:
                    rec = json.load(f) or {}
                tid0 = (rec.get("targetId") or "").strip()
                if tid0:
                    reg_tids.add(tid0)
            except Exception:
                continue
    except Exception:
        pass
    for t in list(pages):
        if (t.get("id") or "") in reg_tids:
            continue
        u = (t.get("url") or "").rstrip("/")
        if u not in ("doubao://doubao-chat", "doubao://doubao-chat/chat"):
            continue
        try:
            info = _eval_on(
                t,
                "(()=>{const wn=(window.name||'');if(wn.indexOf('db-bridge-window')===0)return [-2,wn];"
                "const b=document.body;if(!b)return [-1,wn];return [(b.innerText||'').length,wn];})()")
        except Exception:
            continue
        n = info[0] if isinstance(info, list) and info else -1
        if n == 0:
            try:
                _browser_call("Target.closeTarget", {"targetId": t["id"]})
                log("收掉空白残留窗口 %s" % (t.get("id") or "")[:8])
            except Exception:
                pass


def _find_chat_page(pages, chat_id, name, key=None, require_native=False):
    """已有同会话窗口就直接复用（按 URL 里的 chat_id 认），不抢别的会话已登记的窗口。"""
    if not chat_id:
        return None
    for t in pages:
        m = re.search(r"/chat/(\d{6,})(?:$|[?#])", t.get("url") or "")
        if not m or m.group(1) != str(chat_id):
            continue
        if not _registered_browser_target(t.get("id") or ""):
            continue                        # 不抢用户主窗口/未登记的页面，只复用桥自己的浏览器窗口
        if _target_owner_key(t.get("id"), key):
            continue                        # 已登记在别的会话名下且对方桥还活着：绝不抢来改登记
        if require_native:
            try:
                if not _eval_on(t, "!!window.neotix", timeout=2):
                    continue
            except Exception:
                continue
        try:
            wn = _eval_on(t, "window.name") or ""
        except Exception:
            continue
        if wn and wn != name and wn.startswith(WIN_NAME):
            continue
        try:
            _eval_on(t, "window.name=%r" % name)
        except Exception:
            pass
        _save_win(t["id"], None, key=key)
        log("复用已打开的会话窗口 %s（会话 %s）" % ((t.get("id") or "")[:8], chat_id))
        return t
    return None


def _doubao_user_data_dir() -> str:
    """当前这座豆包用的 user-data-dir：分身取桥目录旁 UserData，主豆包用默认目录。"""
    env = (os.environ.get("DOUBAO_USER_DATA_DIR") or "").strip()
    if env:
        return env
    cand = os.path.abspath(os.path.join(DIR, os.pardir, "UserData"))
    if os.path.isdir(cand):
        return cand
    return os.path.join(os.environ.get("LOCALAPPDATA") or "", "Doubao", "User Data")


def _launch_doubao_window(url: str) -> None:
    """请已经在跑的豆包主进程开一个带应用壳的新窗口。

    12-22 实测：CDP Target.createTarget(newWindow) 开出来的窗口只有空壳
    （location.href=chrome://…，body 0 字、无输入框，24 秒都加载不出来）；
    同一 user-data-dir 再启动一次 Doubao.exe 并带会话 URL，会被单实例交给
    主进程自己开窗口，约 2-3 秒就能加载出输入框。
    """
    if os.name != "nt" or not os.path.isfile(DOUBAO_EXE):
        raise RuntimeError("找不到豆包程序，无法新开窗口：%s" % DOUBAO_EXE)
    # 12-22 回归：不带 --new-window 时，第二次启动会在已有的「豆包浏览器」窗口里
    # 新开标签页，两个会话连同后来开的窗口共用同一个 HWND，导致并行会话互相打架。
    args = [DOUBAO_EXE, "--new-window", "--remote-debugging-port=%d" % DOUBAO_PORT]
    ud = _doubao_user_data_dir()
    if ud:
        args.append("--user-data-dir=%s" % ud)
    args.append(url)
    flags = (getattr(subprocess, "DETACHED_PROCESS", 0)
             | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    si = None
    if os.name == "nt":
        try:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 7                     # SW_SHOWMINNOACTIVE：别抢前台
        except Exception:
            si = None
    subprocess.Popen(args, cwd=os.path.dirname(DOUBAO_EXE), creationflags=flags,
                     startupinfo=si,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)


class _WindowCreateLock:
    """跨进程串行化「新开窗口」：两个会话同时开窗时，避免同时看到同一个新 target 都去认领。"""

    def __init__(self, name: str, timeout: float = 60.0):
        self.name = name
        self.timeout = timeout
        self.handle = None

    def __enter__(self):
        if os.name != "nt":
            return self
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
            k32.CreateMutexW.restype = ctypes.c_void_p
            k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            k32.WaitForSingleObject.restype = ctypes.c_uint
            k32.ReleaseMutex.argtypes = [ctypes.c_void_p]
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            self.handle = k32.CreateMutexW(None, False, self.name)
            if not self.handle:
                return self
            r = k32.WaitForSingleObject(self.handle, int(self.timeout * 1000))
            if r not in (0, 0x80):                 # WAIT_OBJECT_0 / WAIT_ABANDONED
                log("等新窗口创建锁超时：%s" % self.name)
                k32.CloseHandle(self.handle)
                self.handle = None
        except Exception as e:
            log("拿新窗口创建锁失败，按无锁继续：%r" % (e,))
            self.handle = None
        return self

    def __exit__(self, *exc):
        if self.handle and os.name == "nt":
            try:
                import ctypes
                k32 = ctypes.windll.kernel32
                k32.ReleaseMutex(self.handle)
                k32.CloseHandle(self.handle)
            except Exception:
                pass
            self.handle = None
        return False


def _hide_new_window(hwnd: int, home=None) -> None:
    """新开的窗口在加载时先透明着挪到屏幕外：用户看不到，页面照常渲染加载。"""
    if os.name != "nt" or not hwnd:
        return
    try:
        u32, ctypes, wintypes = _u32()
        if home is None:
            r = wintypes.RECT()
            u32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
            home = (r.left, r.top, r.right, r.bottom)
        left = int(home[0])
        _alpha(hwnd, True)
        try:
            u32.ShowWindow(wintypes.HWND(hwnd), 4)          # SW_SHOWNOACTIVE
            for _ in range(6):
                u32.SetWindowPos(wintypes.HWND(hwnd), 0, left, _OFF_Y, 0, 0,
                                 0x0001 | 0x0004 | 0x0010)
                rr = wintypes.RECT()
                u32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rr))
                if rr.top > 8000 and not u32.IsIconic(wintypes.HWND(hwnd)):
                    break
                time.sleep(0.03)
        finally:
            _alpha(hwnd, False)
    except Exception as e:
        log("把新窗口先藏到屏幕外没成功：%r" % (e,))


def _enum_own_top_hwnds():
    """本实例所有顶层 Chrome_WidgetWin_1 窗口（不要求标题非空、不要求可见）。"""
    if os.name != "nt":
        return []
    try:
        import ctypes
        from ctypes import wintypes
        u32 = ctypes.windll.user32
        own = set(_own_pids())
        if not own:
            return []
        out = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, _lp):
            pid = wintypes.DWORD(0)
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in own and u32.IsWindow(hwnd):
                out.append(hwnd)
            return True

        u32.EnumWindows(_cb, 0)
        return out
    except Exception:
        return []


def _eval_ws_once(ws, expr, timeout=5):
    _eval_ws_once._id = getattr(_eval_ws_once, "_id", 0) + 1
    mid = _eval_ws_once._id
    ws.send(json.dumps({"id": mid, "method": "Runtime.evaluate",
                        "params": {"expression": expr, "returnByValue": True}}))
    t0 = time.time()
    while time.time() - t0 < timeout:
        m = json.loads(ws.recv())
        if m.get("id") == mid:
            res = m.get("result") or {}
            if "exceptionDetails" in res:
                return None
            return (res.get("result") or {}).get("value")
    raise TimeoutError("Runtime.evaluate 超时")


def _create_native_window_for_key(open_url: str, key=None, timeout=20.0):
    """用浏览器级 CDP Target.createTarget 开一个「豆包原生窗口」，返回 (page_dict, hwnd, targetId)。

    2026-12-25 本地多会话真并发核心实现：
    - 必须用 background=False 创建：background=True 的原生窗口会被 Chromium 后台节流，
      React 正文迟迟不渲染（实测 12~25 秒仍 innerText=0）。
    - 全局互斥锁「只包住」 createTarget + 找 HWND + 挪到屏幕外（约 1~3 秒），
      后续等 neotix/contenteditable 就绪全部放到锁外并发进行，绝不让一个慢窗口卡住其他机器人。
    - 页面就绪盯 window.neotix 与 [contenteditable="true"]（不盯 innerText，刚开窗口正文可为空）。
    - 本地模式下绝不退回外部 Doubao.exe --new-window（那是无 neotix 的豆包浏览器窗口，
      只会跑成云电脑，且外部进程会写 D:\\doubao\\app\\debug.log 触发安全策略）。
    """
    native_url = "chrome://doubao-chat/chat"
    wc = str(WANT_CHAT or "").strip()
    if wc.isdigit():
        native_url = "chrome://doubao-chat/chat/" + wc
    elif open_url:
        m = re.search(r"(?:doubao|chrome)://doubao-chat(/chat(?:/[0-9]+)?)", open_url)
        if m and m.group(1) != "/chat":
            native_url = "chrome://doubao-chat" + m.group(1)

    target_name = _win_name(key)
    tid = ""
    hwnd = 0
    t_ws = None
    parked = False

    # ---- 阶段 1：短锁内开窗口并立刻挪到屏幕外（不最小化） ----
    with _WindowCreateLock("DoubaoBridgeWinCreate_%d" % DOUBAO_PORT, timeout=30.0):
        before = set(_enum_own_top_hwnds()) if os.name == "nt" else set()
        other_hwnds = _registered_hwnds(exclude_key=key)
        res = _browser_call("Target.createTarget",
                            {"url": native_url, "newWindow": True, "background": False})
        tid = (res or {}).get("targetId") or ""
        if not tid:
            raise RuntimeError("Target.createTarget 未返回 targetId")

        # 找窗口系统句柄：最多等 6 秒，找到即挪屏幕外（带 y=_OFF_Y，不抢焦点）
        th0 = time.time()
        home = None
        while time.time() - th0 < 6.0:
            if os.name != "nt":
                break
            try:
                import ctypes
                from ctypes import wintypes
                u32 = ctypes.windll.user32
                cand = [h for h in _enum_own_top_hwnds()
                        if h not in before and h not in other_hwnds]
                if cand:
                    hwnd = cand[0]
                    r = wintypes.RECT()
                    u32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
                    w0 = max(r.right - r.left, 1100)
                    h0 = max(r.bottom - r.top, 820)
                    home = (r.left if 0 <= r.left < 5000 else 60, 60,
                            (r.left if 0 <= r.left < 5000 else 60) + w0,
                            60 + h0)
                    parked = bool(_show_offscreen_quiet(hwnd, tid, home))
                    if parked:
                        break
            except Exception:
                pass
            time.sleep(0.15)

        # 开启焦点仿真（窗口在屏幕外也能正常激活编辑器与跑沙盒）
        try:
            pages0 = requests.get(CDP + "/json/list", timeout=3).json()
            tp0 = next((x for x in pages0 if x.get("id") == tid), None)
            if tp0 and tp0.get("webSocketDebuggerUrl"):
                t_ws = websocket.create_connection(tp0["webSocketDebuggerUrl"], suppress_origin=True,
                                                   max_size=None, timeout=6)
                t_ws.send(json.dumps({"id": 999999, "method": "Emulation.setFocusEmulationEnabled",
                                      "params": {"enabled": True}}))
                t_ws.recv()
        except Exception:
            t_ws = None

    # ---- 阶段 2：锁外并发等 neotix + contenteditable 就绪 ----
    t0 = time.time()
    ready = False
    t_found = None
    last_state = ""
    while time.time() - t0 < timeout:
        try:
            pages = requests.get(CDP + "/json/list", timeout=3).json()
            t = next((x for x in pages if x.get("id") == tid), None)
            if not t:
                raise RuntimeError("目标窗口已被关闭")
            t_found = t
            # 连接断了或还没建就连上
            if t_ws is None:
                t_ws = websocket.create_connection(t["webSocketDebuggerUrl"], suppress_origin=True,
                                                   max_size=None, timeout=5)
                try:
                    t_ws.send(json.dumps({"id": 999999, "method": "Emulation.setFocusEmulationEnabled",
                                          "params": {"enabled": True}}))
                    t_ws.recv()
                except Exception:
                    pass
            t_ws.settimeout(4)
            expr = ("(()=>{const ed=!!document.querySelector('[contenteditable=\"true\"]');"
                    "const neo=!!window.neotix;"
                    "if(neo){window.name=%s;}"
                    "return JSON.stringify({neo:neo,ed:ed,wn:window.name,href:location.href.slice(0,60),"
                    "rs:document.readyState});})()") % json.dumps(target_name)
            raw = _eval_ws_once(t_ws, expr, timeout=4)
            if isinstance(raw, str) and raw:
                last_state = raw
                d = json.loads(raw)
                if d.get("neo") and d.get("ed") and d.get("wn") == target_name:
                    ready = True
                    break
        except Exception as e:
            last_state = "err:" + str(e)[:80]
            # 断线重连一次
            try:
                if t_ws is not None:
                    t_ws.close()
            except Exception:
                pass
            t_ws = None
        time.sleep(0.4)

    if t_ws is not None:
        try:
            t_ws.close()
        except Exception:
            pass

    if t_found is None:
        raise RuntimeError("原生窗口 %d 秒未出现在页面列表：%s" % (int(timeout), native_url))
    # neotix 已就绪但 contenteditable 略慢的情况仍允许复用（上层 send 会等编辑器）；
    # 连 neotix 都没有才判定失败并关掉这个废窗口。
    neo_ok = False
    try:
        neo_ok = bool(_eval_on(t_found, "!!window.neotix", timeout=4))
    except Exception:
        neo_ok = False
    if not ready and not neo_ok:
        try:
            _browser_call("Target.closeTarget", {"targetId": tid})
        except Exception:
            pass
        raise RuntimeError("原生窗口 %d 秒未就绪 neotix（末态 %s）" % (int(timeout), last_state[:120]))

    # 最后再原子补一次 window.name（防止路由晚到把名字清掉）
    try:
        _eval_on(t_found, "(window.name=%s, window.name)" % json.dumps(target_name), timeout=4)
    except Exception:
        pass
    _save_win(t_found["id"], hwnd or None, key=key, native=True)
    log("原生本地窗口已就绪：win_key=%s target=%s hwnd=%s offscreen=%s ready=%s (%.1fs)" %
        (_safe_key(key) or "default", t_found["id"][:8], hwnd, parked, ready, time.time() - t0))
    return t_found, hwnd, tid


def own_window(pages, key=None, create=True):
    """返回这个会话专用窗口对应的页面；还没有就新开一个（后台打开，不抢焦点）。

    key：会话键（桥用 --win-key 传来的 Orca 会话编号）。空 = 共用方式，用原来那一个。
    create=False 时只找不开（按停用：正在生成的那一轮一定已经有窗口了）。
    """
    k = _safe_key(key)
    name = _win_name(key)
    _exec_local = (os.environ.get("DOUBAO_EXEC_MODE") or "local").strip().lower() != "cloud"

    def _native_ok(t):
        if not _exec_local:
            return True
        try:
            return bool(_eval_on(t, "!!window.neotix", timeout=2))
        except Exception:
            return False

    rec = {}
    try:
        with open(_win_file(key), encoding="utf-8") as f:
            rec = json.load(f) or {}
    except Exception:
        rec = {}
    saved = rec.get("targetId") or ""
    saved_hwnd = int(rec.get("hwnd") or 0)
    if saved and saved_hwnd and ((rec.get("native") and _is_own_pid_hwnd(saved_hwnd)) or (not _exec_local and not rec.get("native") and _is_browser_window(saved_hwnd))):
        for t in pages:
            if t.get("id") == saved and _native_ok(t):
                _save_win(t["id"], None, key=key)
                return t
    elif saved and _exec_local and not rec.get("native"):
        log("旧登记窗口不是原生本地窗口（native=false），改用原生窗口接管本会话（旧窗口保留不动）")
    for t in pages:
        if not _registered_browser_target(t.get("id") or ""):
            continue                        # 不抢用户主窗口；只认已登记的豆包窗口
        try:
            if _eval_on(t, "window.name") == name and _native_ok(t):
                _save_win(t["id"], key=key, native=True if _exec_local else None)
                return t
        except Exception:
            pass
    # 2026-12-21：优先复用这个会话已经开着的窗口，避免每次都新开导致窗口越堆越多、
    # 也避免新开失败时白等 45 秒才退回共用窗口。
    t = _find_chat_page(pages, WANT_CHAT, name, key, require_native=_exec_local)
    if t:
        return t
    if not create:
        raise RuntimeError("这个会话还没有自己的窗口")

    # 分身、以及按会话新开的窗口，都尽量不在屏幕上露面。
    clone = _is_clone() or bool(k)
    _open_url = ("doubao://doubao-chat/chat/%s" % WANT_CHAT) if WANT_CHAT else "doubao://doubao-chat/chat"
    last = "新开的豆包窗口没有加载出来"
    if _exec_local:
        # 原生开窗内部自带短锁且只锁开窗+离屏，锁外并发等就绪；不在这里再包外层全局锁。
        for _na in range(3):
            try:
                found, _nhwnd, _ntid = _create_native_window_for_key(_open_url, key=key, timeout=20.0)
                return found
            except Exception as e:
                last = "原生窗口创建第 %d 次未成功：%s" % (_na + 1, str(e)[:180])
                log(last)
                time.sleep(0.5)
        # 本地模式下不退回外部 Doubao.exe --new-window（无 neotix 会降级云电脑且触发 debug.log 写权限）
        raise RuntimeError("本地电脑原生窗口连续 3 次创建失败，请重试本轮：" + last)

    with _WindowCreateLock("DoubaoBridgeWinCreate_%d" % DOUBAO_PORT, 60):
        try:
            fresh_pages = _chat_pages()
            if k:
                _sweep_dead_windows(fresh_pages)
            _blank_page_cleanup(fresh_pages)
        except Exception:
            pass
        for _attempt, _wait in enumerate((8, 12), 1):
            before_ids = {t.get("id") for t in _chat_pages()}
            before = set(_win_hwnds())       # 用来认出新窗口的系统句柄
            try:
                _launch_doubao_window(_open_url)
            except Exception as e:
                last = "请豆包新开窗口失败：%r" % (e,)
                log(last)
                break
            log("已为桥新开一个豆包窗口%s%s" % ("（会话 %s）" % k if k else "",
                                            "（最小化，发问时才悄悄还原）" if clone else ""))
            t0 = time.time()
            found = None
            seen = set()
            hidden = {}
            while time.time() - t0 < _wait:
                if clone:
                    try:
                        import ctypes
                        from ctypes import wintypes
                        u32 = ctypes.windll.user32
                        for h in _win_hwnds():
                            if h in before or h in hidden or not _is_browser_window(h):
                                continue
                            r = wintypes.RECT()
                            u32.GetWindowRect(wintypes.HWND(h), ctypes.byref(r))
                            if r.right - r.left < 200 or r.bottom - r.top < 200:
                                home = (_HOME[0], _HOME[1], _HOME[0] + 760, _HOME[1] + 560)
                            else:
                                home = (r.left, r.top, r.right, r.bottom)
                            hidden[h] = home
                            _hide_new_window(h, home)
                    except Exception:
                        pass
                time.sleep(0.15)
                for t in _chat_pages():
                    tid_now = t.get("id") or ""
                    if tid_now in before_ids:
                        continue
                    seen.add(tid_now)
                    if WANT_CHAT and ("/chat/%s" % WANT_CHAT) not in (t.get("url") or ""):
                        continue
                    try:
                        if _eval_on(t, "!!document.querySelector(%r)" % SEL_EDITOR):
                            found = t
                            break
                    except Exception:
                        pass
                if found:
                    break
            if found:
                tid = found["id"]
                try:
                    _eval_on(found, "window.name=%r" % name)
                except Exception:
                    pass
                new = [h for h in _win_hwnds() if h not in before and _is_browser_window(h)]
                if len(new) == 1:
                    hwnd = new[0]
                else:
                    hid = [h for h in hidden if h in _win_hwnds()]
                    hwnd = hid[0] if len(hid) == 1 else 0
                _save_win(tid, hwnd, key=key)
                if hwnd and clone:
                    home = hidden.get(hwnd)
                    if not home:
                        try:
                            import ctypes
                            from ctypes import wintypes
                            u32 = ctypes.windll.user32
                            r = wintypes.RECT()
                            u32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
                            home = (r.left, r.top, r.right, r.bottom)
                        except Exception:
                            home = (_HOME[0], _HOME[1], _HOME[0] + 760, _HOME[1] + 560)
                    _minimize_at_home(hwnd, {"home": home})
                return found
            last = "新开的豆包窗口 %d 秒内没有加载出来" % _wait
            for tid_now in seen:
                try:
                    _browser_call("Target.closeTarget", {"targetId": tid_now})
                except Exception as e:
                    log("关掉没加载出来的窗口没成功：%r" % (e,))
            log("新开的豆包窗口 %d 秒内没有加载出来，已关掉它，再试一次" % _wait)
    raise RuntimeError(last)


def pick_page(pages=None, key=None, create=True):
    """桥该连哪个豆包页面：优先这个会话的专用窗口，退而求其次用原来的那个页面。"""
    pages = _chat_pages() if pages is None else pages
    if OWN_WINDOW and pages:
        try:
            return own_window(pages, key, create)
        except Exception as e:
            if not create:
                raise
            if _safe_key(key):
                # 有会话键时绝不退回共用窗口：那可能正是主人正在看的主豆包窗口，
                # 把桥的整段 Payload 填进去会污染主对话。宁可这一轮报错重试。
                log("桥专用窗口不可用，本轮不退回主窗口：%r" % (e,))
                raise
            log("桥专用窗口不可用，退回共用窗口（发问时仍会切回桥的会话）：%r" % (e,))
            # 手上这份页面清单是新开窗口之前取的，里面的窗口可能刚被收掉，
            # 拿它去连会报「No such target id」，这一轮直接没有回答。重新取一份。
            try:
                pages = _chat_pages()
            except Exception:
                pass
    if not pages:
        log("这个豆包（或分身）里没有打开着的对话页，没法发问：先把它的窗口打开")
        raise RuntimeError("没有豆包对话页")
    return pages[0]


_OWN_PIDS = []


def _own_pids():
    """这份脚本连的那个豆包（主豆包或某一个分身）的主进程编号。

    每个分身和主豆包的程序名一模一样，光看名字分不出窗口是谁的。这里按调试端口
    问一句「这个端口上的浏览器进程是几号」，以后还原窗口只动它自己的。
    查不到时返回空列表，调用处退回按程序名判断的老办法。
    """
    if not _OWN_PIDS:
        try:
            info = _browser_call("SystemInfo.getProcessInfo", {}).get("processInfo") or []
            for p in info:
                if p.get("type") == "browser" and p.get("id"):
                    _OWN_PIDS.append(p["id"])
        except Exception as e:
            log("查不到这个豆包的进程编号，还原窗口时按程序名判断：%r" % (e,))
    return _OWN_PIDS


_UNMINIMIZED = []       # 共用方式下，这一轮里被本脚本从最小化还原出来的窗口，用完要放回去
_UNMINIMIZED_CDP = []   # 同上，只是还原时走的是调试接口
_OFFSCREEN = {}         # 这一轮被挪到屏幕外干活的会话窗口：窗口编号 -> {"hwnd": 系统句柄或 0, "home": 原来的位置}
_OFF_Y = 20000          # 「屏幕外」：在所有显示器下方很远处。实测放在这里豆包照常出字、画面照常刷新
_HOME = (40, 40) if _is_clone() else (60, 60)       # 会话窗口平时待的位置（新开时就在这里）


def _u32():
    import ctypes
    from ctypes import wintypes

    return ctypes.windll.user32, ctypes, wintypes


def _placement(hwnd):
    """窗口的「显示状态 + 平时的位置」。最小化的窗口也记得平时的位置。"""
    u32, ctypes, wintypes = _u32()

    class _PLACE(ctypes.Structure):
        _fields_ = [("length", wintypes.UINT), ("flags", wintypes.UINT), ("showCmd", wintypes.UINT),
                    ("ptMin", wintypes.POINT), ("ptMax", wintypes.POINT), ("rc", wintypes.RECT)]

    p = _PLACE()
    p.length = ctypes.sizeof(_PLACE)
    u32.GetWindowPlacement(hwnd, ctypes.byref(p))
    return u32, ctypes, p


def _offscreen_hwnd() -> int:
    """按「在屏幕外」这个特征认出这一轮的会话窗口的系统句柄；认不准（不止一个）返回 0。"""
    if os.name != "nt":
        return 0
    try:
        u32, ctypes, wintypes = _u32()
        own = _own_pids()
        hits = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, _lp):
            try:
                if not u32.IsWindowVisible(hwnd) or u32.IsIconic(hwnd):
                    return True
                r = wintypes.RECT()
                u32.GetWindowRect(hwnd, ctypes.byref(r))
                if r.top < 8000:
                    return True
                pid = wintypes.DWORD(0)
                u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if not own or pid.value in own:
                    hits.append(hwnd)
            except Exception:
                pass
            return True

        u32.EnumWindows(_cb, 0)
        return hits[0] if len(hits) == 1 else 0
    except Exception:
        return 0


def _is_own_target(tid: str) -> bool:
    """这一轮连的页面，是不是桥给这个会话自己开的专用窗口（登记文件里记的就是它）。"""
    if not tid or not WIN_KEY:
        return False
    try:
        with open(_win_file(WIN_KEY), encoding="utf-8") as f:
            return ((json.load(f) or {}).get("targetId") or "") == tid
    except Exception:
        return False


def _to_offscreen(tid: str, wid, home) -> bool:
    """把显示着的会话窗口挪到屏幕外，并核对确实挪过去了。

    刚从最小化还原出来时，豆包自己还有一段「还原」动作没收尾，这时挪位置偶尔会被它盖回去，
    所以挪一下、量一下，没过去就再挪。
    """
    left = (home or _HOME)[0]
    for _ in range(10):
        try:
            _browser_call("Browser.setWindowBounds",
                          {"windowId": wid, "bounds": {"left": int(left), "top": _OFF_Y}})
            b = _browser_call("Browser.getWindowBounds", {"windowId": wid}).get("bounds") or {}
            if (b.get("top") or 0) > 8000 and b.get("windowState") != "minimized":
                return True
        except Exception as e:
            log("把会话窗口挪到屏幕外没成功：%r" % (e,))
            return False
        time.sleep(0.2)
    return False


def _saved_hwnd(tid: str) -> int:
    """登记文件里记下的这个会话窗口的系统句柄。窗口已经不在了、或者不是这个豆包的窗口，返回 0。"""
    if os.name != "nt" or not tid or not _is_own_target(tid):
        return 0
    try:
        with open(_win_file(WIN_KEY), encoding="utf-8") as f:
            hwnd = int((json.load(f) or {}).get("hwnd") or 0)
        if not hwnd:
            return 0
        u32, ctypes, wintypes = _u32()
        if not u32.IsWindow(hwnd):
            return 0
        pid = wintypes.DWORD(0)
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        own = _own_pids()
        return hwnd if (own and pid.value in own) else 0
    except Exception:
        return 0


def _alpha(hwnd: int, on: bool) -> None:
    """让窗口全透明（on=True）或恢复不透明。

    只在「从最小化出来」和「回到最小化」的一瞬间用：这两下中间窗口要经过屏幕上，
    透明着走就不会被看见。干活期间窗口在屏幕外、不透明，豆包照常出字。
    """
    u32, ctypes, wintypes = _u32()
    get, put = u32.GetWindowLongPtrW, u32.SetWindowLongPtrW
    get.argtypes = [wintypes.HWND, ctypes.c_int]
    get.restype = ctypes.c_ssize_t
    put.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    put.restype = ctypes.c_ssize_t
    u32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_byte, wintypes.UINT]
    GWL_EXSTYLE, WS_EX_LAYERED, LWA_ALPHA = -20, 0x00080000, 2
    style = get(hwnd, GWL_EXSTYLE)
    if on:
        put(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED)
        u32.SetLayeredWindowAttributes(hwnd, 0, 0, LWA_ALPHA)
    else:
        put(hwnd, GWL_EXSTYLE, style & ~WS_EX_LAYERED)


def _show_offscreen_quiet(hwnd: int, tid: str, home) -> bool:
    """系统句柄已知时：让会话窗口从最小化出来，直接落到屏幕外，中间不在屏幕上露面。

    以前这一步要经过调试接口：先还原到屏幕上，等豆包回应了再挪走，这段时间窗口是白的，
    主人看见的就是「一闪」。现在两个动作紧挨着做，而且中间窗口是透明的。

    做完用调试接口核对：这一轮连的页面所在的窗口确实在屏幕外。
    核对不上说明登记的句柄已经不是这个会话的窗口了（把别人的窗口挪走了）：马上改回去，返回 False。
    """
    u32, ctypes, wintypes = _u32()
    try:
        _alpha(hwnd, True)
        u32.ShowWindow(hwnd, 4)                                             # SW_SHOWNOACTIVE：显示，不抢到最前面
        left = int((home or _HOME)[0])
        for _ in range(6):
            u32.SetWindowPos(hwnd, 0, left, _OFF_Y, 0, 0, 0x0001 | 0x0004 | 0x0010)
            r = wintypes.RECT()
            u32.GetWindowRect(hwnd, ctypes.byref(r))
            if r.top > 8000 and not u32.IsIconic(hwnd):
                break
            time.sleep(0.05)
        else:
            return False
        try:
            wid = _browser_call("Browser.getWindowForTarget", {"targetId": tid}).get("windowId")
            b = (_browser_call("Browser.getWindowBounds", {"windowId": wid}).get("bounds") or {}) if wid else {}
        except Exception as e:
            log("核对会话窗口的位置没成功，按对不上处理：%r" % (e,))
            b = {}
        if (b.get("top") or 0) <= 8000:
            log("登记的系统句柄对不上这个会话的窗口，已把它改回最小化，这一轮按老办法还原")
            _save_win(tid, 0, WIN_KEY)
            _minimize_at_home(hwnd, {"home": home})
            return False
        return True
    finally:
        _alpha(hwnd, False)


def _minimize_at_home(hwnd: int, rec: dict) -> bool:
    """系统句柄已知时：把窗口放回最小化，并记下它平时待的位置（以后从任务栏点开，会出现在屏幕里）。"""
    try:
        u32, ctypes, p = _placement(hwnd)
        home = rec.get("home")
        if not home:
            # 这个脚本不按屏幕缩放显示，它读到的坐标和调试接口用的是同一种长度，直接折算
            r = ctypes.wintypes.RECT()
            u32.GetWindowRect(hwnd, ctypes.byref(r))
            top = max(r.top - _OFF_Y, 0)
            home = (_HOME[0], max(top, 0), _HOME[0] + (r.right - r.left), max(top, 0) + (r.bottom - r.top))
        r = ctypes.wintypes.RECT(*[int(x) for x in home])
        p.rc = r
        p.showCmd = 7                                             # SW_SHOWMINNOACTIVE
        p.flags = 0
        try:
            # 12-13：窗口这时在屏幕外。透明着挪回原位、最小化，再把平时位置记回去，屏幕上看不见这一下
            _alpha(hwnd, True)
            u32.SetWindowPos(hwnd, 0, r.left, r.top, 0, 0, 0x0001 | 0x0004 | 0x0010)
            u32.ShowWindow(hwnd, 7)
            if u32.IsIconic(hwnd):
                u32.SetWindowPlacement(hwnd, ctypes.byref(p))       # 最小化状态下记下平时的位置
                return True
        finally:
            _alpha(hwnd, False)
        u32.SetWindowPlacement(hwnd, ctypes.byref(p))
        for _ in range(10):
            if u32.IsIconic(hwnd):
                return True
            time.sleep(0.2)
        u32.ShowWindow(hwnd, 7)
        return bool(u32.IsIconic(hwnd))
    except Exception as e:
        log("把会话窗口放回最小化没成功：%r" % (e,))
        return False


def put_back_windows():
    """这一轮结束后，把脚本自己动过的窗口收拾好：挪到屏幕外的放回最小化、记回原来的位置；
    共用方式下还原过的窗口重新最小化。用户正在看这个窗口时（它是前台窗口）就不动。
    """
    for tid, rec in list(_OFFSCREEN.items()):
        hwnd = rec.get("hwnd") or _offscreen_hwnd()
        if not (hwnd and _minimize_at_home(hwnd, rec)):
            # 认不出系统句柄：用调试接口把位置改回屏幕内，再最小化（同样要核对，没到位就重做）
            try:
                wid = _browser_call("Browser.getWindowForTarget", {"targetId": tid}).get("windowId")
                for _ in range(10):
                    if not wid:
                        break
                    _browser_call("Browser.setWindowBounds",
                                  {"windowId": wid, "bounds": {"left": _HOME[0], "top": _HOME[1]}})
                    _browser_call("Browser.setWindowBounds",
                                  {"windowId": wid, "bounds": {"windowState": "minimized"}})
                    time.sleep(0.2)
                    b = _browser_call("Browser.getWindowBounds", {"windowId": wid}).get("bounds") or {}
                    if b.get("windowState") == "minimized" and (b.get("top") or 0) < 8000:
                        break
            except Exception as e:
                log("把会话窗口放回最小化没成功：%r" % (e,))
            _minimize_own_window(tid, 0)
    _OFFSCREEN.clear()
    for tid in _UNMINIMIZED_CDP:
        _minimize_own_window(tid, 0)
    del _UNMINIMIZED_CDP[:]
    if os.name != "nt" or not _UNMINIMIZED:
        return
    try:
        import ctypes

        u32 = ctypes.windll.user32
        front = u32.GetForegroundWindow()
        for hwnd in _UNMINIMIZED:
            if hwnd != front and u32.IsWindow(hwnd) and not u32.IsIconic(hwnd):
                u32.ShowWindow(hwnd, 7)          # SW_SHOWMINNOACTIVE：最小化，不激活别的窗口
    except Exception:
        pass
    del _UNMINIMIZED[:]


def restore_doubao_window(own_hwnd: int | None = None, tid: str = ""):
    """豆包窗口最小化时 Chromium 会停止渲染：send 按钮消失、DOM 不刷新，
    等待循环会把「页面没人动」误判成「一直在 thinking」。动手前先把窗口还原。

    own_hwnd：桥有自己专用窗口时传它的系统窗口句柄，只还原这一个窗口，不动用户
    自己最小化的那个豆包窗口（窗口标题会撞名，只能按句柄认）。传了句柄但窗口已经
    不在了，就什么都不还原。
    tid：这一轮连的会话专用窗口。它是桥给这个会话自己开的窗口时（登记文件里记的就是它），
    还原后直接挪到屏幕外干活，这一轮结束再放回；不是的话（退回了共用的那个窗口）只还原、不挪走。

    返回被还原的窗口标题列表（空列表 = 本来就没最小化 / 不是 Windows）。
    """
    own_target = _is_own_target(tid)
    if tid and (own_target or not own_hwnd):
        try:
            if own_target:
                # 12-13：登记文件里记着系统句柄时不再经过调试接口还原（那一段窗口会先白着出现在屏幕上，
                # 再被挪走，主人看见的就是「一闪」），改成透明着直接落到屏幕外
                hwnd = _saved_hwnd(tid)
                if hwnd:
                    u32, ctypes, p = _placement(hwnd)
                    if u32.IsIconic(hwnd):
                        home = tuple(int(v) for v in (p.rc.left, p.rc.top, p.rc.right, p.rc.bottom))
                        if home[2] - home[0] < 200 or home[3] - home[1] < 200:
                            home = (_HOME[0], _HOME[1], _HOME[0] + 1100, _HOME[1] + 780)
                        if _show_offscreen_quiet(hwnd, tid, home):
                            _OFFSCREEN[tid] = {"hwnd": hwnd, "home": home}
                            log("窗口原先最小化，已透明着直接落到屏幕外：桥的会话窗口")
                            return ["桥的会话窗口"]
            wid = _browser_call("Browser.getWindowForTarget", {"targetId": tid}).get("windowId")
            if not wid:
                return []
            b = _browser_call("Browser.getWindowBounds", {"windowId": wid}).get("bounds") or {}
            home = (b.get("left"), b.get("top"))
            is_own = own_target
            if not is_own:
                # 不是桥给这个会话开的专用窗口（退回了共用的那个窗口）：只还原，不挪走。
                if b.get("windowState") == "minimized":
                    _browser_call("Browser.setWindowBounds",
                                  {"windowId": wid, "bounds": {"windowState": "normal"}})
                    _UNMINIMIZED_CDP.append(tid)
                    return ["桥的会话窗口"]
                return []
            # 12-12 晚：会话窗口干活时不再显示在屏幕上（哪怕在最底层，主人缩小别的窗口时也会看见它
            # 冒出来），而是整个挪到屏幕外。实测挪到屏幕外豆包照常出字。
            off = (b.get("top") or 0) > 8000
            rec = _OFFSCREEN.setdefault(tid, {})
            if not rec.get("home"):
                # 平时待的位置：窗口还在原位时读到的是真实位置；已经被挪走了就按新开时的位置算
                rec["home"] = (tuple(home) + (home[0] + (b.get("width") or 0), home[1] + (b.get("height") or 0))
                               if (not off and home[0] is not None) else
                               (_HOME[0], _HOME[1], _HOME[0] + (b.get("width") or 0),
                                _HOME[1] + (b.get("height") or 0)))
            if b.get("windowState") == "minimized":
                restored = ["桥的会话窗口"]
                _browser_call("Browser.setWindowBounds",
                              {"windowId": wid, "bounds": {"windowState": "normal"}})
            elif off:
                return []
            else:
                # 窗口本来就显示在屏幕上：多半是上一轮被按停、取字脚本被结束，没走到「放回」。
                restored = []
            _to_offscreen(tid, wid, rec.get("home"))
            if not rec.get("hwnd"):
                # 记下系统句柄：以后还原、放回都一步到位，不用经过调试接口
                hwnd = _offscreen_hwnd()
                if hwnd:
                    rec["hwnd"] = hwnd
                    _save_win(tid, hwnd, WIN_KEY)
            return restored
        except Exception as e:
            log("还原会话窗口（调试接口）没成功：%r" % (e,))
            return []
    if os.name != "nt":
        return []
    try:
        import ctypes
        from ctypes import wintypes

        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        own = _own_pids()
        hits = []

        def _owner(hwnd):
            """窗口属主的（进程编号, 程序名）。标题里带「豆包」的可能是 Edge/GitHub 页面，
            必须按进程判定，否则会把浏览器还原、豆包本体仍留在最小化里。"""
            pid = wintypes.DWORD(0)
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if not pid.value:
                return 0, ""
            h = k32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
            if not h:
                return pid.value, ""
            try:
                size = wintypes.DWORD(1024)
                buf = ctypes.create_unicode_buffer(size.value)
                if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                    return pid.value, os.path.basename(buf.value).lower()
                return pid.value, ""
            finally:
                k32.CloseHandle(h)

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, _lparam):
            n = u32.GetWindowTextLengthW(hwnd)
            if not n:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            u32.GetWindowTextW(hwnd, buf, n + 1)
            pid, exe = _owner(hwnd)
            # 只还原「本脚本连的那个豆包」的窗口：主豆包的桥不去动分身的窗口，分身也不去动主豆包的。
            # 查不到自己豆包的进程编号时，退回按程序名判断。
            mine = (pid in own) if own else (exe.startswith("doubao") or "豆包" in exe)
            if not mine or (own_hwnd and hwnd != own_hwnd):
                return True
            hits.append((hwnd, buf.value))
            return True

        u32.EnumWindows(_cb, 0)
        restored = []
        for hwnd, title in hits:
            if u32.IsIconic(hwnd):
                # SW_SHOWNOACTIVATE：从最小化还原但不激活，再放到最底层。
                # SW_RESTORE（9）会顺手把豆包调到最前面，抢走用户正在看的窗口。
                u32.ShowWindow(hwnd, 4)
                u32.SetWindowPos(hwnd, 1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
                restored.append(title)
                _UNMINIMIZED.append(hwnd)        # 这一轮结束后由 put_back_windows 放回最小化
            elif own_hwnd or tid:
                # 12-12 晚：这个会话专用的窗口本来就是显示着的（上一轮被按停时没来得及放回去），
                # 这一轮结束后一并放回最小化。共用方式（没有专用窗口）不动：那可能是主人正在看的窗口。
                _UNMINIMIZED.append(hwnd)
        return restored
    except Exception:
        return []
SEL_ANSWER = DOM["assistant"]
SEL_BUBBLE = '[data-testid="send_message"]'

TS_RE = re.compile(r"\n+\s*(今天|昨天|前天)?\s*\d{1,2}:\d{2}\s*$")


def now() -> str:
    return time.strftime("%H:%M:%S")


# --stream：把过程以 ndJSON 事件吐到 stdout，调用方（doubao_acp.py）可以边收边转发，
# 用户就不用干等整段答案生成完。人看的日志一律改走 stderr，避免污染事件流。
STREAM = False

# 结尾像没写完时，最多再等豆包这么久（秒）；超过就按完成处理，不会一直等下去
CUT_WAIT = int(os.environ.get("DOUBAO_CUT_WAIT", "45"))


def emit(obj) -> None:
    if not STREAM:
        return
    try:
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    except Exception:
        pass


def log(msg: str) -> None:
    line = "[%s] %s" % (now(), msg)
    if STREAM:
        try:
            sys.stderr.write(line + "\n")
            sys.stderr.flush()
        except Exception:
            pass
        return
    print(line, flush=True)


def norm(s: str) -> str:
    s = (s or "").strip()
    s = TS_RE.sub("", s)
    return s.strip()


class Cdp:
    def __init__(self, key=None, create=True):
        self.i = 0
        self.perm = PERM_MODE
        self.last_exec_mode = ""
        self.key = _safe_key(key)          # 空 = 共用方式
        _page = self._pick(self.key, create)
        self.tid = (_page or {}).get("id") or ""       # 这次连的是哪个页面
        try:
            self.ws = websocket.create_connection(
                _page["webSocketDebuggerUrl"], max_size=None,
                suppress_origin=True, timeout=20)
        except Exception as e0:
            # 12-20 会话隔离：刚关掉的专用窗口可能还残留在 /json/list 里，首个页面连不上
            # （500 No such target id）。2026-12-22 加固：带会话键时绝不拿「清单里下一个
            # 活着的页面」凑数——那可能是主人或别的 bot 的窗口；只重建/重连本会话自己的窗口。
            if self.key:
                last = e0
                try:
                    _p2 = pick_page(None, self.key, True)
                    if _p2 and (_p2.get("id") or "") != self.tid:
                        self.ws = websocket.create_connection(
                            _p2["webSocketDebuggerUrl"], max_size=None,
                            suppress_origin=True, timeout=20)
                        self.tid = _p2.get("id") or ""
                        return
                except Exception as e2:
                    last = e2
                raise RuntimeError("这个会话的专用窗口连不上，不退回其它窗口：%r" % (last,))
            last = e0
            for _p in _chat_pages():
                if (_p.get("id") or "") == self.tid:
                    continue
                try:
                    self.ws = websocket.create_connection(
                        _p["webSocketDebuggerUrl"], max_size=None,
                        suppress_origin=True, timeout=20)
                    self.tid = _p.get("id") or ""
                    break
                except Exception as e:
                    last = e
            else:
                raise last or RuntimeError("没有可连的豆包页面")

    @staticmethod
    def _pick(key=None, create=True):
        def find():
            for t in requests.get(CDP + "/json/list", timeout=3).json():
                if t.get("type") == "page" and "doubao-chat" in (t.get("url") or ""):
                    return t
            return None

        last = ""
        try:
            t = find()
            if t:
                return pick_page(_chat_pages(), key, create)
        except Exception as e:
            last = repr(e)[:140]

        # 端口不通：只有「豆包根本没在跑」才带端口拉起；在跑但没端口就立刻说清，
        # 不再空转几十秒。
        if not ensure_doubao_with_port():
            if _doubao_running():
                raise SystemExit(
                    "豆包正在运行，但这次启动没带调试端口（9222 不通）。\n"
                    "豆包只认命令行参数：请关掉豆包后用带端口的方式重开，例如\n"
                    "  D:\\Tools\\db\\v2\\start_doubao_cdp.bat\n"
                    "（桥不会替你重启正在跑的豆包——那会打断你正在进行的对话。）\n"
                    "细节：%s" % last)
            raise SystemExit("找不到豆包页面（9222 未开或豆包没启动）：%s" % last)

        for _ in range(40):
            try:
                t = find()
                if t:
                    return pick_page(_chat_pages(), key, create)
            except Exception as e:
                last = repr(e)[:140]
            time.sleep(0.6)
        raise SystemExit("9222 已通但没等到豆包对话页面：%s" % last)

    def call(self, method, params=None, timeout=30):
        self.i += 1
        mid = self.i
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                msg = json.loads(self.ws.recv())
            except websocket.WebSocketTimeoutException:
                continue
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(str(msg["error"])[:200])
                return msg.get("result") or {}
        raise RuntimeError("CDP timeout: " + method)

    def js(self, expr):
        r = self.call("Runtime.evaluate", {"expression": expr, "returnByValue": True})
        return (r.get("result") or {}).get("value")

    # ---- 页面状态 ----
    def draft(self) -> str:
        return (self.js(
            "(()=>{const es=[...document.querySelectorAll(%r)].filter(e=>e.offsetParent!==null);"
            "const e=es.length?es[es.length-1]:null;return e?(e.innerText||''):''})()"
            % SEL_EDITOR) or "").strip()

    # 只看「最后一个用户气泡之后的那条回复」的盒子。
    # 12-06 19:21 实测：页面里留着所有历史回答的 DOM，每条都有自己的
    # preamble-elapsed。用 document.querySelector 取到的是第一条（旧回答）的
    # 「共用时 23 秒」，于是 finished_marker() 永远为真、busy() 永远为空，
    # 桥在正文停 2 秒时就当成答完了 —— 表格只交出前三行就是这么来的。
    _LAST_BOX = ("(()=>{const list=%s;if(!list.length)return null;"
                 "return list[list.length-1].closest('[data-testid=\"receive_message\"]')"
                 "||list[list.length-1];})()")

    def _box(self):
        """当前这条回复的外层容器（找不到就 None）。"""
        return self._LAST_BOX % (self._AFTER_LAST_BUBBLE % (SEL_BUBBLE, SEL_ANSWER))

    def elapsed_text(self) -> str:
        """当前这条回复上面那行计时文字（「已处理 5 分 38 秒」/「共用时 …」）。

        任务模式下豆包读文件、跑命令，正文会很久不动，但那行计时器一直在走。
        计时器在动就说明它确实还在干活 —— 12-06 22:26 正文静默 180 秒就被
        「收尾兜底」砍掉，群里只看到「我先读三份必读材料」。
        """
        try:
            v = self.js(
                "(()=>{const box=%s;if(!box)return '';"
                "const p=box.querySelector(%r);if(!p)return '';"
                "return (p.innerText||'').trim()})()"
                % (self._box(), SEL_BUSY))
        except Exception:
            return ""
        return v or ""

    def busy(self) -> str:
        """返回 '' / 'thinking' / 'writing'，用于判断豆包有没有在动。

        2026-12-05 修正两轮：`preamble-elapsed` 在回复结束后依然留在 DOM 里
        （innerText 变成「共用时 1 分 25 秒」，有时甚至被清成空串），旧实现只要
        元素存在就判 thinking，导致永远 busy、任何调用都超时。现在：
          - 有可见的停止按钮              → writing
          - 当前这条回复有可见 preamble 且文本非空且没「共用时」→ thinking
          - 其余                          → ''
        """
        v = self.js(
            "(()=>{const s=document.querySelector(%r);"
            "if(s&&s.offsetParent!==null)return 'writing';"
            "const box=%s;if(!box)return '';"
            "const p=box.querySelector(%r);"
            "if(p&&p.offsetParent!==null){const t=(p.innerText||'').trim();"
            "if(t&&!/共用时/.test(t))return 'thinking';}"
            "return ''})()"
            % (SEL_STOP, self._box(), SEL_BUSY))
        return v or ""

    # 只认「当前可见消息列表里、最后一个用户气泡之后」的回复。
    # 2026-12-05 实测：页面里同时留着别的会话的 DOM（26 条 receive_message，
    # 只有 3 条属于当前会话），且它们在文档顺序上排在我们的气泡之后，
    # 所以既不能「取最后一条」，也不能只靠 compareDocumentPosition——必须先
    # 把范围收窄到可见的 [data-testid="message-list"]。
    _AFTER_LAST_BUBBLE = (
        "(()=>{const lists=[...document.querySelectorAll('[data-testid=\\\"message-list\\\"]')]"
        ".filter(l=>l.offsetParent!==null);"
        "const scope=lists.length?lists[lists.length-1]:document;"
        "const bubbles=[...scope.querySelectorAll(%r)];"
        "const lastBubble=bubbles.length?bubbles[bubbles.length-1]:null;"
        "const all=[...scope.querySelectorAll(%r)];"
        "if(!lastBubble)return all;"
        "return all.filter(a=>lastBubble.compareDocumentPosition(a)&Node.DOCUMENT_POSITION_FOLLOWING);})()"
    )

    def last_answer(self) -> str:
        """取「最后一个用户气泡之后」的最后一条回复正文（没有则 ''）。"""
        # 豆包会把表格渲染成真的 <table>，直接读 innerText 会退化成「制表符分隔的
        # 一堆文字」——在 Orca 里就是一坨没法看的段落（12-06 用户报「表格不显示」）。
        # 这里先克隆节点、把每个 table 换成 markdown 竖线表，再读文本。
        return (self.js(
            "(()=>{const list=%s;if(!list.length)return '';"
            "const src=list[list.length-1];"
            "if(!src.querySelector('table'))return (src.innerText||'');"
            "const n=src.cloneNode(true);"
            "n.querySelectorAll('table').forEach(tb=>{"
            "const rows=[...tb.querySelectorAll('tr')].map(tr=>[...tr.querySelectorAll('th,td')]"
            ".map(td=>(td.innerText||'').replace(/\\s+/g,' ').trim()));"
            "if(!rows.length)return;"
            "const w=Math.max(...rows.map(r=>r.length));"
            "const pad=r=>{const a=r.slice();while(a.length<w)a.push('');return a;};"
            "let md='| '+pad(rows[0]).join(' | ')+' |\\n|'+Array(w).fill(' --- ').join('|')+'|\\n';"
            "rows.slice(1).forEach(r=>{md+='| '+pad(r).join(' | ')+' |\\n';});"
            "const pre=document.createElement('pre');pre.textContent='\\n\\n'+md+'\\n';tb.replaceWith(pre);});"
            "return (n.innerText||'').replace(/\\n{3,}/g,'\\n\\n').trimEnd()})()"
            % (self._AFTER_LAST_BUBBLE % (SEL_BUBBLE, SEL_ANSWER))) or "")

    def answer_count(self) -> int:
        """「最后一个用户气泡之后」的回复条数（>=1 说明豆包已经开口）。"""
        v = self.js(
            "(()=>{return %s.length})()" % (self._AFTER_LAST_BUBBLE % (SEL_BUBBLE, SEL_ANSWER)))
        try:
            return int(v or 0)
        except Exception:
            return 0

    # 豆包的回答里可能有图片（生成的图、截图、配图）。文字接口拿不到它们，
    # 这里把 <img> 抓出来：data: 直接取；blob:/http 用 canvas 转 dataURL
    # （跨域污染时 toDataURL 会抛，那就只留 URL）。只认 >=64px 的，跳过头像图标。
    # CSS 属性选择器这里不写引号：[data-testid=receive_message] 是合法的，
    # 免得 Python 字符串里再套一层转义。
    _IMGS_JS = ("(()=>{const list=%s;if(!list.length)return [];"
                "const last=list[list.length-1];"
                "const box=(last.closest&&last.closest('[data-testid=receive_message]'))||last;"
                "const out=[];"
                "box.querySelectorAll('img').forEach(im=>{"
                "const w=im.naturalWidth||0,h=im.naturalHeight||0;"
                "if(w<64||h<64)return;"
                "const u=im.currentSrc||im.src||'';if(!u)return;"
                "let d='';"
                "if(u.indexOf('data:')===0){d=u;}"
                "else{try{const cv=document.createElement('canvas');cv.width=w;cv.height=h;"
                "cv.getContext('2d').drawImage(im,0,0);d=cv.toDataURL('image/png');}catch(e){d='';}}"
                "out.push({src:u.slice(0,500),data:d,w:w,h:h});});"
                "return out})()")

    def answer_images(self):
        """最后一条回复里的图片：[{src, data, w, h}]。"""
        try:
            out, seen = [], set()
            for im in (self.js(self._IMGS_JS % (self._AFTER_LAST_BUBBLE % (SEL_BUBBLE, SEL_ANSWER))) or []):
                # 同一张图豆包会挂两份（原图 + 预览，src 不同、字节相同），
                # 有 bytes 就按字节前缀去重，没有才退回 src。
                k = (im.get("data") or "")[:80] or (im.get("src") or "")
                if k in seen:
                    continue
                seen.add(k)
                out.append(im)
            return out
        except Exception as e:
            log("取图失败：%r" % (e,))
            return []

    # 豆包把产物（文档/表格/压缩包）做成附件卡片时，正文里只有一行文件名，
    # 真正能下载的是 <a href>。抓出来交给上层转成「（附件：名字 → 地址）」。
    _FILES_JS = ("(()=>{const list=%s;if(!list.length)return [];"
                 "const last=list[list.length-1];"
                 "const box=(last.closest&&last.closest('[data-testid=receive_message]'))||last;"
                 "const out=[];"
                 "box.querySelectorAll('a[href]').forEach(a=>{"
                 "const u=a.href||'';if(!u||u.indexOf('data:')===0)return;"
                 "const name=(a.getAttribute('download')||a.innerText||'').trim().slice(0,120);"
                 "const hit=/saman_temp_file|\\.(png|jpe?g|webp|gif|pdf|docx?|xlsx?|pptx?|zip|csv|md|txt|mp4)(\\?|#|$)/i.test(u);"
                 "if(!hit&&!a.hasAttribute('download'))return;"
                 "out.push({url:u.slice(0,600),name:name});});"
                 "return out})()")

    def answer_files(self):
        """最后一条回复里的附件/下载链接：[{url, name}]。"""
        try:
            return self.js(self._FILES_JS % (self._AFTER_LAST_BUBBLE % (SEL_BUBBLE, SEL_ANSWER))) or []
        except Exception as e:
            log("取附件失败：%r" % (e,))
            return []

    def last_bubble(self) -> str:
        return (self.js(
            "(()=>{const lists=[...document.querySelectorAll('[data-testid=\\\"message-list\\\"]')]"
            ".filter(l=>l.offsetParent!==null);"
            "const scope=lists.length?lists[lists.length-1]:document;"
            "const a=scope.querySelectorAll(%r);"
            "if(!a.length)return '';return (a[a.length-1].innerText||'')})()"
            % SEL_BUBBLE) or "")

    def finished_marker(self) -> bool:
        """豆包彻底答完时，**这条回复**的 preamble 文字会变成「共用时 …」。

        只读当前这条回复的，不能读页面上第一个 —— 历史回答的 preamble
        一直留在 DOM 里且都是「共用时」，读了就等于恒定返回真。
        """
        v = self.js(
            "(()=>{const box=%s;if(!box)return '';"
            "const p=box.querySelector(%r);"
            "if(!p||p.offsetParent===null)return '';"
            "return (p.innerText||'').trim()})()" % (self._box(), SEL_BUSY)) or ""
        return "共用时" in v

    def actions_ready(self) -> bool:
        """当前这条回复底部是否已经出现「复制 / 点赞 / 重新生成」那排按钮。

        豆包分段输出、中途停顿时这排按钮不出现，只有真正答完才出现。
        读不到（页面异常）时返回 True，按原来的判定走，不额外拦。
        """
        try:
            return bool(self.js(
                "(()=>{const box=%s;if(!box)return 0;"
                "return box.querySelector('[data-testid=\"message_action_copy\"],[data-testid=\"message_action_regenerate\"]')?1:0})()"
                % (self._box(),)))
        except Exception:
            return True

    # ---- 动作 ----
    def _click_xy(self, x, y):
        for _t in ("mouseMoved", "mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent",
                      {"type": _t, "x": float(x), "y": float(y),
                       "button": "left", "clickCount": 1})
            time.sleep(0.12)

    def ensure_cloud_mode(self, timeout=6.0) -> str:
        """工作会话若绑在「工作 · 本地电脑」，先切到「工作 · 云电脑」。

        豆包桌面版同一个账号同一时间只允许一个会话占用本地电脑；别的会话正在干活时，
        在绑了本地电脑的会话里点发送会弹「请稍后再试」，草稿留在输入框，桥会误判发送失败。
        实测「工作 · 云电脑」既能读本机 D:\\ 文件、命令仍在本机执行（hostname=LAPTOP-0UBBTGQC），
        又能和其它窗口同时生成，所以桥在发送前统一做这一步。
        """
        try:
            chip = (self.js(
                "(()=>{const b=document.querySelector('[data-testid=\"chat_input_action_mode\"]');"
                "return b?(b.innerText||'').trim():''})()") or "").strip()
            if not chip:
                return ""
            if ("LAPTOP-" not in chip) and ("本地电脑" not in chip):
                return chip
            item_js = (
                "(()=>{const es=[...document.querySelectorAll('[role=\"menuitem\"]')]"
                ".filter(e=>{const r=e.getBoundingClientRect();"
                "const t=(e.innerText||'').trim().replace(/\\s+/g,' ');"
                "return r.width>50&&r.height>20&&t.includes('云电脑')&&t.length<30});"
                "const e=es[es.length-1];if(!e)return '';"
                "const r=e.getBoundingClientRect();"
                "return JSON.stringify({x:r.left+r.width/2,y:r.top+r.height/2})})()")
            if not self.js(item_js):
                b = self.js(
                    "(()=>{const b=document.querySelector('[data-testid=\"chat_input_action_mode\"]');"
                    "if(!b)return '';const r=b.getBoundingClientRect();"
                    "return JSON.stringify({x:r.left+r.width/2,y:r.top+r.height/2})})()")
                if not b:
                    return chip
                d = json.loads(b)
                self._click_xy(d["x"], d["y"])
                time.sleep(0.7)
            item = self.js(item_js)
            if not item:
                log("切「工作 · 云电脑」：没找到菜单项（当前工作环境 %s）" % chip)
                # 菜单点开了却没这项（基础套餐没有云电脑）：把菜单收掉，
                # 否则那层浮层会挡住后面的发送键，白报 no-button。
                try:
                    for _t in ("keyDown", "keyUp"):
                        self.call("Input.dispatchKeyEvent",
                                  {"type": _t, "key": "Escape", "code": "Escape",
                                   "windowsVirtualKeyCode": 27, "nativeVirtualKeyCode": 27})
                        time.sleep(0.05)
                except Exception:
                    pass
                return chip
            di = json.loads(item)
            self._click_xy(di["x"], di["y"])
            t0 = time.time()
            while time.time() - t0 < timeout:
                time.sleep(0.25)
                cur = (self.js(
                    "(()=>{const b=document.querySelector('[data-testid=\"chat_input_action_mode\"]');"
                    "return b?(b.innerText||'').trim():''})()") or "").strip()
                if cur == "云电脑":
                    time.sleep(0.4)
                    log("工作环境从「%s」切到「云电脑」（沙盒未就绪或服务忙时会拒发）" % chip)
                    return cur
            cur = (self.js(
                "(()=>{const b=document.querySelector('[data-testid=\"chat_input_action_mode\"]');"
                "return b?(b.innerText||'').trim():''})()") or "").strip()
            log("切「工作 · 云电脑」没生效：%s → %s" % (chip, cur or "?"))
            return cur
        except Exception as e:
            log("切「工作 · 云电脑」失败：%r" % (e,))
            return ""

    @staticmethod
    def _approve_find_js() -> str:
        """定位当前真正需要点的权限弹窗：优先模态框 [role=dialog]/[role=alertdialog]；
        非模态底部权限条必须父容器文本含明确权限语境才认（避免误点聊天正文/工具卡片里的按钮）。
        只找可见且未禁用按钮；sig 由弹窗/容器文本决定，同一弹窗稳定不变。"""
        return r"""(function(){
  function vis(el){
    if(!el) return false;
    var r = el.getBoundingClientRect();
    if(r.width < 10 || r.height < 10 || r.bottom <= 0 || r.top >= (window.innerHeight || 0)) return false;
    var st = getComputedStyle(el);
    return st.display !== 'none' && st.visibility !== 'hidden' && st.opacity !== '0';
  }
  function norm(s){ return (s || '').replace(/\s+/g, ' ').trim(); }
  function isBtn(b){
    if(!vis(b) || b.disabled || b.getAttribute('aria-disabled') === 'true') return false;
    var t = norm(b.innerText || b.textContent);
    return /^本次对话允许/.test(t) || /^允许一次/.test(t);
  }
  function pickIn(root, mode){
    var bs = Array.prototype.slice.call(root.querySelectorAll('button, [role="button"]')).filter(isBtn);
    if(mode === 'once') bs = bs.filter(function(b){ return /^允许一次/.test(norm(b.innerText || b.textContent)); });
    if(!bs.length) return null;
    if(mode !== 'once'){
      var ps = bs.filter(function(b){ return /^本次对话允许/.test(norm(b.innerText || b.textContent)); });
      if(ps.length) return ps[0];
    }
    return bs[0];
  }
  var ds = Array.prototype.slice.call(document.querySelectorAll('[role="dialog"], [role="alertdialog"]')).filter(vis);
  for(var i = ds.length - 1; i >= 0; i--){
    var b = pickIn(ds[i], 'any');
    if(b){
      var dt = norm(ds[i].innerText || ds[i].textContent), r = b.getBoundingClientRect();
      return JSON.stringify({sig: 'dlg|' + dt.slice(0, 160),
        kind: /^本次对话允许/.test(norm(b.innerText || b.textContent)) ? 'persist' : 'once',
        prompt: dt.slice(0, 100), isDialog: true,
        x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2)});
    }
  }
  var all = Array.prototype.slice.call(document.querySelectorAll('button')).filter(function(b){
    if(!isBtn(b)) return false;
    return b.getBoundingClientRect().top > (window.innerHeight || 0) * 0.5;
  });
  for(var j = 0; j < all.length; j++){
    var b2 = all[j], ctx = '', el = b2.parentElement, depth = 0;
    while(el && depth < 5){
      var tx = norm(el.innerText || '');
      if(tx.length > ctx.length && tx.length < 500) ctx = tx;
      el = el.parentElement; depth++;
    }
    if(!/权限|是否允许|允许执行|授权|运行命令/.test(ctx)) continue;
    var r2 = b2.getBoundingClientRect();
    return JSON.stringify({sig: 'bar|' + ctx.slice(0, 120),
      kind: /^本次对话允许/.test(norm(b2.innerText || b2.textContent)) ? 'persist' : 'once',
      prompt: ctx.slice(0, 80), isDialog: false,
      x: Math.round(r2.left + r2.width / 2), y: Math.round(r2.top + r2.height / 2)});
  }
  return '';
})()"""

    @staticmethod
    def _approve_click_expr(kind: str, inner: bool, pointer: bool, only_dialog: bool) -> str:
        """生成一次（且仅一次）JS 点击的表达式：不 focus()、不双击、不发键盘事件。"""
        return """(function(){
  function vis(el){
    if(!el) return false;
    var r = el.getBoundingClientRect();
    if(r.width < 10 || r.height < 10 || r.bottom <= 0 || r.top >= (window.innerHeight || 0)) return false;
    var st = getComputedStyle(el);
    return st.display !== 'none' && st.visibility !== 'hidden' && st.opacity !== '0';
  }
  function norm(s){ return (s || '').replace(/\\s+/g, ' ').trim(); }
  var mode = %s, wantInner = %s, wantPtr = %s, onlyDlg = %s;
  function matchBtn(root){
    var bs = Array.prototype.slice.call(root.querySelectorAll('button, [role="button"]')).filter(function(b){
      if(!vis(b) || b.disabled || b.getAttribute('aria-disabled') === 'true') return false;
      var t = norm(b.innerText || b.textContent);
      return mode === 'once' ? /^允许一次/.test(t) : (/^本次对话允许/.test(t) || /^允许一次/.test(t));
    });
    if(mode !== 'once'){
      var ps = bs.filter(function(b){ return /^本次对话允许/.test(norm(b.innerText || b.textContent)); });
      if(ps.length) return ps[0];
    }
    return bs.length ? bs[0] : null;
  }
  var ds = Array.prototype.slice.call(document.querySelectorAll('[role="dialog"], [role="alertdialog"]')).filter(vis);
  var btn = null;
  for(var i = ds.length - 1; i >= 0; i--){ btn = matchBtn(ds[i]); if(btn) break; }
  if(!btn && !onlyDlg){
    var all = Array.prototype.slice.call(document.querySelectorAll('button')).filter(function(b){
      if(!vis(b) || b.disabled || b.getAttribute('aria-disabled') === 'true') return false;
      if(b.getBoundingClientRect().top <= (window.innerHeight || 0) * 0.5) return false;
      var t = norm(b.innerText || b.textContent);
      return /^本次对话允许/.test(t) || /^允许一次/.test(t);
    });
    btn = all.length ? all[0] : null;
  }
  if(!btn) return false;
  var target = wantInner ? (btn.querySelector('span, div') || btn) : btn;
  if(wantPtr){
    var r = btn.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 2;
    var seq = ['pointerover', 'pointerdown', 'mousedown', 'pointerup', 'mouseup'];
    for(var k = 0; k < seq.length; k++){
      try {
        var Ev = seq[k].indexOf('pointer') === 0 ? PointerEvent : MouseEvent;
        target.dispatchEvent(new Ev(seq[k], {bubbles: true, cancelable: true, view: window, clientX: cx, clientY: cy, button: 0}));
      } catch(e) {}
    }
  }
  target.click();
  return true;
})()""" % (
            json.dumps(kind or "persist"),
            "true" if inner else "false",
            "true" if pointer else "false",
            "true" if only_dialog else "false",
        )

    def approve_cloud_confirm(self) -> str:
        """权限弹窗自动点「本次对话允许」（它写权限记忆，后续同类动作不再弹，优于「允许一次」）。
        安全边界（2026-12-25 梳理加固，替代旧版 5 级连发 + Ctrl+Enter）：
        - 每次调用最多执行一步点击（约 0.2~0.3s，不阻塞取字轮询）；同一弹窗按
          JS点击 → JS合成鼠标 → 内层文字节点 → CDP坐标（仅限模态框）逐级尝试。
        - 每个弹窗有独立冷却退避：1.5s / 3s / 5s，之后顽固弹窗最多每 15s 温和重试一次，
          冷却期间完全不查 CDP，绝不会每隔一两秒对页面狂点。
        - 绝不发 Ctrl+Enter 等键盘事件（聊天页可能把输入框草稿发出去），绝不 focus() 抢焦点。
        默认本地模式 + always_allow 下不会弹权限窗；仅显式切云电脑或历史残留弹窗时兜底。
        返回 "clicked" 或 ""。"""
        now = time.time()
        if now < getattr(self, "_approve_next_ts", 0.0):
            return ""
        if now - getattr(self, "_approve_ts", 0.0) < 0.5:
            return ""
        self._approve_ts = now
        find_js = self._approve_find_js()
        try:
            raw = self.js(find_js)
        except Exception:
            return ""
        if not raw:
            self._approve_state = None
            return ""
        try:
            d = json.loads(raw) if isinstance(raw, str) else raw
        except Exception:
            return ""
        if not isinstance(d, dict) or not d.get("sig"):
            self._approve_state = None
            return ""
        sig = str(d.get("sig"))
        kind = str(d.get("kind") or "persist")
        is_dlg = bool(d.get("isDialog"))
        prompt = str(d.get("prompt") or "")[:100]
        st = getattr(self, "_approve_state", None)
        if not isinstance(st, dict) or st.get("sig") != sig:
            st = {"sig": sig, "step": 0}
            self._approve_state = st
            log("发现权限弹窗（%s），准备安全自动允许：%s" % ("模态" if is_dlg else "底部权限条", prompt[:70]))
        step = int(st.get("step") or 0)
        try:
            if step == 0:
                desc = "JS点击"
                ran = self.js(self._approve_click_expr(kind, False, False, is_dlg))
            elif step == 1:
                desc = "JS合成鼠标事件"
                ran = self.js(self._approve_click_expr(kind, False, True, is_dlg))
            elif is_dlg and step == 2:
                desc = "JS点内层文字节点"
                ran = self.js(self._approve_click_expr(kind, True, False, True))
            elif is_dlg and step == 3:
                desc = "CDP坐标点模态按钮"
                try:
                    d2 = json.loads(self.js(find_js) or "{}")
                except Exception:
                    d2 = {}
                if isinstance(d2, dict) and d2.get("isDialog") and d2.get("sig") == sig:
                    self._click_xy(d2["x"], d2["y"])
                    ran = True
                else:
                    ran = False
            else:
                desc = "低频温和重试"
                ran = self.js(self._approve_click_expr(kind, False, True, is_dlg))
        except Exception:
            ran = False
            desc = "点击异常"

        time.sleep(0.25 if is_dlg else 0.15)
        try:
            after = self.js(find_js)
            same = False
            if after:
                ad = json.loads(after) if isinstance(after, str) else after
                same = isinstance(ad, dict) and ad.get("sig") == sig
        except Exception:
            same = True  # 查询异常不冒进连点，按未确认进冷却
        if not same:
            log("已安全自动允许权限弹窗（%s，有效=%s）：%s" % (desc, ran, prompt[:60]))
            self._approve_state = None
            self._approve_next_ts = 0.0
            self._approve_lastlog = now
            return "clicked"

        st["step"] = step + 1
        if is_dlg:
            delay = {1: 1.5, 2: 3.0, 3: 5.0}.get(st["step"], 15.0)
        else:
            delay = 3.0 if st["step"] == 1 else 15.0
        self._approve_next_ts = time.time() + delay
        if now - getattr(self, "_approve_lastlog", 0.0) >= 15:
            self._approve_lastlog = now
            log("权限弹窗暂未点掉（第 %d 步 %s 未生效，%.0f 秒后再轻试，不发键盘）：%s" % (
                step + 1, desc, delay, prompt[:60]))
        return ""

    _LOCAL_ENV_JS = r"""

(async () => {
  const out = {ok:false, chip:'', localDeviceId:'', appId:0, scopes:[], selOk:false, runtimeType:null, sandboxReady:false, sandboxStatus:'', hasNeotix:false, err:''};
  try {
    out.chip = ((document.querySelector('[data-testid="chat_input_action_mode"]')||{}).innerText || '').trim();
    out.hasNeotix = typeof window.neotix !== 'undefined' && !!window.neotix;
    const arr = window["chunk_@flow-web/desktop"];
    if (!Array.isArray(arr)) throw new Error("no desktop chunk array");
    let req = null;
    arr.push([["dbk" + Date.now() + Math.random()], {}, (r) => { req = r; }]);
    let deviceId = "", aid = 582478;
    try {
      const upm = req("s").uniParamsManager;
      deviceId = upm.getParam("device_id") || "";
      aid = Number(upm.getParam("aid")) || 582478;
    } catch (e) {}
    if (!deviceId) {
      try { deviceId = JSON.parse(localStorage.getItem("client_device_info") || "{}").deviceId || ""; } catch (e) {}
    }
    const dc = req("rU4");
    const container = dc.N ? dc.N() : dc.y();
    let tok = null;
    try { tok = req("Cq").A.RuntimeEnvironment.Service; } catch (e) {}
    if (!tok) {
      try { tok = req("nP6").E("agent.runtime-environment.service"); } catch (e) {}
    }
    const svc = tok ? (container.getAsync ? await container.getAsync(tok) : container.get(tok)) : null;
    if (svc && !deviceId) deviceId = svc.getState("__dbask_probe__").localDeviceId || "";
    out.localDeviceId = deviceId;
    out.appId = aid;
    if (!deviceId) throw new Error("localDeviceId empty");
    const sel = {deviceId: deviceId, runtimeType: 2, appId: aid};

    const scopes = [];
    const addScope = (v) => {
      v = String(v || "").trim();
      if (v && v.length <= 128 && scopes.indexOf(v) < 0) scopes.push(v);
    };
    const m = (location.href || "").match(/\/chat\/(\d{6,})/);
    if (m) addScope(m[1]);
    const getSt = (name) => {
      for (const mid of ["oi", "Qwv"]) {
        try {
          const m = req(mid);
          if (m && typeof m.B === "function") {
            const v = m.B(name);              // oi.B 直接返回 state 对象
            if (v) return (typeof v.getState === "function") ? v.getState() : v;
          }
          if (m && typeof m.Q === "function") {
            const st = m.Q(name);
            if (st && st.getState) return st.getState();
          }
        } catch (e) {}
      }
      return null;
    };
    try {
      const cv = (getSt("chatViewCoreStore") || {}).currentChatViewConfig || {};
      for (const k of ["chatKey", "chatId", "localChatId", "localConversationId", "conversationId"]) {
        if (typeof cv[k] === "string") addScope(cv[k]);
      }
    } catch (e) {}
    try {
      const ci = getSt("chatInputStore") || {};
      for (const k of Object.keys(ci)) {
        if (/^(chatId|chatKey|scopeId|conversationId|draftId|localChatId|inputConversationKey)$/i.test(k) && typeof ci[k] === "string") addScope(ci[k]);
      }
    } catch (e) {}
    out.scopes = scopes.slice(0, 8);

    let eT = null;
    try { eT = req("QY").t; } catch (e) {}
    for (const s of out.scopes) {
      if (eT) { try { eT(s, sel); } catch (e) {} }
      if (svc) { try { svc.applySyncedSelection(s, sel); } catch (e) {} }
    }
    const primary = m ? m[1] : (out.scopes[0] || "");
    if (svc && primary && typeof svc.applySelection === "function") {
      try { await svc.applySelection(primary, sel, {source: "task_runtime_env_button_select"}); } catch (e) {}
    }

    try {
      const sbCtrl = req("TSj").sandboxEnvironmentController;
      let sb = await sbCtrl.query();
      if (!sb || !sb.isReady) {
        if (!window.__dbaskSbUpdateAt || Date.now() - window.__dbaskSbUpdateAt > 30000) {
          window.__dbaskSbUpdateAt = Date.now();
          try { sbCtrl.requestUpdate(); } catch (e) {}
        }
        const t0 = Date.now();
        while (Date.now() - t0 < 15000) {
          await new Promise(r => setTimeout(r, 800));
          try { sb = await sbCtrl.query(); if (sb && sb.isReady) break; } catch (e) {}
        }
      }
      out.sandboxReady = !!(sb && sb.isReady);
      out.sandboxStatus = sb ? (sb.status || "") : "";
    } catch (e) { out.sandboxStatus = "err:" + String(e); }

    let rt = null, localOk = false;
    if (svc) {
      for (const s of out.scopes) {
        try {
          const st = svc.getState(s);
          if (st && st.selection) {
            rt = st.selection.runtimeType;
            if (rt === 2) localOk = true;
          }
        } catch (e) {}
      }
    }
    out.runtimeType = rt;
    out.selOk = localOk;
    out.chip = ((document.querySelector('[data-testid="chat_input_action_mode"]')||{}).innerText || '').trim();
    out.ok = !!(out.hasNeotix && out.sandboxReady && (localOk || /本地电脑|LAPTOP/.test(out.chip)));
  } catch (e) { out.err = String(e); }
  return out;
})()
"""

    def _eval_async(self, expr: str, timeout: float = 25.0):
        """执行返回 Promise 的页面表达式并等结果（局部会话原生服务调用需要 await）。"""
        r = self.call("Runtime.evaluate", {"expression": expr, "awaitPromise": True,
                                           "returnByValue": True}, timeout=timeout) or {}
        res = r.get("result") or {}
        if isinstance(res, dict) and "result" not in res and "value" in res:
            return res.get("value")
        return (res.get("result") or {}).get("value")

    def ensure_local_mode(self, timeout=8.0) -> str:
        """切到真正的「本地电脑」（runtimeType=2）并确认本地沙盒已就绪。

        2026-12-25 重写：不再用屏幕外坐标点菜单（屏幕外菜单弹层打不开/落错位置），改为直接调用
        豆包原生 DI 服务 RuntimeEnvironment.Service.applySyncedSelection / applySelection 写入
        当前会话（含新任务草稿作用域）的 selectedDevice = {runtimeType: LocalPC(2), deviceId: 本机}，
        并查询 sandboxEnvironmentController 确认本地沙盒 isReady=true（未就绪自动触发一次初始化）。
        只有原生豆包窗口（带 window.neotix）支持本地沙盒；原生窗口默认就选本地电脑。
        """
        self.last_exec_local = False
        t0 = time.time()
        last_info = None
        while True:
            try:
                info = self._eval_async(self._LOCAL_ENV_JS, timeout=22.0)
            except Exception as e:
                info = {"err": repr(e), "chip": ""}
            last_info = info or {}
            chip = (last_info.get("chip") or "").strip()
            if last_info.get("ok"):
                self.last_exec_local = True
                log("本地电脑已就绪（原生沙盒 %s，runtimeType=%s，scope 数 %d，chip=%s）" %
                    (last_info.get("sandboxStatus") or "READY", last_info.get("runtimeType"),
                     len(last_info.get("scopes") or []), chip or "本地电脑"))
                return chip or "本地电脑"
            if time.time() - t0 >= timeout:
                break
            time.sleep(0.4)
        last_info = last_info or {}
        log("本地电脑就绪检查未过：hasNeotix=%s sandbox=%s(%s) selOk=%s chip=%s err=%s" % (
            last_info.get("hasNeotix"), last_info.get("sandboxStatus"),
            last_info.get("sandboxReady"), last_info.get("selOk"),
            last_info.get("chip"), str(last_info.get("err"))[:120]))
        return (last_info.get("chip") or "").strip()

    _PERM_JS_PRESS = (
        "(function(b){if(!b)return false;"
        "const o={bubbles:true,cancelable:true,view:window,button:0,buttons:1};"
        "b.dispatchEvent(new PointerEvent('pointerover',Object.assign({pointerId:1,pointerType:'mouse',isPrimary:true},o)));"
        "b.dispatchEvent(new PointerEvent('pointerdown',Object.assign({pointerId:1,pointerType:'mouse',isPrimary:true},o)));"
        "b.dispatchEvent(new MouseEvent('mousedown',o));"
        "b.dispatchEvent(new PointerEvent('pointerup',Object.assign({pointerId:1,pointerType:'mouse',isPrimary:true,buttons:0},o)));"
        "b.dispatchEvent(new MouseEvent('mouseup',Object.assign({},o,{buttons:0})));"
        "b.click();return true})(%s)"
    )
    _PERM_JS_CLOSE = (
        "(function(){const ms=[...document.querySelectorAll('[role=menu][data-state=open]')]"
        ".filter(x=>x.querySelector('[role=menuitem]'));"
        "for(const m of ms){m.dispatchEvent(new KeyboardEvent('keydown',"
        "{key:'Escape',code:'Escape',keyCode:27,which:27,bubbles:true,cancelable:true}));}"
        "return ms.length})()"
    )
    _PERM_BTN_JS = (
        "[...document.querySelectorAll('button[data-slot=dropdown-menu-trigger],button[aria-haspopup=menu]')]"
        ".filter(x=>/^(全部允许|按需确认|始终询问)$/.test((x.getAttribute('aria-label')||'').trim())"
        "&&x.getBoundingClientRect().width>20).pop()"
    )

    def _perm_ls_mode(self) -> str:
        try:
            raw = self.js("localStorage.getItem('doubao-authorization-mode') || ''") or ""
            if raw:
                m = re.search(r'"mode"\s*:\s*"([^"]+)"', raw)
                if m:
                    return m.group(1)
        except Exception:
            pass
        return ""

    def _perm_cur_label(self) -> str:
        try:
            return (self.js("(function(b){return b?(b.getAttribute('aria-label')||'').trim():''})(%s)"
                            % self._PERM_BTN_JS) or "").strip()
        except Exception:
            return ""

    def ensure_full_allow(self, perm=None, timeout=6.0) -> str:
        """发送前把权限切到目标档（默认「全部允许」，显式传 ask_risky/ask/按需确认 时切「按需确认」）。

        2026-12-23 实测定稿（纯 JS 派发事件，10/10 离屏交替切换通过）：
        豆包新版里权限按钮仍是 `button[aria-label="全部允许"|"按需确认"]`（`dropdown-menu-trigger`），
        点开后直接是 `role=menuitem` 三选一叶项（始终询问 / 按需确认 / 全部允许），没有二级悬停菜单。
        之所以之前坐标点击失灵：桥窗口放在屏幕外（y=20000）或被遮挡时，Blueprint OverflowList
        会把工具栏按钮（包括权限按钮）设成 `visibility: hidden` 且不随宽度恢复立即重算——
        但 React 的事件委托与 Radix Trigger 的 pointerdown 监听不检查 `visibility`，
        直接对元素 `dispatchEvent` 发送 pointerdown/mousedown/click 即可稳定触发。
        本方法不移动窗口、不发坐标鼠标事件，只在元素上合成事件并核对按钮标签 + localStorage。
        任何异常只记日志返回空串，绝不阻断发送。
        """
        pval = str(perm if perm is not None else (getattr(self, "perm", None) or PERM_MODE or "fullAccess")).strip()
        low = pval.lower()
        want_full = low not in ("ask", "ask_risky", "always_ask", "manual", "onrequest", "on_request", "按需确认")
        target_label = "全部允许" if want_full else "按需确认"
        hint = "不受限制" if want_full else "有风险的操作"
        ls_expect = "always_allow" if want_full else "ask_risky"

        def _label_ok(al):
            if want_full:
                return al == "全部允许"
            return al in ("按需确认", "始终询问")

        def _ls_ok(md):
            return (md == ls_expect) if want_full else (md in ("ask_risky", "always_ask"))

        # 2026-12-25：优先直接写豆包权限状态 store（Ccw），不依赖工具栏按钮在离屏窗口里的布局。
        try:
            pm_js = """
(() => {
  try {
    const arr = window["chunk_@flow-web/desktop"];
    let req = null;
    arr.push([["dbkp" + Date.now() + Math.random()], {}, (r) => { req = r; }]);
    if (!req.m["Ccw"]) return "";
    const wantFull = %s;
    const mode = wantFull ? "always_allow" : "ask_risky";
    const st = req("Ccw").R.getState();
    st.setMode(mode);
    if (wantFull) { try { st.markAlwaysAllowConfirmed(); } catch (e) {} }
    let cur = st.mode;
    try { if (req("Ccw").k) cur = req("Ccw").k() || cur; } catch (e) {}
    cur = cur || mode;
    try { localStorage.setItem("doubao-authorization-mode", JSON.stringify({mode: cur, confirmedAlwaysAllow: true})); } catch (e) {}
    return cur;
  } catch (e) { return ""; }
})()
""" % ("true" if want_full else "false")
            cur_pm = self.js(pm_js) or ""
            if _ls_ok(cur_pm):
                log("权限已切到「%s」（权限状态 store 直设，当前=%s）" % (target_label, cur_pm))
                return target_label
        except Exception as e:
            log("权限 store 直设异常，退回界面菜单方式：%r" % (e,))

        try:
            chip0 = (self.js(
                "(()=>{const b=document.querySelector('[data-testid=chat_input_action_mode]');"
                "return b?(b.innerText||'').trim():''})()") or "").strip()
            if "云电脑" in chip0 and "本地电脑" not in chip0:
                # 云电脑模式工具栏没有「全部允许/按需确认」下拉（它属于本地电脑工具执行）；
                # 云电脑执行中的确认弹窗由等待循环里的 approve_cloud_confirm 每秒兜底。
                log("当前为「云电脑」模式，跳过本地权限下拉切换（确认弹窗由 approve_cloud_confirm 兜底）")
                return target_label
            al0 = self._perm_cur_label()
            if not al0:
                # 本地模式下新页面可能还没渲染出权限按钮，先轮询最多 8 秒等它出现
                t_wait = time.time()
                while not al0 and time.time() - t_wait < 8.0:
                    time.sleep(0.4)
                    al0 = self._perm_cur_label()
                    chip_now = (self.js(
                        "(()=>{const b=document.querySelector('[data-testid=chat_input_action_mode]');"
                        "return b?(b.innerText||'').trim():''})()") or "").strip()
                    if "云电脑" in chip_now and "本地电脑" not in chip_now:
                        log("切权限前页面转为「云电脑」模式，跳过本地权限下拉")
                        return target_label
            if al0 and _label_ok(al0):
                md0 = self._perm_ls_mode()
                if not md0 or _ls_ok(md0):
                    return target_label

            leaf_js = (
                "[...document.querySelectorAll('[role=menu] [role=menuitem]')]"
                ".filter(e=>e.getAttribute('aria-haspopup')!=='menu'&&"
                "(e.textContent||'').includes(%s)).pop()" % json.dumps(hint, ensure_ascii=False)
            )
            for _attempt in range(3):
                has_leaf = self.js("(function(e){return !!e})(%s)" % leaf_js)
                if not has_leaf:
                    st = self.js("(function(b){return b?(b.getAttribute('data-state')||''):''})(%s)" % self._PERM_BTN_JS)
                    if st == "open":
                        self.js(self._PERM_JS_PRESS % self._PERM_BTN_JS)
                        time.sleep(0.35)
                    self.js(self._PERM_JS_PRESS % self._PERM_BTN_JS)
                    t0 = time.time()
                    while time.time() - t0 < 2.5:
                        if self.js("(function(e){return !!e})(%s)" % leaf_js):
                            has_leaf = True
                            break
                        time.sleep(0.2)
                if has_leaf:
                    self.js(self._PERM_JS_PRESS % leaf_js)
                    time.sleep(0.5)
                    # 确认弹窗兜底（首次开「全部允许」偶发）
                    self.js(self._PERM_JS_PRESS % (
                        "[...document.querySelectorAll('button')].filter(x=>{"
                        "const t=(x.textContent||'').trim();"
                        "return /^(开启全部允许|确认开启)$/.test(t)}).pop()"))
                    tv = time.time()
                    while time.time() - tv < timeout:
                        al = self._perm_cur_label()
                        md = self._perm_ls_mode()
                        if al and _label_ok(al) and (not md or _ls_ok(md)):
                            try:
                                self.js(self._PERM_JS_CLOSE)
                            except Exception:
                                pass
                            log("权限已切到「%s」（纯 JS 切换，label=%s, ls=%s）" % (target_label, al, md or "-"))
                            return target_label
                        time.sleep(0.25)
                try:
                    self.js(self._PERM_JS_CLOSE)
                except Exception:
                    pass
                time.sleep(0.3)
            log("切「%s」未完成（当前 label=%s, ls=%s；继续发送）" % (target_label, self._perm_cur_label(), self._perm_ls_mode() or "-"))
            return ""
        except Exception as e:
            try:
                self.js(self._PERM_JS_CLOSE)
            except Exception:
                pass
            log("切「%s」异常（已忽略，不阻断发送）：%r" % (target_label, e))
            return ""

    def _focus_editor(self) -> bool:
        """把焦点真正放到编辑器上。

        「新工作任务」页面用的是 tiptap/ProseMirror：`element.focus()` 不生效
        （document.activeElement 还是空的），必须用真实鼠标点一下，
        Input.insertText 才写得进去（12-08 实测：点前 len=1，点后 len=8）。
        """
        # 不抢前台：Page.bringToFront 会把豆包窗口弹到最前面（主人明确讨厌）。
        # 只让页面「以为」自己被聚焦，配合 CDP 鼠标事件即可写入。
        try:
            self.call("Emulation.setFocusEmulationEnabled", {"enabled": True})
        except Exception:
            pass
        if self.js("(()=>{const a=document.activeElement;"
                   "return !!(a&&/ProseMirror/.test(a.className||''))})()"):
            return True
        r = self.js(
            "(()=>{const e=document.querySelector('.ProseMirror')"
            "||document.querySelector('[data-testid=\"chat_input_input\"]')"
            "||document.querySelector('div[contenteditable=\"true\"]');"
            "if(!e)return '';const b=e.getBoundingClientRect();"
            "return JSON.stringify({x:Math.round(b.x+b.width/2),"
            "y:Math.round(b.y+b.height/2)})})()")
        if not r:
            return False
        try:
            d = json.loads(r)
        except Exception:
            return False
        for t in ("mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent",
                      {"type": t, "x": d["x"], "y": d["y"],
                       "button": "left", "clickCount": 1})
        time.sleep(0.25)
        return True

    def clear_editor(self):
        # 2026-12-05 串消息防线：页面里同时挂着多条会话的 DOM，querySelector 取到的
        # 「第一个编辑器」可能是隐藏会话的，文字会被写进别人那条对话里。
        #
        # 2026-12-08：**先真键盘，兜底才碰 DOM**。execCommand('delete') 只改 DOM、
        # 不碰前端框架的 model，删完编辑器会进入「看得见但打不进字」的死状态
        # （WorkBuddy 已实测：之后 insertText / 真鼠标 / 真键盘全失效，只能刷新页面）。
        if not self.draft():
            return
        self.js(
            "(()=>{const es=[...document.querySelectorAll(%r)].filter(e=>e.offsetParent!==null);"
            "const e=es.length?es[es.length-1]:null;if(!e)return 0;e.focus();return 1})()"
            % SEL_EDITOR)
        for t in ("keyDown", "keyUp"):
            self.call("Input.dispatchKeyEvent",
                      {"type": t, "modifiers": 2, "key": "a", "code": "KeyA",
                       "windowsVirtualKeyCode": 65})
            time.sleep(0.05)
        for t in ("keyDown", "keyUp"):
            self.call("Input.dispatchKeyEvent",
                      {"type": t, "key": "Backspace", "code": "Backspace",
                       "windowsVirtualKeyCode": 8, "nativeVirtualKeyCode": 8})
            time.sleep(0.05)
        time.sleep(0.1)
        if not self.draft():
            return
        self.js(
            "(()=>{const es=[...document.querySelectorAll(%r)].filter(e=>e.offsetParent!==null);"
            "const e=es.length?es[es.length-1]:null;if(!e)return 0;e.focus();"
            "const s=window.getSelection(),r=document.createRange();"
            "r.selectNodeContents(e);s.removeAllRanges();s.addRange(r);"
            "document.execCommand('delete',false,null);return 1})()" % SEL_EDITOR)

    def _draft_gone(self, seconds: float) -> bool:
        """等草稿从输入框消失。刚还原的最小化窗口里，豆包处理发送要慢一些，
        只等零点几秒会误判成「没发出去」（2026-12-10 23:46 实测：判了放弃，那句话却发出去并生成了）。"""
        t0 = time.time()
        while time.time() - t0 < seconds:
            if not (self.draft() or "").strip():
                return True
            time.sleep(0.2)
        return False

    # 「请稍后再试」：云电脑模式下多为服务端/沙盒忙，用 BUSY_BACKOFF 退避；
    # 本地电脑原生窗口下多会话本就可并发，这里只在遇到偶发限流/沙盒抖动时短等 2s 再试 1 次，
    # 不再按旧「本地只能 1 会话」的错误前提白等 5+15+30=50 秒。
    BUSY_BACKOFF = (5, 15, 30)
    LOCAL_BUSY_BACKOFF = (2,)

    def _busy_toast(self) -> bool:
        """只在可见浮层提示（toast / alert / status）里找「请稍后再试」。
        旧写法搜 document.body.innerText：聊天正文里只要出现这五个字（比如让豆包分析这段报错），
        就被误判成「本地电脑被占」，白白退避 5+15+30 秒后报 no-button。"""
        try:
            txt = self.js(
                "(()=>{const sels='[role=alert],[role=status],[data-sonner-toast],'"
                "+'[class*=toast],[class*=Toast]';"
                "const es=[...document.querySelectorAll(sels)];"
                "for(const e of es){const r=e.getBoundingClientRect();"
                "if(r.width<20||r.height<10)continue;"
                "if(e.closest('[data-testid=receive_message],[data-testid=send_message],.message_text_content'))continue;"
                "const t=(e.innerText||'').trim();"
                "if(t.length<=120&&(t.includes('请稍后再试')||t.includes('稍后重试')))return t;}"
                "return ''})()")
            if txt:
                log("页面浮层提示（触发退避）：%s" % str(txt)[:120])
                return True
            return False
        except Exception:
            return False

    def _submit(self, text: str) -> str:
        """写进输入框并按发送。返回 clicked / busy / no-button。"""
        self._focus_editor()
        self.clear_editor()
        self.call("Input.insertText", {"text": text})
        # 2026-12-25：必须确认文字真进了输入框！实测编辑器刚重挂载或工具栏重渲染时 Input.insertText
        # 会被吞，输入框仍是空的，随后点按钮后查「草稿没了」永远为真，误报 clicked 却其实发了个空消息。
        want_len = len((text or "").strip())
        need_min = max(1, min(6, want_len)) if want_len else 1
        inserted_ok = False
        for _ins in range(5):
            got_txt = (self.js(
                "(()=>{const es=[...document.querySelectorAll('[contenteditable=\"true\"]')]"
                ".filter(e=>e.getBoundingClientRect().width>40);"
                "const e=es.length?es[es.length-1]:null;return e?(e.innerText||'').trim():''})()") or "").strip()
            got_compact = re.sub(r"\s+", "", got_txt)
            if len(got_compact) >= need_min:
                inserted_ok = True
                break
            time.sleep(0.25)
            self._focus_editor()
            # 先清一次残留（若有半截文本）再重插，避免重复叠加半截内容
            try:
                self.clear_editor()
            except Exception:
                pass
            self.call("Input.insertText", {"text": text})
        if not inserted_ok:
            log("输入框多次写入仍为空（共需 %d 字），不点发送，直接报 no-button 交由上层重试" % want_len)
            return "no-button"
        # 空输入框时发送按钮是隐藏的，插入文字后前端要一拍才渲染出来，
        # 所以这里轮询最多 4 秒，别只 sleep 一次就点（会拿到 no-button）。
        for _ in range(20):
            time.sleep(0.2)
            r = self.js(
                "(()=>{const bs=[...document.querySelectorAll(%r)].filter(b=>b.offsetParent!==null);"
                "const b=bs.length?bs[bs.length-1]:null;"
                "if(b&&!b.disabled){b.click();return 'clicked'}return 'no-button'})()"
                % SEL_SEND)
            if r == "clicked":
                # 点了不等于发出去了：实测按钮 click 后草稿仍留在输入框（ProseMirror），
                # 桥却当成功，于是每轮都「已发送 → 等 0 字 → 超时」。这里必须核对草稿。
                if self._draft_gone(2.0):
                    return "clicked"
                if self._busy_toast():
                    log("页面弹「请稍后再试」（沙盒未就绪 / 服务忙），草稿还在")
                    return "busy"
                log("点了发送但草稿还在，改按 Enter")
                break
        # 「新工作任务」页面是 ProseMirror 编辑器，没有 chat_input_send_button：
        # 回车即发送。草稿还在就说明没提交成功，照旧报 no-button。
        try:
            for _t in ("keyDown", "keyUp"):
                self.call("Input.dispatchKeyEvent",
                          {"type": _t, "key": "Enter", "code": "Enter",
                           "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13})
                time.sleep(0.05)
            if self._draft_gone(4.0):
                log("没找到发送按钮，已用 Enter 提交")
                return "clicked"
        except Exception as e:
            log("Enter 提交失败：%r" % (e,))
        if self._busy_toast():
            log("页面弹「请稍后再试」（沙盒未就绪 / 服务忙），本轮未发出")
            return "busy"
        return "no-button"

    def send(self, text: str) -> str:
        """填文本 → 提交 → 确认进入生成。默认留在本地电脑（原生窗口支持多会话真并发）；
        只有显式设置 DOUBAO_EXEC_MODE=cloud 才切云电脑。
        本地模式遇到「请稍后再试」只短等重试（LOCAL_BUSY_BACKOFF，2 秒×1 次），不再按旧
        「本地只能 1 会话、被别的会话占着」的错误前提白等 5+15+30=50 秒；云电脑模式保留 BUSY_BACKOFF。"""
        # 2026-12-25 起默认「本地电脑」（原生窗口支持多会话本地真并发，互不抢占）；
        # 只有显式设置 DOUBAO_EXEC_MODE=cloud 才切云电脑。
        is_cloud = (os.environ.get("DOUBAO_EXEC_MODE") or "local").strip().lower() == "cloud"
        if is_cloud:
            self.ensure_cloud_mode()
            _chip_txt = (self.js(
                "(()=>{const b=document.querySelector('[data-testid=chat_input_action_mode]');"
                "return b?(b.innerText||'').trim():''})()") or "").strip()
            self.last_exec_mode = ("cloud" if "云电脑" in _chip_txt else "local")
        else:
            self.ensure_local_mode()
            _chip_txt = (self.js(
                "(()=>{const b=document.querySelector('[data-testid=chat_input_action_mode]');"
                "return b?(b.innerText||'').trim():''})()") or "").strip()
            if getattr(self, "last_exec_local", False):
                self.last_exec_mode = "local"
            else:
                self.last_exec_mode = ("cloud" if "云电脑" in _chip_txt else "local")
        self.ensure_full_allow(perm=getattr(self, "perm", None) or PERM_MODE)
        backoff = self.BUSY_BACKOFF if is_cloud else self.LOCAL_BUSY_BACKOFF
        for i, wait in enumerate((0,) + backoff):
            if wait:
                log("页面弹「请稍后再试」（%s），%d 秒后第 %d/%d 次重试" % (
                    "云电脑/服务忙" if is_cloud else "本地偶发忙，短等重试", wait, i, len(backoff)))
                time.sleep(wait)
            st = self._submit(text)
            if st != "busy":
                return st
        log("重试 %d 次仍弹「请稍后再试」（模式=%s），本轮放弃" % (len(backoff), self.last_exec_mode))
        return "no-button"


    def new_task(self) -> bool:
        """开一个「新工作任务」，并确认会话真的切过去了。

        为什么要用「新工作任务」而不是「新对话」（2026-12-05 用户指出）：
        豆包桌面版里「新对话」是纯聊天，**没有读写文件/执行操作的能力**；
        要做实际工作必须开「新工作任务」（侧栏第一项，Ctrl N）。
        早先的实现误打误撞点了它，后来被"修"成点「新对话」，反而把文件能力弄丢了。

        校验：URL 变化或消息数归零才算切换成功。
        """
        before_url = self.js("location.href") or ""
        # 2026-12-25：桥刚用 Target.createTarget 开出来的窗口本来就是「新工作任务」页（chrome://doubao-chat/chat），
        # 再点一次侧栏「新工作任务」会让 ProseMirror 编辑器二次重挂载，导致紧接着 Input.insertText 写入被重置丢失。
        # 已是无会话号且无历史回答的新任务页时直接复用，跳过重复点击。
        try:
            if not re.search(r"/chat/\d{6,}", before_url):
                n_ans0 = self.js("document.querySelectorAll(" + repr(SEL_ANSWER) + ").length") or 0
                chip0 = (self.js(
                    "(()=>{const b=document.querySelector('[data-testid=chat_input_action_mode]');"
                    "return b?(b.innerText||'').trim():''})()") or "").strip()
                if n_ans0 == 0 and chip0 and ("本地" in chip0 or "云电脑" in chip0 or "LAPTOP" in chip0 or chip0):
                    # 确认输入区已挂载（contenteditable 存在）
                    has_ed = self.js("!!document.querySelector('[contenteditable=\"true\"]')")
                    if has_ed:
                        log("当前已是新工作任务空页（%s），跳过重复点侧栏新工作任务" % (chip0[:20] or "工作"))
                        return True
        except Exception:
            pass
        # 只点「新工作任务」：豆包桌面版里「新对话」是纯聊天，没有读写文件/执行操作能力。
        # 侧栏可能还没渲染出来（新账号第一次打开时最明显），先等最多 3 秒、必要时展开侧栏，
        # 但绝不再退回点「新对话」——12-08 豆包2 就是这样丢掉了文件能力。
        _CLICK = ("(()=>{"
                  "const a=[...document.querySelectorAll('div[class*=\"sidebar_nav_item\"],a,button')];"
                  "const t=a.find(x=>/^新工作任务/.test((x.innerText||'').trim()));"
                  "if(!t){const g=document.querySelector('[class*=\"sidebar\"] [class*=\"collapse\"],[class*=\"sidebar-toggle\"]');"
                  "if(g){g.click();}return 0;}"
                  "t.click();return 1})()")
        clicked = 0
        for _ in range(10):
            clicked = self.js(_CLICK)
            if clicked:
                break
            time.sleep(0.3)
        if not clicked:
            log("找不到「新工作任务」按钮（侧栏可能没渲染），本轮不发送，避免写成纯聊天")
            return False
        sel = SEL_ANSWER
        for _ in range(15):
            time.sleep(0.4)
            url = self.js("location.href") or ""
            n = self.js("document.querySelectorAll(" + repr(sel) + ").length") or 0
            if url != before_url or n == 0:
                return True
        return False


# 新建任务后豆包会先自己来一句开场白。它不是对我们这句话的回答，但正文非空、
# 条数也够，实测被当成 27 字的「答案」直接交回 Orca（就是那句
# "Hi! What should I start on?"）。
_WELCOME = ("hi! what should i start on", "hi, what should i start on",
            "你好！先从什么开始呢", "你好! 先从什么开始呢", "你好，先从什么开始呢")


def is_welcome(text: str) -> bool:
    s = (text or "").strip().lower()
    if not s or len(s) > 60:
        return False
    return any(s.startswith(w) for w in _WELCOME)


def wait_answer(cdp: Cdp, before: str, timeout: int, idle: int, watch_quiet: bool = True,
                before_count=None, rnd: int = 0, on_progress=None,
                expect_chat: str = "") -> dict:
    """等到「我们这个气泡之后出现了回复」且连续 idle 秒不再变。返回统计。

    判定用「最后一条用户气泡之后有没有回复」，而不是「文本和发问前不一样」：
    后者在两次答案相同（比如都答「测试」）时会永远为假，直接卡到超时。

    on_progress(text)：文本每变一次就回调（最多 0.35 秒一次），用来做真流式。
    """
    t0 = time.time()
    grace_until = t0 + 3.0
    last, last_change, samples, longest = None, time.time(), 0, 0
    last_emit = 0.0
    gap = 0.35
    poll = 0.45 if STREAM else 0.7
    left_tries = 0
    _media_next = 0.0
    elapsed_seen = ""
    held = said_fb = gave_up = False     # 等过后续内容 / 说过兜底 / 说过放弃，各只记一次日志
    _hb_next = t0 + 30.0
    _approve_next = t0 + 1.0
    while time.time() - t0 < timeout:
        if _parent_gone():
            # 桥没了：再等下去没人收答案，还白占着 dbask.lock。
            log("父进程（桥）已退出，放弃等待并释放锁")
            return {"text": last or "", "chars": len(last or ""),
                    "seconds": round(time.time() - t0, 1),
                    "stopped": False, "error": "parent-gone"}
        if time.time() >= _approve_next:
            # 云电脑模式的「是否允许…」确认不点会整轮卡死，等答案期间顺手点掉。
            _approve_next = time.time() + 1.0
            cdp.approve_cloud_confirm()
        if time.time() >= _hb_next:
            # 12-07 09:14 实测：等了 1285 秒拿到 0 字，中间一行日志都没有，
            # 外面看就是「卡住」。每 30 秒报一次字数，别再静默。
            _hb_next = time.time() + 30.0
            log("等待回答中：已等 %.0fs，当前 %d 字" % (time.time() - t0, len(last or "")))
        _ft = float(os.environ.get("DOUBAO_FIRST_TOKEN_TIMEOUT", "1800"))
        # 12-17：页面那行「已处理 X 分 Y 秒」计时器还在走（last_change 一直在刷新）= 豆包确实
        # 在干活（长任务正文可能几十分钟 0 字），不算「无响应」；计时器也不动满 _ft 才放弃。
        # #413 真机回归跑了 80 分钟、页面 0 字，旧逻辑 30 分钟就退出 → 上层重试把同一条派单
        # 原文又点了两遍，机器人收了三遍、回了两遍「重复派单，同前」。
        if (not (last or "").strip() and time.time() - t0 >= _ft and not cdp.busy()
                and time.time() - last_change >= _ft):
            # 9012 场景：额度/限流/页面阻塞时对方一个字都不出，只靠总超时会空等一小时。
            # 首字超过阈值就按「无响应」结束，让上层看到原因而不是一直转。
            log("已等 %.0fs 仍 0 字，按无响应结束（可能额度/限流）" % (time.time() - t0))
            return {"text": "", "chars": 0, "seconds": round(time.time() - t0, 1),
                    "stopped": False, "error": "no-first-token"}
        if expect_chat and chat_now(cdp) != expect_chat:
            # 取答案期间被切到别的对话。不处理的话，下一次采样会把别人会话
            # 的最后一条回答当成这一轮的产出（实测读到过 538 字的外会话回答）。
            now_chat = chat_now(cdp)
            last, last_change = None, time.time()
            if goto_chat(cdp, expect_chat):
                left_tries = 0
                log("取答案时窗口被切走（%s），已切回 %s" % (now_chat, expect_chat))
            else:
                left_tries += 1
                log("取答案时窗口被切走且切不回（现在=%s，应为=%s），第 %d 次"
                    % (now_chat, expect_chat, left_tries))
                if left_tries >= 3:
                    return {"text": "", "chars": 0,
                            "seconds": round(time.time() - t0, 1),
                            "stopped": False, "error": "left-chat"}
                time.sleep(0.5)
                continue
        if _take_stop_flag():
            # 桥要我们停：先按页面上的停止键，再把已经写出来的内容交回去
            click_stop(cdp, chat_id=expect_chat or chat_now(cdp))
            return {"text": last or "", "chars": len(last or ""),
                    "seconds": round(time.time() - t0, 1),
                    "stopped": True, "cancelled": True}
        cur = cdp.last_answer()
        # 只把「刚进来那几秒」的开场白当噪声。超过窗口还出现同一句话，那就是
        # 豆包对我们的真实回答（12-06 实测：它真的回了 27 字的
        # "Hi! What should I start on?"，被这里清空后 wait_answer 永不满足，
        # 桥进程卡死、还占着全局锁）。
        if cur and is_welcome(cur) and time.time() - t0 < 6.0:
            cur = ""
        if cur and before and cur == before and time.time() < grace_until:
            # 发送后气泡/回答还没换过来，读到的还是上一条回答：先当没答。
            cur = ""
        if cur != last:
            last, last_change, samples = cur, time.time(), samples + 1
            longest = max(longest, len(cur or ""))
            if on_progress is not None:
                t_now = time.time()
                if t_now - last_emit >= gap:
                    last_emit = t_now
                    try:
                        on_progress(rnd, cur or "")
                    except Exception as e:
                        log("on_progress 失败：%r" % (e,))
        # 任务模式下正文会长时间不动，但页面上那行「已处理 X 分 Y 秒」在走。
        # 计时器还在动 = 豆包确实在干活，不能按「静默」收工。
        try:
            _et = cdp.elapsed_text()
        except Exception:
            _et = ""
        if _et and _et != elapsed_seen:
            elapsed_seen = _et
            last_change = time.time()
        quiet = time.time() - last_change
        busy = cdp.busy()
        if not (last or "").strip() and quiet >= 3.0 and time.time() >= _media_next:
            # 只回图不写字时文本永远是空的，走不到下面的收尾判断（实测：
            # 「画一张 128x128 的纯绿方块」回的就是 0 字 + 一张图）。
            # 图是异步渲染出来的，所以每 3 秒复查一次，不能只查一次。
            _media_next = time.time() + 3.0
            try:
                # 这里不能要求 not busy：豆包纯出图时会一直挂着「生成中」，
                # 实测 busy 恒为 thinking，一要求就白等到 240 秒超时。
                if cdp.answer_images():
                    log("这一轮只有图片、没有文字，按已完成处理")
                    return {"text": "", "chars": 0,
                            "seconds": round(time.time() - t0, 1), "stopped": True}
            except Exception as e:
                log("空文本查图失败：%r" % (e,))
        if watch_quiet and not (last or "").strip():
            # 只跑了工具、没输出文字（实测：页面显示「已处理 3 分 13 秒」+ 工具卡片，
            # 正文为空）。原来只认文字，于是每轮都等到 timeout，桥表现成卡死。
            # 这里按「完成但空回复」收工，让上游有机会重问或换法，而不是干等。
            # 12-09：原来是写死 45 秒。工具链跑起来但正文空、计时器也没动的长任务，
            # 45 秒就被判「空回复」收工（和千问 90 秒误杀同一类错）。改成可配、默认 180。
            if quiet >= int(os.environ.get("DOUBAO_EMPTY_QUIET", "180")) and not busy and cdp.actions_ready():
                log("这一轮只跑了工具、没有文字，按空回复收工")
                return {"text": "", "chars": 0, "empty": True,
                        "seconds": round(time.time() - t0, 1), "stopped": True}
        if watch_quiet and (last or "").strip():
            # 收工候选：preamble 变「共用时」+ 正文 2 秒没动，或正文 idle 秒没动。
            # 还要加一道：这条回复底部的「复制/重新生成」按钮已经出现。
            # 分段输出时上面的信号会短暂满足，但按钮还不会出现 —— 12-06 19:21
            # 只交出表格前三行，就是前一道判定太早。
            cand = (not busy) and ((quiet >= 2.0 and cdp.finished_marker())
                                   or quiet >= idle)
            done = bool(cand and cdp.actions_ready())
            if not done:
                # 兜底上限按「豆包到底在不在干活」分三档。原来一律 20/40 秒就收工，
                # 长任务（跑工具、写大文件）正文几分钟不动很正常，会被误砍。
                #   writing（有停止键）：明确还在生成 → 等到 20 分钟再说
                #   thinking（思考中/跑工具）：静默 180 秒
                #   其余：cand 40 秒，非 cand 20 秒
                if busy == "writing":
                    limit = 1200
                elif busy == "thinking":
                    # 有计时器在走时根本走不到这里（last_change 一直被刷新）；
                    # 走到这里说明计时器也没动，再给 10 分钟余量。
                    limit = 600
                else:
                    limit = 40 if cand else max(idle, 20)
                if quiet >= limit:
                    # 页面不给按钮（纯图、异常页）时不能无限等。
                    if not said_fb:
                        said_fb = True
                        log("收尾兜底：busy=%s，正文已 %d 秒没动，按完成处理"
                            % (busy, int(quiet)))
                    done = True
            if done and looks_cut(last):
                # 12-06 实测：任务模式下豆包分几段写，每段结束时都会短暂显示
                # 「共用时」、停止键也不在。只读到 124 字（结尾是半个「W」）就
                # 收工交差，而它在豆包窗口里接着写到了 1072 字。
                # 所以结尾像没写完时先不收工，看它会不会接着写。
                if quiet < CUT_WAIT:
                    if not held:
                        held = True
                        log("这一段显示结束了，但结尾像没写完，再等豆包接着写（最多 %d 秒）"
                            % CUT_WAIT)
                    done = False
                elif not gave_up:
                    gave_up = True
                    log("结尾像没写完，但正文已 %d 秒没动，按完成处理" % int(quiet))
            if done and cdp.answer_count() >= 1:
                if held:
                    log("等到了后续内容：%d 字" % len(last or ""))
                return {"text": last, "chars": len(last or ""),
                        "seconds": round(time.time() - t0, 1), "stopped": True}
        time.sleep(poll)
    return {"text": last or "", "chars": len(last or ""),
            "seconds": round(time.time() - t0, 1), "stopped": False}


QUOTA_PAT = re.compile(
    r"(积分|额度|余额|次数)[^。\n]{0,10}(用完|不足|耗尽|已尽)|请购买积分|升级套餐|购买积分")


def quota_blocked(text: str) -> bool:
    """豆包额度用尽时，它会把「积分已用完，请购买积分或升级套餐」当成回答直接吐出来。

    12-08 踩过：这句话被当成正常答案收下、交给 Orca，指挥方以为它还在干活，
    继续排活，连续白跑几轮（每轮还要等满超时）。这里只认同「短句 + 命中额度词」——
    长回答里提一句积分不算（那种多半是在讨论业务）。
    """
    t = (text or "").strip()
    if not t or len(t) > 80:
        return False
    return bool(QUOTA_PAT.search(t))

def looks_cut(text: str) -> bool:
    """结尾像不像「写到一半」。只用来决定收尾信号出现后要不要再等一会儿。

    looks_done 管不到的一种：最后一行只剩一两个字符（实测是半个「W」），
    前面一行以冒号结尾——这是豆包写到一半停住的样子。
    """
    if not looks_done(text):
        return True
    t = (text or "").rstrip()
    last_line = t.split("\n")[-1].strip()
    if last_line in ("```", "---", "***"):   # 代码块、分隔线正常收尾，不算写到一半
        return False
    # 表格行以 "|" 结尾，没有句号；不特判就会当成「写到一半」，白等 CUT_WAIT 秒，
    # 表现就是「豆包明明写完了，Orca 还在转」。
    if last_line.startswith("|") and last_line.endswith("|") and len(last_line) > 1:
        return False
    # 列表最后一条也常常不带句号（12-15 实测：「- 我这边：无后续动作，继续待命」）。
    # 不特判会被当成没写完：白等 45 秒后还要补「继续」，豆包就在窗口里自己接着说下去了。
    if re.match(r"^(?:[-*•]|\d+[.、)])\s+\S", last_line) and len(last_line) > 4:
        return False
    closed = last_line[-1] in "。！？.!?」”』）)】]…~"   # 结尾有收尾符号
    if len(t) <= 60:
        # 「好的」「正常」这种短回答不算。但 12-06 19:10 又实测到：只读到 21 个字
        # （「…A 方案里，电脑承担」）就收工了——句中有逗号、结尾没有任何收尾符号，
        # 这是写到半句停下了，而它在窗口里接着写了七八百字。
        return bool(re.search(r"[，、；：]", t)) and not closed
    return (not closed) or len(last_line) <= 4


def looks_done(text: str) -> bool:
    """粗判「像不像说完了」：只用来决定要不要补继续，不追求准确。"""
    t = (text or "").rstrip()
    if not t:
        return False
    if t.count("```") % 2 == 1:          # 代码块没闭合
        return False
    # 表格收尾：最后一个非空行是 |…| 的完整行，就是写完了。
    # 否则结尾的 "|" 会被下面「没有收尾符号就当作写到半句」的规则误判，
    # 桥会去补一句「继续」，后半截变成另一条气泡，最终只取到最后一条（表格只回一半）。
    _last = [ln.strip() for ln in t.splitlines() if ln.strip()]
    if _last and _last[-1].startswith("|") and _last[-1].endswith("|") and len(_last[-1]) > 1:
        return True
    if t[-1] in "，、：,:（(【[—-" or t[-1] in ",:(-":
        return False
    if re.search(r"(接下来|下面|下一步|继续|如下|然后)[:：]?$", t[-20:]):
        return False
    # 列表最后一条不带句号是常态（12-15 实测：「- 我这边：无后续动作，继续待命」）：
    # 不算写到半句，否则会去补「继续」，豆包就在窗口里自己接着往下说了。
    if re.match(r"^(?:[-*•]|\d+[.、)])\s+\S", _last[-1]) and len(_last[-1]) > 4:
        return True
    if (re.search(r"[，、；：]", t) and t[-1] not in "。！？.!?」”』）)】]…~"
            and not t.endswith("```")):
        return False        # 句中有逗号冒号、结尾却没有收尾符号：多半是写到半句停了
    return True


# ---- 模型对齐：复用本进程已有的 CDP 连接，不再单起 dbmodel 进程 ----------
def _picker(cdp):
    # 12-08：克隆目录（db2\v2）里没有 dbmodel.py，它只住在主目录 db\v2；
    # 直接 import 会 ModuleNotFoundError，表现是「Orca 里选了模型、豆包2 窗口纹丝不动」。
    try:
        import dbmodel
    except ModuleNotFoundError:
        import sys as _sys
        _sys.path.append(r"D:\Tools\db\v2")
        import dbmodel
    return dbmodel.Picker(hook=cdp.call)


def read_model(cdp):
    """读输入框上真正显示的「模型 | 推理强度」。返回 (model, effort)。"""
    try:
        cur = _picker(cdp).current() or ""
    except Exception as e:
        log("读模型失败：%r" % (e,))
        return None, None
    parts = [p.strip() for p in cur.split("|")]
    model = parts[0] if parts and parts[0] else None
    effort = parts[1] if len(parts) > 1 and parts[1] else None
    return model, effort


def sync_model(cdp, want_model=None, want_effort=None):
    """把豆包对齐到调用方要的模型 / 推理强度，返回真实值。

    必须在 new_task 之后调用：新建工作任务会把模型重置成默认值。早先是桥在
    spawn dbask 之前切模型，紧接着 dbask --new 又把它重置了，于是「Orca 里选了
    模型、豆包纹丝不动 / 过几秒又弹回旧模型」。
    """
    model, effort = read_model(cdp)
    switched = False
    if not model:
        return None, None, switched
    if want_model and model != want_model:
        log("切换模型：%r → %r" % (model, want_model))
        try:
            ok, info = _picker(cdp).set_model(want_model)
        except Exception as e:
            ok, info = False, repr(e)
        log("set_model ok=%s info=%r" % (ok, info))
        switched = True
        m2, e2 = read_model(cdp)
        model, effort = (m2 or model), (e2 or effort)
    if want_effort and effort and effort != want_effort:
        log("切换推理强度：%r → %r" % (effort, want_effort))
        try:
            ok, info = _picker(cdp).set_effort(want_effort)
        except Exception as e:
            ok, info = False, repr(e)
        log("set_effort ok=%s info=%r" % (ok, info))
        switched = True
        m2, e2 = read_model(cdp)
        model, effort = (m2 or model), (e2 or effort)
    return model, effort, switched


STOP_FLAG = os.path.join(DIR, "dbask.stop")      # 共用方式的停止标记
STOP_FLAG_TTL = 15.0   # 停止标记只在这段时间内有效，过期即视为上一轮遗留


def _stop_flag() -> str:
    """这一轮该看的停止标记：按会话分开，别的会话被按停不会误停这一轮。
    可用环境变量 DOUBAO_STOP_DIR 改存放目录（离线测试指到临时目录，不在源码目录留 .stop）。"""
    d = (os.environ.get("DOUBAO_STOP_DIR") or "").strip()
    if d:
        k = _safe_key(None)
        return os.path.join(d, ("dbask-%s.stop" % k) if k else "dbask.stop")
    return _side_file("dbask.stop")
DRAFTS_DIR = os.path.join(DIR, "drafts")


def save_draft(text: str) -> str:
    """把输入框里的草稿存一份再覆盖。

    以前遇到草稿直接 rc=4 放弃，结果一次遗留就把后面每一轮都锁死（12-06 就卡在
    一份「4. 已完成…」的表格上，Orca 连回两次「没返回内容」）。现在改成先落盘、
    再发；万一那是用户想留的字，去 drafts/ 里捞回来就行。
    """
    try:
        os.makedirs(DRAFTS_DIR, exist_ok=True)
        p = os.path.join(DRAFTS_DIR, time.strftime("draft-%Y%m%d-%H%M%S") + ".txt")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        # 只留最近 20 份，别把目录塞满
        olds = sorted(glob.glob(os.path.join(DRAFTS_DIR, "draft-*.txt")))
        for old in olds[:-20]:
            try:
                _drop_file(old)
            except OSError:
                pass
        return p
    except Exception as e:
        return "(备份失败：%r)" % (e,)


def chat_now(cdp: "Cdp | None" = None) -> str:
    """当前显示的豆包会话 id。"""
    own = cdp is None
    if own:
        cdp = Cdp()
    try:
        u = cdp.js("location.href") or ""
    finally:
        if own:
            try:
                cdp.ws.close()
            except Exception:
                pass
    m = re.search(r"/chat/(\d{6,})", u)
    return m.group(1) if m else ""


def goto_chat(cdp: "Cdp", cid: str, timeout: float = 15.0) -> bool:
    """把桌面版切到指定的那条会话，切好了才继续。

    2026-12-05 的血泪：豆包桌面只有一个窗口，显示的是「用户最后点开的那条」。
    桥如果直接往当前页面里发，用户在别的对话里打字时，Orca 的话就会被塞进
    那个对话（实测真的塞进了别人的会话，还互相串话）。所以每轮发消息、
    每次按停之前，都必须先钉回自己这条会话。
    """
    if not cid:
        return False
    if chat_now(cdp) == cid:
        return True
    try:
        cdp.call("Page.navigate", {"url": "chrome://doubao-chat/chat/%s" % cid})
    except Exception as e:
        log("切换会话导航失败：%r" % (e,))
        return False
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(0.4)
        if chat_now(cdp) != cid:
            continue
        for _ in range(12):
            try:
                if cdp.js("!!document.querySelector(%r)" % SEL_EDITOR):
                    log("已切回会话 %s" % cid)
                    return True
            except Exception:
                pass
            time.sleep(0.3)
        return True
    log("切回会话 %s 超时" % cid)
    return False


def click_stop(cdp: "Cdp | None" = None, chat_id: str | None = None, key=None) -> str:
    """点掉豆包里的「停止生成」。

    2026-12-05 两个坑：
      1. 只点「第一个可见的」停止按钮不够用 —— 页面里同时挂着多个会话的 DOM，
         正在生成的那个可能处在隐藏容器里（offsetParent 为 null），于是明明在写
         却返回 none。改成把文档里所有停止按钮都点一遍：只有正在跑的那一轮会响应。
      2. 不能走 with_lock —— 暂停要立刻见效，而排队锁正被「正在生成的那一轮」握着，
         等锁等于永远等不到。
    """
    own = cdp is None
    if own:
        # 只找这个会话已有的窗口，不为按停新开窗口；没有就返回，剩下的事交给停止标记
        cdp = Cdp(key=key, create=False)
    try:
        # 12-23 会话隔离：按停绝不能切页/导航。窗口连错了就不点（返回 wrong-chat），
        # 尤其不能因为 key 传错就 goto_chat 把别的会话窗口导航到这条聊天再按停。
        if key:
            try:
                with open(_win_file(key), encoding="utf-8") as _f:
                    _wtid = str((json.load(_f) or {}).get("targetId") or "")
                if _wtid and str(getattr(cdp, "tid", "") or "") != _wtid:
                    log("按停连到的标签页 %s 与本会话登记 %s 不符，放弃点停" % (
                        str(getattr(cdp, "tid", "") or "")[:8], _wtid[:8]))
                    emit({"type": "stopped", "result": "wrong-window"})
                    return "wrong-window"
            except FileNotFoundError:
                pass
            except Exception:
                pass
            cur_key = _safe_key(getattr(cdp, "key", "") or "")
            if cur_key != _safe_key(key):
                log("按停目标窗口 key 不符（%s != %s），放弃点停以免误伤别的会话" % (cur_key, _safe_key(key)))
                emit({"type": "stopped", "result": "wrong-window"})
                return "wrong-window"
        if chat_id and chat_now(cdp) != str(chat_id):
            log("窗口当前显示 %s，不是按停目标 %s，放弃按停（不切页、不点别人的窗口）"
                % (chat_now(cdp) or "?", chat_id))
            emit({"type": "stopped", "result": "wrong-chat"})
            return "wrong-chat"
        v = cdp.js(
            "(()=>{"
            # ① 认识的按钮（普通对话的输入框按钮 + 任务模式右下角的圆形 ■）
            "const known=[...document.querySelectorAll(%r)]"
            "  .concat([...document.querySelectorAll('[data-testid=\"chat_input_local_break_button\"]')]);"
            "for(const s of known){try{s.click()}catch(e){}}"
            "if(known.length)return 'clicked:'+known.length;"
            # ② 不认识就按语义找：aria-label / title / data-testid 里带「停止/暂停/终止」
            "const byAttr=[...document.querySelectorAll('[aria-label],[title],[data-testid]')]"
            "  .filter(e=>/停止|暂停|终止/.test((e.getAttribute('aria-label')||'')+(e.getAttribute('title')||'')+(e.getAttribute('data-testid')||'')))"
            "  .filter(e=>(e.innerText||'').trim().length<=8);"
            "if(byAttr.length){for(const e of byAttr){try{e.click()}catch(x){}}return 'clicked-attr:'+byAttr.length;}"
            # ③ 再按文案找：只有几个字的叶子节点里写着「停止生成 / 停止 / 暂停」
            "const byText=[...document.querySelectorAll('button,[role=\"button\"],span,div')]"
            "  .filter(e=>{const t=(e.innerText||'').trim();return t.length<=6&&/^(停止生成|停止|暂停|终止|取消生成)$/.test(t)});"
            "if(byText.length){for(const e of byText){try{e.click()}catch(x){}}return 'clicked-text:'+byText.length;}"
            "return 'none'})()" % SEL_STOP)
        if v == "none":
            # 2026-12-05 用户要求：删掉「刷新整个豆包」这个兜底。
            # 任务模式下没有停止控件时就停手，不刷新页面（刷新会打断用户正在看的界面，
            # 还会让桥自己的 CDP 连接失效）。
            log("页面上没有停止控件，按停改为放弃（不再刷新页面）")
    finally:
        if own and cdp is not None:
            try:
                cdp.ws.close()
            except Exception:
                pass
    log("停止生成：%s" % v)
    emit({"type": "stopped", "result": v})
    return v or "none"


def _take_stop_flag() -> bool:
    """桥收到 Orca 的 cancel 时只做一件事：写下这个文件（1 毫秒，写完就算桥被连锅端掉也无所谓）。
    正在生成的 dbask 自己轮询它、自己点停止 —— 这条路径不依赖桥还活着。

    必须比时间戳：上一轮留下的标记文件（那个进程已经退出了，没人消费它）
    不能让这一轮一启动就自杀 —— 2026-12-05 踩过，首轮设定刚发出去就被自己按停。
    """
    flag = _stop_flag()
    try:
        if time.time() - os.path.getmtime(flag) > STOP_FLAG_TTL:
            _drop_file(flag)
            return False
    except OSError:
        return False
    if not os.path.exists(flag):
        return False
    _drop_file(flag)
    return True


def _pid_alive(pid: int) -> bool:
    """进程还在不在。Windows 上绝不能用 os.kill(pid, 0)——那会直接 TerminateProcess。"""
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            if ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code)):
                return code.value == STILL_ACTIVE
            return True
        finally:
            ctypes.windll.kernel32.CloseHandle(h)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


# 桥进程被杀时 dbask 会变成孤儿：它还握着 dbask.lock，之后每一轮新提问都要白等
# 10 分钟才放弃（12-07 09:36 实测）。父进程一死就自己收手，锁随 finally 释放。
_DIE_WITH_PARENT = os.environ.get("DBASK_DIE_WITH_PARENT", "").strip().lower() not in (
    "", "0", "off", "false", "no")
_PARENT_PID = 0
try:
    _PARENT_PID = int(os.environ.get("DBASK_PARENT_PID") or 0)
except Exception:
    _PARENT_PID = 0


def _parent_gone() -> bool:
    """父进程（桥）是否已经不在了；只在桥拉起我们时才算。"""
    if not _DIE_WITH_PARENT or _PARENT_PID <= 0:
        return False
    try:
        return not _pid_alive(_PARENT_PID)
    except Exception:
        return False


LOCK = os.path.join(DIR, "dbask.lock")       # 共用方式的锁；分会话的见 _side_file()

def _win_mutex_name(key=None) -> str:
    k = _safe_key(WIN_KEY if key is None else key) or "default"
    return "win-mutex-" + k


def _win_in_use(key) -> bool:
    """这个会话窗口当前有没有一轮 dbask 在跑（用命名互斥体探测，不看残留 .lock 文件）。"""
    if _sreg is None:
        return os.path.exists(os.path.join(DIR, "dbask-%s.lock" % _safe_key(key)))
    m = _sreg.OsMutex(_win_mutex_name(key), timeout=0.2)
    if m.acquire():
        m.release()
        return False
    return True


def with_lock(fn):
    """同一扇窗口里两个调用方同时发会把面板刷乱：按窗口（会话）分别排队。

    2026-12-23 重做：优先用 Win32 命名互斥体（OsMutex），不再用 O_EXCL 锁文件——
    老方式在 D 盘「删除静默失败」下每轮都会把锁文件改名成 .lock.removed-*.bak 留在目录里，
    还可能撞上 Windows 复用 PID 误判死锁、白等 10 分钟报「死锁删不掉，本轮放弃」。
    命名互斥体由内核托管，进程崩溃/被强杀自动释放，零锁文件、零残留。
    """
    import functools

    @functools.wraps(fn)
    def wrapper(args):
        wkey = _safe_key(getattr(args, "win_key", None) or WIN_KEY)
        if _sreg is not None:
            m = _sreg.OsMutex(_win_mutex_name(wkey), timeout=2.0)
            t0 = time.time()
            last_log = 0.0
            while True:
                try:
                    if m.acquire():
                        break
                except Exception:
                    break            # 互斥体极端异常不把人卡死（与原有容错一致）
                waited = time.time() - t0
                try:
                    if _parent_gone():
                        log("父进程（桥）已退出，本轮不等锁，直接放弃")
                        return 3
                except Exception:
                    pass
                if waited > 600:
                    log("等同窗口排队锁超过 10 分钟，放弃（win_key=%s）" % wkey)
                    try:
                        emit({"type": "final", "ok": False,
                              "question": getattr(args, "question", "") or "",
                              "answer": "", "chars": 0, "continued": 0,
                              "error": "queue-lock-timeout"})
                    except Exception:
                        pass
                    return 3
                if waited >= 30 and waited - last_log >= 30:
                    last_log = waited
                    log("等同一窗口上一轮答完：已等 %.0fs（内核命名锁，无死锁文件）" % waited)
            try:
                return fn(args)
            finally:
                try:
                    m.release()
                except Exception:
                    pass

        # 兜底：_sreg 不可用时退回旧的文件锁逻辑（正常部署不会发生）
        lock = _side_file("dbask.lock")
        t0 = time.time()
        while True:
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                break
            except FileExistsError:
                if time.time() - t0 > 600:
                    return 3
                time.sleep(2)
        try:
            return fn(args)
        finally:
            _drop_file(lock)

    return wrapper


def _prompt_hash(q: str) -> str:
    """同一条问题的指纹：忽略空白差异，超时重试时原文哪怕多/少个换行也认得出是同一条。"""
    return hashlib.sha1(re.sub(r"\s+", "", q or "").encode("utf-8")).hexdigest()


def _read_sent_state(path: str) -> dict:
    try:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                d = json.load(fh)
            if isinstance(d, dict):
                return d
    except Exception:
        pass
    return {}


def _mark_sent_answered(ghash: str) -> None:
    """这条问题已经拿到答案了：标上已回，之后同样的原文再发就是新的一轮。"""
    try:
        p = _side_file("dbask-sent.json")
        d = _read_sent_state(p)
        if d.get("hash") == ghash:
            d["answered"] = True
            _write_json_atomic(p, d)
    except Exception:
        pass


def _wait_once_finish(cdp, args, q, expect_chat, before, before_count, tag="attach") -> int:
    """只等答案、不重发：等这条会话里「最后一个用户气泡之后」的回复，答完照常交回。

    给 --attach-only 和「同一条原文已发过、还没拿到答案」的保护共用（12-17）：
    超时重试只许接着等，绝不再点一次发送 —— 再点一次，豆包会把同一条派单收好几遍、回好几遍。
    返回 dbask 的退出码：0=拿到答案，3=这一轮没等到。
    """
    def on_progress(rnd, text):
        emit({"type": "progress", "round": rnd, "text": text})

    r = wait_answer(cdp, before, args.timeout, args.idle, before_count=before_count,
                    rnd=0, on_progress=on_progress, expect_chat=expect_chat)
    emit({"type": "round_end", "round": 0, "text": r["text"], "chars": r["chars"],
          "seconds": r["seconds"], "stopped": r["stopped"]})
    log("%s 第 1 轮：%d 字 / %.0fs / %s" % (
        tag, r["chars"], r["seconds"], "已停" if r["stopped"] else "等待超时"))
    final = r["text"] or ""
    _fvs, _imgs = [], []
    try:
        _fvs = cdp.answer_files()
        for _fv in _fvs:
            emit({"type": "file", "url": _fv.get("url") or "",
                  "name": _fv.get("name") or ""})
        _imgs = cdp.answer_images()
        for _im in _imgs:
            emit({"type": "image", "data": _im.get("data") or "",
                  "src": _im.get("src") or "", "w": _im.get("w") or 0,
                  "h": _im.get("h") or 0})
    except Exception as _ie:
        log("发图事件失败：%r" % (_ie,))
    if not (final or "").strip() and (_imgs or _fvs):
        final = "（%s）" % ("图片 %d 张" % len(_imgs) if _imgs else "附件 %d 个" % len(_fvs))
        log("文字为空但有 %d 个图片/附件，按有答案处理" % (len(_imgs) + len(_fvs)))
    if (final or "").strip():
        _mark_sent_answered(_prompt_hash(q))
    emit({"type": "final", "ok": bool((final or "").strip()), "question": q,
          "answer": final, "chars": len(final or ""), "continued": 0,
          "bubble": norm(cdp.last_bubble())[:120]})
    if args.json:
        print(json.dumps({
            "ok": bool((final or "").strip()),
            "question": q,
            "answer": final,
            "chars": len(final or ""),
            "continued": 0,
            "bubble": norm(cdp.last_bubble())[:120],
        }, ensure_ascii=False))
    elif not STREAM:
        print("\n===== 豆包回复（%d 字，补了 0 次） =====" % len(final or ""))
        print(final)
    return 0 if (final or "").strip() else 3


_EXTRA_LOCKS = []          # _ask_inner 里新发现/新建的 chat_id 锁，_ask 的 finally 统一释放


@with_lock
def _ask(args) -> int:
    """独占与并发外壳（2026-12-23 重做）：
      1. 发送前核对 `chat_id` 是否已归别的 Orca 会话独占——是则立刻拒绝（error=chat-owner-conflict），
         桥收到这个错误码会自动另开新对话重发，绝不去别人的聊天里打字；
      2. 同一条豆包聊天用 Win32 命名互斥体串行（进程崩溃内核自动释放，不再残留死锁文件）；
         不同聊天互不阻塞，可以真并发。本轮新建出的聊天在 _ask_inner 里补锁，见 _EXTRA_LOCKS；
      3. 不加「本地电脑整轮互斥锁」——两个会话各用各的聊天/窗口，本地或云电脑并发跑；
         只有显式设 DOUBAO_LOCAL_SERIAL=1 才启用本地电脑串行兜底。
    """
    want = str(getattr(args, "chat_id", None) or "").strip()
    win_key = str(getattr(args, "win_key", None) or "").strip()
    nsid = _sreg.norm_sid(win_key) if _sreg is not None else ""

    if _sreg is not None and win_key and want:
        try:
            owner = _sreg.chat_owner(want)
            if owner and owner != nsid:
                log("会话隔离拦截：聊天 %s 归会话 %s 独占，拒绝让给 %s 使用" % (want, owner, nsid))
                emit({"type": "final", "ok": False, "question": args.question, "answer": "",
                      "chars": 0, "continued": 0, "error": "chat-owner-conflict",
                      "owner": owner})
                return 5
        except Exception:
            pass

    locks = []
    if _sreg is not None:
        chat_part = re.sub(r"[^A-Za-z0-9_-]", "_", want) if want else ("win-" + (_safe_key(win_key) or "default"))
        qwait = min(float(getattr(args, "queue_wait", 900) or 900), 900.0)

        def _note_chat(dt):
            log("同一条豆包会话正被另一进程使用，已排队 %.0f 秒（锁对象 %s）" % (dt, chat_part))

        locks.append((_sreg.OsMutex("chat-" + chat_part, timeout=qwait, on_wait=_note_chat),
                      "chat-lock-timeout", "等同一豆包会话的排队锁超时，本轮未发送"))
        if ((os.environ.get("DOUBAO_LOCAL_SERIAL") or "").strip().lower() in ("1", "true", "yes", "on")
                and (os.environ.get("DOUBAO_EXEC_MODE") or "local").strip().lower() == "local"):
            locks.append((_sreg.OsMutex("local-computer-" + _LOCAL_HOME_TAG, timeout=1800,
                                        on_wait=lambda dt: log("本地电脑串行模式：排队 %.0f 秒" % dt)),
                          "local-computer-timeout", "等本地电脑空闲超时，本轮未发送"))

    got = []
    del _EXTRA_LOCKS[:]
    try:
        for m, code, msg in locks:
            try:
                ok = m.acquire()
            except Exception:
                ok = True          # 极端异常不把人卡死
            if not ok:
                emit({"type": "final", "ok": False, "question": args.question, "answer": "",
                      "chars": 0, "continued": 0, "error": code})
                return 3
            got.append(m)
        return _ask_inner(args)
    finally:
        for m in reversed(_EXTRA_LOCKS):
            try:
                m.release()
            except Exception:
                pass
        del _EXTRA_LOCKS[:]
        for m in reversed(got):
            try:
                m.release()
            except Exception:
                pass


def _ask_inner(args) -> int:
    cdp = Cdp()

    if args.stop:
        v = cdp.js(
            "(()=>{const s=document.querySelector(%r);"
            "if(s&&s.offsetParent!==null){s.click();return 'clicked'}return 'none'})()"
            % SEL_STOP)
        log("停止生成：%s" % v)
        emit({"type": "stopped", "result": v})
        return 0

    if args.status:
        a = cdp.last_answer()
        out = {"ok": True, "busy": cdp.busy(), "draft": cdp.draft()[:80],
               "answer_chars": len(a or ""), "answer_tail": norm(a)[-300:]}
        print(json.dumps(out, ensure_ascii=False, indent=2) if args.json
              else "busy=%s draft=%r answer=%d字\n尾部: %s"
              % (out["busy"] or "idle", out["draft"], out["answer_chars"], out["answer_tail"]))
        return 0

    q = args.question
    if not q:
        log("缺少问题文本")
        return 2

    # 先钉回自己那条会话：豆包桌面只有一个窗口，用户可能正开着别的对话
    want_chat = getattr(args, "chat_id", None)
    if want_chat and not goto_chat(cdp, want_chat):
        log("切不到目标会话 %s，本轮不发送（发出去就会落进用户正看的那条）" % want_chat)
        emit({"type": "final", "ok": False, "question": args.question, "answer": "",
              "chars": 0, "continued": 0, "error": "chat-switch-failed"})
        return 5

    # 清掉上一轮遗留的停止标记：那个进程已经退出，没人消费它，
    # 留着会让这一轮刚发出去就被自己按停（2026-12-05 踩过）。
    _drop_file(_stop_flag())

    # 12-17：--attach-only —— 只等这条会话里已经在跑的回答，不上屏也不发送。
    # 豆包长任务期间页面一直 0 字，dbask 到首字超时先退出；上层超时重试必须走这里接着等，
    # 不能再把同一条原文点一遍（点了就是「重复派单」：#413 被点了 3 遍、回了 2 遍「同前」）。
    if getattr(args, "attach_only", False):
        expect_chat = want_chat or chat_now(cdp) or ""
        for _t in restore_doubao_window(_own_hwnd(cdp), tid=cdp.tid if cdp.key else ""):
            log("窗口原先最小化，已还原：%s" % _t)
            time.sleep(1.5)
        before = cdp.last_answer()
        before_count = cdp.answer_count()
        log("attach：不重发，只等这条对话的答案（会话=%s，当前 %d 字，已有回复 %d 条）"
            % (expect_chat or "?", len(before or ""), before_count))
        return _wait_once_finish(cdp, args, q, expect_chat, before, before_count, tag="attach")

    # 有人在输入框里打草稿时不要直接覆盖：先备份，再确认这 0.6 秒没人接着敲
    draft = cdp.draft()
    # 草稿如果本来就是我们自己（或 Orca）写进去的系统消息、或者只是本轮要发的半截，
    # 就不算「别人的草稿」—— 否则一次发送失败会把输入框锁死，之后每一轮都被挡在这里。
    _ours = (draft.startswith("[Your SOUL.md") or draft.startswith("[Orca:")
             or draft in q or q.startswith(draft[:40]))
    if draft and q not in draft and not _ours and not args.force:
        time.sleep(0.6)
        draft2 = cdp.draft()
        if draft2 != draft:
            # 还在变 = 真人正在打字，这时候覆盖就是把人家的字吃掉，宁可这轮不发
            log("输入框里的草稿还在变（有人正在输入）：%r" % draft[:60])
            return 4
        path = save_draft(draft)
        log("输入框里有草稿，已备份到 %s（%d 字），继续发送" % (path, len(draft)))

    for _t in restore_doubao_window(_own_hwnd(cdp), tid=cdp.tid if cdp.key else ""):
        log("窗口原先最小化，已还原：%s" % _t)
        time.sleep(1.5)

    if cdp.busy() and not args.force_busy:
        log("豆包正在输出（%s），等它停下来再发" % cdp.busy())
        deadline = time.time() + max(10, args.busy_wait)
        while time.time() < deadline:
            if not cdp.busy():
                break
            time.sleep(3)
        else:
            log("等了 %d 秒还在输出，放弃（--force-busy 可强插）" % args.busy_wait)
            return 3

    if args.new:
        if cdp.new_task():
            log("已新建工作任务（任务模式，有文件能力）")
            # 会话 id 要等页面切过去才出现在 URL 里。但**别在这儿死等**：
            # 原来 20×0.4s 会把首轮硬拖慢最多 8 秒（实测 04:29 那轮 25 秒里
            # 9 秒耗在这），而发送后还有 8×0.4s 的补取兜底，完全来得及。
            # 这里只探 1.5 秒：拿到就钉住；拿不到就先发，发完再补。
            for _w in range(5):
                time.sleep(0.3)
                if chat_now(cdp):
                    break
            else:
                log("新建任务后还没拿到会话 id，先发送、发完再补取")
        else:
            log("新建工作任务失败，本轮不发送（否则会写进当前显示的对话）")
            emit({"type": "final", "ok": False, "question": q, "answer": "",
                  "chars": 0, "continued": 0, "error": "new-task-failed"})
            return 5

    cur_chat = chat_now(cdp)
    if want_chat and cur_chat != want_chat:
        # 12-20 会话隔离：钉住的会话在等窗口/对齐模型期间被别的进程或用户切走了。
        # 绝不能把当前显示的别的会话当成自己的用（分身和分身2 就是这样串的）。
        log("钉住的会话被切走（现在=%s，应为=%s），先切回钉住的会话" % (cur_chat or "?", want_chat))
        if goto_chat(cdp, want_chat):
            cur_chat = chat_now(cdp)
        if cur_chat != want_chat:
            log("切不回钉住的会话 %s（现在=%s），本轮不发送（绝不写进别的会话）" % (want_chat, cur_chat or "?"))
            emit({"type": "final", "ok": False, "question": q, "answer": "",
                  "chars": 0, "continued": 0, "error": "chat-switch-failed"})
            return 5
    if cur_chat:
        if _sreg is not None and WIN_KEY:
            try:
                _okc, _ownc = _sreg.claim_chat(WIN_KEY, str(cur_chat))
                if not _okc:
                    log("会话隔离拦截：聊天 %s 已被会话 %s 认领，本轮拒绝发送" % (cur_chat, _ownc))
                    emit({"type": "final", "ok": False, "question": q, "answer": "",
                          "chars": 0, "continued": 0, "error": "chat-owner-conflict", "owner": _ownc})
                    return 5
                if str(cur_chat) != str(want_chat or ""):
                    _mx = _sreg.OsMutex("chat-" + re.sub(r"[^A-Za-z0-9_-]", "_", str(cur_chat)),
                                        timeout=min(float(getattr(args, "queue_wait", 900) or 900), 900.0))
                    if not _mx.acquire():
                        log("等聊天 %s 的互斥锁超时，本轮未发送" % cur_chat)
                        emit({"type": "final", "ok": False, "question": q, "answer": "",
                              "chars": 0, "continued": 0, "error": "chat-lock-timeout"})
                        return 3
                    _EXTRA_LOCKS.append(_mx)
            except Exception as _e:
                log("claim_chat 登记异常（不阻断）：%r" % (_e,))
        emit({"type": "chat", "chat_id": cur_chat})
        log("本轮豆包会话：%s" % cur_chat)

    # 模型对齐必须放在 new_task 之后：新建工作任务会把模型重置成默认值，
    # 早先在桥里「先切模型、再 new_task」，切换就被这一步冲掉了。
    want_model = getattr(args, "want_model", None)
    want_effort = getattr(args, "want_effort", None)
    if want_model or want_effort:
        m, e, sw = sync_model(cdp, want_model, want_effort)
        emit({"type": "model", "model": m, "effort": e, "switched": sw})
        log("模型对齐：%r/%r%s" % (m, e, "（本轮切过）" if sw else ""))

    # 发送前最后一道闸：从切会话到现在，用户随时可能点开别的对话。
    # 豆包只有一个窗口，写谁就是谁 —— 这里不确认，消息就会落进用户正看的那条。
    expect_chat = want_chat or cur_chat or ""
    if expect_chat and chat_now(cdp) != expect_chat:
        log("窗口被切走（现在=%s，应为=%s），切回后再说" % (chat_now(cdp), expect_chat))
        if not goto_chat(cdp, expect_chat):
            log("切不回目标会话，本轮放弃发送，避免把消息塞进别的对话")
            emit({"type": "final", "ok": False, "question": q, "answer": "",
                  "chars": 0, "continued": 0, "error": "chat-switch-failed"})
            return 5

    # 12-17：重复发送保护。同一条原文已经发进这条会话、还没拿到答案（上一次等首字超时先
    # 退出了，比如 #413 真机回归跑了 80 分钟才出字），上层超时重试又拿同样的原文来发 ——
    # 这里认出来：不重发，只接着等答案（豆包窗口里那条回答还在跑）。
    _ghash = _prompt_hash(q)
    _g = _read_sent_state(_side_file("dbask-sent.json"))
    _gttl = float(os.environ.get("DOUBAO_DUP_GUARD_TTL", "21600"))
    if (_g.get("hash") == _ghash and not _g.get("answered")
            and (not _g.get("chat") or not expect_chat or _g.get("chat") == expect_chat)
            and time.time() - float(_g.get("ts") or 0) < _gttl):
        log("同一条问题 %.0f 秒前已发进会话 %s、还没收到答案：不重发，只接着等（防重复派单）"
            % (time.time() - float(_g.get("ts") or 0), _g.get("chat") or expect_chat or "?"))
        return _wait_once_finish(cdp, args, q, expect_chat,
                                 cdp.last_answer(), cdp.answer_count(), tag="dup-guard")
    before = cdp.last_answer()
    before_count = cdp.answer_count()
    st = cdp.send(q)
    for _retry in range(2):
        if st == "clicked":
            break
        # 12-07 10:03 实测：窗口被最小化或被别的窗口挡住时 send 返回非 clicked，
        # 桥直接报「没找到发送按钮」，整轮白丢。这里还原窗口后再试两次。
        log("发送键没点上（%s），还原窗口后重试" % st)
        for _t in restore_doubao_window(_own_hwnd(cdp), tid=cdp.tid if cdp.key else ""):
            log("窗口原先最小化，已还原：%s" % _t)
        time.sleep(2.0)
        # 重试前再看一眼：上一下 Enter 可能只是慢，其实已经发出去了（再发一遍就成了重复提问）。
        try:
            if not (cdp.draft() or "").strip():
                log("重试前发现草稿已经不在，说明上一下其实发出去了，不再重发")
                st = "clicked"
                break
        except Exception:
            pass
        st = cdp.send(q)
    log("已发送（%s）：%s" % (st, q[:60]))
    if st != "clicked":
        # 没点上发送键就收手：继续往下会在 wait_answer 里白等到超时（实测 240 秒）。
        # 常见于「目标会话根本不存在」或页面还是空白态。
        log("发送键没点上（%s），本轮放弃" % st)
        emit({"type": "final", "ok": False, "question": q, "answer": "",
              "chars": 0, "continued": 0, "error": "send-failed"})
        return 5
    if expect_chat and chat_now(cdp) != expect_chat:
        log("发送后会话已变（现在=%s，应为=%s），这一轮可能落进别的对话"
            % (chat_now(cdp), expect_chat))
    # 发送后再确认一次：这句话确实出现在当前会话的气泡里。
    # 不确认的话，「发出去了但落进别人对话」要等答案回来才发现，那时已经串了。
    # 长文本 / 多行的 markdown 在气泡里会被渲染（"## First run" 变成标题），
    # 前缀比对必然对不上 —— 那种消息不做气泡确认，交给会话 id 与答案判定兜底。
    _ackable = len(q) <= 200 and "\n" not in q and not q.lstrip().startswith("#")
    acked = not _ackable
    qk = re.sub(r"\s+", "", q)[:12]
    for _ack in (range(14) if _ackable else range(0)):
        time.sleep(0.3)
        try:
            bub = re.sub(r"\s+", "", cdp.last_bubble() or "")
            if qk and qk in bub:
                acked = True
                break
        except Exception:
            pass
    if not acked and _app_busy(cdp):
        # 2026-12-10 19:08 实测：豆包里另有一个任务正在生成时（比如它自己的定时任务），
        # 发出去的这句话不会立刻出现在气泡里，而是被豆包「排队」—— 显示在输入框上方
        # 那一条，等当前任务做完才真正发出。桥等了 4 秒就放弃，报的却是「没找到发送按钮」，
        # 而那句话稍后真的会发出去，回答却没人收。所以这里改成：确认是在排队就继续等。
        log("豆包正在处理另一个任务，这句话已排队，等它做完再发出（最多等 %d 秒）" % args.queue_wait)
        emit({"type": "queued"})
        _tq = time.time()
        _free_at = 0
        while time.time() - _tq < args.queue_wait:
            time.sleep(1.5)
            try:
                if qk and qk in re.sub(r"\s+", "", cdp.last_bubble() or ""):
                    acked = True
                    break
            except Exception:
                pass
            if not _app_busy(cdp):
                # 另一个任务做完了：再给 20 秒让排队的话发出来
                _free_at = _free_at or time.time()
                if time.time() - _free_at > 20:
                    break
            else:
                _free_at = 0
        log("排队等待结束：已发出=%s，用了 %.0f 秒" % (acked, time.time() - _tq))
    if not acked:
        # 没确认到气泡就往下走，会在空窗期把上一条回答当成本轮产出（实测串过）。
        log("发送后没在气泡里确认到这句话，本轮放弃")
        emit({"type": "final", "ok": False, "question": q, "answer": "",
              "chars": 0, "continued": 0,
              "error": "queued-unsent" if _app_busy(cdp) else "send-unconfirmed"})
        return 5
    emit({"type": "sent", "round": 0, "chars": len(q)})

    # 新建任务时 URL 里往往还没有会话 id，第一条发出去之后才有。
    # 这一步拿不到，桥就永远不知道钉哪条，后面每轮都会退化成「跟着当前窗口走」。
    _after_chat = ""
    for _cw in range(8):          # 最多等 3.2 秒：新任务的会话 id 是发出去之后才生成的
        _after_chat = chat_now(cdp) or ""
        if _after_chat:
            break
        time.sleep(0.4)
    if _after_chat and _after_chat != cur_chat:
        cur_chat = _after_chat
        emit({"type": "chat", "chat_id": _after_chat})
        log("会话 id 发送后才出现：%s" % _after_chat)
    if not expect_chat:
        expect_chat = _after_chat

    # 12-17：记下「这条原文已发进这条会话、还没拿到答案」，给重复发送保护用。
    try:
        _write_json_atomic(_side_file("dbask-sent.json"),
                           {"hash": _ghash, "ts": time.time(), "chat": expect_chat or "",
                            "answered": False})
    except Exception as _ge:
        log("写发送记录失败：%r" % (_ge,))

    def on_progress(rnd, text):
        emit({"type": "progress", "round": rnd, "text": text})

    rounds, answers = 0, []
    while True:
        r = wait_answer(cdp, before, args.timeout, args.idle, before_count=before_count,
                        rnd=rounds, on_progress=on_progress, expect_chat=expect_chat)
        answers.append(r["text"])
        if quota_blocked(r["text"]):
            # 这句话不是答案，是额度提示：当场作废，别交给 Orca 当回答（否则指挥方会以为它在干活）
            log("额度用尽：豆包只回了「%s」，这一轮作废" % (r["text"] or "")[:40])
            print("额度已用尽：豆包回「%s」，请购买积分或升级套餐后重试" % (r["text"] or "")[:40])
            return 6
        emit({"type": "round_end", "round": rounds, "text": r["text"], "chars": r["chars"],
              "seconds": r["seconds"], "stopped": r["stopped"]})
        log("第 %d 轮：%d 字 / %.0fs / %s" % (
            rounds + 1, r["chars"], r["seconds"],
            "已按要求停止" if r.get("cancelled") else ("已停" if r["stopped"] else "等待超时")))
        if r.get("cancelled") or not r["stopped"]:
            break
        if r["chars"] == 0 and cdp.answer_images():
            # 纯图片回复（画图/截图）：没有文字可续写，补「继续」只会换来一段
            # 「还要什么颜色」的寒暄，把真正的产出（图）挤掉。
            log("这一轮只有图片、没有文字，不再补「继续」")
            break
        if not args.continue_ or rounds >= args.max_continue:
            break
        cur = r["text"]
        if looks_done(cur):
            log("看起来说完了，不再补")
            break
        prev_len = len(cur or "")
        rounds += 1
        before = cur
        before_count = cdp.answer_count()
        if expect_chat and chat_now(cdp) != expect_chat and not goto_chat(cdp, expect_chat):
            log("补继续前窗口被切走且切不回（应为=%s），停止补写" % expect_chat)
            break
        cdp.send("继续" if rounds == 1 else "继续，接着上面往下写")
        log("补第 %d 次「继续」" % rounds)
        r2 = wait_answer(cdp, before, args.timeout, args.idle, before_count=before_count,
                         rnd=rounds, on_progress=on_progress, expect_chat=expect_chat)
        answers.append(r2["text"])
        emit({"type": "round_end", "round": rounds, "text": r2["text"], "chars": r2["chars"],
              "seconds": r2["seconds"], "stopped": r2["stopped"]})
        grew = len(r2["text"] or "") - prev_len
        log("  → %d 字（%+d）/ %.0fs / %s" % (
            r2["chars"], grew, r2["seconds"], "已停" if r2["stopped"] else "超时"))
        if grew < 120 and rounds >= 2:
            log("连补两轮几乎没长进，停手")
            break
        if not r2["stopped"]:
            break

    # 2026-12-25：新任务首轮的 URL 往往要等首字出来才从 /chat 变成 /chat/<id>。
    # 模型慢热时发送后 3.2 秒内取不到会话号，之前只在那时发一次 chat 事件就会漏报，
    # 导致上层桥没钉住 chat_id、下一轮误以为没绑定会话而另开新对话。收尾前补读一次。
    try:
        _real_chat = chat_now(cdp) or ""
    except Exception:
        _real_chat = ""
    if _real_chat and (_real_chat != str(cur_chat or "") or _real_chat != str(expect_chat or "")):
        cur_chat = _real_chat
        expect_chat = _real_chat
        if _sreg is not None and WIN_KEY:
            try:
                _sreg.claim_chat(WIN_KEY, str(_real_chat))
            except Exception:
                pass
        emit({"type": "chat", "chat_id": _real_chat})
        log("收尾补报豆包会话号：%s" % _real_chat)

    final = answers[-1] if answers else ""
    _fvs, _imgs = [], []
    try:
        _fvs = cdp.answer_files()
        for _fv in _fvs:
            emit({"type": "file", "url": _fv.get("url") or "",
                  "name": _fv.get("name") or ""})
        _imgs = cdp.answer_images()
        for _im in _imgs:
            emit({"type": "image", "data": _im.get("data") or "",
                  "src": _im.get("src") or "", "w": _im.get("w") or 0,
                  "h": _im.get("h") or 0})
    except Exception as _ie:
        log("发图事件失败：%r" % (_ie,))
    if not (final or "").strip() and (_imgs or _fvs):
        # 豆包可以只回一张图/一个附件、一个字都不写（实测画图就是这样）。
        # 文字为空不代表失败，补一句占位说明，别让上层报「没拿到答案」。
        final = "（%s）" % (
            "图片 %d 张" % len(_imgs) if _imgs else "附件 %d 个" % len(_fvs))
        log("文字为空但有 %d 个图片/附件，按有答案处理" % (len(_imgs) + len(_fvs)))
    emit({"type": "final", "ok": bool((final or "").strip()), "question": q,
          "answer": final, "chars": len(final or ""), "continued": rounds,
          "chat_id": expect_chat or "",
          "bubble": norm(cdp.last_bubble())[:120]})
    if args.json:
        print(json.dumps({
            "ok": bool(final.strip()),
            "question": q,
            "answer": final,
            "chars": len(final or ""),
            "continued": rounds,
            "chat_id": expect_chat or "",
            "bubble": norm(cdp.last_bubble())[:120],
        }, ensure_ascii=False))
    elif not STREAM:
        print("\n===== 豆包回复（%d 字，补了 %d 次） =====" % (len(final or ""), rounds))
        print(final)
    if (final or "").strip():
        _mark_sent_answered(_ghash)
    return 0 if (final or "").strip() else 3


def ask(args) -> int:
    """发问、等答案。外面这层只做一件事：这一轮结束时把脚本自己还原过的窗口放回最小化。"""
    try:
        return _ask(args)
    finally:
        put_back_windows()


def main() -> int:
    p = argparse.ArgumentParser(description="指挥豆包：发问、等答案、停了自动补继续")
    p.add_argument("question", nargs="?", default="")
    p.add_argument("--status", action="store_true", help="只看状态，不发消息")
    p.add_argument("--stop", action="store_true", help="让豆包停下正在进行的生成")
    p.add_argument("--json", action="store_true", help="机器可读输出")
    p.add_argument("--new", action="store_true", help="先开新工作任务（任务模式，能读写文件）")
    p.add_argument("--attach-only", dest="attach_only", action="store_true",
                   help="只等这条会话里已经在跑的回答，不发送（超时重试专用，防重复派单）")
    p.add_argument("--no-continue", dest="continue_", action="store_false", help="停下也不补继续")
    p.add_argument("--max-continue", type=int, default=3)
    p.add_argument("--timeout", type=int, default=240, help="每轮等待上限（秒）")
    p.add_argument("--busy-wait", type=int, default=180, help="豆包在输出时最多等它多久（秒）")
    p.add_argument("--queue-wait", type=int, default=900,
                   help="豆包在处理别的任务、这句话被排队时，最多等它多久（秒）")
    p.add_argument("--idle", type=int, default=8, help="连续多少秒无变化算停（秒）")
    p.add_argument("--force", action="store_true", help="覆盖输入框里的草稿")
    p.add_argument("--force-busy", action="store_true", help="豆包正在输出也强插")
    p.add_argument("--stream", action="store_true",
                   help="ndJSON 事件流（progress/round_end/final），供桥上做真流式")
    p.add_argument("--want-model", default=None, help="发问前把豆包切到这个模型")
    p.add_argument("--want-effort", default=None, help="发问前把推理强度切到这一档")
    p.add_argument("--chat-id", default=None, help="钉在哪条豆包会话里（发问/按停前先切回去）")
    p.add_argument("--win-key", default=None,
                   help="这一轮属于哪个 Orca 会话：每个会话各用各的豆包窗口、各排各的队（不传 = 共用一个窗口）")
    p.add_argument("--perm", default=None,
                   help="权限档位：fullAccess/default 等切「全部允许」；仅 ask_risky/ask/按需确认 切「按需确认」")
    args = p.parse_args()
    global STREAM, WIN_KEY, WANT_CHAT, PERM_MODE
    STREAM = bool(args.stream)
    PERM_MODE = (getattr(args, "perm", None) or os.environ.get("DOUBAO_PERM") or "fullAccess").strip()
    WIN_KEY = _safe_key(getattr(args, "win_key", None)) if OWN_WINDOW else ""
    if getattr(args, "win_key", None):
        WIN_KEY = _safe_key(args.win_key)
    WANT_CHAT = str(getattr(args, "chat_id", None) or "").strip()
    try:
        if args.stop:
            # 不走 ask()/with_lock：锁此刻正被「正在生成的那一轮」握着，排队=永远等不到
            click_stop(chat_id=getattr(args, "chat_id", None), key=WIN_KEY or None)
            return 0
        return ask(args)
    except SystemExit as e:
        log(str(e))
        return 2
    except Exception as e:
        log("出错：%r" % (e,))
        return 2


if __name__ == "__main__":
    sys.exit(main())

