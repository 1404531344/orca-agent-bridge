# -*- coding: utf-8 -*-
"""rollback_workbuddy_independent.py — 把 apply_workbuddy_independent.py 换掉的文件和配置库原样换回去（Orca 必须先关闭）。

用法：python rollback_workbuddy_independent.py <备份目录> [--restart]
"""
import os
import shutil
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
LIVE = os.path.expandvars(r"%LOCALAPPDATA%\Programs\orca\resources")
DB = os.path.expandvars(r"%APPDATA%\orca\profiles\local-default\profile-state.db")
BOTS_DIR = os.path.expanduser(r"~\.orca\bots")


def main():
    global LIVE, DB
    backup = sys.argv[1]
    if "--live" in sys.argv:
        LIVE = sys.argv[sys.argv.index("--live") + 1]
    if "--db" in sys.argv:
        DB = sys.argv[sys.argv.index("--db") + 1]
    if "--restart" in sys.argv and "--restart-script" in sys.argv:
        restart_script = sys.argv[sys.argv.index("--restart-script") + 1]
    else:
        restart_script = r"D:\Tools\orca\restart-orca.ps1"
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Orca.exe"], capture_output=True, text=True,
                         encoding="utf-8", errors="replace").stdout
    if "orca.exe" in out.lower():
        print("Orca 还开着，先关掉再回滚")
        return 1
    shutil.copy2(os.path.join(backup, "app.asar"), os.path.join(LIVE, "app.asar"))
    n = 0
    src = os.path.join(backup, "unpacked")
    for dp, _, fs in os.walk(src):
        for f in fs:
            p = os.path.join(dp, f)
            shutil.copy2(p, os.path.join(LIVE, "app.asar.unpacked", os.path.relpath(p, src)))
            n += 1
    print("文件换回 %d 个 + app.asar" % n)
    if os.path.exists(os.path.join(backup, "profile-state.db")):
        shutil.copy2(os.path.join(backup, "profile-state.db"), DB)
        print("配置库已换回")
    for name in os.listdir(backup):
        if name.startswith("botjson-") and name.endswith(".json"):
            shutil.copy2(os.path.join(backup, name),
                         os.path.join(BOTS_DIR, name[len("botjson-"):-5], "bot.json"))
            print("机器人配置换回", name[len("botjson-"):-5])
    if "--restart" in sys.argv:
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                        restart_script], capture_output=True, timeout=180)
        time.sleep(3)
    return 0


if __name__ == "__main__":
    sys.exit(main())
