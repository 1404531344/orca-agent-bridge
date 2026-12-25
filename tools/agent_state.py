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
import tempfile
import time

OUT = os.environ.get("AGENT_STATE_OUT") or r"D:\Tools\orca-env\agent_state.json"
RAW = os.environ.get("AGENT_STATE_RAW") or r"D:\Tools\orca-env\agent_list.raw.txt"
RECEIPTS = os.environ.get("INBOX_RECEIPTS_FILE") or r"D:\Tools\orca-env\inbox_receipts.json"
RECEIPTS_STATE = os.environ.get("INBOX_RECEIPTS_STATE") or os.path.join(
    os.path.dirname(os.path.abspath(RECEIPTS)), "inbox_receipts_state.json")


def _atomic_write_text(path, text):
    """先写同目录临时文件再 os.replace 原子替换，避免看门狗并发读到半截 JSON 后当空表误报。"""
    d = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".as_tmp_", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        last_err = None
        for _ in range(5):
            try:
                os.replace(tmp, path)
                tmp = None
                return
            except OSError as exc:  # Windows 并发读取瞬时占用时重试几次
                last_err = exc
                time.sleep(0.1)
        raise last_err
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _atomic_write_json(path, obj, ensure_ascii=True, indent=1):
    _atomic_write_text(path, json.dumps(obj, ensure_ascii=ensure_ascii, indent=indent))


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


def receipt_payload(exe):
    """收件箱里的 handoff 回执编号（【回执】#1234 …）。

    返回 {"nums": [...], "items": [{"num", "id", "from", "first_seen"}]}：
      - nums 保留给旧读者；
      - items.first_seen 是「本机第一次看见这条回执 id 的 Unix 秒」，持久化在 inbox_receipts_state.json
        里，同一条回执多次扫描不会刷新时间。看门狗据此只把「队列更新之后才首次出现的回执」算作落地，
        避免退回重交同一 #N 时被旧回执永久背书而不再告警。"""
    doc = _call(exe, ["orchestration", "inbox", "--limit", "50", "--json"]) or {}
    msgs = ((doc.get("result") or {}).get("messages") or [])
    prev = {}
    try:
        with open(RECEIPTS_STATE, encoding="utf-8") as fh:
            prev = (json.load(fh) or {}).get("seen") or {}
        if not isinstance(prev, dict):
            prev = {}
    except Exception:
        prev = {}
    now_ts = int(time.time())
    nums, items, new_seen = [], [], {}
    for m in msgs:
        if not isinstance(m, dict):
            continue
        sub = str(m.get("subject") or "")
        if m.get("type") != "handoff" or "回执" not in sub:
            continue
        k = re.search(r"#(\d+)", sub)
        if not k:
            continue
        num = k.group(1)
        mid = str(m.get("id") or ("%s:%s" % (num, sub[:60])))
        first_seen = int(prev.get(mid) or now_ts)
        new_seen[mid] = first_seen
        items.append({"num": num, "id": mid, "from": str(m.get("from") or ""), "first_seen": first_seen})
        if num not in nums:
            nums.append(num)
    _atomic_write_json(RECEIPTS_STATE, {"seen": new_seen}, ensure_ascii=True, indent=0)
    return {"nums": nums, "items": items}


def receipt_nums(exe):
    """兼容旧调用：只返回编号列表。"""
    return receipt_payload(exe)["nums"]


def write_receipts(exe):
    try:
        _atomic_write_json(RECEIPTS, receipt_payload(exe), ensure_ascii=True, indent=1)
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
        _atomic_write_text(RAW, raw)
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

    _atomic_write_json(OUT, keep, ensure_ascii=False, indent=1)
    write_receipts(exe)
    print("ok agents=%d paused_bots=%d" % (len(keep), len(paused)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
