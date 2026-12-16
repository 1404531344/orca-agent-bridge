# -*- coding: utf-8 -*-
r"""orca_send.py — 用「本侧桥进程自己那份 Orca 会话身份」调用 orca.exe。

为什么需要它（WO-49 实测结论）：
  Orca 1.4.290 对 ACP 代理发的是 *agent session* 身份（ORCA_AGENT_SESSION_ID 等），
  不是 pty 终端的 ORCA_TERMINAL_HANDLE（后者在 ACP 代理里根本没有，桥写空串是正常的）。
  而 agent 的工具 shell 是桌面应用另起的（不在桥的进程树里），env 不继承，
  所以直接跑 ocra.exe orchestration send 会报 no_active_sender_terminal。
  本脚本从「本侧桥进程」读出那份身份，只注入调用端这一个子进程——用的仍是自己的会话，不冒名。

用法：
  python D:\Tools\orca-env\orca_send.py --bridge doubao \
      --to bot:千问-大脑 --type handoff --subject "…" --body-file D:\tmp\body.txt --json

  --bridge   doubao | qwen | wb     选哪一支桥的身份（默认 doubao，即 db-手 自己）
  --from-file 先按 --body-file 读正文；不传则用 --body 内联（短句用）

  --probe    不发消息：只做身份探针（reply 一个不存在的 id，看是否被识别）
  --fallback-agent <session_id>  身份被拒时回退 orca agent send <session_id> "正文"

  --urgent   标题行最前面加【加急】：排到对方队列最前，不停它当前那一轮（12-12 加）。
  --break    标题行最前面加【打断】：立刻停掉对方当前轮并马上处理；只在方向错了、
             再做下去是白做时用。它做到一半的活会留着。
  注意：Orca 只认标题行最前面的【打断】/【加急】；CLI 的 --priority urgent 只是排序提示，
        不会让对方插队或停手。回复旧消息（--reply-id）的通道不认这两个标记，
        要打断/插队就另起一条新消息直发。
  12-13：标题带【加急】或【打断】的新消息不再按邮件发（邮件要等对方干完手上的这一轮才送到），
        而是直接发进对方的对话并立刻送达（orca agent send --now）。--to 写 bot:<名字> 时按
        senders.json 找对方的对话，找不到就用 --fallback-agent orca_session_id:<编号> 指定。
  --priority normal|high|urgent   单独指定优先级（不带打断）
  --interrupt                     单独指定打断式投递
  （reply 分支不支持上面两个，回复老消息时只能靠内容让对方停手）

退出码：0 成功；1 CLI 失败；2 参数/环境问题；3 正文里有豆包内容审核的那句提示，没有发（12-13 加）。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

# 这个脚本由 pythonw 在后台运行；它再去调命令行程序（orca.exe 等）时，
# 不加这两个设置就会每隔几分钟弹出一个黑色窗口。
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
NO_WIN_SI = subprocess.STARTUPINFO()
NO_WIN_SI.dwFlags |= subprocess.STARTF_USESHOWWINDOW
NO_WIN_SI.wShowWindow = 0          # SW_HIDE

try:
    import psutil
except ImportError:  # pragma: no cover
    sys.stderr.write("需要 psutil：pip install psutil\n")
    raise SystemExit(2)

def _review_hit(text):
    """正文里有没有豆包内容审核的那句提示（整句，或者被截开后的碎片）。"""
    t = text or ""
    return "该内容涉嫌违反" in t or ("若有误判" in t and "反馈与举报" in t)


def _direct_target(a):
    """对方可以直接发进对话的会话编号：orca_session_id:…、--fallback-agent，或按 bot:<名字> 查对照表。"""
    _to = str(a.to or "").strip()
    if _to.lower().startswith("orca_session_id:"):
        return _to
    if a.fallback_agent:
        return a.fallback_agent
    if _to.lower().startswith("bot:"):
        try:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            from orca_senders import OUT as _MAP
            with open(_MAP, encoding="utf-8") as _fh:
                _names = json.load(_fh)
            _want = _to[4:].strip().lower()
            _hit = [k for k, v in _names.items() if str(v).strip().lower() == _want]
            if not _hit:
                # 对照表可能是旧的（新建、改名机器人后没人重跑）：向 Orca 现要一份再找一次，不改对照表文件
                import orca_senders as _os
                _hit = [k for k, v in (_os.build() or {}).items() if str(v).strip().lower() == _want]
            if len(_hit) == 1:
                return "orca_session_id:" + _hit[0]
        except Exception as _e:
            sys.stderr.write("[orca_send] 按名字找对方的会话没成功：%r\n" % (_e,))
    return ""


NEEDLES = {
    "doubao": "doubao_acp.py",
    "doubao2": "doubao_acp.py",
    "qwen": "qw_acp.py",
    "wb": "wb_acp.py",
}
DEFAULT_ORCA = os.environ.get("ORCA_CLI") or os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Programs", "orca", "resources", "bin", "orca.exe")
IDENTITY_KEYS = (
    "ORCA_AGENT_SESSION_ID",
    "ORCA_AGENT_SESSION_SPAWN_TOKEN",
    "ORCA_BOT_TOOLS_TOKEN",
    "ORCA_CLI_COMMAND",
    "ORCA_USER_DATA_PATH",
    "ORCA_CHAT_SCRATCH_DIR",
    "ORCA_APP_VERSION",
    "ORCA_STRUCTURED_SESSION",
    "ORCA_WSL_HOSTS_GATE_STATE",
)


def find_bridge_by_session(want: str):
    """12-11：主豆包和豆包test 跑的是同一份 doubao_acp.py，只看路径会挑到新的那个，
    结果「我用我的身份回信」被 Orca 判成豆包test 在冒充（consumer_fenced）。
    指定 --from-session 时按会话 id 精确找那座桥。"""
    want = want.replace("orca_session_id:", "").strip().lower()
    for p in psutil.process_iter(["pid", "cmdline", "create_time"]):
        try:
            argv = p.info.get("cmdline") or []
            if not any("doubao_acp.py" in x for x in argv) or "--acp" not in argv:
                continue
            env = p.environ()
            if (env.get("ORCA_AGENT_SESSION_ID") or "").lower() == want:
                return (p.info["create_time"], p.pid, env)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return None


def find_bridge(kind: str):
    """找本侧桥里最新、且确实带着会话身份的那个进程。

    12-08：机器上现在有两个豆包桥（主账号 9222 / 分身 9227），只看文件名会挑到
    新的那个，于是"我发的消息"会显示成豆包2发的。这里按脚本路径再区分一层：
      --bridge doubao  → 主豆包（D:\\Tools\\doubao-agent\\doubao_acp.py）
      --bridge doubao2 → 分身（D:\\Tools\\db2\\v2\\doubao_acp.py）
    """
    needle = NEEDLES[kind]
    best = None
    for p in psutil.process_iter(["pid", "name", "cmdline", "create_time"]):
        try:
            argv = p.info.get("cmdline") or []
            names = [os.path.basename(x) for x in argv]
            if needle not in names or "--acp" not in argv:
                continue
            full = " ".join(argv).replace("/", "\\").lower()
            is_clone = "\\db2\\" in full
            if kind == "doubao" and is_clone:
                continue          # 主豆包不认分身那条桥
            if kind == "doubao2" and not is_clone:
                continue
            env = p.environ()
            sid = env.get("ORCA_AGENT_SESSION_ID") or ""
            if not sid:
                continue
            cand = (p.info["create_time"], p.pid, env)
            if best is None or cand[0] > best[0]:
                best = cand
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return best


def main() -> int:
    ap = argparse.ArgumentParser(add_help=True, description="用本侧桥的 Orca 会话身份调用 orca.exe")
    ap.add_argument("--bridge", default="doubao", choices=sorted(NEEDLES))
    ap.add_argument("--to")
    ap.add_argument("--type", default="handoff")
    ap.add_argument("--subject", default="")
    ap.add_argument("--body", default="")
    ap.add_argument("--body-file")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--from-session", dest="from_session", default="",
                    help="显式指定发送者会话（orca_session_id:<id>），不填则用桥的会话")
    ap.add_argument("--reply-id", default="", help="改为回复某条 agent mail（orca orchestration reply --id）")
    ap.add_argument("--chat", default="", help="指定目标会话 id（同会话时 send 会被拒，用它指到对方那个 chat）")
    ap.add_argument("--probe", action="store_true", help="不发消息，只验身份")
    ap.add_argument("--fallback-agent", default="", help="身份被拒时回退 orca agent send <session_id>")
    # 12-12：插队/停手标记（用户口径：只认标题行最前面的【打断】/【加急】，
    # CLI 的 --priority urgent 不会让对方插队或停手）。
    ap.add_argument("--priority", default="", choices=["", "normal", "high", "urgent"],
                    help="消息优先级（orca send --priority；只影响排序提示，不打断）")
    ap.add_argument("--interrupt", action="store_true",
                    help="orca send --interrupt（仅 --to dispatch:<id> 有效）")
    ap.add_argument("--urgent", action="store_true",
                    help="标题行加【加急】：排到对方队列最前，不停它当前轮")
    ap.add_argument("--break", dest="brk", action="store_true",
                    help="标题行加【打断】：立刻停掉对方当前轮并马上处理")
    a = ap.parse_args()

    # 12-16：目标机器人处于「暂停」（orca bot list 的 paused）时不发送——暂停了就不该打扰它/叫醒它
    if not a.probe and not a.reply_id:
        try:
            import re as _re
            _tgt = _direct_target(a)
            _tm = _re.match(r"^(?:orca_session_id:)?([0-9a-fA-F]{8}-[0-9a-fA-F-]{27,})$", (_tgt or "").strip())
            if _tm:
                _here = os.path.dirname(os.path.abspath(__file__))
                if _here not in sys.path:
                    sys.path.insert(0, _here)
                from who_sent import self_paused as _self_paused
                if _self_paused(_tm.group(1)):
                    sys.stderr.write("[orca_send] 目标机器人已暂停（orca bot list paused），不发送。\n")
                    print("[orca_send] 未发送：对方已暂停。")
                    return 3
        except Exception:
            pass

    # 防呆（2026-12-07 20:1x 实测踩过）：正文里混入 NUL(\x00) 会让下游桥
    # （dbask 等）在 subprocess 参数处抛 ValueError('embedded null character')，
    # 整轮直接失败且不会自动重试。构造正文时 PowerShell 双引号里的 `0 就是 NUL，
    # 所以这里先拦住，别把坏正文发出去。
    _probe_text = a.body or ""
    if a.body_file and os.path.exists(a.body_file):
        with open(a.body_file, encoding="utf-8", errors="replace") as _f:
            _probe_text = _f.read()
    if "\x00" in _probe_text:
        sys.stderr.write("[orca_send] 拒绝发送：正文含 NUL(\\x00)，下游桥会报 "
                         "ValueError('embedded null character')。"
                         "请用单引号 here-string（@'...'@）重写正文。\n")
        return 2

    # 12-13：豆包那边的机器人写消息时，要发的正文有一部分被它那边的内容审核换成了一句固定提示
    # （「该内容涉嫌违反豆包使用规范…」）。这样的正文照发，对方收到的就是那句提示，真正的内容一个字没有。
    # 所以：这样的正文不发；能找到对方的对话时，给对方发一句「我要发的那条没有发出」的说明。
    if not a.probe and _review_hit(_probe_text):
        _why = ("正文里有豆包内容审核的那句提示（「该内容涉嫌违反豆包使用规范…」），"
                "说明要发的文字有一部分被审核替换掉了")
        _own, _target = "机器人", ""
        _found = find_bridge(a.bridge)
        if a.from_session:
            _found = find_bridge_by_session(a.from_session) or _found
        if _found:
            _target = _direct_target(a)
            try:
                from orca_senders import name_of as _name_of
                _own = _name_of(_found[2].get("ORCA_AGENT_SESSION_ID") or "") or "机器人"
            except Exception:
                _own = "机器人"
        if _target:
            _env = dict(os.environ)
            for _k in IDENTITY_KEYS:
                if _found[2].get(_k):
                    _env[_k] = _found[2][_k]
            _env.pop("ELECTRON_RUN_AS_NODE", None)
            _orca = _found[2].get("ORCA_CLI_COMMAND") or DEFAULT_ORCA
            _text = ("（来自：%s）\n"
                     "我要发给你的那条消息没有发出去：我这边要发的文字有一部分被豆包的内容审核换成了那句提示，"
                     "直接发过去你收到的只是「该内容涉嫌违反…」这一句，所以我拦下了没有发。"
                     "这一条不用处理，也不要当成已经收到；要办的事我会重新发，或者报告给主人。\n"
                     "原本的标题：%s" % (_own, (a.subject or "").strip()[:80] or "（没有标题）"))
            _r = subprocess.run([_orca, "agent", "send", _target, _text, "--now"], env=_env, capture_output=True,
                                text=True, encoding="utf-8", errors="replace",
                                creationflags=NO_WIN, startupinfo=NO_WIN_SI)
            _sent = _r.returncode == 0
            sys.stderr.write("[orca_send] 已告诉对方这条没有发出（目标 %s）%s\n"
                             % (_target[-12:], "" if _sent else "没发出去：%s" % (_r.stderr or _r.stdout)[-120:]))
        else:
            sys.stderr.write("[orca_send] 找不到对方的对话，没法告诉它这条没有发出\n")
        print("[orca_send] 这条没有发出：%s。对方没有收到正文，不要当成已经发过。" % _why)
        sys.stderr.write("[orca_send] 这条没有发出：%s。对方没有收到正文，不要当成已经发过。\n" % _why)
        return 3

    found = find_bridge(a.bridge)
    if a.from_session:
        pinned = find_bridge_by_session(a.from_session)
        if pinned:
            found = pinned
        else:
            sys.stderr.write("[orca_send] 没找到会话 %s 对应的桥进程，退回按名字找的 %s\n"
                             % (a.from_session[-12:], a.bridge))
    if not found:
        sys.stderr.write("[orca_send] 找不到带 ORCA_AGENT_SESSION_ID 的 %s 桥进程（%s）\n"
                         % (a.bridge, NEEDLES[a.bridge]))
        return 2
    _, pid, env = found
    orca = env.get("ORCA_CLI_COMMAND") or DEFAULT_ORCA
    sid = env.get("ORCA_AGENT_SESSION_ID") or ""
    sys.stderr.write("[orca_send] bridge=%s pid=%s sessionIdLen=%d spawnLen=%d cli=%s\n"
                     % (a.bridge, pid, len(sid),
                        len(env.get("ORCA_AGENT_SESSION_SPAWN_TOKEN") or ""), orca))

    child = dict(os.environ)
    for k in IDENTITY_KEYS:
        if env.get(k):
            child[k] = env[k]
    child["ORCA_CLI_COMMAND"] = orca

    if a.probe:
        argv = [orca, "orchestration", "reply", "--id",
                "00000000-0000-0000-0000-000000000000", "--body", "orca_send probe"]
    else:
        if a.reply_id:
            if not (a.body or a.body_file):
                sys.stderr.write("[orca_send] 回信缺正文\n")
                return 2
            argv = [orca, "orchestration", "reply", "--id", a.reply_id]
            if getattr(a, "from_session", None):
                argv += ["--from", a.from_session]
            if a.body_file:
                argv += ["--body-file", a.body_file]
            else:
                argv += ["--body", a.body]
            if a.json:
                argv.append("--json")
            r = subprocess.run(argv, env=child, capture_output=True, text=True,
                               encoding="utf-8", errors="replace",
                         creationflags=NO_WIN, startupinfo=NO_WIN_SI)
            out = "\n".join(l for l in (r.stdout or "").splitlines() if "crashpad" not in l).strip()
            err = "\n".join(l for l in (r.stderr or "").splitlines() if "crashpad" not in l).strip()
            if out:
                print(out)
            if err:
                sys.stderr.write(err + "\n")
            return 0 if r.returncode == 0 else 1
        if not a.to:
            sys.stderr.write("[orca_send] 缺 --to\n")
            return 2
        argv = [orca, "orchestration", "send", "--to", a.to, "--type", a.type]
        if getattr(a, "chat", ""):
            argv += ["--chat", a.chat]
        # 12-08：允许显式指定发送者身份（否则用的是所用桥的会话，会出现「豆包2 发的」这种串台）
        if getattr(a, "from_session", None):
            argv += ["--from", a.from_session]
        _subj = a.subject or ""
        if getattr(a, "brk", False) and not _subj.startswith("【打断】"):
            _subj = "【打断】" + _subj
        elif getattr(a, "urgent", False) and not _subj.startswith(("【加急】", "【打断】")):
            _subj = "【加急】" + _subj
        if _subj:
            argv += ["--subject", _subj]
        if a.body_file:
            argv += ["--body-file", a.body_file]
        else:
            argv += ["--body", a.body]
        if a.json:
            argv.append("--json")
        # 12-12：插队/停手只靠上方标题行的【打断】/【加急】标记，这是唯一生效的机制。
        # CLI 的 --priority 只是排序提示；--interrupt 只接受 dispatch:<id> 目标。
        _prio = "urgent" if (getattr(a, "urgent", False) or getattr(a, "brk", False)) else getattr(a, "priority", "")
        if _prio:
            argv += ["--priority", _prio]
        _want_interrupt = getattr(a, "interrupt", False)
        if _want_interrupt and str(a.to or "").startswith("dispatch:"):
            argv.append("--interrupt")

        # 12-13：带【加急】/【打断】的消息不走邮件。邮件要等对方这一轮干完才送到（Orca 的规矩），
        # 标记等于没用。改成「直接发进对方对话 + --now」：对方正在干活也会马上送到它的桥里，
        # 由对方的桥决定是排到最前面（加急）还是停下当前这一轮（打断）。
        if _subj.startswith(("【打断】", "【加急】")):
            _to = str(a.to or "").strip()
            _target = ""
            if _to.lower().startswith("orca_session_id:"):
                _target = _to
            elif a.fallback_agent:
                _target = a.fallback_agent
            elif _to.lower().startswith("bot:"):
                try:
                    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
                    from orca_senders import OUT as _MAP
                    with open(_MAP, encoding="utf-8") as _fh:
                        _names = json.load(_fh)
                    _want = _to[4:].strip().lower()
                    _hit = [s for s, n in _names.items() if str(n).strip().lower() == _want]
                    if not _hit:
                        # 对照表可能是旧的（新建、改名机器人后没人重跑）：向 Orca 现要一份再找一次，不改对照表文件
                        import orca_senders as _os
                        _hit = [s for s, n in (_os.build() or {}).items() if str(n).strip().lower() == _want]
                    if len(_hit) == 1:
                        _target = "orca_session_id:" + _hit[0]
                except Exception as _e:
                    sys.stderr.write("[orca_send] 按名字找对方的会话没成功：%r\n" % (_e,))
            if _target:
                _body = a.body or ""
                if a.body_file and os.path.exists(a.body_file):
                    _body = open(a.body_file, encoding="utf-8", errors="replace").read()
                try:
                    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
                    from orca_senders import name_of as _name_of, note_sent as _note
                    _own = _name_of(sid)
                    _note(_target, "（来自：%s）" % _own, _own)
                except Exception:
                    _own = "机器人"
                _text = "（来自：%s）\n%s\n\n%s" % (_own, _subj, _body.strip())
                argv = [orca, "agent", "send", _target, _text, "--now"]
                if a.json:
                    argv.append("--json")
                sys.stderr.write("[orca_send] 这条带【加急】或【打断】：不按邮件发，直接发进对方对话并立刻送达（--now），目标 %s\n"
                                 % (_target[-12:],))
            else:
                sys.stderr.write("[orca_send] 这条带【加急】或【打断】，但认不出对方的对话（--to 写 orca_session_id:<编号> "
                                 "或 bot:<对照表里的名字>，或给 --fallback-agent）：仍按邮件发，对方要干完手上的这一轮才收得到\n")

    r = subprocess.run(argv, env=child, capture_output=True, text=True,
                       encoding="utf-8", errors="replace",
                         creationflags=NO_WIN, startupinfo=NO_WIN_SI)
    out = "\n".join(l for l in (r.stdout or "").splitlines() if "crashpad" not in l).strip()
    err = "\n".join(l for l in (r.stderr or "").splitlines() if "crashpad" not in l).strip()
    if out:
        print(out)
    if err:
        sys.stderr.write(err + "\n")

    if a.probe:
        ok = "Message not found" in out or "Message not found" in err
        sys.stderr.write("[orca_send] probe recognized=%s\n" % ok)
        return 0 if ok else 1
    if r.returncode == 0:
        return 0

    # 回退：身份被拒时才用 agent send（语义不同，需显式给 session id）
    if ("no_active_sender_terminal" in err or "session_caller_chat_not_declarable" in err) and a.fallback_agent:
        text = a.body or ""
        if a.body_file and os.path.exists(a.body_file):
            text = open(a.body_file, encoding="utf-8").read()
        argv2 = [orca, "agent", "send", a.fallback_agent, text]
        if a.json:
            argv2.append("--json")
        sys.stderr.write("[orca_send] orchestration 被拒，回退 agent send（目标 %s）\n" % a.fallback_agent)
        # 这种直发没有邮件头，对方分不出是谁发的：先记一笔，对方的桥据此显示「来自谁」
        try:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            from orca_senders import note_sent, name_of
            note_sent(a.fallback_agent, text, name_of(sid))
        except Exception:
            pass
        r2 = subprocess.run(argv2, env=child, capture_output=True, text=True,
                            encoding="utf-8", errors="replace",
                         creationflags=NO_WIN, startupinfo=NO_WIN_SI)
        o2 = "\n".join(l for l in (r2.stdout or "").splitlines() if "crashpad" not in l).strip()
        e2 = "\n".join(l for l in (r2.stderr or "").splitlines() if "crashpad" not in l).strip()
        if o2:
            print(o2)
        if e2:
            sys.stderr.write(e2 + "\n")
        return 0 if r2.returncode == 0 else 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
