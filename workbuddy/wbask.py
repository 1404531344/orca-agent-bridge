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
        # 5.12.3 会同时挂两个 page target：带 wbSeedToken 的才是主对话窗口，
        # 另一个（通常 ?colorScheme=light）是设置/发现类窗口，连上去 DOM 全是空壳。
        seeded = [t for t in targets
                  if t.get("type") == "page" and "wbSeedToken" in (t.get("url") or "")]
        if seeded:
            url = seeded[0]["webSocketDebuggerUrl"]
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

    def editor_text(self):
        """输入框里现在的文字（草稿）。

        5.12.3 的编辑器是 Slate.js，空状态时 innerText 里还有 placeholder 提示
        「今天帮你做些什么？@ 添加上下文，/调用技能与指令」——那是真 DOM 文本，
        会把草稿检查骗成「用户有草稿」。只认 data-slate-string 里的内容才准。
        """
        return (self.js("""(()=>{
          const e=document.querySelector(%r);
          if(!e)return '';
          const ss=e.querySelectorAll('[data-slate-string="true"]');
          if(ss.length) return [...ss].map(x=>x.textContent||'').join('');
          return (e.innerText||'').replace(/今天帮你做些什么？.*$/s,'');
        })()""" % SEL_EDITOR) or "").strip()

    def _insert(self, text):
        """把 text 写进 Slate 编辑器。

        CDP 的 Input.insertText 依赖真实键盘焦点：WorkBuddy 缩到托盘/后台跑时
        拿不到焦点，调了也不报错、内容就是不进去（按钮一直 disabled）。
        所以先走 execCommand('insertText')——它只需要 DOM focus，Slate 通过
        beforeinput/input 能收到；不生效再回退 CDP insertText。
        """
        self.js("""(()=>{
          const e=document.querySelector(%r);
          if(!e)return 0;
          e.focus();
          const r=document.createRange();
          r.selectNodeContents(e); r.collapse(false);
          const s=window.getSelection(); s.removeAllRanges(); s.addRange(r);
          return 1})()""" % SEL_EDITOR)
        self.js("""(()=>{try{document.execCommand('insertText',false,%r);}catch(e){}return 1})()""" % text)
        time.sleep(0.15)
        if not self.editor_text():
            self.call("Input.insertText", {"text": text})
            time.sleep(0.15)

    def send(self, text):
        """把 text 发出去。

        三道防线（和豆包那边对齐）：
        1) 输入框里有用户自己的草稿、又不是这次要发的 → 不删、不发，返回 False；
        2) 点完发送按钮要看到输入框真的被清空，才算发出去了；
        3) 失败原因放在 self.last_error 里，别让上层只会说「按钮点不动」。
        """
        self.last_error = ""
        draft = self.editor_text()
        if draft and text not in draft and draft[:40] not in text and len(draft) > 8:
            self.last_error = "输入框里有草稿：%s" % draft[:40]
            return False
        self.clear_editor()
        self._insert(text)
        for _ in range(25):
            time.sleep(0.2)
            # 5.12.3 的发送按钮是 icon button：aria-label="发送"、innerText 为空，
            # 外面包了 cr-send-button__tooltip-wrapper。别按文本找。
            r = self.js("""(()=>{
              const b=[...document.querySelectorAll('button')].filter(x=>x.offsetParent!==null);
              const hit=b.find(x=>x.getAttribute('aria-label')==='发送')
                     || b.find(x=>/wb-button--icon/.test(String(x.className||'')) && /发送/.test((x.getAttribute('aria-label')||'')+(x.getAttribute('title')||'')));
              if(!hit)return 'no-btn'; if(hit.disabled)return 'disabled';
              hit.click(); return 'clicked'})()""")
            if r == "clicked":
                break
        else:
            self.last_error = "发送按钮点不动"
            return False
        for _ in range(12):
            time.sleep(0.3)
            if not self.editor_text():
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
