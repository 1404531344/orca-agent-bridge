r"""queue_dispatch.py —— 底层派活器（不需要任何大模型）

每 2 分钟由计划任务静默调用：
  1. 读待派队列里的「待领」行
  2. 看目标 bot 在 Orca 里是不是 idle（state != working）
  3. 是就发 handoff，并把行状态改成「已派：msg_xxx」
  4. 按单型在正文末尾加发言边界：任务栏开头标了【复核】【提案】就用对应的那套，没标按【执行】
     （执行=只报事实，复核=只验证据，提案=只摆选项；见 reports\纪律.md 第 21–24 条）

这样「谁闲着、有活就派」变成基础设施，不再占一个机器人。
用法：
  python queue_dispatch.py            # 正常跑
  python queue_dispatch.py --dry-run  # 只看要派什么，不发不改
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time

# 这个脚本由 pythonw 在后台运行；它再去调命令行程序（orca.exe 等）时，
# 不加这两个设置就会每隔几分钟弹出一个黑色窗口。
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
NO_WIN_SI = subprocess.STARTUPINFO()
NO_WIN_SI.dwFlags |= subprocess.STARTF_USESHOWWINDOW
NO_WIN_SI.wShowWindow = 0          # SW_HIDE

HERE = os.path.dirname(os.path.abspath(__file__))
QUEUE = os.environ.get("QUEUE_FILE", r"D:\WorkBuddy\2026-12-04-03-20-16\reports\待派队列.md")
ORCA = os.environ.get("ORCA_CLI") or os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Programs", "orca", "resources", "bin", "orca.exe")


def _find_env_dir() -> str:
    r"""找放 orca_send.py / orca_senders.py / agent_state.json 的目录：
    本目录 → ORCA_ENV_DIR 环境变量 → 仓库兄弟目录 ../orca-env → 本机标准 D:\Tools\orca-env。"""
    for cand in (
        HERE,
        os.environ.get("ORCA_ENV_DIR") or "",
        os.path.normpath(os.path.join(HERE, "..", "orca-env")),
        r"D:\Tools\orca-env",
    ):
        if cand and os.path.isfile(os.path.join(cand, "orca_send.py")):
            return os.path.normpath(cand)
    return HERE


ENV_DIR = _find_env_dir()
if ENV_DIR not in sys.path:
    sys.path.insert(0, ENV_DIR)
SEND = os.path.join(ENV_DIR, "orca_send.py")
# 日志统一落 orca-env\dispatch.log（看门狗只读这一处；跑仓库 tools 副本时不往仓库塞 dispatch.log）
LOG = os.environ.get("QUEUE_DISPATCH_LOG") or (
    os.path.join(r"D:\Tools\orca-env", "dispatch.log") if os.path.isdir(r"D:\Tools\orca-env")
    else os.path.join(HERE, "dispatch.log")
)


def _agent_state_path() -> str:
    for cand in (
        os.environ.get("AGENT_STATE_FILE") or "",
        os.path.join(HERE, "agent_state.json"),
        os.path.join(ENV_DIR, "agent_state.json"),
        r"D:\Tools\orca-env\agent_state.json",
    ):
        if cand and os.path.isfile(cand):
            return cand
    return os.environ.get("AGENT_STATE_FILE") or os.path.join(ENV_DIR, "agent_state.json")
# 12-11 晚：Orca 重启后同一份 doubao_acp.py 常驻两个进程，orca_send 按「最新进程」挑桥会挑错，
# 挑中的那支身份与目标 chat 同会话，Orca 回「You are already in that chat」，于是三支桥全判不通、
# 日志里只留一行空的失败。改成固定用大脑自己的会话 id 精确挑桥。
SENDER = os.environ.get("DISPATCH_SENDER", "orca_session_id:fbc5cf9a-4d14-472e-8e9c-e5a2380d675d")
TAIL = (
    "\n\n1 心跳：每 10 分钟往卡里写一行「在做什么 + 最近一条证据（行号/文件名/落盘时间）」。\n"
    "2 超时自停：同一单超过 20 分钟没有任何落盘进展，停下，写清「卡在哪一步、最后证据」，然后投 handoff。\n"
    "3 收工必投 handoff：只在窗口回话等于没报。\n"
)
# 单型：看任务栏开头的【执行】【复核】【提案】，没标按【执行】。
# 发言边界见 reports\纪律.md 第 21–24 条：执行方只报事实，复核方只验证据，提案方只摆选项，判断归大脑。
TAIL_BY_TYPE = {
    "执行": (
        "4 只报事实，不下结论：写「测试第 N 行少传了什么、生产路径第 M 行传了什么、跑出来是什么」，"
        "不写「这是测试过期 / 码是对的 / 定案」——判断归大脑。\n"
        "5 收工按三格报：输出物（文件路径或一行结果）/ 证据块（行号、md5、复现命令）/ 判据（逐条写过了或不过）。"
        "没真机验过的写 ⚠ 待验。\n"
    ),
    "复核": (
        "4 本单是复核单：只验「证据在不在」——逐条核对文件路径、行号、md5，复现命令能不能跑出同一结果；"
        "每条只写「证据在」或「证据不在 + 你看到了什么」。\n"
        "5 不评价方案好坏、不给改法、不写建议；那是大脑的事，要改法由大脑另开提案单。\n"
        "6 需要反证时用改前代码跑一次对照，贴上命令和输出。\n"
    ),
    "提案": (
        "4 本单是提案单：只摆事实和选项——每条写「事实（文件名加行号）/ 可选做法 / 每种做法的风险 / 怎么验」，"
        "最后一行列出大脑可以选的几个选项。\n"
        "5 不评价别人的代码对错，不写「定案 / 结论 / 建议进一步核实」；拍板归大脑。\n"
        "6 不上机、不改码，除非工单里写明可以。\n"
    ),
}
# 不许弹选择题问主人（2026-12-10 千问卡在「等待回复」）：Orca 把「等人点选」和「做完」都报成 done，看门狗分不出，叫醒也点不了。
NO_ASK = ("7 不许用选择题或提问卡片问主人：要拍板的事写进交付末尾的「待大脑拍板」几行，然后照常收工；"
          "停在选择题上等于停摆。\n")
for _k in TAIL_BY_TYPE:
    TAIL_BY_TYPE[_k] = TAIL_BY_TYPE[_k] + NO_ASK


def order_type(task: str) -> str:
    head = task.lstrip("*").lstrip()[:6]
    for name in TAIL_BY_TYPE:
        if "【" + name + "】" in head:
            return name
    return "执行"


def log(msg: str) -> None:
    line = "%s  %s\n" % (time.strftime("%m-%d %H:%M:%S"), msg)
    with open(LOG, "a", encoding="utf-8") as fh:
        fh.write(line)


def agent_states() -> dict:
    """title -> state（working / done / ...）"""
    try:
        out = subprocess.run([ORCA, "agent", "list", "--json"], capture_output=True,
                             text=True, encoding="utf-8", errors="replace", timeout=40,
                         creationflags=NO_WIN, startupinfo=NO_WIN_SI).stdout
        data = json.loads(out)
        agents = (data.get("result") or {}).get("agents") or []
        return {a.get("title"): a.get("state") for a in agents if a.get("title")}
    except Exception as exc:
        log("读 agent 列表失败：%r" % (exc,))
        return {}


def read_queue():
    with open(QUEUE, encoding="utf-8") as fh:
        return fh.readlines()


def parse_rows(lines):
    rows = []
    for idx, line in enumerate(lines):
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        # 12-12：队列后半段有几张表只有 4 列（| 单号 | 状态+任务 | 指派 | 备注 |），
        # 旧逻辑要求 ≥5 列，这些行被整段跳过 ⇒ 派活器一直报「本轮无可派项」，#106 挂了 7 分钟没人动。
        # 4 列时把状态列同时当任务列用（那格本来就是「待领：…」把状态和任务写在一起）。
        if len(cells) == 4:
            rows.append((idx, [cells[0], cells[1], cells[1], cells[2], cells[3]]))
            continue
        if len(cells) < 5 or cells[0] in ("#", "---") or set(cells[0]) <= {"-"}:
            continue
        rows.append((idx, cells))
    return rows


def _send(target, task, body, bridge):
    # bridge 是发信身份；目标 bot 若与这支身份同会话，Orca 会拒发，调用方换桥重试。
    # stderr 一起收：orca_send 的报错走 stderr，只收 stdout 会让失败信息变成空串（12-11 踩过）。
    _r = subprocess.run(
        [sys.executable, SEND, "--bridge", bridge, "--from-session", SENDER,
         "--to", "bot:" + target,
         "--type", "handoff", "--subject", task[:40], "--body", body, "--json"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        creationflags=NO_WIN, startupinfo=NO_WIN_SI)
    return (_r.stdout or "") + ("\n" + _r.stderr if _r.stderr else "")


def chat_send(target, text):
    """桥不在时的后备——直接 orca agent send 发到目标 chat。返回 (mid, out)；mid 形如 chat:<requestId>。
    解析顺序（合并线上 12-13 #248-A 修复并加暂停保护）：
      workspace 精确 → title 精确 → 模糊匹配（排除自己、排除已暂停）；
      永不发给大脑自己的会话（修复 #248-A 派「豆包-手」错发回 title=豆包 的大脑自己）。"""
    try:
        with open(_agent_state_path(), encoding="utf-8") as fh:
            rows = json.load(fh)
        if isinstance(rows, dict):
            rows = rows.get("agents") or rows.get("items") or []
        rows = [r for r in rows if isinstance(r, dict)]
    except Exception as exc:
        return "", "读 agent_state.json 失败：%r" % (exc,)
    self_sid = SENDER.split(":", 1)[1] if ":" in SENDER else SENDER
    sid = ""
    matched = None
    for r in rows:
        if (r.get("workspace") or "") == target:
            sid = r.get("orcaSessionId") or ""
            matched = r
            break
    if not sid:
        for r in rows:
            if (r.get("title") or "") == target:
                sid = r.get("orcaSessionId") or ""
                matched = r
                break
    if not sid:
        for r in rows:
            t = r.get("title") or ""
            w = r.get("workspace") or ""
            cand = (t and (t in target or target in t)) or (w and (w in target or target in w))
            rsid = r.get("orcaSessionId") or ""
            if cand and rsid != self_sid and not r.get("paused"):
                sid = rsid
                matched = r
                break
    if sid and sid == self_sid:
        return "", "「%s」解析到大脑自己的会话，拒发" % target
    if not sid:
        return "", "agent_state.json 里没有「%s」的会话 id" % target
    if matched is not None and matched.get("paused"):
        return "", "目标「%s」在 Orca 里已暂停，拒发" % target
    try:
        # 直发进对方对话的消息没有邮件头：先记一笔是谁发的，对方的桥据此显示「来自谁」
        try:
            from orca_senders import note_sent, name_of
            note_sent(sid, text, name_of(SENDER))
        except Exception:
            pass
        _r = subprocess.run(
            [ORCA, "agent", "send", "orca_session_id:" + sid, text, "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
            creationflags=NO_WIN, startupinfo=NO_WIN_SI)
    except Exception as exc:
        return "", "orca agent send 异常：%r" % (exc,)
    out = (_r.stdout or "") + ("\n" + _r.stderr if _r.stderr else "")
    m = re.search(r'"requestId"\s*:\s*"([^"]+)"', out)
    if m:
        return "chat:" + m.group(1), out
    return "", out


def _pid_alive(pid: int) -> bool:
    """Windows 上判断 pid 还活着没有。os.kill 在 Windows 不支持 0 号信号，用 OpenProcess。"""
    if pid <= 0:
        return False
    try:
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        ctypes.windll.kernel32.CloseHandle(h)
        return True
    except Exception:
        return True  # 判断不了就当活着，别误删别人的锁


def main() -> int:
    # 12-11 实测：手动跑一轮，正好撞上 2 分钟一次的计划任务，同一张单发出两条（#78 收到两个 msg）。
    # 加一把锁，同一时刻只允许一个实例进。
    # 12-11 12:0x 又踩一次：计划任务那种 pythonw 跑法被人为结束时不走 finally，锁留在盘上，
    # 按「5 分钟才算失效」会把后面 5 分钟的派活全挡掉（日志只留「本轮无可派项」，看不出是锁卡住）。
    # 现在锁里写 pid，先看 pid 还活不活：死了立刻清，活着才按 300 秒兜底。
    # 12-12 又踩一次（更根本）：本机 D 盘的 unlink/rename 在沙箱层是静默失效的——os.remove 返回成功
    # 但文件还在，于是 O_EXCL 永远建不出来、except OSError 直接 return 0，派活器从此一条日志都不写，
    # 队列表现成「机器人全体停摆」。改成不再依赖「删掉重建」：holder 死了就直接覆盖写 pid。
    lock = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".dispatch.lock")
    try:
        holder = 0
        try:
            holder = int((open(lock, "rb").read() or b"0").strip() or 0)
        except (ValueError, OSError):
            holder = 0
        if os.path.exists(lock) and _pid_alive(holder) and time.time() - os.path.getmtime(lock) <= 300:
            return 0
        with open(lock, "wb") as fh:
            fh.write(str(os.getpid()).encode())
    except OSError:
        return 0
    try:
        return _run(dry="--dry-run" in sys.argv)
    finally:
        # 删不掉也无妨：下一轮靠「pid 已死」判过期后覆盖写
        try:
            os.remove(lock)
        except OSError:
            pass


def _run(dry: bool) -> int:
    lines = read_queue()
    states = agent_states()
    changed = 0
    for idx, cells in parse_rows(lines):
        num, status, task, owner, note = cells[:5]
        # 12-10：状态写成「待领（排在 #x 之后…）」也算待领，只认「待领」两个字开头
        if not status.startswith("待领"):
            continue
        # 队列表里写「监工」「豆包2」这种简称也要能对上 Orca 里的全名
        target = owner if owner in states else None
        if target is None:
            cands = [t for t in states if owner and (owner in t or t in owner)]
            if len(cands) == 1:
                target = cands[0]
        if target is None:
            log("第 %s 条派给「%s」，但 Orca 里没有能对上的 bot，跳过" % (num, owner))
            continue
        if states.get(target) == "working":
            # 12-12 23:2x：working 只表示该会话还有一轮在跑，不等于收不了消息。
            # 原来 here 直接 continue，导致「正忙」能连挂十几轮、队列静默停摆（#188/#189 连挂）。
            # 改为照派：消息进对方 inbox，它这一轮结束后自己取；日志留痕便于追。
            log("第 %s 条：%s 处于 working，照派（消息入队，等它这轮结束取）" % (num, target))
        kind = order_type(task)
        # 三格模板：任务和验收两栏里连「判据/验收」字样都没有，这张单就没法判定，记一笔提醒大脑补
        if "判据" not in task + note and "验收" not in task + note:
            log("提醒：第 %s 条没写判据（任务和验收两栏都没有「判据/验收」字样），仍然派出" % num)
        body = "%s\n\n备注：%s\n%s%s" % (task, note or "无", TAIL, TAIL_BY_TYPE[kind])
        if dry:
            log("[dry] 会派第 %s 条（%s）给 %s：%s" % (num, kind, target, task[:40]))
            continue
        try:
            # 12-11：千问暂停后 qwen 桥不再常驻，原来固定先用 qwen 会派不出去（失败信息还是空的）。
            # 改成按顺序试三支身份，谁通谁来；同会话被拒（already in that chat）就换下一支。
            mid, out = "", ""
            for bridge in ("doubao", "doubao2", "qwen"):
                out = _send(target, task, body, bridge)
                m = re.search(r'"messageId"\s*:\s*"([^"]+)"', out or "")
                if m:
                    mid = m.group(1)
                    break
            if not mid:
                # 12-12：桥全挂（Orca 重启后 doubao/doubao2/qwen 三支桥进程都是 0）时改走 chat send，
                # 否则新单一律发不出去，队列表现成「机器人全体停摆」。
                mid, out2 = chat_send(target, body)
                if mid:
                    log("第 %s 条桥不通，改走 chat send 成功（%s）" % (num, mid))
                else:
                    log("派第 %s 条失败（三支桥都不通，chat send 也不成）：%s | %s"
                        % (num, (out or "")[:120], (out2 or "")[:120]))
                    continue
            # 把状态格整格换成「已派」，原来带括注（如「待领（排在 #46 之后）」）也能换掉
            # 12-12：4 列表里状态格同时装着任务原文，整格覆盖会把任务冲掉 ⇒ 改成前置标记、保留原文
            _raw = [c for c in lines[idx].strip().strip("|").split("|")]
            _new_cell = ("已派：%s；%s" % (mid, status)) if len(_raw) == 4 else ("已派：%s" % mid)
            lines[idx] = re.sub(r"^(\s*\|\s*%s\s*\|)[^|]*\|" % re.escape(num),
                                lambda m: m.group(1) + " %s |" % _new_cell, lines[idx], count=1)
            changed += 1
            log("已派第 %s 条（%s）→ %s（%s）" % (num, kind, target, mid))
        except Exception as exc:
            log("派第 %s 条异常：%r" % (num, exc))
    if changed and not dry:
        # 12-11 10:46 踩过：整份覆盖会把「我派完后、另一只手刚写进队列的新行」冲掉（#85/#86 就这么丢的，
        # #83 还被当成待领发了第二遍）。改成写之前重读一次，只把「已派」贴到对应单号那一行，
        # 别动别人新加的行。
        now = read_queue()
        for idx0, cells in parse_rows(lines):
            num0 = cells[0]
            st = cells[1]
            if not st.startswith("已派："):
                continue
            for j, line in enumerate(now):
                if re.match(r"^\s*\|\s*%s\s*\|" % re.escape(num0), line):
                    now[j] = re.sub(r"^(\s*\|\s*%s\s*\|)[^|]*\|" % re.escape(num0),
                                    lambda m, v=st: m.group(1) + " %s |" % v, now[j], count=1)
                    break
        with open(QUEUE, "w", encoding="utf-8", newline="") as fh:
            fh.writelines(now)
    if not changed:
        log("本轮无可派项")
    return 0


if __name__ == "__main__":
    sys.exit(main())