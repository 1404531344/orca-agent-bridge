import sys, shutil, os
sys.stdout.reconfigure(encoding="utf-8")
REPO = r"D:\Temp\oab-review"
pairs = [
    (r"D:\Tools\doubao-agent\doubao_acp.py", os.path.join(REPO, "doubao", "doubao_acp.py")),
    (r"D:\Tools\db\v2\dbask.py",              os.path.join(REPO, "doubao", "dbask.py")),
    (r"D:\Tools\wb-agent\wb_acp.py",          os.path.join(REPO, "workbuddy", "wb_acp.py")),
    (r"D:\Tools\wb\wbask.py",                 os.path.join(REPO, "workbuddy", "wbask.py")),
]
for src, dst in pairs:
    shutil.copyfile(src, dst)
    print("copied", os.path.basename(dst), os.path.getsize(dst))

doc = r"D:\doubaoWork\Orca桥接-交接文档.md"
s = open(doc, encoding="utf-8").read()
if "## 13. 2026-12-06 06:10" not in s:
    add = '''
## 13. 2026-12-06 06:10 追加：附件卡片与「只回一张图」

1) 附件卡片：`dbask.answer_files()` / `wbask.answer_files()` 抓最后一条回复里的 `a[href]`，命中 `saman_temp_file`、常见文件扩展名或带 `download` 属性才算。豆包侧由 `_emit_file` 发「（附件：名字 → 地址）」；WorkBuddy 侧并进 `_emit_media`。
2) 只回一张图：豆包画图时**正文是 0 字**，原来 `wait_answer` 只认文本非空，会一路白等到 240 秒超时。现在每 3 秒复查一次「最后一条回复里有没有图」，有就收工（实测 11–13 秒）。
3) 纯图轮不再补「继续」：否则豆包会回一段「还要什么颜色」的寒暄，把真正的产出（图）挤成第二轮答案。
4) `dbask` 的 final 为空但有图片/附件时补一句「（图片 N 张）」，避免上层报「没拿到答案」并触发重发。
5) WorkBuddy 侧用图片指纹（`src` + `data` 前缀）判断「新增」，否则上一轮的气泡里的旧图会被当成本轮产出，空等 20 秒。
6) 实测：豆包连画三次 128×128 方块（绿/蓝/黄），12–13 秒返回、PNG 落盘正确；WorkBuddy 用假 CDP 验证 4.2 秒返回并落盘。
7) 限制：只认 `<img>` 与 `a[href]`。豆包若把产物画在 canvas 或自定义卡片里，仍然抓不到。
'''
    open(doc, "w", encoding="utf-8", newline="\n").write(s.rstrip() + "\n" + add)
    print("doc appended")
