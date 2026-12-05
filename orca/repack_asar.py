# -*- coding: utf-8 -*-
"""repack_asar.py — 用打过补丁的 bundle 重新打包 app.asar。

- 未改动的文件直接从原 app.asar 读回（保证字节一致）
- 打过补丁的文件从 D:\\Tools\\orca\\asar_packed 读
- 重新计算每个文件的 size / offset / integrity（SHA256 整文件 + 分块）
- 原 app.asar 先备份成 app.asar.bak-doubao-<时间戳>
"""
import hashlib
import json
import os
import shutil
import struct
import sys
import time

ASAR = os.path.expandvars(r"%LOCALAPPDATA%\Programs\orca\resources\app.asar")
PATCHED_DIR = r"D:\Tools\orca\asar_packed"
STAMP = time.strftime("%Y%m%d_%H%M%S")


def read_header(path):
    with open(path, "rb") as f:
        head = f.read(16)
        v0, pickle_size, v2, json_len = struct.unpack("<4I", head)
        header_json = f.read(json_len).decode("utf-8")
        base = 8 + pickle_size
    return json.loads(header_json), base


def walk(node, prefix=""):
    for name, meta in node.get("files", {}).items():
        path = prefix + name
        if "files" in meta:
            yield from walk(meta, path + "/")
        else:
            yield path, meta


def integrity_of(data, block_size):
    blocks = []
    for i in range(0, max(len(data), 1), block_size):
        blocks.append(hashlib.sha256(data[i:i + block_size]).hexdigest())
    return {
        "algorithm": "SHA256",
        "hash": hashlib.sha256(data).hexdigest(),
        "blockSize": block_size,
        "blocks": blocks,
    }


def main():
    header, base = read_header(ASAR)
    entries = list(walk(header))
    packed = [(p, m) for p, m in entries if not m.get("unpacked")]
    print("packed files:", len(packed))

    with open(ASAR, "rb") as f:
        blobs = {}
        for p, m in packed:
            f.seek(base + int(m["offset"]))
            blobs[p] = f.read(int(m["size"]))

    patched = []
    for p, m in packed:
        cand = os.path.join(PATCHED_DIR, p.replace("/", os.sep))
        if os.path.exists(cand):
            new = open(cand, "rb").read()
            if new != blobs[p]:
                blobs[p] = new
                patched.append(p)
    print("patched bundles:", patched)

    # 重新排布 offset（保持原顺序）
    offset = 0
    new_meta = {}
    for p, m in packed:
        data = blobs[p]
        meta = dict(m)
        meta["size"] = len(data)
        meta["offset"] = str(offset)
        if "integrity" in m:
            block_size = m["integrity"].get("blockSize", 4194304)
            meta["integrity"] = integrity_of(data, block_size)
        new_meta[p] = meta
        offset += len(data)

    # 写回 header 树
    def apply(node, prefix=""):
        for name, meta in node.get("files", {}).items():
            path = prefix + name
            if "files" in meta:
                apply(meta, path + "/")
            else:
                if path in new_meta:
                    meta.update(new_meta[path])

    apply(header)

    header_json = json.dumps(header, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    json_len = len(header_json)
    # Chromium pickle：header pickle = [u32 payload_size][u32 string_len][string][pad]
    payload_size = 4 + json_len
    payload_size += (-payload_size) % 4
    header_pickle_total = 4 + payload_size

    out = ASAR + ".new"
    with open(out, "wb") as f:
        f.write(struct.pack("<II", 4, header_pickle_total))
        f.write(struct.pack("<II", payload_size, json_len))
        f.write(header_json)
        pad = payload_size - (4 + json_len)
        if pad:
            f.write(b"\0" * pad)
        for p, m in packed:
            f.write(blobs[p])

    bak = ASAR + ".bak-doubao-" + STAMP
    shutil.copy2(ASAR, bak)
    os.replace(out, ASAR)
    print("备份：", bak)
    print("新 app.asar 大小：", os.path.getsize(ASAR))
    return 0


if __name__ == "__main__":
    sys.exit(main())
