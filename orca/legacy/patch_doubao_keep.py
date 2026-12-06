import os
import shutil
import subprocess
import time

PATH = r"D:\Tools\orca\asar_packed\out\main\chunks\main-startup-Cwh-GDRu.js"
TS = time.strftime("%Y%m%d_%H%M%S")

text = open(PATH, "r", encoding="utf-8").read()
i = text.find("DoubaoAgentSpecOrca=")
if i < 0:
    raise SystemExit("[FAIL] 找不到 DoubaoAgentSpecOrca")
seg = text[i:i + 2500]
old = "keepsEverySession:!0"
if old not in seg:
    if "keepsEverySession:!1" in seg:
        print("[skip] 已是 keepsEverySession:!1")
    else:
        raise SystemExit("[FAIL] spec 里没有 keepsEverySession 字段")
else:
    bak = PATH + ".bak-doubao-" + TS
    if not os.path.exists(bak):
        shutil.copy2(PATH, bak)
    new_seg = seg.replace(old, "keepsEverySession:!1", 1)
    text = text[:i] + new_seg + text[i + len(seg):]
    open(PATH, "w", encoding="utf-8", newline="").write(text)
    print("[ok] doubao spec keepsEverySession -> false")

r = subprocess.run(["node", "--check", PATH], capture_output=True, text=True)
print("node --check rc=", r.returncode, r.stderr.strip()[:300])
