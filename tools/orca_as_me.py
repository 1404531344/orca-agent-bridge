"""用千问桥的环境执行 orca 命令（这样发送者就是「千问-大脑」本人）。"""
import os, subprocess, sys, psutil

ORCA = os.environ.get("ORCA_CLI") or os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Programs", "orca", "resources", "bin", "orca.exe")
KEYS = ("ORCA_AGENT_SESSION_ID", "ORCA_AGENT_SESSION_SPAWN_TOKEN", "ORCA_CLI_COMMAND",
        "ORCA_TERMINAL_HANDLE", "ORCA_WORKSPACE_ID", "ORCA_AGENT_KEY")

env = None
for p in psutil.process_iter(["pid", "cmdline"]):
    argv = p.info.get("cmdline") or []
    if any(os.path.basename(a) == "qw_acp.py" for a in argv) and "--acp" in argv:
        try:
            e = p.environ()
        except Exception:
            continue
        if e.get("ORCA_AGENT_SESSION_ID"):
            env = e
            break
if not env:
    print("找不到千问桥进程")
    sys.exit(2)

child = dict(os.environ)
for k in KEYS:
    if env.get(k):
        child[k] = env[k]
child["ORCA_CLI_COMMAND"] = ORCA

args = sys.argv[1:]
r = subprocess.run([ORCA] + args, env=child, capture_output=True, text=True,
                   encoding="utf-8", errors="replace")
print("sid=%s" % child.get("ORCA_AGENT_SESSION_ID", "")[:8])
print((r.stdout or "").strip()[:1200])
if r.returncode:
    print("stderr:", (r.stderr or "").strip()[:600])
sys.exit(r.returncode)