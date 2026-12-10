# -*- coding: utf-8 -*-
"""qwask.py — 通过 CDP 驱动「千问办公」桌面版问一句、取回答案。

用法：
    python qwask.py "你的问题"            # 在新任务里发问并等答案
    python qwask.py --status              # 只看状态，不发消息
    python qwask.py --stop                # 按停正在生成的那一轮
    python qwask.py --scan "问题"         # 发问并把对话区的结构打印出来（调试用）
"""
import argparse
import json
import os
import re
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import requests
import websocket

CDP = int(os.environ.get("QWENWORK_CDP_PORT", "9225"))
SEL_EDITOR = '[role="textbox"][contenteditable="true"]'
LABEL_SEND = "发送消息"
LABEL_NEW = "新建任务"
CHAT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'chat.json')


def target_chat():
    p = os.environ.get('QW_CHAT_FILE') or CHAT_FILE
    try:
        with open(p, encoding='utf-8') as f:
            return ((json.load(f) or {}).get('chat') or '').strip()
    except Exception:
        return ''


def restore_app_window():
    """千问办公最小化时，把它不激活地还原并放到最底层；返回被还原的窗口句柄列表。

    最小化的窗口里页面会报告「不可见」。以前遇到不可见就直接把窗口调到最前面，
    结果每次发消息千问办公都跳出来抢前台（豆包、WorkBuddy 没有这个问题：
    它们是先这样不激活地还原，页面恢复「可见」，就不用往前调了）。
    按**属主进程**判定，不按标题匹配，免得误动别的窗口。
    """
    if sys.platform != 'win32':
        return []
    try:
        import ctypes
        from ctypes import wintypes

        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        hits = []

        def _owner_exe(hwnd):
            pid = wintypes.DWORD(0)
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if not pid.value:
                return ''
            h = k32.OpenProcess(0x1000, False, pid.value)
            if not h:
                return ''
            try:
                size = wintypes.DWORD(1024)
                buf = ctypes.create_unicode_buffer(size.value)
                if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                    return os.path.basename(buf.value).lower()
                return ''
            finally:
                k32.CloseHandle(h)

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, _lparam):
            if not u32.IsWindowVisible(hwnd) or not u32.GetWindowTextLengthW(hwnd):
                return True
            if _owner_exe(hwnd).startswith('qwenwork'):
                hits.append(hwnd)
            return True

        u32.EnumWindows(_cb, 0)
        restored = []
        for hwnd in hits:
            if u32.IsIconic(hwnd):
                # SW_SHOWNOACTIVATE：从最小化还原，但不激活；再放到最底层（HWND_BOTTOM）。
                u32.ShowWindow(hwnd, 4)
                u32.SetWindowPos(hwnd, 1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
                restored.append(hwnd)
        return restored
    except Exception:
        return []


class Cdp:
    def __init__(self, port=CDP):
        self.port = port
        self.ws = None
        self.i = 0
        self._awake = False
        self._connect()

    def _connect(self):
        try:
            targets = requests.get("http://127.0.0.1:%d/json/list" % self.port, timeout=5).json()
        except Exception as e:
            raise RuntimeError(
                "连不上千问办公的调试端口 %d（%r）。千问办公需要用 "
                "--remote-debugging-port=%d 启动。" % (self.port, e, self.port))
        pages = [t for t in targets if t.get("type") == "page"]
        main = [t for t in pages if "windowId=main" in (t.get("url") or "")] or pages
        if not main:
            raise RuntimeError("千问办公调试端口 %d 上没有页面（应用还没起好？）" % self.port)
        self.ws = websocket.create_connection(main[0]["webSocketDebuggerUrl"], timeout=40,
                                              suppress_origin=True)
        self._awake = False

    def call(self, method, params=None):
        for attempt in (0, 1):
            self.i += 1
            try:
                self.ws.send(json.dumps({"id": self.i, "method": method,
                                         "params": params or {}}))
                while True:
                    m = json.loads(self.ws.recv())
                    if m.get("id") == self.i:
                        return m
            except Exception as e:
                soft = isinstance(e, (OSError, websocket.WebSocketException))
                if attempt or not soft:
                    raise
                try:
                    self.ws.close()
                except Exception:
                    pass
                time.sleep(0.4)
                self._connect()

    def js(self, expr):
        m = self.call("Runtime.evaluate", {"expression": expr, "returnByValue": True,
                                           "awaitPromise": True})
        if "exceptionDetails" in m:
            d = m["exceptionDetails"].get("exception", {}).get("description")
            raise RuntimeError("JS 出错: %s" % (d or m["exceptionDetails"].get("text")))
        return m.get("result", {}).get("result", {}).get("value")

    def awake(self):
        """让页面能收输入：打开焦点模拟。不把窗口调到前面。

        以前每次都调 Page.bringToFront，用户在 Orca 里问一句，千问办公的窗口就跳到最前面。
        后来改成「页面报告自己不可见时才调到前面」，但千问办公的页面在被别的窗口挡住时
        也会报告不可见（豆包、WorkBuddy 不会），所以还是会跳（12-10 实测复现）。

        现在和豆包、WorkBuddy 一样：窗口最小化了就先不激活地还原；其余情况一律不往前调。
        实测页面报告不可见时，填字、发送、取回答都不受影响。"""
        if self._awake:
            return
        try:
            for _h in restore_app_window():
                log("窗口原先最小化，已还原（不激活）：%s" % _h)
        except Exception:
            pass
        try:
            self.call("Emulation.setFocusEmulationEnabled", {"enabled": True})
        except Exception:
            pass
        self._awake = True

    def _editor_rect(self):
        return self.js("""(()=>{const e=[...document.querySelectorAll(%r)]
          .find(x=>x.offsetParent!==null);if(!e)return null;
          const b=e.getBoundingClientRect();return {x:b.x+b.width/2,y:b.y+Math.min(20,b.height/2)};})()""" % SEL_EDITOR)

    def _send_btn(self):
        return self.js("""(()=>{const b=[...document.querySelectorAll('button')]
          .filter(x=>x.offsetParent!==null&&x.getAttribute('aria-label')===%r);
          return b.length? (b[b.length-1].disabled?'disabled':'enabled') : 'no-btn'})()""" % LABEL_SEND)

    def editor_text(self):
        return (self.js("""(()=>{const e=[...document.querySelectorAll(%r)]
          .find(x=>x.offsetParent!==null);return e?(e.innerText||''):''})()""" % SEL_EDITOR) or "").strip()

    def current_chat(self):
        try:
            return self.js("new URLSearchParams(location.search).get('chat')") or ""
        except Exception:
            return ""

    def ensure_chat(self):
        """把窗口钉在 chat.json 指定的会话上。

        这个应用一个窗口同时只显示一个会话。以前不钉会话：桥把消息打进「当前显示
        的那一个」，于是 Orca 的消息落进了主对话，取的答案也是主对话的，还会互相
        打断（页面出现「已停止千问办公的输出」）。"""
        want = target_chat()
        if not want:
            return True
        if self.current_chat() == want:
            return True
        self.js("(function(){var u=new URL(location.href);u.searchParams.set('chat',%r);"
                "location.href=u.toString();return 1;})()" % want)
        for _ in range(40):
            time.sleep(0.5)
            try:
                if self.current_chat() == want and self._editor_rect():
                    time.sleep(1.0)
                    return True
            except Exception:
                pass
        return False

    def insert(self, text):
        self.awake()
        self.ensure_chat()
        r = self._editor_rect()
        if not r:
            return False
        for t in ("mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent",
                      {"type": t, "x": r["x"], "y": r["y"], "button": "left", "clickCount": 1})
        time.sleep(0.1)
        self.call("Input.insertText", {"text": text})
        for _ in range(10):
            time.sleep(0.2)
            if self._send_btn() == "enabled":
                return True
        return False


    def progress_text(self):
        """还在干活时才会变化的计时文本；已完成/已停止一律返回空。

        只读最后一轮状态行。两个坑都踩过：
        · 读整页 innerText → 历史消息里的「正在执行」也会被算进来；
        · 「任务已完成 1 分 37 秒」里的秒数每秒都在变 → 被当成有新进展，
          idle 永远不成立，于是「完成了」这一轮死活不收工。
        """
        try:
            st = (self.turn_status() or "").strip()
        except Exception:
            return ""
        if any(k in st for k in ("完成", "已停止", "失败", "错误")):
            return ""
        return st

    def new_task(self):
        return self.js("""(()=>{const b=[...document.querySelectorAll('button')]
          .find(x=>x.offsetParent!==null&&x.getAttribute('aria-label')===%r);
          if(!b)return 'no-btn';b.click();return 'clicked'})()""" % LABEL_NEW)

    def send(self, text):
        self.last_error = ""
        if self.dialog_open():
            self.last_error = "千问办公窗口上开着对话框，先把它关掉"
            return False
        draft = self.editor_text()
        if draft:
            _d = bool(text[:40] and text[:40] in draft)
            if len(draft) > 8 and not _d:
                # 12-08：草稿可能是用户正在写的那句。先等最多 20 秒（他可能正在按发送），
                # 别一撞就拒；等不到再给可操作提示，**不要替用户清掉草稿**。
                waited = 0
                while waited < 20:
                    time.sleep(1.0)
                    waited += 1
                    draft = self.editor_text()
                    if not draft or len(draft) <= 8 or (text[:40] and text[:40] in draft):
                        break
                if draft and len(draft) > 8 and not (text[:40] and text[:40] in draft):
                    self.last_error = ("输入框里有你写的草稿（%s）；请先在应用里发送或清空，再重试"
                                       % draft[:40])
                    return False
            self.clear_editor()
            time.sleep(0.2)
        if not self.insert(text):
            self.last_error = "文字没进输入框或发送按钮没变成可点"
            return False
        r = self.js("""(()=>{const b=[...document.querySelectorAll('button')]
          .filter(x=>x.offsetParent!==null&&x.getAttribute('aria-label')===%r);
          if(!b.length)return 'no-btn';const x=b[b.length-1];if(x.disabled)return 'disabled';x.click();return 'clicked'})()""" % LABEL_SEND)
        if r != "clicked":
            self.last_error = "发送按钮点不动（%s）" % r
            return False
        # 点了不等于发出去了：ProseMirror 下 click 有时只聚焦，草稿仍留在框里。
        time.sleep(0.6)
        if (self.editor_text() or "").strip():
            log("点了发送但草稿还在，改按 Enter")
            try:
                self.call("Input.dispatchKeyEvent", {"type": "rawKeyDown", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
                self.call("Input.dispatchKeyEvent", {"type": "char", "text": "\r", "key": "Enter", "code": "Enter"})
                self.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
                time.sleep(0.4)
            except Exception as e:
                log("Enter 提交失败：%r" % (e,))
            if (self.editor_text() or "").strip():
                self.last_error = "点了发送但草稿还在，没发出去"
                return False
        return True

    def buttons(self):
        """当前可见、带名称的按钮，用来观察生成过程中出现和消失的控件。"""
        return self.js("""(()=>[...document.querySelectorAll('button,[role=button]')]
          .filter(x=>x.offsetParent!==null)
          .map(x=>(x.getAttribute('aria-label')||x.getAttribute('title')||''))
          .filter(Boolean))()""") or []

    def dialog_open(self):
        """窗口上开着设置之类的对话框时不能往输入框里打字。"""
        return bool(self.js("""(()=>[...document.querySelectorAll('[role=dialog],[role=alertdialog]')]
          .some(x=>x.offsetParent!==null))()"""))

    def turn_count(self):
        return self.js("document.querySelectorAll('[class~=\"group/session-turn-reply\"]').length") or 0

    def answer_images(self):
        """千问办公回复里的图片：还没接，先按没有处理。"""
        return []

    def answer_files(self):
        return []

    def _locate(self, question):
        """按内容定位：找到文字与 question 对得上的最后一条用户消息，返回它后面最后一轮回答的信息。

        不用「数量比发送前多一轮」来判断——切换任务时上一个对话的页面不会立刻撤掉，
        数量会一会儿多一会儿少（12-06 实测因此白等到超时）。
        """
        q = (question or "")[:30].replace("\\", "\\\\").replace("'", "\\'").replace("\n", " ")
        return self.js("""(()=>{const q=%r;const els=[...document.querySelectorAll(
            '[class~="group/session-user"],[class~="group/session-turn-reply"]')];
          let u=-1;for(let i=0;i<els.length;i++){const c=els[i].classList;
            if(c.contains('group/session-user')&&(els[i].innerText||'').replace(/\\s+/g,' ').includes(q.replace(/\\s+/g,' ')))u=i;}
          if(u<0)return null;let t=null;for(let i=u+1;i<els.length;i++){if(els[i].classList.contains('group/session-turn-reply'))t=els[i];}
          if(!t)return {answer:'',done:false,found:true};
          const box=t.parentElement;const b=box?box.querySelector('button'):null;
          const n=t.cloneNode(true);n.querySelectorAll('style,script,button,svg').forEach(e=>e.remove());
          const stop=[...document.querySelectorAll('button')].some(x=>x.offsetParent!==null&&/停止/.test((x.getAttribute('aria-label')||'')+(x.innerText||'')));
          const st=b?(b.innerText||'').trim():'';
          // 12-10：短回答答完后没有状态行，只有「重新生成」这排按钮，也算答完
          const acts=[...box.querySelectorAll('button')].map(x=>x.getAttribute('aria-label')||'').join('|');
          return {answer:(n.innerText||'').trim(),done:!stop&&(/完成|已停止|已中断|出错|失败/.test(st)||acts.includes('重新生成')),status:st};})()""" % q)

    def last_answer(self):
        """最后一条回答的正文（不带按钮、状态行和样式文字）。"""
        r = self._locate_any()
        return (r or {}).get("answer", "")

    def _locate_any(self):
        # 千问回答里的表格是真 <table>，直接 innerText 会变成制表符分隔的散字，
        # 到了 Orca 就永远画不出表格（豆包桥早就做了这一步，这边一直漏着）。
        # 注意：必须是 raw 字符串（r"""），否则 Python 会把 JS 里的 \n 变成真换行，
        # JS 字符串字面量被截断 → 整段语法错误 → js() 返回空，答案和表格全丢（12-08 踩过）。
        return self.js(r"""(()=>{const a=[...document.querySelectorAll('[class~="group/session-turn-reply"]')];
          if(!a.length)return null;
          // 12-08：页面上「回复」节点有几百个，末尾几个常是空壳（透明占位），
          // 取最后一个会读到空字符串 → Orca 里就只剩半句话或没有表格。
          // 从后往前找第一个有实质内容的。
          let t=null;for(let i=a.length-1;i>=0;i--){if(((a[i].innerText||"").trim()).length>8){t=a[i];break;}}
          if(!t)t=a[a.length-1];
          const box=t.parentElement;const b=box?box.querySelector('button'):null;
          const n=t.cloneNode(true);n.querySelectorAll('style,script,button,svg').forEach(e=>e.remove());
          n.querySelectorAll('table').forEach(tb=>{
            const rows=[...tb.querySelectorAll('tr')].map(tr=>[...tr.querySelectorAll('th,td')]
              .map(td=>(td.innerText||'').replace(/\s+/g,' ').trim()));
            if(!rows.length)return;
            const w=Math.max(...rows.map(r=>r.length));
            const pad=r=>{const x=r.slice();while(x.length<w)x.push('');return x;};
            let md='| '+pad(rows[0]).join(' | ')+' |\n|'+Array(w).fill(' --- ').join('|')+'|\n';
            rows.slice(1).forEach(r=>{md+='| '+pad(r).join(' | ')+' |\n';});
            const pre=document.createElement('pre');pre.textContent='\n\n'+md+'\n';tb.replaceWith(pre);});
          return {answer:(n.innerText||'').replace(/\n{3,}/g,'\n\n').trim(),status:b?(b.innerText||'').trim():''}})()""")

    def turn_status(self):
        """最后一轮的状态行文字，例如「任务已完成 15 秒」。"""
        return self.js("""(()=>{const a=[...document.querySelectorAll('[class~="group/session-turn-reply"]')];
          if(!a.length)return '';
          const box=a[a.length-1].parentElement;const b=box?box.querySelector('button'):null;
          return b?(b.innerText||'').trim():''})()""") or ""

    def turn_actions(self):
        """最后一轮回答下面那排操作按钮的名字（复制、重新生成……）。答完以后才会出现。"""
        return self.js("""(()=>{const a=[...document.querySelectorAll('[class~="group/session-turn-reply"]')];
          if(!a.length)return [];const box=a[a.length-1].parentElement;
          return box?[...box.querySelectorAll('button')].map(b=>b.getAttribute('aria-label')||''):[];})()""") or []

    def turn_finished(self):
        """最后一轮下面有没有「重新生成」按钮：有就是答完了（生成中不会有这个按钮）。"""
        return any("重新生成" in x for x in self.turn_actions())

    def busy(self):
        """还在生成吗。

        优先级：状态行 > 「重新生成」按钮 > 停止按钮。
        12-08 实测：状态行已经写「任务已完成 1 分 41 秒」，界面上那个
        「停止生成」按钮仍留在 DOM 里（offsetParent 非空），老逻辑一看按钮
        就判 True，于是桥永远等到 stall 超时。
        12-10 实测：短回答（如「收到」）答完后下面根本没有状态行，只有「复制」「重新生成」
        这排按钮。只看状态行会一直当成「还在生成」，在 Orca 里就是转圈转到超时。
        """
        st = self.turn_status() or ""
        if any(k in st for k in ("完成", "已停止", "失败", "错误")):
            return False
        if self.turn_finished():
            return False
        if any("停止" in b for b in self.buttons()):
            return True
        n = self.turn_count()
        return bool(n) and not st

    def clear_editor(self):
        r = self._editor_rect()
        if not r:
            return
        for t in ("mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent",
                      {"type": t, "x": r["x"], "y": r["y"], "button": "left", "clickCount": 1})
        self.js("""(()=>{const e=[...document.querySelectorAll(%r)].find(x=>x.offsetParent!==null);
          if(!e)return;e.focus();})()""" % SEL_EDITOR)
        if not self.editor_text():
            return
        # 2026-12-08：先真键盘。execCommand('delete') 只改 DOM、不碰前端 model，
        # 删完会留下「看得见但打不进字」的死状态（WorkBuddy 已实测，只能刷新页面）。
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
        if not self.editor_text():
            return
        # 兜底：真键盘没清掉才碰 DOM
        self.js("""(()=>{const e=[...document.querySelectorAll(%r)].find(x=>x.offsetParent!==null);
          if(!e)return;e.focus();const s=getSelection(),r=document.createRange();
          r.selectNodeContents(e);s.removeAllRanges();s.addRange(r);document.execCommand('delete');})()""" % SEL_EDITOR)

    def stop(self):
        r = self.js("""(()=>{const b=[...document.querySelectorAll('button,[role=button]')]
          .filter(x=>x.offsetParent!==null)
          .find(x=>/停止/.test((x.getAttribute('aria-label')||'')+(x.getAttribute('title')||'')+(x.innerText||'')));
          if(!b)return 'none';b.click();return 'clicked:'+(b.getAttribute('aria-label')||'').slice(0,20)})()""")
        return r or "none"


# 结尾像没写完时，最多再等千问办公这么久（秒）；超过就按完成处理，不会一直等下去
CUT_WAIT = int(os.environ.get("QW_CUT_WAIT", "45"))


def looks_done(text):
    """粗看结尾像不像说完了（只看最后几个字符，不求准确）。"""
    t = (text or "").rstrip()
    if not t:
        return False
    if t.count("```") % 2 == 1:          # 代码块没闭合
        return False
    if t[-1] in "，、：,:（(【[—-" or t[-1] in ",:(-":
        return False
    if re.search(r"(接下来|下面|下一步|继续|如下|然后)[:：]?$", t[-20:]):
        return False
    if (re.search(r"[，、；：]", t) and t[-1] not in "。！？.!?」”』）)】]…~"
            and not t.endswith("```")):
        return False        # 句中有逗号冒号、结尾却没有收尾符号：多半是写到半句停了
    return True


def looks_cut(text):
    """结尾像不像「写到一半」。收尾信号出现后，像的话再等一会儿（有上限）。

    12-06 豆包桥实测过：任务模式下应用分几段写，每段结束都会短暂显示「已结束」，
    只读到 124 字（结尾是半个「W」）就收工，而它在窗口里接着写到了 1072 字。
    """
    if not looks_done(text):
        return True
    t = (text or "").rstrip()
    line = t.split("\n")[-1].strip()
    if line in ("```", "---", "***"):    # 代码块、分隔线正常收尾
        return False
    closed = line[-1] in "。！？.!?」”』）)】]…~"      # 结尾有收尾符号
    if len(t) <= 60:
        # 「好的」「正常」这种短回答不算。但 12-06 19:10 豆包桥又实测到：只读到 21 个字
        # （「…A 方案里，电脑承担」）就收工了——句中有逗号、结尾没有任何收尾符号，
        # 这是写到半句停下了，而它在窗口里接着写了七八百字。
        return bool(re.search(r"[，、；：]", t)) and not closed
    return (not closed) or len(line) <= 4


def wait_answer(cdp, question, timeout=300, stable=2.0):
    """等与 question 对应的那一轮答完：状态行写成「已完成」一类，且正文不再变化。"""
    t0 = time.time()
    last, changed = None, time.time()
    seen = False
    while time.time() - t0 < timeout:
        # NOOUT：界面一直 busy 却一个字都没有（实测 9 分钟 0 字），
        # 干等到 timeout 只会让 Orca 那边一直转。这里 60 秒就认失败。
        _alive = bool((cdp.progress_text() or "").strip())
        if _alive:
            pass          # 执行命令/有计时器在走：不算没输出
        elif (not seen and time.time() - t0 >= 30) or (seen and not (last or "").strip() and time.time() - t0 >= 60):
            return {"text": last or "", "seconds": round(time.time() - t0, 1),
                    "stopped": False, "found": seen, "reason": "no-output"}
        r = cdp._locate(question)
        if r:
            seen = True
            if r.get("answer") != last:
                last, changed = r.get("answer"), time.time()
            if r.get("done") and (last or "").strip() and time.time() - changed >= stable:
                # 结尾像没写完：先不收工，最多再等 CUT_WAIT 秒，看它会不会接着写
                if not (looks_cut(last) and time.time() - changed < CUT_WAIT):
                    return {"text": last, "seconds": round(time.time() - t0, 1), "stopped": True}
        time.sleep(0.6)
    return {"text": last or "", "seconds": round(time.time() - t0, 1), "stopped": False,
            "found": seen}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="?")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--stop", action="store_true")
    ap.add_argument("--new", action="store_true", help="先点「新建任务」再问")
    ap.add_argument("--scan", action="store_true")
    ap.add_argument("--timeout", type=int, default=300)
    a = ap.parse_args()

    cdp = Cdp()
    if a.stop:
        print(json.dumps({"ok": True, "result": cdp.stop()}, ensure_ascii=False))
        return 0
    if a.status or not a.question:
        print(json.dumps({"ok": True, "editor": bool(cdp._editor_rect()), "send": cdp._send_btn(),
                          "dialog": cdp.dialog_open(), "busy": cdp.busy(), "turns": cdp.turn_count(),
                          "last": cdp.last_answer()[:80], "status": cdp.turn_status()}, ensure_ascii=False))
        return 0
    if a.new:
        cdp.new_task()
        time.sleep(1.2)
    if not cdp.send(a.question):
        print(json.dumps({"ok": False, "err": cdp.last_error}, ensure_ascii=False))
        return 1
    seen = {}
    t0 = time.time()
    while time.time() - t0 < 90:
        for b in cdp.buttons():
            seen.setdefault(b, 0)
            seen[b] += 1
        if not cdp.busy() and time.time() - t0 > 8:
            break
        time.sleep(1.0)
    if a.scan:
        print("== 生成期间出现过的按钮（次数）==")
        print(json.dumps(seen, ensure_ascii=False))
        print("== 最后一轮状态 ==", cdp.turn_status())
        print("== 最后一轮回答 ==")
        print(cdp.last_answer()[:600])
        return 0
    res = wait_answer(cdp, a.question, timeout=a.timeout)
    print(json.dumps({"ok": bool((res["text"] or "").strip()), "text": res["text"][-1500:],
                      "seconds": res["seconds"], "stopped": res["stopped"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
