# -*- coding: utf-8 -*-
"""inject_agent.py — 把一个 Orca 名单里没有的智能体登记进 Orca（幂等）。

新条目接在「名单里最后一个自定义智能体」（--after 指定的 id）后面，要加的位置和
豆包、千问办公完全对应：主进程名单、显示名、配置表、权限名单、bot 可用名单、
渲染层目录 / 图标 / 启动名单，以及「走原生聊天」的几处判定。

文件名按通配符查找；每处原文必须恰好出现 1 次，否则该文件不动并报出来。
只支持没有连字符的 id（Orca 的名单里它被直接当作代码里的名字用）。

    python inject_agent.py --after qwenwork --after-label 千问办公 --after-home https://qwenwork.cn ^
                           --id myagent --label 我的智能体 --command myagent --home https://example.com
    python inject_agent.py ... --dry-run          # 只报告，不写文件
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


def js_str(value):
    """写进代码里的字符串：能用反引号就用反引号（和 Orca 自带条目一致），否则用双引号。"""
    value = str(value)
    if "`" not in value and "${" not in value:
        return "`" + value + "`"
    return json.dumps(value, ensure_ascii=False)


def js_path(value):
    return str(value).replace("\\", "/")


def jobs(prev, prev_label, prev_home, new, label, command, args, home, icon):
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
    cfg_prev, cfg_new = cfg(prev, prev), cfg(new, command)
    out = [
        ("U", "shared/agent-launch/catalog/tui-agent-config*.js", "shared 配置表", [(
            "%s: {\n        detectCmd: '%s',\n        promptInjectionMode: 'stdin-after-start'\n    },\n" % (prev, prev),
            "%s: {\n        detectCmd: '%s',\n        promptInjectionMode: 'stdin-after-start'\n    },\n" % (new, js_path(command))
            + "%s: {\n        detectCmd: '%s',\n        promptInjectionMode: 'stdin-after-start'\n    },\n" % (prev, prev))]),
        ("U", "shared/agent-launch/catalog/tui-agent-display-names*.js", "shared 显示名", [(
            "    %s: '%s',\n" % (prev, prev_label),
            "    %s: '%s',\n    %s: '%s',\n" % (prev, prev_label, new, label))]),
        ("U", "shared/agent-launch/permissions/agent-chat-permission-support.js", "shared 原生聊天名单", [
            ("    '%s'\n];" % prev, "    '%s',\n    '%s'\n];" % (prev, new)),
            ("    %s: ACP_CHAT_PERMISSION_MODES\n};" % prev,
             "    %s: ACP_CHAT_PERMISSION_MODES,\n    %s: ACP_CHAT_PERMISSION_MODES\n};" % (prev, new)),
        ]),
        ("U", "shared/bots/bot-record-schemas.js", "bot 可用智能体", [(
            "    '%s'\n];" % prev, "    '%s',\n    '%s'\n];" % (prev, new))]),
        ("U", "shared/ai-vault/contracts/ai-vault-types.js", "会话历史", [
            ("    '%s'\n];" % prev, "    '%s',\n    '%s'\n];" % (prev, new)),
            ("    %s: '%s'\n};" % (prev, prev_label),
             "    %s: '%s',\n    %s: '%s'\n};" % (prev, prev_label, new, label)),
        ]),
        ("U", "main/chunks/node-daemon-startup-*.js", "daemon 配置+显示名+名单", [
            (cfg_prev, cfg_new + cfg_prev),
            (",%s:`%s`" % (prev, prev_label), ",%s:`%s`,%s:`%s`" % (prev, prev_label, new, label)),
            ("`%s`],pne=" % prev, "`%s`,`%s`],pne=" % (prev, new)),
            (",%s:Om};" % prev, ",%s:Om,%s:Om};" % (prev, new)),
        ]),
        ("U", "main/chunks/node-workers-startup-*.js", "workers bot 名单", [
            ("`%s`],Ree=" % prev, "`%s`,`%s`],Ree=" % (prev, new)),
        ]),
        ("U", "renderer/assets/tui-agent-config-*.js", "渲染层配置表", [(cfg_prev, cfg_new + cfg_prev)]),
        ("U", "renderer/assets/tui-agent-display-names-*.js", "渲染层显示名", [(
            "%s:`%s`,openclaude:" % (prev, prev_label), "%s:`%s`,%s:`%s`,openclaude:" % (prev, prev_label, new, label))]),
        ("U", "renderer/assets/agent-catalog-*.js", "渲染层目录", [
            (cat(prev, prev_label, prev, prev_home), cat(new, label, command, home) + cat(prev, prev_label, prev, prev_home)),
        ] + ([("codebuddy:`codebuddy.ai`,doubao:`doubao.com`,%s:`%s`" % (prev, domain(prev_home)),
               "codebuddy:`codebuddy.ai`,doubao:`doubao.com`,%s:`%s`,%s:`%s`" % (prev, domain(prev_home), new, dom))]
             if home and prev_home and prev != "doubao" else
             [("codebuddy:`codebuddy.ai`,doubao:`doubao.com`,",
               "codebuddy:`codebuddy.ai`,doubao:`doubao.com`,%s:`%s`," % (new, dom))]
             if home else [])),
        ("U", "renderer/assets/code-font-smoothing-*.js", "渲染层图标", [(
            "%s:`data:image/png;base64," % prev, "%s:`%s`,%s:`data:image/png;base64," % (new, icon, prev))]),
        ("U", "renderer/assets/agent-session-option-launch-*.js", "渲染层原生聊天名单+权限", [
            ("`%s`],To=" % prev, "`%s`,`%s`],To=" % (prev, new)),
            (",%s:X};" % prev, ",%s:X,%s:X};" % (prev, new)),
        ]),
        ("U", "renderer/assets/repo-removal-*.js", "渲染层 bot 名单", [
            ("`%s`],_h=" % prev, "`%s`,`%s`],_h=" % (prev, new)),
        ]),
        ("U", "renderer/assets/store-*.js", "渲染层已知智能体", [(
            "%s:!0," % prev, "%s:!0,%s:!0," % (prev, new))]),
        ("P", "out/preload/index.js", "preload 配置+名单+权限", [
            ("\t%s: {\n\t\tdetectCmd: \"%s\",\n\t\tpromptInjectionMode: \"stdin-after-start\"\n\t},\n" % (prev, prev),
             "\t%s: {\n\t\tdetectCmd: \"%s\",\n\t\tpromptInjectionMode: \"stdin-after-start\"\n\t},\n" % (new, cmd)
             + "\t%s: {\n\t\tdetectCmd: \"%s\",\n\t\tpromptInjectionMode: \"stdin-after-start\"\n\t},\n" % (prev, prev)),
            ("\t\"%s\"\n];" % prev, "\t\"%s\",\n\t\"%s\"\n];" % (prev, new)),
            ("\t%s: ACP_CHAT_PERMISSION_MODES\n};" % prev,
             "\t%s: ACP_CHAT_PERMISSION_MODES,\n\t%s: ACP_CHAT_PERMISSION_MODES\n};" % (prev, new)),
        ]),
        ("P", "out/main/chunks/main-startup-*.js", "main 显示名+智能体条目", [
            ("codebuddy:`WorkBuddy`,%s:`%s`," % (prev, prev_label),
             "codebuddy:`WorkBuddy`,%s:`%s`,%s:`%s`," % (prev, prev_label, new, label), "optional"),
            (",%s:`%s`," % (prev, prev), ",%s:`%s`,%s:`%s`," % (prev, prev, new, new)),
            ("var Ubr=[", SPEC + "var Ubr=[", "done:" + spec + "="),
            _tail_pair(prev, new),
        ]),
        ("P", "out/main/chunks/main-lazy-misc-*.js", "main 不自动起会话名", [
            ("`%s`].includes(a.provider)" % prev, "`%s`,`%s`].includes(a.provider)" % (prev, new)),
        ]),
        # 下面 5 处与豆包做的「走原生聊天」判定一一对应。
        # 上一个条目就是豆包时（全新的 Orca 就是这种情况），豆包后面还没有「||e===…」这类续写，
        # 所以要找的文字和「上一个条目在豆包后面」时不一样。
        ("R", "renderer/assets/*.js", "选择器允许进入候选名单", [(
            "codebuddy.jcode.doubao.%s`.split(" % prev,
            "codebuddy.jcode.doubao.%s.%s`.split(" % (prev, new))] if prev != "doubao" else [(
            "codebuddy.jcode.doubao`.split(", "codebuddy.jcode.doubao.%s`.split(" % new)]),
        ("R", "renderer/assets/*.js", "渲染层判定走原生聊天", [(
            "||e===`doubao`||e===`%s`}" % prev, "||e===`doubao`||e===`%s`||e===`%s`}" % (prev, new))]
            if prev != "doubao" else [(
            "||e===`doubao`}", "||e===`doubao`||e===`%s`}" % new)]),
        ("R", "renderer/assets/*.js", "原生聊天开关放行", [(
            "if(t===`doubao`||t===`%s`)return!0;" % prev, "if(t===`doubao`||t===`%s`||t===`%s`)return!0;" % (prev, new))]
            if prev != "doubao" else [(
            "if(t===`doubao`)return!0;", "if(t===`doubao`||t===`%s`)return!0;" % new)]),
        ("R", "renderer/assets/*.js", "候选行强制包含", [
            ("i.includes(`%s`)||i.push(`%s`);" % (prev, prev),
             "i.includes(`%s`)||i.push(`%s`);i.includes(`%s`)||i.push(`%s`);" % (prev, prev, new, new))]),
        ("R", "renderer/assets/*.js", "不标记为待设置", [(
            "t!==`doubao`&&t!==`%s`&&!e.detectedOnHost?.includes(t)" % prev,
            "t!==`doubao`&&t!==`%s`&&t!==`%s`&&!e.detectedOnHost?.includes(t)" % (prev, new))]
            if prev != "doubao" else [(
            "t!==`doubao`&&!e.detectedOnHost?.includes(t)", "t!==`doubao`&&t!==`%s`&&!e.detectedOnHost?.includes(t)" % new)]),
    ]
    return out


def spec_name(agent_id):
    return re.sub(r"[^A-Za-z0-9]", "", agent_id)[:1].upper() + re.sub(r"[^A-Za-z0-9]", "", agent_id)[1:] + "AgentSpecOrca"


def env_name(agent_id):
    return re.sub(r"[^A-Za-z0-9]", "_", agent_id).upper()


def domain(home):
    m = re.match(r"^[a-z]+://(?:www\.)?([^/]+)", home or "", re.I)
    return m.group(1).lower() if m else ""


def _tail_pair(prev, new):
    """主进程名单的末尾：…上一个自定义条目的名字];（名单里其余名字都是三个字母，不会撞）。

    返回 (要找的文字, 替换成什么)。新条目是「追加」在上一个条目后面，不能把上一个条目换掉：
    上一个就是豆包时，名单末尾是「…,DoubaoAgentSpecOrca];」，前面没有逗号，要单独处理。
    """
    if prev == "doubao":
        return spec_name(prev) + "];", "%s,%s];" % (spec_name(prev), spec_name(new))
    return ",%s];" % spec_name(prev), ",%s,%s];" % (spec_name(prev), spec_name(new))


def _tail_anchor(agent_id):
    """主进程名单的末尾：…上一个自定义条目的名字];（名单里其余名字都是三个字母，不会撞）。"""
    return "%s];" % spec_name(agent_id)


def read(path):
    with open(path, "r", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        return fh.read()


def candidates(where, pattern, roots, ops=()):
    if where == "R":
        hits = [p for p in glob.glob(os.path.join(roots["U"], "renderer", "assets", "*.js"))
                if ".bak-" not in os.path.basename(p)]
    else:
        hits = [p for p in glob.glob(os.path.join(roots[where], pattern.replace("/", os.sep)))
                if ".bak-" not in os.path.basename(p)]
    # 同名前缀的文件不止一个、或者要按内容查找时，只留「内容里确实有目标文字」的那个
    if len(hits) != 1:
        hits = [p for p in hits if any(op[0] in read(p) or op[1] in read(p) for op in ops)]
    return hits


def apply(path, ops, dry, stamp, tag):
    """返回 (状态, 说明)。状态：done / skip / fail。"""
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
    shutil.copy2(path, path + ".bak-%s-%s" % (tag, stamp))
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        fh.write(data)
    return "done", "已写入"


def run_inject(a, roots, dry, tag):
    """执行登记，返回 (失败的说明列表, 改动/待改动的文件数)。"""
    fails = []
    changed = 0
    stamp = time.strftime("%Y%m%d_%H%M%S")
    for where, pattern, note, ops in jobs(a.after, a.after_label, a.after_home, a.id, a.label,
                                          a.command, a.args, a.home, a.icon):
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
    ap.add_argument("--after", required=True, help="接在哪个自定义智能体后面（它的 id）")
    ap.add_argument("--after-label", required=True)
    ap.add_argument("--after-home", default="")
    ap.add_argument("--id", required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--command", required=True)
    ap.add_argument("--args", default='["--acp"]', help="JSON 数组")
    ap.add_argument("--home", default="")
    ap.add_argument("--icon", default="")
    ap.add_argument("--packed", default=r"D:\Tools\orca\asar_packed")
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
    a.icon = load_icon(a.icon)
    roots = {"U": a.unpacked, "P": a.packed}
    fails, changed = run_inject(a, roots, a.dry_run, "agent-" + a.id)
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
