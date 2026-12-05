# -*- coding: utf-8 -*-
"""wbmodel.py — 通过 CDP 读写 WorkBuddy 桌面版的模型选择（给 Orca 的模型下拉用）。

用法：
    python wbmodel.py --list            # {"ok":true,"models":[{"name":...}],"current":"Hy4 flash"}
    python wbmodel.py --current         # 打印当前模型名
    python wbmodel.py --current-json    # {"ok":true,"info":"Hy4 flash"}
    python wbmodel.py --set-model "MiniMax-M4"
"""
import json
import sys
import time

try:
    # 子进程模式下 stdout 是管道，默认会跟 locale 走（中文机器 cp936），钉成 UTF-8
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

sys.path.insert(0, r"D:\Tools\wb")
from wbask import Cdp  # noqa: E402

SEL_TRIGGER = ".cr-model-selector__trigger"
SEL_MENU = ".cr-model-selector__menu"
SEL_ITEM = ".cr-model-selector__item"
SEL_NAME = ".cr-model-selector__item-name"


def current(cdp):
    t = cdp.js("(()=>{const t=document.querySelector(%r);return t? t.innerText.trim():''})()" % SEL_TRIGGER)
    return (t or "").strip()


def open_menu(cdp):
    """确保模型菜单处于展开且已渲染出条目。

    注意：这个 button 只认真实鼠标事件，JS 的 .click() 打不开（试过，无效）。
    """
    def ready():
        return bool(cdp.js("document.querySelectorAll(%r).length" % SEL_ITEM))

    if ready():
        return True
    if cdp.js("!!document.querySelector(%r)" % SEL_MENU):
        for _ in range(15):
            time.sleep(0.2)
            if ready():
                return True
    pt = cdp.js("""(()=>{const t=document.querySelector(%r);
        if(!t)return null;const r=t.getBoundingClientRect();
        return {x:r.x+r.width/2,y:r.y+r.height/2}})()""" % SEL_TRIGGER)
    if not pt:
        return False
    for ev in ("mousePressed", "mouseReleased"):
        cdp.call("Input.dispatchMouseEvent", {"type": ev, "x": pt["x"], "y": pt["y"],
                                              "button": "left", "clickCount": 1})
    for _ in range(25):
        time.sleep(0.2)
        if ready():
            return True
    return False


def close_menu(cdp):
    for ev in ("keyDown", "keyUp"):
        cdp.call("Input.dispatchKeyEvent", {"type": ev, "key": "Escape", "code": "Escape",
                                            "windowsVirtualKeyCode": 27})


def list_models(cdp):
    if not open_menu(cdp):
        return []
    return cdp.js("""(()=>[...document.querySelectorAll(%r)]
        .map(x=>{const n=x.querySelector(%r);return n? n.innerText.trim():''})
        .filter(Boolean))()""" % (SEL_ITEM, SEL_NAME)) or []


def set_model(cdp, name):
    want = (name or "").strip()
    if not want:
        return False, "空模型名"
    if current(cdp) == want:
        close_menu(cdp)
        return True, want
    if not open_menu(cdp):
        return False, "模型菜单打不开"
    clicked = cdp.js("""(()=>{const want=%s;
        const items=[...document.querySelectorAll(%r)];
        for(const it of items){
          const n=it.querySelector(%r);
          if(n && n.innerText.trim()===want){
            it.scrollIntoView({block:'center'});
            it.click();
            return 'ok';}}
        return 'not-found'})()""" % (json.dumps(want, ensure_ascii=False), SEL_ITEM, SEL_NAME))
    if clicked != "ok":
        close_menu(cdp)
        return False, "菜单里没有 %s" % want
    for _ in range(25):
        time.sleep(0.3)
        if current(cdp) == want:
            return True, want
    got = current(cdp)
    return False, "切完显示的还是 %r" % got


def main():
    argv = sys.argv[1:]
    cdp = Cdp()
    if "--list" in argv:
        ms = list_models(cdp)
        print(json.dumps({"ok": bool(ms), "models": [{"name": m} for m in ms],
                          "current": current(cdp)}, ensure_ascii=False))
        close_menu(cdp)
        return 0 if ms else 1
    if "--current" in argv:
        print(current(cdp))
        return 0
    if "--current-json" in argv:
        cur = current(cdp)
        print(json.dumps({"ok": bool(cur), "info": cur}, ensure_ascii=False))
        return 0 if cur else 1
    if "--set-model" in argv:
        i = argv.index("--set-model")
        name = argv[i + 1] if len(argv) > i + 1 else ""
        ok, info = set_model(cdp, name)
        print(json.dumps({"ok": ok, "info": info, "current": current(cdp)}, ensure_ascii=False))
        return 0 if ok else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
