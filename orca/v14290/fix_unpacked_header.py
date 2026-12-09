import hashlib
import json
import os
import shutil
import struct
import time

RES = os.path.expandvars(r"%LOCALAPPDATA%\Programs\orca\resources")
ASAR = os.path.join(RES, "app.asar")
UNP = os.path.join(RES, "app.asar.unpacked")
BLOCK = 4194304

# 本轮 + 之前会话改过的 unpacked 文件（即使长度没变，也要重算 integrity）
PATCHED = [
    r"out\shared\agent-launch\catalog\tui-agent-config.js",
    r"out\shared\agent-launch\catalog\tui-agent-display-names.js",
    r"out\shared\agent-launch\permissions\agent-chat-permission-support.js",
    r"out\shared\bots\bot-record-schemas.js",
    r"out\shared\ai-vault\contracts\ai-vault-types.js",
    r"out\main\chunks\node-daemon-startup-BgcqXEQy.js",
    r"out\main\chunks\node-workers-startup-B0w8mk0I.js",
    r"out\renderer\assets\ui-agent-config-qqQtLi2J.js",
    r"out\renderer\assets\ui-agent-display-names-Bs2CXk2U.js",
    r"out\renderer\assets\agent-catalog-CbgYZhYS.js",
    r"out\renderer\assets\code-font-smoothing-BsgZmcw4.js",
    r"out\renderer\assets\agent-session-option-launch-BRjCvlv1.js",
    r"out\renderer\assets\repo-removal-JRU9eE-a.js",
    r"out\renderer\assets\store-DKISwK6o.js",
    r"out\renderer\assets\workspace-browser-tab-presentation-ChJWytQO.js",
    r"out\renderer\assets\structured-native-chat-launch-route-dj1xsYZs.js",
    r"out\renderer\assets\agent-launch-picker-cli-model-catalog-CnS_yZh_.js",
    r"out\renderer\assets\de-CLo0KEKt.json",
    r"out\renderer\assets\es-DYJA8SkR.json",
    r"out\renderer\assets\fr-Dt51BQAU.json",
    r"out\renderer\assets\ja-CjH0PU6B.json",
    r"out\renderer\assets\ko-DwphMU3X.json",
    r"out\renderer\assets\pt-DTtfgmlf.json",
    r"out\renderer\assets\ru-CsxoaCeR.json",
    r"out\renderer\assets\tr-CZx3OrlF.json",
    r"out\renderer\assets\zh-Di8wAizX.json",
    r"out\renderer\assets\zh-Hant-C6N1Rmwk.json",
]
PATCHED = [p.replace("\\", "/") for p in PATCHED]


def integrity_of(path):
    data = open(path, "rb").read()
    blocks = [hashlib.sha256(data[i:i + BLOCK]).hexdigest() for i in range(0, len(data), BLOCK)] or [
        hashlib.sha256(b"").hexdigest()
    ]
    return {
        "algorithm": "SHA256",
        "hash": hashlib.sha256(data).hexdigest(),
        "blockSize": BLOCK,
        "blocks": blocks,
    }, len(data)


f = open(ASAR, "rb")
v0, total, payload_size, json_len = struct.unpack("<4I", f.read(16))
header = json.loads(f.read(json_len).decode("utf-8"))
base = 8 + total

# 读取所有 packed blob
blobs = {}
order = []


def walk(node, pre=""):
    for name, meta in node.get("files", {}).items():
        path = pre + name
        if "files" in meta:
            walk(meta, path + "/")
        else:
            order.append((path, meta))


walk(header)

for path, meta in order:
    if meta.get("unpacked"):
        continue
    f.seek(base + int(meta["offset"]))
    blobs[path] = f.read(int(meta["size"]))
f.close()

# 校验 integrity 算法：拿一个未改动的 packed 条目算一遍，必须与头里一致
meta_by_path = dict(order)
sample = next(p for p, m in order if not m.get("unpacked") and "integrity" in m)
calc_hash = hashlib.sha256(blobs[sample]).hexdigest()
print("sanity packed integrity:", sample, "match:", calc_hash == meta_by_path[sample]["integrity"]["hash"])

# 同步 unpacked 条目（按内容 hash 判断，已同步过就跳过，保证幂等）
changed = []
for path, meta in order:
    if not meta.get("unpacked"):
        continue
    disk = os.path.join(UNP, path.replace("/", os.sep))
    if not os.path.isfile(disk):
        continue
    integ, size = integrity_of(disk)
    if (int(meta.get("size", -1)) == size
            and meta.get("integrity", {}).get("hash") == integ["hash"]):
        continue
    old_size = meta.get("size")
    meta["size"] = size
    meta["integrity"] = integ
    changed.append((path, old_size, size))

print("updated unpacked entries:", len(changed))
for c in changed:
    print("  ", c[0], c[1], "->", c[2])

if not changed:
    print("nothing to do: unpacked 条目头信息与磁盘一致，未改动 app.asar")
    raise SystemExit(0)

# 重新计算 packed offset 并写出
off = 0
packed = []
for path, meta in order:
    if meta.get("unpacked"):
        continue
    meta["offset"] = str(off)
    meta["size"] = len(blobs[path])
    off += len(blobs[path])

header_json = json.dumps(header, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
jlen = len(header_json)
psize = 4 + jlen
psize += (-psize) % 4
htotal = 4 + psize

bak = ASAR + ".bak-doubao-" + time.strftime("%Y%m%d_%H%M%S")
shutil.copy2(ASAR, bak)
print("备份：", bak)

out = ASAR + ".new"
with open(out, "wb") as g:
    g.write(struct.pack("<II", 4, htotal))
    g.write(struct.pack("<II", psize, jlen))
    g.write(header_json)
    pad = psize - (4 + jlen)
    if pad:
        g.write(b"\0" * pad)
    for path, meta in order:
        if meta.get("unpacked"):
            continue
        g.write(blobs[path])

os.replace(out, ASAR)
print("新 app.asar 大小：", os.path.getsize(ASAR), "base:", 8 + htotal, "payload:", off)
