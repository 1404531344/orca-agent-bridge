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

退出码：0 有答案；2 环境/连接问题；3 没等到答案；4 输入框有别人的草稿
"""
from __future__ import annotations

import argparse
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
            encoding="utf-8", errors="replace", timeout=25).stdout.strip()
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


def restore_doubao_window():
    """豆包窗口最小化时 Chromium 会停止渲染：send 按钮消失、DOM 不刷新，
    等待循环会把「页面没人动」误判成「一直在 thinking」。动手前先把窗口还原。

    返回被还原的窗口标题列表（空列表 = 本来就没最小化 / 不是 Windows）。
    """
    if os.name != "nt":
        return []
    try:
        import ctypes
        from ctypes import wintypes

        u32 = ctypes.windll.user32
        hits = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, _lparam):
            n = u32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                u32.GetWindowTextW(hwnd, buf, n + 1)
                if "豆包" in buf.value:
                    hits.append((hwnd, buf.value))
            return True

        u32.EnumWindows(_cb, 0)
        restored = []
        for hwnd, title in hits:
            if u32.IsIconic(hwnd):
                u32.ShowWindow(hwnd, 9)  # SW_RESTORE
                restored.append(title)
        return restored
    except Exception:
        return []
SEL_ANSWER = DOM["assistant"]
SEL_BUBBLE = '[data-testid="send_message"]'

TS_RE = re.compile(r"\n+\s*(今天|昨天|前天)?\s*\d{1,2}:\d{2}\s*$")


def now() -> str:
    return time.strftime("%H:%M:%S")


def log(msg: str) -> None:
    print("[%s] %s" % (now(), msg), flush=True)


def norm(s: str) -> str:
    s = (s or "").strip()
    s = TS_RE.sub("", s)
    return s.strip()


class Cdp:
    def __init__(self):
        self.i = 0
        self.ws = websocket.create_connection(
            self._pick()["webSocketDebuggerUrl"], max_size=None,
            suppress_origin=True, timeout=20)

    @staticmethod
    def _pick():
        def find():
            for t in requests.get(CDP + "/json/list", timeout=3).json():
                if t.get("type") == "page" and "doubao-chat" in (t.get("url") or ""):
                    return t
            return None

        last = ""
        try:
            t = find()
            if t:
                return t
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
                    return t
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
            "(()=>{const e=document.querySelector(%r);return e?(e.innerText||''):''})()"
            % SEL_EDITOR) or "").strip()

    def busy(self) -> str:
        """返回 '' / 'thinking' / 'writing'，用于判断豆包有没有在动。

        2026-12-05 修正两轮：`preamble-elapsed` 在回复结束后依然留在 DOM 里
        （innerText 变成「共用时 1 分 25 秒」，有时甚至被清成空串），旧实现只要
        元素存在就判 thinking，导致永远 busy、任何调用都超时。现在：
          - 有可见的停止按钮              → writing
          - 有可见 preamble 且文本非空且没「共用时」→ thinking
          - 其余                          → ''
        """
        v = self.js(
            "(()=>{const s=document.querySelector(%r);"
            "if(s&&s.offsetParent!==null)return 'writing';"
            "const p=document.querySelector(%r);"
            "if(p&&p.offsetParent!==null){const t=(p.innerText||'').trim();"
            "if(t&&!/共用时/.test(t))return 'thinking';}"
            "return ''})()"
            % (SEL_STOP, SEL_BUSY))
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
        return (self.js(
            "(()=>{const list=%s;if(!list.length)return '';"
            "return (list[list.length-1].innerText||'')})()"
            % (self._AFTER_LAST_BUBBLE % (SEL_BUBBLE, SEL_ANSWER))) or "")

    def answer_count(self) -> int:
        """「最后一个用户气泡之后」的回复条数（>=1 说明豆包已经开口）。"""
        v = self.js(
            "(()=>{return %s.length})()" % (self._AFTER_LAST_BUBBLE % (SEL_BUBBLE, SEL_ANSWER)))
        try:
            return int(v or 0)
        except Exception:
            return 0

    def last_bubble(self) -> str:
        return (self.js(
            "(()=>{const lists=[...document.querySelectorAll('[data-testid=\\\"message-list\\\"]')]"
            ".filter(l=>l.offsetParent!==null);"
            "const scope=lists.length?lists[lists.length-1]:document;"
            "const a=scope.querySelectorAll(%r);"
            "if(!a.length)return '';return (a[a.length-1].innerText||'')})()"
            % SEL_BUBBLE) or "")

    def finished_marker(self) -> bool:
        """豆包彻底答完时，preamble 的文字会变成「共用时 …」。

        这是比「文本 N 秒没变」更强的完成信号：文本没变可能只是它在憋长句，
        但「共用时」只在收尾时出现。用它可以把每轮白等的 20 多秒砍掉。
        """
        v = self.js(
            "(()=>{const p=document.querySelector(%r);"
            "if(!p||p.offsetParent===null)return '';"
            "return (p.innerText||'').trim()})()" % SEL_BUSY) or ""
        return "共用时" in v

    # ---- 动作 ----
    def clear_editor(self):
        self.js(
            "(()=>{const e=document.querySelector(%r);if(!e)return 0;e.focus();"
            "const s=window.getSelection(),r=document.createRange();"
            "r.selectNodeContents(e);s.removeAllRanges();s.addRange(r);"
            "document.execCommand('delete',false,null);return 1})()" % SEL_EDITOR)

    def send(self, text: str) -> str:
        self.clear_editor()
        self.call("Input.insertText", {"text": text})
        # 空输入框时发送按钮是隐藏的，插入文字后前端要一拍才渲染出来，
        # 所以这里轮询最多 4 秒，别只 sleep 一次就点（会拿到 no-button）。
        for _ in range(20):
            time.sleep(0.2)
            r = self.js(
                "(()=>{const b=document.querySelector(%r);"
                "if(b&&!b.disabled){b.click();return 'clicked'}return 'no-button'})()"
                % SEL_SEND)
            if r == "clicked":
                return "clicked"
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
        clicked = self.js(
            "(()=>{"
            "const a=[...document.querySelectorAll('div[class*=\"sidebar_nav_item\"],a,button')];"
            "const t=a.find(x=>/^新工作任务/.test((x.innerText||'').trim()))"
            "       ||a.find(x=>/^新对话/.test((x.innerText||'').trim()));"
            "if(!t)return 0;t.click();return 1})()")
        if not clicked:
            return False
        sel = SEL_ANSWER
        for _ in range(15):
            time.sleep(0.4)
            url = self.js("location.href") or ""
            n = self.js("document.querySelectorAll(" + repr(sel) + ").length") or 0
            if url != before_url or n == 0:
                return True
        return False


def wait_answer(cdp: Cdp, before: str, timeout: int, idle: int, watch_quiet: bool = True,
                before_count=None) -> dict:
    """等到「我们这个气泡之后出现了回复」且连续 idle 秒不再变。返回统计。

    判定用「最后一条用户气泡之后有没有回复」，而不是「文本和发问前不一样」：
    后者在两次答案相同（比如都答「测试」）时会永远为假，直接卡到超时。
    """
    t0 = time.time()
    last, last_change, samples, longest = None, time.time(), 0, 0
    while time.time() - t0 < timeout:
        cur = cdp.last_answer()
        if cur != last:
            last, last_change, samples = cur, time.time(), samples + 1
            longest = max(longest, len(cur or ""))
        quiet = time.time() - last_change
        busy = cdp.busy()
        if watch_quiet and (last or "").strip() and not busy:
            # 收尾信号（preamble 变「共用时」）+ 文本 2 秒没动 → 立刻收工，
            # 不必再白等整个 idle。
            if (quiet >= 2.0 and cdp.finished_marker()) or quiet >= idle:
                if cdp.answer_count() >= 1:
                    return {"text": last, "chars": len(last or ""),
                            "seconds": round(time.time() - t0, 1), "stopped": True}
        time.sleep(0.7)
    return {"text": last or "", "chars": len(last or ""),
            "seconds": round(time.time() - t0, 1), "stopped": False}


def looks_done(text: str) -> bool:
    """粗判「像不像说完了」：只用来决定要不要补继续，不追求准确。"""
    t = (text or "").rstrip()
    if not t:
        return False
    if t.count("```") % 2 == 1:          # 代码块没闭合
        return False
    if t[-1] in "，、：,:（(【[—-" or t[-1] in ",:(-":
        return False
    if re.search(r"(接下来|下面|下一步|继续|如下|然后)[:：]?$", t[-20:]):
        return False
    return True


LOCK = os.path.join(DIR, "dbask.lock")


def with_lock(fn):
    """豆包只有一个对话，两个调用方同时发会把面板刷乱：串行化。"""
    import functools

    @functools.wraps(fn)
    def wrapper(args):
        t0 = time.time()
        while True:
            try:
                fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                break
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(LOCK) > 1800:  # 陈旧锁
                        os.remove(LOCK)
                        continue
                except OSError:
                    pass
                if time.time() - t0 > 600:
                    log("等锁超过 10 分钟，放弃")
                    return 3
                time.sleep(2)
        try:
            return fn(args)
        finally:
            try:
                os.remove(LOCK)
            except OSError:
                pass

    return wrapper


@with_lock
def ask(args) -> int:
    cdp = Cdp()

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

    # 有人在输入框里打草稿时不要覆盖
    draft = cdp.draft()
    if draft and q not in draft and not args.force:
        log("输入框里有别人的草稿：%r —— 加 --force 才覆盖" % draft[:60])
        return 4

    for _t in restore_doubao_window():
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
            time.sleep(2.5)

    before = cdp.last_answer()
    before_count = cdp.answer_count()
    st = cdp.send(q)
    log("已发送（%s）：%s" % (st, q[:60]))

    rounds, answers = 0, []
    while True:
        r = wait_answer(cdp, before, args.timeout, args.idle, before_count=before_count)
        answers.append(r["text"])
        log("第 %d 轮：%d 字 / %.0fs / %s" % (
            rounds + 1, r["chars"], r["seconds"],
            "已停" if r["stopped"] else "等待超时"))
        if not r["stopped"]:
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
        cdp.send("继续" if rounds == 1 else "继续，接着上面往下写")
        log("补第 %d 次「继续」" % rounds)
        r2 = wait_answer(cdp, before, args.timeout, args.idle, before_count=before_count)
        answers.append(r2["text"])
        grew = len(r2["text"] or "") - prev_len
        log("  → %d 字（%+d）/ %.0fs / %s" % (
            r2["chars"], grew, r2["seconds"], "已停" if r2["stopped"] else "超时"))
        if grew < 120 and rounds >= 2:
            log("连补两轮几乎没长进，停手")
            break
        if not r2["stopped"]:
            break

    final = answers[-1] if answers else ""
    if args.json:
        print(json.dumps({
            "ok": bool(final.strip()),
            "question": q,
            "answer": final,
            "chars": len(final or ""),
            "continued": rounds,
            "bubble": norm(cdp.last_bubble())[:120],
        }, ensure_ascii=False))
    else:
        print("\n===== 豆包回复（%d 字，补了 %d 次） =====" % (len(final or ""), rounds))
        print(final)
    return 0 if (final or "").strip() else 3


def main() -> int:
    p = argparse.ArgumentParser(description="指挥豆包：发问、等答案、停了自动补继续")
    p.add_argument("question", nargs="?", default="")
    p.add_argument("--status", action="store_true", help="只看状态，不发消息")
    p.add_argument("--json", action="store_true", help="机器可读输出")
    p.add_argument("--new", action="store_true", help="先开新工作任务（任务模式，能读写文件）")
    p.add_argument("--no-continue", dest="continue_", action="store_false", help="停下也不补继续")
    p.add_argument("--max-continue", type=int, default=3)
    p.add_argument("--timeout", type=int, default=240, help="每轮等待上限（秒）")
    p.add_argument("--busy-wait", type=int, default=180, help="豆包在输出时最多等它多久（秒）")
    p.add_argument("--idle", type=int, default=8, help="连续多少秒无变化算停（秒）")
    p.add_argument("--force", action="store_true", help="覆盖输入框里的草稿")
    p.add_argument("--force-busy", action="store_true", help="豆包正在输出也强插")
    args = p.parse_args()
    try:
        return ask(args)
    except SystemExit as e:
        log(str(e))
        return 2
    except Exception as e:
        log("出错：%r" % (e,))
        return 2


if __name__ == "__main__":
    sys.exit(main())

