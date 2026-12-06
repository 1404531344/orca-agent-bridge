import io
import re

p = r"D:\Tools\orca\asar_packed\out\main\chunks\main-startup-Cwh-GDRu.js"
s = io.open(p, encoding="utf-8").read()

spec = "Nbr={agent:`doubao`"
assert s.count(spec) == 1, s.count(spec)
s = s.replace(spec, "DoubaoAgentSpecOrca={agent:`doubao`")

tail = "sbr,Tbr,Bbr,Nbr]"
assert s.count(tail) == 1, s.count(tail)
s = s.replace(tail, "sbr,Tbr,Bbr,DoubaoAgentSpecOrca]")

# 确保新名字在文件里只出现两次（定义 + 数组引用），没有别的同名声明
n = s.count("DoubaoAgentSpecOrca")
assert n == 2, n
assert "function Nbr(e)" in s, "原有 Nbr 函数应保留"

io.open(p, "w", encoding="utf-8", newline="").write(s)
print("renamed ok, occurrences:", n)
