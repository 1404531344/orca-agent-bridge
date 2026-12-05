import sys, py_compile, re
sys.stdout.reconfigure(encoding="utf-8")

def patch(path, call_expr):
    s = open(path, encoding="utf-8").read()
    old = "            return %s or []" % call_expr
    new = ('            out, seen = [], set()\n'
           '            for im in (%s or []):\n'
           '                k = "%s|%sx%s|%s" % (im.get("src") or "", im.get("w"),\n'
           '                                       im.get("h"), (im.get("data") or "")[:32])\n'
           '                if k in seen:\n'
           '                    continue\n'
           '                seen.add(k)\n'
           '                out.append(im)\n'
           '            return out' % (call_expr, "%s", "%s", "%s", "%s"))
    if old in s:
        s = s.replace(old, new, 1)
        open(path, "w", encoding="utf-8", newline="\n").write(s)
        py_compile.compile(path, doraise=True)
        return "patched " + path
    return "skip " + path

# 两处调用写法不同，直接按各自原文替换
p1 = r"D:\Tools\db\v2\dbask.py"
s = open(p1, encoding="utf-8").read()
old1 = '            return self.js(self._IMGS_JS % (self._AFTER_LAST_BUBBLE % (SEL_BUBBLE, SEL_ANSWER))) or []'
new1 = ('            out, seen = [], set()\n'
        '            for im in (self.js(self._IMGS_JS % (self._AFTER_LAST_BUBBLE % (SEL_BUBBLE, SEL_ANSWER))) or []):\n'
        '                k = "%s|%sx%s|%s" % (im.get("src") or "", im.get("w"),\n'
        '                                      im.get("h"), (im.get("data") or "")[:32])\n'
        '                if k in seen:\n'
        '                    continue\n'
        '                seen.add(k)\n'
        '                out.append(im)\n'
        '            return out')
if old1 in s:
    s = s.replace(old1, new1, 1)
    open(p1, "w", encoding="utf-8", newline="\n").write(s)
    py_compile.compile(p1, doraise=True)
    print("dbask dedupe ok")

p2 = r"D:\Tools\wb\wbask.py"
s2 = open(p2, encoding="utf-8").read()
old2 = '            return self.js(self._IMGS_JS % SEL_ASSISTANT) or []'
new2 = ('            out, seen = [], set()\n'
        '            for im in (self.js(self._IMGS_JS % SEL_ASSISTANT) or []):\n'
        '                k = "%s|%sx%s|%s" % (im.get("src") or "", im.get("w"),\n'
        '                                      im.get("h"), (im.get("data") or "")[:32])\n'
        '                if k in seen:\n'
        '                    continue\n'
        '                seen.add(k)\n'
        '                out.append(im)\n'
        '            return out')
if old2 in s2:
    s2 = s2.replace(old2, new2, 1)
    open(p2, "w", encoding="utf-8", newline="\n").write(s2)
    py_compile.compile(p2, doraise=True)
    print("wbask dedupe ok")
