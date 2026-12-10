"""停摆判据引擎：把「监工」的规则化职责变成脚本，不需要 bot、不吃模型额度。

覆盖三类判断（原属监工）：
  R1 桥假运行：桥日志久无新行，且还挂着超时的 dbask/qwask/wbask 子进程
  R2 没人派活：队列里有「待领」，但项目目录整体静默超阈值
  R3 重复告警抑制：同一对象 30 分钟内只报一次

不覆盖（必须看屏幕或理解上下文）：
  · 面板空不空、画面有没有家园标识
  · 「静默」是正常等设备还是真卡死
这类仍要人或手来看，脚本只负责把可疑点捞出来。

用法：
  python stall_judge.py                 # 跑一轮，结果写 alerts.log 并打印
  python stall_judge.py --dry-run       # 只打印，不写状态
  python stall_judge.py --notify <sid>  # 额外用 orca agent send 通知某个会话
"""
import argparse
import io
import json
import os
import subprocess
import time

# 这些脚本由 pythonw 在后台运行；它们再去调命令行程序（orca.exe 等）时，
# 不加这个开关就会弹出一个黑色窗口。
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
# orca.exe 自己会再申请一个新的命令行窗口，光有上面这个开关还不够；
# 再告诉它「窗口按隐藏方式显示」，双保险。
NO_WIN_SI = subprocess.STARTUPINFO()
NO_WIN_SI.dwFlags |= subprocess.STARTF_USESHOWWINDOW
NO_WIN_SI.wShowWindow = 0          # SW_HIDE

ROOT_DEFAULT = r"D:\WorkBuddy\2026-12-04-03-20-16"
WD = ".watchdog"
ALERT_FILE = "alerts.log"
STATE_FILE = "judge-state.json"

BRIDGES = {
    "qwen": r"D:\Tools\qw-office\bridge.log",
    "doubao": r"D:\Tools\doubao-agent\bridge.log",
    "wb": r"D:\Tools\wb-agent\bridge.log",
}
QUEUE = r"reports\待派队列.md"

BRIDGE_SILENT_MIN = 10      # 桥日志多少分钟没新行算可疑
CHILD_STUCK_MIN = 5         # 子进程活了多少分钟还没退出算卡住
PROJECT_SILENT_MIN = 20     # 项目整体静默阈值（队列有活时才报）
COOLDOWN_MIN = 30           # 同一对象重复告警间隔
CHILD_NAMES = ("dbask.py", "qwask.py", "wbask.py")


def log(msg):
    print(time.strftime("%m-%d %H:%M:%S") + "  " + msg)


def wd_path(root, name):
    d = os.path.join(root, "reports", WD)
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, name)


def load_state(path):
    try:
        with io.open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def save_state(path, st):
    try:
        with io.open(path, "w", encoding="utf-8") as fh:
            json.dump(st, fh, ensure_ascii=False, indent=1)
    except OSError:
        pass


def age_min(ts):
    return (time.time() - ts) / 60.0


def stuck_children():
    """返回 [(pid, 脚本名, 活了分钟)]：超时仍在跑的 ask 子进程。"""
    out = []
    try:
        import psutil
    except ImportError:
        return out
    for p in psutil.process_iter(["pid", "cmdline", "create_time"]):
        try:
            argv = p.info.get("cmdline") or []
            name = next((os.path.basename(a) for a in argv if a.endswith(CHILD_NAMES)), None)
            if not name:
                continue
            alive = age_min(p.info["create_time"])
            if alive >= CHILD_STUCK_MIN:
                out.append((p.info["pid"], name, round(alive, 1)))
        except Exception:
            continue
    return out


def bridge_alerts():
    alerts = []
    kids = stuck_children()
    for tag, path in BRIDGES.items():
        if not os.path.isfile(path):
            continue
        silent = age_min(os.path.getmtime(path))
        if silent < BRIDGE_SILENT_MIN:
            continue
        mine = [k for k in kids if k[1] in CHILD_NAMES]
        if mine:
            who = "、".join("%s pid=%s 已 %.0f 分钟" % (n, pid, m) for pid, n, m in mine[:3])
            alerts.append(("bridge:%s" % tag,
                           "桥 %s 日志已 %.0f 分钟无新行，且子进程卡住：%s" % (tag, silent, who)))
    return alerts


def queue_todo_count(root):
    p = os.path.join(root, QUEUE)
    if not os.path.isfile(p):
        return -1
    n = 0
    for line in io.open(p, encoding="utf-8", errors="replace"):
        if line.startswith("|") and "待领" in line:
            n += 1
    return n


def project_silent_min(root):
    newest = 0.0
    for sub in ("reports", "cave2"):
        base = os.path.join(root, sub)
        for dp, _dn, fns in os.walk(base):
            if os.sep + WD in dp:
                continue
            for fn in fns:
                try:
                    newest = max(newest, os.path.getmtime(os.path.join(dp, fn)))
                except OSError:
                    pass
    return age_min(newest) if newest else 9999


def stall_alert(root):
    n = queue_todo_count(root)
    if n <= 0:
        return []
    silent = project_silent_min(root)
    if silent < PROJECT_SILENT_MIN:
        return []
    return [("queue:idle", "队列有 %d 项「待领」，项目已静默 %.0f 分钟" % (n, silent))]


def notify(sid, text):
    orca = os.environ.get("ORCA_CLI") or os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Programs", "orca", "resources", "bin", "orca.exe")
    if not (sid and os.path.isfile(orca)):
        return
    try:
        subprocess.run([orca, "agent", "send", sid, text, "--now"],
                       capture_output=True, timeout=30,
                         creationflags=NO_WIN, startupinfo=NO_WIN_SI)
    except Exception as e:
        log("通知失败：%r" % (e,))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=ROOT_DEFAULT)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--notify", default=None, help="orca session id，可选")
    args = ap.parse_args()

    alerts = bridge_alerts() + stall_alert(args.root)
    state_path = wd_path(args.root, STATE_FILE)
    st = {} if args.dry_run else load_state(state_path)

    fired = []
    for key, msg in alerts:
        last = float(st.get(key, 0))
        if age_min(last) < COOLDOWN_MIN:
            continue
        fired.append((key, msg))
        st[key] = time.time()

    if not fired:
        log("OK 无新增告警（可疑点 %d 个，均在冷却期）" % len(alerts))
        return 0

    for key, msg in fired:
        line = time.strftime("%m-%d %H:%M:%S") + "  [ALERT] " + msg
        log(msg)
        if not args.dry_run:
            with io.open(wd_path(args.root, ALERT_FILE), "a", encoding="utf-8") as fh:
                fh.write(line + "\n")

    if args.notify:
        notify(args.notify, "；".join(m for _k, m in fired)[:300])

    if not args.dry_run:
        save_state(state_path, st)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())