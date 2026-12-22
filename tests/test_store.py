# -*- coding: utf-8 -*-
"""tests/test_store.py — bridge/store.py 的离线测试：不连 Orca、不碰任何应用窗口。

  python tests\\test_store.py

重点验证三件旧方案做不到的事：
  1. 读-改-写在同一个事务里，多个线程 / 多个进程同时改同一个键也不丢更新（替代锁文件 + JSON）
  2. 窗口登记按 target_id 原子更新，只刷新归属时不会丢掉旧句柄
  3. 旧 JSON 只导入一次，之后不会把新数据覆盖回去；库里的内容坏了要报错，不能悄悄当成空
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from bridge.store import Store  # noqa: E402


def test_kv_roundtrip(d):
    st = Store.for_app(d, "doubao")
    assert st.get_json("missing", {}) == {}
    st.put_json("chat_sessions", {"s1": "c1", "s2": "c2"})
    assert st.get_json("chat_sessions") == {"s1": "c1", "s2": "c2"}
    st.put_json("chat_sessions", {"s1": "c1"})
    assert st.get_json("chat_sessions") == {"s1": "c1"}
    st.close()
    # 再打开还能读到，说明真的落盘了
    st2 = Store.for_app(d, "doubao")
    assert st2.get_json("chat_sessions") == {"s1": "c1"}
    st2.close()


def test_update_json_threads(d):
    st = Store.for_app(d, "doubao")

    def bump(cur):
        return (cur or 0) + 1

    def worker():
        for _ in range(50):
            st.update_json("counter", bump, default=0)

    ts = [threading.Thread(target=worker) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert st.get_json("counter") == 400, st.get_json("counter")
    st.close()


def test_update_json_processes(d):
    code = (
        "import sys; sys.path.insert(0, %r); from bridge.store import Store; "
        "st = Store(sys.argv[1], app='doubao'); "
        "[st.update_json('counter', lambda c: (c or 0) + 1, default=0) for _ in range(50)]"
    ) % ROOT
    procs = [subprocess.Popen([sys.executable, "-X", "utf8", "-c", code, os.path.join(d, "state", "doubao.sqlite3")],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
             for _ in range(4)]
    for p in procs:
        _, err = p.communicate(timeout=60)
        assert p.returncode == 0, "子进程退出码 %d：%s" % (p.returncode, err.decode("utf-8", "replace")[-400:])
    st = Store.for_app(d, "doubao")
    assert st.get_json("counter") == 200, st.get_json("counter")
    st.close()


def test_windows(d):
    st = Store.for_app(d, "doubao")
    t0 = time.time()
    st.window_upsert("T1", owner="sess-a", chat_id="c1", hwnd=111, pid=10, state="ready")
    time.sleep(0.05)
    st.window_upsert("T1", owner="sess-b", chat_id="c2", state="ready")   # 只换归属，不传 hwnd
    w = st.window_get("T1")
    assert w["owner"] == "sess-b" and w["chat_id"] == "c2"
    assert w["hwnd"] == 111 and w["pid"] == 10, w
    assert w["last_used"] >= t0
    st.window_upsert("T2", owner="sess-a", chat_id="c3", hwnd=222, pid=10)
    assert [x["target_id"] for x in st.window_find(owner="sess-a")] == ["T2"]
    assert st.window_find(owner="sess-a", min_last_used=time.time() + 5) == []
    st.window_upsert("T2", owner="sess-a", chat_id="c3", state="busy", touch=False)
    assert st.window_get("T2")["state"] == "busy"
    st.window_delete("T2")
    assert st.window_get("T2") is None
    st.close()


def test_events(d):
    st = Store.for_app(d, "doubao")
    since = time.time() - 1
    st.event("sent", chat_id="c1", chars=120)
    st.event("answered", chat_id="c1", rc=0)
    ev = st.events(since=since)
    assert [e["kind"] for e in ev] == ["answered", "sent"], ev
    assert ev[-1]["data"] == {"chars": 120}
    assert [e["kind"] for e in st.events(kind="sent")] == ["sent"]
    # 另一个应用实例的流水互不可见
    other = Store.for_app(d, "qwenwork")
    other.event("sent", chat_id="x")
    assert len(st.events(since=since)) == 2
    st.close()
    other.close()


def test_migrate_json(d):
    st = Store.for_app(d, "doubao")
    p = os.path.join(d, "bot_chats.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump({"a": "1"}, f)
    assert st.migrate_json(p, "bot_chats") is True
    assert st.get_json("bot_chats") == {"a": "1"}
    st.put_json("bot_chats", {"a": "2"})
    with open(p, "w", encoding="utf-8") as f:
        json.dump({"a": "OLD"}, f)
    assert st.migrate_json(p, "bot_chats") is False          # 已有键，不覆盖
    assert st.get_json("bot_chats") == {"a": "2"}
    assert st.migrate_json(os.path.join(d, "nope.json"), "k") is False
    st.close()


def test_corrupt_row_raises(d):
    st = Store.for_app(d, "doubao")
    db = sqlite3.connect(st.path)
    db.execute("INSERT INTO kv(key, value, updated) VALUES('bad', '{not json', 0)")
    db.commit()
    db.close()
    try:
        st.get_json("bad")
    except ValueError:
        pass
    else:
        raise AssertionError("坏内容必须抛 ValueError，不能当成默认值")
    st.close()


def main():
    tests = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for name, fn in tests:
        d = tempfile.mkdtemp(prefix="bridge-store-")
        try:
            fn(d)
            print("PASS", name)
        except Exception as e:
            failed += 1
            print("FAIL", name, "->", repr(e))
        finally:
            shutil.rmtree(d, ignore_errors=True)
    print("ALL PASS (%d)" % len(tests) if not failed else "FAILED %d/%d" % (failed, len(tests)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
