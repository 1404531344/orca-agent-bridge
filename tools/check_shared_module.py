# -*- coding: utf-8 -*-
"""tools/check_shared_module.py — 守住 bridge/orca_mail.py 这个三座桥共用的模块。

去重时最容易犯的两类错（12-23 都犯过一次）：
  1. 搬过来的函数 / 常量用到了没一起搬过来的名字 → 导入时 NameError；
  2. 常量在三份驱动里文字一字不差，但值取决于「文件在哪」（如 HERE = 本文件所在目录），
     搬过来以后三座桥都指向了 bridge\\ 目录，状态文件写错位置。

这个检查两条都查：模块级用到的名字都必须有定义；常量里不许出现 __file__ / getcwd / argv
（这类只能由各桥定义后用 configure() 注入）。

用法：python -X utf8 tools\\check_shared_module.py     （有问题返回 1）
"""
import ast, builtins, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MOD = os.path.join(ROOT, "bridge", "orca_mail.py")
INJECTED = {"LOG_TAG", "PATH_FIX_ENV", "CATALOG_CACHE", "_state_lock", "HERE", "PROMPT_DIR",
            "LOG_FILE", "SENT_LOG_FILE", "SENDER_MAP_FILE", "SHARED_SENDER_MAP"}


def main():
    src = open(MOD, encoding="utf-8").read()
    tree = ast.parse(src)
    defined = set()
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            defined.add(n.name)
        elif isinstance(n, ast.Assign):
            defined |= {x.id for x in n.targets if isinstance(x, ast.Name)}
        elif isinstance(n, ast.Import):
            defined |= {a.asname or a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            defined |= {a.asname or a.name for a in n.names}
    bad = []
    for n in tree.body:
        if not isinstance(n, ast.Assign) or not isinstance(n.targets[0], ast.Name):
            continue
        name = n.targets[0].id
        text = ast.get_source_segment(src, n)
        for x in ast.walk(n.value):
            if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Load) and x.id not in defined and not hasattr(builtins, x.id):
                bad.append("常量 %s 用到了没定义的名字 %s" % (name, x.id))
        if name in INJECTED:
            if text.split("=", 1)[1].strip() != "None":
                bad.append("%s 应由各桥 configure() 注入，这里只能是 None" % name)
        elif "__file__" in text or "getcwd" in text or "argv" in text:
            bad.append("常量 %s 的值取决于所在文件或运行环境，不能共用，应改为注入" % name)
    if bad:
        print("FAIL shared-module-check")
        for b in bad:
            print("  FAIL  " + b)
        return 1
    print("PASS shared-module-check  共用模块里 %d 个名字都有定义，没有依赖所在文件的常量" % len(defined))
    return 0


if __name__ == "__main__":
    sys.exit(main())
