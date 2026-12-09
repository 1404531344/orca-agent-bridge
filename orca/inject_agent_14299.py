# -*- coding: utf-8 -*-
"""inject_agent_14299.py — 给 Orca 1.4.299 加一条全新的独立智能体条目（不占内置条目的位置）。

做法与 1.4.290 的 inject_agent.py 一样，只是锚点换成了 1.4.299 的原文：
  - 解包目录（app.asar.unpacked）里的文件直接改
  - 打包在 app.asar 里的文件先取出来改好，放到「打包工作目录」，之后用 repack_asar_14299.py 重新打包

规则：
  - 每处原文必须恰好出现 1 次，否则这一处不动并报出来；有任何一处没成功，整个脚本按失败退出
  - 已经加过（条目定义已存在）就不再重复加
  - 文件名带哈希，按通配符找；找不到或找到多个都算失败

用法：
  python inject_agent_14299.py --resources <resources 目录> --packed-out <打包工作目录> [--icon-file <图标 dataURI 文本>]
可选：--id workbuddy --label WorkBuddy --cmd workbuddy
"""
import argparse
import glob
import json
import os
import re
import struct
import sys

sys.stdout.reconfigure(encoding="utf-8")

MAIN_STARTUP = "out/main/chunks/main-startup-CJrGBFEV.js"
LAZY_MISC = "out/main/chunks/main-lazy-misc-PGnX6qZA.js"
WORKERS = "out/main/chunks/packed-workers-startup-CTsneRYx.js"
PRELOAD = "out/preload/index.js"

# 解包目录里的配置表写法（与 node-scanner-startup、渲染层主包通用）
CFG_ANCHOR = ("},gemini:{detectCmd:`gemini`,promptInjectionMode:`flag-prompt-interactive`},"
              "antigravity:{detectCmd:`agy`")


def cfg_min(id_, cmd):
    return "%s:{detectCmd:`%s`,promptInjectionMode:`stdin-after-start`}," % (id_, cmd)


def spec_text(id_, cmd):
    """主进程里的「智能体条目」：怎么启动、怎么给设定、有哪些权限档。写法照 1.4.290 那版。"""
    name = re.sub(r"[^A-Za-z0-9]", "", id_)
    spec = name[:1].upper() + name[1:] + "AgentSpecOrca"
    instr = ("instructions:kC(async({text:e})=>({sessionMeta:{%s:{systemPrompt:e}},takesSessionMeta:()=>!0})),"
             % id_)
    text = (
        "%s={agent:`%s`,command:`%s`,args:()=>[`--acp`],env:{},dialect:{},loginCommand:[],"
        "account:H7(`%s_HOME`,e=>(0,_.join)(e,`.%s`)),"
        "installDirectories:({homePath:e})=>[(0,_.join)(e,`.local`,`bin`)],minimumVersions:[],"
        "permissionModeConfig:{values:{ask:`default`,\"full-access\":`fullAccess`}},"
        "modelDiscovery:{kind:`session`,listingNamesConfiguredModel:!1},%s"
        "transcriptImport:null,"
        "sessionHistory:{rowAgents:[],rowSessionId:e=>e.handle.nativeId,parseResumeArgs:()=>null},"
        "keepsEverySession:!1};" % (spec, id_, cmd, name.upper(), id_, instr)
    )
    return text, spec


def jobs(a):
    id_, label, cmd = a.id, a.label, a.cmd
    home = re.sub(r"[^A-Za-z0-9]", "", id_).upper() + "_HOME"
    spec, spec_name = spec_text(id_, cmd)
    W = id_
    U, P = "U", "P"   # U=解包目录，P=打包在 app.asar 里
    return [
        # ------------------------------------------------------------------ 共享代码
        (U, "shared/agent-launch/catalog/tui-agent-config*.js", "共享 配置表", [(
            "preflightTrust: 'qoder-cn'\n    },\n",
            "preflightTrust: 'qoder-cn'\n    },\n    %s: {\n        detectCmd: '%s',\n        "
            "promptInjectionMode: 'stdin-after-start'\n    },\n" % (W, cmd))]),
        (U, "shared/agent-launch/catalog/tui-agent-display-names*.js", "共享 显示名", [(
            "    'qoder-cn': 'Qoder CLI China',\n", "    'qoder-cn': 'Qoder CLI China',\n    %s: '%s',\n" % (W, label))]),
        (U, "shared/agent-launch/permissions/agent-chat-permission-support.js", "共享 原生聊天名单+权限档", [
            ("    'dsh',\n    'qoder-cn'\n];", "    'dsh',\n    'qoder-cn',\n    '%s'\n];" % W),
            ("    'qoder-cn': ACP_CHAT_PERMISSION_MODES\n};",
             "    'qoder-cn': ACP_CHAT_PERMISSION_MODES,\n    %s: ACP_CHAT_PERMISSION_MODES\n};" % W),
        ]),
        (U, "shared/bots/bot-record-schemas.js", "共享 bot 可用智能体", [(
            "    'dsh',\n    'qoder-cn'\n];", "    'dsh',\n    'qoder-cn',\n    '%s'\n];" % W)]),
        (U, "shared/agent-launch/catalog/tui-agent-selection*.js", "共享 可选智能体名单", [(
            "    'qoder-cn',\n", "    'qoder-cn',\n    '%s',\n" % W)]),
        (U, "shared/agent-launch/permissions/tui-agent-permissions*.js", "共享 全权限启动参数", [(
            "    'qoder-cn': '--dangerously-skip-permissions',\n",
            "    'qoder-cn': '--dangerously-skip-permissions',\n    %s: '--dangerously-skip-permissions',\n" % W)]),
        (U, "shared/skills/installation/skills-cli-agent-keys.js", "共享 技能工具名对照", [(
            "    'qoder-cn': 'qoder-cn',\n", "    'qoder-cn': 'qoder-cn',\n    %s: null,\n" % W)]),
        # ------------------------------------------------------------------ 主进程（解包目录）
        (U, "main/chunks/node-daemon-startup-*.js", "主进程常驻服务 显示名+名单+权限档", [
            ("codebuddy:`CodeBuddy`,openclaude:`OpenClaude`,",
             "codebuddy:`CodeBuddy`,%s:`%s`,openclaude:`OpenClaude`," % (W, label)),
            ("`dsh`,`qoder-cn`],er=", "`dsh`,`qoder-cn`,`%s`],er=" % W),
            ("dsh:A,\"qoder-cn\":A};function tr(e)", "dsh:A,\"qoder-cn\":A,%s:A};function tr(e)" % W),
            ("\"qoder-cn\":`--dangerously-skip-permissions`,",
             "\"qoder-cn\":`--dangerously-skip-permissions`,%s:`--dangerously-skip-permissions`," % W),
        ]),
        (U, "main/chunks/node-workers-zod-startup-*.js", "后台任务 bot 可用智能体", [(
            "`codebuddy`,`dsh`,`qoder-cn`],xl=", "`codebuddy`,`dsh`,`qoder-cn`,`%s`],xl=" % W)]),
        (U, "main/chunks/node-scanner-startup-*.js", "主进程 配置表", [(CFG_ANCHOR, "}," + cfg_min(W, cmd) + CFG_ANCHOR[2:])]),
        (U, "renderer/assets/markdown-preview-document.worker-*.js", "预览 显示名", [(
            "\"qoder-cn\":`Qoder CLI China`,gemini:`Gemini`,",
            "\"qoder-cn\":`Qoder CLI China`,%s:`%s`,gemini:`Gemini`," % (W, label))]),
        # ------------------------------------------------------------------ 界面（解包目录）
        (U, "renderer/assets/client-*.js", "界面 配置表+显示名+名单+图标以外的各处", [
            (CFG_ANCHOR, "}," + cfg_min(W, cmd) + CFG_ANCHOR[2:]),
            ("\"qoder-cn\":`Qoder CLI China`,gemini:`Gemini`,antigravity:`Antigravity`,aider:`Aider`,",
             "\"qoder-cn\":`Qoder CLI China`,%s:`%s`,gemini:`Gemini`,antigravity:`Antigravity`,aider:`Aider`," % (W, label)),
            ("\"qoder-cn\":`--dangerously-skip-permissions`,gemini:`--yolo`,",
             "\"qoder-cn\":`--dangerously-skip-permissions`,%s:`--dangerously-skip-permissions`,gemini:`--yolo`," % W),
            ("`codebuddy`,`dsh`,`qoder-cn`],FCe=", "`codebuddy`,`dsh`,`qoder-cn`,`%s`],FCe=" % W),
            ("dsh:vv,\"qoder-cn\":vv};function ICe(e)", "dsh:vv,\"qoder-cn\":vv,%s:vv};function ICe(e)" % W),
            ("`codebuddy`,`dsh`,`qoder-cn`],GIe=", "`codebuddy`,`dsh`,`qoder-cn`,`%s`],GIe=" % W),
            ("muse.dsh.reasonix.qoder.qoder-cn.zcode.pi", "muse.dsh.reasonix.qoder.qoder-cn.%s.zcode.pi" % W),
            ("qoder:`qoder`,\"qoder-cn\":`qoder-cn`,gemini:`gemini`,",
             "qoder:`qoder`,\"qoder-cn\":`qoder-cn`,%s:`%s`,gemini:`gemini`," % (W, cmd)),
            ("\"qoder-cn\":null};function iWe(", "\"qoder-cn\":null,%s:null};function iWe(" % W),
            ("qoderclicn:`Qoder CLI China`,gemini:`Gemini`,",
             "qoderclicn:`Qoder CLI China`,%s:`%s`,gemini:`Gemini`," % (W, label)),
            ("\"qoder-cn\":!0,gemini:!0,antigravity:!0,aider:!0,",
             "\"qoder-cn\":!0,%s:!0,gemini:!0,antigravity:!0,aider:!0," % W),
        ]),
        (U, "renderer/assets/code-font-smoothing-*.js", "界面 图标", [(
            "codebuddy:`data:image/png;base64,",
            "%s:`%s`,codebuddy:`data:image/png;base64," % (W, a.icon.strip()))]),
        (U, "renderer/assets/agent-catalog-*.js", "界面 智能体目录", [(
            "{id:`qoder-cn`,label:u(`auto.lib.agent.catalog.qoder_cn_label`,`Qoder CLI China`),"
            "cmd:`qoderclicn`,homepageUrl:`https://docs.qoder.cn/cli/overview`},",
            "{id:`qoder-cn`,label:u(`auto.lib.agent.catalog.qoder_cn_label`,`Qoder CLI China`),"
            "cmd:`qoderclicn`,homepageUrl:`https://docs.qoder.cn/cli/overview`},"
            "{id:`%s`,label:u(`auto.lib.agent.catalog.%s_label`,`%s`),cmd:`%s`,"
            "searchAliases:[`%s`,`%s`]}," % (W, W, label, cmd, W, label))]),
        # ------------------------------------------------------------------ 打包在 app.asar 里的
        (P, PRELOAD, "预加载 配置表+名单+权限", [
            ("\tcodebuddy: {\n\t\tdetectCmd: \"codebuddy\",",
             "\t%s: {\n\t\tdetectCmd: \"%s\",\n\t\tpromptInjectionMode: \"stdin-after-start\"\n\t},\n"
             "\tcodebuddy: {\n\t\tdetectCmd: \"codebuddy\"," % (W, cmd)),
            ("\t\"dsh\",\n\t\"qoder-cn\"\n];", "\t\"dsh\",\n\t\"qoder-cn\",\n\t\"%s\"\n];" % W),
            ("\tdsh: ACP_CHAT_PERMISSION_MODES,\n\t\"qoder-cn\": ACP_CHAT_PERMISSION_MODES\n};",
             "\tdsh: ACP_CHAT_PERMISSION_MODES,\n\t\"qoder-cn\": ACP_CHAT_PERMISSION_MODES,\n"
             "\t%s: ACP_CHAT_PERMISSION_MODES\n};" % W),
            ("\t\"qoder-cn\": \"--dangerously-skip-permissions\",\n",
             "\t\"qoder-cn\": \"--dangerously-skip-permissions\",\n\t%s: \"--dangerously-skip-permissions\",\n" % W),
        ]),
        (P, MAIN_STARTUP, "主进程 条目定义+名单+显示名", [
            ("codebuddy:`codebuddy`,openclaude:`openclaude`,",
             "codebuddy:`codebuddy`,%s:`%s`,openclaude:`openclaude`," % (W, cmd)),
            ("var xFr={claude:`Claude`,codebuddy:`CodeBuddy`,",
             "var xFr={claude:`Claude`,codebuddy:`CodeBuddy`,%s:`%s`," % (W, label)),
            ("var tGr=[", spec + "var tGr=["),
            ("aWr,CWr,HWr,QWr];function nGr(e){return tGr.find(",
             "aWr,CWr,HWr,QWr,%s];function nGr(e){return tGr.find(" % spec_name),
        ]),
        (P, LAZY_MISC, "主进程 不自动起会话名", [(
            "`dsh`,`qoder-cn`].includes(r.provider))return null",
            "`dsh`,`qoder-cn`,`%s`].includes(r.provider))return null" % W)]),
        (P, WORKERS, "后台任务 技能归属", [(
            "\"qoder-cn\":null};function Rr(", "\"qoder-cn\":null,%s:null};function Rr(" % W)]),
    ]


def read_asar(path):
    fh = open(path, "rb")
    head = fh.read(16)
    base = 8 + struct.unpack("<I", head[4:8])[0]
    hdr = json.loads(fh.read(struct.unpack("<I", head[12:16])[0]).decode("utf-8"))
    fh.seek(0)
    return hdr, base, fh.read()


def one(glob_root, pattern, old=""):
    """按通配符找文件。命中多个时，取正文里含有第一处原文的那一个。"""
    hits = glob.glob(os.path.join(glob_root, pattern.replace("/", os.sep)))
    if len(hits) > 1 and old:
        hits = [h for h in hits if old in open(h, encoding="utf-8", errors="replace").read()]
    return hits[0] if len(hits) == 1 else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--resources", required=True)
    ap.add_argument("--packed-out", required=True)
    ap.add_argument("--id", default="workbuddy")
    ap.add_argument("--label", default="WorkBuddy")
    ap.add_argument("--cmd", default="workbuddy")
    ap.add_argument("--icon-file", default="")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    a.icon = open(a.icon_file, encoding="utf-8").read() if a.icon_file else ""
    if not a.icon.strip():
        print("没有图标，停手")
        return 2

    unpacked = os.path.join(a.resources, "app.asar.unpacked", "out")
    hdr, base, raw = read_asar(os.path.join(a.resources, "app.asar"))
    packed_cache = {}

    def packed(path):
        if path not in packed_cache:
            node = hdr
            for part in path.split("/"):
                node = node["files"][part]
            off = base + int(node["offset"])
            packed_cache[path] = raw[off:off + int(node["size"])].decode("utf-8")
        return packed_cache[path]

    # 已经加过就不再加
    if spec_text(a.id, a.cmd)[1] + "=" in packed(MAIN_STARTUP):
        print("已经加过 %s，不动" % a.id)
        return 0
    # 新条目用到的三个辅助名在这版里必须存在且唯一
    ms = packed(MAIN_STARTUP)
    for token in ("function H7(", "kC=e=>({eachStart:!1", "(0,_.join)("):
        if ms.count(token) < 1:
            print("主进程里找不到 %r，这版 Orca 的写法变了，停手" % token)
            return 2

    failed, changed = [], []
    for kind, pattern, note, ops in jobs(a):
        if kind == "U":
            path = one(unpacked, pattern, ops[0][0])
            if not path:
                failed.append("%s：找不到文件 %s" % (note, pattern))
                continue
            text = open(path, encoding="utf-8", newline="").read()
        else:
            path = os.path.join(a.packed_out, pattern.replace("/", os.sep))
            text = packed(pattern)
        new = text
        for old, rep in ops:
            n = new.count(old)
            if n != 1:
                failed.append("%s：原文出现 %d 次（应恰好 1 次）：%r" % (note, n, old[:60]))
                continue
            new = new.replace(old, rep)
        if new != text:
            changed.append((path, new))
    if failed:
        print("有 %d 处对不上，一个文件都没写：" % len(failed))
        for f in failed:
            print("   " + f)
        return 1
    if a.dry_run:
        print("演练：全部 %d 个文件都能对上，未写入" % len(changed))
        for p, _ in changed:
            print("   " + os.path.relpath(p, a.resources))
        return 0
    for path, new in changed:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(new)
    print("已写入 %d 个文件：" % len(changed))
    for p, _ in changed:
        print("   " + os.path.relpath(p, a.resources))
    return 0


if __name__ == "__main__":
    sys.exit(main())
