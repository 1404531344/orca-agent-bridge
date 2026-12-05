import sys, os, threading, time
sys.path.insert(0, r"D:\Tools\doubao-agent")
sys.stdout.reconfigure(encoding="utf-8")
import doubao_acp

srv = doubao_acp.AcpServer.__new__(doubao_acp.AcpServer)
srv.sessions, srv.write_lock = {}, threading.Lock()
chunks = []
srv.send_chunk = lambda sid, text: (chunks.append(text), True)[1]
sess = {"cwd": r"D:\Temp\oab-review\_dbbot", "chat_id": ""}
seen = []
def on_event(ev):
    t = ev.get("type")
    seen.append(t)
    if t == "image":
        srv._emit_image("s1", sess, ev)
    elif t == "file":
        srv._emit_file("s1", ev)
t0 = time.time()
ok, ans, err = doubao_acp.run_dbask_stream(
    "画一张 128x128 的纯粉色方块图片，直接显示，不要别的文字",
    new_task=True, on_event=on_event)
print("ok=%s err=%s %.1fs answer=%r" % (ok, err, time.time() - t0, (ans or "")[:60]))
print("events:", seen)
print("chunks:", [c.strip() for c in chunks])
d = os.path.join(sess["cwd"], "images")
print("files:", os.listdir(d) if os.path.isdir(d) else "无")
