import json
import os
import re
import shutil
import time

ASSETS = os.path.expandvars(
    r"%LOCALAPPDATA%\Programs\orca\resources\app.asar.unpacked\out\renderer\assets"
)
TS = time.strftime("%Y%m%d_%H%M%S")
LOCALES = [
    "de-CLo0KEKt.json",
    "es-DYJA8SkR.json",
    "fr-Dt51BQAU.json",
    "ja-CjH0PU6B.json",
    "ko-DwphMU3X.json",
    "pt-DTtfgmlf.json",
    "ru-CsxoaCeR.json",
    "tr-CZx3OrlF.json",
    "zh-Di8wAizX.json",
    "zh-Hant-C6N1Rmwk.json",
]

for name in LOCALES:
    path = os.path.join(ASSETS, name)
    text = open(path, "r", encoding="utf-8").read()
    new, n = re.subn(r'("codebuddy_label"\s*:\s*)"[^"]*"', r'\1"WorkBuddy"', text)
    if n == 0:
        print(f"[skip] {name}: 无 codebuddy_label")
        continue
    bak = path + ".bak-workbuddy-" + TS
    if not os.path.exists(bak):
        shutil.copy2(path, bak)
    open(path, "w", encoding="utf-8", newline="").write(new)
    json.load(open(path, "r", encoding="utf-8"))  # 校验仍是合法 JSON
    print(f"[ok] {name}: {n} 处 -> WorkBuddy")
