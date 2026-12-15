# -*- coding: utf-8 -*-
"""test_timeout_retry.py — 等豆包回答超时的判定（12-15：超时后自动重试同一句）。

用法：python doubao/tests/test_timeout_retry.py      退出码 0 = 全过。不连豆包、不连 Orca。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import doubao_acp as m  # noqa: E402

FAILS = []


def ok(name, cond):
    print(("  PASS  " if cond else "  FAIL  ") + name)
    if not cond:
        FAILS.append(name)


def main():
    ok("退出码 3（等待超时/忙等放弃）算超时",
       m._is_wait_timeout("豆包没返回答案（dbask 退出码 3）：[18:11:55] 等待回答中：已等 1752s，当前 0 字"))
    ok("no-first-token 算超时", m._is_wait_timeout("no-first-token"))
    ok("queued-unsent 算超时", m._is_wait_timeout("queued-unsent"))
    ok("timeout 字样算超时", m._is_wait_timeout("CDP timeout: Runtime.evaluate"))
    ok("被取消不算超时", m._is_wait_timeout("cancelled") is False)
    ok("聊天切走不算超时", m._is_wait_timeout("chat-switch-failed") is False)
    ok("空错误不算超时", m._is_wait_timeout("") is False)
    print("ALL PASS" if not FAILS else "FAILED %d" % len(FAILS))
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
