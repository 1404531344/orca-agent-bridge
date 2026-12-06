import os
import shutil
import subprocess
import time

ASSETS = os.path.expandvars(
    r"%LOCALAPPDATA%\Programs\orca\resources\app.asar.unpacked\out\renderer\assets"
)
TS = time.strftime("%Y%m%d_%H%M%S")

PATCHES = [
    # 1) picker 排序名单 Ht（= 导出 ln = catalog 的 be）必须含 doubao，否则 nt() 直接丢弃
    (
        "workspace-browser-tab-presentation-ChJWytQO.js",
        "codebuddy.jcode`.split(",
        "codebuddy.jcode.doubao`.split(",
    ),
    # 2) 渲染层 structured spec 判定 rr（= 导出 rn），决定 native-chat-route D() 是否 supported
    (
        "agent-session-option-launch-BRjCvlv1.js",
        "function rr(e){return e===`claude`||e===`codex`}",
        "function rr(e){return e===`claude`||e===`codex`||e===`doubao`}",
    ),
    # 3) 原生聊天开关 T（= 导出 t）
    (
        "structured-native-chat-launch-route-dj1xsYZs.js",
        "function T(e,t){let n=e?.nativeChatProviders?.[t];",
        "function T(e,t){if(t===`doubao`)return!0;let n=e?.nativeChatProviders?.[t];",
    ),
    # 4) rows 构建 at()：强制 doubao 进入 chat 列表，且不标记 setup
    (
        "agent-launch-picker-cli-model-catalog-CnS_yZh_.js",
        "i.length===0&&a.size===0&&r.length===0&&i.push(...o.filter(t=>c(t)&&e.hostChatAnswer(t)===`yes`));",
        "i.length===0&&a.size===0&&r.length===0&&i.push(...o.filter(t=>c(t)&&e.hostChatAnswer(t)===`yes`));"
        "i.includes(`doubao`)||i.push(`doubao`);",
    ),
    (
        "agent-launch-picker-cli-model-catalog-CnS_yZh_.js",
        "...!e.detectedOnHost?.includes(t)&&!tt(e.chatProgram(t))?{setup:!0}:{}",
        "...t!==`doubao`&&!e.detectedOnHost?.includes(t)&&!tt(e.chatProgram(t))?{setup:!0}:{}",
    ),
]

for fname, old, new in PATCHES:
    path = os.path.join(ASSETS, fname)
    text = open(path, "r", encoding="utf-8").read()
    cnt = text.count(old)
    if cnt == 0:
        if new in text:
            print(f"[skip] {fname}: 已打过补丁")
            continue
        raise SystemExit(f"[FAIL] {fname}: 找不到目标片段 -> {old[:60]}")
    if cnt > 1:
        raise SystemExit(f"[FAIL] {fname}: 目标片段出现 {cnt} 次")
    bak = path + ".bak-doubao-" + TS
    if not os.path.exists(bak):
        shutil.copy2(path, bak)
    open(path, "w", encoding="utf-8", newline="").write(text.replace(old, new))
    print(f"[ok] {fname}  ({len(old)} -> {len(new)})")

# 语法校验
for fname in sorted({p[0] for p in PATCHES}):
    path = os.path.join(ASSETS, fname)
    r = subprocess.run(["node", "--check", path], capture_output=True, text=True)
    print(f"node --check {fname}: rc={r.returncode} {r.stderr.strip()[:200]}")
