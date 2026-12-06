import io

p = r"D:\Tools\orca\asar_packed\out\main\chunks\main-startup-Cwh-GDRu.js"
s = io.open(p, encoding="utf-8").read()

bad = ",var Ubr=["
assert s.count(bad) == 1, s.count(bad)
s = s.replace(bad, ";var Ubr=[")

io.open(p, "w", encoding="utf-8", newline="").write(s)
print("fixed statement terminator")
