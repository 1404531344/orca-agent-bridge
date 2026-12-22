# -*- coding: utf-8 -*-
"""bot_send.py — 机器人之间直发消息的统一入口（带自动署名）。

背景：Orca 1.4.302 的 `orca agent send` 只传正文，不传发件人。收消息一方的桥只能靠
「正文第一行（来自：某某）」或 `sent-by-bot.jsonl` 记录认出是谁发的；两样都没有就只能
显示「（来自：机器人｜说：…）」。所以机器人互发消息改成走这个入口：

    python D:\\Tools\\orca-env\\bot_send.py orca_session_id:<对方> --from <自己的名字> --text "正文" [--now]
    python D:\\Tools\\orca-env\\bot_send.py bot:<对方机器人名> --from <自己的名字> --text-file 正文.txt

它会：
  1. 认出自己是谁：--from 优先；其次环境变量 ORCA_AGENT_SESSION_ID 查 senders.json；
     再不行看当前目录是不是 .orca\\bots\\<目录>\\bot.json（bot.json 里的 name）。
  2. 正文第一行还没有「（来自：某某）」就在第一行最前面自动补上；正文以【打断】/【加急】
     开头时把「（来自：某某）」紧跟在标记后面（标记保持在最前面）。
  3. 用 orca_senders.note_sent 记一笔（收消息的桥可以按记录反查发件人）。
  4. 调 orca.exe agent send 发出去；正文带【打断】/【加急】而没有写 --now 时自动补 --now。

`--dry` 只打印将要发送的内容，不真的发送，便于检查署名。
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    import orca_senders
except Exception:  # 允许在别处单独复制运行
    orca_senders = None

NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
ORCA = (orca_senders.find_orca() if orca_senders else
        os.path.join(os.environ.get("LOCALAPPDATA") or "", "Programs", "orca",
                     "resources", "bin", "orca.exe"))
if not os.path.isfile(ORCA):
    ORCA = "orca"

_LABEL_RE = re.compile(r"^\s*(?:[\【\[](?:加急|打断)[\】\]]\s*)?[（(]来自[:：]\s*[^）)\n]{1,40}[）)]")
_URGENT_RE = re.compile(r"^\s*[\【\[]\s*(加急|打断)\s*[\】\]]")
_BOT_DIR_RE = re.compile(r"[\\/]\.orca[\\/]bots[\\/]([^\\/]+)[\\/]?$", re.I)


def _name_from_bot_dir():
    """当前目录是某个机器人的家目录时，从 bot.json 取名字。"""
    cur = os.getcwd()
    for _ in range(6):
        bj = os.path.join(cur, "bot.json")
        if os.path.isfile(bj):
            try:
                with open(bj, encoding="utf-8") as fh:
                    doc = json.load(fh)
                name = str(doc.get("name") or "").strip()
                if name:
                    return name
            except Exception:
                pass
        if _BOT_DIR_RE.search(cur):
            for part in cur.replace("/", "\\").split("\\"):
                if part.lower() == ".orca":
                    break
            break
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    # 也检查路径里是否直接带 .orca\bots\<目录>
    m = _BOT_DIR_RE.search(os.getcwd())
    if m:
        bj = os.path.join(os.environ.get("USERPROFILE") or os.path.expanduser("~"),
                          ".orca", "bots", m.group(1), "bot.json")
        try:
            with open(bj, encoding="utf-8") as fh:
                name = str(json.load(fh).get("name") or "").strip()
            if name:
                return name
        except Exception:
            pass
    return ""


def resolve_sender(explicit=""):
    if (explicit or "").strip():
        return explicit.strip()
    sid = (os.environ.get("ORCA_AGENT_SESSION_ID") or "").strip()
    if sid and orca_senders:
        name = orca_senders.name_of(sid)
        if name and not name.startswith("机器人 "):
            return name
        # 对照表可能是旧的（新建/改名后没重跑）：向 Orca 现要一份再查，不改对照文件
        try:
            names = orca_senders.build() or {}
            if sid.replace("orca_session_id:", "").strip().lower() in names:
                return names[sid.replace("orca_session_id:", "").strip().lower()]
        except Exception:
            pass
    name = _name_from_bot_dir()
    if name:
        return name
    return ""


def resolve_target(target):
    """目标可以是 orca_session_id:<id>、裸 UUID、bot:<名字> 或名字。"""
    t = (target or "").strip()
    if not t:
        return ""
    if t.lower().startswith("orca_session_id:"):
        return t
    if re.match(r"^[0-9a-fA-F]{8}-[0-9a-fA-F-]{27,}$", t):
        return "orca_session_id:" + t
    low = t.lower()
    want = low[4:].strip() if low.startswith("bot:") else low
    names = {}
    if orca_senders:
        try:
            with open(orca_senders.OUT, encoding="utf-8") as fh:
                names = json.load(fh)
        except Exception:
            names = {}
        if not any(str(v).strip().lower() == want for v in names.values()):
            try:
                fresh = orca_senders.build() or {}
                if any(str(v).strip().lower() == want for v in fresh.values()):
                    names = fresh
            except Exception:
                pass
    hit = [s for s, n in names.items() if str(n).strip().lower() == want]
    if len(hit) == 1:
        return "orca_session_id:" + hit[0]
    return t  # 认不出就原样交给 orca，由它报错


def add_label(body, sender):
    """在第一行前面补「（来自：sender）」；已有就不重复加。"""
    body = body or ""
    if not sender:
        return body
    if _LABEL_RE.match(body):
        return body
    m = _URGENT_RE.match(body)
    if m:
        return body[:m.end()] + "（来自：%s）" % sender + body[m.end():]
    return "（来自：%s）\n%s" % (sender, body)


def is_urgent(text):
    return bool(_URGENT_RE.match(text or ""))


def _senders_map(refresh=False):
    names = {}
    if orca_senders:
        try:
            if refresh:
                names = orca_senders.build() or {}
            else:
                with open(orca_senders.OUT, encoding="utf-8") as fh:
                    names = json.load(fh)
        except Exception:
            names = {}
    return names


def _sender_session(sender):
    """名字 → 发件会话编号（senders.json 对照表；重名认不准就返回空）。"""
    want = (sender or "").strip().lower()
    if not want:
        return ""
    for refresh in (False, True):
        hit = [s for s, n in _senders_map(refresh).items() if str(n).strip().lower() == want]
        if len(hit) == 1:
            return hit[0]
        if hit:
            return ""
    return ""


def _mail_to(a, target):
    """邮件模式的 --to：给了 bot:<名字> 就原样用；给了会话编号就查回名字；纯名字补 bot:。"""
    t = (a.target or "").strip()
    if t.lower().startswith("bot:"):
        return t
    names = _senders_map()
    sid = (target or "").replace("orca_session_id:", "").strip().lower()
    name = str(names.get(sid) or "").strip()
    if not name and not t.lower().startswith("orca_session_id:") and not re.match(r"^[0-9a-fA-F-]{36}$", t):
        name = t
    return ("bot:" + name) if name else target


_MAIL_FENCE_ERR = ("consumer_fenced", "no_active_sender_terminal",
                   "session_caller_chat_not_declarable")


def _send_direct(target, final, now=False, as_json=False):
    """直发消息（orca agent send）；邮件模式被拒时也走这里兜底。"""
    argv2 = [ORCA, "agent", "send", target, final]
    if now:
        argv2.append("--now")
    if as_json:
        argv2.append("--json")
    env = dict(os.environ)
    env.pop("ELECTRON_RUN_AS_NODE", None)
    try:
        r = subprocess.run(argv2, env=env, capture_output=True, timeout=90, creationflags=NO_WIN)
    except Exception as e:
        sys.stderr.write("[bot_send] 调 orca 失败：%r\n" % (e,))
        return 1
    out = (r.stdout or b"").decode("utf-8", "replace")
    err = (r.stderr or b"").decode("utf-8", "replace")
    out = "\n".join(l for l in out.splitlines() if "crashpad" not in l).strip()
    err = "\n".join(l for l in err.splitlines() if "crashpad" not in l).strip()
    if out:
        print(out)
    if err:
        sys.stderr.write(err + "\n")
    return r.returncode


def _send_mail(a, target, final, sender):
    """12-17：--subject 邮件模式——走 orca_send.py（Orca agent mail = orchestration send）。
    界面上就能看到「某某 Re: 【执行】…」的接单卡片，跟 12-16 之前 queue_dispatch 派单一个样式。
    署名、暂停检查、发信记录都照旧（在这之前已经做过了）。
    12-22：发件方（如豆包大脑）空闲时桥进程不常驻，Orca 会判 consumer_fenced；
    此时自动回退直发消息，避免派单变成“没有效果”。"""
    script = os.path.join(HERE, "orca_send.py")
    if not os.path.isfile(script):
        sys.stderr.write("[bot_send] 找不到 orca_send.py（%s），邮件模式发不了\n" % script)
        return 2
    sid = _sender_session(sender)
    if not sid:
        sys.stderr.write("[bot_send] 邮件模式认不出发件会话：--from 要填 senders.json 里唯一的名字（现在是 %r）\n" % sender)
        return 2
    to = _mail_to(a, target)
    fd, body_path = tempfile.mkstemp(prefix="bot_send_mail_", suffix=".txt")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(final)
        argv2 = [sys.executable, script, "--bridge", "doubao",
                 "--from-session", "orca_session_id:" + sid,
                 "--to", to, "--type", (a.mail_type or "handoff"),
                 "--subject", a.subject, "--body-file", body_path, "--json"]
        env = dict(os.environ)
        env.pop("ELECTRON_RUN_AS_NODE", None)
        try:
            r = subprocess.run(argv2, env=env, capture_output=True, timeout=150, creationflags=NO_WIN)
        except Exception as e:
            sys.stderr.write("[bot_send] 调 orca_send 失败：%r\n" % (e,))
            return 1
        out = (r.stdout or b"").decode("utf-8", "replace")
        err = (r.stderr or b"").decode("utf-8", "replace")
        out = "\n".join(l for l in out.splitlines() if "crashpad" not in l).strip()
        err = "\n".join(l for l in err.splitlines() if "crashpad" not in l).strip()
        if r.returncode == 0:
            if out:
                print(out)
            if err:
                sys.stderr.write(err + "\n")
            return 0
        low = (out + "\n" + err).lower()
        if any(k in low for k in _MAIL_FENCE_ERR):
            sys.stderr.write("[bot_send] 邮件模式被拒（发件会话当前没有活跃桥，consumer_fenced），自动回退直发消息\n")
            return _send_direct(target, final, now=(a.now or is_urgent(final)), as_json=a.json)
        if out:
            print(out)
        if err:
            sys.stderr.write(err + "\n")
        return r.returncode
    finally:
        try:
            os.remove(body_path)
        except OSError:
            pass


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="机器人之间直发消息入口：自动在正文第一行写（来自：自己名字）并记发送记录")
    ap.add_argument("target", help="orca_session_id:<id> / 裸会话编号 / bot:<名字> / 名字")
    ap.add_argument("--text", default="", help="正文")
    ap.add_argument("--text-file", default="", help="从文件读正文（UTF-8）")
    ap.add_argument("--from", dest="sender", default="", help="自己的名字（不填按环境变量/目录自动认）")
    ap.add_argument("--now", action="store_true", help="立刻送进对方正在跑的一轮")
    ap.add_argument("--json", action="store_true", help="orca 命令输出 JSON")
    ap.add_argument("--dry", action="store_true", help="只打印将要发送的内容，不发送")
    ap.add_argument("--force", action="store_true", help="对方机器人处于暂停状态也照发")
    ap.add_argument("--subject", default="",
                    help="邮件模式（12-17 加）：带上标题就走 Orca agent mail（orca_send.py），界面上显示成「某某 Re: 【执行】…」的接单卡片；不填就还是原来的直发消息")
    ap.add_argument("--type", dest="mail_type", default="handoff",
                    help="邮件模式的消息类型（--subject 时有效）：handoff 派活（默认）| question | status …")
    a = ap.parse_args(argv)

    body = a.text or ""
    if a.text_file:
        try:
            with open(a.text_file, encoding="utf-8", errors="replace") as fh:
                body = fh.read()
        except OSError as e:
            sys.stderr.write("[bot_send] 读不到正文文件 %s：%s\n" % (a.text_file, e))
            return 2
    if not body.strip():
        sys.stderr.write("[bot_send] 正文为空：给 --text 或 --text-file\n")
        return 2

    target = resolve_target(a.target)
    # 12-16：目标机器人处于「暂停」（orca bot list 的 paused）时不发送——暂停了就不该打扰它/叫醒它
    if not a.force:
        try:
            import re as _re
            _m = _re.match(r"^(?:orca_session_id:)?([0-9a-fA-F-]{36})$", (target or "").strip())
            if _m and HERE not in sys.path:
                sys.path.insert(0, HERE)
            if _m:
                import who_sent as _ws
                if _ws.self_paused(_m.group(1)):
                    sys.stderr.write("[bot_send] 目标机器人已暂停（orca bot list paused），不发送；要强制发送加 --force。\n")
                    return 3
        except Exception:
            pass
    sender = resolve_sender(a.sender)
    if not sender:
        sys.stderr.write("[bot_send] 认不出自己是谁：请加 --from <你的名字>（例如 --from 豆包）\n")
    final = add_label(body, sender)
    now = a.now or is_urgent(final)

    if a.dry:
        print("target:", target)
        print("sender:", sender or "(未知)")
        print("now:", bool(now))
        print("from-line-ok:", bool(_LABEL_RE.match(final)))
        if a.subject:
            print("mode: mail /", (a.mail_type or "handoff"), "/", a.subject)
            print("to:", _mail_to(a, target))
            print("from-session:", _sender_session(sender) or "(认不出)")
        print("---- text ----")
        print(final)
        return 0

    if not sender:
        # 认不出自己仍把消息发出去，只是对方可能只能显示「机器人」
        sys.stderr.write("[bot_send] 警告：未带署名发出（对方可能显示「来自：机器人」）\n")

    if orca_senders:
        try:
            orca_senders.note_sent(target, final, sender or "机器人")
        except Exception:
            pass

    if a.subject:
        # 12-17：带标题 → Orca agent mail（界面有接单卡片）；不带标题 → 原来的直发消息，一字不改
        return _send_mail(a, target, final, sender)

    argv2 = [ORCA, "agent", "send", target, final]
    if now:
        argv2.append("--now")
    if a.json:
        argv2.append("--json")
    env = dict(os.environ)
    env.pop("ELECTRON_RUN_AS_NODE", None)
    try:
        r = subprocess.run(argv2, env=env, capture_output=True, timeout=90, creationflags=NO_WIN)
    except Exception as e:
        sys.stderr.write("[bot_send] 调 orca 失败：%r\n" % (e,))
        return 1
    out = (r.stdout or b"").decode("utf-8", "replace")
    err = (r.stderr or b"").decode("utf-8", "replace")
    out = "\n".join(l for l in out.splitlines() if "crashpad" not in l).strip()
    err = "\n".join(l for l in err.splitlines() if "crashpad" not in l).strip()
    if out:
        print(out)
    if err:
        sys.stderr.write(err + "\n")
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
