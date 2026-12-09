# -*- coding: utf-8 -*-
"""restore_doubao.py — 在「全新安装、没打过补丁」的 Orca 上恢复豆包智能体。

顺序就是 2026-12-05 实际跑通、12-06 合并后的那条链：
    inject_doubao.py       注入豆包条目 + 各处名单（原名 patch_orca_doubao + 三个修正脚本）
    patch_orca.py          调整豆包条目 + 渲染层补丁，并注入「可接收常驻设定」声明
                           （缺了它，带 SOUL/人设的 bot 会报「无法完成设置」而不启动）
    repack_asar.py -> fix_unpacked_header.py -> 重启 Orca

任何一步校验不过：还原备份、重启 Orca、退出 1。不留下半截状态。
"""
import json
import os
import shutil
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

PWSH = os.environ.get("PWSH") or "pwsh"
PY = sys.executable
ORCA = r"D:\Tools\orca"
RES = os.path.expandvars(r"%LOCALAPPDATA%\Programs\orca\resources")
ASAR = os.path.join(RES, "app.asar")
UNP = os.path.join(RES, "app.asar.unpacked")
UNP_OUT = os.path.join(UNP, "out")
FATAL = os.path.expandvars(r"%APPDATA%\orca\bootstrap-fatal.log")
NODE = os.environ["NODE_EXE"]
PACKED = os.path.join(ORCA, "asar_packed")
STAMP = time.strftime("%Y%m%d_%H:%M:%S")
BACK = os.path.join(ORCA, "restore-backup-" + time.strftime("%Y%m%d-%H%M%S"))

import glob
import json


def _one(pattern):
    """按通配符找带版本哈希的文件（如 main-startup-Cwh-GDRu.js），Orca 升级后名字会变。"""
    hits = [p for p in glob.glob(pattern) if ".bak-" not in os.path.basename(p)]
    if len(hits) != 1:
        say("0", "应当只有一个文件匹配 %s，实际 %d 个；解包副本可能与当前 Orca 版本不符" % (pattern, len(hits)))
        sys.exit(2)
    return hits[0]


MAIN = None  # 在前置检查里按通配符确定
EXPECTED_PACKED = {"out/preload/index.js"}       # 重打包后必须被替换的文件；另加下面按通配符找到的两个
# patch_orca.py 必须注入的这段：结构同 Orca 自带条目（QM 包装，sessionMeta 与 takesSessionMeta 并列）
GOOD_INSTR = ("instructions:QM(async({text:e})=>({sessionMeta:{doubao:{systemPrompt:e}},"
              "takesSessionMeta:()=>!0})),")
# 旧版 patch_orca.py 的错误写法（括号不成立，Orca 启动即崩）
BAD_INSTR = ("instructions:{launch:async({text:e})=>({sessionMeta:{doubao:{systemPrompt:e}}},"
             "takesSessionMeta:()=>!0})},")


def say(tag, msg):
    print("[%s] %s" % (tag, msg))
    sys.stdout.flush()


def run(label, args, timeout=300):
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    say("run", "%s  rc=%s" % (label, r.returncode))
    for line in out.splitlines()[-14:]:
        print("      " + line[:200])
    return r.returncode, out


def read(p):
    with open(p, "r", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        return fh.read()


def write(p, t):
    with open(p, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        fh.write(t)


def syntax_ok(path):
    """统一按 ESM 校验：复制成 .mjs 再 node --check（CJS 语法的文件这样也能解析）。"""
    tmp = path + ".syntaxcheck.mjs"
    shutil.copy2(path, tmp)
    try:
        r = subprocess.run([NODE, "--check", tmp], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=120)
        return r.returncode == 0, (r.stderr or "").strip()[-200:]
    finally:
        os.remove(tmp)


def fatal_count():
    try:
        return sum(1 for _ in open(FATAL, encoding="utf-8", errors="replace"))
    except OSError:
        return 0


def start_orca():
    run("重启 Orca", [PWSH, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                      os.path.join(ORCA, "restart-orca.ps1")], timeout=120)


def rollback(reason):
    say("回滚", reason)
    shutil.copy2(os.path.join(BACK, "app.asar"), ASAR)
    if os.path.isdir(UNP_OUT):
        shutil.rmtree(UNP_OUT)
    shutil.copytree(os.path.join(BACK, "unpacked_out"), UNP_OUT)
    start_orca()
    say("回滚", "已还原为原版 Orca 并重启；备份目录保留：" + BACK)
    import backups
    backups.rotate_async()
    sys.exit(1)


# ---------------------------------------------------------------- 0 前置
say("0", "时间 %s" % STAMP)
MAIN = _one(os.path.join(PACKED, "out", "main", "chunks", "main-startup-*.js"))
EXPECTED_PACKED |= {os.path.relpath(MAIN, PACKED).replace("\\", "/"),
                    os.path.relpath(_one(os.path.join(PACKED, "out", "main", "chunks", "main-lazy-misc-*.js")),
                                    PACKED).replace("\\", "/")}
if os.path.getmtime(ASAR) > os.path.getmtime(MAIN) + 60:
    say("0", "已安装的 Orca 比解包副本新（Orca 可能重装或升级过）。请删掉 %s 后重新解包再跑" % PACKED)
    sys.exit(2)
if "DoubaoAgentSpecOrca" in read(MAIN):
    say("0", "asar_packed 里已经有豆包条目，不是干净状态，停止（避免重复注入）")
    sys.exit(2)
for exe in ("doubao.exe",):
    shim = os.path.join(os.environ["APPDATA"], "npm", exe)
    if not os.path.exists(shim):
        say("0", "垫片缺失：" + shim)
        sys.exit(2)
say("0", "垫片与桥脚本就位；node = %s" % NODE)

# ---------------------------------------------------------------- 1 备份（不动任何文件）
os.makedirs(BACK)
shutil.copy2(ASAR, os.path.join(BACK, "app.asar"))
shutil.copytree(UNP_OUT, os.path.join(BACK, "unpacked_out"))
say("1", "已备份 app.asar 与 app.asar.unpacked\\out -> %s" % BACK)
import backups
backups.note(BACK, "restore-doubao", "恢复豆包之前")
# 这时的 Orca 还没有豆包，就是原版：记为「回到原版」的还原基准（Orca 升级后会自动更新）
backups.keep_original(BACK)

# ---------------------------------------------------------------- 2 关 Orca
subprocess.run([PWSH, "-NoProfile", "-Command",
                "Get-Process Orca -ErrorAction SilentlyContinue | ForEach-Object { $_.Kill() }; Start-Sleep 4; "
                "(Get-Process Orca -ErrorAction SilentlyContinue | Measure-Object).Count"],
               capture_output=True, text=True, timeout=60)
time.sleep(2)
fatal0 = fatal_count()
say("2", "Orca 已关闭；bootstrap-fatal 现有 %d 条" % fatal0)

# ---------------------------------------------------------------- 3 打补丁
t0 = time.time()
rc, _ = run("inject_doubao", [PY, os.path.join(ORCA, "inject_doubao.py"), "--packed", PACKED, "--unpacked", UNP_OUT])
if rc != 0:
    rollback("注入豆包条目时有锚点没命中（Orca 可能已改版）")
if "DoubaoAgentSpecOrca={agent:`doubao`" not in read(MAIN):
    rollback("主进程里没有注入豆包条目")

ok, err = syntax_ok(MAIN)
say("校验", "主进程 chunk（注入后）语法 %s %s" % ("通过" if ok else "失败", err))
if not ok:
    rollback("主进程 chunk 语法错误")

run("patch_orca", [PY, os.path.join(ORCA, "patch_orca.py"), "--packed-dir", PACKED])
text = read(MAIN)
text = read(MAIN)
need = ["DoubaoAgentSpecOrca={agent:`doubao`", "sbr,Tbr,Bbr,DoubaoAgentSpecOrca]", ";var Ubr=[",
        "keepsEverySession:!1", "modelDiscovery:{kind:`session`,listingNamesConfiguredModel:!1}",
        GOOD_INSTR]
missing = [n for n in need if n not in text]
ok, err = syntax_ok(MAIN)
say("校验", "主进程 chunk 最终：缺失 %s；语法 %s %s" % (missing or "无", "通过" if ok else "失败", err))
if BAD_INSTR in text:
    rollback("主进程里是旧版 patch_orca.py 的错误 instructions 写法，请用修正后的 patch_orca.py")
if missing or not ok:
    rollback("主进程 chunk 最终内容不达标")

# ---------------------------------------------------------------- 4 全面校验
bad = []
for rel in sorted(EXPECTED_PACKED):
    p = os.path.join(PACKED, rel.replace("/", os.sep))
    ok, err = syntax_ok(p)
    has = "doubao" in read(p)
    say("校验", "packed %-48s 含 doubao=%s 语法=%s" % (rel, has, "通过" if ok else "失败"))
    if not ok:
        bad.append(rel)

# unpacked：本轮改过的 js 全部做语法校验，json 做解析校验
n_js = n_json = 0
for root, _d, files in os.walk(UNP_OUT):
    for name in files:
        if ".bak" in name:
            continue
        p = os.path.join(root, name)
        if os.path.getmtime(p) < t0:
            continue
        if name.endswith(".js"):
            n_js += 1
            ok, err = syntax_ok(p)
            if not ok:
                bad.append(os.path.relpath(p, UNP_OUT))
                say("校验", "unpacked 语法失败 %s %s" % (os.path.relpath(p, UNP_OUT), err))
        elif name.endswith(".json"):
            n_json += 1
            try:
                json.loads(read(p))
            except Exception as exc:  # noqa: BLE001
                bad.append(os.path.relpath(p, UNP_OUT) + " (json)")
                say("校验", "unpacked JSON 损坏 %s %s" % (name, exc))
say("校验", "unpacked 本轮改动：js %d 个、json %d 个" % (n_js, n_json))
if n_js < 15:
    bad.append("unpacked 改动文件数异常少")
if bad:
    rollback("校验未通过：" + "; ".join(bad[:6]))

# ---------------------------------------------------------------- 5 重打包
rc, out = run("repack_asar", [PY, os.path.join(ORCA, "repack_asar.py")])
touched = {s.strip().strip("'\"") for s in out.split("[", 1)[1].split("]")[0].split(",")} if "patched bundles: [" in out else set()
say("校验", "重打包实际替换的文件：%s" % sorted(touched))
if rc != 0 or touched != EXPECTED_PACKED:
    rollback("重打包替换的文件与预期不一致")

rc, _ = run("fix_unpacked_header", [PY, os.path.join(ORCA, "fix_unpacked_header.py")])
rc, out = run("verify_asar", [PY, os.path.join(ORCA, "verify_asar.py")])
if rc != 0 or "integrity hash ok: True" not in out or "main has doubao spec: True" not in out:
    rollback("verify_asar 不通过")

# ---------------------------------------------------------------- 6 启动并观察
start_orca()
time.sleep(8)
n = 0
try:
    out = subprocess.run([PWSH, "-NoProfile", "-Command",
                          "(Get-Process Orca -ErrorAction SilentlyContinue | Measure-Object).Count"],
                         capture_output=True, text=True, timeout=60).stdout.strip()
    n = int(out or 0)
except Exception:  # noqa: BLE001
    pass
fatal1 = fatal_count()
say("6", "Orca 进程数 %d；bootstrap-fatal %d -> %d" % (n, fatal0, fatal1))
if n == 0 or fatal1 > fatal0:
    rollback("Orca 启动后没有进程或出现新的启动致命错误")

say("完成", "豆包已恢复。想撤销时在桌面工具「orca智能体增加」里点「复原」。添加前的备份：" + BACK)
backups.rotate_async()
