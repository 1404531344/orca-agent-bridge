import sys, py_compile
sys.stdout.reconfigure(encoding="utf-8")
for p in (r"D:\Tools\db\v2\dbask.py", r"D:\Tools\wb\wbask.py"):
    s = open(p, encoding="utf-8").read()
    old = '''                k = "%s|%sx%s|%s" % (im.get("src") or "", im.get("w"),
                                      im.get("h"), (im.get("data") or "")[:32])'''
    new = '''                # 同一张图豆包会挂两份（原图 + 预览，src 不同、字节相同），
                # 有 bytes 就按字节前缀去重，没有才退回 src。
                k = (im.get("data") or "")[:80] or (im.get("src") or "")'''
    if old in s:
        s = s.replace(old, new, 1)
        open(p, "w", encoding="utf-8", newline="\n").write(s)
        py_compile.compile(p, doraise=True)
        print("ok", p)
