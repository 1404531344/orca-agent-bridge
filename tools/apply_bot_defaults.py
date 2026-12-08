"""给新建的 bot 批量写「初值」：模型、推理强度。

为什么必须关 Orca：Orca 把 bot 列表缓存在内存里，运行时外部写库会被它下次保存覆盖。
所以流程是「关 Orca → 写库 → 重开 Orca」。

⚠ 这个脚本会关掉 Orca，**所有 bot 会话会断开**（adbreverse、游戏服务端不受影响）。
  请从 Orca 外面运行（PowerShell / 别的终端），不要在 Orca 的 bot 会话里跑，
  否则跑到一半自己也被关掉。

用法：
  python apply_bot_defaults.py --dry-run            # 只看会给谁写什么
  python apply_bot_defaults.py --yes                # 关 Orca → 写 → 重开
  python apply_bot_defaults.py --yes --no-restart   # 只关不重开
  python apply_bot_defaults.py --yes --from bot-41  # 指定供体（默认按族自动挑）
"""
import argparse
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time

PROFILE_DB = os.path.join(os.environ.get("APPDATA", ""), "orca", "profiles",
                          "local-default", "profile-state.db")
ORCA_EXE = os.environ.get("ORCA_EXE") or os.path.join(
    os.environ.get("LOCALAPPDATA", ""), "Programs", "orca", "Orca.exe")
LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "apply_bot_defaults.log")
FAMILY = {"doubao2": "doubao"}


def log(msg):
    line = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line)
    try:
        with io.open(LOG, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def family(agent):
    return FAMILY.get((agent or "").lower(), (agent or "").lower())


def orca_pids():
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Orca.exe", "/NH"],
                             capture_output=True, text=True, timeout=15).stdout
    except Exception:
        return []
    pids = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1].isdigit():
            pids.append(int(parts[1]))
    return pids


def load_bots():
    con = sqlite3.connect("file:%s?mode=ro" % PROFILE_DB.replace("\\", "/"), uri=True)
    try:
        row = con.execute(
            "select payload from profile_state_documents where domain='botsNewerAgents'"
        ).fetchone()
    finally:
        con.close()
    return json.loads(row[0]) if row else []


def plan(bots, donor_folder=None):
    """算出要给谁写什么：只补空的，不动已有值。"""
    donors = {}
    for b in bots:
        launch = b.get("launch") or {}
        if launch.get("model"):
            fam = family(b.get("agent"))
            # 同族里优先用「设置最全」的（带 effort 的优先），其次最近更新的
            score = (1 if (launch.get("options") or {}).get("effort") else 0, b.get("updatedAt") or 0)
            if donor_folder and b.get("folder") == donor_folder:
                score = (9, 9)
            if fam not in donors or score > donors[fam][0]:
                donors[fam] = (score, b)

    changes = []
    for b in bots:
        launch = b.get("launch") or {}
        if launch.get("model"):
            continue
        d = donors.get(family(b.get("agent")))
        if not d:
            continue
        src = d[1]
        src_launch = src.get("launch") or {}
        new_launch = {"model": src_launch.get("model")}
        effort = (src_launch.get("options") or {}).get("effort")
        if effort:
            new_launch["options"] = {"effort": effort}
        changes.append((b, new_launch, src))
    return changes


def close_orca(wait=20):
    pids = orca_pids()
    if not pids:
        return True
    log("关闭 Orca（pid %s）…" % ",".join(map(str, pids)))
    subprocess.run(["taskkill", "/IM", "Orca.exe"], capture_output=True, timeout=30)
    t0 = time.time()
    while time.time() - t0 < wait:
        if not orca_pids():
            return True
        time.sleep(1)
    log("普通关闭没退干净，强制结束")
    subprocess.run(["taskkill", "/F", "/IM", "Orca.exe"], capture_output=True, timeout=30)
    time.sleep(3)
    return not orca_pids()


def backup_db():
    ts = time.strftime("%Y%m%d-%H%M%S")
    for suffix in ("", "-wal", "-shm"):
        src = PROFILE_DB + suffix
        if os.path.isfile(src):
            shutil.copy2(src, "%s.bak-%s%s" % (PROFILE_DB, ts, suffix))
    log("已备份 profile 库（.bak-%s）" % ts)


def apply(changes):
    con = sqlite3.connect(PROFILE_DB)
    try:
        row = con.execute(
            "select payload from profile_state_documents where domain='botsNewerAgents'"
        ).fetchone()
        bots = json.loads(row[0])
        by_id = {b["id"]: b for b in bots}
        for b, new_launch, _src in changes:
            by_id[b["id"]]["launch"] = new_launch
            by_id[b["id"]]["updatedAt"] = int(time.time() * 1000)
        con.execute(
            "update profile_state_documents set payload=?, revision=revision+1, updated_at=? "
            "where domain='botsNewerAgents'",
            (json.dumps(bots, ensure_ascii=False), int(time.time() * 1000)))
        con.commit()
    finally:
        con.close()


def restart_orca():
    if not os.path.isfile(ORCA_EXE):
        log("找不到 Orca.exe（%s），请手动打开" % ORCA_EXE)
        return
    subprocess.Popen([ORCA_EXE], cwd=os.path.dirname(ORCA_EXE), close_fds=True)
    log("已重新打开 Orca")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="donor")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--yes", action="store_true", help="确认要关 Orca")
    ap.add_argument("--no-restart", action="store_true")
    args = ap.parse_args()

    if not os.path.isfile(PROFILE_DB):
        log("找不到 profile 库：%s" % PROFILE_DB)
        return 1

    bots = load_bots()
    changes = plan(bots, args.donor)
    if not changes:
        log("没有需要写初值的 bot（都有模型了）")
        return 0

    log("计划写入 %d 个 bot：" % len(changes))
    for b, new_launch, src in changes:
        log("  %-12s %-9s 空 → %s   （供体 %s）" % (
            b.get("folder"), b.get("agent"),
            json.dumps(new_launch, ensure_ascii=False), src.get("folder")))

    if args.dry_run:
        log("dry-run：未关闭 Orca、未写入")
        return 0
    if not args.yes:
        log("要真的写，请加 --yes（会关闭 Orca）")
        return 2

    if not close_orca():
        log("Orca 没关干净，放弃写入（避免被覆盖）")
        return 3
    backup_db()
    apply(changes)
    log("写入完成")
    if not args.no_restart:
        restart_orca()
    return 0


if __name__ == "__main__":
    sys.exit(main())