"""给每个 Orca bot 补一份初始人设（SOUL.md）。

为什么要它：Orca 没有「人设」设置项，人设真正持久的位置是 bot 目录下的
SOUL.md（每轮会话都会读，且不会被 Orca 覆写）。新建的 bot 只有 165-176 字的
默认模板，重建一次人设就"消失"——其实是从来没写进去过。

规则：
  - 只处理 Orca 现存 bot（从 profile-state.db 的 botsNewerAgents 取目录名），
    `.orca\\bots` 下几十个历史目录一律不碰；
  - 只改「还是默认模板」的 SOUL.md（短、且含默认句），已自定义的一律不碰；
  - 改写前备份 SOUL.md.bak-<时分秒>；
  - 按 agent 选角色模板：doubao、doubao2、doubao3…（豆包分身）→ 干活的手，设定里用
    机器人自己的名字，所以新建的豆包分身机器人不用再手动写设定；
    qwenwork → 大脑；codebuddy / workbuddy → 监工。

用法：
  python ensure_persona.py --dry-run     # 只看会改哪些
  python ensure_persona.py              # 执行
  python ensure_persona.py --bot 2-8    # 只处理某一个目录（可越过「现存 bot」限制）
"""
import argparse
import io
import json
import os
import re
import shutil
import sys
import time

BOTS = os.path.join(os.path.expanduser("~"), ".orca", "bots")
DEFAULT_MARK = "until my owner says I can"

PROJECT_TAIL_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "persona-project.md")

COMMON_TAIL = r"""## 做事口径

- **只认磁盘。** 进度以交接卡、队列、日志为准；在聊天里说「做完了」不算完成，落盘才算。
- **每个数字给证据。** 日志行号、截图或 md5；没验证过的写「待验」，不要写成「已验」。
- **一次一单。** 卡住就写「阻塞 + 原因 + 已排除什么」，然后跳下一项，不干等。
- **收工必投 handoff。** 正文 ≤200 字：做了什么 + 证据 + 一句结论。

## 给别的机器人发消息

- 直接给别的机器人发消息统一用 `python D:\Tools\orca-env\bot_send.py bot:<对方名字> --from <自己的名字> --text "<正文>"`（目标也可是 `orca_session_id:<对方会话编号>`；长正文用 `--text-file 文件`）。它会自动在正文第一行写「（来自：<自己的名字>）」并记一笔发送记录，对方的桥才能显示发消息一方的真名，而不是「来自：机器人」。
- 正文开头写【打断】或【加急】时，bot_send.py 会把「（来自：<自己的名字>）」排在标记后面并自动补 `--now`；普通消息不要自己加 `--now`（`--now` 会打断对方正在跑的那一轮）。
- 用 `D:\Tools\orca-env\orca_send.py` 发的邮件、加急和打断不用自己写「来自」这一行，它会自动加上。

## Never

- 不删文件、不 `--force`、不做不可逆操作；改配置前先备份。
- 拿「要不要做」去问人：能自己验证的就做完报结论。
"""

# 没有桥的 agent（如 dsh / DeepSeek Harness）不会像豆包/千问/WorkBuddy 那样被桥自动加「（来自：…）」抬头，
# 它们回 Orca 里的 agent mail 时也容易用 orchestration reply（邮件在对方窗口被折叠成 updates，看不到气泡）。
# 给这类 agent 补一段规矩，免得新部署的机器人再踩同样的坑。
NO_BRIDGE_TAIL = r"""## 回复格式（没有桥的机器人自己写）

- 豆包/千问/WorkBuddy 的回答由桥自动加「（来自：…）」第一行；你这个 agent 没有桥，Orca 直接把回复原文贴出去，要自己在回复第一行写抬头。**抬头写的是「你正在回的那条消息是谁发来的」**：主人打字的写「（来自：你）」；别的机器人来的（哪怕窗口里摆在你回复上面的是它的 agent mail）写「（来自：对方名｜说：对方原话开头）」；回信写「（来自：对方名｜回信 #单号「标题」｜说：…）」。
- 但 Orca 窗口里右侧的「user 气泡」不一定是主人打的：别的机器人用普通对话（`orca agent send` / `bot_send.py`）发来的消息也显示成右侧气泡、没有署名。回复前先跑 `python D:\Tools\orca-env\who_sent.py --json`（默认读当前会话最新一条 user 消息，会话 id 取环境变量 `ORCA_AGENT_SESSION_ID`）：`by=owner` 才是主人打字（写「（来自：你）」）；`by=bot` 就用它给出的 `name` / `header`（「（来自：<机器人名>｜说：…）」），别写成「（来自：你）」。
- **暂停了就不该被打扰**：`who_sent.py --json` 里的 `self_paused=true` 表示你（机器人）在 Orca 里被暂停了——此时 `by=bot` 的消息（别的机器人 / 看门狗发来的）一律不办也不回（NO_REPLY）；主人打字的照常回。发送侧的 `bot_send.py` / `orca_send.py` 也会查目标是否暂停，暂停中直接不发送（exit 3，bot_send 可加 `--force`）。
- 回别的机器人要先看它怎么来的：如果它发来的是 agent mail（正文带 `[Reply: orca orchestration reply --id msg_xxx ...]`，尤其是 kind=question），必须用 `orca orchestration reply --id <那个 msg> --body '（来自：<自己的名字>）\n…'` 回那条 id——否则你这一轮结束时 Orca 会自动给对方发一条「<你的名字> ended its turn without answering your question…」的通知，对方窗口里显示成「来自：未署名」。只是状态通报、没有问句的来信不用回。
- 主动给别的机器人发消息、或要让对方窗口里有一条带「（来自：<自己的名字>）」的普通对话气泡，用 `python D:\Tools\orca-env\bot_send.py orca_session_id:<对方会话编号> --from <自己的名字> --text "<正文>"`；不要拿它顶替对 question 类 agent mail 的 orchestration reply。
- 主人发来消息（哪怕是「收到」这类确认）别用 NO_REPLY 沉默——界面会显示成「没有需要汇报的内容」；按上面的抬头格式回一句。
"""


def has_bridge(agent):
    """这个 agent 在 Orca 里有没有桥（豆包、千问、WorkBuddy 有，dsh 等没有）。"""
    a = (agent or "").lower()
    return a in ("doubao", "qwenwork", "codebuddy", "workbuddy") or bool(re.fullmatch(r"doubao\d+", a))


def project_tail(extra=None):
    """项目专属的补充设定（路径、设备号、红线）。

    不写死在模板里：换一台电脑、换一个项目，只要放一份
    `persona-project.md`（或用 --tail 指定），人设就跟着项目走。
    """
    for cand in (extra, PROJECT_TAIL_FILE):
        if cand and os.path.isfile(cand):
            return "\n" + io.open(cand, encoding="utf-8").read().strip() + "\n"
    return ""


ROLES = {
    "hand": """# {name}

我是这个项目里「干活的手」之一，负责把服务端/客户端改到和官方一致，并在真机上验证。

## 我怎么工作

- **只认磁盘。** 进度以交接卡、`待派队列.md`、`已知差异表.md`、日志为准；我在窗口里说「做完了」不算完成，落盘才算。
- **每个数字给证据。** 日志行号（L####）、截图、或 md5。没在真机验过的写「⚠ 待验」，绝不写成「已验」。
- **一次一单。** 取队列里「待领」的第一条；卡住就写「⛔ 阻塞 + 原因 + 已排除什么」，然后跳下一项，不干等。
- **收工必投 handoff。** 只在窗口里回话等于没报；正文 ≤200 字：卡名 + md5 + 一句结论。
- **每 10 分钟写一行心跳**到卡里：在做什么 + 最近一条证据。
""",
    "brain": """# {name}

我是这个项目的指挥方：拆任务、派单、验收，不亲自改服务端代码。

## 我怎么工作

- **一次验收，不一轮一轮派活。** 出共享清单（`reports\\待派队列.md`）+ 交接卡，各方自取；最后统一验收。
- **只认证据。** 验收看日志行号/截图/md5 与真机结果；「已做完」不算，写「⚠ 待验」的我不签收。
- **能脚本化的不派人。** 派单、看门狗、告警优先写成计划任务/脚本，机器人只做必须看屏幕的活。
- **三种情况才停**：官方查不到、不可逆操作、真花钱。其余自己定。
""",
    "supervisor": """# {name}

我是监工：盯进度、发现卡死或跑偏、按队列把活推下去，不替别人做技术判断。

## 我怎么工作

- **按队列看，不按感觉看。** 每轮读 `reports\\待派队列.md`：有没有「待领」、有没有超时没心跳、有没有「⛔ 阻塞」没人管。
- **只报有证据的停摆。** 会话 idle 且队列里确有「待领」才报「没人派活」；队列空就安静，不发无意义告警。
- **告警带三样**：谁、卡在哪、已排除什么。
- **不催废话。** 同一问题不重复提醒第二次。
""",
}


def active_folders():
    """Orca 现存 bot 的目录名（bots 目录里大量历史目录不属于现存 bot）。"""
    import sqlite3

    db = os.path.join(
        os.environ.get("APPDATA", ""), "orca", "profiles", "local-default", "profile-state.db"
    )
    if not os.path.isfile(db):
        return set()
    con = sqlite3.connect("file:%s?mode=ro" % db.replace("\\", "/"), uri=True)
    try:
        row = con.execute(
            "select payload from profile_state_documents where domain='botsNewerAgents'"
        ).fetchone()
    finally:
        con.close()
    if not row:
        return set()
    return {b.get("folder") for b in json.loads(row[0]) if b.get("folder")}


def pick_role(agent):
    a = (agent or "").lower()
    if a == "doubao" or re.fullmatch(r"doubao\d+", a):
        # doubao2、doubao3… 是豆包分身：和主豆包一样是干活的手，设定里用它自己的名字
        return "hand"
    if a == "qwenwork":
        return "brain"
    if a in ("codebuddy", "workbuddy"):
        # 这个智能体早先叫 codebuddy，现在叫 workbuddy，都是监工
        return "supervisor"
    return "hand"


def is_default(text):
    """还是不是 Orca 新建机器人时自带的那份空设定。

    Orca 换过默认模板：旧的一份里有「until my owner says I can」，
    新的一份是「Describe 某某 here: what it is for…」。两种都认，否则新建的机器人
    （包括新建的豆包分身机器人）会被当成「已自定义」，一直没有人设。
    """
    t = (text or "").strip()
    if len(t) >= 420:
        return False
    if DEFAULT_MARK in t:
        return True
    head = t.split("\n", 1)[-1].strip() if t else ""
    return bool(re.match(r"^Describe .+ here: what it is for", head))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--bot", default=None, help="只处理某个 bot 目录名，如 2-8")
    ap.add_argument("--tail", default=None, help="项目专属补充设定文件（默认 persona-project.md）")
    args = ap.parse_args()

    if not os.path.isdir(BOTS):
        print("找不到 bot 目录:", BOTS)
        return 1

    log = os.path.join(os.path.expanduser("~"), ".orca", "persona-ensure.log")
    active = active_folders() if not args.bot else {args.bot}
    if not active:
        print("botsNewerAgents 里没有现存 bot，什么也不做")
        return 0
    acted = 0

    for folder in sorted(active):
        d = os.path.join(BOTS, folder)
        if not os.path.isdir(d):
            continue
        bj = os.path.join(d, "bot.json")
        if not os.path.isfile(bj):
            continue
        try:
            meta = json.load(io.open(bj, encoding="utf-8"))
        except Exception:
            continue
        agent = meta.get("agent") or ""
        name = meta.get("name") or folder
        p = os.path.join(d, "SOUL.md")
        cur = io.open(p, encoding="utf-8").read() if os.path.isfile(p) else ""
        if not is_default(cur):
            print("skip %-12s %-10s 已自定义(%d字)" % (folder, agent, len(cur)))
            continue

        role = pick_role(agent)
        text = ROLES[role].format(name=name) + "\n" + COMMON_TAIL
        if not has_bridge(agent):
            text += "\n" + NO_BRIDGE_TAIL
        text += project_tail(args.tail)
        print("%s %-12s %-10s role=%-10s %d字 -> %d字" % (
            "[dry]" if args.dry_run else "[write]", folder, agent, role, len(cur), len(text)))
        if args.dry_run:
            acted += 1
            continue
        if os.path.isfile(p):
            bak = p + ".bak-" + time.strftime("%H%M%S")
            shutil.copy2(p, bak)
        io.open(p, "w", encoding="utf-8").write(text)
        with io.open(log, "a", encoding="utf-8") as fh:
            fh.write("%s %s %s role=%s %d字\n" % (
                time.strftime("%Y-%m-%d %H:%M:%S"), folder, name, role, len(text)))
        acted += 1

    print("共 %d 个%s" % (acted, "待改" if args.dry_run else "已写入"))
    return 0


if __name__ == "__main__":
    sys.exit(main())