# -*- coding: utf-8 -*-
"""repack_asar_14299.py — 把「打包工作目录」里改过的文件重新打进 app.asar。

- 没改的文件原样从旧 app.asar 读回（字节不变）
- 改过的文件从 <packed-out> 读（按 out/... 的相对路径放）
- 重新计算每个打包文件的 size / offset / integrity
- 旧包先另存一份 app.asar.orig（已有一份就不再覆盖）

用法：python repack_asar_14299.py --resources <resources 目录> --packed-out <打包工作目录>
"""
import argparse
import hashlib
import json
import os
import shutil
import struct
import sys

sys.stdout.reconfigure(encoding="utf-8")


def read_header(path):
    with open(path, "rb") as f:
        head = f.read(16)
        pickle_size = struct.unpack("<I", head[4:8])[0]
        json_len = struct.unpack("<I", head[12:16])[0]
        header = json.loads(f.read(json_len).decode("utf-8"))
    return header, 8 + pickle_size, json_len


def walk(node, prefix=""):
    for name, meta in node.get("files", {}).items():
        path = prefix + name
        if "files" in meta:
            yield from walk(meta, path + "/")
        else:
            yield path, meta


def integrity_of(data, block_size):
    return {
        "algorithm": "SHA256",
        "hash": hashlib.sha256(data).hexdigest(),
        "blockSize": block_size,
        "blocks": [hashlib.sha256(data[i:i + block_size]).hexdigest()
                   for i in range(0, max(len(data), 1), block_size)],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--resources", required=True)
    ap.add_argument("--packed-out", required=True)
    a = ap.parse_args()
    asar = os.path.join(a.resources, "app.asar")
    header, base, _ = read_header(asar)
    entries = list(walk(header))
    packed = [(p, m) for p, m in entries if not m.get("unpacked")]
    print("打包文件 %d 个，解包文件 %d 个" % (len(packed), len(entries) - len(packed)))

    with open(asar, "rb") as f:
        raw = f.read()
    blobs, patched = {}, []
    for p, m in packed:
        data = raw[base + int(m["offset"]): base + int(m["offset"]) + int(m["size"])]
        cand = os.path.join(a.packed_out, p.replace("/", os.sep))
        if os.path.isfile(cand):
            new = open(cand, "rb").read()
            if new != data:
                data = new
                patched.append(p)
        blobs[p] = data
    print("这次改动的打包文件：", patched)

    offset = 0
    new_meta = {}
    for p, m in packed:
        data = blobs[p]
        meta = dict(m)
        meta["size"] = len(data)
        meta["offset"] = str(offset)
        if "integrity" in m:
            meta["integrity"] = integrity_of(data, m["integrity"].get("blockSize", 4194304))
        new_meta[p] = meta
        offset += len(data)

    def apply(node, prefix=""):
        for name, meta in node.get("files", {}).items():
            path = prefix + name
            if "files" in meta:
                apply(meta, path + "/")
            elif path in new_meta:
                meta.update(new_meta[path])
            elif meta.get("unpacked"):
                # 解包文件：包头里记的大小和校验值要跟磁盘上的文件一致（这一版 Orca 会校验）
                fp = os.path.join(a.resources, "app.asar.unpacked", path.replace("/", os.sep))
                if os.path.isfile(fp):
                    data = open(fp, "rb").read()
                    if "integrity" in meta:
                        meta["integrity"] = integrity_of(data, meta["integrity"].get("blockSize", 4194304))
                    meta["size"] = len(data)

    apply(header)
    header_json = json.dumps(header, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    payload_size = 4 + len(header_json)
    payload_size += (-payload_size) % 4
    out = asar + ".new"
    with open(out, "wb") as f:
        f.write(struct.pack("<II", 4, 4 + payload_size))
        f.write(struct.pack("<II", payload_size, len(header_json)))
        f.write(header_json)
        pad = payload_size - (4 + len(header_json))
        if pad:
            f.write(b"\0" * pad)
        for p, _ in packed:
            f.write(blobs[p])
    orig = asar + ".orig"
    if not os.path.exists(orig):
        shutil.copy2(asar, orig)
    os.replace(out, asar)
    print("新 app.asar 大小：", os.path.getsize(asar), "（原 %d）" % len(raw))
    return 0


if __name__ == "__main__":
    sys.exit(main())
