# -*- coding: utf-8 -*-
"""test_audit_fixes.py — 2026-12-25 仓库梳理修复项的离线回归测试。

覆盖：
1. dbask.approve_cloud_confirm 安全化：绝不发 CDP Input.dispatchKeyEvent（不按 Ctrl+Enter）、
   JS 不含 .focus()、非模态权限条绝不走 CDP 坐标点击、冷却期内零 CDP 查询（不狂点）；
2. doubao_acp 停止标记闭环：_drop_stop_flag 真实存在；离线模式 stop_generation 不拉子进程；
   正常模式 stop_generation 在成功/异常后 finally 清掉孤儿 .stop；DOUBAO_STOP_DIR 生效；
3. queue_dispatch.chat_send 合并线上 #248-A：workspace 精确优先、永不发给大脑自己、
   已暂停目标拒发、AGENT_STATE_FILE 路径覆盖可用；
4. agent_state 原子写 + 回执 first_seen：items/nums 都有、同一回执 id 多次扫描 first_seen 不变、
   不留 .as_tmp_ 临时文件；
5. tools/approve_watch.py 外部兜底安全：无 Input.dispatchKeyEvent / .focus() / fallback 非模态扫描，
   冷却期内 scan 不调用 eval_js；
6. 全仓 git 跟踪的 .py 编译零 SyntaxWarning；.gitignore 忽略 dist/ build/ *.exe；watchdog 去掉 wtDirty 误判。

纯离线：所有落盘都写本测试自建的 TemporaryDirectory，退出自动清空，不碰 D:\\Tools 或真豆包。
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import types
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
DOUBAO_DIR = os.path.dirname(HERE)
REPO = os.path.dirname(DOUBAO_DIR)
TOOLS_DIR = os.path.join(REPO, "tools")
if DOUBAO_DIR not in sys.path:
    sys.path.insert(0, DOUBAO_DIR)

FAILS = []


def ok(name, cond):
    print(("  PASS  " if cond else "  FAIL  ") + name)
    if not cond:
        FAILS.append(name)


def load_mod(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    with tempfile.TemporaryDirectory(prefix="audit_fixes_test_") as tmp:
        os.environ["DOUBAO_STOP_DIR"] = os.path.join(tmp, "stops")
        os.environ["DOUBAO_SESSION_DB"] = os.path.join(tmp, "session-registry.db")
        os.environ["DOUBAO_BRIDGE_LOG"] = os.path.join(tmp, "bridge.log")
        os.environ["DOUBAO_OFFLINE_TEST"] = "1"

        import dbask as m
        import doubao_acp as acp

        # ---------- 1. approve_cloud_confirm ----------
        find_js = m.Cdp._approve_find_js()
        dlg_info = json.dumps({"sig": "dlg|权限弹窗A", "kind": "persist",
                               "prompt": "是否允许执行命令", "isDialog": True, "x": 500, "y": 600}, ensure_ascii=False)
        bar_info = json.dumps({"sig": "bar|权限条B", "kind": "once",
                               "prompt": "允许执行命令", "isDialog": False, "x": 500, "y": 600}, ensure_ascii=False)

        # Case A: 模态弹窗第一次点击即消失
        c1 = m.Cdp.__new__(m.Cdp)
        c1.call = lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应调用 cdp.call 发键盘事件"))
        c1_xy = []
        c1._click_xy = lambda x, y: c1_xy.append((x, y))
        state_box = {"present": True}
        js_exprs = []

        def fake_js_case_a(expr):
            js_exprs.append(expr)
            if ".focus(" in expr:
                raise AssertionError("JS 不应含 focus()")
            if "target.click()" in expr:
                state_box["present"] = False
                return True
            return dlg_info if state_box["present"] else ""

        c1.js = fake_js_case_a
        with patch("time.sleep", return_value=None), patch.object(m, "log", lambda *a, **k: None):
            r_a = c1.approve_cloud_confirm()
        ok("模态弹窗点击一次即消失返回 clicked", r_a == "clicked")
        ok("点击 JS 不含 focus()", all(".focus(" not in e for e in js_exprs))
        ok("点击成功时无需 CDP 坐标兜底", c1_xy == [])

        # Case B: 非模态底部权限条点不掉 -> 绝不坐标点击、冷却期内零 JS 调用
        c2 = m.Cdp.__new__(m.Cdp)
        c2.call = lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应调用 cdp.call"))
        xy_b = []
        c2._click_xy = lambda x, y: xy_b.append((x, y))
        cnt_b = {"js": 0, "click": 0}

        def fake_js_case_b(expr):
            cnt_b["js"] += 1
            if "target.click()" in expr:
                cnt_b["click"] += 1
            return bar_info  # 永远点不掉

        c2.js = fake_js_case_b
        clock = [5000.0]
        with patch("time.sleep", return_value=None), patch("time.time", side_effect=lambda: clock[0]), \
                patch.object(m, "log", lambda *a, **k: None):
            r0 = c2.approve_cloud_confirm()
            js_after_first = cnt_b["js"]
            clock[0] += 0.3
            r_cool = c2.approve_cloud_confirm()
            js_after_cool = cnt_b["js"]
            # 推进时钟跨过冷却，共跑 20 次让 step 递增
            for _ in range(20):
                clock[0] += 20.0
                c2.approve_cloud_confirm()
        ok("非模态权限条永不走 CDP 坐标点击（点 20 次也 0 次 _click_xy）", xy_b == [])
        ok("非模态权限条冷却期内完全不查 CDP（js 调用数零增长）", r_cool == "" and js_after_cool == js_after_first)

        # Case C: 模态顽固弹窗走到第 4 步允许坐标点击，但仍绝不发键盘事件、点不掉后进入 15s 退避
        c3 = m.Cdp.__new__(m.Cdp)
        c3.call = lambda *a, **k: (_ for _ in ()).throw(AssertionError("绝不发键盘/CDP Input 事件"))
        xy_c = []
        c3._click_xy = lambda x, y: xy_c.append((x, y))
        js_c_cnt = [0]

        def fake_js_case_c(expr):
            js_c_cnt[0] += 1
            return dlg_info  # 永远点不掉

        c3.js = fake_js_case_c
        clock3 = [9000.0]
        with patch("time.sleep", return_value=None), patch("time.time", side_effect=lambda: clock3[0]), \
                patch.object(m, "log", lambda *a, **k: None):
            for _ in range(6):
                clock3[0] += 20.0
                c3.approve_cloud_confirm()
        ok("模态顽固弹窗才允许 CDP 坐标兜底", len(xy_c) >= 1 and all(p == (500, 600) for p in xy_c))
        ok("静态 JS 生成器里绝无 focus() / Input.dispatchKeyEvent",
           "focus()" not in m.Cdp._approve_click_expr("persist", True, True, True)
           and "Input.dispatchKeyEvent" not in open(m.__file__, encoding="utf-8").read().split("def approve_cloud_confirm")[-1].split("def ")[0])

        # ---------- 2. 停止标记闭环 ----------
        ok("DOUBAO_STOP_DIR 环境变量对 dbask._stop_flag 生效",
           m._stop_flag().startswith(os.path.join(tmp, "stops")))
        acp._write_stop_flag("sess-xyz")
        sp = acp._stop_flag_path("sess-xyz")
        ok("_write_stop_flag 写到 DOUBAO_STOP_DIR 下", os.path.isfile(sp) and sp.startswith(os.path.dirname(m._stop_flag())))
        acp._drop_stop_flag("sess-xyz")
        ok("_drop_stop_flag 真实存在并能删掉标记", hasattr(acp, "_drop_stop_flag") and not os.path.exists(sp))

        srv_cls = next(v for k, v in vars(acp).items()
                       if isinstance(v, type) and "stop_generation" in v.__dict__)
        srv = srv_cls.__new__(srv_cls)
        # 离线模式：绝不拉起真子进程
        with patch.object(acp.subprocess, "run", side_effect=AssertionError("离线测试不应 spawn 子进程")) as mr:
            r_off = srv.stop_generation("12345", win_key="doubao-offline")
        left_stops = [f for f in os.listdir(os.environ["DOUBAO_STOP_DIR"]) if f.endswith(".stop")] \
            if os.path.isdir(os.environ["DOUBAO_STOP_DIR"]) else []
        ok("离线模式 stop_generation 返回 True 且不拉子进程", r_off is True and not left_stops)

        # 正常模式（临时关掉 DOUBAO_OFFLINE_TEST）：子进程跑完（rc=0 或异常）都清掉没人消费的标记
        with patch.dict(os.environ, {"DOUBAO_OFFLINE_TEST": "0"}):
            ok_c = subprocess.CompletedProcess(args=[], returncode=0, stdout="ok", stderr="")
            with patch.object(acp.subprocess, "run", return_value=ok_c):
                r_norm = srv.stop_generation("12345", win_key="doubao-norm")
            with patch.object(acp.subprocess, "run", side_effect=RuntimeError("timeout")):
                r_err = srv.stop_generation("12345", win_key="doubao-norm")
        left_stops2 = [f for f in os.listdir(os.environ["DOUBAO_STOP_DIR"]) if f.endswith(".stop")] \
            if os.path.isdir(os.environ["DOUBAO_STOP_DIR"]) else []
        ok("正常模式 stop_generation 成功/异常后 finally 都清掉 .stop 且无残留",
           r_norm is True and r_err is False and left_stops2 == [])

        # ---------- 3. queue_dispatch ----------
        qd = load_mod("qd_under_test", os.path.join(TOOLS_DIR, "queue_dispatch.py"))
        rows = [
            {"title": "豆包", "workspace": r"C:\brain", "orcaSessionId": "BRAIN_SID"},
            {"title": "Home", "workspace": "豆包-手", "orcaSessionId": "HAND_SID"},
            {"title": "豆包test", "workspace": "豆包test", "orcaSessionId": "TEST_SID", "paused": True},
            {"title": "普通手", "workspace": "普通手", "orcaSessionId": "NORMAL_SID"},
        ]
        as_file = os.path.join(tmp, "agent_state.json")
        with open(as_file, "w", encoding="utf-8") as fh:
            json.dump(rows, fh, ensure_ascii=False)
        qd.SENDER = "orca_session_id:BRAIN_SID"
        sent_targets = []

        def fake_orca_send(cmd, **kw):
            sent_targets.append(cmd[3])  # cmd = [orca.exe, "agent", "send", "<target>", text, "--json"]
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout='{"requestId":"req-777"}', stderr="")

        with patch.dict(os.environ, {"AGENT_STATE_FILE": as_file}), patch.object(qd.subprocess, "run", side_effect=fake_orca_send):
            mid1, _ = qd.chat_send("豆包-手", "干活")
            mid2, out2 = qd.chat_send("豆包", "发自己")
            mid3, out3 = qd.chat_send("豆包test", "发给暂停")
            mid4, _ = qd.chat_send("普通手", "正常")
        ok("queue_dispatch #248-A：workspace=豆包-手 优先于 title=豆包（发给 HAND_SID）",
           mid1 == "chat:req-777" and sent_targets[0] == "orca_session_id:HAND_SID")
        ok("queue_dispatch 解析到大脑自己的会话时拒发", mid2 == "" and "拒发" in out2)
        ok("queue_dispatch 目标已暂停时拒发", mid3 == "" and "暂停" in out3)
        ok("queue_dispatch 正常目标发送成功", mid4 == "chat:req-777" and sent_targets[-1] == "orca_session_id:NORMAL_SID")

        # ---------- 4. agent_state 原子写与 first_seen ----------
        env_as = {
            "AGENT_STATE_OUT": os.path.join(tmp, "as_out.json"),
            "AGENT_STATE_RAW": os.path.join(tmp, "as_raw.txt"),
            "INBOX_RECEIPTS_FILE": os.path.join(tmp, "inbox_receipts.json"),
            "INBOX_RECEIPTS_STATE": os.path.join(tmp, "inbox_receipts_state.json"),
        }
        with patch.dict(os.environ, env_as):
            am = load_mod("agent_state_under_test", os.path.join(TOOLS_DIR, "agent_state.py"))
            inbox_doc = {"result": {"messages": [
                {"id": "msg_aaa", "type": "handoff", "subject": "【回执】#1254 提案交付", "from": "orca_session_id:U1"},
                {"id": "msg_bbb", "type": "handoff", "subject": "提案文件已写好", "from": "orca_session_id:U2"},
            ]}}
            with patch.object(am, "_call", return_value=inbox_doc):
                with patch("time.time", return_value=1700000000):
                    am.write_receipts("fake-orca")
                with patch("time.time", return_value=1700000100):
                    am.write_receipts("fake-orca")
            with open(env_as["INBOX_RECEIPTS_FILE"], encoding="utf-8") as fh:
                rc_doc = json.load(fh)
            ok("agent_state 回执只收含「回执」的 handoff，同时带 nums 与 items",
               rc_doc.get("nums") == ["1254"] and len(rc_doc.get("items") or []) == 1)
            ok("agent_state 同一回执 id 的 first_seen 跨次扫描保持不变（不被刷新成现在）",
               rc_doc["items"][0]["first_seen"] == 1700000000)
            leftovers = [f for f in os.listdir(tmp) if f.startswith(".as_tmp_")]
            ok("agent_state 原子写无残留 .as_tmp_ 临时文件", leftovers == [])

        # ---------- 5. approve_watch.py 外部兜底 ----------
        if "websocket" not in sys.modules:
            try:
                import websocket  # noqa: F401
            except ImportError:
                sys.modules["websocket"] = types.ModuleType("websocket")
        aw = load_mod("approve_watch_under_test", os.path.join(TOOLS_DIR, "approve_watch.py"))
        aw.LOG = os.path.join(tmp, "approve_watch.log")
        aw.PORTS = (9222,)
        aw.targets = lambda port: [{"type": "page", "url": "chrome://doubao-chat/chat/1", "webSocketDebuggerUrl": "ws://x"}]
        ev_calls = {"n": 0, "press": 0}

        def fake_eval(ws_url, expr):
            ev_calls["n"] += 1
            if expr == aw.FIND_JS:
                return json.dumps({"sig": "模态顽固", "kind": "persist", "prompt": "测试权限"}, ensure_ascii=False)
            ev_calls["press"] += 1
            return True  # 模拟点了，但下一次 FIND_JS 还在（点不掉）

        with patch.object(aw, "eval_js", side_effect=fake_eval):
            st = {}
            aw.scan(st, now=1000.0)
            p1 = ev_calls["press"]
            aw.scan(st, now=1001.0)  # 冷却中：只读 FIND_JS 查弹窗是否还在，但绝不点
            p_cool = ev_calls["press"]
            aw.scan(st, now=1002.5)  # 过 2s 退避后再试
            p2 = ev_calls["press"]
            aw.scan(st, now=1003.5)  # 进入 5s 退避：不应再点
            p3 = ev_calls["press"]
        src_aw = open(os.path.join(TOOLS_DIR, "approve_watch.py"), encoding="utf-8").read()
        ok("approve_watch 只扫模态框（无非模态 fallback、无 Input.dispatchKeyEvent、无 focus()）",
           '[role="dialog"]' in aw.FIND_JS and "fallback" not in aw.FIND_JS
           and "Input.dispatchKeyEvent" not in src_aw and "focus()" not in src_aw.split("def ")[1] + src_aw.split("def _press_js")[1].split("def log")[0])
        ok("approve_watch 冷却退避生效（冷却中零点击，退避后才重试）",
           p1 == 1 and p_cool == 1 and p2 == 2 and p3 == 2)

        # ---------- 6. 全仓编译零 SyntaxWarning + gitignore / watchdog 口径 ----------
        git_files = subprocess.run(
            ["git", "-C", REPO, "-c", "maintenance.auto=false", "ls-files", "*.py"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=dict(os.environ, GIT_OPTIONAL_LOCKS="0"),
        ).stdout.split()
        bad_compile = []
        import warnings as _w
        for rel in git_files:
            p = os.path.join(REPO, rel)
            if not os.path.isfile(p):
                continue
            with _w.catch_warnings(record=True) as wl:
                _w.simplefilter("always", SyntaxWarning)
                try:
                    compile(open(p, "rb").read(), p, "exec")
                except Exception as e:
                    bad_compile.append((rel, str(e)))
                for item in wl:
                    if issubclass(item.category, SyntaxWarning):
                        bad_compile.append((rel, str(item.message)))
        ok("全仓 git 跟踪 .py 编译零错误且零 SyntaxWarning", bad_compile == [])

        gi = open(os.path.join(REPO, ".gitignore"), encoding="utf-8").read()
        wd = open(os.path.join(REPO, "tools", "watchdog.ps1"), encoding="utf-8").read()
        ok(".gitignore 忽略 dist/ build/ *.exe（防 30MB exe 再进 git 历史）",
           all(x in gi.split() for x in ("dist/", "build/", "*.exe")))
        ok("watchdog 已去掉 worktree 脏文件误判落地（wtDirty 不再出现）且按 first_seen 判新鲜回执",
           "wtDirty" not in wd and "first_seen" in wd)

        serial_code = open(os.path.join(DOUBAO_DIR, "dbask.py"), encoding="utf-8").read()
        ok("DOUBAO_LOCAL_SERIAL=1 在未显式设 DOUBAO_EXEC_MODE（默认 local）时同样生效",
           'and (os.environ.get("DOUBAO_EXEC_MODE") or "local").strip().lower() == "local")' in serial_code)
        bd_ps = open(os.path.join(TOOLS_DIR, "bridge_doctor.ps1"), encoding="utf-8").read()
        dc_ps = open(os.path.join(TOOLS_DIR, "deploy_check.ps1"), encoding="utf-8").read()
        ok("bridge_doctor 输出 DUPLICATE_BRIDGES 且 deploy_check 用该标记判定（不受中文编码影响）",
           "DUPLICATE_BRIDGES=" in bd_ps and "DUPLICATE_BRIDGES=(" in dc_ps)

        # ---------- 7. stall_judge 按桥匹配子进程 + 目录剪枝精度 + 单实例护栏 ----------
        sj = load_mod("stall_judge_under_test", os.path.join(TOOLS_DIR, "stall_judge.py"))
        log_d = os.path.join(tmp, "doubao-bridge.log")
        log_w = os.path.join(tmp, "wb-bridge.log")
        for p in (log_d, log_w):
            open(p, "w", encoding="utf-8").write("x\n")
            old_t = time.time() - 1800
            os.utime(p, (old_t, old_t))
        with patch.object(sj, "BRIDGES", {"doubao": log_d, "wb": log_w}), \
             patch.object(sj, "stuck_children", return_value=[(999999, "dbask.py", 12.0)]):
            ba = sj.bridge_alerts()
        ok("stall_judge 按桥类型匹配子进程（只有 dbask.py 卡时不误报 wb/qw 桥）",
           [k for k, _m in ba] == ["bridge:doubao"] and sj.BRIDGE_ASK.get("doubao") == "dbask.py")

        # 构造 reports + cave2/.git 树：只有 .git/node_modules 有新文件时不能当成「项目刚有产出」
        proj = os.path.join(tmp, "proj")
        os.makedirs(os.path.join(proj, "reports", "node_modules"), exist_ok=True)
        os.makedirs(os.path.join(proj, "cave2", ".git"), exist_ok=True)
        old_file = os.path.join(proj, "reports", "old_report.md")
        open(old_file, "w", encoding="utf-8").write("old")
        old_ts = time.time() - 7200
        os.utime(old_file, (old_ts, old_ts))
        for sub in (os.path.join("reports", "node_modules", "new.js"),
                    os.path.join("cave2", ".git", "index.lock")):
            open(os.path.join(proj, sub), "w", encoding="utf-8").write("fresh")
        sj._single_instance_guard._h = getattr(sj._single_instance_guard, "_h", None)
        t_p0 = time.time()
        silent_old = sj.project_silent_min(proj)
        t_p_cost = time.time() - t_p0
        ok("stall_judge project_silent_min 原地剪枝（.git/node_modules 新文件不干扰项目静默判定）且快速",
           silent_old > 100 and t_p_cost < 3.5)
        fresh_file = os.path.join(proj, "reports", "fresh.md")
        open(fresh_file, "w", encoding="utf-8").write("fresh")
        ok("stall_judge project_silent_min 识别 reports/ 顶层新报告产出",
           sj.project_silent_min(proj) < 1.0)
        ok("stall_judge 单实例互斥锁首次调用返回 True（Windows 命名互斥体）",
           sj._single_instance_guard() is True)

        # dry-run 绕过单实例锁：即使互斥锁已被占（mock 返回 False），--dry-run 也照常执行检查
        import contextlib, io as _io
        buf = _io.StringIO()
        with patch.object(sj, "_single_instance_guard", return_value=False), \
             patch.object(sj, "bridge_alerts", return_value=[]), \
             patch.object(sj, "stall_alert", return_value=[]), \
             patch.object(sys, "argv", ["stall_judge.py", "--root", proj, "--dry-run"]), \
             contextlib.redirect_stdout(buf):
            rc_dry = sj.main()
        ok("stall_judge --dry-run 在单实例锁被占用时仍正常执行并输出 OK（不 SKIP）",
           rc_dry == 0 and "OK" in buf.getvalue() and "SKIP" not in buf.getvalue())

        # agent_adder 离线加载（__name__ != __main__ 不会启动 GUI）
        aa = load_mod("agent_adder_under_test", os.path.join(REPO, "orca", "agent_adder.py"))
        t_rh0 = time.time()
        rh_out, rh_err = aa._run_hidden(
            [sys.executable, "-c",
             "import subprocess,sys,time; subprocess.Popen([sys.executable,'-c','import time; time.sleep(30) # sleepy_marker_9281']); time.sleep(30)"],
            1.0)
        rh_cost = time.time() - t_rh0
        import psutil as _ps
        leftover_marker = [p2.info["pid"] for p2 in _ps.process_iter(["pid", "cmdline"])
                           if p2.pid != os.getpid() and any("sleepy_marker_9281" in str(a) for a in (p2.info["cmdline"] or []))]
        ok("agent_adder._run_hidden 超时在 15 秒内返回且杀掉整棵子进程树（无孤儿孙进程）",
           rh_out is None and "超时" in rh_err and rh_cost < 15.0 and leftover_marker == [])

        # stall_rows 查找顺序：tools\ 优先于 orca-env\，且只解析非 OK 行并保留完整中文首字
        fake_base = os.path.join(tmp, "fakebase")
        os.makedirs(os.path.join(fake_base, "tools"), exist_ok=True)
        os.makedirs(os.path.join(fake_base, "orca-env"), exist_ok=True)
        here_dir = os.path.join(fake_base, "orca")
        os.makedirs(here_dir, exist_ok=True)
        t_path = os.path.join(fake_base, "tools", "stall_judge.py")
        e_path = os.path.join(fake_base, "orca-env", "stall_judge.py")
        open(t_path, "w", encoding="utf-8").write("# tools version")
        open(e_path, "w", encoding="utf-8").write("# orca-env version")
        calls_seen = []
        def fake_rh(argv, timeout):
            calls_seen.append((argv[1], timeout))
            return "12-25 20:05:50  队列有 2 项「待领」\n12-25 20:05:50  OK 无新增告警\n", ""
        env_backup = os.environ.pop("STALL_JUDGE", None)
        try:
            with patch.object(aa, "HERE", here_dir), patch.object(aa, "_run_hidden", side_effect=fake_rh):
                sr = aa.stall_rows()
        finally:
            if env_backup is not None:
                os.environ["STALL_JUDGE"] = env_backup
        ok("agent_adder.stall_rows 优先选 tools\\stall_judge.py、35s 超时且正则去时间戳不切掉「队列」二字",
           calls_seen and os.path.normpath(calls_seen[0][0]) == os.path.normpath(t_path)
           and calls_seen[0][1] == 35 and sr[0]["state"] == "有 1 条提醒"
           and sr[0]["why"].startswith("队列有 2 项"))

        # task_rows：只按 TASKS 名单逐个精确查，表头/停用任务不误报，非 0 结果码报 bad
        def fake_schtasks(argv, timeout, encoding="utf-8"):
            tn = argv[argv.index("/TN") + 1]
            if tn == "OrcaBotPersona":
                return '"错误: 系统找不到指定的文件。"\n', ""  # 模拟本机没装这个任务
            header = '"HostName","TaskName","Next Run Time","Status","Logon Mode","Last Run Time","Last Result"'
            cells = ['"PC"', '"\\' + tn + '"', '"N/A"', '"Disabled"' if tn == "Cave2-QueueDispatch" else '"Ready"', '"x"', '"y"', '"0"' if tn != "Cave2-StallJudge" else '"1"']
            return header + "\n" + ",".join(cells) + "\n", ""
        with patch.object(aa, "_run_hidden", side_effect=fake_schtasks):
            tr = aa.task_rows()
        ok("agent_adder.task_rows 精确查名单：跳过表头与停用任务、捕获 StallJudge 结果码 1 报错",
           len(tr) == 1 and tr[0]["level"] == "bad" and "Cave2-StallJudge" in tr[0]["why"]
           and "QueueDispatch" not in tr[0]["why"] and "任务名" not in tr[0]["why"])

        # sync_ops_scripts.py：--check 检出 orca-env 旧副本漂移；同步后就地一致且不碰 .json 数据文件
        sync_mod = load_mod("sync_ops_scripts_under_test", os.path.join(TOOLS_DIR, "sync_ops_scripts.py"))
        dr = os.path.join(tmp, "deployroot")
        os.makedirs(os.path.join(dr, "orca-env"), exist_ok=True)
        os.makedirs(os.path.join(dr, "orca"), exist_ok=True)
        for fn in ("stall_judge.py", "agent_state.py", "queue_dispatch.py"):
            open(os.path.join(dr, "orca-env", fn), "w", encoding="utf-8", newline="\r\n").write("# stale\n")
        sentinel = os.path.join(dr, "orca-env", "senders.json")
        open(sentinel, "w", encoding="utf-8").write('{"keep": 1}')
        import contextlib as _cl
        with patch.object(sys, "argv", ["sync_ops_scripts.py", "--check", "--deploy-root", dr]), \
             _cl.redirect_stdout(_io.StringIO()):
            rc_chk_before = sync_mod.main()
        with patch.object(sys, "argv", ["sync_ops_scripts.py", "--deploy-root", dr,
                                        "--backup-root", os.path.join(tmp, "sync_bk")]), \
             _cl.redirect_stdout(_io.StringIO()):
            rc_sync = sync_mod.main()
        with patch.object(sys, "argv", ["sync_ops_scripts.py", "--check", "--deploy-root", dr]), \
             _cl.redirect_stdout(_io.StringIO()):
            rc_chk_after = sync_mod.main()
        crlf_ok = all(b"\r\n" in open(os.path.join(dr, "orca-env", fn), "rb").read()
                      for fn in ("stall_judge.py", "agent_state.py", "queue_dispatch.py"))
        ok("sync_ops_scripts 能检出漂移→就地同步→--check 全绿，保留 CRLF 且不碰 senders.json",
           rc_chk_before == 1 and rc_sync == 0 and rc_chk_after == 0 and crlf_ok
           and json.loads(open(sentinel, encoding="utf-8").read()) == {"keep": 1})

        # deploy_other_two.py：import 零副作用；--check 严格只读；未安装应用整组跳过；CRLF 与备份轮换正确
        import contextlib as _cl2
        frepo = os.path.join(tmp, "frepo")
        fdep = os.path.join(tmp, "fdeploy")
        os.makedirs(os.path.join(frepo, "bridge"), exist_ok=True)
        os.makedirs(os.path.join(frepo, "qwenwork"), exist_ok=True)
        os.makedirs(os.path.join(frepo, "workbuddy"), exist_ok=True)
        open(os.path.join(frepo, "bridge", "store.py"), "wb").write(b"# store v1\r\n")
        open(os.path.join(frepo, "bridge", "__init__.py"), "wb").write(b"")
        open(os.path.join(frepo, "qwenwork", "qw_acp.py"), "wb").write(b"# qw v1\n")
        open(os.path.join(frepo, "workbuddy", "wb_acp.py"), "wb").write(b"# wb v1\n")
        # import 本身绝不能触发任何部署（顶层无裸跑代码）
        dot2 = load_mod("deploy_other_two_under_test", os.path.join(TOOLS_DIR, "deploy_other_two.py"))
        ok("deploy_other_two 未安装 wb-agent 时 import 零副作用、目录不被创建",
           not os.path.exists(os.path.join(fdep, "wb-agent")))
        os.makedirs(os.path.join(fdep, "qw-office", "bridge"), exist_ok=True)
        open(os.path.join(fdep, "qw-office", "qw_acp.py"), "wb").write(b"# qw v1\r\n")
        open(os.path.join(fdep, "qw-office", "bridge", "store.py"), "wb").write(b"# store v1\r\n")
        open(os.path.join(fdep, "qw-office", "bridge", "__init__.py"), "wb").write(b"")
        rc_dt0 = dot2.main(["--check", "--repo-root", frepo, "--deploy-root", fdep])
        # 改仓库 store.py 制造差异：--check 必须返回 1 且不写目标文件、不产 .bak
        open(os.path.join(frepo, "bridge", "store.py"), "w", encoding="utf-8", newline="\n").write("# store v2\n")
        dst_store = os.path.join(fdep, "qw-office", "bridge", "store.py")
        before_bytes = open(dst_store, "rb").read()
        before_files = sorted(os.listdir(os.path.join(fdep, "qw-office", "bridge")))
        rc_dt1 = dot2.main(["--check", "--repo-root", frepo, "--deploy-root", fdep])
        after_bytes = open(dst_store, "rb").read()
        after_files = sorted(os.listdir(os.path.join(fdep, "qw-office", "bridge")))
        # 正式部署：CRLF 保留、新 __init__.py 补进已装应用、不产 __pycache__，随后 --check 返回 0
        rc_dt2 = dot2.main(["--repo-root", frepo, "--deploy-root", fdep])
        after_deploy_bytes = open(dst_store, "rb").read()
        rc_dt3 = dot2.main(["--check", "--repo-root", frepo, "--deploy-root", fdep])
        ok("deploy_other_two --check 严格只读（检出差异退出码 1、目标字节与目录清单零变化、不碰未装 wb）",
           rc_dt0 == 0 and rc_dt1 == 1 and before_bytes == after_bytes and before_files == after_files
           and not os.path.exists(os.path.join(fdep, "wb-agent")))
        ok("deploy_other_two 正式部署保留 CRLF、写后 --check 全绿、无 __pycache__/.bak 泄漏与 __pycache__ 生成",
           rc_dt2 == 0 and rc_dt3 == 0 and b"\r\n" in after_deploy_bytes and b"# store v2" in after_deploy_bytes
           and not os.path.exists(os.path.join(fdep, "qw-office", "bridge", "__pycache__"))
           and not [x for x in os.listdir(os.path.join(fdep, "qw-office", "bridge")) if ".tmp_deploy_" in x])

    print("-" * 60)
    print("audit-fixes 结果: %s（FAIL=%d）" % ("ALL PASS" if not FAILS else "HAS FAIL", len(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
