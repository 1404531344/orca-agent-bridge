# -*- coding: utf-8 -*-
"""test_bot_send.py — bot_send.py 的离线测试（不连 Orca、不发消息）。

用法：python tools/test_bot_send.py      退出码 0 = 全过。
"""
import io
import json
import os
import sys
import tempfile
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import bot_send  # noqa: E402

FAILS = []


def ok(name, cond):
    print(("  PASS  " if cond else "  FAIL  ") + name)
    if not cond:
        FAILS.append(name)


def main():
    tmp = tempfile.mkdtemp(prefix="bot_send_test_")
    mapf = os.path.join(tmp, "senders.json")
    logf = os.path.join(tmp, "sent-by-bot.jsonl")
    with open(mapf, "w", encoding="utf-8") as fh:
        json.dump({"11111111-1111-1111-1111-111111111111": "豆包test",
                   "22222222-2222-2222-2222-222222222222": "豆包"}, fh, ensure_ascii=False)
    bot_send.orca_senders.OUT = mapf
    bot_send.orca_senders.SENT_LOG = logf

    # 1. 正常消息：第一行补（来自：）
    t = bot_send.add_label("你好", "豆包")
    ok("正常消息：第一行补（来自：豆包）", t == "（来自：豆包）\n你好")
    # 2. 已带来自：不重复
    src = "（来自：豆包）\n你好"
    ok("已有（来自：）不重复加", bot_send.add_label(src, "豆包") == src)
    # 3. 行首【加急】/【打断】：标记在最前，来自紧跟其后，并自动 --now
    u = bot_send.add_label("【打断】先停手", "豆包")
    ok("【打断】在（来自：）前面", u == "【打断】（来自：豆包）先停手")
    ok("带【打断】自动 now", bot_send.is_urgent(u) is True)
    u2 = bot_send.add_label("【加急】看这里", "豆包test")
    ok("【加急】在（来自：）前面", u2 == "【加急】（来自：豆包test）看这里")
    ok("普通消息不自动 now", bot_send.is_urgent("（来自：豆包）\n看这里") is False)
    # 4. 已经写成【打断】（来自：豆包）的不重复加
    src2 = "【打断】（来自：豆包）先停手"
    ok("【打断】（来自：）不重复加", bot_send.add_label(src2, "豆包") == src2)
    # 5. --from 优先
    ok("--from 优先", bot_send.resolve_sender("豆包test") == "豆包test")
    # 6. 环境变量 ORCA_AGENT_SESSION_ID 查对照表
    old = os.environ.get("ORCA_AGENT_SESSION_ID")
    os.environ["ORCA_AGENT_SESSION_ID"] = "11111111-1111-1111-1111-111111111111"
    ok("环境变量会话 ID 查对照表得名字", bot_send.resolve_sender("") == "豆包test")
    if old is None:
        os.environ.pop("ORCA_AGENT_SESSION_ID", None)
    else:
        os.environ["ORCA_AGENT_SESSION_ID"] = old
    # 7. 目标：bot:<名字> / session id / 裸 UUID
    ok("目标 bot:豆包test 解析成会话", bot_send.resolve_target("bot:豆包test") ==
       "orca_session_id:11111111-1111-1111-1111-111111111111")
    ok("目标 orca_session_id: 原样", bot_send.resolve_target("orca_session_id:abc") == "orca_session_id:abc")
    ok("目标裸 UUID 补前缀", bot_send.resolve_target("22222222-2222-2222-2222-222222222222") ==
       "orca_session_id:22222222-2222-2222-2222-222222222222")
    # 8. note_sent 记录（dry 不记；这里直接测 note_sent 函数）
    bot_send.orca_senders.note_sent("orca_session_id:11111111-1111-1111-1111-111111111111",
                                    "（来自：豆包）\n你好", "豆包")
    rec = json.loads(open(logf, encoding="utf-8").read().strip().splitlines()[-1])
    ok("note_sent 写了 from/to/text", rec.get("from") == "豆包" and "你好" in rec.get("text", "")
       and rec.get("to", "").startswith("11111111"))
    # 9. --dry 不发送，输出带来自行
    buf = io.StringIO()
    old_stdout = sys.stdout
    sys.stdout = buf
    try:
        rc = bot_send.main(["bot:豆包test", "--from", "千问", "--text", "干活了", "--dry"])
    finally:
        sys.stdout = old_stdout
    out = buf.getvalue()
    ok("--dry 返回 0 且署名正确", rc == 0 and "（来自：千问）\n干活了" in out and "target: orca_session_id:11111111" in out)
    # 10. 12-17 --subject 邮件模式（离线只测参数解析与归一，不发信）
    ok("邮件模式：--from 名字 → 发件会话编号", bot_send._sender_session("豆包test") == "11111111-1111-1111-1111-111111111111")
    ok("邮件模式：认不出的名字返回空", bot_send._sender_session("查无此人") == "")

    class _A:
        pass
    a1 = _A(); a1.target = "bot:豆包test"
    ok("邮件模式：--to bot:<名字> 原样", bot_send._mail_to(a1, "orca_session_id:11111111-1111-1111-1111-111111111111") == "bot:豆包test")
    a2 = _A(); a2.target = "22222222-2222-2222-2222-222222222222"
    ok("邮件模式：--to 裸 UUID 查回 bot:<名字>", bot_send._mail_to(a2, "orca_session_id:22222222-2222-2222-2222-222222222222") == "bot:豆包")
    buf = io.StringIO()
    sys.stdout = buf
    try:
        rc = bot_send.main(["bot:豆包test", "--from", "豆包", "--subject", "【执行】测试", "--text", "x", "--dry"])
    finally:
        sys.stdout = old_stdout
    out = buf.getvalue()
    ok("--dry 邮件模式打 mode/to/from-session",
       rc == 0 and "mode: mail / handoff / 【执行】测试" in out and "to: bot:豆包test" in out
       and "from-session: 22222222-2222-2222-2222-222222222222" in out)

    # 11. 12-22：邮件模式被 consumer_fenced 拒绝时自动回退直发；别的错不回退
    def _run_case(mail_err, mail_rc=1):
        calls = []

        def fake_run(argv, **kw):
            calls.append(argv)
            if any("orca_send.py" in str(x) for x in argv):
                return SimpleNamespace(returncode=mail_rc, stdout=b"",
                                       stderr=mail_err.encode("utf-8"))
            return SimpleNamespace(returncode=0, stdout=b'{"ok":true}', stderr=b"")

        orig_run = bot_send.subprocess.run
        bot_send.subprocess.run = fake_run
        so, se = io.StringIO(), io.StringIO()
        old_out, old_err = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = so, se
        try:
            rc = bot_send.main(["bot:豆包test", "--from", "豆包", "--subject", "【执行】测试",
                                "--text", "x", "--json"])
        finally:
            sys.stdout, sys.stderr = old_out, old_err
            bot_send.subprocess.run = orig_run
        return rc, calls, so.getvalue(), se.getvalue()

    rc, calls, out, err = _run_case('{"error":"consumer_fenced"}')
    sends = [c for c in calls if any("orca_send.py" in str(x) for x in c)
             or c[1:3] == ["agent", "send"]]
    direct = sends[1] if len(sends) == 2 else []
    ok("邮件模式 consumer_fenced 自动回退直发",
       rc == 0 and len(sends) == 2 and direct[:3] == [bot_send.ORCA, "agent", "send"]
       and direct[3] == "orca_session_id:11111111-1111-1111-1111-111111111111"
       and "（来自：豆包）\nx" in direct[4] and "--json" in direct)
    ok("回退时提示原因", "consumer_fenced" in err and "回退直发" in err)
    rc2, calls2, out2, err2 = _run_case('{"error":"some_other_failure"}', mail_rc=2)
    sends2 = [c for c in calls2 if any("orca_send.py" in str(x) for x in c)
              or c[1:3] == ["agent", "send"]]
    ok("非 fence 错误不触发回退", rc2 == 2 and len(sends2) == 1 and "some_other_failure" in err2)
    print("ALL PASS" if not FAILS else "FAILED %d" % len(FAILS))
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
