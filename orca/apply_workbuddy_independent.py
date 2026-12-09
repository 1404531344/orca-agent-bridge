# -*- coding: utf-8 -*-
"""apply_workbuddy_independent.py — 把暂存目录里做好的「WorkBuddy 独立条目」装到正在用的 Orca，并撤掉之前的占槽改动。

步骤（任何一步失败就把文件换回备份并重启 Orca）：
  1. 关闭 Orca
  2. 备份：app.asar、所有要替换的解包文件、配置库 profile-state.db
  3. 换文件：暂存目录的 app.asar + 14 个打过补丁的解包文件；
     另外 11 个只为占槽改过的文件（语言包等）从原版副本取回
  4. 核对包头与文件一致；不一致就回滚
  5. 配置库：去掉 kilo 的命令覆盖和聊天通道；WorkBuddy 这个机器人的智能体从 kilo 改成 workbuddy
  6. 重启 Orca，报告进程数和启动错误条数

用法：python apply_workbuddy_independent.py [--no-restart] [--files-only]
回滚：python rollback_workbuddy_independent.py <备份目录>
"""
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

HERE = r"D:\Tools\orca"
STAGE = os.path.join(HERE, "stage_wb", "resources")
PRISTINE = os.path.join(HERE, "pristine_14299", "s2", "resources")
LIVE = os.path.expandvars(r"%LOCALAPPDATA%\Programs\orca\resources")
DB = os.path.expandvars(r"%APPDATA%\orca\profiles\local-default\profile-state.db")
BOTS_DIR = os.path.expanduser(r"~\.orca\bots")
FATAL = os.path.expandvars(r"%APPDATA%\orca\bootstrap-fatal.log")
PY = sys.executable
AGENT = "workbuddy"

# 打过补丁的解包文件（相对 app.asar.unpacked）
PATCHED = [
    "out/shared/agent-launch/catalog/tui-agent-config.js",
    "out/shared/agent-launch/catalog/tui-agent-display-names.js",
    "out/shared/agent-launch/permissions/agent-chat-permission-support.js",
    "out/shared/bots/bot-record-schemas.js",
    "out/shared/agent-launch/catalog/tui-agent-selection.js",
    "out/shared/agent-launch/permissions/tui-agent-permissions.js",
    "out/shared/skills/installation/skills-cli-agent-keys.js",
    "out/main/chunks/node-daemon-startup-B3F5h8hu.js",
    "out/main/chunks/node-workers-zod-startup-CKGTkM2L.js",
    "out/main/chunks/node-scanner-startup-a6E4jNHW.js",
    "out/renderer/assets/markdown-preview-document.worker-B2fC7j5a.js",
    "out/renderer/assets/client-DfSk-a9L.js",
    "out/renderer/assets/code-font-smoothing-Ck-Z_4Fy.js",
    "out/renderer/assets/agent-catalog-B4sYLOyS.js",
]
# 只为占槽改过、这次直接从原版副本取回的文件
RESTORE = [
    "out/main/chunks/en-Mlr5AJcD.json",
    "out/renderer/assets/de-Cnm6LiwW.json", "out/renderer/assets/es-BeS1W0q8.json",
    "out/renderer/assets/fr-ClFJI9aD.json", "out/renderer/assets/ja-DssQCOgG.json",
    "out/renderer/assets/ko-E9S6gsqk.json", "out/renderer/assets/pt-B-Gvs5hz.json",
    "out/renderer/assets/ru-Be7zijqR.json", "out/renderer/assets/tr-CMNEvdmL.json",
    "out/renderer/assets/zh-CDiXxaA0.json", "out/renderer/assets/zh-Hant-BYLRuspR.json",
]


def say(msg):
    print("%s %s" % (time.strftime("%H:%M:%S"), msg))


def orca_count():
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Orca.exe"], capture_output=True, text=True,
                         encoding="utf-8", errors="replace").stdout
    return out.lower().count("orca.exe")


def fatal_count():
    try:
        return sum(1 for _ in open(FATAL, encoding="utf-8", errors="replace"))
    except OSError:
        return 0


def start_orca():
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                    os.path.join(HERE, "restart-orca.ps1")], capture_output=True, text=True,
                   encoding="utf-8", errors="replace", timeout=180)


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def put_back(backup):
    shutil.copy2(os.path.join(backup, "app.asar"), os.path.join(LIVE, "app.asar"))
    src = os.path.join(backup, "unpacked")
    for dp, _, fs in os.walk(src):
        for f in fs:
            p = os.path.join(dp, f)
            shutil.copy2(p, os.path.join(LIVE, "app.asar.unpacked", os.path.relpath(p, src)))
    if os.path.exists(os.path.join(backup, "profile-state.db")):
        shutil.copy2(os.path.join(backup, "profile-state.db"), DB)


def patch_db(backup):
    shutil.copy2(DB, os.path.join(backup, "profile-state.db"))
    c = sqlite3.connect(DB, timeout=20)
    rev = int(c.execute("select value from profile_state_meta where key='revision'").fetchone()[0])
    new_rev = rev + 1
    now = int(time.time() * 1000)

    def save(domain, obj):
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
        c.execute("update profile_state_documents set payload=?, content_hash=?, revision=?, updated_at=? "
                  "where domain=?", (text, hashlib.sha256(text.encode("utf-8")).hexdigest(), new_rev, now, domain))

    payload, = c.execute("select payload from profile_state_documents where domain='settings'").fetchone()
    d = json.loads(payload)
    ov = d.get("agentCmdOverrides") or {}
    removed = ov.pop("kilo", None)
    ncp = d.get("nativeChatProviders") or {}
    ncp.pop("kilo", None)
    d["agentCmdOverrides"] = ov
    d["nativeChatProviders"] = ncp
    save("settings", d)
    say("配置：去掉 kilo 的命令覆盖（原值 %s）和聊天通道" % removed)

    moved = []
    for domain in ("botsNewerAgents", "bots"):
        row = c.execute("select payload from profile_state_documents where domain=?", (domain,)).fetchone()
        if not row:
            continue
        bots = json.loads(row[0])
        touched = False
        for b in bots if isinstance(bots, list) else []:
            if b.get("agent") == "kilo":
                b["agent"] = AGENT
                b["chatSessionId"] = None
                b["name"] = "WorkBuddy"
                b["updatedAt"] = now
                touched = True
                moved.append(b.get("id"))
        if touched:
            save(domain, bots)
    c.execute("update profile_state_meta set value=? where key='revision'", (str(new_rev),))
    c.commit()
    say("机器人改挂到独立条目：%s" % moved)

    fixed = 0
    for name in os.listdir(BOTS_DIR):
        bj = os.path.join(BOTS_DIR, name, "bot.json")
        if not os.path.isfile(bj):
            continue
        try:
            rec = json.load(open(bj, encoding="utf-8"))
        except Exception:
            continue
        if rec.get("agent") == "kilo":
            shutil.copy2(bj, os.path.join(backup, "botjson-" + name + ".json"))
            rec["agent"] = AGENT
            rec["name"] = "WorkBuddy"
            open(bj, "w", encoding="utf-8").write(json.dumps(rec, ensure_ascii=False, indent=2))
            fixed += 1
    say("机器人配置文件改好 %d 个" % fixed)
    chk = sqlite3.connect("file:%s?mode=ro" % DB.replace(os.sep, "/"), uri=True)
    kinds = chk.execute("select typeof(payload), typeof(content_hash) from profile_state_documents "
                        "where domain='settings'").fetchone()
    chk.close()
    c.close()
    assert kinds == ("text", "text"), kinds


def main():
    global STAGE, PRISTINE, LIVE, DB
    import argparse
    ap = argparse.ArgumentParser(description="把暂存目录里做好的 WorkBuddy 独立条目装到正在用的 Orca")
    ap.add_argument("--stage", default=STAGE, help="打好补丁的暂存 resources 目录")
    ap.add_argument("--pristine", default=PRISTINE, help="同一版本的原版 resources 目录")
    ap.add_argument("--live", default=LIVE, help="正在用的 Orca 的 resources 目录")
    ap.add_argument("--db", default=DB, help="Orca 配置库 profile-state.db")
    ap.add_argument("--no-restart", action="store_true")
    ap.add_argument("--files-only", action="store_true", help="只换文件，不改配置库")
    a = ap.parse_args()
    STAGE, PRISTINE, LIVE, DB = a.stage, a.pristine, a.live, a.db
    restart = not a.no_restart
    verify = os.path.join(os.path.dirname(os.path.abspath(__file__)), "verify_asar_14299.py")
    backup = os.path.join(HERE, "backup_wbindep_" + time.strftime("%Y%m%d_%H%M%S"))
    os.makedirs(os.path.join(backup, "unpacked"), exist_ok=True)
    say("=== 开始：装 WorkBuddy 独立条目 ===")
    f0 = fatal_count()
    say("Orca 进程 %d 个，启动错误记录 %d 条" % (orca_count(), f0))

    say("暂存目录核对：")
    r = subprocess.run([PY, verify, "--resources", STAGE],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    say("   " + (r.stdout or r.stderr).strip().splitlines()[-1])
    if r.returncode != 0:
        say("暂存目录自己都对不上，停手；什么都没改")
        return 1

    subprocess.run(["taskkill", "/IM", "Orca.exe", "/F"], capture_output=True)
    for _ in range(20):
        if orca_count() == 0:
            break
        time.sleep(1)
    if orca_count():
        say("关不掉 Orca，停手；什么都没改")
        return 1
    say("Orca 已关闭")

    try:
        shutil.copy2(os.path.join(LIVE, "app.asar"), os.path.join(backup, "app.asar"))
        for rel in PATCHED + RESTORE:
            src = os.path.join(LIVE, "app.asar.unpacked", rel.replace("/", os.sep))
            dst = os.path.join(backup, "unpacked", rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
        say("备份完成：%s" % backup)

        shutil.copy2(os.path.join(STAGE, "app.asar"), os.path.join(LIVE, "app.asar"))
        for rel in PATCHED:
            shutil.copy2(os.path.join(STAGE, "app.asar.unpacked", rel.replace("/", os.sep)),
                         os.path.join(LIVE, "app.asar.unpacked", rel.replace("/", os.sep)))
        for rel in RESTORE:
            shutil.copy2(os.path.join(PRISTINE, "app.asar.unpacked", rel.replace("/", os.sep)),
                         os.path.join(LIVE, "app.asar.unpacked", rel.replace("/", os.sep)))
        say("文件已换：app.asar + 补丁文件 %d 个 + 取回原版 %d 个" % (len(PATCHED), len(RESTORE)))

        r = subprocess.run([PY, verify, "--resources", LIVE],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        say("现用目录核对：" + (r.stdout or r.stderr).strip().splitlines()[-1])
        if r.returncode != 0:
            raise RuntimeError("换完以后包头和文件对不上")

        if not a.files_only:
            patch_db(backup)
    except Exception as e:
        say("出错，把文件换回备份：%r" % (e,))
        put_back(backup)
        if restart:
            start_orca()
            say("Orca 已按原样重启，进程 %d 个" % orca_count())
        return 1

    if restart:
        say("重启 Orca …")
        start_orca()
        time.sleep(5)
        say("Orca 进程 %d 个；启动错误记录 %d -> %d 条" % (orca_count(), f0, fatal_count()))
    say("=== 完成；备份在 %s ===" % backup)
    return 0


if __name__ == "__main__":
    sys.exit(main())
