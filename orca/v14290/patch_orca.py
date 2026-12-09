# -*- coding: utf-8 -*-
"""patch_orca.py — 一次打完 Orca 侧所有补丁，按内容定位，不依赖文件名里的哈希。

原来的 patch_*.py 把 `main-startup-Cwh-GDRu.js`、`agent-launch-picker-...js`
这些带内容哈希的文件名写死了，Orca 一升级就全部失效。这里改成：

    在解包目录里搜特征串 → 定位文件 → 应用替换 → node --check 校验

幂等：已经打过就报 skip，不会重复写。任何一处找不到只 WARN，不整体失败
（Orca 大版本改动时，失败项就是需要重新定位的地方）。

用法：
    python patch_orca.py                          # 全量
    python patch_orca.py --packed-dir D:\\Tools\\orca\\asar_packed
    python patch_orca.py --dry-run                # 只扫描不改
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import subprocess
import sys
import time

DEFAULT_PACKED = r"D:\Tools\orca\asar_packed"
DEFAULT_UNPACKED = os.path.expandvars(
    r"%LOCALAPPDATA%\Programs\orca\resources\app.asar.unpacked"
)

DOUBAO_SPEC_MARK = "DoubaoAgentSpecOrca="
CODEBUDDY_SPEC_MARK = "agent:`codebuddy`,command:`codebuddy`"
CODEBUDDY_LEGACY_MARK = "CodeBuddy lists its models only inside a session"

DOUBAO_MODEL_OLD = "modelDiscovery:{kind:`unavailable`,reason:`豆包不提供模型列表`}"
DOUBAO_MODEL_NEW = "modelDiscovery:{kind:`session`,listingNamesConfiguredModel:!1}"
# 结构必须和 Orca 自带条目一致：QM 把 launch 包成 {eachStart, launch}；
# launch 返回的对象里 sessionMeta 与 takesSessionMeta 是并列的两个属性。
# 旧写法把 takesSessionMeta 写进了括号表达式，语法不成立（node --check 报 Unexpected token ':'）；
# 而去掉这段，带常驻设定（SOUL）的 bot 会被 Orca 判为「无法接收常驻设定」而不启动。
INSTR = ("instructions:QM(async({text:e})=>({sessionMeta:{doubao:{systemPrompt:e}},"
         "takesSessionMeta:()=>!0})),")

# unpacked renderer 补丁：(说明, old, new)
RENDERER_PATCHES = [
    ("picker 允许 doubao 进入候选名单",
     "codebuddy.jcode`.split(",
     "codebuddy.jcode.doubao`.split("),
    ("渲染层判定 doubao 走原生聊天",
     "function rr(e){return e===`claude`||e===`codex`}",
     "function rr(e){return e===`claude`||e===`codex`||e===`doubao`}"),
    ("原生聊天开关对 doubao 放行",
     "function T(e,t){let n=e?.nativeChatProviders?.[t];",
     "function T(e,t){if(t===`doubao`)return!0;let n=e?.nativeChatProviders?.[t];"),
    ("rows 强制包含 doubao",
     ("i.length===0&&a.size===0&&r.length===0&&"
      "i.push(...o.filter(t=>c(t)&&e.hostChatAnswer(t)===`yes`));"),
     ("i.length===0&&a.size===0&&r.length===0&&"
      "i.push(...o.filter(t=>c(t)&&e.hostChatAnswer(t)===`yes`));"
      "i.includes(`doubao`)||i.push(`doubao`);")),
    ("doubao 不标记为 setup 状态",
     "...!e.detectedOnHost?.includes(t)&&!tt(e.chatProgram(t))?{setup:!0}:{}",
     "...t!==`doubao`&&!e.detectedOnHost?.includes(t)&&!tt(e.chatProgram(t))?{setup:!0}:{}"),
]

report = {"ok": [], "skip": [], "warn": [], "fail": []}


def ok(msg):
    report["ok"].append(msg)
    print("  [ok]   " + msg)


def skip(msg):
    report["skip"].append(msg)
    print("  [skip] " + msg)


def warn(msg):
    report["warn"].append(msg)
    print("  [WARN] " + msg)


def fail(msg):
    report["fail"].append(msg)
    print("  [FAIL] " + msg)


def read_text(path):
    with open(path, "r", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        return fh.read()


def write_text(path, text, stamp):
    bak = path + ".bak-bridge-" + stamp
    if not os.path.exists(bak):
        with open(path, "rb") as src, open(bak, "wb") as dst:
            dst.write(src.read())
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        fh.write(text)


def node_check(path):
    node = os.environ.get("NODE_EXE") or "node"
    try:
        # 渲染层资源是 ESM，node --check 会按 .js 当 CJS 误报；
        # 复制成 .mjs 再校验，避免把好补丁回滚掉。
        import shutil as _sh, tempfile as _tf
        tmpdir = _tf.mkdtemp(prefix="orcachk_")
        tmp = os.path.join(tmpdir, "check.mjs")
        _sh.copy2(path, tmp)
        r = subprocess.run([node, "--check", tmp], capture_output=True, text=True, timeout=120)
        _sh.rmtree(tmpdir, ignore_errors=True)
        return r.returncode, (r.stderr or "").strip()[:300]
    except FileNotFoundError:
        return None, "node 不可用，跳过语法校验"
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)[:200]


def iter_js(root, prefixes):
    for dirpath, _dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root).replace("\\", "/")
        if prefixes and not any(rel == p or rel.startswith(p + "/") for p in prefixes):
            continue
        for name in filenames:
            if name.endswith(".js") and not name.endswith(".bak"):
                yield os.path.join(dirpath, name), (rel + "/" + name).lstrip("./")


def find_by_marker(root, marker, prefixes, limit=3):
    hits = []
    for path, rel in iter_js(root, prefixes):
        try:
            if os.path.getsize(path) > 40 * 1024 * 1024:
                continue
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                if marker in fh.read():
                    hits.append((path, rel))
                    if len(hits) >= limit:
                        break
        except OSError:
            continue
    return hits


def patch_doubao_spec(path, rel, stamp, dry):
    text = read_text(path)
    i = text.find(DOUBAO_SPEC_MARK)
    if i < 0:
        warn("doubao spec: 标记 %s 不在 %s" % (DOUBAO_SPEC_MARK, rel))
        return
    seg = text[i:i + 4000]
    new_seg = seg
    changed = []

    if "keepsEverySession:!0" in new_seg:
        new_seg = new_seg.replace("keepsEverySession:!0", "keepsEverySession:!1", 1)
        changed.append("keepsEverySession -> false")
    elif "keepsEverySession:!1" in new_seg:
        skip("doubao keepsEverySession 已是 false")
    else:
        warn("doubao spec 里没有 keepsEverySession 字段")

    if DOUBAO_MODEL_OLD in new_seg:
        new_seg = new_seg.replace(DOUBAO_MODEL_OLD, DOUBAO_MODEL_NEW, 1)
        changed.append("modelDiscovery -> session")
    elif "modelDiscovery:{kind:`session`" in new_seg:
        skip("doubao modelDiscovery 已是 session")
    else:
        warn("doubao spec 的 modelDiscovery 锚点没找到（大版本可能改写过）")

    if "takesSessionMeta" in new_seg:
        skip("doubao instructions 已注入")
    elif "transcriptImport:null" in new_seg:
        new_seg = new_seg.replace("transcriptImport:null", INSTR + "transcriptImport:null", 1)
        changed.append("instructions 注入")
    else:
        warn("doubao spec 里找不到 transcriptImport 锚点，instructions 未注入")

    if not changed:
        return
    if dry:
        ok("doubao spec (%s): 待改 %s" % (rel, ", ".join(changed)))
        return
    write_text(path, text[:i] + new_seg + text[i + len(seg):], stamp)
    rc, err = node_check(path)
    if rc == 0:
        ok("doubao spec (%s): %s" % (rel, ", ".join(changed)))
    else:
        fail("doubao spec 写入后语法校验失败 rc=%s %s" % (rc, err))


def patch_codebuddy_spec(path, rel, stamp, dry):
    text = read_text(path)
    i = text.find(CODEBUDDY_SPEC_MARK)
    if i < 0:
        warn("workbuddy spec: 标记 %s 不在 %s" % (CODEBUDDY_SPEC_MARK, rel))
        return
    seg = text[i:i + 2000]
    if "modelDiscovery:{kind:`session`" in seg:
        skip("workbuddy modelDiscovery 已是 session")
        return
    old = ("modelDiscovery:{kind:`unavailable`,reason:`CodeBuddy lists its models "
           "only inside a session it cannot delete`}")
    new = "modelDiscovery:{kind:`session`,listingNamesConfiguredModel:!1}"
    if old not in seg:
        warn("workbuddy spec 的 modelDiscovery 锚点没找到（大版本可能改写过）：%s" % rel)
        return
    if dry:
        ok("workbuddy spec (%s): 待改 modelDiscovery -> session" % rel)
        return
    write_text(path, text[:i] + seg.replace(old, new, 1) + text[i + len(seg):], stamp)
    rc, err = node_check(path)
    if rc == 0:
        ok("workbuddy spec (%s): modelDiscovery -> session" % rel)
    else:
        fail("workbuddy spec 写入后语法校验失败 rc=%s %s" % (rc, err))


def patch_renderer(assets, stamp, dry):
    js_files = [p for p in glob.glob(os.path.join(assets, "*.js"))
                if not p.endswith(".bak") and ".bak-" not in os.path.basename(p)]
    for desc, old, new in RENDERER_PATCHES:
        hit = None
        already = None
        for path in js_files:
            try:
                text = read_text(path)
            except OSError:
                continue
            # new 往往包含 old（追加式补丁），所以必须先判 new
            if new in text:
                already = path
                break
            if old in text:
                hit = (path, text)
                break
        if hit is None:
            if already:
                skip("%s（%s）" % (desc, os.path.basename(already)))
            else:
                warn("%s：锚点未找到" % desc)
            continue
        path, text = hit
        if dry:
            ok("%s：待改 %s" % (desc, os.path.basename(path)))
            continue
        write_text(path, text.replace(old, new, 1), stamp)
        rc, err = node_check(path)
        if rc in (0, None):
            ok("%s：%s" % (desc, os.path.basename(path)))
        else:
            fail("%s 写入后语法校验失败 rc=%s %s" % (desc, rc, err))


def patch_locales(assets, stamp, dry):
    n = 0
    for path in glob.glob(os.path.join(assets, "*.json")):
        if ".bak-" in os.path.basename(path):
            continue
        try:
            text = read_text(path)
        except OSError:
            continue
        if '"codebuddy_label"' not in text:
            continue
        import re
        new_text, cnt = re.subn(r'("codebuddy_label"\s*:\s*)"[^"]*"', r'\1"WorkBuddy"', text)
        if cnt == 0 or new_text == text:
            continue
        if dry:
            n += 1
            continue
        write_text(path, new_text, stamp)
        try:
            json.loads(new_text)
        except Exception:  # noqa: BLE001
            fail("locale %s 改坏成非法 JSON" % os.path.basename(path))
            continue
        n += 1
    if n:
        ok("locale 的 codebuddy_label 统一成 WorkBuddy（%d 个文件）" % n)
    else:
        skip("locale 里没有 codebuddy_label（或已改）")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--packed-dir", default=DEFAULT_PACKED)
    ap.add_argument("--unpacked-dir", default=DEFAULT_UNPACKED)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--json", action="store_true", help="末尾打印 JSON 报告")
    args = ap.parse_args()

    stamp = time.strftime("%Y%m%d_%H%M%S")
    assets = os.path.join(args.unpacked_dir, "out", "renderer", "assets")

    print("== packed（主进程 bundle）==")
    if not os.path.isdir(args.packed_dir):
        fail("packed 目录不存在：%s（先跑 extract_asar.py）" % args.packed_dir)
    else:
        prefixes = ["out/main", "out/shared"]
        doubao_hits = find_by_marker(args.packed_dir, DOUBAO_SPEC_MARK, prefixes)
        cb_hits = find_by_marker(args.packed_dir, CODEBUDDY_SPEC_MARK, prefixes)
        if not cb_hits:
            cb_hits = find_by_marker(args.packed_dir, CODEBUDDY_LEGACY_MARK, prefixes)
        if doubao_hits:
            for path, rel in doubao_hits[:1]:
                patch_doubao_spec(path, rel, stamp, args.dry_run)
        else:
            fail("找不到豆包 spec（%s）" % DOUBAO_SPEC_MARK)
        if cb_hits:
            for path, rel in cb_hits[:1]:
                patch_codebuddy_spec(path, rel, stamp, args.dry_run)
        else:
            warn("找不到 WorkBuddy spec（%s）" % CODEBUDDY_SPEC_MARK)

    print("== unpacked（渲染层）==")
    if not os.path.isdir(assets):
        fail("renderer assets 不存在：%s" % assets)
    else:
        patch_renderer(assets, stamp, args.dry_run)
        patch_locales(assets, stamp, args.dry_run)

    print("\n== 汇总 == ok=%d skip=%d warn=%d fail=%d"
          % (len(report["ok"]), len(report["skip"]), len(report["warn"]), len(report["fail"])))
    # 给安装器用的机器可读标记：dry-run 下 ok 就是「待改」的处数
    print("PENDING=%d" % (len(report["ok"]) if args.dry_run else 0))
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    return 1 if report["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
