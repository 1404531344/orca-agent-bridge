# -*- coding: utf-8 -*-
"""dbmodel.py — 通过 CDP 驱动豆包桌面版输入框的「模型选择」浮层。

用法：
    python dbmodel.py --dump                 # 打开浮层，打印结构化条目（含推理强度）
    python dbmodel.py --list                 # 只打印模型列表（JSON）
    python dbmodel.py --set-model "DeepSeek V4.1 Flash"
    python dbmodel.py --set-effort 高
    python dbmodel.py --current

浮层是 radix dropdown：必须用真实鼠标事件（Input.dispatchMouseEvent）才点得开。
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.request

try:
    # 被桥以子进程调用时，stdout 是管道，默认会跟 locale 走（中文机器 cp936）。
    # 显式钉成 UTF-8，避免父进程按 UTF-8 读时出现「锟斤拷」。
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import websocket

CDP = os.environ.get("DOUBAO_CDP", "http://127.0.0.1:9222")
BTN = '[data-testid="chat_input_action_model"]'


def _pick_existing_page(pages, dbask=None):
    """只从已经打开的页面里选；优先桥登记的专用窗口，其次真实会话页。"""
    def rank(t):
        u = t.get("url") or ""
        conv = bool(re.search(r"/chat/\d{6,}(?:$|[?#])", u))
        try:
            reg = bool(dbask and dbask._registered_browser_target(t.get("id") or ""))
        except Exception:
            reg = False
        return (0 if reg else 1, 0 if conv else 1)
    return sorted(pages, key=rank)[0]


def pick_page():
    # 2026-12-11：桥可以用 DOUBAO_CATALOG_PAGE 指定去哪个页面读。
    # 共用窗口停在一个空白的新对话页上时，模型按钮是「快速 / 专家」两个模式，
    # 不是模型清单；桥会换到一个正在真实对话里的页面再读一次。
    want = (os.environ.get("DOUBAO_CATALOG_PAGE") or "").strip()
    if want:
        # timeout：CDP 端口在但页面不回话时别让整轮卡死
        tabs = json.load(urllib.request.urlopen(CDP + "/json", timeout=5))
        for t in tabs:
            if t.get("id") == want and t.get("type") == "page":
                return t
    # 2026-12-22：这里原来调用 dbask.pick_page()（key=None、create=True）。回复后
    # ACP 调 dbmodel 读模型清单时，主豆包没有共用窗口，dbask 会用
    # `Doubao.exe --new-window doubao://doubao-chat/chat` 连开空白窗口并弹到前台
    # （load_catalog 重试 3 次就弹 3 个）。dbmodel 只读，只能选已有页面，绝不新开窗。
    try:
        import dbask
        pages = dbask._chat_pages()
        if pages:
            return _pick_existing_page(pages, dbask)
    except Exception:
        pass
    tabs = json.load(urllib.request.urlopen(CDP + "/json", timeout=5))
    pages = [t for t in tabs if t.get("type") == "page" and "doubao-chat" in t.get("url", "")]
    if not pages:
        raise RuntimeError("找不到豆包聊天页面（CDP %s）" % CDP)
    return _pick_existing_page(pages)


class Picker:
    def __init__(self, hook=None, title=""):
        """hook: 可选，把 CDP 调用挂到调用方已有的连接上（省一次握手 + 一个进程）。

        dbask.py 里就是这么用的：它本来就有一条到豆包页面的 CDP 连接，
        读/切模型没必要再起一个 Python 进程重新连一遍。
        """
        if hook is not None:
            self.title = title or ""
            self.ws = None
            self.mid = 0
            self._hook = hook
            self._own = False
            return
        target = pick_page()
        self.title = target.get("title")
        self.ws = websocket.create_connection(target["webSocketDebuggerUrl"],
                                              suppress_origin=True, max_size=None, timeout=25)
        self.mid = 0
        self._hook = None
        self._own = True

    def call(self, method, params=None):
        if self._hook is not None:
            return self._hook(method, params or {})
        self.mid += 1
        my = self.mid
        self.ws.send(json.dumps({"id": my, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == my:
                return msg.get("result", {})

    def ev(self, expr):
        r = self.call("Runtime.evaluate", {"expression": expr, "returnByValue": True})
        return r.get("result", {}).get("value")

    def js(self, expr):
        val = self.ev(expr)
        return json.loads(val) if val else None

    def click(self, x, y):
        for typ in ("mouseMoved", "mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", {"type": typ, "x": x, "y": y,
                                                   "button": "left", "clickCount": 1})
            time.sleep(0.12)

    def button_rect(self):
        return self.js("""(()=>{const b=document.querySelector('%s');
if(!b)return null;const r=b.getBoundingClientRect();
return JSON.stringify({x:r.left+r.width/2,y:r.top+r.height/2});})()""" % BTN)

    def current(self):
        return self.ev("(()=>{const b=document.querySelector('%s');return b?b.innerText.replace(/\\n/g,' | '):null})()" % BTN)

    MENU = r"""
(() => {
  const menus = [...document.querySelectorAll('[data-radix-menu-content],[role="menu"]')].filter(el => {
    const r = el.getBoundingClientRect();
    if (r.width < 20 || r.height < 20) return false;
    if (el.classList.contains('hidden')) return false;
    if (getComputedStyle(el).visibility === 'hidden') return false;
    return (el.innerText || '').trim().length > 0;
  });
  if (!menus.length) return JSON.stringify({open: false, items: []});
  const pop = menus[menus.length - 1];
  const items = [];
  pop.querySelectorAll('[role="menuitem"],[role="menuitemradio"],[role="menuitemcheckbox"]').forEach(el => {
    const r = el.getBoundingClientRect();
    if (r.width < 20 || r.height < 16) return;
    const raw = (el.innerText || '').replace(/\s+/g, ' ').trim();
    if (!raw) return;
    const labelEl = [...el.querySelectorAll('div,span')].find(n =>
      (n.className || '').toString().includes('overflow-hidden') &&
      (n.innerText || '').trim().length > 0);
    const name = labelEl ? (labelEl.innerText || '').replace(/\s+/g, ' ').trim() : raw;
    items.push({
      role: el.getAttribute('role') || '',
      cls: (el.className || '').toString().slice(0, 70),
      name: name.slice(0, 60),
      text: raw.slice(0, 90),
      x: Math.round(r.left + r.width / 2),
      y: Math.round(r.top + r.height / 2),
      w: Math.round(r.width), h: Math.round(r.height),
    });
  });
  return JSON.stringify({open: true, text: (pop.innerText || '').replace(/\s+/g, ' ').trim(), items});
})()
"""

    def menu(self):
        return self.js(self.MENU) or {"open": False}

    def js_open(self, timeout=0.8):
        """用页面内 PointerEvent 点开模型浮层，并短轮询等浮层出现。

        2026-12-22 实测：窗口在屏幕外/后台时，CDP 的真实鼠标事件
        `Input.dispatchMouseEvent(mouseMoved)` 每次要等约 5 秒才回 ack，
        切一次模型 8.3 秒、切一次推理强度 9.3 秒，大头全耗在这里。
        页面内 pointerdown/up/click 0.1 秒内就能打开（和 js_select 同一套事件）；
        打不开时由 open() 退回原来的真实鼠标点击。
        """
        js = r"""(() => {
  const b = document.querySelector('%s');
  if (!b) return 'no-btn';
  const r = b.getBoundingClientRect();
  if (r.width < 1 || r.height < 1) return 'no-rect';
  const o = {bubbles: true, cancelable: true, pointerType: 'mouse', button: 0,
             clientX: r.left + r.width / 2, clientY: r.top + r.height / 2,
             isPrimary: true, pointerId: 1};
  b.dispatchEvent(new PointerEvent('pointermove', o));
  b.dispatchEvent(new PointerEvent('pointerdown', o));
  b.dispatchEvent(new PointerEvent('pointerup', o));
  b.dispatchEvent(new MouseEvent('click', o));
  return 'ok';
})()""" % BTN
        res = self.ev(js)
        if not (res or "").startswith("ok"):
            return {"open": False}
        deadline = time.time() + timeout
        while True:
            m = self.menu()
            if m.get("open"):
                return m
            if time.time() >= deadline:
                return {"open": False}
            time.sleep(0.06)

    def open(self):
        m = self.menu()
        if m.get("open"):
            return m
        m = self.js_open()
        if m.get("open"):
            return m
        for _ in range(3):
            rect = self.button_rect()
            if not rect:
                raise RuntimeError("找不到模型按钮")
            self.click(rect["x"], rect["y"])
            time.sleep(1.2)
            m = self.menu()
            if m.get("open"):
                return m
        return {"open": False}

    def close(self):
        for _ in range(4):
            self.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape",
                                                 "code": "Escape", "windowsVirtualKeyCode": 27})
            self.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Escape",
                                                 "code": "Escape", "windowsVirtualKeyCode": 27})
            time.sleep(0.35)
            if not self.menu().get("open"):
                return True
            rect = self.button_rect()
            if rect:
                self.click(rect["x"], rect["y"])
                time.sleep(0.45)
        return not self.menu().get("open")

    # ---- 解析 ----
    @staticmethod
    def parse_models(menu):
        """模型行：带 h-38 的 menuitem，名字取内部 overflow-hidden 标签。"""
        out = []
        for it in menu.get("items", []):
            if "h-38" not in it["cls"]:
                continue
            if it["text"].startswith("推理强度"):
                continue
            name = (it.get("name") or it["text"]).strip()
            if not name:
                continue
            if any(m["name"] == name for m in out):
                continue
            out.append({"name": name, "raw": it["text"], "x": it["x"], "y": it["y"]})
        return out

    @staticmethod
    def parse_efforts(menu):
        out = []
        for it in menu.get("items", []):
            if it["text"].startswith("推理强度") or (it.get("name") or "") == "推理强度":
                out.append({"raw": it["text"], "x": it["x"], "y": it["y"], "cls": it["cls"]})
        return out

    def js_select(self, name):
        """在当前打开的浮层里按名字选中一项。

        豆包的菜单项只认真实的 PointerEvent（CDP 的 mouse 事件点不动），
        所以这里直接在元素上派发 pointermove/pointerdown/pointerup/click。
        """
        js = """
(() => {
  const items = [...document.querySelectorAll('[role="menuitem"],[role="menuitemradio"],[role="menuitemcheckbox"]')]
    .filter(e => { const r = e.getBoundingClientRect(); return r.width > 20 && r.height > 16; });
  const label = el => {
    const n = [...el.querySelectorAll('div,span')].find(x =>
      (x.className || '').toString().includes('overflow-hidden') && (x.innerText || '').trim());
    return (n ? n.innerText : el.innerText || '').replace(/\\s+/g, ' ').trim();
  };
  const want = %s;
  let el = items.find(e => label(e) === want);
  if (!el) el = items.find(e => label(e).startsWith(want));
  if (!el) el = items.find(e => (e.innerText || '').replace(/\\s+/g, ' ').trim() === want);
  if (!el) return 'no-el';
  const r = el.getBoundingClientRect();
  const o = {bubbles: true, cancelable: true, pointerType: 'mouse', button: 0,
             clientX: r.left + r.width / 2, clientY: r.top + r.height / 2,
             isPrimary: true, pointerId: 1};
  el.dispatchEvent(new PointerEvent('pointermove', o));
  el.dispatchEvent(new PointerEvent('pointerdown', o));
  el.dispatchEvent(new PointerEvent('pointerup', o));
  el.dispatchEvent(new MouseEvent('click', o));
  return 'ok:' + label(el);
})()
""" % json.dumps(name, ensure_ascii=False)
        return self.ev(js)

    def _wait_submenu(self, menu, timeout):
        """等「推理强度」子菜单真正展开（替代原来的固定 sleep）。"""
        deadline = time.time() + timeout
        while True:
            sub = self.menu()
            if sub.get("open") and sub is not menu:
                names = [(it.get("name") or it["text"]).strip() for it in sub.get("items", [])]
                if names and not any(n.startswith("推理强度") for n in names):
                    return sub
            if time.time() >= deadline:
                return sub
            time.sleep(0.06)

    def open_effort_submenu(self, menu):
        """点开「推理强度」子菜单，返回子菜单（点不动时回退到真实鼠标点击）。"""
        rows = [it for it in menu.get("items", []) if it["text"].startswith("推理强度")]
        if not rows:
            return {"open": False, "items": []}
        self.js_select("推理强度")
        sub = self._wait_submenu(menu, 1.0)
        if sub.get("open"):
            return sub
        self.click(rows[0]["x"], rows[0]["y"])
        sub = self._wait_submenu(menu, 1.0)
        if sub.get("open"):
            return sub
        return self.menu()

    def effort_options(self, menu=None):
        """读出「推理强度」可选档位（低/中/高/极高/最高）。"""
        m = menu if menu is not None else self.open()
        if not m.get("open"):
            return []
        sub = self.open_effort_submenu(m)
        if not sub.get("open"):
            return []
        out = []
        for it in sub.get("items", []):
            name = (it.get("name") or it["text"]).strip()
            if name and not name.startswith("推理强度") and name not in out:
                out.append(name)
        return out

    def _wait_model(self, name, timeout):
        """等输入框上的模型名变成目标值（替代原来的固定 1.5 秒 sleep）。"""
        deadline = time.time() + timeout
        while True:
            cur = self.current() or ""
            if cur.split("|")[0].strip() == name:
                return cur
            if time.time() >= deadline:
                return cur
            time.sleep(0.08)

    def _wait_effort(self, level, timeout):
        """等输入框上的推理强度变成目标值。"""
        deadline = time.time() + timeout
        while True:
            cur = self.current() or ""
            parts = [p.strip() for p in cur.split("|")]
            if len(parts) > 1 and parts[1] == level:
                return cur
            if time.time() >= deadline:
                return cur
            time.sleep(0.08)

    def _close_menu_if_open(self, timeout=0.6):
        """选完强度后浮层若还开着，等它自己关；关不掉再按 Escape。"""
        deadline = time.time() + timeout
        while True:
            if not self.menu().get("open"):
                return True
            if time.time() >= deadline:
                return self.close()
            time.sleep(0.08)

    def set_model(self, name):
        m = self.open()
        if not m.get("open"):
            return False, "模型浮层打不开（豆包可能正在生成）"
        models = self.parse_models(m)
        names = [x["name"] for x in models]
        if name not in names:
            self.close()
            return False, "浮层里没有「%s」，可选：%s" % (name, names)
        res = self.js_select(name)
        if not (res or "").startswith("ok"):
            hit = models[names.index(name)]
            self.click(hit["x"], hit["y"])
        self._wait_model(name, 1.5)
        return True, self.current()

    def set_effort(self, level):
        m = self.open()
        if not m.get("open"):
            return False, "模型浮层打不开"
        sub = self.open_effort_submenu(m)
        if not sub.get("open"):
            self.close()
            return False, "推理强度子菜单没打开"
        names = [(it.get("name") or it["text"]).strip() for it in sub.get("items", [])]
        if level not in names:
            self.close()
            return False, "没找到推理强度「%s」，可选：%s" % (level, names)
        res = self.js_select(level)
        if not (res or "").startswith("ok"):
            hit = sub["items"][names.index(level)]
            self.click(hit["x"], hit["y"])
        self._wait_effort(level, 1.5)
        self._close_menu_if_open(0.2)
        return True, self.current()

    def close_ws(self):
        if not getattr(self, "_own", True):
            return          # 连接是别人的，不关
        try:
            self.ws.close()
        except Exception:
            pass


def main():
    argv = sys.argv[1:]
    p = Picker()
    try:
        if "--current" in argv:
            print(p.current())
            return 0
        if "--current-json" in argv:
            print(json.dumps({"ok": True, "info": p.current() or ""}, ensure_ascii=False))
            return 0
        if "--dump" in argv:
            m = p.open()
            print("open:", m.get("open"))
            print("text:", m.get("text"))
            for it in m.get("items", []):
                print("  %-16s %-42s %-40s @(%d,%d)" % (it["role"], it["cls"][:42], it["text"][:40], it["x"], it["y"]))
            print("models:", json.dumps(p.parse_models(m), ensure_ascii=False))
            print("efforts:", json.dumps(p.parse_efforts(m), ensure_ascii=False))
            p.close()
            return 0
        if "--list" in argv:
            m = p.open()
            if not m.get("open"):
                print(json.dumps({"ok": False, "error": "popup did not open"}, ensure_ascii=False))
                return 2
            models = p.parse_models(m)
            levels = p.effort_options(m)
            print(json.dumps({"ok": True, "current": p.current(),
                              "models": models,
                              "efforts": [{"raw": "推理强度 " + e} for e in levels]},
                             ensure_ascii=False))
            p.close()
            return 0
        if "--set-model" in argv:
            name = argv[argv.index("--set-model") + 1]
            ok, info = p.set_model(name)
            print(json.dumps({"ok": ok, "info": info}, ensure_ascii=False))
            return 0 if ok else 2
        if "--set-effort" in argv:
            level = argv[argv.index("--set-effort") + 1]
            ok, info = p.set_effort(level)
            print(json.dumps({"ok": ok, "info": info}, ensure_ascii=False))
            return 0 if ok else 2
        print(__doc__)
        return 2
    finally:
        p.close_ws()


if __name__ == "__main__":
    sys.exit(main())
