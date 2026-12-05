# -*- coding: utf-8 -*-
"""patch_wb_models.py — 让 WorkBuddy(codebuddy) 在 Orca 里有模型下拉。

原来 codebuddy 规格里是：

    modelDiscovery:{kind:`unavailable`,reason:`CodeBuddy lists its models only inside a session it cannot delete`}

Orca 见到 unavailable 就完全不显示模型选择。豆包那条已经证明：改成
{kind:`session`,listingNamesConfiguredModel:!1} 之后，模型清单由桥在
session/new 的 configOptions 里上报，下拉就能用。
"""
import os
import sys

PACKED = r"D:\Tools\orca\asar_packed\out\main\chunks\main-startup-Cwh-GDRu.js"

OLD = ("modelDiscovery:{kind:`unavailable`,reason:`CodeBuddy lists its models "
       "only inside a session it cannot delete`}")
NEW = "modelDiscovery:{kind:`session`,listingNamesConfiguredModel:!1}"


def main():
    with open(PACKED, encoding="utf-8") as fh:
        txt = fh.read()
    n = txt.count(OLD)
    print("命中 %d 处" % n)
    if n == 0:
        if NEW in txt:
            print("已经打过补丁")
            return 0
        print("没找到目标串，放弃")
        return 1
    if n != 1:
        print("命中数不是 1，停下来人工确认")
        return 1
    txt = txt.replace(OLD, NEW)
    with open(PACKED, "w", encoding="utf-8", newline="") as fh:
        fh.write(txt)
    print("已改写 %s" % PACKED)
    return 0


if __name__ == "__main__":
    sys.exit(main())
