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


class Cdp:
    def __init__(self, port=9223):
        url = None
        try:
            targets = requests.get("http://127.0.0.1:%d/json/list" % port, timeout=5).json()
        except Exception as e:
            raise RuntimeError(
                "连不上 WorkBuddy 的调试端口 %d（%r）。端口由环境变量 "
                "WORKBUDDY_REMOTE_DEBUGGING_PORT=9223 开启，改完环境变量后需要"
                "重启 WorkBuddy 才生效。" % (port, e))
        for t in targets:
            if t.get("type") == "page":
                url = t["webSocketDebuggerUrl"]
                break
        if not url:
            raise RuntimeError("WorkBuddy 调试端口 %d 上没有页面（应用还没起好？）" % port)
        self.ws = websocket.create_connection(url, timeout=40, suppress_origin=True)
        self.i = 0

    def call(self, method, params=None):
        self.i += 1
        self.ws.send(json.dumps({"id": self.i, "method": method, "params": params or {}}))
        while True:
            m = json.loads(self.ws.recv())
            if m.get("id") == self.i:
                return m

    def js(self, expr):
        m = self.call("Runtime.evaluate", {"expression": expr, "returnByValue": True,
                                           "awaitPromise": True})
        if "exceptionDetails" in m:
            d = m["exceptionDetails"].get("exception", {}).get("description")
            raise RuntimeError("JS 出错: %s" % (d or m["exceptionDetails"].get("text")))
        return m.get("result", {}).get("result", {}).get("value")

    # ---------------- 动作 ----------------
    def new_task(self):
        return self.js("""(()=>{const b=[...document.querySelectorAll('button')]
          .find(x=>/^新建任务/.test((x.innerText||'').trim()));
          if(!b)return 'no-tab'; b.click(); return 'clicked'})()""")

    def clear_editor(self):
        self.js("(()=>{const e=document.querySelector(%r);if(!e)return 0;e.focus();"
                "const s=window.getSelection(),r=document.createRange();"
                "r.selectNodeContents(e);s.removeAllRanges();s.addRange(r);"
                "document.execCommand('delete',false,null);return 1})()" % SEL_EDITOR)

    def send(self, text):
        self.clear_editor()
        self.call("Input.insertText", {"text": text})
        for _ in range(25):
            time.sleep(0.2)
            r = self.js("(()=>{const b=document.querySelector(%r);"
                        "if(!b)return 'no-btn';if(b.disabled)return 'disabled';"
                        "b.click();return 'clicked'})()" % SEL_SEND)
            if r == "clicked":
                return True
        return False

    # ---------------- 观察 ----------------
    def assistant_count(self):
        return self.js("document.querySelectorAll(%r).length" % SEL_ASSISTANT) or 0

    def last_answer(self):
        """最后一条助手回复的正文。

        生成中 `cr-agent` 里只有「WorkBuddy / 已处理 Ns / 思考中」这些外壳文字，
        正文要等 `.cr-markdown` 出现；没出现就返回空串，别把外壳当答案。
        """
        return self.js("""(()=>{
          const a=[...document.querySelectorAll(%r)];
          if(!a.length)return '';
          const last=a[a.length-1];
          const md=[...last.querySelectorAll(%r)];
          if(!md.length)return '';
          return (md[md.length-1].innerText||'').trim()})()""" % (SEL_ASSISTANT, SEL_ANSWER)) or ""

    def busy(self):
        """还没答完：最后一轮里没有收尾 footer。"""
        return self.js("""(()=>{const a=[...document.querySelectorAll(%r)];
          if(!a.length)return false;
          const last=a[a.length-1];
          return !last.querySelector(%r)})()""" % (SEL_ASSISTANT, SEL_DONE))


def wait_answer(cdp, timeout=300, idle=6.0):
    t0 = time.time()
    last, last_change = None, time.time()
    while time.time() - t0 < timeout:
        cur = cdp.last_answer()
        if cur != last:
            last, last_change = cur, time.time()
        quiet = time.time() - last_change
        if (last or "").strip() and quiet >= 2.0 and not cdp.busy():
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
    a = ap.parse_args()

    cdp = Cdp()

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
