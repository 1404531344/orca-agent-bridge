# -*- coding: utf-8 -*-
"""run_tests.py — 一键跑全部离线测试（不连 Orca、不点豆包/千问/WorkBuddy 窗口）。

用法：
  python tools\\run_tests.py
  python tools\\run_tests.py -k merge     # 只跑名字里带 merge 的

CI 里也跑这一个脚本（见 .github/workflows/tests.yml）。
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable

# (显示名, [参数...])，全部从仓库根目录运行
TESTS = [
    ("bridge-store", [r"tests\test_store.py"]),
    ("clone-bundle", [r"tests\test_clone_bundle.py"]),
    ("shared-module-check", [r"tools\check_shared_module.py"]),   # 12-23：共用模块不许有缺定义的名字 / 依赖所在文件的常量
    ("prompt-parse", [r"tests\test_prompt_parse.py"]),
    ("doubao-urgent", [r"doubao\tests\test_urgent.py"]),
    ("doubao-merge-details", [r"doubao\tests\test_merge_details.py"]),
    ("doubao-orca-queue", [r"doubao\tests\test_orca_queue.py"]),
    ("doubao-path-fix", [r"doubao\tests\test_path_fix.py"]),
    ("doubao-session-delete", [r"doubao\tests\test_session_delete.py"]),
    ("doubao-echo-sender", [r"doubao\tests\test_echo_sender.py"]),
    ("doubao-typed-by-host", [r"doubao\tests\test_typed_by_host.py"]),
    ("doubao-timeout-retry", [r"doubao\tests\test_timeout_retry.py"]),
    ("doubao-ask-tail", [r"doubao\tests\test_ask_tail.py"]),
    ("doubao-state-hygiene", [r"doubao\tests\test_state_hygiene.py"]),
    ("doubao-state-store-mode", [r"doubao\tests\test_state_store_mode.py"]),   # 12-23 重新设计第 1 步：统一存储开关
    ("doubao-session-core", [r"doubao\tests\test_session_core.py"]),   # 12-23 会话独占 + OsMutex + 纯 JS 权限切换
    ("doubao-local-native-mode", [r"doubao\tests\test_local_native_mode.py"]),   # 12-25 本地电脑多会话真并发 + 原生窗口 + 防空发
    ("bot-send", [r"tools\test_bot_send.py"]),
    ("who-sent", [r"tools\test_who_sent.py"]),
    ("merge-owner", [r"tools\test_merge_owner.py"]),
    ("merge-details-qw-wb", [r"tools\test_merge_details_qw_wb.py"]),
    ("notice-send", [r"tools\test_notice_send.py"]),
    ("orca-send-review", [r"tools\test_orca_send_review.py"]),
    ("prompt-path", [r"tools\test_prompt_path.py", "--bridge", r"qwenwork\qw_acp.py", "--bridge", r"workbuddy\wb_acp.py"]),
    ("review-qw-wb", [r"tools\test_review_qw_wb.py"]),
    ("sender-qw-wb", [r"tools\test_sender_qw_wb.py"]),
    ("qwen-not-started", [r"qwenwork\test_not_started.py"]),
    ("audit-fixes", [r"doubao\tests\test_audit_fixes.py"]),   # 12-25 梳理修复：弹窗安全/queue_dispatch/agent_state/.stop 闭环
]


def main():
    ap = argparse.ArgumentParser(description="一键跑全部离线测试")
    ap.add_argument("-k", default="", help="只跑名字里包含这个词的测试")
    a = ap.parse_args()
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    # 离线测试隔离：禁止测试去 D:\Tools\orca-env 拉真实 Orca 对照表写文件，默认对照表也指到干净的临时空路径
    failed = []
    passed = 0
    t_all = time.time()
    # 统一用 TemporaryDirectory + with：任何异常/键盘中断都保证清理临时目录（自建自清）；
    # 并把 session DB、停止标记目录、离线模式开关一次性注入所有子测试，杜绝往仓库源码目录写
    # .stop / session-registry.db，也杜绝单元测试拉起真 dbask --stop 连 9222 端口。
    with tempfile.TemporaryDirectory(prefix="bridge_run_tests_") as _test_tmp:
        env["BRIDGE_DISABLE_SENDER_REFRESH"] = "1"
        env["DOUBAO_SENDER_MAP"] = os.path.join(_test_tmp, "senders.json")
        env["DOUBAO_OFFLINE_TEST"] = "1"
        env["DOUBAO_STOP_DIR"] = os.path.join(_test_tmp, "stops")
        env["DOUBAO_SESSION_DB"] = os.path.join(_test_tmp, "session-registry.db")
        env["DOUBAO_BRIDGE_LOG"] = os.path.join(_test_tmp, "bridge.log")  # 防测试假报错混进线上 bridge.log
        for name, argv in TESTS:
            if a.k and a.k.lower() not in name.lower():
                continue
            cmd = [PY, "-X", "utf8"] + argv
            t0 = time.time()
            r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=300)
            dt = time.time() - t0
            ok = r.returncode == 0
            tail = ""
            for ln in (r.stdout or "").splitlines()[::-1]:
                if ln.strip():
                    tail = ln.strip()
                    break
            print("%s %-24s %5.1fs  %s" % ("PASS" if ok else "FAIL", name, dt, tail[:90]), flush=True)
            if ok:
                passed += 1
            else:
                failed.append((name, r))
    print("-" * 70)
    print("共 %d 项：PASS %d / FAIL %d，用时 %.1fs" % (passed + len(failed), passed, len(failed), time.time() - t_all))
    for name, r in failed:
        print("\n===== %s 失败摘要 =====" % name)
        out = (r.stdout or "").splitlines() + (r.stderr or "").splitlines()
        # 先把失败断言打出来（以前 stdout+stderr 拼一起取末尾，FAIL 行常被 stderr 日志顶掉看不到）
        bad_lines = [l for l in out if ("FAIL" in l or "Traceback" in l or "Error" in l or "AssertionError" in l)]
        for l in bad_lines[-25:]:
            print(l)
        tail = (r.stdout or "").splitlines()[-8:]
        if tail:
            print("--- stdout 末尾 ---")
            print("\n".join(tail))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
