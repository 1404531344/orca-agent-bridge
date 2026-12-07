# -*- coding: utf-8 -*-
r"""orca_send.py — 用「本侧桥进程自己那份 Orca 会话身份」调用 orca.exe。

为什么需要它（WO-49 实测结论）：
  Orca 1.4.290 对 ACP 代理发的是 *agent session* 身份（ORCA_AGENT_SESSION_ID 等），
  不是 pty 终端的 ORCA_TERMINAL_HANDLE（后者在 ACP 代理里根本没有，桥写空串是正常的）。
  而 agent 的工具 shell 是桌面应用另起的（不在桥的进程树里），env 不继承，
  所以直接跑 orca.exe orchestration send 会报 no_active_sender_terminal。
  本脚本从「本侧桥进程」读出那份身份，只注入调用端这一个子进程——用的仍是自己的会话，不冒名。

用法：
  python tools\orca_send.py --bridge doubao \
      --to bot:<对方 bot 名> --type handoff --subject "…" --body-file <正文 UTF-8 文件> --json

  --bridge   doubao | qwen | wb     选哪一支桥的身份（默认 doubao）
  --body-file 正文从文件读（含中文必用）；短句可用 --body 内联

  --probe    不发消息：只做身份探针（reply 一个不存在的 id，看是否被识别）
  --fallback-agent <session_id>  身份被拒时回退 orca agent send <session_id> "正文"

找 orca.exe 的顺序：环境变量 ORCA_EXE → 环境变量 ORCA_CLI_COMMAND → %LOCALAPPDATA%\
Programs\orca\resources\bin\orca.exe → PATH 里的 orca。要覆盖就设 ORCA_EXE，不必改本文件。

退出码：0 成功；1 CLI 失败；2 参数/环境问题。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys

try:
    import psutil
except ImportError:  # pragma: no cover
    sys.stderr.write("需要 psutil：pip install psutil\n")
    raise SystemExit(2)

NEEDLES = {
    "doubao": "doubao_acp.py",
    "qwen": "qw_acp.py",
    "wb": "wb_acp.py",
}
def default_orca() -> str:
    """orca.exe 的位置：先看覆盖变量，再按 LOCALAPPDATA 拼默认安装路径，最后交给 PATH。"""
    for key in ("ORCA_EXE", "ORCA_CLI_COMMAND"):
        p = os.environ.get(key)
        if p and os.path.exists(p):
            return p
    base = os.environ.get("LOCALAPPDATA")
    if base:
        cand = os.path.join(base, "Programs", "orca", "resources", "bin", "orca.exe")
        if os.path.exists(cand):
            return cand
    return "orca.exe"


DEFAULT_ORCA = default_orca()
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


def find_bridge(kind: str):
    """找本侧桥里最新、且确实带着会话身份的那个进程。"""
    needle = NEEDLES[kind]
    best = None
    for p in psutil.process_iter(["pid", "name", "cmdline", "create_time"]):
        try:
            argv = p.info.get("cmdline") or []
            names = [os.path.basename(x) for x in argv]
            if needle not in names or "--acp" not in argv:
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
    ap.add_argument("--probe", action="store_true", help="不发消息，只验身份")
    ap.add_argument("--fallback-agent", default="", help="身份被拒时回退 orca agent send <session_id>")
    a = ap.parse_args()

    found = find_bridge(a.bridge)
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
        if not a.to:
            sys.stderr.write("[orca_send] 缺 --to\n")
            return 2
        argv = [orca, "orchestration", "send", "--to", a.to, "--type", a.type]
        if a.subject:
            argv += ["--subject", a.subject]
        if a.body_file:
            argv += ["--body-file", a.body_file]
        else:
            argv += ["--body", a.body]
        if a.json:
            argv.append("--json")

    r = subprocess.run(argv, env=child, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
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
        r2 = subprocess.run(argv2, env=child, capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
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
