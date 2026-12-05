# -*- coding: utf-8 -*-
"""extract_asar.py — 把 app.asar 里的文件解到工作目录，供 patch_orca.py 改。

不需要 npx / @electron/asar：这里是按 asar 自己的 header 结构手解的。

    python extract_asar.py                 # 解到 D:\\Tools\\orca\\asar_packed
    python extract_asar.py --only out/main # 只解某个前缀（快）
    python extract_asar.py --out E:\\tmp\\packed
"""
from __future__ import annotations

import argparse
import json
import os
import struct
import sys

DEFAULT_ASAR = os.path.expandvars(r"%LOCALAPPDATA%\Programs\orca\resources\app.asar")
DEFAULT_OUT = r"D:\Tools\orca\asar_packed"


def read_header(fh):
    fh.seek(0)
    _v1, pickle_size, _v3, json_len = struct.unpack("<4I", fh.read(16))
    header = json.loads(fh.read(json_len).decode("utf-8"))
    base = 8 + pickle_size
    return header, base


def walk(node, prefix=""):
    for name, meta in node.get("files", {}).items():
        path = prefix + name
        if "files" in meta:
            yield from walk(meta, path + "/")
        else:
            yield path, meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--asar", default=DEFAULT_ASAR)
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--only", action="append", default=[],
                    help="只解指定前缀，可重复，如 --only out/main")
    args = ap.parse_args()

    if not os.path.isfile(args.asar):
        print("[FAIL] 找不到 %s" % args.asar)
        return 2

    with open(args.asar, "rb") as fh:
        header, base = read_header(fh)
        entries = [(p, m) for p, m in walk(header) if not m.get("unpacked")]
        targets = [p for p, _ in entries]
        if args.only:
            targets = [p for p in targets
                       if any(p == o or p.startswith(o.rstrip("/") + "/") for o in args.only)]

        n = 0
        for p, meta in entries:
            if p not in targets:
                continue
            fh.seek(base + int(meta["offset"]))
            data = fh.read(int(meta["size"]))
            dst = os.path.join(args.out, p.replace("/", os.sep))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "wb") as out:
                out.write(data)
            n += 1

    print("[ok] 解出 %d 个文件 -> %s" % (n, args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
