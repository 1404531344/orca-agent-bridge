# -*- coding: utf-8 -*-
"""verify_asar_14299.py — 只读核对：app.asar 头里记的大小和校验值，与包内数据、磁盘上的解包文件是否一致。

用法：python verify_asar_14299.py --resources <resources 目录>
"""
import argparse
import hashlib
import json
import os
import struct
import sys

sys.stdout.reconfigure(encoding="utf-8")


def walk(node, prefix=""):
    for name, meta in node.get("files", {}).items():
        path = prefix + name
        if "files" in meta:
            yield from walk(meta, path + "/")
        else:
            yield path, meta


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--resources", required=True)
    a = ap.parse_args()
    asar = os.path.join(a.resources, "app.asar")
    with open(asar, "rb") as f:
        head = f.read(16)
        base = 8 + struct.unpack("<I", head[4:8])[0]
        header = json.loads(f.read(struct.unpack("<I", head[12:16])[0]).decode("utf-8"))
        f.seek(0)
        raw = f.read()
    bad = 0
    n_missing = 0
    n_packed = n_unpacked = 0
    for path, meta in walk(header):
        want = meta.get("integrity", {}).get("hash")
        if meta.get("unpacked"):
            n_unpacked += 1
            fp = os.path.join(a.resources, "app.asar.unpacked", path.replace("/", os.sep))
            if not os.path.isfile(fp):
                # 这版 Orca 的包头里列了不少磁盘上本来就没有的解包文件（原版装机后也是这样），只计数不算错
                n_missing += 1
                continue
            data = open(fp, "rb").read()
        else:
            n_packed += 1
            off = base + int(meta["offset"])
            data = raw[off:off + int(meta["size"])]
        if len(data) != int(meta["size"]) or (want and sha(data) != want):
            bad += 1
            print("不一致", path)
    print("核对 %d 个打包文件、%d 个解包文件（另有 %d 个包头里列了但磁盘上没有），大小或校验值不一致 %d 个；"
          "包大小 %d，头里记的数据总长 %d + 头 %d"
          % (n_packed, n_unpacked, n_missing, bad, len(raw), max(
              int(m["offset"]) + int(m["size"]) for _, m in walk(header) if not m.get("unpacked")), base))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
