# -*- coding: utf-8 -*-
"""inject_qwenwork.py — 在已经注入过豆包的 Orca 里再登记「千问办公」智能体（幂等）。

条目名 QwenworkAgentSpecOrca，id / 命令都是 qwenwork。要加的位置和豆包完全对应：
主进程名单、显示名、配置表、权限名单、bot 可用名单、渲染层目录 / 图标 / 启动名单，
以及豆包那 5 处「走原生聊天」的判定。条目直接写成最终形态（含「可接收常驻设定」声明）。

文件名按通配符查找；每处原文必须恰好出现 1 次，否则该文件不动并报出来。

    python inject_qwenwork.py                       # 默认目录
    python inject_qwenwork.py --dry-run             # 只报告，不写文件
"""
import argparse
import glob
import os
import shutil
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

ID = "qwenwork"
LABEL = "千问办公"
HOME = "https://qwenwork.cn"
SPEC_NAME = "QwenworkAgentSpecOrca"

SPEC = (
    SPEC_NAME + "={agent:`" + ID + "`,command:`" + ID + "`,args:()=>[`--acp`],env:{},dialect:{},"
    "loginCommand:[],account:fA(`QWENWORK_HOME`,e=>(0,u.join)(e,`.qwenwork`)),"
    "installDirectories:({homePath:e})=>[(0,u.join)(e,`.local`,`bin`)],minimumVersions:[],"
    "permissionModeConfig:{values:{ask:`default`,\"full-access\":`fullAccess`}},"
    "modelDiscovery:{kind:`session`,listingNamesConfiguredModel:!1},"
    "instructions:QM(async({text:e})=>({sessionMeta:{" + ID + ":{systemPrompt:e}},takesSessionMeta:()=>!0})),"
    "transcriptImport:null,"
    "sessionHistory:{rowAgents:[],rowSessionId:e=>e.handle.nativeId,parseResumeArgs:()=>null},"
    "keepsEverySession:!1};"
)
CATALOG = ("{id:`" + ID + "`,label:c(`auto.lib.agent.catalog." + ID + "_label`,`" + LABEL + "`),"
           "cmd:`" + ID + "`,searchAliases:[`" + ID + "`,`" + LABEL + "`],homepageUrl:`" + HOME + "`},")
LIST = "`codebuddy`,`dsh`,`doubao`,`" + ID + "`"


def jobs(icon):
    """(位置, 文件通配符, 说明, [(原文, 新文本)])。位置：U=解包目录，P=打包目录，R=渲染层按内容查找。"""
    cfg_old = ID + ":{detectCmd:`" + ID + "`,promptInjectionMode:`stdin-after-start`},"
    cfg_anchor = "doubao:{detectCmd:`doubao`,promptInjectionMode:`stdin-after-start`},"
    cfg_new = cfg_old + cfg_anchor
    return [
        ("U", "shared/agent-launch/catalog/tui-agent-config*.js", "shared 配置表", [
            ("doubao: {\n        detectCmd: 'doubao',\n        promptInjectionMode: 'stdin-after-start'\n    },\n",
             ID + ": {\n        detectCmd: '" + ID + "',\n        promptInjectionMode: 'stdin-after-start'\n    },\n"
             "doubao: {\n        detectCmd: 'doubao',\n        promptInjectionMode: 'stdin-after-start'\n    },\n"),
        ]),
        ("U", "shared/agent-launch/catalog/tui-agent-display-names*.js", "shared 显示名", [
            ("    doubao: '豆包',\n", "    doubao: '豆包',\n    " + ID + ": '" + LABEL + "',\n"),
        ]),
        ("U", "shared/agent-launch/permissions/agent-chat-permission-support.js", "shared 原生聊天名单", [
            ("    'codebuddy',\n    'dsh',\n    'doubao'\n];",
             "    'codebuddy',\n    'dsh',\n    'doubao',\n    '" + ID + "'\n];"),
            ("    dsh: ACP_CHAT_PERMISSION_MODES,\n    doubao: ACP_CHAT_PERMISSION_MODES\n};",
             "    dsh: ACP_CHAT_PERMISSION_MODES,\n    doubao: ACP_CHAT_PERMISSION_MODES,\n    "
             + ID + ": ACP_CHAT_PERMISSION_MODES\n};"),
        ]),
        ("U", "shared/bots/bot-record-schemas.js", "bot 可用智能体", [
            ("    'codebuddy',\n    'dsh',\n    'doubao'\n];",
             "    'codebuddy',\n    'dsh',\n    'doubao',\n    '" + ID + "'\n];"),
        ]),
        ("U", "shared/ai-vault/contracts/ai-vault-types.js", "会话历史", [
            ("    'kiro',\n    'dsh',\n    'doubao'\n];",
             "    'kiro',\n    'dsh',\n    'doubao',\n    '" + ID + "'\n];"),
            ("    dsh: 'DeepSeek Harness',\n    doubao: '豆包'\n};",
             "    dsh: 'DeepSeek Harness',\n    doubao: '豆包',\n    " + ID + ": '" + LABEL + "'\n};"),
        ]),
        ("U", "main/chunks/node-daemon-startup-*.js", "daemon 配置+显示名+名单", [
            (cfg_anchor, cfg_new),
            ("codebuddy:`WorkBuddy`,doubao:`豆包`",
             "codebuddy:`WorkBuddy`,doubao:`豆包`," + ID + ":`" + LABEL + "`"),
            ("`codebuddy`,`dsh`,`doubao`],pne=", LIST + "],pne="),
            ("codebuddy:Dm,dsh:Om,doubao:Om};", "codebuddy:Dm,dsh:Om,doubao:Om," + ID + ":Om};"),
        ]),
        ("U", "main/chunks/node-workers-startup-*.js", "workers bot 名单", [
            ("`codebuddy`,`dsh`,`doubao`],Ree=", LIST + "],Ree="),
        ]),
        ("U", "renderer/assets/tui-agent-config-*.js", "渲染层配置表", [(cfg_anchor, cfg_new)]),
        ("U", "renderer/assets/tui-agent-display-names-*.js", "渲染层显示名", [
            ("doubao:`豆包`,openclaude:", "doubao:`豆包`," + ID + ":`" + LABEL + "`,openclaude:"),
        ]),
        ("U", "renderer/assets/agent-catalog-*.js", "渲染层目录", [
            ("{id:`doubao`,label:c(`auto.lib.agent.catalog.doubao_label`,`豆包`),"
             "cmd:`doubao`,searchAliases:[`doubao`,`豆包`],homepageUrl:`https://www.doubao.com`},",
             CATALOG + "{id:`doubao`,label:c(`auto.lib.agent.catalog.doubao_label`,`豆包`),"
             "cmd:`doubao`,searchAliases:[`doubao`,`豆包`],homepageUrl:`https://www.doubao.com`},"),
            ("codebuddy:`codebuddy.ai`,doubao:`doubao.com`",
             "codebuddy:`codebuddy.ai`,doubao:`doubao.com`," + ID + ":`qwenwork.cn`"),
        ]),
        ("U", "renderer/assets/code-font-smoothing-*.js", "渲染层图标", [
            ("doubao:`data:image/png;base64,", ID + ":`" + icon + "`,doubao:`data:image/png;base64,"),
        ]),
        ("U", "renderer/assets/agent-session-option-launch-*.js", "渲染层原生聊天名单+权限", [
            ("`codebuddy`,`dsh`,`doubao`],To=", LIST + "],To="),
            ("codebuddy:Y,dsh:X,doubao:X};", "codebuddy:Y,dsh:X,doubao:X," + ID + ":X};"),
        ]),
        ("U", "renderer/assets/repo-removal-*.js", "渲染层 bot 名单", [
            ("`codebuddy`,`dsh`,`doubao`],_h=", LIST + "],_h="),
        ]),
        ("U", "renderer/assets/store-*.js", "渲染层已知智能体", [
            ("codebuddy:!0,doubao:!0,", "codebuddy:!0,doubao:!0," + ID + ":!0,"),
        ]),
        ("P", "out/preload/index.js", "preload 配置+名单+权限", [
            ("\tdoubao: {\n\t\tdetectCmd: \"doubao\",\n\t\tpromptInjectionMode: \"stdin-after-start\"\n\t},\n",
             "\t" + ID + ": {\n\t\tdetectCmd: \"" + ID + "\",\n\t\tpromptInjectionMode: \"stdin-after-start\"\n\t},\n"
             "\tdoubao: {\n\t\tdetectCmd: \"doubao\",\n\t\tpromptInjectionMode: \"stdin-after-start\"\n\t},\n"),
            ("\t\"codebuddy\",\n\t\"dsh\",\n\t\"doubao\"\n];",
             "\t\"codebuddy\",\n\t\"dsh\",\n\t\"doubao\",\n\t\"" + ID + "\"\n];"),
            ("\tdsh: ACP_CHAT_PERMISSION_MODES,\n\tdoubao: ACP_CHAT_PERMISSION_MODES\n};",
             "\tdsh: ACP_CHAT_PERMISSION_MODES,\n\tdoubao: ACP_CHAT_PERMISSION_MODES,\n\t"
             + ID + ": ACP_CHAT_PERMISSION_MODES\n};"),
        ]),
        ("P", "out/main/chunks/main-startup-*.js", "main 显示名+智能体条目", [
            ("codebuddy:`WorkBuddy`,doubao:`豆包`,",
             "codebuddy:`WorkBuddy`,doubao:`豆包`," + ID + ":`" + LABEL + "`,", "optional"),
            ("codebuddy:`codebuddy`,doubao:`doubao`,",
             "codebuddy:`codebuddy`,doubao:`doubao`," + ID + ":`" + ID + "`,"),
            ("var Ubr=[", SPEC + "var Ubr=[", "done:" + SPEC_NAME + "="),
            ("sbr,Tbr,Bbr,DoubaoAgentSpecOrca];", "sbr,Tbr,Bbr,DoubaoAgentSpecOrca," + SPEC_NAME + "];"),
        ]),
        ("P", "out/main/chunks/main-lazy-misc-*.js", "main 不自动起会话名", [
            ("`cline`,`devin`,`codebuddy`,`dsh`,`doubao`].includes(a.provider)",
             "`cline`,`devin`,`codebuddy`,`dsh`,`doubao`,`" + ID + "`].includes(a.provider)"),
        ]),
        # 下面 5 处与 patch_orca.py 给豆包做的「走原生聊天」判定一一对应
        ("R", "renderer/assets/*.js", "选择器允许进入候选名单", [
            ("codebuddy.jcode.doubao`.split(", "codebuddy.jcode.doubao." + ID + "`.split(")]),
        ("R", "renderer/assets/*.js", "渲染层判定走原生聊天", [
            ("function rr(e){return e===`claude`||e===`codex`||e===`doubao`}",
             "function rr(e){return e===`claude`||e===`codex`||e===`doubao`||e===`" + ID + "`}")]),
        ("R", "renderer/assets/*.js", "原生聊天开关放行", [
            ("function T(e,t){if(t===`doubao`)return!0;",
             "function T(e,t){if(t===`doubao`||t===`" + ID + "`)return!0;")]),
        ("R", "renderer/assets/*.js", "候选行强制包含", [
            ("i.includes(`doubao`)||i.push(`doubao`);",
             "i.includes(`doubao`)||i.push(`doubao`);i.includes(`" + ID + "`)||i.push(`" + ID + "`);")]),
        ("R", "renderer/assets/*.js", "不标记为待设置", [
            ("...t!==`doubao`&&!e.detectedOnHost?.includes(t)",
             "...t!==`doubao`&&t!==`" + ID + "`&&!e.detectedOnHost?.includes(t)")]),
    ]


def read(path):
    with open(path, "r", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        return fh.read()


def candidates(where, pattern, roots, ops=()):
    if where == "R":
        return [p for p in glob.glob(os.path.join(roots["U"], "renderer", "assets", "*.js"))
                if ".bak-" not in os.path.basename(p)]
    hits = [p for p in glob.glob(os.path.join(roots[where], pattern.replace("/", os.sep)))
            if ".bak-" not in os.path.basename(p)]
    if len(hits) > 1:  # 同名前缀的文件不止一个时，按「内容里确实有目标文字」来挑
        hits = [p for p in hits if any(op[0] in read(p) or op[1] in read(p) for op in ops)]
    return hits


def apply(path, ops, dry, stamp):
    """返回 (状态, 说明)。状态：done / skip / fail / missing。"""
    data = read(path)
    orig = data
    for op in ops:
        old, new = op[0], op[1]
        optional = len(op) > 2 and op[2] == "optional"
        done_mark = op[2][len("done:"):] if len(op) > 2 and op[2].startswith("done:") else new
        if done_mark in data:
            continue
        if data.count(old) != 1:
            if optional:
                continue
            return "fail", "原文出现 %d 次：%r" % (data.count(old), old[:60])
        data = data.replace(old, new, 1)
    if data == orig:
        return "skip", "已是最终状态"
    if dry:
        return "todo", "需要改动"
    shutil.copy2(path, path + ".bak-qwenwork-" + stamp)
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        fh.write(data)
    return "done", "已写入"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--packed", default=r"D:\Tools\orca\asar_packed")
    ap.add_argument("--unpacked", default=os.path.expandvars(
        r"%LOCALAPPDATA%\Programs\orca\resources\app.asar.unpacked\out"))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    roots = {"U": a.unpacked, "P": a.packed}
    stamp = time.strftime("%Y%m%d_%H%M%S")
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "qw-office",
                               "qwenwork_icon_datauri.txt"), encoding="utf-8") as fh:
            icon = fh.read().strip()
    except OSError as e:
        print("  [FAIL] 读不到图标：%r" % (e,))
        return 2

    fails = []
    stat = {"done": 0, "todo": 0, "skip": 0}
    for where, pattern, note, ops in jobs(icon):
        paths = candidates(where, pattern, roots, ops)
        if where == "R":
            paths = [p for p in paths if all(read(p).count(op[0]) == 1 for op in ops
                                             if op[1] not in read(p))] or \
                    [p for p in paths if ops[0][1] in read(p)]
        if len(paths) != 1:
            fails.append("%s：应命中 1 个 %s，实际 %d 个" % (note, pattern, len(paths)))
            continue
        st, msg = apply(paths[0], ops, a.dry_run, stamp)
        if st in ("fail", "missing"):
            fails.append("%s（%s）：%s" % (note, os.path.basename(paths[0]), msg))
        else:
            stat[st] += 1
        print("  [%s] %s  (%s)%s" % (st, note, os.path.basename(paths[0]), "" if st not in ("fail",) else " " + msg))
    if fails:
        print("\n==== 失败 ====")
        for f in fails:
            print("  !! " + f)
        return 1
    print("\n%s" % ("需要改动 %d 个文件，其余已是最终状态" % stat["todo"] if a.dry_run else
                    "完成：本次改动 %d 个文件，其余已是最终状态" % stat["done"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
