# -*- coding: utf-8 -*-
"""patch_orca_doubao.py — 给 Orca 加上「豆包」智能体（原生聊天 / ACP）。

改两类文件：
  1) app.asar.unpacked 下的源码与渲染层资源（直接改，先备份）
  2) app.asar 里打包的 bundle（先改 D:\\Tools\\orca\\asar_packed 里的解包副本，
     再由 repack_asar.py 重新打包）

幂等：已经打过补丁的锚点会被跳过。
"""
import os
import re
import shutil
import sys
import time

UNPACKED = os.path.expandvars(r"%LOCALAPPDATA%\Programs\orca\resources\app.asar.unpacked\out")
PACKED = r"D:\Tools\orca\asar_packed"
ICON_URI = open(r"D:\Tools\doubao-agent\doubao_icon_datauri.txt", encoding="utf-8").read().strip()
STAMP = time.strftime("%Y%m%d_%H%M%S")

# (文件, 说明, [(old, new, 期望出现次数)])
EDITS = []


def add(rel, base, note, ops):
    EDITS.append((os.path.join(base, rel.replace("/", os.sep)), note, ops))


# ---------------- unpacked: shared ----------------
add("shared/agent-launch/catalog/tui-agent-config.js", UNPACKED, "shared 配置表", [
    ("    codebuddy: {\n",
     "    doubao: {\n        detectCmd: 'doubao',\n        promptInjectionMode: 'stdin-after-start'\n    },\n    codebuddy: {\n", 1),
])

add("shared/agent-launch/catalog/tui-agent-display-names.js", UNPACKED, "shared 显示名", [
    ("    codebuddy: 'WorkBuddy',\n",
     "    codebuddy: 'WorkBuddy',\n    doubao: '豆包',\n", 1),
])

add("shared/agent-launch/permissions/agent-chat-permission-support.js", UNPACKED, "shared 原生聊天名单", [
    ("    'codebuddy',\n    'dsh'\n];",
     "    'codebuddy',\n    'dsh',\n    'doubao'\n];", 1),
    ("    dsh: ACP_CHAT_PERMISSION_MODES\n};",
     "    dsh: ACP_CHAT_PERMISSION_MODES,\n    doubao: ACP_CHAT_PERMISSION_MODES\n};", 1),
])

add("shared/bots/bot-record-schemas.js", UNPACKED, "bot 可用智能体", [
    ("    'codebuddy',\n    'dsh'\n];",
     "    'codebuddy',\n    'dsh',\n    'doubao'\n];", 1),
])

add("shared/ai-vault/contracts/ai-vault-types.js", UNPACKED, "会话历史", [
    ("    'kiro',\n    'dsh'\n];",
     "    'kiro',\n    'dsh',\n    'doubao'\n];", 1),
    ("    dsh: 'DeepSeek Harness'\n};",
     "    dsh: 'DeepSeek Harness',\n    doubao: '豆包'\n};", 1),
])

# ---------------- unpacked: daemon / workers ----------------
add("main/chunks/node-daemon-startup-BgcqXEQy.js", UNPACKED, "daemon 配置+显示名+名单", [
    ("codebuddy:{detectCmd:`codebuddy`",
     "doubao:{detectCmd:`doubao`,promptInjectionMode:`stdin-after-start`},codebuddy:{detectCmd:`codebuddy`", 1),
    ("codebuddy:`CodeBuddy`",
     "codebuddy:`WorkBuddy`,doubao:`豆包`", 1),
    ("`codebuddy`,`dsh`],pne=",
     "`codebuddy`,`dsh`,`doubao`],pne=", 1),
    ("codebuddy:Dm,dsh:Om};",
     "codebuddy:Dm,dsh:Om,doubao:Om};", 1),
])

add("main/chunks/node-workers-startup-B0w8mk0I.js", UNPACKED, "workers bot 名单", [
    ("`codebuddy`,`dsh`],Ree=",
     "`codebuddy`,`dsh`,`doubao`],Ree=", 1),
])

# ---------------- unpacked: renderer ----------------
add("renderer/assets/tui-agent-config-qqQtLi2J.js", UNPACKED, "渲染层配置表", [
    ("codebuddy:{detectCmd:`codebuddy`",
     "doubao:{detectCmd:`doubao`,promptInjectionMode:`stdin-after-start`},codebuddy:{detectCmd:`codebuddy`", 1),
])

add("renderer/assets/tui-agent-display-names-Bs2CXk2U.js", UNPACKED, "渲染层显示名", [
    ("codebuddy:`WorkBuddy`",
     "codebuddy:`WorkBuddy`,doubao:`豆包`", 1),
])

add("renderer/assets/agent-catalog-CbgYZhYS.js", UNPACKED, "渲染层目录", [
    ("{id:`codebuddy`,label:c(`auto.lib.agent.catalog.codebuddy_label`,`WorkBuddy`),cmd:`codebuddy`,homepageUrl:`https://www.codebuddy.ai/cli`}",
     "{id:`doubao`,label:c(`auto.lib.agent.catalog.doubao_label`,`豆包`),cmd:`doubao`,homepageUrl:`https://www.doubao.com`},"
     "{id:`codebuddy`,label:c(`auto.lib.agent.catalog.codebuddy_label`,`WorkBuddy`),cmd:`codebuddy`,homepageUrl:`https://www.codebuddy.ai/cli`}", 1),
    ("codebuddy:`codebuddy.ai`",
     "codebuddy:`codebuddy.ai`,doubao:`doubao.com`", 1),
])

add("renderer/assets/code-font-smoothing-BsgZmcw4.js", UNPACKED, "渲染层图标", [
    ("codebuddy:`data:image/png;base64,",
     "doubao:`" + ICON_URI + "`,codebuddy:`data:image/png;base64,", 1),
])

add("renderer/assets/agent-session-option-launch-BRjCvlv1.js", UNPACKED, "渲染层原生聊天名单+权限", [
    ("`codebuddy`,`dsh`],To=",
     "`codebuddy`,`dsh`,`doubao`],To=", 1),
    ("codebuddy:Y,dsh:X};",
     "codebuddy:Y,dsh:X,doubao:X};", 1),
])

add("renderer/assets/repo-removal-JRU9eE-a.js", UNPACKED, "渲染层 bot 名单", [
    ("`codebuddy`,`dsh`],_h=",
     "`codebuddy`,`dsh`,`doubao`],_h=", 1),
])

add("renderer/assets/store-DKISwK6o.js", UNPACKED, "渲染层已知智能体", [
    ("codebuddy:!0,",
     "codebuddy:!0,doubao:!0,", 1),
])

# ---------------- packed bundles ----------------
add("out/preload/index.js", PACKED, "preload 配置+名单+权限", [
    ("\tcodebuddy: {\n\t\tdetectCmd: \"codebuddy\",",
     "\tdoubao: {\n\t\tdetectCmd: \"doubao\",\n\t\tpromptInjectionMode: \"stdin-after-start\"\n\t},\n\tcodebuddy: {\n\t\tdetectCmd: \"codebuddy\",", 1),
    ("\t\"codebuddy\",\n\t\"dsh\"\n];",
     "\t\"codebuddy\",\n\t\"dsh\",\n\t\"doubao\"\n];", 1),
    ("\tcodebuddy: CLAUDE_CHAT_PERMISSION_MODES,\n\tdsh: ACP_CHAT_PERMISSION_MODES\n};",
     "\tcodebuddy: CLAUDE_CHAT_PERMISSION_MODES,\n\tdsh: ACP_CHAT_PERMISSION_MODES,\n\tdoubao: ACP_CHAT_PERMISSION_MODES\n};", 1),
])

MAIN_SPEC = (
    "Nbr={agent:`doubao`,command:`doubao`,args:()=>[`--acp`],env:{},dialect:{},"
    "loginCommand:[],account:fA(`DOUBAO_HOME`,e=>(0,u.join)(e,`.doubao`)),"
    "installDirectories:({homePath:e})=>[(0,u.join)(e,`.local`,`bin`)],minimumVersions:[],"
    "permissionModeConfig:{values:{ask:`default`,\"full-access\":`fullAccess`}},"
    "modelDiscovery:{kind:`unavailable`,reason:`豆包不提供模型列表`},"
    "transcriptImport:null,"
    "sessionHistory:{rowAgents:[],rowSessionId:e=>e.handle.nativeId,parseResumeArgs:()=>null},"
    "keepsEverySession:!0},"
)

add("out/main/chunks/main-startup-Cwh-GDRu.js", PACKED, "main 显示名+产品名+ACP 注册表", [
    ("codebuddy:`WorkBuddy`,",
     "codebuddy:`WorkBuddy`,doubao:`豆包`,", 1),
    ("codebuddy:`codebuddy`,",
     "codebuddy:`codebuddy`,doubao:`doubao`,", 1),
    ("var Ubr=[",
     MAIN_SPEC + "var Ubr=[", 1),
    ("sbr,Tbr,Bbr];",
     "sbr,Tbr,Bbr,Nbr];", 1),
])

add("out/main/chunks/main-lazy-misc-BwMIO32E.js", PACKED, "main 不给豆包自动起会话名", [
    ("`cline`,`devin`,`codebuddy`,`dsh`].includes(a.provider)",
     "`cline`,`devin`,`codebuddy`,`dsh`,`doubao`].includes(a.provider)", 1),
])


def main():
    failures = []
    changed = []
    for path, note, ops in EDITS:
        if not os.path.exists(path):
            failures.append("文件不存在：%s" % path)
            continue
        data = open(path, encoding="utf-8", errors="replace").read()
        orig = data
        applied = []
        for old, new, expect in ops:
            n = data.count(old)
            if n == 0:
                # 可能已经打过补丁
                if new in data:
                    applied.append("已打过补丁，跳过")
                    continue
                failures.append("%s：锚点找不到（期望 %d 次，实际 0）：%r" % (os.path.basename(path), expect, old[:70]))
                continue
            if expect and n != expect:
                failures.append("%s：锚点出现 %d 次（期望 %d）：%r" % (os.path.basename(path), n, expect, old[:70]))
                continue
            data = data.replace(old, new, 1)
            applied.append("ok")
        if data != orig:
            bak = path + ".bak-doubao-" + STAMP
            if not os.path.exists(bak):
                shutil.copy2(path, bak)
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(data)
            changed.append((path, note, applied))
        else:
            print("  [跳过] %s (%s)：%s" % (os.path.basename(path), note, applied))

    print("\n==== 改动文件 ====")
    for path, note, applied in changed:
        print("  %-70s %s  %s" % (os.path.relpath(path, UNPACKED if UNPACKED in path else PACKED), note, ",".join(applied)))
    if failures:
        print("\n==== 失败 ====")
        for f in failures:
            print("  !! " + f)
        return 1
    print("\n全部锚点命中。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
