import sys, time, threading
sys.path.insert(0, r"D:\Tools\wb-agent")
sys.stdout.reconfigure(encoding="utf-8")
import wb_acp
srv = wb_acp.LocalAcp()
out, replies = [], []
srv.reply = lambda rid, obj: replies.append(obj)
t0 = time.time()
srv._ask("一句话回答：1+1 等于几？", True, out.append, threading.Event(), 1,
         {"settings_path": "", "cancelled": threading.Event()})
print("elapsed %.1fs reply=%s" % (time.time() - t0, replies[-1]))
print("text:", "".join(out)[:200].replace("\n", " / "))
