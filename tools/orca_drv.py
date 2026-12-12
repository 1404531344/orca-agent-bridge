# -*- coding: utf-8 -*-
r"""orca_drv.py — 用本侧桥身份直接跑任意 orca.exe 子命令（只读查询用，如 inbox）。

用法：
  python D:\Tools\orca-env\orca_drv.py inbox --limit 20 --full
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import orca_send as S


def main() -> int:
    from_session = ""
    args = sys.argv[1:]
    if args and args[0].startswith("--from-session="):
        from_session = args[0].split("=", 1)[1]
        args = args[1:]
    found = S.find_bridge("doubao")
    if from_session:
        pinned = S.find_bridge_by_session(from_session)
        if pinned:
            found = pinned
    if not found:
        sys.stderr.write("[orca_drv] no bridge\n")
        return 2
    _, pid, env = found
    orca = env.get("ORCA_CLI_COMMAND") or S.DEFAULT_ORCA
    child = dict(os.environ)
    for k in S.IDENTITY_KEYS:
        if env.get(k):
            child[k] = env[k]
    child["ORCA_CLI_COMMAND"] = orca
    argv = [orca, "orchestration"] + args
    r = subprocess.run(argv, env=child, capture_output=True, text=True,
                       encoding="utf-8", errors="replace",
                       creationflags=S.NO_WIN, startupinfo=S.NO_WIN_SI)
    out = "\n".join(l for l in (r.stdout or "").splitlines() if "crashpad" not in l).strip()
    err = "\n".join(l for l in (r.stderr or "").splitlines() if "crashpad" not in l).strip()
    if out:
        print(out)
    if err:
        sys.stderr.write(err + "\n")
    return 0 if r.returncode == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
