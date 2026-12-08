"""比对两个 Orca bot 的配置，并把主 bot 的设置复制给分身。

为什么需要它：分身是 Orca 新建的 bot（新的目录、新的会话），它不会自动继承
主 bot 的模型、人设、通知设置。桥这边已经能做到「每轮按 Orca 记录对齐模型」，
但人设（SOUL.md）和通知设置还是要人手动补——这个脚本把这一步自动化。

能安全复制的：
  - SOUL.md（人设）——直接写文件，改前备份
  - models.json（模型清单缓存）——桥的缓存，复制不会影响 Orca
  - launch / notifications（模型、通知开关）——写 Orca 的 profile 库，
    必须在 Orca 关闭时才能写，否则会被内存里的旧状态覆盖；检测到 Orca 在跑
    就只报告、不写入

用法：
  python bot_parity.py --from bot-41 --to 2-8            # 比对并复制（Orca 关闭时才写库）
  python bot_parity.py --from bot-41 --to 2-8 --dry-run  # 只看差异
  python bot_parity.py --list                            # 列出所有 bot 及其设置
"""
import argparse
import io
import json
import os
import shutil
import sqlite3
import subprocess
import time

BOTS = os.path.join(os.path.expanduser("~"), ".orca", "bots")
PROFILE_DB = os.path.join(os.environ.get("APPDATA", ""), "orca", "profiles",
                          "local-default", "profile-state.db")
DEFAULT_MARK = "until my owner says I can"


def orca_running() -> bool:
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq Orca.exe", "/NH"],
            capture_output=True, text=True, timeout=10).stdout
        return "Orca.exe" in out
    except Exception:
        return True


def load_bots():
    con = sqlite3.connect("file:%s?mode=ro" % PROFILE_DB.replace("\\", "/"), uri=True)
    try:
        row = con.execute(
            "select payload from profile_state_documents where domain='botsNewerAgents'"
        ).fetchone()
    finally:
        con.close()
    return {b.get("folder"): b for b in json.loads(row[0])} if row else {}


def read_soul(folder):
    p = os.path.join(BOTS, folder, "SOUL.md")
    return io.open(p, encoding="utf-8").read() if os.path.isfile(p) else ""


FAMILY = {"doubao2": "doubao"}


def family(agent):
    a = (agent or "").lower()
    return FAMILY.get(a, a)


def is_default_soul(text):
    t = (text or "").strip()
    return len(t) < 420 and DEFAULT_MARK in t


def copy_soul(src_folder, dst_folder, dry):
    src = read_soul(src_folder)
    if not src.strip():
        print("  源 bot 没有 SOUL.md，跳过")
        return False
    dst_path = os.path.join(BOTS, dst_folder, "SOUL.md")
    if os.path.isfile(dst_path):
        bak = dst_path + ".bak-" + time.strftime("%H%M%S")
        if not dry:
            shutil.copy2(dst_path, bak)
        print("  备份：%s" % os.path.basename(bak))
    if not dry:
        io.open(dst_path, "w", encoding="utf-8").write(src)
    print("  SOUL.md：%d 字 → %s" % (len(src), dst_folder))
    return True


def copy_db_fields(src_bot, dst_bot, dry):
    """写 Orca 的 profile 库：模型、通知、头像。Orca 在跑时不写（会被覆盖）。"""
    fields = {k: dst_bot.get(k) for k in ("launch", "notifications", "avatar")}
    want = {k: src_bot.get(k) for k in ("launch", "notifications", "avatar")}
    diff = {k: (fields.get(k), want.get(k)) for k in want if fields.get(k) != want.get(k)}
    if not diff:
        print("  模型/通知/头像：已一致")
        return 0
    for k, (old, new) in diff.items():
        print("  %-14s %s → %s" % (k, json.dumps(old, ensure_ascii=False), json.dumps(new, ensure_ascii=False)))
    if orca_running():
        print("  注意：Orca 正在运行，写库会被内存状态覆盖，这次只报告不写入；")
        print("    关掉 Orca 后重跑本命令即可写入（或直接在设置面板里改一次）。")
        return len(diff)
    if dry:
        return len(diff)
    con = sqlite3.connect(PROFILE_DB)
    try:
        row = con.execute(
            "select payload from profile_state_documents where domain='botsNewerAgents'"
        ).fetchone()
        bots = json.loads(row[0])
        for b in bots:
            if b.get("folder") == dst_bot.get("folder"):
                for k, (_o, nv) in diff.items():
                    b[k] = nv
        con.execute(
            "update profile_state_documents set payload=?, revision=revision+1, "
            "updated_at=? where domain='botsNewerAgents'",
            (json.dumps(bots, ensure_ascii=False), int(time.time() * 1000)))
        con.commit()
        print("  已写入 profile 库（Orca 下次启动生效）")
    finally:
        con.close()
    return len(diff)


def copy_models(src_folder, dst_folder, dry):
    """桥的模型清单缓存；两个桥各有自己的 models.json。"""
    src = os.path.join(BOTS, src_folder, "models.json")
    if not os.path.isfile(src):
        return
    dst = os.path.join(BOTS, dst_folder, "models.json")
    if os.path.isfile(dst) and os.path.getsize(dst) >= os.path.getsize(src):
        print("  models.json：目标已够新，跳过")
        return
    if not dry:
        shutil.copy2(src, dst)
    print("  models.json：已复制")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="src")
    ap.add_argument("--to", dest="dst")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--auto", action="store_true", help="给默认人设的 bot 自动补人设（可挂计划任务）")
    args = ap.parse_args()

    bots = load_bots()
    if args.auto:
        fixed = 0
        by_family = {}
        for folder, b in bots.items():
            by_family.setdefault(family(b.get("agent")), []).append((folder, b))
        for fam, members in by_family.items():
            donors = [(f, b) for f, b in members
                      if not is_default_soul(read_soul(f)) and len(read_soul(f)) > 200]
            if not donors:
                continue
            donors.sort(key=lambda x: len(read_soul(x[0])), reverse=True)
            for folder, b in members:
                if is_default_soul(read_soul(folder)) and folder != donors[0][0]:
                    if copy_soul(donors[0][0], folder, False):
                        fixed += 1
        print("自动补齐 %d 个 bot 的人设" % fixed)
        return 0
    if args.list or not (args.src and args.dst):
        print("现存 bot：")
        for folder, b in sorted(bots.items()):
            soul = read_soul(folder)
            print("  %-12s %-9s model=%-22s paused=%-5s soul=%d 字%s" % (
                folder, b.get("agent"), (b.get("launch") or {}).get("model"),
                b.get("paused"), len(soul), "（默认模板）" if is_default_soul(soul) else ""))
        return 0

    src, dst = bots.get(args.src), bots.get(args.dst)
    if not src or not dst:
        print("找不到 bot：%s / %s" % (args.src, args.dst))
        return 1
    if family(src.get("agent")) != family(dst.get("agent")):
        print("不是同一族（%s vs %s），拒绝复制" % (src.get("agent"), dst.get("agent")))
        return 1

    print("从 %s（%s）复制到 %s（%s）" % (args.src, src.get("name"), args.dst, dst.get("name")))
    changed = 0
    dst_soul = read_soul(args.dst)
    if is_default_soul(dst_soul):
        changed += 1 if copy_soul(args.src, args.dst, args.dry_run) else 0
    else:
        print("  SOUL.md：目标已自定义（%d 字），不覆盖" % len(dst_soul))
    changed += copy_db_fields(src, dst, args.dry_run)
    copy_models(args.src, args.dst, args.dry_run)
    print("完成%s" % ("（dry-run，未写入）" if args.dry_run else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())