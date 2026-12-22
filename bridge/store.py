# -*- coding: utf-8 -*-
"""bridge/store.py — 桥的统一状态存储（SQLite，一个应用实例一个库）。

为什么要有它：原来 chat_sessions.json / bot_chats.json / models.json / orca_choice.json /
dbask-sent.json / bridge_window.json 由十几个进程各自「读-改-写」，靠 WindowLock、
_TurnGate、_state_lock、with_lock、_WindowCreateLock 五种锁文件互斥；D 盘上删除还会
静默失效，于是轮番出现：锁陈旧、JSON 写坏丢键、窗口登记互相覆盖、陈旧锁删不掉空转。

SQLite 把这些交给数据库：写是原子的，多进程并发由 WAL + busy_timeout 排队，不需要
任何锁文件，也就没有「删不掉的锁」。设计见 docs/REDESIGN.md 第一步。

用法：
    from bridge.store import Store
    st = Store.for_app(r"D:\\Tools\\db\\v2", "doubao")      # 一个应用实例一个库
    chats = st.get_json("chat_sessions", {})                 # 读
    chats[sid] = chat_id
    st.put_json("chat_sessions", chats)                      # 原子写

    def bump(cur):                                           # 读-改-写放同一个事务，多进程不丢
        cur = cur or {}
        cur[sid] = chat_id
        return cur
    st.update_json("chat_sessions", bump, default={})

    st.window_upsert(target_id, owner=sid, chat_id=cid, hwnd=hwnd, pid=pid)
    st.window_find(owner=sid)                                # 这条会话名下的窗口
    st.event("sent", chat_id=cid, chars=120)                 # 只增不改的流水，排查用

约束：
- 只用标准库 sqlite3；WAL 模式，busy_timeout 10 秒，Windows 多进程可用。
- 不放业务判断（谁先谁后、忙不忙、窗口能不能收），那是调用方的事；这里只保证
  「写进去就是完整的、读出来就是最后一次写进去的」。
- 旧 JSON 用 migrate_json() 导入：只在该键还不存在时导入一次，重复调用不会覆盖新数据。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager

_SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (
    key     TEXT PRIMARY KEY,
    value   TEXT NOT NULL,
    updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS windows (
    target_id TEXT PRIMARY KEY,
    app       TEXT NOT NULL,
    owner     TEXT NOT NULL DEFAULT '',
    chat_id   TEXT NOT NULL DEFAULT '',
    hwnd      INTEGER,
    pid       INTEGER,
    state     TEXT NOT NULL DEFAULT '',
    last_used REAL NOT NULL,
    extra     TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS windows_owner ON windows(app, owner);
CREATE TABLE IF NOT EXISTS events (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      REAL NOT NULL,
    kind    TEXT NOT NULL,
    app     TEXT NOT NULL,
    chat_id TEXT NOT NULL DEFAULT '',
    data    TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
"""


def _dumps(v) -> str:
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


class Store:
    def __init__(self, path: str, app: str = ""):
        self.path = os.path.abspath(path)
        self.app = app or ""
        folder = os.path.dirname(self.path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.path, timeout=10.0, isolation_level=None,
                                   check_same_thread=False)
        self._init_schema()

    def _init_schema(self) -> None:
        """多个进程可能同时打开一个全新的库（CI 上 4 个进程几乎同一毫秒启动）：
        设 WAL / 建表要拿独占锁，撞上了就等一小段随机时间再试，最多等 10 秒。"""
        deadline = time.time() + 10.0
        attempt = 0
        while True:
            attempt += 1
            try:
                with self._lock:
                    self._db.execute("PRAGMA busy_timeout=10000")   # 先设等待，再做需要独占锁的事
                    self._db.execute("PRAGMA journal_mode=WAL")
                    self._db.executescript(_SCHEMA)
                    self._db.execute("PRAGMA synchronous=NORMAL")
                return
            except sqlite3.OperationalError as e:
                msg = str(e).lower()
                if ("locked" not in msg and "busy" not in msg) or time.time() > deadline:
                    raise
                time.sleep(0.03 + 0.07 * ((attempt * 7919) % 10) / 10.0)

    # ---- 打开方式 ----
    @classmethod
    def for_app(cls, root: str, app: str, key: str = "") -> "Store":
        """<root>/state/<app>[-<key>].sqlite3。key 是分身/实例编号，只保留安全字符。"""
        safe = re.sub(r"[^0-9A-Za-z_-]+", "", key or "")
        name = "%s%s.sqlite3" % (app, "-" + safe if safe else "")
        return cls(os.path.join(root, "state", name), app=app)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    @contextmanager
    def _tx(self):
        """BEGIN IMMEDIATE：一进来就拿写锁，别的进程在 busy_timeout 内排队等待。"""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except Exception:
                self._db.execute("ROLLBACK")
                raise
            else:
                self._db.execute("COMMIT")

    # ---- 键值：替代各种 *.json ----
    def get_json(self, key: str, default=None):
        """读不到返回 default；读到了但内容坏了就抛 ValueError，绝不悄悄当成空再写回去。"""
        with self._lock:
            row = self._db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row[0])
        except Exception as e:
            raise ValueError("状态库 %s 的键 %s 内容不是合法 JSON：%s" % (self.path, key, e)) from None

    def put_json(self, key: str, value) -> None:
        with self._tx():
            self._db.execute(
                "INSERT OR REPLACE INTO kv(key, value, updated) VALUES(?, ?, ?)",
                (key, _dumps(value), time.time()))

    def update_json(self, key: str, fn, default=None):
        """fn(cur) -> new，读-改-写在同一个事务里；多个进程同时改同一个键也不会丢更新。"""
        with self._tx():
            row = self._db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
            cur = default if row is None else json.loads(row[0])
            new = fn(cur if cur is not None else default)
            self._db.execute(
                "INSERT OR REPLACE INTO kv(key, value, updated) VALUES(?, ?, ?)",
                (key, _dumps(new), time.time()))
            return new

    def migrate_json(self, json_path: str, key: str) -> bool:
        """把旧的 JSON 文件导入一次。键已存在（或文件不存在）就什么都不做，返回 False。"""
        if self.get_json(key) is not None or not os.path.exists(json_path):
            return False
        with open(json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        self.put_json(key, data)
        return True

    # ---- 窗口登记：谁开的、归哪条会话、最后一次谁用 ----
    def window_upsert(self, target_id: str, owner: str = "", chat_id: str = "", hwnd=None,
                      pid=None, state: str = "", extra=None, touch: bool = True) -> None:
        """按 target_id 登记。hwnd/pid 传 None 表示沿用旧值（只刷新归属时不丢句柄）。"""
        now = time.time()
        extra = _dumps(extra or {})
        with self._tx():
            if not touch:
                row = self._db.execute("SELECT last_used FROM windows WHERE target_id=?",
                                       (target_id,)).fetchone()
                if row:
                    now = row[0]
            self._db.execute(
                """INSERT INTO windows(target_id, app, owner, chat_id, hwnd, pid, state, last_used, extra)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(target_id) DO UPDATE SET
                     owner     = excluded.owner,
                     chat_id   = excluded.chat_id,
                     hwnd      = COALESCE(excluded.hwnd, windows.hwnd),
                     pid       = COALESCE(excluded.pid, windows.pid),
                     state     = excluded.state,
                     last_used = excluded.last_used,
                     extra     = excluded.extra""",
                (target_id, self.app, owner, chat_id, hwnd, pid, state, now, extra))

    def window_get(self, target_id: str):
        return self._row("SELECT * FROM windows WHERE target_id=?", (target_id,))

    def window_find(self, owner: str = None, chat_id: str = None, min_last_used: float = None):
        """按归属查；min_last_used 给了就只要这个时间之后用过的（别的 bot 刚用过的窗不能收）。"""
        sql, args = "SELECT * FROM windows WHERE app=?", [self.app]
        if owner is not None:
            sql += " AND owner=?"
            args.append(owner)
        if chat_id is not None:
            sql += " AND chat_id=?"
            args.append(chat_id)
        if min_last_used is not None:
            sql += " AND last_used>=?"
            args.append(min_last_used)
        sql += " ORDER BY last_used DESC"
        with self._lock:
            return [self._dict(r) for r in self._db.execute(sql, args).fetchall()]

    def window_delete(self, target_id: str) -> None:
        with self._tx():
            self._db.execute("DELETE FROM windows WHERE target_id=?", (target_id,))

    # ---- 流水：每轮发生了什么，排查时按时间看，不再翻 bridge.log ----
    def event(self, kind: str, chat_id: str = "", **data) -> None:
        with self._tx():
            self._db.execute(
                "INSERT INTO events(ts, kind, app, chat_id, data) VALUES(?, ?, ?, ?, ?)",
                (time.time(), kind, self.app, chat_id or "", _dumps(data)))

    def events(self, since: float = None, kind: str = None, limit: int = 200):
        sql, args = "SELECT * FROM events WHERE app=?", [self.app]
        if since is not None:
            sql += " AND ts>=?"
            args.append(since)
        if kind:
            sql += " AND kind=?"
            args.append(kind)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(int(limit))
        with self._lock:
            return [self._dict(r) for r in self._db.execute(sql, args).fetchall()]

    # ---- 内部 ----
    _COLS = {
        "windows": ("target_id", "app", "owner", "chat_id", "hwnd", "pid", "state", "last_used", "extra"),
        "events": ("id", "ts", "kind", "app", "chat_id", "data"),
    }

    def _row(self, sql, args):
        with self._lock:
            r = self._db.execute(sql, args).fetchone()
        return self._dict(r) if r else None

    def _dict(self, row):
        cols = self._COLS["windows" if len(row) == 9 else "events"]
        d = dict(zip(cols, row))
        if "extra" in d:
            try:
                d["extra"] = json.loads(d["extra"] or "{}")
            except Exception:
                d["extra"] = {}
        if "data" in d:
            try:
                d["data"] = json.loads(d["data"] or "{}")
            except Exception:
                d["data"] = {}
        return d


def _cli(argv):
    """命令行看库 / 回退导出：
        python bridge\\store.py <库文件> keys                   有哪些键、最后更新时间
        python bridge\\store.py <库文件> get <键> [输出.json]    看一个键；给了文件名就写成 JSON
        python bridge\\store.py <库文件> events [条数]           最近的事件流水
    试运行期间要退回 JSON 时：get bot_chats bot_chats.json、get chat_map chat_sessions.json 放回桥的目录即可。"""
    if len(argv) < 2 or argv[1] not in ("keys", "get", "events"):
        print(__doc__.strip().splitlines()[0] if __doc__ else "bridge/store.py")
        print(_cli.__doc__)
        return 2
    st = Store(argv[0])
    if argv[1] == "keys":
        for k, upd in st._db.execute("SELECT key, updated FROM kv ORDER BY key").fetchall():
            print("%-24s 最后更新 %s" % (k, time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(upd or 0))))
    elif argv[1] == "get":
        if len(argv) < 3:
            print("要指定键名"); return 2
        text = json.dumps(st.get_json(argv[2]), ensure_ascii=False, indent=1)
        if len(argv) > 3:
            with open(argv[3], "w", encoding="utf-8") as f:
                f.write(text)
            print("已写到 " + argv[3])
        else:
            print(text)
    else:
        limit = int(argv[2]) if len(argv) > 2 else 30
        for e in st.events(limit=limit):
            print("%s  %-18s %s %s" % (time.strftime("%H:%M:%S", time.localtime(e["ts"])), e["kind"], e["chat_id"], e["data"]))
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(_cli(sys.argv[1:]))
