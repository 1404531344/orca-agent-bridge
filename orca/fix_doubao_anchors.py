# -*- coding: utf-8 -*-
"""补齐 patch_orca_doubao.py 在 v1.4.290 上没命中的三处锚点。"""
import io, os, shutil, time

U = os.path.expandvars(r"%LOCALAPPDATA%\Programs\orca\resources\app.asar.unpacked\out")
STAMP = time.strftime("%Y%m%d_%H%M%S")
JOBS = []

# 1) shared 显示名
JOBS.append((os.path.join(U, "shared", "agent-launch", "catalog", "tui-agent-display-names.js"),
             "codebuddy: 'CodeBuddy',",
             "codebuddy: 'CodeBuddy',\n    doubao: '豆包',"))

# 2) renderer 显示名
JOBS.append((os.path.join(U, "renderer", "assets", "tui-agent-display-names-Bs2CXk2U.js"),
             "codebuddy:`CodeBuddy`,",
             "codebuddy:`CodeBuddy`,doubao:`豆包`,"))

# 3) renderer 目录：补一段与 codebuddy 同形状的豆包条目
CB = ("{id:`codebuddy`,label:c(`auto.lib.agent.catalog.codebuddy_label`,`CodeBuddy`),"
      "cmd:`codebuddy`,homepageUrl:`https://www.codebuddy.ai/cli`},")
DB = ("{id:`doubao`,label:c(`auto.lib.agent.catalog.doubao_label`,`豆包`),"
      "cmd:`doubao`,searchAliases:[`doubao`,`豆包`],homepageUrl:`https://www.doubao.com`},")
JOBS.append((os.path.join(U, "renderer", "assets", "agent-catalog-CbgYZhYS.js"), CB, CB + DB))

fail = 0
for path, old, new in JOBS:
    if not os.path.exists(path):
        print("!! missing", path); fail += 1; continue
    t = io.open(path, encoding="utf-8", errors="replace").read()
    if new in t:
        print("[already]", os.path.basename(path)); continue
    if old not in t:
        print("!! anchor missing in", os.path.basename(path), "->", old[:60]); fail += 1; continue
    shutil.copy2(path, path + ".bak-doubao-" + STAMP)
    io.open(path, "w", encoding="utf-8", newline="").write(t.replace(old, new, 1))
    print("[ok]", os.path.basename(path))

print("failures:", fail)
