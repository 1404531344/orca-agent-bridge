# -*- coding: utf-8 -*-
"""test_local_native_mode.py — 2026-12-25 晚：本地电脑多会话真并发 + 原生窗口口径防回归。

覆盖本轮修掉的根因：
1. 默认执行环境是「本地电脑」（DOUBAO_EXEC_MODE 未设即 local），显式 cloud 才走云电脑；
2. _submit 插字被吞（输入框仍空）时绝不点发送按钮、不按 Enter 误报 clicked；
3. 点按钮草稿没清时自动用 Enter 兜底；
4. 桥原生新开的空「新工作任务」页（/chat、无气泡、有输入框）跳过重复点侧栏「新工作任务」，
   但已有会话号的页面仍照常点侧栏；
5. 本地模式下不复用非原生（无 window.neotix）的旧窗口，改用 CDP Target.createTarget 原生窗口；
   原生开窗连续失败时绝不退回外部 Doubao.exe --new-window（那会开出无 neotix 的「豆包浏览器」）。

用法：python doubao/tests/test_local_native_mode.py     退出码 0 = 全过。
纯离线：不连豆包 9222/9228/9229、不连 Orca、不启动任何进程，窗口登记只读写临时目录文件。
"""
import contextlib
import json
import os
import sys
import tempfile
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import dbask as m  # noqa: E402
import doubao_acp as acp  # noqa: E402

FAILS = []


def ok(name, cond):
    print(("  PASS  " if cond else "  FAIL  ") + name)
    if not cond:
        FAILS.append(name)


def _bare_cdp():
    c = m.Cdp.__new__(m.Cdp)
    c.perm = "fullAccess"
    c.last_exec_mode = ""
    c.last_exec_local = False
    c._focus_editor = lambda: True
    c.clear_editor = lambda: None
    return c


def main():
    m.log = lambda *a, **k: None
    with patch.object(m.time, "sleep", lambda s: None):
        # 1. 默认执行模式
        clean_env = {k: v for k, v in os.environ.items() if k != "DOUBAO_EXEC_MODE"}
        with patch.dict(os.environ, clean_env, clear=True):
            ok("DOUBAO_EXEC_MODE 未设时桥默认 local", acp._utf8_env().get("DOUBAO_EXEC_MODE") == "local")
        with patch.dict(os.environ, {"DOUBAO_EXEC_MODE": "cloud"}):
            ok("显式 DOUBAO_EXEC_MODE=cloud 仍保留 cloud", acp._utf8_env().get("DOUBAO_EXEC_MODE") == "cloud")

        # 2. 插字被吞、输入框始终为空：绝不点发送、绝不按 Enter
        c = _bare_cdp()
        clicked_btn = [False]
        keys = []

        def js_empty(expr):
            if "b.click()" in expr:
                clicked_btn[0] = True
                return "clicked"
            return ""

        def call_empty(method, params):
            if method == "Input.dispatchKeyEvent":
                keys.append(params)
            return {}

        c.js = js_empty
        c.call = call_empty
        r = c._submit("SWALLOWED_TEXT_12345")
        ok("输入框多次写入仍为空 → 返回 no-button", r == "no-button")
        ok("输入框为空时绝不点发送按钮", clicked_btn[0] is False)
        ok("输入框为空时绝不按 Enter", len(keys) == 0)

        # 3. 按钮点击草稿未清 → 自动 Enter 提交成功
        c2 = _bare_cdp()
        enter_sent = [False]
        btn_clicked = [False]
        def js2(expr):
            if "b.click()" in expr:
                btn_clicked[0] = True
                return "clicked"
            return "" if enter_sent[0] else "MY_TASK_TEXT"

        def call2(method, params):
            if method == "Input.dispatchKeyEvent":
                enter_sent[0] = True
            return {}

        c2.js = js2
        c2.call = call2
        c2._draft_gone = lambda t: enter_sent[0]
        c2._busy_toast = lambda: False
        ok("按钮 click 后草稿未清自动走 Enter 且成功", c2._submit("MY_TASK_TEXT") == "clicked")
        ok("Enter 兜底前先尝试过按钮", btn_clicked[0] is True and enter_sent[0] is True)

        # 4. send() 默认调 ensure_local_mode 而不是 ensure_cloud_mode
        c3 = _bare_cdp()
        called = {"local": 0, "cloud": 0}
        c3.ensure_local_mode = lambda: (called.__setitem__("local", called["local"] + 1),
                                        setattr(c3, "last_exec_local", True))
        c3.ensure_cloud_mode = lambda: called.__setitem__("cloud", called["cloud"] + 1)
        c3.ensure_full_allow = lambda perm=None: None
        c3.js = lambda expr: "本地电脑"
        c3._submit = lambda text: "clicked"
        with patch.dict(os.environ, clean_env, clear=True):
            ok("send() 默认返回 clicked", c3.send("hi") == "clicked")
            ok("send() 默认走本地（不调 ensure_cloud_mode）",
               called["local"] == 1 and called["cloud"] == 0 and c3.last_exec_mode == "local")
        with patch.dict(os.environ, {"DOUBAO_EXEC_MODE": "cloud"}):
            c3.js = lambda expr: "云电脑"
            c3.send("hi")
            ok("send() 在 DOUBAO_EXEC_MODE=cloud 时走云电脑", called["cloud"] == 1)

        # 5. new_task 空草稿页跳过侧栏重复点击；已有会话号的页面仍点侧栏
        for url0, expect_skip in (
            ("chrome://doubao-chat/chat", True),
            ("doubao://doubao-chat/chat", True),
            ("doubao://doubao-chat/chat/38461987987142146", False),
        ):
            c4 = _bare_cdp()
            side_clicked = [False]

            def js4(expr, _u=url0):
                if expr == "location.href":
                    return _u
                if "sidebar_nav_item" in expr:
                    side_clicked[0] = True
                    return 1
                if ".length" in expr:
                    return 0
                if "chat_input_action_mode" in expr:
                    return "本地电脑"
                if 'contenteditable="true"' in expr:
                    return True
                return ""

            c4.js = js4
            got = c4.new_task()
            ok("new_task(%s) → %s" % (url0[-24:], "跳过重复点侧栏" if expect_skip else "正常点侧栏"),
               got is True and side_clicked[0] is (not expect_skip))

        # 6. 本地模式不复用非原生旧窗口；原生创建失败也不退回外部 Doubao.exe
        with tempfile.TemporaryDirectory(prefix="dbask_local_test_") as td:
            wf = os.path.join(td, "w.json")
            with open(wf, "w", encoding="utf-8") as f:
                json.dump({"targetId": "OLD_NON_NATIVE", "hwnd": 12345, "native": False}, f)
            pages = [{"id": "OLD_NON_NATIVE", "type": "page",
                      "url": "chrome://doubao-chat/chat/11111111"}]
            new_page = {"id": "NEW_NATIVE", "type": "page", "url": "chrome://doubao-chat/chat"}
            with patch.dict(os.environ, clean_env, clear=True), \
                    patch.object(m, "_win_file", return_value=wf), \
                    patch.object(m, "_eval_on", side_effect=lambda t, expr, timeout=2: (
                        "db-bridge-window:k1" if expr == "window.name" else False)), \
                    patch.object(m, "_registered_browser_target", return_value=False), \
                    patch.object(m, "_find_chat_page", return_value=None), \
                    patch.object(m, "_is_own_pid_hwnd", return_value=False), \
                    patch.object(m, "_is_browser_window", return_value=True):
                with patch.object(m, "_create_native_window_for_key",
                                  return_value=(new_page, 777, "NEW_NATIVE")) as mk, \
                        patch.object(m, "_launch_doubao_window") as ext:
                    got = m.own_window(pages, key="k1")
                    ok("own_window 丢弃 native=False 旧登记并改开原生窗口",
                       got.get("id") == "NEW_NATIVE" and mk.call_count == 1 and ext.call_count == 0)

                with patch.object(m, "_create_native_window_for_key",
                                  side_effect=RuntimeError("mock native fail")) as mk, \
                        patch.object(m, "_launch_doubao_window") as ext:
                    raised = False
                    try:
                        m.own_window(pages, key="k1")
                    except RuntimeError:
                        raised = True
                    ok("原生开窗 3 次失败直接报错，绝不调外部 Doubao.exe",
                       raised and mk.call_count == 3 and ext.call_count == 0)

                # 显式 cloud 时不走原生开窗函数
                with patch.dict(os.environ, {"DOUBAO_EXEC_MODE": "cloud"}), \
                        patch.object(m, "_WindowCreateLock", return_value=contextlib.nullcontext()), \
                        patch.object(m, "_chat_pages", return_value=pages), \
                        patch.object(m, "_win_hwnds", return_value=[]), \
                        patch.object(m, "_sweep_dead_windows", return_value=None), \
                        patch.object(m, "_blank_page_cleanup", return_value=None), \
                        patch.object(m, "_launch_doubao_window",
                                     side_effect=RuntimeError("stop-cloud-branch")) as ext, \
                        patch.object(m, "_create_native_window_for_key") as mk:
                    try:
                        m.own_window([], key="k1")
                    except RuntimeError:
                        pass
                    ok("DOUBAO_EXEC_MODE=cloud 走原外部开窗分支、不调原生开窗", mk.call_count == 0 and ext.call_count == 1)

        # 7. 结构与关键 JS 口径静态护栏
        src_local_js = m.Cdp._LOCAL_ENV_JS
        ok("ensure_local_mode 用 store 注册器模块 oi 写 chatKey/chatId 作用域",
           '"oi"' in src_local_js and "chatKey" in src_local_js and "chatId" in src_local_js
           and "applySelection" in src_local_js and "requestUpdate" in src_local_js)

        import inspect
        src_native = inspect.getsource(m._create_native_window_for_key)
        norm = "".join(src_native.lower().split())
        ok("原生开窗用 Target.createTarget(newWindow=True, background=False)（前台非节流渲染）",
           "Target.createTarget" in src_native and '"newwindow":true' in norm
           and '"background":false' in norm and "_show_offscreen_quiet" in src_native and "neotix" in src_native)

        with open(m.__file__, encoding="utf-8") as f:
            whole = f.read()
        ok("首轮慢首字会话号在收尾前补报并写入 final 事件",
           "收尾补报豆包会话号" in whole and whole.find("收尾补报豆包会话号") < whole.rfind('emit({"type": "final"'))
        ok("源码无 BOM 且为 LF 行尾", not whole.startswith("\ufeff") and "\r\n" not in whole)

    print("ALL PASS" if not FAILS else "FAILED %d" % len(FAILS))
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
