# -*- coding: utf-8 -*-
"""test_state_store_mode.py — 重新设计第 1 步：打开统一存储开关后，会话映射读写走 SQLite，旧 JSON 自动迁入。

跑法：python -X utf8 doubao\\tests\\test_state_store_mode.py
"""
import importlib.util, json, os, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "doubao"))
sys.path.insert(0, ROOT)
tmp = tempfile.mkdtemp(prefix="bridge_store_mode_")
os.environ["DOUBAO_BRIDGE_LOG"] = os.path.join(tmp, "bridge.log")
os.environ["DOUBAO_WINDOW_LOCK"] = os.path.join(tmp, "window.lock")
os.environ["ORCA_SENT_LOG"] = os.path.join(tmp, "sent.jsonl")
os.environ.pop("DOUBAO_STATE_STORE", None)

spec = importlib.util.spec_from_file_location("doubao_acp_store_mode", os.path.join(ROOT, "doubao", "doubao_acp.py"))
acp = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = acp
spec.loader.exec_module(acp)

bad = []


def ok(name, cond, detail=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + ("" if cond else "  实际 %r" % (detail,)), flush=True)
    if not cond:
        bad.append(name)


# 旧的 JSON：各自带着一点数据
old_chat_map = {"sid-old": "chat-old"}
old_bot_chats = {"cwd:x": {"chat_id": "9"}}
chat_json, bot_json = os.path.join(tmp, "chat_sessions.json"), os.path.join(tmp, "bot_chats.json")
json.dump(old_chat_map, open(chat_json, "w", encoding="utf-8"))
json.dump(old_bot_chats, open(bot_json, "w", encoding="utf-8"))
acp.SESSION_MAP, acp.BOT_CHATS = chat_json, bot_json

# 开关没开：还是读 JSON
ok("开关关闭时仍读 JSON", acp._load_chat_map() == old_chat_map and acp._load_bot_chats() == old_bot_chats)

# 打开开关（用环境变量指定数据库位置）
db = os.path.join(tmp, "bridge-state.db")
os.environ["DOUBAO_STATE_STORE"] = db
ok("打开开关后拿到统一存储，数据库文件已建", acp._state_store() is not None and os.path.exists(db))
ok("第一次读就把旧的 chat_sessions.json 迁进来", acp._load_chat_map() == old_chat_map)
ok("第一次读就把旧的 bot_chats.json 迁进来", acp._load_bot_chats() == old_bot_chats)

# 改动只进数据库，不再改写 JSON
acp._save_chat_map("sid-new", "chat-new")
acp._save_bot_chats({"cwd:x": {"chat_id": "9"}, "cwd:y": {"chat_id": "10"}})
ok("会话映射写进了数据库", acp._load_chat_map().get("sid-new") == "chat-new" and acp._load_chat_map().get("sid-old") == "chat-old")
ok("bot 会话表写进了数据库", acp._load_bot_chats().get("cwd:y", {}).get("chat_id") == "10")
ok("JSON 文件没有被改写", json.load(open(chat_json, encoding="utf-8")) == old_chat_map
   and json.load(open(bot_json, encoding="utf-8")) == old_bot_chats)
import bridge.store as store
st = store.Store(db, app="test")
ok("数据库里确实是新数据", st.get_json("chat_map", {}).get("sid-new") == "chat-new" and st.get_json("bot_chats", {}).get("cwd:y", {}).get("chat_id") == "10")

# 关掉开关回到 JSON：看到的是旧数据（说明刚才确实没写 JSON）
os.environ.pop("DOUBAO_STATE_STORE")
acp._STORE = None
ok("关掉开关后回到 JSON（没有刚才写的那条）", acp._load_chat_map() == old_chat_map and "sid-new" not in acp._load_chat_map())

print("ALL PASS" if not bad else "FAILED(%d)" % len(bad))
sys.exit(1 if bad else 0)
