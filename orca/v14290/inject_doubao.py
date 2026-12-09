# -*- coding: utf-8 -*-
"""inject_doubao.py — 在没打过补丁的 Orca 里注入「豆包」智能体（幂等）。

把原来要依次跑的四个脚本合成一步，并且直接写出最终结果：
    patch_orca_doubao.py  注入条目（名字还叫 Nbr，且缺语句分隔符）
    fix_spec_name.py      Nbr -> DoubaoAgentSpecOrca
    fix_spec_syntax.py    补回语句分隔符（漏了它 Orca 启动即崩）
    fix_doubao_anchors.py 这版 Orca 上没命中的三处显示名
现在这四步的修正都直接写进这里的结果里，不再需要「补丁的补丁」。

文件名里的版本哈希（如 main-startup-Cwh-GDRu.js）一律按通配符查找，
Orca 升级后不用改脚本；锚点找不到会明确报出来，不会写坏文件。

    python inject_doubao.py                       # 默认目录
    python inject_doubao.py --packed X --unpacked Y --dry-run

它只负责「让豆包出现」。条目的行为调整（会话模式、接收常驻设定）、
WorkBuddy 的显示名、渲染层补丁仍由 patch_orca.py 负责，跑在它后面。

替换规则的写法：
    (原文本, 新文本)            原文本必须恰好出现 1 次，替换成新文本
    ([候选1, 候选2, ...], 新文本) 同上，只是原文本有几个已知版本
    (原文本或候选列表, APPEND + "x")  保留原文本，在它后面紧接加上 x
第 3 个元素写 "optional" 表示这处锚点缺失时只提示、不算失败；
写 "done:某段文本" 表示看到这段文本就当作已经改过（默认是拿新文本本身判断）。
"""
import argparse
import glob
import os
import shutil
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

APPEND = "@append:"

# 豆包在主进程里的条目。名字用 DoubaoAgentSpecOrca（patch_orca.py 靠它定位），
# 结尾带分号：它被插在 `}}` 和 `var Ubr=[` 之间，没有分号就是语法错误。
SPEC = (
    "DoubaoAgentSpecOrca={agent:`doubao`,command:`doubao`,args:()=>[`--acp`],env:{},dialect:{},"
    "loginCommand:[],account:fA(`DOUBAO_HOME`,e=>(0,u.join)(e,`.doubao`)),"
    "installDirectories:({homePath:e})=>[(0,u.join)(e,`.local`,`bin`)],minimumVersions:[],"
    "permissionModeConfig:{values:{ask:`default`,\"full-access\":`fullAccess`}},"
    "modelDiscovery:{kind:`unavailable`,reason:`豆包不提供模型列表`},"
    "transcriptImport:null,"
    "sessionHistory:{rowAgents:[],rowSessionId:e=>e.handle.nativeId,parseResumeArgs:()=>null},"
    "keepsEverySession:!0};"
)
CATALOG_DB = ("{id:`doubao`,label:c(`auto.lib.agent.catalog.doubao_label`,`豆包`),"
              "cmd:`doubao`,searchAliases:[`doubao`,`豆包`],homepageUrl:`https://www.doubao.com`},")
CB_ENTRY = ("{id:`codebuddy`,label:c(`auto.lib.agent.catalog.codebuddy_label`,`%s`),"
            "cmd:`codebuddy`,homepageUrl:`https://www.codebuddy.ai/cli`},")


def jobs(icon):
    cb_cfg = "codebuddy:{detectCmd:`codebuddy`"
    db_cfg = "doubao:{detectCmd:`doubao`,promptInjectionMode:`stdin-after-start`}," + cb_cfg
    return [
        ("U", "shared/agent-launch/catalog/tui-agent-config*.js", "shared 配置表", [
            ("codebuddy: {\n",
             "doubao: {\n        detectCmd: 'doubao',\n        promptInjectionMode: 'stdin-after-start'\n    },\n    codebuddy: {\n"),
        ]),
        ("U", "shared/agent-launch/catalog/tui-agent-display-names*.js", "shared 显示名", [
            (["codebuddy: 'WorkBuddy',\n", "codebuddy: 'CodeBuddy',\n"], APPEND + "    doubao: '豆包',\n"),
        ]),
        ("U", "shared/agent-launch/permissions/agent-chat-permission-support.js", "shared 原生聊天名单", [
            ("    'codebuddy',\n    'dsh'\n];", "    'codebuddy',\n    'dsh',\n    'doubao'\n];"),
            ("    dsh: ACP_CHAT_PERMISSION_MODES\n};", "    dsh: ACP_CHAT_PERMISSION_MODES,\n    doubao: ACP_CHAT_PERMISSION_MODES\n};"),
        ]),
        ("U", "shared/bots/bot-record-schemas.js", "bot 可用智能体", [
            ("    'codebuddy',\n    'dsh'\n];", "    'codebuddy',\n    'dsh',\n    'doubao'\n];"),
        ]),
        ("U", "shared/ai-vault/contracts/ai-vault-types.js", "会话历史", [
            ("    'kiro',\n    'dsh'\n];", "    'kiro',\n    'dsh',\n    'doubao'\n];"),
            ("    dsh: 'DeepSeek Harness'\n};", "    dsh: 'DeepSeek Harness',\n    doubao: '豆包'\n};"),
        ]),
        ("U", "main/chunks/node-daemon-startup-*.js", "daemon 配置+显示名+名单", [
            (cb_cfg, db_cfg),
            ("codebuddy:`CodeBuddy`", "codebuddy:`WorkBuddy`,doubao:`豆包`"),
            ("`codebuddy`,`dsh`],pne=", "`codebuddy`,`dsh`,`doubao`],pne="),
            ("codebuddy:Dm,dsh:Om};", "codebuddy:Dm,dsh:Om,doubao:Om};"),
        ]),
        ("U", "main/chunks/node-workers-startup-*.js", "workers bot 名单", [
            ("`codebuddy`,`dsh`],Ree=", "`codebuddy`,`dsh`,`doubao`],Ree="),
        ]),
        ("U", "renderer/assets/tui-agent-config-*.js", "渲染层配置表", [(cb_cfg, db_cfg)]),
        ("U", "renderer/assets/tui-agent-display-names-*.js", "渲染层显示名", [
            (["codebuddy:`CodeBuddy`,", "codebuddy:`WorkBuddy`,"], APPEND + "doubao:`豆包`,"),
        ]),
        ("U", "renderer/assets/agent-catalog-*.js", "渲染层目录", [
            ([CB_ENTRY % "CodeBuddy", CB_ENTRY % "WorkBuddy"], APPEND + CATALOG_DB),
            ("codebuddy:`codebuddy.ai`", "codebuddy:`codebuddy.ai`,doubao:`doubao.com`"),
        ]),
        ("U", "renderer/assets/code-font-smoothing-*.js", "渲染层图标", [
            ("codebuddy:`data:image/png;base64,", "doubao:`" + icon + "`,codebuddy:`data:image/png;base64,"),
        ]),
        ("U", "renderer/assets/agent-session-option-launch-*.js", "渲染层原生聊天名单+权限", [
            ("`codebuddy`,`dsh`],To=", "`codebuddy`,`dsh`,`doubao`],To="),
            ("codebuddy:Y,dsh:X};", "codebuddy:Y,dsh:X,doubao:X};"),
        ]),
        ("U", "renderer/assets/repo-removal-*.js", "渲染层 bot 名单", [
            ("`codebuddy`,`dsh`],_h=", "`codebuddy`,`dsh`,`doubao`],_h="),
        ]),
        ("U", "renderer/assets/store-*.js", "渲染层已知智能体", [
            ("codebuddy:!0,", "codebuddy:!0,doubao:!0,"),
        ]),
        ("P", "out/preload/index.js", "preload 配置+名单+权限", [
            ("\tcodebuddy: {\n\t\tdetectCmd: \"codebuddy\",",
             "\tdoubao: {\n\t\tdetectCmd: \"doubao\",\n\t\tpromptInjectionMode: \"stdin-after-start\"\n\t},\n\tcodebuddy: {\n\t\tdetectCmd: \"codebuddy\","),
            ("\t\"codebuddy\",\n\t\"dsh\"\n];", "\t\"codebuddy\",\n\t\"dsh\",\n\t\"doubao\"\n];"),
            ("\tcodebuddy: CLAUDE_CHAT_PERMISSION_MODES,\n\tdsh: ACP_CHAT_PERMISSION_MODES\n};",
             "\tcodebuddy: CLAUDE_CHAT_PERMISSION_MODES,\n\tdsh: ACP_CHAT_PERMISSION_MODES,\n\tdoubao: ACP_CHAT_PERMISSION_MODES\n};"),
        ]),
        ("P", "out/main/chunks/main-startup-*.js", "main 显示名+产品名+智能体条目", [
            # 这版 Orca（1.4.290）原版里没有这一处，豆包的显示名由 daemon 那个文件提供，
            # 所以缺失时只提示、不算失败。
            ("codebuddy:`WorkBuddy`,", APPEND + "doubao:`豆包`,", "optional"),
            ("codebuddy:`codebuddy`,", "codebuddy:`codebuddy`,doubao:`doubao`,"),
            # 「已注入」的判断不能看整段条目文本：patch_orca.py 之后还会改条目里的字段。
            # 所以这里改用标记判断，否则在已打过补丁的文件上会重复注入。
            ("var Ubr=[", SPEC + "var Ubr=[", "done:DoubaoAgentSpecOrca="),
            ("sbr,Tbr,Bbr];", "sbr,Tbr,Bbr,DoubaoAgentSpecOrca];"),
        ]),
        ("P", "out/main/chunks/main-lazy-misc-*.js", "main 不给豆包自动起会话名", [
            ("`cline`,`devin`,`codebuddy`,`dsh`].includes(a.provider)",
             "`cline`,`devin`,`codebuddy`,`dsh`,`doubao`].includes(a.provider)"),
        ]),
    ]


def read(path):
    with open(path, "r", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        return fh.read()


def find(base, pattern, ops):
    """按通配符找文件；命中多个时，取唯一包含本组锚点（或最终文本）的那个。"""
    hits = [p for p in glob.glob(os.path.join(base, pattern.replace("/", os.sep)))
            if ".bak-" not in os.path.basename(p)]
    if len(hits) > 1:
        keys = []
        for op in ops[:1]:
            keys.extend(op[0] if isinstance(op[0], list) else [op[0]])
            keys.append(op[1][len(APPEND):] if op[1].startswith(APPEND) else op[1])
        hits = [p for p in hits if any(k in read(p) for k in keys)]
    return hits[0] if len(hits) == 1 else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--packed", default=r"D:\Tools\orca\asar_packed")
    ap.add_argument("--unpacked", default=os.path.expandvars(
        r"%LOCALAPPDATA%\Programs\orca\resources\app.asar.unpacked\out"))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    roots = {"U": a.unpacked, "P": a.packed}
    stamp = time.strftime("%Y%m%d_%H%M%S")

    icon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "doubao-agent", "doubao_icon_datauri.txt")
    try:
        with open(icon_path, encoding="utf-8") as fh:
            icon = fh.read().strip()
    except OSError as e:
        print("  [FAIL] 读不到图标文件 %s：%r" % (os.path.normpath(icon_path), e))
        return 2

    done = pending = 0
    failures = []
    for where, pattern, note, ops in jobs(icon):
        path = find(roots[where], pattern, ops)
        if not path:
            failures.append("%s：找不到唯一的 %s（Orca 可能已改版）" % (note, pattern))
            continue
        data = read(path)
        orig = data
        bad = False
        for op in ops:
            old, new = op[0], op[1]
            optional = len(op) > 2 and op[2] == "optional"
            cands = old if isinstance(old, list) else [old]
            appending = new.startswith(APPEND)
            if appending:
                new = new[len(APPEND):]
            done_mark = op[2][len("done:"):] if len(op) > 2 and op[2].startswith("done:") else new
            if done_mark in data:
                continue                       # 已是最终状态
            # 候选里挑第一个恰好出现 1 次的；出现多次说明锚点不够精确，不能硬替换
            hit = next((c for c in cands if data.count(c) == 1), None)
            if hit is None:
                if optional:
                    print("  [提示] %s：这版 Orca 里没有可选锚点 %r，跳过" % (note, cands[0][:50]))
                else:
                    failures.append("%s：锚点找不到或出现多次：%r" % (note, cands[0][:70]))
                    bad = True
                continue
            data = data.replace(hit, hit + new if appending else new, 1)
        if bad:
            continue                          # 这个文件有锚点没命中：整个文件不动
        if data == orig:
            print("  [skip] %s" % note)
            continue
        if a.dry_run:
            print("  [待改] %s  (%s)" % (note, os.path.basename(path)))
            pending += 1
            continue
        bak = path + ".bak-doubao-" + stamp
        if not os.path.exists(bak):
            shutil.copy2(path, bak)
        with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
            fh.write(data)
        print("  [ok]   %s  (%s)" % (note, os.path.basename(path)))
        done += 1

    if failures:
        print("\n==== 失败 ====")
        for f in failures:
            print("  !! " + f)
        return 1
    print("\n%s" % ("需要改动 %d 个文件" % pending if a.dry_run else
                    "完成：本次改动 %d 个文件，其余已是最终状态" % done))
    return 0


if __name__ == "__main__":
    sys.exit(main())
