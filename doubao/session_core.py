# -*- coding: utf-8 -*-
r"""session_core.py — 豆包桥多会话并发与绑定的统一底座（2026-12-23 重新设计）。

老桥「两个会话一起跑就出问题」的四个根因，都在这里收口：

  1. 会话抢聊天：不同 Orca 会话（同名 bot 新开、`acp-tool-free` 探测会话、`session/load`
     按 cwd 兜底）会复用同一个 `chat_id`。两个会话各开窗口却指向同一条豆包聊天，
     互相读对方的回答、互相覆盖输入框。
     -> 现在每个 `chat_id` 有唯一归属 `sid`（SQLite 事务原子认领，一旦归属永不改主）；
        每个 `sid` 有自己的当前 `chat_id`，别的 `sid` 不能绑走。

  2. 锁各管各的：锁文件按 Orca 的 `win_key` 分，两个 `win_key` 一旦指向同一聊天就能同时打字。
     -> `OsMutex` 基于 Win32 命名互斥体（内核在进程退出/被杀时自动释放，绝不残留死锁），
        按 `chat-<chat_id>` 加锁：同一条豆包聊天同一时刻最多一轮在跑。

  3. 执行模式与权限切换卡死：豆包 12-22 更新后「本地电脑」同账号单会话独占，且权限按钮
     在离屏窗口里 `visibility:hidden`，鼠标坐标点击/旧选择器失效。
     -> 默认有云电脑走「云电脑 + 全部允许」（纯 JS 合成事件切换权限，不等窗口可见）；
        留本地电脑时不加整轮串行锁（默认），遇「请稍后再试」按 5/15/30s 退避重试。

  4. 状态目录分裂：`doubao_acp.py` 在 `D:\Tools\doubao-agent`，`dbask.py` 在 `D:\Tools\db\v2`，
     会话映射跟着 `doubao_acp.py` 走，取字与窗口锁跟着 `dbask.py` 走。
     -> 统一注册库为 `DOUBAO_SESSION_DB` / `DOUBAO_BRIDGE_HOME`（桥拉起 `dbask` 时注入环境变量）；
        单独运行 `dbask.py` 时若找到 `..\..\doubao-agent\doubao_acp.py` 也自动落到同一个库。

本模块只做纯标准库操作（sqlite3 / ctypes / os），不 import 桥或 dbask，避免循环依赖。
单元测试通过环境变量 `DOUBAO_SESSION_DB` 指向临时文件隔离。
"""
from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import threading
import time

_SAFE_RE = re.compile(r"[^A-Za-z0-9_-]")


def bridge_home() -> str:
    """统一状态根目录：DOUBAO_BRIDGE_HOME 优先；否则回退主桥目录（dbask 在 db\\v2 单独跑也同库）。"""
    h = (os.environ.get("DOUBAO_BRIDGE_HOME") or "").strip()
    if h:
        return os.path.abspath(h)
    here = os.path.dirname(os.path.abspath(__file__))
    cand = os.path.normpath(os.path.join(here, "..", "..", "doubao-agent"))
    if os.path.isfile(os.path.join(cand, "doubao_acp.py")):
        return cand
    return here


def norm_sid(sid) -> str:
    """Orca 的 sessionId 与 --win-key 归一成同一个字符串（dbask 的 win_key 就是这么洗的）。"""
    return _SAFE_RE.sub("_", str(sid or ""))


def lock_file_path(name: str) -> str:
    d = os.path.join(bridge_home(), "locks")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    return os.path.join(d, _SAFE_RE.sub("_", name or "default") + ".lock")


def is_ephemeral_cwd(cwd) -> bool:
    """Orca 临时探测 / 冒烟测试的目录（`acp-tool-free\\run-*`、`\\temp\\` 等）不能认领 bot 的聊天。"""
    low = str(cwd or "").strip().lower().replace("/", "\\")
    if not low:
        return True
    return ("\\acp-tool-free\\" in low or "\\temp\\" in low
            or "\\tmp\\" in low or "_tmp_" in low)


def _home_tag() -> str:
    return hashlib.md5(bridge_home().lower().encode("utf-8")).hexdigest()[:8]


class OsMutex:
    """跨进程互斥锁（Win32 命名互斥体；非 Windows 退化为 flock）。

    用法：
        with OsMutex("chat-123", timeout=900, on_wait=fn) as m:
            ...   # m.locked 为 True 才代表拿到锁；超时会抛 TimeoutError
    进程崩溃或被 kill 时由内核释放，不存在「死锁文件删不掉」的老问题。
    """

    def __init__(self, name, timeout=900.0, poll=0.3, on_wait=None):
        self.name = str(name or "default")
        self.timeout = float(timeout)
        self.poll = float(poll)
        self.on_wait = on_wait
        self._handle = None
        self._fp = None
        self.locked = False

    def _mutex_name(self) -> str:
        # 锁名只由调用方给的完整名字决定，不受 DOUBAO_BRIDGE_HOME 影响：
        # 否则 dbask 在 D:\Tools\db\v2 单独跑、桥在 D:\Tools\doubao-agent 跑时，两边算出不同的锁名。
        # 调用方若需要按桥隔离（如 local-computer 本地电脑配额），把 home 摘要拼进 self.name 即可。
        tag = hashlib.md5(self.name.encode("utf-8")).hexdigest()[:24]
        return r"Local\DoubaoBridge_%s" % tag

    def acquire(self) -> bool:
        if self.locked:
            return True
        t0 = time.time()
        last_note = 0.0
        if os.name == "nt":
            import ctypes
            k32 = ctypes.windll.kernel32
            k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
            k32.CreateMutexW.restype = ctypes.c_void_p
            k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            k32.WaitForSingleObject.restype = ctypes.c_uint
            k32.ReleaseMutex.argtypes = [ctypes.c_void_p]
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            h = k32.CreateMutexW(None, False, self._mutex_name())
            if not h:
                # 极端情况下建不了命名互斥体：退化为直接放行，别把人卡死
                return True
            while True:
                r = k32.WaitForSingleObject(h, 200)
                if r in (0, 0x80):          # WAIT_OBJECT_0 / WAIT_ABANDONED
                    self._handle = h
                    self.locked = True
                    return True
                dt = time.time() - t0
                if self.timeout >= 0 and dt >= self.timeout:
                    k32.CloseHandle(h)
                    return False
                now = dt
                if self.on_wait and (last_note == 0 or now - last_note >= 10):
                    last_note = now
                    try:
                        self.on_wait(now)
                    except Exception:
                        pass
        else:
            import fcntl
            fp = open(lock_file_path("mutex-" + hashlib.md5(self.name.encode()).hexdigest()), "a+")
            while True:
                try:
                    fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self._fp = fp
                    self.locked = True
                    return True
                except OSError:
                    pass
                dt = time.time() - t0
                if self.timeout >= 0 and dt >= self.timeout:
                    fp.close()
                    return False
                time.sleep(min(self.poll, 1.0))
        return False

    def release(self):
        if self._handle:
            try:
                import ctypes
                k32 = ctypes.windll.kernel32
                k32.ReleaseMutex.argtypes = [ctypes.c_void_p]
                k32.CloseHandle.argtypes = [ctypes.c_void_p]
                k32.ReleaseMutex(ctypes.c_void_p(self._handle))
                k32.CloseHandle(ctypes.c_void_p(self._handle))
            except Exception:
                pass
            self._handle = None
        if self._fp:
            try:
                import fcntl
                fcntl.flock(self._fp.fileno(), fcntl.LOCK_UN)
                self._fp.close()
            except Exception:
                pass
            self._fp = None
        self.locked = False

    def __enter__(self):
        if not self.acquire():
            raise TimeoutError("等锁超时：%s" % self.name)
        return self

    def __exit__(self, *exc):
        self.release()
        return False


def _db_path() -> str:
    p = (os.environ.get("DOUBAO_SESSION_DB") or "").strip()
    if p:
        return p
    return os.path.join(bridge_home(), "session-registry.db")


_SCHEMA_LOCK = threading.Lock()
_SCHEMA_READY = set()


def _init_schema(con, key):
    """每进程每个库路径只初始化一次表结构（以前每次查询都跑 5 条建表 DDL，高频调用白抢写锁）。"""
    with _SCHEMA_LOCK:
        if key in _SCHEMA_READY:
            return
        try:
            con.execute("PRAGMA journal_mode=WAL")
        except sqlite3.DatabaseError:
            pass
        con.execute(
            "CREATE TABLE IF NOT EXISTS sessions ("
            " sid TEXT PRIMARY KEY,"
            " chat_id TEXT NOT NULL DEFAULT '',"
            " bot_name TEXT NOT NULL DEFAULT '',"
            " bot_key TEXT NOT NULL DEFAULT '',"
            " cwd TEXT NOT NULL DEFAULT '',"
            " perm TEXT NOT NULL DEFAULT '',"
            " updated REAL NOT NULL)")
        con.execute(
            "CREATE TABLE IF NOT EXISTS chat_owner ("
            " chat_id TEXT PRIMARY KEY,"
            " sid TEXT NOT NULL,"
            " ts REAL NOT NULL)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_chat_owner_sid ON chat_owner(sid)")
        con.execute(
            "CREATE TABLE IF NOT EXISTS events ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " ts REAL NOT NULL,"
            " kind TEXT NOT NULL,"
            " sid TEXT NOT NULL,"
            " chat_id TEXT NOT NULL,"
            " detail TEXT NOT NULL)")
        try:
            # 事件流水只保留 14 天，避免长期运行越积越多
            con.execute("DELETE FROM events WHERE ts < ?", (time.time() - 14 * 86400,))
        except Exception:
            pass
        _SCHEMA_READY.add(key)


def _conn():
    path = _db_path()
    key = os.path.abspath(path)
    d = os.path.dirname(key)
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    con = sqlite3.connect(path, timeout=20, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=20000")
    _init_schema(con, key)
    return con


def _log_event(con, kind, sid="", chat_id="", detail=""):
    try:
        con.execute("INSERT INTO events(ts, kind, sid, chat_id, detail) VALUES(?,?,?,?,?)",
                    (time.time(), str(kind)[:40], norm_sid(sid), str(chat_id or ""), str(detail or "")[:400]))
    except Exception:
        pass


def chat_owner(chat_id) -> str:
    """这条豆包聊天归哪个 sid 所有；没人认领返回 ''。"""
    cid = str(chat_id or "").strip()
    if not cid:
        return ""
    con = _conn()
    try:
        row = con.execute("SELECT sid FROM chat_owner WHERE chat_id=?", (cid,)).fetchone()
        return row["sid"] if row else ""
    finally:
        con.close()


def session_chat(sid) -> str:
    """这个 sid 当前钉住的豆包聊天；没有返回 ''。"""
    s = norm_sid(sid)
    if not s:
        return ""
    con = _conn()
    try:
        row = con.execute("SELECT chat_id FROM sessions WHERE sid=?", (s,)).fetchone()
        return (row["chat_id"] or "") if row else ""
    finally:
        con.close()


def get_session(sid) -> dict:
    s = norm_sid(sid)
    if not s:
        return {}
    con = _conn()
    try:
        row = con.execute("SELECT * FROM sessions WHERE sid=?", (s,)).fetchone()
        return dict(row) if row else {}
    finally:
        con.close()


def claim_chat(sid, chat_id, bot_name=None, cwd=None, perm=None) -> tuple:
    """原子认领一条豆包聊天给 sid。返回 (是否成功, 占用它的别的 sid)。

    - chat_id 还没主，或本来就属于这个 sid：认领成功，并设为该 sid 的当前聊天。
    - chat_id 已经属于别的 sid：失败，绝不改主（`chat_owner` 一旦写下就不改归属）。
    """
    s = norm_sid(sid)
    cid = str(chat_id or "").strip()
    if not s or not cid:
        return False, ""
    now = time.time()
    con = _conn()
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT sid FROM chat_owner WHERE chat_id=?", (cid,)).fetchone()
        if row and row["sid"] != s:
            con.execute("ROLLBACK")
            _log_event_quiet(s, cid, "claim-denied", "owner=%s" % row["sid"])
            return False, row["sid"]
        old = con.execute("SELECT chat_id FROM sessions WHERE sid=?", (s,)).fetchone()
        old_cid = (old["chat_id"] or "") if old else ""
        con.execute("INSERT OR REPLACE INTO chat_owner(chat_id, sid, ts) VALUES(?,?,?)",
                    (cid, s, now))
        # 会话行只更新本次给到的字段，chat_id 更新为刚认领的这条
        cur = con.execute("SELECT bot_name, bot_key, cwd, perm FROM sessions WHERE sid=?", (s,)).fetchone()
        bn = bot_name if bot_name is not None else (cur["bot_name"] if cur else "")
        bk = cur["bot_key"] if cur else ""
        cw = cwd if cwd is not None else (cur["cwd"] if cur else "")
        pm = perm if perm is not None else (cur["perm"] if cur else "")
        con.execute(
            "INSERT OR REPLACE INTO sessions(sid, chat_id, bot_name, bot_key, cwd, perm, updated)"
            " VALUES(?,?,?,?,?,?,?)", (s, cid, bn or "", bk or "", cw or "", pm or "", now))
        if old_cid != cid:
            _log_event(con, "claim-chat", s, cid, "old=%s" % old_cid)
        con.execute("COMMIT")
        return True, ""
    except Exception as e:
        try:
            con.execute("ROLLBACK")
        except Exception:
            pass
        # 数据库不可用时放行（返回 True），避免把聊天卡死；日志由调用方记
        return True, "db-error:%r" % e
    finally:
        con.close()


def _log_event_quiet(sid, cid, kind, detail):
    con = _conn()
    try:
        _log_event(con, kind, sid, cid, detail)
    finally:
        con.close()


def bind_meta(sid, bot_name=None, bot_key=None, cwd=None, perm=None) -> dict:
    """只登记会话元信息（名字、提示词指纹、cwd、权限模式），不碰 chat_id。"""
    s = norm_sid(sid)
    if not s:
        return {}
    now = time.time()
    con = _conn()
    try:
        cur = con.execute("SELECT * FROM sessions WHERE sid=?", (s,)).fetchone()
        d = dict(cur) if cur else {}
        d["sid"] = s
        if bot_name is not None:
            d["bot_name"] = bot_name
        if bot_key is not None:
            d["bot_key"] = bot_key
        if cwd is not None:
            d["cwd"] = cwd
        if perm is not None:
            d["perm"] = perm
        for k in ("chat_id", "bot_name", "bot_key", "cwd", "perm"):
            d.setdefault(k, "")
        d["updated"] = now
        con.execute(
            "INSERT OR REPLACE INTO sessions(sid, chat_id, bot_name, bot_key, cwd, perm, updated)"
            " VALUES(?,?,?,?,?,?,?)",
            (s, d["chat_id"], d["bot_name"], d["bot_key"], d["cwd"], d["perm"], now))
        return d
    finally:
        con.close()


def close_session(sid) -> None:
    """关闭会话连接（session/close）：只清 sessions 当前绑定行，保留 chat_owner 独占归属。

    避免只是关一次会话连接，聊天归属就被别的会话抢走、原会话回来 load 时被迫另开新聊天丢上下文；
    只有显式 session/delete（clear_session）才真正释放聊天归属。
    """
    s = norm_sid(sid)
    if not s:
        return
    con = _conn()
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM sessions WHERE sid=?", (s,))
        _log_event(con, "close-session", s, "", "")
        con.execute("COMMIT")
    except Exception:
        try:
            con.execute("ROLLBACK")
        except Exception:
            pass
    finally:
        con.close()


def clear_session(sid) -> None:
    """删掉一个 Orca 会话的绑定（session/delete），释放它名下的 chat 归属。"""
    s = norm_sid(sid)
    if not s:
        return
    con = _conn()
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM sessions WHERE sid=?", (s,))
        con.execute("DELETE FROM chat_owner WHERE sid=?", (s,))
        _log_event(con, "clear-session", s, "", "")
        con.execute("COMMIT")
    except Exception:
        try:
            con.execute("ROLLBACK")
        except Exception:
            pass
    finally:
        con.close()


def owner_map() -> dict:
    """{chat_id: sid}，诊断与 doctor 用。"""
    con = _conn()
    try:
        return {r["chat_id"]: r["sid"] for r in con.execute("SELECT chat_id, sid FROM chat_owner").fetchall()}
    finally:
        con.close()
