# -*- coding: utf-8 -*-
"""云电脑权限弹窗外部兜底小工具（可选，非默认常驻）。

【当前定位（2026-12-25 梳理定稿）】
  豆包桥默认已是「本地电脑 + 全部允许（always_allow）」，原生窗口多会话本地并发不会弹权限窗；
  dbask.py 内部也已内置安全的 approve_cloud_confirm。因此本脚本**不需要后台常驻**，
  只在以下情况手动临时运行：
    1) 显式把某些会话切到了 DOUBAO_EXEC_MODE=cloud（云电脑）且还跑着没热更新弹窗逻辑的旧子进程；
    2) 排障时临时观察权限弹窗（看终端打印日志，Ctrl+C 即停）。

【安全边界（修复旧版风险）】
  - 只扫豆包对话页（doubao://doubao-chat/ 与 chrome://doubao-chat/），只点 [role=dialog]/[role=alertdialog]
    模态框内可见且未禁用的「本次对话允许」（优先）/「允许一次」按钮。
  - 绝不扫非模态按钮，绝不发 Ctrl+Enter 等键盘事件（防误发输入框草稿），绝不 focus() 抢焦点。
  - 同一弹窗按 2s → 5s → 15s 退避重试，冷却后每 15s 最多轻试 1 次，绝不每 0.8 秒无限狂点。

【可配置（公开仓库通用，不写死某台电脑）】
  DOUBAO_APPROVE_PORTS   要扫的 CDP 端口，逗号分隔，默认 "9222,9228,9229"（单端口用户未监听端口秒过）
  DOUBAO_APPROVE_LOG     日志文件路径，默认放在本脚本同目录 approve_watch.log（只保留最近 200KB 左右）
"""
import json
import os
import time

try:
    import websocket
except ImportError:  # pragma: no cover - 提示清晰依赖
    raise SystemExit("缺少依赖 websocket-client，请先运行：pip install websocket-client")

NO_WIN = getattr(os, "CREATE_NO_WINDOW", 0x08000000)
LOG = os.environ.get("DOUBAO_APPROVE_LOG") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "approve_watch.log"
)
PORTS = tuple(
    int(x.strip()) for x in (os.environ.get("DOUBAO_APPROVE_PORTS") or "9222,9228,9229").split(",")
    if x.strip().isdigit()
)
CHAT_URL_PREFIXES = ("doubao://doubao-chat/", "chrome://doubao-chat/")

FIND_JS = r"""(function(){
  function vis(el){
    if(!el) return false;
    var r = el.getBoundingClientRect();
    if(r.width < 10 || r.height < 10 || r.bottom <= 0 || r.top >= (window.innerHeight || 0)) return false;
    var st = getComputedStyle(el);
    return st.display !== 'none' && st.visibility !== 'hidden' && st.opacity !== '0';
  }
  function norm(s){ return (s || '').replace(/\s+/g, ' ').trim(); }
  var ds = Array.prototype.slice.call(document.querySelectorAll('[role="dialog"], [role="alertdialog"]')).filter(vis);
  for(var i = ds.length - 1; i >= 0; i--){
    var bs = Array.prototype.slice.call(ds[i].querySelectorAll('button, [role="button"]')).filter(function(b){
      if(!vis(b) || b.disabled || b.getAttribute('aria-disabled') === 'true') return false;
      var t = norm(b.innerText || b.textContent);
      return /^本次对话允许/.test(t) || /^允许一次/.test(t);
    });
    if(!bs.length) continue;
    var ps = bs.filter(function(b){ return /^本次对话允许/.test(norm(b.innerText || b.textContent)); });
    var btn = ps.length ? ps[0] : bs[0];
    var dt = norm(ds[i].innerText || ds[i].textContent);
    return JSON.stringify({sig: dt.slice(0, 160),
      kind: /^本次对话允许/.test(norm(btn.innerText || btn.textContent)) ? 'persist' : 'once',
      prompt: dt.slice(0, 100)});
  }
  return '';
})()"""


def _press_js(kind):
    """只点击一次按钮（不 focus、不双击、不发键盘），返回是否找到目标。"""
    return r"""(function(){
  function vis(el){
    if(!el) return false;
    var r = el.getBoundingClientRect();
    if(r.width < 10 || r.height < 10 || r.bottom <= 0 || r.top >= (window.innerHeight || 0)) return false;
    var st = getComputedStyle(el);
    return st.display !== 'none' && st.visibility !== 'hidden' && st.opacity !== '0';
  }
  function norm(s){ return (s || '').replace(/\s+/g, ' ').trim(); }
  var mode = %s;
  var ds = Array.prototype.slice.call(document.querySelectorAll('[role="dialog"], [role="alertdialog"]')).filter(vis);
  for(var i = ds.length - 1; i >= 0; i--){
    var bs = Array.prototype.slice.call(ds[i].querySelectorAll('button, [role="button"]')).filter(function(b){
      if(!vis(b) || b.disabled || b.getAttribute('aria-disabled') === 'true') return false;
      var t = norm(b.innerText || b.textContent);
      return mode === 'once' ? /^允许一次/.test(t) : (/^本次对话允许/.test(t) || /^允许一次/.test(t));
    });
    if(!bs.length) continue;
    var btn = bs[0];
    if(mode !== 'once'){
      var ps = bs.filter(function(b){ return /^本次对话允许/.test(norm(b.innerText || b.textContent)); });
      if(ps.length) btn = ps[0];
    }
    btn.click();
    return true;
  }
  return false;
})()""" % (json.dumps(kind or "persist"),)


def log(state, msg):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    print(line, flush=True)
    try:
        if os.path.isfile(LOG) and os.path.getsize(LOG) > 200 * 1024:
            with open(LOG, "r", encoding="utf-8", errors="replace") as fh:
                keep = fh.readlines()[-500:]
            with open(LOG, "w", encoding="utf-8") as fh:
                fh.writelines(keep)
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def targets(port):
    import urllib.request
    with urllib.request.urlopen("http://127.0.0.1:%d/json" % port, timeout=1.5) as r:
        arr = json.loads(r.read().decode("utf-8"))
    return [t for t in arr if t.get("type") == "page"
            and any(str(t.get("url") or "").startswith(p) for p in CHAT_URL_PREFIXES)]


def eval_js(ws_url, expr):
    ws = websocket.create_connection(ws_url, timeout=3, suppress_origin=True)
    try:
        ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate",
                            "params": {"expression": expr, "returnByValue": True}}))
        deadline = time.time() + 4
        while time.time() < deadline:
            raw = ws.recv()
            d = json.loads(raw)
            if d.get("id") == 1:
                return ((d.get("result") or {}).get("result") or {}).get("value")
        return None
    finally:
        try:
            ws.close()
        except Exception:
            pass


def scan(state, now=None):
    """跑一轮扫描；state 是可跨轮复用的字典（测试可注入新字典）。返回点击成功的条数。"""
    now = time.time() if now is None else now
    attempts = state.setdefault("attempts", {})
    clicked = 0
    for port in PORTS:
        try:
            ts = targets(port)
        except Exception:
            continue
        for t in ts:
            ws_url = t.get("webSocketDebuggerUrl")
            if not ws_url:
                continue
            try:
                raw = eval_js(ws_url, FIND_JS)
            except Exception:
                continue
            if not raw:
                continue
            try:
                d = json.loads(raw)
            except Exception:
                continue
            sig = str(d.get("sig") or "")
            if not sig:
                continue
            kind = str(d.get("kind") or "persist")
            ent = attempts.get(sig)
            if ent and now < ent[1]:
                continue  # 冷却中，完全不点
            try:
                ok = eval_js(ws_url, _press_js(kind))
            except Exception:
                ok = False
            try:
                after = eval_js(ws_url, FIND_JS)
                gone = not after or json.loads(after).get("sig") != sig
            except Exception:
                gone = False
            if ok and gone:
                log(state, "已点「%s」：%s" % ("本次对话允许" if kind == "persist" else "允许一次",
                                               str(d.get("prompt") or "")[:60]))
                attempts.pop(sig, None)
                clicked += 1
            else:
                fails = (ent[0] if ent else 0) + 1
                delay = 2 if fails == 1 else (5 if fails == 2 else 15)
                attempts[sig] = (fails, now + delay)
                log(state, "权限弹窗暂未点掉（第 %d 次，%ds 后再试，不发键盘）：%s" % (
                    fails, delay, str(d.get("prompt") or "")[:60]))
    # 防字典无限增长
    if len(attempts) > 200:
        for k in sorted(list(attempts), key=lambda k: attempts[k][1])[:100]:
            attempts.pop(k, None)
    return clicked


def main():
    import sys
    once = "--once" in sys.argv
    state = {}
    log(state, "approve_watch 启动（手动兜底模式；ports=%s；只点模态框，不发键盘）" % (PORTS,))
    while True:
        scan(state)
        if once:
            break
        time.sleep(0.8)


if __name__ == "__main__":
    main()
