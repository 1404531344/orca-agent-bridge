# -*- coding: utf-8 -*-
r"""inject_agent.py — 把一个 Orca 名单里没有的智能体登记进 Orca（幂等）。

每个后加的智能体都是独立的一项：它可以是 Orca 里的第一个（--chain 为空），
也可以接在已有的后面（--chain 按顺序列出 Orca 名单里已有的后加智能体）。
登记的位置和 Orca 自带条目一一对应：主进程名单、显示名、配置表、权限名单、
bot 可用名单、渲染层目录 / 图标 / 启动名单，以及「走原生聊天」的几处判定。

文件名按通配符查找；每处原文必须恰好出现 1 次，否则该文件不动并报出来。
只支持没有连字符的 id（Orca 的名单里它被直接当作代码里的名字用）。

    python inject_agent.py --id qwenwork --label 千问办公 --command qwenwork --home https://qwenwork.cn
    python inject_agent.py --chain-json "[{...}]" --id myagent --label 我的智能体 --command myagent
    python inject_agent.py ... --dry-run          # 只报告，不写文件

--chain-json：Orca 名单里已有的后加智能体，按名单顺序，例如
    [{"id":"doubao","label":"豆包","cmd":"doubao","home":"https://www.doubao.com"}]

替换规则的写法：
    原文本可以是一个字符串，或几个已知版本的候选（取恰好出现 1 次的那个）；
    新文本以 @append: 开头表示「保留原文本，在它后面紧接加上」。
"""
import argparse
import glob
import json
import os
import re
import shutil
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

APPEND = "@append:"
CB_ENTRY = ("{id:`codebuddy`,label:c(`auto.lib.agent.catalog.codebuddy_label`,`%s`),"
            "cmd:`codebuddy`,homepageUrl:`https://www.codebuddy.ai/cli`},")


def js_str(value):
    """写进代码里的字符串：能用反引号就用反引号（和 Orca 自带条目一致），否则用双引号。"""
    value = str(value)
    if "`" not in value and "${" not in value:
        return "`" + value + "`"
    return json.dumps(value, ensure_ascii=False)


def js_path(value):
    return str(value).replace("\\", "/")


def pick(ops):
    """一组规则里用来认文件的文字。"""
    keys = []
    for op in ops:
        keys.extend(op[0] if isinstance(op[0], list) else [op[0]])
        if not op[1].startswith(APPEND):
            keys.append(op[1])
    return keys


def jobs(chain, new, label, command, args, home, icon):
    """(位置, 文件通配符, 说明, [(原文, 新文本)])。位置：U=解包目录，P=打包目录，R=渲染层按内容查找。"""
    spec = spec_name(new)
    cmd = js_path(command)
    cmd_lit = js_str(cmd)
    args_lit = json.dumps([js_path(a) for a in args], ensure_ascii=False)
    dom = domain(home)
    cat = (lambda i, lb, c, h: "{id:`%s`,label:c(`auto.lib.agent.catalog.%s_label`,`%s`),cmd:`%s`,"
            "searchAliases:[`%s`,`%s`]%s}," % (i, i, lb, js_path(c), i, lb,
                                              ",homepageUrl:`%s`" % h if h else ""))
    cfg = (lambda i, c: "%s:{detectCmd:`%s`,promptInjectionMode:`stdin-after-start`}," % (i, js_path(c)))
    # shared 目录下的配置表是分多行、用单引号写的
    cfg_ml = (lambda i, c: "%s: {\n        detectCmd: '%s',\n        promptInjectionMode: 'stdin-after-start'\n    },\n"
              % (i, js_path(c)))
    instr = ("instructions:QM(async({text:e})=>({sessionMeta:{%s:{systemPrompt:e}},takesSessionMeta:()=>!0})),"
             % new)
    SPEC = (
        "%s={agent:`%s`,command:%s,args:()=>%s,env:{},dialect:{},loginCommand:[],"
        "account:fA(`%s_HOME`,e=>(0,u.join)(e,`.%s`)),"
        "installDirectories:({homePath:e})=>[(0,u.join)(e,`.local`,`bin`)],minimumVersions:[],"
        "permissionModeConfig:{values:{ask:`default`,\"full-access\":`fullAccess`}},"
        "modelDiscovery:{kind:`session`,listingNamesConfiguredModel:!1},%s"
        "transcriptImport:null,"
        "sessionHistory:{rowAgents:[],rowSessionId:e=>e.handle.nativeId,parseResumeArgs:()=>null},"
        "keepsEverySession:!1};" % (spec, new, cmd_lit, args_lit, env_name(new), new, instr)
    )
    first = not chain                 # Orca 里还没有任何后加智能体：新条目是第一个
    p = chain[-1] if chain else None  # 否则接在名单里最后一个的后面
    pid, plabel = (p["id"], p["label"]) if p else ("", "")
    pcmd, phome = ((p.get("cmd") or p["id"]), p.get("home") or "") if p else ("", "")
    cfg_p = cfg(pid, pcmd)
    cb_cfg = "codebuddy:{detectCmd:`codebuddy`"
    U, P, R = "U", "P", "R"
    out = [
        # ---------------------------------------------------------------- shared
        (U, "shared/agent-launch/catalog/tui-agent-config*.js", "shared 配置表", [(
            "codebuddy: {\n",
            "%s: {\n        detectCmd: '%s',\n        promptInjectionMode: 'stdin-after-start'\n    },\n    codebuddy: {\n"
            % (new, cmd))] if first else [(cfg_ml(pid, pcmd), cfg_ml(new, cmd) + cfg_ml(pid, pcmd))]),
        (U, "shared/agent-launch/catalog/tui-agent-display-names*.js", "shared 显示名", [(
            ["codebuddy: 'WorkBuddy',\n", "codebuddy: 'CodeBuddy',\n"], APPEND + "    %s: '%s',\n" % (new, label))]
            if first else [("    %s: '%s',\n" % (pid, plabel),
                            "    %s: '%s',\n    %s: '%s',\n" % (pid, plabel, new, label))]),
        (U, "shared/agent-launch/permissions/agent-chat-permission-support.js", "shared 原生聊天名单", [
            ("    'codebuddy',\n    'dsh'\n];", "    'codebuddy',\n    'dsh',\n    '%s'\n];" % new),
            ("    dsh: ACP_CHAT_PERMISSION_MODES\n};",
             "    dsh: ACP_CHAT_PERMISSION_MODES,\n    %s: ACP_CHAT_PERMISSION_MODES\n};" % new),
        ] if first else [
            ("    '%s'\n];" % pid, "    '%s',\n    '%s'\n];" % (pid, new)),
            ("    %s: ACP_CHAT_PERMISSION_MODES\n};" % pid,
             "    %s: ACP_CHAT_PERMISSION_MODES,\n    %s: ACP_CHAT_PERMISSION_MODES\n};" % (pid, new)),
        ]),
        (U, "shared/bots/bot-record-schemas.js", "bot 可用智能体", [(
            "    'codebuddy',\n    'dsh'\n];" if first else "    '%s'\n];" % pid,
            "    'codebuddy',\n    'dsh',\n    '%s'\n];" % new if first else "    '%s',\n    '%s'\n];" % (pid, new))]),
        (U, "shared/ai-vault/contracts/ai-vault-types.js", "会话历史", [
            ("    'kiro',\n    'dsh'\n];", "    'kiro',\n    'dsh',\n    '%s'\n];" % new),
            ("    dsh: 'DeepSeek Harness'\n};", "    dsh: 'DeepSeek Harness',\n    %s: '%s'\n};" % (new, label)),
        ] if first else [
            ("    '%s'\n];" % pid, "    '%s',\n    '%s'\n];" % (pid, new)),
            ("    %s: '%s'\n};" % (pid, plabel), "    %s: '%s',\n    %s: '%s'\n};" % (pid, plabel, new, label)),
        ]),
        # ---------------------------------------------------------------- 主进程解包目录
        (U, "main/chunks/node-workers-startup-*.js", "workers bot 名单", [(
            "`codebuddy`,`dsh`],Ree=" if first else "`%s`],Ree=" % pid,
            "`codebuddy`,`dsh`,`%s`],Ree=" % new if first else "`%s`,`%s`],Ree=" % (pid, new))]),
        # ---------------------------------------------------------------- 渲染层
        (U, "renderer/assets/tui-agent-config-*.js", "渲染层配置表", [(cb_cfg, cfg(new, cmd) + cb_cfg)]),
        (U, "renderer/assets/tui-agent-display-names-*.js", "渲染层显示名", [(
            ["codebuddy:`CodeBuddy`,", "codebuddy:`WorkBuddy`,"], APPEND + "%s:`%s`," % (new, label))]
            if first else [("%s:`%s`,openclaude:" % (pid, plabel),
                            "%s:`%s`,%s:`%s`,openclaude:" % (pid, plabel, new, label))]),
        (U, "renderer/assets/code-font-smoothing-*.js", "渲染层图标", [(
            "codebuddy:`data:image/png;base64," if first else "%s:`data:image/png;base64," % pid,
            "%s:`%s`,codebuddy:`data:image/png;base64," % (new, icon) if first
            else "%s:`%s`,%s:`data:image/png;base64," % (new, icon, pid))]),
        (U, "renderer/assets/agent-session-option-launch-*.js", "渲染层原生聊天名单+权限", [
            ("`codebuddy`,`dsh`],To=" if first else "`%s`],To=" % pid,
             "`codebuddy`,`dsh`,`%s`],To=" % new if first else "`%s`,`%s`],To=" % (pid, new)),
            ("codebuddy:Y,dsh:X};" if first else ",%s:X};" % pid,
             "codebuddy:Y,dsh:X,%s:X};" % new if first else ",%s:X,%s:X};" % (pid, new)),
        ]),
        (U, "renderer/assets/repo-removal-*.js", "渲染层 bot 名单", [(
            "`codebuddy`,`dsh`],_h=" if first else "`%s`],_h=" % pid,
            "`codebuddy`,`dsh`,`%s`],_h=" % new if first else "`%s`,`%s`],_h=" % (pid, new))]),
        (U, "renderer/assets/store-*.js", "渲染层已知智能体", [(
            "codebuddy:!0," if first else "%s:!0," % pid,
            "codebuddy:!0,%s:!0," % new if first else "%s:!0,%s:!0," % (pid, new))]),
        # ---------------------------------------------------------------- 打包工作副本
        (P, "out/preload/index.js", "preload 配置+名单+权限", [
            ("\tcodebuddy: {\n\t\tdetectCmd: \"codebuddy\"," if first else "\t%s: {\n\t\tdetectCmd: \"%s\",\n\t\tpromptInjectionMode: \"stdin-after-start\"\n\t},\n" % (pid, pcmd),
             "\t%s: {\n\t\tdetectCmd: \"%s\",\n\t\tpromptInjectionMode: \"stdin-after-start\"\n\t},\n\tcodebuddy: {\n\t\tdetectCmd: \"codebuddy\"," % (new, cmd) if first
             else "\t%s: {\n\t\tdetectCmd: \"%s\",\n\t\tpromptInjectionMode: \"stdin-after-start\"\n\t},\n" % (new, cmd)
                  + "\t%s: {\n\t\tdetectCmd: \"%s\",\n\t\tpromptInjectionMode: \"stdin-after-start\"\n\t},\n" % (pid, pcmd)),
            ("\t\"codebuddy\",\n\t\"dsh\"\n];" if first else "\t\"%s\"\n];" % pid,
             "\t\"codebuddy\",\n\t\"dsh\",\n\t\"%s\"\n];" % new if first else "\t\"%s\",\n\t\"%s\"\n];" % (pid, new)),
            ("\tcodebuddy: CLAUDE_CHAT_PERMISSION_MODES,\n\tdsh: ACP_CHAT_PERMISSION_MODES\n};" if first
             else "\t%s: ACP_CHAT_PERMISSION_MODES\n};" % pid,
             "\tcodebuddy: CLAUDE_CHAT_PERMISSION_MODES,\n\tdsh: ACP_CHAT_PERMISSION_MODES,\n\t%s: ACP_CHAT_PERMISSION_MODES\n};" % new if first
             else "\t%s: ACP_CHAT_PERMISSION_MODES,\n\t%s: ACP_CHAT_PERMISSION_MODES\n};" % (pid, new)),
        ]),
        (P, "out/main/chunks/main-startup-*.js", "main 显示名+智能体条目", [
            # 这版 Orca（1.4.290）原版里没有这一处，显示名由 daemon 那个文件提供，所以缺失时只提示、不算失败。
            (["codebuddy:`WorkBuddy`,", "codebuddy:`CodeBuddy`,"], APPEND + "%s:`%s`," % (new, label), "optional")
            if first else (",%s:`%s`," % (pid, plabel), ",%s:`%s`,%s:`%s`," % (pid, plabel, new, label), "optional"),
            ("codebuddy:`codebuddy`,", "codebuddy:`codebuddy`,%s:`%s`," % (new, new)),
            ("var Ubr=[", SPEC + "var Ubr=[", "done:" + spec + "="),
            ("sbr,Tbr,Bbr];", "sbr,Tbr,Bbr,%s];" % spec) if first
            else (spec_name(pid) + "];", "%s,%s];" % (spec_name(pid), spec)),
        ]),
        (P, "out/main/chunks/main-lazy-misc-*.js", "main 不自动起会话名", [(
            "`cline`,`devin`,`codebuddy`,`dsh`].includes(a.provider)" if first else "`%s`].includes(a.provider)" % pid,
            "`cline`,`devin`,`codebuddy`,`dsh`,`%s`].includes(a.provider)" % new if first
            else "`%s`,`%s`].includes(a.provider)" % (pid, new))]),
    ]
    # 主进程 daemon 文件：配置表、显示名、名单、权限
    if first:
        shown = (["codebuddy:`WorkBuddy`", "codebuddy:`CodeBuddy`"], APPEND + ",%s:`%s`" % (new, label))
    else:
        shown = (",%s:`%s`" % (pid, plabel), ",%s:`%s`,%s:`%s`" % (pid, plabel, new, label))
    daemon_ops = [(cb_cfg, cfg(new, cmd) + cb_cfg)]
    if new == "doubao":  # 加豆包时顺带把 Orca 自带的 WorkBuddy 显示名改对
        daemon_ops.append((["codebuddy:`WorkBuddy`,doubao:`豆包`", "codebuddy:`CodeBuddy`"],
                           "codebuddy:`WorkBuddy`,doubao:`豆包`"))
    daemon_ops += [shown,
                   ("`codebuddy`,`dsh`],pne=" if first else "`%s`],pne=" % pid,
                    "`codebuddy`,`dsh`,`%s`],pne=" % new if first else "`%s`,`%s`],pne=" % (pid, new)),
                   ("codebuddy:Dm,dsh:Om};" if first else ",%s:Om};" % pid,
                    "codebuddy:Dm,dsh:Om,%s:Om};" % new if first else ",%s:Om,%s:Om};" % (pid, new))]
    # 渲染层目录：条目本身，以及（有主页时）主页地址表里的一项
    if first:
        catalog_ops = [([CB_ENTRY % "CodeBuddy", CB_ENTRY % "WorkBuddy"], APPEND + cat(new, label, command, home))]
        site = "codebuddy:`codebuddy.ai`"
    else:
        catalog_ops = [(cat(pid, plabel, pcmd, phome), cat(new, label, command, home) + cat(pid, plabel, pcmd, phome))]
        site = "codebuddy:`codebuddy.ai`," + "".join(
            "%s:`%s`," % (c["id"], domain(c.get("home"))) for c in chain if c.get("home"))
    if home:
        catalog_ops.append((site, APPEND + "%s%s:`%s`%s" % ("," if first else "", new, dom, "" if first else ",")))
    out[5:5] = [(U, "main/chunks/node-daemon-startup-*.js", "daemon 配置+显示名+名单", daemon_ops)]
    out[9:9] = [(U, "renderer/assets/agent-catalog-*.js", "渲染层目录", catalog_ops)]

    # 「走原生聊天」的 5 处判定。名单里已有的后加智能体（ids）在这里是连着写的，
    # 例如 e===`doubao`||e===`qwenwork`；新条目加在这串的最后。
    ids = [c["id"] for c in chain]
    head = "function T(e,t){"
    joined = lambda fmt: "".join(fmt % i for i in ids)  # noqa: E731
    rest = lambda fmt: "".join(fmt % i for i in ids[1:])  # noqa: E731
    native = [
        ("选择器允许进入候选名单",
         "codebuddy.jcode" + joined(".%s") + "`.split(",
         "codebuddy.jcode" + joined(".%s") + ".%s`.split(" % new),
        ("渲染层判定走原生聊天",
         "function rr(e){return e===`claude`||e===`codex`" + joined("||e===`%s`") + "}",
         "function rr(e){return e===`claude`||e===`codex`" + joined("||e===`%s`") + "||e===`%s`}" % new),
        ("原生聊天开关放行",
         head + "let n=e?.nativeChatProviders?.[t];" if first
         else head + "if(t===`%s`" % ids[0] + rest("||t===`%s`") + ")return!0;",
         head + "if(t===`%s`)return!0;let n=e?.nativeChatProviders?.[t];" % new if first
         else head + "if(t===`%s`" % ids[0] + rest("||t===`%s`") + "||t===`%s`)return!0;" % new),
        ("候选行强制包含",
         "i.length===0&&a.size===0&&r.length===0&&"
         "i.push(...o.filter(t=>c(t)&&e.hostChatAnswer(t)===`yes`));" if first
         else "i.includes(`%s`)||i.push(`%s`);" % (ids[0], ids[0])
         + "".join("i.includes(`%s`)||i.push(`%s`);" % (i, i) for i in ids[1:]),
         APPEND + "i.includes(`%s`)||i.push(`%s`);" % (new, new)),
        ("不标记为待设置",
         "...!e.detectedOnHost?.includes(t)" if first
         else "...t!==`%s`&&" % ids[0] + rest("t!==`%s`&&") + "!e.detectedOnHost?.includes(t)",
         "...t!==`%s`&&!e.detectedOnHost?.includes(t)" % new if first
         else "...t!==`%s`&&" % ids[0] + rest("t!==`%s`&&")
         + "t!==`%s`&&!e.detectedOnHost?.includes(t)" % new),
    ]
    out += [(R, "", "渲染层目录 " + note, [(old, new)]) for note, old, new in native]
    for i, e in enumerate(out):
        if len(e) != 4:
            raise ValueError("第 %d 条登记规则的结构不对（应有 4 项，实际 %d）：%r" % (i + 1, len(e), e[:3]))
    return out




def spec_name(agent_id):
    return re.sub(r"[^A-Za-z0-9]", "", agent_id)[:1].upper() + re.sub(r"[^A-Za-z0-9]", "", agent_id)[1:] + "AgentSpecOrca"


def env_name(agent_id):
    return re.sub(r"[^A-Za-z0-9]", "_", agent_id).upper()


def domain(home):
    m = re.match(r"^[a-z]+://(?:www\.)?([^/]+)", home or "", re.I)
    return m.group(1).lower() if m else ""


def read(path):
    with open(path, "r", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        return fh.read()


def candidates(where, pattern, roots, ops):
    if where == "R":
        hits = [p for p in glob.glob(os.path.join(roots["U"], "renderer", "assets", "*.js"))
                if ".bak-" not in os.path.basename(p)]
    else:
        hits = [p for p in glob.glob(os.path.join(roots[where], pattern.replace("/", os.sep)))
                if ".bak-" not in os.path.basename(p)]
    # 同名前缀的文件不止一个、或者要按内容查找时，只留「内容里确实有目标文字」的那个
    if len(hits) != 1:
        keys = pick(ops)
        hits = [p for p in hits if any(k in read(p) for k in keys)]
    return hits


def apply(path, ops, dry, stamp, tag):
    """返回 (状态, 说明)。状态：done / skip / fail / todo。"""
    data = read(path)
    orig = data
    for op in ops:
        old, new = op[0], op[1]
        optional = len(op) > 2 and op[2] == "optional"
        appending = new.startswith(APPEND)
        cands = old if isinstance(old, list) else [old]
        done_mark = (op[2][len("done:"):] if len(op) > 2 and op[2].startswith("done:")
                     else cands[0] + new[len(APPEND):] if appending else new)
        if done_mark in data:
            continue
        # 候选里挑第一个恰好出现 1 次的；出现多次说明锚点不够精确，不能硬替换
        hit = next((c for c in cands if data.count(c) == 1), None)
        if hit is None:
            if optional:
                continue
            return "fail", "原文出现 %d 次：%r" % (max(data.count(c) for c in cands), cands[0][:60])
        data = data.replace(hit, hit + new[len(APPEND):] if appending else new, 1)
    if data == orig:
        return "skip", "已是最终状态"
    if dry:
        return "todo", "需要改动"
    shutil.copy2(path, path + ".bak-%s-%s" % (tag, stamp))
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        fh.write(data)
    return "done", "已写入"


def run_inject(chain, a, roots, dry, tag):
    """执行登记，返回 (失败的说明列表, 改动/待改动的文件数)。"""
    fails = []
    changed = 0
    stamp = time.strftime("%Y%m%d_%H%M%S")
    for where, pattern, note, ops in jobs(chain, a.id, a.label, a.command, a.args, a.home, a.icon):
        paths = candidates(where, pattern, roots, ops)
        if len(paths) != 1:
            fails.append("%s：应命中 1 个 %s，实际 %d 个" % (note, pattern, len(paths)))
            continue
        st, msg = apply(paths[0], ops, dry, stamp, tag)
        if st == "fail":
            fails.append("%s（%s）：%s" % (note, os.path.basename(paths[0]), msg))
        elif st != "skip":
            changed += 1
        print("  [%s] %s  (%s)%s" % (st, note, os.path.basename(paths[0]), "" if st != "fail" else " " + msg))
    return fails, changed


def load_icon(path):
    """图标：data URI 文本文件、PNG 图片，或内置的通用图标。"""
    if path and os.path.exists(path):
        with open(path, "rb") as fh:
            raw = fh.read()
        if raw.lstrip().startswith(b"data:image"):
            return raw.decode("ascii").strip()
        if raw[:8] == b"\x89PNG\r\n\x1a\n":
            import base64
            return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
    return default_icon()


def default_icon():
    """没有图标时现画一个：深色圆底 + id 的首字母。"""
    import base64
    import io
    try:
        from PIL import Image, ImageDraw
        img = Image.new("RGBA", (96, 96), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse((2, 2, 94, 94), fill=(52, 120, 246, 255))
        return "data:image/png;base64," + base64.b64encode(_png_bytes(img)).decode("ascii")
    except Exception:
        return GENERIC_ICON


def _png_bytes(img):
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# 1x1 透明 PNG：只有 PIL 不可用时才会用到
GENERIC_ICON = ("data:image/png;base64,"
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chain-json", default="[]",
                    help="Orca 名单里已有的后加智能体，按顺序的 JSON 数组：[{id,label,cmd,home}]")
    ap.add_argument("--id", required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--command", required=True)
    ap.add_argument("--args", default='["--acp"]', help="JSON 数组")
    ap.add_argument("--home", default="")
    ap.add_argument("--icon", default="")
    ap.add_argument("--packed", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "asar_packed"))
    ap.add_argument("--unpacked", default=os.path.expandvars(
        r"%LOCALAPPDATA%\Programs\orca\resources\app.asar.unpacked\out"))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if not re.match(r"^[a-z][a-z0-9_]{1,31}$", a.id):
        print("id 只能用小写字母、数字、下划线，且以字母开头，2–32 个字符：%r" % a.id)
        return 2
    if any(ch in a.label for ch in "`\\"):
        print("显示名里不能有反引号或反斜杠：%r" % a.label)
        return 2
    try:
        a.args = json.loads(a.args)
        assert isinstance(a.args, list)
    except Exception:
        print("--args 必须是 JSON 数组，例如 [\"--acp\"]")
        return 2
    try:
        chain = json.loads(a.chain_json)
        assert isinstance(chain, list)
    except Exception:
        print("--chain-json 必须是 JSON 数组")
        return 2
    if a.id in [c["id"] for c in chain]:
        print("「%s」已经在名单里，不用重复登记。" % a.id)
        return 0
    a.icon = load_icon(a.icon)
    roots = {"U": a.unpacked, "P": a.packed}
    print("名单里已有的后加智能体：%s" % ("、".join(c["id"] for c in chain) or "无（它将是第一个）"))
    fails, changed = run_inject(chain, a, roots, a.dry_run, "agent-" + a.id)
    if fails:
        print("\n==== 失败 ====")
        for f in fails:
            print("  !! " + f)
        return 1
    print("\n%s" % ("需要改动 %d 个文件，其余已是最终状态" % changed if a.dry_run else
                    "完成：本次改动 %d 个文件，其余已是最终状态" % changed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
