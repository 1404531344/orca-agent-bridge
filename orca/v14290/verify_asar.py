import json
import os
import struct

p = os.path.expandvars(r"%LOCALAPPDATA%\Programs\orca\resources\app.asar")
f = open(p, "rb")
head = f.read(16)
v0, pickle_size, v2, json_len = struct.unpack("<4I", head)
header_json = f.read(json_len).decode("utf-8")
base = 8 + pickle_size
h = json.loads(header_json)


def walk(n, pre=""):
    for k, m in n.get("files", {}).items():
        path = pre + k
        if "files" in m:
            yield from walk(m, path + "/")
        else:
            yield path, m


e = list(walk(h))
pk = {x: m for x, m in e if not m.get("unpacked")}
print("files", len(e), "packed", len(pk), "base", base)
tot = sum(int(m["size"]) for m in pk.values())
print("sum sizes", tot, "file size", os.path.getsize(p), "expected", base + tot)


def read(path):
    f.seek(base + int(pk[path]["offset"]))
    return f.read(int(pk[path]["size"]))


pre = read("out/preload/index.js")
print("preload has doubao:", b"doubao" in pre)
main = read("out/main/chunks/main-startup-Cwh-GDRu.js")
print("main has doubao spec:", b"agent:`doubao`" in main)
print("main has 豆包:", "豆包".encode("utf-8") in main)
misc = read("out/main/chunks/main-lazy-misc-BwMIO32E.js")
print("misc has doubao:", b"`doubao`" in misc)
# 完整性抽查
import hashlib
m = pk["out/preload/index.js"]
data = read("out/preload/index.js")
print("integrity hash ok:", hashlib.sha256(data).hexdigest() == m["integrity"]["hash"])
