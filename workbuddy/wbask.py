# -*- coding: utf-8 -*-
"""wbask.py — 通过 CDP 驱动 WorkBuddy 桌面版问一句、取回答案。

和豆包那条路完全同构：不开 CLI、不用 API key，直接用它自己已登录的窗口。

用法：
    python wbask.py "你的问题"            # 在当前「新建任务」里发问并等答案
    python wbask.py "问题" --new          # 先点「新建任务」再问
    python wbask.py --dump                # 只打印最后一条助手消息的 HTML（调试）
"""
import argparse
import json
import os
import re
import sys
import time

try:
    # 子进程模式下 stdout 是管道，默认会跟 locale 走（中文机器 cp936），钉成 UTF-8
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import requests
import websocket

CDP = "http://127.0.0.1:9223"
SEL_EDITOR = '[contenteditable="true"]'
SEL_SEND = 'button[aria-label="发送"]'
SEL_MSG_LIST = ".cr-message-list__content"
SEL_ASSISTANT = ".cr-agent"          # 每一轮助手回复
SEL_ANSWER = ".cr-markdown"          # 回复正文（markdown 容器）
SEL_DONE = ".conversation-finished-footer"  # 只有答完才渲染


def restore_app_window():
    """WorkBuddy 最小化时 Chromium 停止渲染：Slate 收不到输入、发送按钮永远 disabled，
    上层只会看到「一直在生成」。按**属主进程**判定，别拿标题匹配 —— 浏览器里一个带
    「WorkBuddy」字样的标签页也会被误还原（12-06 踩过：还原了 Edge，豆包本体还躺着）。
    """
    if sys.platform != "win32":
        return []
    try:
        import ctypes
        import os
        from ctypes import wintypes

        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        hits = []

        def _owner_exe(hwnd):
            pid = wintypes.DWORD(0)
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if not pid.value:
                return ""
            h = k32.OpenProcess(0x1000, False, pid.value)
            if not h:
                return ""
            try:
                size = wintypes.DWORD(1024)
                buf = ctypes.create_unicode_buffer(size.value)
                if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                    return os.path.basename(buf.value).lower()
                return ""
            finally:
                k32.CloseHandle(h)

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, _lparam):
            if not u32.GetWindowTextLengthW(hwnd):
                return True
            exe = _owner_exe(hwnd)
            if exe.startswith("workbuddy") or "codebuddy" in exe:
                hits.append(hwnd)
            return True

        u32.EnumWindows(_cb, 0)
        restored = []
        for hwnd in hits:
            if u32.IsIconic(hwnd):
                # SW_SHOWNOACTIVATE：从最小化还原，但不激活；再放到最底层。
                # 以前用 SW_RESTORE（9），它会把 WorkBuddy 拉到最前面，抢走用户正在看的窗口。
                u32.ShowWindow(hwnd, 4)
                # HWND_BOTTOM；SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
                u32.SetWindowPos(hwnd, 1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
                restored.append(hwnd)
        return restored
    except Exception:
        return []


class Cdp:
    def __init__(self, port=9223):
        self.port = port
        self.ws = None
        self.i = 0
        self._awake = False
        self._connect()

    def _connect(self):
        url = None
        try:
            targets = requests.get("http://127.0.0.1:%d/json/list" % self.port, timeout=5).json()
        except Exception as e:
            raise RuntimeError(
                "连不上 WorkBuddy 的调试端口 %d（%r）。端口由环境变量 "
                "WORKBUDDY_REMOTE_DEBUGGING_PORT=9223 开启，改完环境变量后需要"
                "重启 WorkBuddy 才生效。" % (self.port, e))
        for t in targets:
            if t.get("type") == "page":
                url = t["webSocketDebuggerUrl"]
                break
        # 5.12.3 会同时挂两个 page target：带 wbSeedToken 的才是主对话窗口，
        # 另一个（通常 ?colorScheme=light）是设置/发现类窗口，连上去 DOM 全是空壳。
        seeded = [t for t in targets
                  if t.get("type") == "page" and "wbSeedToken" in (t.get("url") or "")]
        if seeded:
            url = seeded[0]["webSocketDebuggerUrl"]
        if not url:
            raise RuntimeError("WorkBuddy 调试端口 %d 上没有页面（应用还没起好？）" % self.port)
        self.ws = websocket.create_connection(url, timeout=40, suppress_origin=True)
        self._awake = False

    def call(self, method, params=None):
        """发一条 CDP 命令。

        渲染进程重载/应用重启会把 WS 直接掐掉（实测 05:08 WorkBuddy 自己重启，
        下一条命令就 WinError 10053），所以断一次就重连再发一次，不让上层看见
        「明明还在跑却连不上」。
        """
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

    # ---------------- 动作 ----------------
    def awake(self):
        """让页面能收输入：打开焦点模拟；页面报告自己不可见时才把窗口调到前面。

        以前每次都调 Page.bringToFront，结果用户在 Orca 里问一句，WorkBuddy 的窗口就跳到
        最前面。实测窗口在后台时页面仍是「可见」，不需要调到前面。"""
        if getattr(self, "_awake", False):
            return
        try:
            restore_app_window()
        except Exception:
            pass
        try:
            self.call("Emulation.setFocusEmulationEnabled", {"enabled": True})
        except Exception:
            pass
        try:
            visible = self.js("document.visibilityState") == "visible"
        except Exception:
            visible = False
        if not visible:
            try:
                self.call("Page.bringToFront", {})
            except Exception:
                pass
        self._awake = True

    def _editor_rect(self):
        """当前可见的编辑器（5.12.3 常有两个，取最后一个可见的）。"""
        return self.js("""(()=>{const vis=e=>e&&e.offsetParent!==null;
          const eds=[...document.querySelectorAll('[data-slate-editor]')].filter(vis);
          const ed=eds[eds.length-1]; if(!ed)return null;
          const b=ed.getBoundingClientRect();
          return {x:b.x+b.width/2, y:b.y+Math.min(24,b.height/2)};})()""")

    def _click_editor(self):
        r = self._editor_rect()
        if not r:
            return False
        for t in ("mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent",
                      {"type": t, "x": r["x"], "y": r["y"], "button": "left", "clickCount": 1})
        return True


    def progress_text(self):
        """页面上的「已处理 Ns / 生成中 / 思考中」计时文本。

        12-08：长任务经常会几十秒不出正文，但界面的计时器一直在走。
        用「计时文本有没有变化」判断它是否还活着，比固定秒数可靠。
        """
        try:
            t = self.js("document.body.innerText") or ""
        except Exception:
            return ""
        # 只认带数字的计时行：纯「生成中」会命中对话正文里的同名字，误判成在干活。
        m = re.findall(r"((?:已处理|已工作|共用时|用时|耗时)\s*[0-9][0-9.]*\s*(?:s|秒|m|分)?(?:\s*[0-9]+\s*(?:秒|s))?)", t)
        return "|".join(m[-3:]) if m else ""
    def quota_blocked(self):
        """页面是否弹了「用量已超出频率限制」。命中说明这一轮永远不会出答案。

        12-08 实测：WorkBuddy 额度用尽后，消息能发进去、界面无报错气泡，
        但助手永远不回；桥会一直等到 ASK_TIMEOUT（默认 1 小时），
        Orca 里还显示 state=working —— 看起来在干活，其实什么都没发生。
        """
        try:
            t = self.js("document.body.innerText") or ""
        except Exception:
            return False
        return ("超出频率限制" in t) or ("用量已超出" in t)

    def quota_text(self, text):
        """豆包/WorkBuddy 额度用尽时，会把「积分已用完，请购买积分或升级套餐」当成回答直接吐出来。

        12-08 踩过：这句被当成正常答案交给 Orca，指挥方以为它还在干活，继续排活，
        白跑几轮。只认「短句 + 额度词」——长回答里提一句积分不算（多半在讨论业务）。
        """
        import re as _re
        t = (text or "").strip()
        if not t or len(t) > 80:
            return False
        return bool(_re.search(r"(积分|额度|余额|次数)[^。\n]{0,10}(用完|不足|耗尽|已尽)|请购买积分|升级套餐|购买积分", t))

    def find_switch_button(self):
        """额度横幅上的「切换 Auto」按钮；找不到返回 None。"""
        try:
            return self.js("""(()=>{const vis=e=>e&&e.offsetParent!==null;
              const bs=[...document.querySelectorAll('button,[role=button],a')].filter(vis);
              const txt=b=>((b.innerText||b.textContent||'')+'').trim();
              const hit=bs.find(b=>/切换/.test(txt(b)) && /(Auto|自动|模型)/i.test(txt(b)))
                     || bs.find(b=>/^(切换|Switch)/i.test(txt(b)));
              if(!hit)return null; const r=hit.getBoundingClientRect();
              return {x:r.left+r.width/2,y:r.top+r.height/2,t:txt(hit)};})()""")
        except Exception:
            return None

    def click_switch_model(self):
        """点掉额度横幅上的切换按钮。返回 (ok, 说明)。"""
        r = self.find_switch_button()
        if not r:
            return (False, "没找到切换按钮")
        try:
            for t in ("mousePressed", "mouseReleased"):
                self.call("Input.dispatchMouseEvent",
                          {"type": t, "x": r["x"], "y": r["y"], "button": "left", "clickCount": 1})
            return (True, r.get("t") or "")
        except Exception as e:
            return (False, "点击异常 %r" % (e,))

    def wait_quota_cleared(self, seconds=20):
        """等横幅消失（说明模型真的换了）。"""
        end = time.time() + seconds
        while time.time() < end:
            if not self.quota_blocked():
                return True
            time.sleep(1.0)
        return False

    MAX_COST = float(os.environ.get("WB_MAX_COST", "0.5"))
    PREFER = [x.strip().lower() for x in (os.environ.get(
        "WB_CHEAP_PREF", "deepseek") or "").split(",") if x.strip()]

    def _model_chip(self):
        """底部模型选择器（当前模型名）的位置。真实 DOM：.cr-model-selector__trigger 包着 __trigger-label"""
        try:
            return self.js("""(()=>{const vis=e=>e&&e.offsetParent!==null;
              const lab=document.querySelector('.cr-model-selector__trigger-label');
              const el=document.querySelector('.cr-model-selector__trigger')||(lab&&lab.parentElement)||lab;
              if(!el||!vis(el))return null;
              const r=el.getBoundingClientRect();
              return {x:r.left+r.width/2,y:r.top+r.height/2,
                      t:((lab?lab.innerText:el.innerText)||'').replace(/\\s+/g,' ').trim()};})()""")
        except Exception:
            return None

    def _open_model_menu(self):
        r = self._model_chip()
        if not r:
            return (False, "找不到模型选择器")
        for t in ("mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent",
                      {"type": t, "x": r["x"], "y": r["y"], "button": "left", "clickCount": 1})
        time.sleep(0.7)
        return (True, r.get("t") or "")

    def _close_menu(self):
        for t in ("keyDown", "keyUp"):
            try:
                self.call("Input.dispatchKeyEvent",
                          {"type": t, "key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27})
            except Exception:
                pass
        time.sleep(0.3)

    def list_models(self):
        """菜单档位：文字、倍率、坐标、是否在视口内。

        真实条目形如「GLM-5.3-Flash 订阅优先 0.08x」「Hy4 flash 限时免费 0.00x」，
        倍率是官方标注的用量系数——按它选最省，比按名字猜可靠。
        """
        try:
            return self.js("""(()=>{const vh=window.innerHeight||0;const out=[];
              for(const el of document.querySelectorAll('.cr-model-selector__item')){
                const t=((el.innerText||el.textContent||'')+'').replace(/\\s+/g,' ').trim();
                if(!t)continue;
                const m=t.match(/(\\d+(?:\\.\\d+)?)\\s*x/i);
                const r=el.getBoundingClientRect();
                out.push({t:t,cost:(m?parseFloat(m[1]):null),
                          x:Math.round(r.left+r.width/2),y:Math.round(r.top+r.height/2),
                          vis:(r.top>0&&r.bottom<vh)});
              }return out;})()""") or []
        except Exception:
            return []

    def switch_to_cheap_model(self, dry=False):
        """按倍率挑一个便宜档；不点 Auto、不选 max/pro 这类贵档。

        规则：只考虑视口内、倍率 <= WB_MAX_COST（默认 0.5x）的档；
        其中优先名字含 WB_CHEAP_PREF（默认 deepseek）的，其次取倍率最小。
        """
        ok, cur = self._open_model_menu()
        if not ok:
            return (False, cur, [])
        opts = [o for o in self.list_models() if o.get('vis') and o.get('cost') is not None]
        pool = [o for o in opts if o['cost'] <= self.MAX_COST]
        names = ["%s(%.2fx)" % (o['t'][:16], o['cost']) for o in opts]
        if not pool:
            self._close_menu()
            return (False, "没有 <= %.2fx 的档（看到：%s）" % (self.MAX_COST, "、".join(names[:6])), names)
        floor = min(o['cost'] for o in pool)
        near = [o for o in pool if o['cost'] <= floor + 0.15]
        pick = None
        for key in self.PREFER:
            for o in near:
                if key in o['t'].lower():
                    pick = o
                    break
            if pick:
                break
        if not pick:
            pick = min(near, key=lambda o: o['cost'])
        if dry:
            self._close_menu()
            return (True, "会选：%s（%.2fx，最低 %.2fx）" % (pick['t'], pick['cost'], floor), names)
        for tp in ("mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent",
                      {"type": tp, "x": pick["x"], "y": pick["y"], "button": "left", "clickCount": 1})
        time.sleep(1.0)
        now = (self._model_chip() or {}).get("t", "")
        return (True, "%s -> %s（%.2fx）" % (cur, now or "?", pick['cost']), names)

    def new_task(self):
        try:
            before = self.js("document.querySelectorAll('.cr-markdown').length") or 0
        except Exception:
            before = 0
        r = self.js("""(()=>{const b=[...document.querySelectorAll('button')]
          .find(x=>/^新建任务/.test((x.innerText||'').trim()));
          if(!b)return 'no-tab'; b.click(); return 'clicked'})()""")
        if r != "clicked":
            return r
        # 点完要确认真的离开了原来那条对话：旧对话里的 .cr-markdown 还在就说明没切走，
        # 这时候发出去会串进别人的会话（真踩过：消息落进 18 小时前的旧聊天）。
        for _ in range(10):
            time.sleep(0.4)
            try:
                n = self.js("document.querySelectorAll('.cr-markdown').length") or 0
            except Exception:
                n = 0
            if n == 0:
                return "clicked"
        return "no-switch"

    def clear_editor(self):
        """清空输入框。

        **只能用真键盘**。`document.execCommand('delete')` 只改 DOM、不碰 Slate 的
        model：删完会留下「屏幕是空的、模型已经失效」的状态。12-07 实测——用
        execCommand 清过一次之后，`Input.insertText`、真鼠标点、Ctrl+A + Backspace
        **全部失效**，`[data-slate-leaf]` 恒为 0、发送按钮恒 disabled，
        只能 `Page.reload()` 才恢复。所以这里一步都不碰 DOM API。
        """
        self.awake()
        self._click_editor()
        time.sleep(0.15)
        if not self.editor_text():
            return
        for t in ("keyDown", "keyUp"):
            self.call("Input.dispatchKeyEvent",
                      {"type": t, "modifiers": 2, "key": "a", "code": "KeyA",
                       "windowsVirtualKeyCode": 65})
            time.sleep(0.06)
        for t in ("keyDown", "keyUp"):
            self.call("Input.dispatchKeyEvent",
                      {"type": t, "key": "Backspace", "code": "Backspace",
                       "windowsVirtualKeyCode": 8, "nativeVirtualKeyCode": 8})
            time.sleep(0.06)
        time.sleep(0.2)

    def _reload_page(self, wait=8.0):
        """刷新页面（不重启进程）。输入管线卡死时是唯一的解法。"""
        try:
            self.call("Page.reload", {"ignoreCache": False})
        except Exception:
            return False
        time.sleep(wait)
        return True

    def editor_text(self):
        """输入框里现在的文字（草稿）。

        5.12.3 的编辑器是 Slate.js，空状态时 innerText 里还有 placeholder 提示
        「今天帮你做些什么？@ 添加上下文，/调用技能与指令」——那是真 DOM 文本，
        会把草稿检查骗成「用户有草稿」。只认 data-slate-string 里的内容才准。
        """
        txt = (self.js("""(()=>{
          const vis=e=>e&&e.offsetParent!==null;
          const eds=[...document.querySelectorAll('[data-slate-editor]')].filter(vis);
          const e=eds[eds.length-1]||document.querySelector('[data-slate-editor]');
          if(!e)return '';
          const ss=e.querySelectorAll('[data-slate-string="true"]');
          if(ss.length) return [...ss].map(x=>x.textContent||'').join('');
          return (e.innerText||'').replace(/今天帮你做些什么？.*$/s,'');
        })()""") or "")
        # Slate 的空段落里常常留着 BOM / 零宽空格，strip() 去掉它们会误判成「还有草稿」，
        # 于是发完一条就永远报「输入框没清空」。
        return txt.replace("\ufeff", "").replace("\u200b", "").strip()

    def _filled(self):
        """编辑器里真的被 Slate 收下了吗。

        判据不能看 innerText/DOM 文本：execCommand 只改 DOM、Slate 的 model 没有
        对应节点，文字在屏幕上看得见、发送按钮却一直 disabled（12-06 就是这样
        连续误判成「已输入」）。只有 [data-slate-leaf] 有内容、且发送按钮变成可点，
        才算真的进去了。
        """
        return bool(self.js("""(()=>{const vis=e=>e&&e.offsetParent!==null;
          const eds=[...document.querySelectorAll('[data-slate-editor]')].filter(vis);
          const ed=eds[eds.length-1]||null;
          const b=[...document.querySelectorAll('button')].find(x=>(x.getAttribute('aria-label')||'')==='发送');
          return !!(ed && ed.querySelectorAll('[data-slate-leaf]').length>0 && b && !b.disabled);})()"""))

    def _insert_ok(self, text):
        """文字真的按原样进了编辑器吗。

        只看两件事：字数对得上（允许 0.9–1.2 倍，防写重复/写丢）、
        Slate 有叶子节点。**不看发送按钮**——按钮在重绘瞬间会短暂 disabled，
        拿它当判据会把「其实已经写好了」误判成失败，进而触发回退重写。
        """
        got = self.editor_text()
        n = len(text)
        if not n:
            return not got
        if len(got) < int(n * 0.9) - 2 or len(got) > int(n * 1.2) + 8:
            return False
        return bool(self.js("""(()=>{const vis=e=>e&&e.offsetParent!==null;
          const eds=[...document.querySelectorAll('[data-slate-editor]')].filter(vis);
          const ed=eds[eds.length-1]||null;
          return ed?ed.querySelectorAll('[data-slate-leaf]').length:0;})()"""))

    def _insert(self, text):
        """把 text 写进 Slate 编辑器。

        **不要用 execCommand 打头**：它只改 DOM，Slate 的 model 收不到，文字看着
        进去了、发送按钮却一直 disabled（12-06 就是栽在这）。正确顺序是
        真鼠标点一下 → CDP Input.insertText（走浏览器输入管线，Slate 通过
        beforeinput 能收到）→ 校验字数与叶子节点；都不行才退回 execCommand。
        """
        self.awake()
        self._click_editor()
        time.sleep(0.1)
        try:
            self.call("Input.insertText", {"text": text})
        except Exception:
            pass
        time.sleep(0.35)
        # 12-07 实测：insertText 其实已经写进去了，但 _filled() 偶发返回 False，
        # 旧代码接着走 execCommand 回退，把正文**又写了一遍**（127 字变 254 字）。
        # 写重后正文变长，一超限应用就静默吞掉、输入框不清空，表现成
        # 「点了发送但没反应」，残稿还会被当成真人草稿把后面每轮都卡死。
        # 所以：先看长度对不对，重复了就当没进去、清掉重写一次。
        if self._insert_ok(text):
            return True
        self.clear_editor()
        # 回退：DOM 层插入（某些页面 insertText 不生效）
        self.js("""(()=>{const vis=e=>e&&e.offsetParent!==null;
          const eds=[...document.querySelectorAll('[data-slate-editor]')].filter(vis);
          const e=eds[eds.length-1]; if(!e)return 0; e.focus();
          const r=document.createRange(); r.selectNodeContents(e); r.collapse(false);
          const s=window.getSelection(); s.removeAllRanges(); s.addRange(r);
          try{document.execCommand('insertText',false,%r);}catch(err){} return 1})()""" % text)
        time.sleep(0.3)
        if self._insert_ok(text):
            return True
        # 最后手段：输入管线整条卡死时（12-07 实测：execCommand 污染后叶子恒为 0，
        # insertText / 真鼠标 / 真键盘全失效），刷新页面重来一次——刷新后编辑器是空的。
        if self._reload_page():
            self.awake()
            self._click_editor()
            time.sleep(0.3)
            try:
                self.call("Input.insertText", {"text": text})
            except Exception:
                pass
            time.sleep(0.6)
            if self._insert_ok(text):
                return True
        self.last_error = "输入写重或没进去（期望 %d 字，实际 %d 字）" % (len(text), len(self.editor_text()))
        return False

    def _click_send(self, tries=25):
        for _ in range(tries):
            time.sleep(0.2)
            r = self.js("""(()=>{
              const b=[...document.querySelectorAll('button')].filter(x=>x.offsetParent!==null);
              const hit=b.find(x=>x.getAttribute('aria-label')==='发送')
                     || b.find(x=>/wb-button--icon/.test(String(x.className||'')) && /发送/.test((x.getAttribute('aria-label')||'')+(x.getAttribute('title')||'')));
              if(!hit)return 'no-btn'; if(hit.disabled)return 'disabled';
              hit.click(); return 'clicked'})()""")
            if r == "clicked":
                return "clicked"
        return r or "no-btn"

    OURS_MARKS = ("[Orca:", "[Your SOUL.md", "以下是你在这个对话里的常驻设定",
                  "You are wk, a bot that runs in Orca")

    # 上一个桥进程自己打进去、没发出去的文字（跨进程记忆，用来认领残留草稿）。
    # 只存我们自己打的最后一段，成功发出去后清空；不存任何用户输入。
    _TYPED_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "last_typed.txt")

    @staticmethod
    def _norm_ws(s):
        return "".join((s or "").split())

    def _remember_typed(self, text):
        try:
            with open(self._TYPED_PATH, "w", encoding="utf-8") as f:
                f.write(text or "")
        except Exception:
            pass

    def _forget_typed(self):
        try:
            with open(self._TYPED_PATH, "w", encoding="utf-8"):
                pass
        except Exception:
            pass

    def _draft_is_previous_attempt(self, draft):
        """输入框里的是不是我们自己上一次没发出去的残留。

        12-07 踩过：一次「点了发送但没清空」后，残留文本被当成真人草稿，
        后面每一轮都拒发，永久卡死。所以只要草稿开头和上次自己打的文字
        （忽略空白）一致，就认作我们的、允许覆盖。
        """
        try:
            with open(self._TYPED_PATH, "r", encoding="utf-8") as f:
                last = f.read()
        except Exception:
            return False
        a, b = self._norm_ws(draft), self._norm_ws(last)
        if not a or not b:
            return False
        n = min(len(a), len(b), 80)
        return a[:n] == b[:n]

    def _draft_is_ours(self, draft):
        d = (draft or "").strip()
        if not d:
            return True
        head = d[:300]
        return any(m in head for m in self.OURS_MARKS)

    def send(self, text):
        """把 text 发出去。

        三道防线（和豆包那边对齐）：
        1) 输入框里是真人写的草稿、又不是这次要发的 → 不删、不发，返回 False；
           但**我们自己上一轮没发出去的残留**（[Orca: / [Your SOUL.md / 常驻设定）
           必须允许覆盖，否则一次失败会永久卡住后面每一轮（12-05 豆包那边踩过）；
        2) 点完发送按钮要看到输入框真的被清空，才算发出去了；
        3) 失败原因放在 self.last_error 里，别让上层只会说「按钮点不动」。
        """
        self.last_error = ""
        if len(text) > 4000:
            # 只是防手滑（例如把整份文件当正文）。真正的截断由 _insert_ok 的字数核对
            # 兜住：应用会静默吞掉超长正文，那时会当场报「期望 N 字、实际 0 字」。
            # len(text) 含 Orca 的投递信封（From / Subject / 说明），正文 200 字实际
            # 能量到 1,400 字上下 —— 阈值压到 1,000 会把正常消息全部拦死（12-08 踩过）。
            self.last_error = "正文 %d 字，超过安全上限 4000，请改发短消息 + 文件" % len(text)
            return False
        draft = self.editor_text()
        if (draft and not self._draft_is_ours(draft)
                and not self._draft_is_previous_attempt(draft)
                and text not in draft and draft[:40] not in text and len(draft) > 8):
            # 12-08：草稿可能是用户正在写的那句。先等最多 20 秒（他可能正在按发送），
            # 别一撞就拒；等不到再给可操作提示，**不要替用户清掉草稿**。
            waited = 0
            while waited < 20:
                time.sleep(1.0)
                waited += 1
                draft = self.editor_text()
                if not draft or len(draft) <= 8 or text[:40] in draft or (draft and draft[:40] in text):
                    break
            if draft and len(draft) > 8 and text[:40] not in draft and draft[:40] not in text:
                self.last_error = ("输入框里有你写的草稿（%s）；请先在应用里发送或清空，再重试"
                                   % draft[:40])
                return False
        self.clear_editor()
        self._remember_typed(text)
        if not self._insert(text):
            self.last_error = self.last_error or "文字没进输入框（Slate 没收到输入）"
            return False
        r = self._click_send()
        if r != "clicked":
            # 再给一次机会：重新聚焦、重插，再点
            self.clear_editor()
            self._insert(text)
            r = self._click_send(tries=15)
        if r != "clicked":
            self.last_error = "发送按钮点不动（%s）" % r
            return False
        for _ in range(12):
            time.sleep(0.3)
            if not self.editor_text():
                self._forget_typed()
                return True
        self.last_error = "点了发送但输入框没清空，八成没进对话"
        return False

    # ---------------- 观察 ----------------
    def assistant_count(self):
        return self.js("document.querySelectorAll(%r).length" % SEL_ASSISTANT) or 0

    def last_answer(self):
        """最后一条助手回复的正文。

        生成中 `cr-agent` 里只有「WorkBuddy / 已处理 Ns / 思考中」这些外壳文字，
        正文要等 `.cr-markdown` 出现；没出现就返回空串，别把外壳当答案。
        """
        # WorkBuddy 的正文里，表格同样是真 <table>；直接 innerText 会变成制表符
        # 分隔的散字。先克隆再把 table 换成 markdown 竖线表（与 dbask 同一个做法）。
        return self.js("""(()=>{
          const a=[...document.querySelectorAll(%r)];
          if(!a.length)return '';
          const last=a[a.length-1];
          const md=[...last.querySelectorAll(%r)];
          if(!md.length)return '';
          const src=md[md.length-1];
          if(!src.querySelector('table'))return (src.innerText||'').trim();
          const n=src.cloneNode(true);
          n.querySelectorAll('table').forEach(tb=>{
            const rows=[...tb.querySelectorAll('tr')].map(tr=>[...tr.querySelectorAll('th,td')]
              .map(td=>(td.innerText||'').replace(/\\s+/g,' ').trim()));
            if(!rows.length)return;
            const w=Math.max(...rows.map(r=>r.length));
            const pad=r=>{const x=r.slice();while(x.length<w)x.push('');return x;};
            let out='| '+pad(rows[0]).join(' | ')+' |\\n|'+Array(w).fill(' --- ').join('|')+'|\\n';
            rows.slice(1).forEach(r=>{out+='| '+pad(r).join(' | ')+' |\\n';});
            const pre=document.createElement('pre');pre.textContent='\\n\\n'+out+'\\n';tb.replaceWith(pre);});
          return (n.innerText||'').replace(/\\n{3,}/g,'\\n\\n').trim()})()""" % (SEL_ASSISTANT, SEL_ANSWER)) or ""

    _IMGS_JS = ("""(()=>{const a=[...document.querySelectorAll(%r)];
      if(!a.length)return [];
      const last=a[a.length-1];const out=[];
      last.querySelectorAll('img').forEach(im=>{
        const w=im.naturalWidth||0,h=im.naturalHeight||0;
        if(w<64||h<64)return;
        const u=im.currentSrc||im.src||'';if(!u)return;
        let d='';
        if(u.indexOf('data:')===0){d=u;}
        else{try{const cv=document.createElement('canvas');cv.width=w;cv.height=h;
          cv.getContext('2d').drawImage(im,0,0);d=cv.toDataURL('image/png');}catch(e){d='';}}
        out.push({src:u.slice(0,500),data:d,w:w,h:h});});
      return out})()""")

    # 附件/下载项：WorkBuddy 有时把产物做成链接卡片而不是 <img>
    _FILES_JS = ("""(()=>{const a=[...document.querySelectorAll(%r)];
      if(!a.length)return [];
      const last=a[a.length-1];const out=[];
      last.querySelectorAll('a[href]').forEach(x=>{
        const u=x.href||'';
        if(!u||u.indexOf('data:')===0)return;
        const name=(x.getAttribute('download')||x.innerText||'').trim().slice(0,120);
        const hit=/saman_temp_file|\\.(png|jpe?g|webp|gif|pdf|docx?|xlsx?|pptx?|zip|csv|md|txt|mp4)(\\?|#|$)/i.test(u);
        if(!hit && !x.hasAttribute('download'))return;
        out.push({url:u.slice(0,600),name:name});});
      return out})()""")

    def answer_images(self):
        """最后一条回复里的图片：[{src,data,w,h}]（>=64px，data: 直取，其余 canvas 转）。"""
        try:
            out, seen = [], set()
            for im in (self.js(self._IMGS_JS % SEL_ASSISTANT) or []):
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

    def answer_files(self):
        """最后一条回复里的文件/附件链接：[{url,name}]。"""
        try:
            return self.js(self._FILES_JS % SEL_ASSISTANT) or []
        except Exception as e:
            log("取附件失败：%r" % (e,))
            return []

    def busy(self):
        """还没答完：最后一轮里没有收尾 footer。"""
        return self.js("""(()=>{const a=[...document.querySelectorAll(%r)];
          if(!a.length)return false;
          const last=a[a.length-1];
          return !last.querySelector(%r)})()""" % (SEL_ASSISTANT, SEL_DONE))

    def stop(self):
        """按停正在生成的那一轮（Orca 暂停时用）。没有在生成就返回 'none'。"""
        return self.js("""(() => {
          const cands = [...document.querySelectorAll('button,[role="button"]')]
            .filter(b => b.offsetParent !== null);
          const label = b => [
            b.getAttribute('aria-label') || '',
            b.getAttribute('title') || '',
            b.getAttribute('data-testid') || '',
            (b.innerText || '').trim(),
          ].join(' ').trim();
          let hit = cands.find(b => /(^|\\s)(停止|暂停)(生成|回答|回复|响应)?(\\s|$)/.test(label(b)))
                 || document.querySelector('[data-testid*="stop" i]');
          if (!hit) return 'none';
          hit.click();
          return 'clicked:' + label(hit).slice(0, 20);
        })()""")


# 结尾像没写完时，最多再等 WorkBuddy 这么久（秒）；超过就按完成处理，不会一直等下去
CUT_WAIT = int(os.environ.get("WB_CUT_WAIT", "45"))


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


def wait_answer(cdp, timeout=300, idle=6.0):
    t0 = time.time()
    last, last_change = None, time.time()
    while time.time() - t0 < timeout:
        cur = cdp.last_answer()
        if cur != last:
            last, last_change = cur, time.time()
        quiet = time.time() - last_change
        if (last or "").strip() and quiet >= 2.0 and not cdp.busy():
            if not (looks_cut(last) and quiet < CUT_WAIT):
                return {"text": last, "seconds": round(time.time() - t0, 1), "stopped": True}
        time.sleep(0.7)
    return {"text": last or "", "seconds": round(time.time() - t0, 1), "stopped": False}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="?")
    ap.add_argument("--new", action="store_true")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--dump", action="store_true")
    ap.add_argument("--stop", action="store_true", help="按停正在生成的那一轮")
    a = ap.parse_args()

    cdp = Cdp()

    if a.stop:
        print(json.dumps({"ok": True, "result": cdp.stop()}, ensure_ascii=False))
        return 0

    if a.dump:
        print(cdp.js("(()=>{const a=[...document.querySelectorAll(%r)];"
                     "return a.length? a[a.length-1].innerHTML.slice(0,3000):'none'})()"
                     % SEL_ASSISTANT))
        return 0

    if not a.question:
        print("用法: wbask.py \"问题\" [--new]")
        return 2

    if a.new:
        cdp.new_task()
        time.sleep(1.2)

    before = cdp.assistant_count()
    if not cdp.send(a.question):
        print(json.dumps({"ok": False, "err": "发送按钮不可点"}, ensure_ascii=False))
        return 1

    # 等新的助手消息出现
    for _ in range(40):
        time.sleep(0.5)
        if cdp.assistant_count() > before:
            break

    res = wait_answer(cdp, timeout=a.timeout)
    out = {"ok": bool((res["text"] or "").strip()), "text": res["text"],
           "seconds": res["seconds"], "stopped": res["stopped"]}
    if a.json:
        print(json.dumps(out, ensure_ascii=False))
    else:
        print(out["text"] or "（没有拿到答案）")
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
