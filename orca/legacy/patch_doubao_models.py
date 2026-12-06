# -*- coding: utf-8 -*-
"""patch_doubao_models.py — 把豆包 spec 的 modelDiscovery 从 unavailable 改成 session，
让 Orca 的「新建 bot」里出现模型下拉（模型列表由 doubao_acp.py 的 configOptions 上报）。"""
import io
import sys

F = r"D:\Tools\orca\asar_packed\out\main\chunks\main-startup-Cwh-GDRu.js"
OLD = "modelDiscovery:{kind:`unavailable`,reason:`豆包不提供模型列表`}"
NEW = "modelDiscovery:{kind:`session`,listingNamesConfiguredModel:!1}"

data = io.open(F, encoding="utf-8").read()
if OLD not in data:
    print("anchor not found (already patched?)")
    sys.exit(0)
data = data.replace(OLD, NEW, 1)
io.open(F, "w", encoding="utf-8", newline="").write(data)
print("modelDiscovery -> session")
