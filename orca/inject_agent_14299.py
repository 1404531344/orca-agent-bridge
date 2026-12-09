# -*- coding: utf-8 -*-
"""inject_agent_14299.py — 给 Orca 1.4.299 登记独立智能体条目（不占内置条目的位置）。

做法与 1.4.290 的 inject_agent.py 一样，只是锚点换成了 1.4.299 的原文：
  - 解包目录（app.asar.unpacked）里的文件直接改
  - 打包在 app.asar 里的文件先取出来改好，放到「打包工作目录」，之后用 repack_asar_14299.py 重新打包

规则：
  - 每处原文必须恰好出现 1 次，否则这一处不动并报出来；有任何一处没成功，整个脚本按失败退出
  - 一次可以登记多个条目（--agents doubao,qwenwork,workbuddy），顺序就是下拉框里的顺序
  - 要改的副本应当是没加过的原版；名单里已经有其中某个条目时，那个条目跳过，其余照加
  - 文件名带哈希，按通配符找；找不到或找到多个都算失败

用法：
  python inject_agent_14299.py --resources <resources 目录> --packed-out <打包工作目录> --agents doubao,qwenwork
可选：--command id=程序  --label id=显示名  --icon-file id=图标文件  --dry-run
      （旧写法 --id workbuddy --label WorkBuddy --cmd workbuddy --icon-file 文件 仍然可用）
"""
import argparse
import glob
import json
import os
import re
import shutil
import struct
import sys

sys.stdout.reconfigure(encoding="utf-8")

MAIN_STARTUP = "out/main/chunks/main-startup-CJrGBFEV.js"
LAZY_MISC = "out/main/chunks/main-lazy-misc-PGnX6qZA.js"
WORKERS = "out/main/chunks/packed-workers-startup-CTsneRYx.js"
PRELOAD = "out/preload/index.js"
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 三个桥接应用的默认值。启动程序在运行时按 %APPDATA% 推算，不写死某一台电脑的路径。
# 图标文件按「仓库里的位置、部署目录里的位置」依次找。
KNOWN = {
    "doubao": {"label": "豆包", "home": "https://www.doubao.com",
               "icons": ["doubao/doubao_icon_datauri.txt", "doubao-agent/doubao_icon_datauri.txt"]},
    "qwenwork": {"label": "千问办公", "home": "https://qwenwork.cn",
                 "icons": ["qwenwork/qwenwork_icon_datauri.txt", "qw-office/qwenwork_icon_datauri.txt"]},
    "workbuddy": {"label": "WorkBuddy", "home": "",
                  "icons": ["workbuddy/workbuddy_icon_datauri.txt", "wb-agent/workbuddy_icon_datauri.txt"]},
}

# 解包目录里的配置表写法（与 node-scanner-startup、渲染层主包通用）
CFG_ANCHOR = ("},gemini:{detectCmd:`gemini`,promptInjectionMode:`flag-prompt-interactive`},"
              "antigravity:{detectCmd:`agy`")


def default_command(id_):
    """条目里写的启动程序：能直接按名字找到就写名字；找不到就写 %APPDATA%\\npm 下的垫片（按名字）。"""
    if shutil.which(id_) or not os.path.exists(os.path.join(os.environ.get("APPDATA", ""), "npm", id_ + ".exe")):
        return id_
    return os.path.join(os.environ.get("APPDATA", ""), "npm", id_ + ".exe").replace("\\", "/")


def cfg_min(id_, cmd):
    return "%s:{detectCmd:`%s`,promptInjectionMode:`stdin-after-start`}," % (id_, cmd)


def spec_name_of(id_):
    name = re.sub(r"[^A-Za-z0-9]", "", id_)
    return name[:1].upper() + name[1:] + "AgentSpecOrca"


def spec_text(a):
    """主进程里的「智能体条目」：怎么启动、怎么给设定、有哪些权限档。写法照 1.4.290 那版。"""
    id_, cmd = a["id"], a["cmd"]
    env = re.sub(r"[^A-Za-z0-9]", "", id_).upper() + "_HOME"
    instr = "instructions:kC(async({text:e})=>({sessionMeta:{%s:{systemPrompt:e}},takesSessionMeta:()=>!0}))," % id_
    text = (
        "%s={agent:`%s`,command:`%s`,args:()=>[`--acp`],env:{},dialect:{},loginCommand:[],"
        "account:H7(`%s`,e=>(0,_.join)(e,`.%s`)),"
        "installDirectories:({homePath:e})=>[(0,_.join)(e,`.local`,`bin`)],minimumVersions:[],"
        "permissionModeConfig:{values:{ask:`default`,\"full-access\":`fullAccess`}},"
        "modelDiscovery:{kind:`session`,listingNamesConfiguredModel:!1},%s"
        "transcriptImport:null,"
        "sessionHistory:{rowAgents:[],rowSessionId:e=>e.handle.nativeId,parseResumeArgs:()=>null},"
        "keepsEverySession:!1};" % (spec_name_of(id_), id_, cmd, env, id_, instr)
    )
    return text


def sites():
    """每一处登记：(原文前半, 原文后半, 每个条目往中间插的一段)。"""
    W, L, C, I = "{W}", "{label}", "{cmd}", "{icon}"
    return [
        # ------------------------------------------------------------------ 共享代码
        ("shared/agent-launch/catalog/tui-agent-config*.js", "共享 配置表", [(
            "preflightTrust: 'qoder-cn'\n    },\n", "",
            "    %s: {\n        detectCmd: '%s',\n        promptInjectionMode: 'stdin-after-start'\n    },\n" % (W, C))]),
        ("shared/agent-launch/catalog/tui-agent-display-names*.js", "共享 显示名", [(
            "    'qoder-cn': 'Qoder CLI China',\n", "", "    %s: '%s',\n" % (W, L))]),
        ("shared/agent-launch/permissions/agent-chat-permission-support.js", "共享 原生聊天名单+权限档", [
            ("    'dsh',\n    'qoder-cn'", "\n];", ",\n    '%s'" % W),
            ("    'qoder-cn': ACP_CHAT_PERMISSION_MODES", "\n};", ",\n    %s: ACP_CHAT_PERMISSION_MODES" % W)]),
        ("shared/bots/bot-record-schemas.js", "共享 bot 可用智能体", [(
            "    'dsh',\n    'qoder-cn'", "\n];", ",\n    '%s'" % W)]),
        ("shared/agent-launch/catalog/tui-agent-selection*.js", "共享 可选智能体名单", [(
            "    'qoder-cn',\n", "", "    '%s',\n" % W)]),
        ("shared/agent-launch/permissions/tui-agent-permissions*.js", "共享 全权限启动参数", [(
            "    'qoder-cn': '--dangerously-skip-permissions',\n", "", "    %s: '--dangerously-skip-permissions',\n" % W)]),
        ("shared/skills/installation/skills-cli-agent-keys.js", "共享 技能工具名对照", [(
            "    'qoder-cn': 'qoder-cn',\n", "", "    %s: null,\n" % W)]),
        # ------------------------------------------------------------------ 主进程（解包目录）
        ("main/chunks/node-daemon-startup-*.js", "主进程常驻服务 显示名+名单+权限档", [
            ("codebuddy:`CodeBuddy`,", "openclaude:`OpenClaude`,", "%s:`%s`," % (W, L)),
            ("`dsh`,`qoder-cn`", "],er=", ",`%s`" % W),
            ("dsh:A,\"qoder-cn\":A", "};function tr(e)", ",%s:A" % W),
            ("\"qoder-cn\":`--dangerously-skip-permissions`,", "", "%s:`--dangerously-skip-permissions`," % W)]),
        ("main/chunks/node-workers-zod-startup-*.js", "后台任务 bot 可用智能体", [(
            "`codebuddy`,`dsh`,`qoder-cn`", "],xl=", ",`%s`" % W)]),
        ("main/chunks/node-scanner-startup-*.js", "主进程 配置表", [(
            CFG_ANCHOR[:2], CFG_ANCHOR[2:], cfg_min(W, C))]),
        ("renderer/assets/markdown-preview-document.worker-*.js", "预览 显示名", [(
            "\"qoder-cn\":`Qoder CLI China`,", "gemini:`Gemini`,", "%s:`%s`," % (W, L))]),
        # ------------------------------------------------------------------ 界面（解包目录）
        ("renderer/assets/client-*.js", "界面 配置表+显示名+名单+图标以外的各处", [
            (CFG_ANCHOR[:2], CFG_ANCHOR[2:], cfg_min(W, C)),
            ("\"qoder-cn\":`Qoder CLI China`,", "gemini:`Gemini`,antigravity:`Antigravity`,aider:`Aider`,",
             "%s:`%s`," % (W, L)),
            ("\"qoder-cn\":`--dangerously-skip-permissions`,", "gemini:`--yolo`,",
             "%s:`--dangerously-skip-permissions`," % W),
            ("`codebuddy`,`dsh`,`qoder-cn`", "],FCe=", ",`%s`" % W),
            ("dsh:vv,\"qoder-cn\":vv", "};function ICe(e)", ",%s:vv" % W),
            ("`codebuddy`,`dsh`,`qoder-cn`", "],GIe=", ",`%s`" % W),
            ("muse.dsh.reasonix.qoder.qoder-cn", ".zcode.pi", ".%s" % W),
            ("qoder:`qoder`,\"qoder-cn\":`qoder-cn`,", "gemini:`gemini`,", "%s:`%s`," % (W, C)),
            ("\"qoder-cn\":null", "};function iWe(", ",%s:null" % W),
            ("qoderclicn:`Qoder CLI China`,", "gemini:`Gemini`,", "%s:`%s`," % (W, L)),
            ("\"qoder-cn\":!0,", "gemini:!0,antigravity:!0,aider:!0,", "%s:!0," % W)]),
        ("renderer/assets/code-font-smoothing-*.js", "界面 图标", [(
            "", "codebuddy:`data:image/png;base64,", "%s:`%s`," % (W, I))]),
        ("renderer/assets/agent-catalog-*.js", "界面 智能体目录", [(
            "{id:`qoder-cn`,label:u(`auto.lib.agent.catalog.qoder_cn_label`,`Qoder CLI China`),"
            "cmd:`qoderclicn`,homepageUrl:`https://docs.qoder.cn/cli/overview`},", "",
            "{id:`%s`,label:u(`auto.lib.agent.catalog.%%s_label`,`%%s`),cmd:`%%s`,searchAliases:[`%%s`,`%%s`]"
            ",homepageUrl:`%%s`}," % W)]),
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


def parse_map(items):
    out = {}
    for item in items or []:
        if "=" in item:
            k, v = item.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--resources", required=True)
    ap.add_argument("--packed-out", required=True)
    ap.add_argument("--agents", default="", help="一次登记多个条目，逗号分隔，顺序即下拉框里的顺序")
    ap.add_argument("--command", action="append", default=[], help="id=启动程序，可重复")
    ap.add_argument("--label", action="append", default=[], help="id=显示名，可重复")
    ap.add_argument("--icon-file", action="append", default=[],
                    help="id=图标 dataURI 文本文件，可重复；只加一个条目时也可以直接写文件")
    # 旧写法
    ap.add_argument("--id", default="")
    ap.add_argument("--cmd", default="")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    ids = [s.strip() for s in a.agents.split(",") if s.strip()] or ([a.id] if a.id else ["workbuddy"])
    cmds, labels, icons = parse_map(a.command), parse_map(a.label), parse_map(a.icon_file)
    if a.id:  # 旧写法只管一个条目
        cmds = {a.id: a.cmd} if a.cmd else {}
        icons = {a.id: icons.get(a.id) or a.icon_file[0]} if (a.icon_file and "=" not in a.icon_file[0]) or a.id in icons else {}
        labels = {}

    agents, problems = [], []
    for id_ in ids:
        if not re.match(r"^[a-z][a-z0-9_]{1,31}$", id_):
            problems.append("id 只能用小写字母、数字、下划线：%r" % id_)
            continue
        known = KNOWN.get(id_, {})
        cmd = cmds.get(id_) or default_command(id_)
        label = labels.get(id_) or known.get("label") or id_
        if any(ch in label + cmd for ch in "`$\\"):
            problems.append("%s：显示名或启动程序里有不能用的字符（反引号、$、反斜杠、空格）：%r %r" % (id_, label, cmd))
        icon = icons.get(id_)
        if not icon:
            icon = next((os.path.join(REPO, p) for p in known.get("icons", []) if os.path.exists(os.path.join(REPO, p))), "")
        icon_text = open(icon, encoding="utf-8").read().strip() if icon and os.path.exists(icon) else ""
        if not icon_text:
            problems.append("%s：没有图标（--icon-file %s=图标文件）" % (id_, id_))
        agents.append({"id": id_, "cmd": cmd, "label": label, "icon": icon_text,
                       "home": known.get("home") or "https://example.com"})
    if problems:
        print("参数有问题：")
        for p in problems:
            print("   " + p)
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

    # 名单里已经有的条目不再重复加
    ms = packed(MAIN_STARTUP)
    skip = [x["id"] for x in agents if spec_name_of(x["id"]) + "=" in ms]
    agents = [x for x in agents if x["id"] not in skip]
    if skip:
        print("名单里已经有 %s，这几个不再重复加" % "、".join(skip))
    if not agents:
        return 0
    # 新条目用到的三个辅助名在这版里必须存在
    for token in ("function H7(", "kC=e=>({eachStart:!1", "(0,_.join)("):
        if ms.count(token) < 1:
            print("主进程里找不到 %r，这版 Orca 的写法变了，停手" % token)
            return 2

    jobs = [(unpacked, "/" + p, note, ops) for p, note, ops in sites()]
    jobs += [
        (None, PRELOAD, "预加载 配置表+名单+权限", [
            ("\tcodebuddy: {\n\t\tdetectCmd: \"codebuddy\",", "",
             "\t%s: {\n\t\tdetectCmd: \"%s\",\n\t\tpromptInjectionMode: \"stdin-after-start\"\n\t},\n" % ("{W}", "{cmd}")),
            ("\t\"dsh\",\n\t\"qoder-cn\"", "\n];", ",\n\t\"%s\"" % "{W}"),
            ("\tdsh: ACP_CHAT_PERMISSION_MODES,\n\t\"qoder-cn\": ACP_CHAT_PERMISSION_MODES", "\n};",
             ",\n\t%s: ACP_CHAT_PERMISSION_MODES" % "{W}"),
            ("\t\"qoder-cn\": \"--dangerously-skip-permissions\",\n", "", "\t%s: \"--dangerously-skip-permissions\",\n" % "{W}")]),
        (None, MAIN_STARTUP, "主进程 条目定义+名单+显示名", [
            ("codebuddy:`codebuddy`,", "openclaude:`openclaude`,", "%s:`%s`," % ("{W}", "{cmd}")),
            ("var xFr={claude:`Claude`,codebuddy:`CodeBuddy`,", "", "%s:`%s`," % ("{W}", "{label}")),
            ("", "var tGr=[", "{spec}"),
            ("aWr,CWr,HWr,QWr", "];function nGr(e){return tGr.find(", ",%s" % "{spec_name}")]),
        (None, LAZY_MISC, "主进程 不自动起会话名", [(
            "`dsh`,`qoder-cn`", "].includes(r.provider))return null", ",`%s`" % "{W}")]),
        (None, WORKERS, "后台任务 技能归属", [(
            "\"qoder-cn\":null", "};function Rr(", ",%s:null" % "{W}")]),
    ]

    failed, changed = [], []
    for root, pattern, note, ops in jobs:
        if root:
            path = one(root, pattern.lstrip("/"), ops[0][0] + ops[0][1])
            if not path:
                failed.append("%s：找不到文件 %s" % (note, pattern))
                continue
            text = open(path, encoding="utf-8", newline="").read()
        else:
            path = os.path.join(a.packed_out, pattern.replace("/", os.sep))
            text = packed(pattern)
        new = text
        for head, tail, piece in ops:
            old = head + tail
            n = new.count(old)
            if n != 1:
                failed.append("%s：原文出现 %d 次（应恰好 1 次）：%r" % (note, n, old[:60]))
                continue
            middle = ""
            for x in agents:
                text = piece.replace("{spec_name}", spec_name_of(x["id"])).replace("{spec}", spec_text(x)) \
                    .replace("{W}", x["id"]).replace("{cmd}", x["cmd"]).replace("{label}", x["label"]) \
                    .replace("{icon}", x["icon"])
                if "%s" in text:   # 智能体目录：显示名、启动程序、别名、主页
                    text = text % (x["id"], x["label"], x["cmd"], x["id"], x["label"], x["home"])
                middle += text
            new = new.replace(old, head + middle + tail)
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
    print("已登记 %s，共写入 %d 个文件：" % ("、".join(x["label"] for x in agents), len(changed)))
    for p, _ in changed:
        print("   " + os.path.relpath(p, a.resources))
    return 0


if __name__ == "__main__":
    sys.exit(main())
