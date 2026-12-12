#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""血线看门狗：只看 server.log，不改 server.py。

规则（硬）：
  1. 只在「未死」时补血：一旦看到 hero die / hp<=0，整段锁死，不再发 /heal，
     直到回城（3/40 back to town）或重启服务端后重新出现正常 hp 行。
  2. 洞内 hp 掉到阈值以下就 POST /heal，把服务端血量拉满，避免被钟打穿。
  3. 补血有冷却（默认 3 秒），并且补完 5 秒内不再动，防止刷屏。

用法：
  python heal_guard.py                  # 默认阈值 60，看 cave2\\server.log
  python heal_guard.py --hp 80 --port 8770
  python heal_guard.py --once           # 只跑一轮就退出（供脚本调用）
日志：D:\\Tools\\orca-env\\heal_guard.log
"""
import argparse
import os
import re
import sys
import time
import urllib.request

LOG = os.environ.get("CAVE2_SERVER_LOG", r"D:\WorkBuddy\2026-12-04-03-20-16\cave2\server.log")
OUT = os.environ.get("HEAL_GUARD_LOG", os.path.join(os.path.dirname(os.path.abspath(__file__)), "heal_guard.log"))

RE_ATK = re.compile(r"\[ATK\] monster (\S+) attacks hero hp=(-?\d+)")
RE_HIT = re.compile(r"\[ATK\] hero attacks monster .* hp -> (-?\d+)")
RE_DIE = re.compile(r"!! hero die|ROLE_DEAD \(3/36\).*spriteID.*1001")
RE_BACK = re.compile(r"3/40 DEAD_SELECTION.*back to town|-> back to town")
RE_HEAL = re.compile(r"/heal hp=(\d+)")
RE_CAVE = re.compile(r"cave_scene level=|entrance=True")


def say(msg):
    line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
    try:
        with open(OUT, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    print(line, flush=True)


def post_heal(port):
    url = "http://127.0.0.1:%d/heal" % port
    req = urllib.request.Request(url, data=b"", method="POST")
    with urllib.request.urlopen(req, timeout=3) as r:
        return r.read().decode("utf-8", "replace").strip()


class Guard(object):
    def __init__(self, threshold, port, cooldown):
        self.threshold = threshold
        self.port = port
        self.cooldown = cooldown
        self.hp = None
        self.dead = False
        self.last_heal = 0.0
        self.heals = 0

    def feed(self, line):
        m = RE_ATK.search(line)
        if m:
            self.hp = int(m.group(2))
            if self.hp <= 0:
                self.dead = True
            return
        if RE_DIE.search(line):
            self.dead = True
            self.hp = 0
            say("锁死：检测到主角死亡，等待回城（不再发 /heal）")
            return
        if RE_BACK.search(line):
            self.dead = False
            self.hp = None
            say("回城：解除锁死")
            return
        m = RE_HEAL.search(line)
        if m:
            self.hp = int(m.group(1))
            return
        if RE_CAVE.search(line):
            self.dead = False
            return

    def maybe_heal(self):
        if self.dead:
            return
        if self.hp is None or self.hp <= 0:
            return
        if self.hp > self.threshold:
            return
        if time.time() - self.last_heal < self.cooldown:
            return
        try:
            resp = post_heal(self.port)
        except Exception as exc:                      # noqa: BLE001
            say("补血失败 hp=%s：%s" % (self.hp, exc))
            self.last_heal = time.time()
            return
        self.heals += 1
        self.last_heal = time.time()
        say("补血 hp=%s（第 %d 次，回包 %s）" % (self.hp, self.heals, resp))
        self.hp = None


def follow(path, guard, once=False):
    while True:
        if not os.path.exists(path):
            say("等日志：%s" % path)
            time.sleep(2)
            continue
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            f.seek(0, os.SEEK_END)
            # 回读尾部 200 行，先建立当前状态
            f.seek(max(0, f.tell() - 200 * 200))
            for line in f:
                guard.feed(line)
            f.seek(0, os.SEEK_END)
            idle = 0
            seen = os.fstat(f.fileno())
            while True:
                line = f.readline()
                if line:
                    idle = 0
                    guard.feed(line)
                    guard.maybe_heal()
                    if once and guard.heals:
                        return
                    continue
                # 服务端重启会截断/重建 server.log：游标停在旧偏移会永远读不到新行，
                # 这里发现变小或换文件就重新打开，避免看门狗"活着但瞎了"
                try:
                    st = os.stat(path)
                    if st.st_size < f.tell() or st.st_ino != seen.st_ino:
                        say("日志被重建/截断，重新跟随")
                        break
                except OSError:
                    break
                idle += 1
                if idle % 4 == 0:
                    guard.maybe_heal()
                if once and idle > 20:
                    return
                time.sleep(0.25)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hp", type=int, default=60, help="低于该血量就补（默认 60）")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--cooldown", type=float, default=3.0)
    ap.add_argument("--log", default=LOG)
    ap.add_argument("--once", action="store_true")
    a = ap.parse_args()
    g = Guard(a.hp, a.port, a.cooldown)
    say("启动：阈值 %d，端口 %d，日志 %s" % (a.hp, a.port, a.log))
    try:
        follow(a.log, g, once=a.once)
    except KeyboardInterrupt:
        say("手动停止，共补血 %d 次" % g.heals)


if __name__ == "__main__":
    main()
