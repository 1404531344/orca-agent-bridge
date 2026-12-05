import os
import shutil
import subprocess
import time

PATH = r"D:\Tools\orca\asar_packed\out\main\chunks\main-startup-Cwh-GDRu.js"
TS = time.strftime("%Y%m%d_%H%M%S")

OLD = ("modelDiscovery:{kind:`unavailable`,reason:`豆包不提供模型列表`},"
       "transcriptImport:null")
NEW = ("modelDiscovery:{kind:`unavailable`,reason:`豆包不提供模型列表`},"
       "instructions:{launch:async({text:e})=>({sessionMeta:{doubao:{systemPrompt:e}},"
       "takesSessionMeta:()=>!0})},"
       "transcriptImport:null")

text = open(PATH, "r", encoding="utf-8").read()
cnt = text.count(OLD)
print("occurrences:", cnt)
if cnt == 0:
    if "takesSessionMeta:()=>!0})}" in text and "doubao:{systemPrompt" in text:
        print("[skip] 已打过补丁")
    else:
        raise SystemExit("[FAIL] 找不到目标片段")
else:
    if cnt > 1:
        raise SystemExit("[FAIL] 片段出现多次")
    bak = PATH + ".bak-doubao-" + TS
    if not os.path.exists(bak):
        shutil.copy2(PATH, bak)
    open(PATH, "w", encoding="utf-8", newline="").write(text.replace(OLD, NEW))
    print("[ok] main-startup doubao spec 已加 instructions")

r = subprocess.run(["node", "--check", PATH], capture_output=True, text=True)
print("node --check rc=", r.returncode, r.stderr.strip()[:300])
