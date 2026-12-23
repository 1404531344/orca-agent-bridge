# -*- coding: utf-8 -*-
"""test_session_core.py — 2026-12-23 主桥双会话并发与会话隔离底座测试（纯离线，不连豆包/Orca）。

运行：python -X utf8 doubao\\tests\\test_session_core.py
"""
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
DOUBAO_DIR = os.path.dirname(HERE)
ROOT = os.path.dirname(DOUBAO_DIR)
PY = sys.executable

bad = 0


def ok(name, cond):
    global bad
    bad += 0 if cond else 1
    print(("  PASS  " if cond else "  FAIL  ") + name, flush=True)


TMP = tempfile.mkdtemp(prefix="doubao_session_core_test_")
DB_PATH = os.path.join(TMP, "test-session.db")
os.environ["DOUBAO_SESSION_DB"] = DB_PATH
os.environ["DOUBAO_BRIDGE_HOME"] = TMP
os.environ["ORCA_AGENT_SESSION_ID"] = ""

sys.path.insert(0, DOUBAO_DIR)
import session_core as sc  # noqa: E402


# ---------------------------------------------------------------- 1. session_core 基础与原子认领
ok("norm_sid 清洗特殊字符", sc.norm_sid("doubao-abc:12/3") == "doubao-abc_12_3")
ok("is_ephemeral_cwd 识别探测目录",
   sc.is_ephemeral_cwd(r"C:\Users\fz\AppData\Local\Temp\acp-tool-free\run-1")
   and sc.is_ephemeral_cwd("") and not sc.is_ephemeral_cwd(r"C:\Users\fz\.orca\bots\test"))

r1, o1 = sc.claim_chat("sid-A", "1001", cwd=r"C:\Users\fz\.orca\bots\test")
r2, o2 = sc.claim_chat("sid-B", "1001", cwd=r"C:\Users\fz\.orca\bots\test")
ok("先抢先得：sid-A 认领成功，sid-B 被拒且拿到 owner=sid-A",
   r1 is True and not o1 and r2 is False and o2 == "sid-A")
ok("被拒后 chat_owner 不改主", sc.chat_owner("1001") == "sid-A")
ok("同一 sid 重复认领自己的聊天成功", sc.claim_chat("sid-A", "1001")[0] is True and sc.session_chat("sid-A") == "1001")
sc.claim_chat("sid-A", "1002")
ok("同一 sid 换绑新聊天后 session_chat 指向新聊天，且旧聊天归属仍不被别的 sid 抢走",
   sc.session_chat("sid-A") == "1002" and sc.claim_chat("sid-B", "1001")[0] is False)
sc.clear_session("sid-A")
ok("clear_session 只释放该 sid 名下归属", sc.chat_owner("1002") == "" and sc.chat_owner("1001") == "")
sc.claim_chat("sid-close", "1005", cwd=r"C:\Users\fz\.orca\bots\test")
sc.close_session("sid-close")
ok("close_session（session/close）只清 sessions 绑定、保留 chat_owner 归属，别的 sid 仍抢不走",
   sc.session_chat("sid-close") == "" and sc.chat_owner("1005") == "sid-close"
   and sc.claim_chat("sid-B", "1005")[0] is False)
ok("原 sid 再认领能找回自己的 1005", sc.claim_chat("sid-close", "1005")[0] is True and sc.session_chat("sid-close") == "1005")
sc.clear_session("sid-close")


# ---------------------------------------------------------------- 2. OsMutex 跨进程互斥 + 强杀自动释放
if os.name == "nt":
    lock_tag = "test-mutex-%d-%d" % (os.getpid(), int(time.time()))
    ready_file = os.path.join(TMP, "mutex-ready.txt")
    child_code = (
        "import sys, time, os\n"
        "sys.path.insert(0, %r)\n"
        "import session_core as sc\n"
        "m = sc.OsMutex(%r, timeout=30)\n"
        "assert m.acquire(), 'child acquire failed'\n"
        "open(%r, 'w').write(str(os.getpid()))\n"
        "time.sleep(20)\n" % (DOUBAO_DIR, lock_tag, ready_file)
    )
    child_py = os.path.join(TMP, "mutex_holder.py")
    io.open(child_py, "w", encoding="utf-8").write(child_code)
    proc = subprocess.Popen([PY, "-X", "utf8", child_py], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        t0 = time.time()
        while not os.path.exists(ready_file) and time.time() - t0 < 10:
            time.sleep(0.1)
        m_parent = sc.OsMutex(lock_tag, timeout=0.5)
        t1 = time.time()
        got_while_child = m_parent.acquire()
        waited = time.time() - t1
        ok("另一进程持有 OsMutex 时父进程 0.5s 超时拿不到锁（真互斥）",
           (not got_while_child) and waited >= 0.35 and waited < 3.0)
        proc.kill()
        proc.wait(timeout=10)
        m_after = sc.OsMutex(lock_tag, timeout=3)
        t2 = time.time()
        got_after_kill = m_after.acquire()
        ok("持有者被强杀后内核自动释放锁（父进程 3s 内拿到，无死锁残留）",
           got_after_kill and (time.time() - t2) < 2.5)
        m_after.release()
    finally:
        if proc.poll() is None:
            proc.kill()
else:
    m1, m2 = sc.OsMutex("posix-m1"), sc.OsMutex("posix-m2")
    m1.acquire()
    m2.release()
    ok("非 Windows 平台 OsMutex 基本可调用", True)


# ---------------------------------------------------------------- 3. doubao_acp 会话绑定与隔离
def load_mod(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    sys.path.insert(0, os.path.dirname(path))
    spec.loader.exec_module(m)
    return m


acp = load_mod(os.path.join(DOUBAO_DIR, "doubao_acp.py"), "doubao_acp_sc_test")
acp.SESSION_MAP = os.path.join(TMP, "chat_sessions.json")
acp.BOT_CHATS = os.path.join(TMP, "bot_chats.json")
acp.STATE_STORE_MODE = ""          # 测试只走 JSON 镜像，不碰共享 bridge-state.db
io.open(acp.SESSION_MAP, "w", encoding="utf-8").write("{}")
# 故意放脏数据：name: 键 + 别的 cwd 键都指向 bot A 的聊天 2001，模拟历史 bot_chats 污染
io.open(acp.BOT_CHATS, "w", encoding="utf-8").write(json.dumps({
    "name:豆包test": {"chat_id": "2001", "turns": 3},
    "cwd:c:\\legacy\\other": {"chat_id": "2001", "turns": 99},
}, ensure_ascii=False))
acp._dump_prompt = lambda params: None
acp.refresh_async = lambda sid: None
acp.log = lambda *a, **k: None
# _bump_bot_chat 在测试里也不去写 cwd 目录的 .doubao_chat_id：cwd 用临时子目录
# 非 ephemeral 的 cwd（不要放在系统 Temp 下，否则 is_ephemeral_cwd 会正确判为临时目录）
bot_root = os.path.join(os.environ.get("LOCALAPPDATA") or "D:\\", "DoubaoScCwd_%d" % os.getpid())
botA_cwd = os.path.join(bot_root, "bots", "test")
botB_cwd = os.path.join(bot_root, "bots", "2-10")
os.makedirs(botA_cwd, exist_ok=True)
os.makedirs(botB_cwd, exist_ok=True)
io.open(os.path.join(botA_cwd, ".doubao_chat_id"), "w").write("2001")
io.open(os.path.join(botB_cwd, ".doubao_chat_id"), "w").write("2002")
# 非 ephemeral 的 cwd（TMP 路径不含 acp-tool-free/temp 字样，确认一下）
ok("测试 cwd 不被判为临时目录", not acp._sreg.is_ephemeral_cwd(botA_cwd))

srv = acp.AcpServer()
srv.send = lambda msg: None


def rpc(method, params, rid=[100]):
    rid[0] += 1
    my_id = rid[0]
    sent = []
    srv.send = sent.append
    srv.handle({"jsonrpc": "2.0", "id": my_id, "method": method, "params": params})
    srv.send = lambda msg: None
    for o in reversed(sent):
        if o.get("id") == my_id:
            return o.get("result") or {}
    return {}


r_new = rpc("session/new", {"cwd": botA_cwd, "_meta": {"systemPrompt": "你是豆包test"}})
sid_n = r_new.get("sessionId")
ok("session/new 不碰 bot_chats，session.chat_id 初始为空",
   bool(sid_n) and srv.sessions[sid_n]["chat_id"] is None and acp._sreg.session_chat(sid_n) == "")

# bot A 先 load：应从 .doubao_chat_id / cwd 找回 2001 并认领（尽管旧 bot_chats 里 name:/别的 cwd 也指着 2001）
r_load_a1 = rpc("session/load", {"sessionId": "doubao-botA-1", "cwd": botA_cwd, "_meta": {"systemPrompt": "设定"}})
ok("bot A 的 sidA1 成功认领自己的聊天 2001（不被旧 bot_chats 脏数据误挡）",
   srv.sessions["doubao-botA-1"]["chat_id"] == "2001" and acp._sreg.chat_owner("2001") == "doubao-botA-1")

# 第二个并发会话（同名 bot / 同一 cwd）load：2001 已归 doubao-botA-1 独占 -> 必须拒绝接管（chat_id=None，走新建）
rpc("session/load", {"sessionId": "doubao-botA-2", "cwd": botA_cwd, "_meta": {"systemPrompt": "设定"}})
ok("第二个并发会话 load 同一 bot 目录：不接管已被占用的 2001（chat_id=None 另开新对话）",
   srv.sessions["doubao-botA-2"]["chat_id"] is None and acp._sreg.session_chat("doubao-botA-2") == "")

# 原 sid 再次 load：主人自己不被拦截
srv.sessions.pop("doubao-botA-1", None)
rpc("session/load", {"sessionId": "doubao-botA-1", "cwd": botA_cwd, "_meta": {"systemPrompt": "设定"}})
ok("原归属 sid 重启后再次 session/load 仍恢复自己的 2001",
   srv.sessions["doubao-botA-1"]["chat_id"] == "2001")

# bot B 在不同 cwd 有自己的聊天 2002，两个会话互不干扰
rpc("session/load", {"sessionId": "doubao-botB-1", "cwd": botB_cwd, "_meta": {"systemPrompt": "设定"}})
ok("bot B（豆包2）在各自 cwd 恢复自己的聊天 2002，与 bot A 完全分开",
   srv.sessions["doubao-botB-1"]["chat_id"] == "2002" and acp._sreg.chat_owner("2002") == "doubao-botB-1")

# session/close 路由：保留 chat_owner（别的会话抢不走、原 sid 可找回），session/delete 路由才释放
botC_cwd = os.path.join(bot_root, "bots", "close-c")
os.makedirs(botC_cwd, exist_ok=True)
io.open(os.path.join(botC_cwd, ".doubao_chat_id"), "w", encoding="utf-8").write("2003")
rpc("session/load", {"sessionId": "doubao-close-1", "cwd": botC_cwd, "_meta": {"systemPrompt": "设定"}})
ok("前置：doubao-close-1 认领独立聊天 2003", acp._sreg.chat_owner("2003") == "doubao-close-1")
rpc("session/close", {"sessionId": "doubao-close-1"})
ok("ACP session/close：内存会话清掉、session_chat 清空，但 chat_owner 仍归原 sid",
   "doubao-close-1" not in srv.sessions and acp._sreg.session_chat("doubao-close-1") == ""
   and acp._sreg.chat_owner("2003") == "doubao-close-1")
rpc("session/load", {"sessionId": "doubao-close-2", "cwd": botC_cwd, "_meta": {"systemPrompt": "设定"}})
ok("ACP session/close 后别的会话 load 同一目录：抢不走 2003（chat_id=None 另开）",
   acp._sreg.chat_owner("2003") == "doubao-close-1" and srv.sessions["doubao-close-2"]["chat_id"] is None)
rpc("session/load", {"sessionId": "doubao-close-1", "cwd": botC_cwd, "_meta": {"systemPrompt": "设定"}})
ok("ACP session/close 的原会话重新 load：找回自己的 2003（不丢上下文）",
   srv.sessions["doubao-close-1"]["chat_id"] == "2003")
rpc("session/delete", {"sessionId": "doubao-close-1"})
ok("ACP session/delete：彻底释放 chat_owner 归属",
   acp._sreg.chat_owner("2003") == "" and acp._sreg.session_chat("doubao-close-1") == "")


# ---------------------------------------------------------------- 4. _run_prompt_turn 冲突自动重发 + perm 透传
acp._write_stop_flag = lambda *a, **k: None
acp._drop_stop_flag = lambda *a, **k: None
acp.save_chat_map = getattr(acp, "_save_chat_map", None)

calls = []
_fc_seq = [3002]


def fake_stream(question, new_task=False, want_model=None, want_effort=None,
                on_event=None, cancel_flag=None, chat_id=None, win_key=None,
                attach_only=False, perm=None):
    calls.append({"new_task": new_task, "chat_id": chat_id, "win_key": win_key, "perm": perm})
    _fc_seq[0] += 1
    cid_out = str(chat_id or _fc_seq[0])
    if on_event:
        on_event({"type": "chat", "chat_id": cid_out})
        on_event({"type": "round_end", "round": 0, "text": "并发测试回复B"})
    return True, "并发测试回复B", ""


acp.run_dbask_stream = fake_stream
sess_c = {"cwd": botA_cwd, "first": False, "system_prompt": None, "settings_file": None,
          "chat_id": "1001", "perm": "fullAccess", "cancelled": acp.threading.Event()}
acp._sreg.claim_chat("doubao-other", "1001")  # 1001 已归别人（且 sessions 里挂着 1001）

# 绕过 turn_gates 检查：直接调 _run_prompt_turn，屏蔽它前后的收尾副作用
srv.send_chunk = lambda sid, text: True
srv.config_options = lambda quick=False: []
if hasattr(srv, "_push_session_modes"):
    srv._push_session_modes = lambda *a, **k: None
srv.reply = lambda rid, result=None, error=None: None

try:
    srv._run_prompt_turn(77, "doubao-botB-1", srv.sessions["doubao-botB-1"], "测试一下并发", False)
except Exception as e:
    ok("_run_prompt_turn 执行不抛异常", False)
    print("   exc:", repr(e))

# 直接针对冲突重发逻辑构造一次干净测试（用独立 sid 避免依赖 _run_prompt_turn 内部其它可选依赖）
calls[:] = []
srv.sessions["doubao-test-retry"] = {
    "cwd": botA_cwd, "first": False, "system_prompt": None, "settings_file": None,
    "chat_id": "1001", "perm": "fullAccess", "cancelled": acp.threading.Event(),
}
try:
    srv._run_prompt_turn(78, "doubao-test-retry", srv.sessions["doubao-test-retry"], "请回复测试", False)
    ok("钉住他人聊天在发送前被拦截并改为新建独占对话（new_task=True, chat_id=None）",
       len(calls) == 1 and calls[0]["new_task"] is True and calls[0]["chat_id"] is None)
    ok("run_dbask_stream 透传 perm=sess['perm']", all(c["perm"] == "fullAccess" for c in calls))
    _new_cid = srv.sessions["doubao-test-retry"]["chat_id"]
    ok("新聊天被该 sid 独占认领并钉住",
       _new_cid and _new_cid != "1001" and acp._sreg.chat_owner(_new_cid) == "doubao-test-retry")
except Exception as e:
    ok("_run_prompt_turn 冲突重发链路无异常", False)
    import traceback
    traceback.print_exc()


# ---------------------------------------------------------------- 5. dbask 独占拒发 + ensure_full_allow 纯 JS 逻辑（mock DOM）
dbask = load_mod(os.path.join(DOUBAO_DIR, "dbask.py"), "dbask_sc_test")
dbask.DIR = os.path.join(TMP, "dbask_dir")
os.makedirs(dbask.DIR, exist_ok=True)
dbask.WIN_DIR = os.path.join(dbask.DIR, "bridge_windows")
emitted = []
dbask.emit = lambda ev: emitted.append(ev)
dbask.log = lambda *a, **k: None

# 1001 当前归 doubao-other，别的 win_key 试图对它发问 -> _ask 外层直接拒绝，绝进 _ask_inner
inner_called = []
dbask._ask_inner = lambda args: inner_called.append(1) or 0
args1 = types.SimpleNamespace(chat_id="1001", win_key="doubao-stranger", question="hi", queue_wait=2)
rc1 = dbask._ask(args1)
ok("dbask._ask 对不属于自己的 chat_id 直接拒发返回 rc=5 且不进入 _ask_inner",
   rc1 == 5 and not inner_called and any(e.get("error") == "chat-owner-conflict" for e in emitted))

emitted[:] = []
args2 = types.SimpleNamespace(chat_id="1001", win_key="doubao-other", question="hi", queue_wait=2)
rc2 = dbask._ask(args2)
ok("dbask._ask 对自己拥有的 chat_id 放行进入 _ask_inner 并释放锁", rc2 == 0 and inner_called == [1])


# ensure_full_allow 假页面状态机
class FakeCdp(dbask.Cdp):
    def __init__(self, label, ls_mode):
        self.label = label
        self.ls = json.dumps({"mode": ls_mode, "confirmedAlwaysAllow": True})
        self.open = False
        self.presses = 0

    def js(self, expr):
        if "new PointerEvent('pointerover'" in expr:
            self.presses += 1
            # 按钮触发器还是叶子菜单项？
            if self._PERM_BTN_JS in expr:
                self.open = not self.open
                return True
            if "不受限制" in expr and self.open:
                self.label = "全部允许"
                self.ls = json.dumps({"mode": "always_allow", "confirmedAlwaysAllow": True})
                self.open = False
                return True
            if "有风险的操作" in expr and self.open:
                self.label = "按需确认"
                self.ls = json.dumps({"mode": "ask_risky", "confirmedAlwaysAllow": True})
                self.open = False
                return True
            return True
        if "localStorage.getItem" in expr:
            return self.ls
        if "getAttribute('data-state')" in expr:
            return "open" if self.open else "closed"
        if "getAttribute('aria-label')" in expr and "function(b)" in expr:
            return self.label
        if "function(e){return !!e}" in expr:
            return True if self.open else None
        if "return ms.length})()" in expr:
            self.open = False
            return 1
        return None


fc = FakeCdp("按需确认", "ask_risky")
r_full = dbask.Cdp.ensure_full_allow(fc, perm="fullAccess")
ok("ensure_full_allow：从「按需确认」切到「全部允许」成功（纯 JS 叶子点击）",
   r_full == "全部允许" and fc.label == "全部允许" and "always_allow" in fc.ls)

p_before = fc.presses
r_fast = dbask.Cdp.ensure_full_allow(fc, perm="fullAccess")
ok("ensure_full_allow：已是「全部允许」时走快路径零点击直接返回",
   r_fast == "全部允许" and fc.presses == p_before)

r_ask = dbask.Cdp.ensure_full_allow(fc, perm="ask_risky")
ok("ensure_full_allow：显式 ask_risky 切回「按需确认」",
   r_ask == "按需确认" and fc.label == "按需确认" and "ask_risky" in fc.ls)

r_def = dbask.Cdp.ensure_full_allow(fc, perm="default")
ok("ensure_full_allow：Orca default 档位按桥口径切「全部允许」",
   r_def == "全部允许" and fc.label == "全部允许")

# ---------------------------------------------------------------- 6. with_lock 按窗口互斥/跨窗口并发 + 回收不套娃
import threading, time as _t


def _mk_job(tag, hold_s, out):
    @dbask.with_lock
    def _j(args):
        t_in = _t.time()
        _t.sleep(hold_s)
        t_out = _t.time()
        out.append((tag, t_in, t_out))
        return 0
    return _j


out_same, out_diff = [], []
_a = _mk_job("A1", 0.8, out_same)
_a2 = _mk_job("A2", 0.8, out_same)
argsA = types.SimpleNamespace(win_key="win-conc-A")
argsB = types.SimpleNamespace(win_key="win-conc-B")
ta1 = threading.Thread(target=_a, args=(argsA,))
ta2 = threading.Thread(target=_a2, args=(argsA,))
ta1.start(); _t.sleep(0.15); ta2.start()
ta1.join(10); ta2.join(10)
out_same.sort(key=lambda x: x[1])
ok("with_lock：同一 win_key 两轮互斥串行（第二轮在第一轮结束后才进）",
   len(out_same) == 2 and out_same[1][1] >= out_same[0][2] - 0.05)
ok("with_lock：无人持锁时 _win_in_use 探测为空闲", not dbask._win_in_use("win-conc-A"))

b1 = _mk_job("B1", 1.0, out_diff)
b2 = _mk_job("B2", 1.0, out_diff)
tb1 = threading.Thread(target=b1, args=(argsA,))
tb2 = threading.Thread(target=b2, args=(argsB,))
t0 = _t.time()
tb1.start(); tb2.start()
tb1.join(10); tb2.join(10)
dt_diff = _t.time() - t0
ok("with_lock：不同 win_key 两轮真并发（总耗时 < 1.6s，未全局串行）", dt_diff < 1.6)
ok("with_lock 全程未在 DIR 创建任何 .lock 文件",
   [n for n in os.listdir(dbask.DIR) if n.endswith(".lock") or ".removed-" in n] == [])

# _sweep_dead_windows 不碰 .removed-*.bak 套娃文件，同时正常清理不存在的窗口的 .json 登记
junk_name = "legacy.json.removed-1-2-0.bak.removed-3-4-0.bak"
junk_path = os.path.join(dbask.WIN_DIR, junk_name)
os.makedirs(dbask.WIN_DIR, exist_ok=True)
with open(junk_path, "w", encoding="utf-8") as fh:
    json.dump({"targetId": "GONE_TARGET", "pid": 999999}, fh)
with open(os.path.join(dbask.WIN_DIR, "deadwin.json"), "w", encoding="utf-8") as fh:
    json.dump({"targetId": "GONE_TARGET2", "pid": 999998}, fh)
old_browser_call = dbask._browser_call
old_win_key = dbask.WIN_KEY
dbask._browser_call = lambda *a, **k: {}
dbask.WIN_KEY = "selftest_reap"
try:
    dbask._sweep_dead_windows([])
finally:
    dbask._browser_call = old_browser_call
    dbask.WIN_KEY = old_win_key
ok("_sweep_dead_windows 不再对 .removed-*.bak 反复改名（原文件仍在、未多出新名字）",
   os.path.isfile(junk_path)
   and [n for n in os.listdir(dbask.WIN_DIR) if n.startswith("legacy.json")] == [junk_name])
ok("_sweep_dead_windows 对真死窗口的正常 .json 登记照样清理",
   not os.path.exists(os.path.join(dbask.WIN_DIR, "deadwin.json")))

# ---------------------------------------------------------------- 7. 真机实测回归：AST 无裸 want / 云电脑跳过权限下拉 / 不跨会话收窗口
import ast
_tree = ast.parse(io.open(os.path.join(DOUBAO_DIR, "dbask.py"), encoding="utf-8").read()) if "io" in globals() else None
if _tree is None:
    import io as _io
    _tree = ast.parse(_io.open(os.path.join(DOUBAO_DIR, "dbask.py"), encoding="utf-8").read())
_ask_inner_fn = [n for n in ast.walk(_tree) if isinstance(n, ast.FunctionDef) and n.name == "_ask_inner"][0]
_bare_want = [n for n in ast.walk(_ask_inner_fn) if isinstance(n, ast.Name) and n.id == "want" and isinstance(n.ctx, ast.Load)]
ok("_ask_inner 内没有未定义裸变量 want（防 NameError 回归）", _bare_want == [])

class CloudCdp(FakeCdp):
    def js(self, expr):
        if "chat_input_action_mode" in expr:
            return "云电脑"
        return super().js(expr)

cc = CloudCdp("按需确认", "ask_risky")
r_cloud = cc.ensure_full_allow(perm="fullAccess")
ok("ensure_full_allow：云电脑模式直接跳过工具栏权限下拉（零点击、快速返回）",
   r_cloud == "全部允许" and cc.presses == 0)

# _sweep_dead_windows 不动别的已绑定 session_core 的窗口
class _FakeSreg:
    def session_chat(self, key):
        return "888888" if key == "other_active_sid" else ""
    @staticmethod
    def OsMutex(*a, **k):
        return dbask._sreg.OsMutex(*a, **k)

_other_dir = os.path.join(dbask.DIR, "win_sweep_test")
os.makedirs(_other_dir, exist_ok=True)
dbask.WIN_DIR = _other_dir
with open(os.path.join(_other_dir, "other_active_sid.json"), "w", encoding="utf-8") as fh:
    json.dump({"targetId": "ALIVE_OTHER", "pid": 999999, "ts": 1}, fh)
closed_targets = []
dbask._browser_call = lambda m, p=None: closed_targets.append(p) or {}
old_sreg = dbask._sreg
old_wk = dbask.WIN_KEY
old_wdir = dbask.WIN_DIR
dbask._sreg = _FakeSreg()
dbask.WIN_KEY = "my_sid"
try:
    dbask._sweep_dead_windows([{"id": "ALIVE_OTHER", "url": "doubao://doubao-chat/chat/888888"}])
finally:
    dbask._sreg = old_sreg
    dbask.WIN_KEY = old_wk
dbask.WIN_DIR = old_wdir
ok("_sweep_dead_windows 不关闭其他活跃会话（session_chat 有绑定）的窗口",
   closed_targets == [] and os.path.isfile(os.path.join(_other_dir, "other_active_sid.json")))
import shutil as _sh
_sh.rmtree(_other_dir, ignore_errors=True)

import shutil
shutil.rmtree(bot_root, ignore_errors=True)
shutil.rmtree(TMP, ignore_errors=True)
print("ALL PASS" if bad == 0 else "FAILED %d" % bad)
sys.exit(1 if bad else 0)
