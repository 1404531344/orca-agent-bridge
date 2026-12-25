"""把 orca agent list 的输出解析成干净 JSON，供 watchdog.ps1 直接读。

为什么要这个垫片（2026-12-10 20:0x）：
  orca CLI 的 stdout 前面会偶发混进 crashpad 噪声行
  （`[1210/192529.988:ERROR:...registration_protocol_win.cc:136] TransactNamedPipe ... (0xEA)`），
  Windows PowerShell 5.1 的 ConvertFrom-Json 不认这些前缀，也认不准字符串里的 `//`，
  结果「按 bot 判」整段被 catch 吞掉，看门狗变成只会说「还在动」。
  python 的 json 更严且能先剥前缀，所以解析放这里，PS 只读结果文件。
"""
import json
import os
import re
import subprocess
import sys

OUT = r"D:\Tools\orca-env\agent_state.json"
RAW = r"D:\Tools\orca-env\agent_list.raw.txt"
RECEIPTS = r"D:\Tools\orca-env\inbox_receipts.json"


def find_orca():
    c = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "orca", "resources", "bin", "orca.exe")
    return c if os.path.isfile(c) else "orca"


def _call(exe, args):
    """调一次 orca 命令行，剥掉首尾的 crashpad 噪声行，返回 JSON 对象；失败返回 None。"""
    try:
        p = subprocess.run([exe] + args, capture_output=True, timeout=45)
        raw = (p.stdout or b"").decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        print("orca call failed: %s" % exc)
        return None
    i = raw.find("{")
    j = raw.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        return json.loads(raw[i:j + 1])
    except Exception as exc:  # noqa: BLE001
        print("json parse failed: %s" % exc)
        return None


def paused_bots(exe):
    """Orca 里的机器人名单，返回 (所有机器人, 其中已暂停的)。

    看门狗用它跳过已暂停的机器人：不叫醒，也不因为它的应用没开而告警。
    """
    doc = _call(exe, ["bot", "list", "--json"]) or {}
    bots = [b for b in ((doc.get("result") or {}).get("bots") or []) if isinstance(b, dict)]
    return bots, [b for b in bots if b.get("paused")]


def receipt_nums(exe):
    """收件箱里的 handoff 回执编号（【回执】#1234 …）。

    看门狗靠 sent-by-bot.jsonl 判断“已派单已落地”，但执行位直接
    `orca orchestration reply/handoff` 发回执时不会写那个文件（12-25 #1241
    就因此被误报“派单没落地”）。收件箱本身才是最权威的回执来源。
    """
    doc = _call(exe, ["orchestration", "inbox", "--limit", "50", "--json"]) or {}
    msgs = ((doc.get("result") or {}).get("messages") or [])
    nums = []
    for m in msgs:
        if not isinstance(m, dict):
            continue
        sub = str(m.get("subject") or "")
        if m.get("type") != "handoff" or "回执" not in sub:
            continue
        k = re.search(r"#(\d+)", sub)
        if k and k.group(1) not in nums:
            nums.append(k.group(1))
    return nums


def write_receipts(exe):
    try:
        with open(RECEIPTS, "w", encoding="utf-8") as fh:
            json.dump({"nums": receipt_nums(exe)}, fh, ensure_ascii=True, indent=1)
    except Exception as exc:  # noqa: BLE001
        print("receipts write failed: %s" % exc)


def main():
    exe = find_orca()
    try:
        p = subprocess.run([exe, "agent", "list", "--json"],
                           capture_output=True, timeout=45)
        raw = (p.stdout or b"").decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        print("orca call failed: %s" % exc)
        return 2

    try:
        with open(RAW, "w", encoding="utf-8") as fh:
            fh.write(raw)
    except Exception:
        pass

    i = raw.find("{")
    j = raw.rfind("}")
    if i < 0 or j <= i:
        print("no json block in output, len=%d" % len(raw))
        return 3

    try:
        doc = json.loads(raw[i:j + 1])
    except Exception as exc:  # noqa: BLE001
        print("json parse failed: %s" % exc)
        return 4

    # 会话和机器人靠名字对应：机器人会话的标题就是机器人名（「千问」「豆包test」…）。
    # 暂停是按机器人记的，同一个智能体下可以一个暂停、一个没停（豆包 / 豆包test）。
    # 标题对不上的会话（比如 Home）按智能体算：这个智能体的机器人全都暂停了才算暂停。
    bots, paused = paused_bots(exe)
    paused_names = set(str(b.get("name")) for b in paused)
    agents_all = {}
    for b in bots:
        k = str(b.get("agent") or "")
        agents_all.setdefault(k, [0, 0])
        agents_all[k][0 if b.get("paused") else 1] += 1      # [已暂停数, 没暂停数]
    agent_paused = set(k for k, (p, n) in agents_all.items() if p > 0 and n == 0)
    agents = ((doc or {}).get("result") or {}).get("agents") or []
    keep = []
    for a in agents:
        ag = str(a.get("agent") or "")
        keep.append({
            "orcaSessionId": a.get("orcaSessionId"),
            "agent": ag,
            "state": a.get("state"),
            "title": a.get("title"),
            "workspace": a.get("workspace"),
            "updatedAt": a.get("updatedAt"),
            "paused": bool(a.get("title") in paused_names or ag in agent_paused),
        })

    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(keep, fh, ensure_ascii=False, indent=1)
    write_receipts(exe)
    print("ok agents=%d paused_bots=%d" % (len(keep), len(paused)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
