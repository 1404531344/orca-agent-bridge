import sys, time, subprocess, json, os, glob
sys.path.insert(0, r"D:\Tools\db\v2")
import dbask
c = dbask.Cdp()
# 1) 制造一份「别人的草稿」
c.clear_editor()
c.call("Input.insertText", {"text": "DRAFT-TEST 这是一段不该丢的草稿 abc"})
time.sleep(0.5)
print("draft now =", repr(c.draft()[:50]))
# 2) 正常发一句
p = subprocess.run([sys.executable, r"D:\Tools\db\v2\dbask.py", "只回复两个字：ok", "--timeout", "90", "--idle", "8"],
                   capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
print("rc=", p.returncode)
print("--- stdout tail ---"); print((p.stdout or "")[-600:])
print("--- stderr tail ---"); print((p.stderr or "")[-900:])
print("drafts:", [os.path.basename(x) for x in glob.glob(r"D:\Tools\db\v2\drafts\*.txt")][-3:])