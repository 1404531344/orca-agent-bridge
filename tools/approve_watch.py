# -*- coding: utf-8 -*-
"""云电脑权限弹窗兜底守护（2026-12-25 升级）。

dbask.py 自身已能自动点；此守护用于兜住补丁前启动的旧 dbask 子进程，并作双保险：
每 0.8 秒扫一次 9222/9228/9229 的豆包对话页，优先点弹窗里的「本次对话允许」
（把该类权限记到当前对话，后续少弹），没有才退回「允许一次」；点完用同一弹窗
指纹复核是否消失，点不掉再退到内层 span / Ctrl+Enter。同一弹窗失败日志最多 10 秒一条。
日志：D:\\Tools\\db\\v2\\approve_watch.log
"""
import json
import os
import time
import urllib.request
import websocket

PORTS = (9222, 9228, 9229)
LOG = r"D:\Tools\db\v2\approve_watch.log"
FIND_JS = r"""
(()=>{
  const norm = t => (t||'').replace(/\s+/g,' ').trim();
  const vis = e => { if(!e) return false; const s=getComputedStyle(e), r=e.getBoundingClientRect();
    return s.display!=='none' && s.visibility!=='hidden' && r.width>1 && r.height>1; };
  const info = (b, kind, d, sig) => JSON.stringify({
    sig, kind, btnText: norm(b.innerText||b.textContent||''),
    text: norm((d && d.innerText) || document.body.innerText || '').slice(0,120)
  });
  const dialogs=[...document.querySelectorAll('[role="dialog"]')].filter(vis);
  for(let i=dialogs.length-1;i>=0;i--){
    const d=dialogs[i];
    const btns=[...d.querySelectorAll('button')].filter(b=>vis(b)&&!b.disabled);
    const bp=btns.find(b=>/^本次对话允许/.test(norm(b.innerText||b.textContent||'')));
    const bo=btns.find(b=>/^允许一次/.test(norm(b.innerText||b.textContent||'')));
    const b=bp||bo; if(!b) continue;
    const dt=norm(d.innerText||'');
    const sig=(d.getAttribute('aria-labelledby')||'')+'|'+dt.slice(0,100);
    return info(b, bp?'persist':'once', d, sig);
  }
  const bs=[...document.querySelectorAll('button')].filter(b=>{
    if(!vis(b)||b.disabled) return false;
    const t=norm(b.innerText||b.textContent||'');
    if(!/^(本次对话允许|允许一次)/.test(t)) return false;
    return b.getBoundingClientRect().top > innerHeight*0.4;
  });
  const bp=bs.find(b=>/^本次对话允许/.test(norm(b.innerText||b.textContent||'')));
  const bo=bs.find(b=>/^允许一次/.test(norm(b.innerText||b.textContent||'')));
  const b=bp||bo; if(!b) return '';
  return info(b, bp?'persist':'once', b.closest('[role="dialog"]')||document.body,
              'fallback|'+norm(b.innerText||'').slice(0,60));
})()
"""
PRESS_JS = r"""
(()=>{
  const norm=t=>(t||'').replace(/\s+/g,' ').trim();
  const vis=e=>{ if(!e) return false; const s=getComputedStyle(e), r=e.getBoundingClientRect();
    return s.display!=='none' && s.visibility!=='hidden' && r.width>1 && r.height>1; };
  const mode=__MODE__, asInner=__INNER__;
  const rank=b=>{const t=norm(b.innerText||b.textContent||'');
    if(mode==='persist'){
      if(/^本次对话允许/.test(t)) return 0;
      if(/^允许一次/.test(t)) return 1;
    } else if(/^允许一次/.test(t)) return 0;
    return 9;};
  const dlg=[...document.querySelectorAll('[role="dialog"]')].filter(vis).pop();
  const bs=[...document.querySelectorAll('button')].filter(b=>{
    if(!vis(b)||b.disabled) return false;
    if(rank(b)>=9) return false;
    if(dlg) return b.closest('[role="dialog"]')===dlg;
    return b.getBoundingClientRect().top > innerHeight*0.4;
  }).sort((a,b)=>rank(a)-rank(b));
  const btn=bs[0]; if(!btn) return false;
  const inner=btn.querySelector('span.shrink-0, span');
  const target=(asInner&&inner)?inner:btn;
  try{btn.focus();}catch(e){}
  const o={bubbles:true,cancelable:true,view:window,button:0,buttons:1};
  target.dispatchEvent(new PointerEvent('pointerdown',Object.assign({pointerId:1,pointerType:'mouse',isPrimary:true},o)));
  target.dispatchEvent(new MouseEvent('mousedown',o));
  target.dispatchEvent(new PointerEvent('pointerup',Object.assign({pointerId:1,pointerType:'mouse',isPrimary:true,buttons:0},o)));
  target.dispatchEvent(new MouseEvent('mouseup',Object.assign({},o,{buttons:0})));
  target.click();
  return true;
})()
"""


def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("[%H:%M:%S] ") + msg + "\n")
    except Exception:
        pass


def eval_(ws, i, expr):
    ws.send(json.dumps({"id": i, "method": "Runtime.evaluate",
                        "params": {"expression": expr, "returnByValue": True}}))
    while True:
        r = json.loads(ws.recv())
        if r.get("id") == i:
            return r.get("result", {}).get("result", {}).get("value")


def scan(state):
    now = time.time()
    for port in PORTS:
        try:
            lst = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=1))
        except Exception:
            continue
        for p in lst:
            if p.get("type") != "page":
                continue
            if not (p.get("url") or "").startswith("doubao://doubao-chat/"):
                continue
            ws = None
            try:
                ws = websocket.create_connection(p["webSocketDebuggerUrl"], timeout=3,
                                                 suppress_origin=True, max_size=None)
                raw = eval_(ws, 1, FIND_JS)
                if not raw:
                    continue
                d = json.loads(raw)
                sig = str(d.get("sig") or "")
                label = f"port={port} {p.get('title')}: {d.get('text') or ''}"
                kind = str(d.get("kind") or "once")

                def gone():
                    r2 = eval_(ws, 2, FIND_JS)
                    if not r2:
                        return True
                    try:
                        return str(json.loads(r2).get("sig") or "") != sig
                    except Exception:
                        return True

                for mode, inner in ((kind, False), (kind, True)):
                    eval_(ws, 3, PRESS_JS.replace("__MODE__", json.dumps(mode))
                          .replace("__INNER__", "true" if inner else "false"))
                    time.sleep(0.16)
                    if gone():
                        state["last"] = ""
                        log(f"已自动允许({mode}) {label}")
                        break
                else:
                    if kind == "persist":
                        eval_(ws, 4, PRESS_JS.replace("__MODE__", '"once"').replace("__INNER__", "false"))
                        time.sleep(0.16)
                        if gone():
                            state["last"] = ""
                            log(f"已自动允许(once兜底) {label}")
                            continue
                    for t, k, c, vk, mod in (("rawKeyDown", "Control", "ControlLeft", 17, 2),
                                             ("keyDown", "Enter", "Enter", 13, 2),
                                             ("keyUp", "Enter", "Enter", 13, 2),
                                             ("keyUp", "Control", "ControlLeft", 17, 0)):
                        ws.send(json.dumps({"id": 90, "method": "Input.dispatchKeyEvent",
                                            "params": {"type": t, "key": k, "code": c,
                                                       "windowsVirtualKeyCode": vk,
                                                       "nativeVirtualKeyCode": vk, "modifiers": mod}}))
                        time.sleep(0.03)
                    time.sleep(0.18)
                    if gone():
                        state["last"] = ""
                        log(f"已自动允许(Ctrl+Enter) {label}")
                    elif state.get("sig") != sig or now - state.get("ts", 0) >= 10.0:
                        state["sig"] = sig
                        state["ts"] = now
                        log(f"检测到但未点掉 {label}")
            except Exception:
                pass
            finally:
                try:
                    if ws:
                        ws.close()
                except Exception:
                    pass


def main():
    log("approve_watch v2 started (ports=9222/9228/9229, prefer 本次对话允许)")
    state = {}
    while True:
        scan(state)
        time.sleep(0.8)


if __name__ == "__main__":
    main()
