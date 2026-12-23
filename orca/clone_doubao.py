# -*- coding: utf-8 -*-
"""豆包分身创建器 —— 选个目录、点确定，就多出一个独立账号的豆包窗口。

做了什么：
  1. 建独立数据目录（登录信息跟主账号完全隔离）
  2. 自动挑一个没被占用的调试端口（默认从 9228 起）
  3. 顺手复制一套桥（给 Orca 用），并把端口/路径改好
  4. 在桌面建一个带豆包图标的快捷方式，名字就是分身名
用法：
  双击 exe → 选目录 → 点「创建分身」
  或命令行： 豆包分身创建器.exe --auto D:\我的分身
"""
from __future__ import annotations

import os
import shutil
import json
import glob
import socket
import sys
import time

BRIDGE_FILES = ("dbask.py", "dom.json", "keywords.json",
                "labels.json", "replace.json", "mode.txt",
                "bridge_common.py", "session_core.py", "dbmodel.py")


def _deploy_root() -> str:
    """部署目录：环境变量优先；否则按「本文件在部署目录的 orca 子目录里」往上取一层。
    仓库里看时就是仓库根目录。不写死盘符，换电脑、换盘都不用改。"""
    return os.environ.get("ORCA_BRIDGE_DEPLOY_ROOT") or \
        os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _db2_dir() -> str:
    """分身的登记表和图标放在这里（和 install.ps1 部署出来的目录一致）。"""
    return os.path.join(_deploy_root(), "db2")


def _find_file(name: str, *dirs: str) -> str:
    """在几个候选目录里找文件，找不到返回空串。"""
    for d in dirs:
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    return ""


def doubao_exe() -> str:
    """豆包主程序在哪：环境变量 → 正在运行的豆包 → 常见安装位置 → 最后才是作者电脑上的位置。"""
    exe = os.environ.get("DOUBAO_EXE")
    if exe and os.path.exists(exe):
        return exe
    import subprocess
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='Doubao.exe'\" | "
             "Where-Object { $_.ExecutablePath -and $_.ExecutablePath -notmatch 'node_modules|\\\\npm\\\\' } | "
             "Select-Object -First 1 -ExpandProperty ExecutablePath"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            encoding="utf-8", errors="replace", timeout=25).stdout.strip()
        if out and os.path.exists(out):
            return out
    except Exception:
        pass
    local = os.environ.get("LOCALAPPDATA") or ""
    found = _find_file("Doubao.exe",
                       os.path.join(local, "Programs", "doubao"),
                       os.path.join(local, "Programs", "doubao", "app"),
                       r"D:\doubao\app",
                       os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Doubao"),
                       os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "doubao", "app"))
    return found or r"D:\doubao\app\Doubao.exe"


def default_clone_dir() -> str:
    """新分身默认放哪：部署目录下的 doubao-clones/豆包分身N，N 取第一个没用过的（从 2 起）。"""
    base = os.path.join(_deploy_root(), "doubao-clones")
    n = 2
    while os.path.isdir(os.path.join(base, "豆包分身%d" % n)):
        n += 1
    return os.path.join(base, "豆包分身%d" % n)

def _deploy_tool(name):
    """1.4.290 那套登记脚本在部署目录里是平铺的；在仓库里看时位于 orca/v14290。"""
    root = _deploy_root()
    for p in (os.path.join(root, "orca", name),
              os.path.join(os.path.dirname(os.path.abspath(__file__)), "v14290", name)):
        if os.path.exists(p):
            return p
    return ""

def _desktop_dir() -> str:
    """桌面可能被重定向（OneDrive 的「桌面」），要按注册表取真实路径。"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            val, _ = winreg.QueryValueEx(k, "Desktop")
        return os.path.expandvars(val)
    except Exception:
        return os.path.join(os.path.expanduser("~"), "Desktop")


DESKTOP = _desktop_dir()


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) != 0


def pick_port(start: int = 9228) -> int:
    p = start
    while p < start + 200:
        if port_free(p):
            return p
        p += 1
    raise RuntimeError("找不到空闲端口")


def patch(path: str, pairs) -> None:
    with open(path, encoding="utf-8") as fh:
        txt = fh.read()
    for old, new in pairs:
        txt = txt.replace(old, new)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(txt)


def create_shortcut(lnk_path: str, target: str, args: str, workdir: str, desc: str) -> None:
    """建快捷方式：写一个临时 ps1 让 PowerShell 执行（中文说明也不会出编码问题）。"""
    import subprocess
    import tempfile
    ps = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut('%s')\n"
        "$s.TargetPath = '%s'\n"
        "$s.Arguments = '%s'\n"
        "$s.WorkingDirectory = '%s'\n"
        "$s.IconLocation = '%s,0'\n"
        "$s.Description = '%s'\n"
        "$s.Save()\n"
        % (lnk_path.replace("'", "''"), target.replace("'", "''"),
           args.replace("'", "''"), workdir.replace("'", "''"),
           target.replace("'", "''"), desc.replace("'", "''"))
    )
    fd, tmp = tempfile.mkstemp(suffix=".ps1")
    os.close(fd)
    with open(tmp, "w", encoding="utf-8-sig") as fh:
        fh.write(ps)
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", tmp],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode:
            raise RuntimeError((r.stderr or "").strip()[:300] or "建快捷方式失败")
    finally:
        try:
            os.remove(tmp)
        except Exception:
            pass

def make_badge_icon(agent_id: str, base_png: str = "") -> str:
    """给分身做一张带序号的图标（右下角小圆点 + 数字），多个分身一眼能分清。"""
    base_png = base_png or os.path.join(_db2_dir(), "doubao-icon.png")
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:
        return base_png if os.path.exists(base_png) else ""
    if not os.path.exists(base_png):
        return ""
    num = "".join(ch for ch in agent_id if ch.isdigit()) or "2"
    out = os.path.join(_db2_dir(), "icons")
    os.makedirs(out, exist_ok=True)
    dst = os.path.join(out, "doubao%s.png" % num)
    try:
        im = Image.open(base_png).convert("RGBA").resize((128, 128), Image.LANCZOS)
        d = ImageDraw.Draw(im)
        r = 44
        x0, y0 = 128 - r - 6, 128 - r - 6
        d.ellipse([x0, y0, x0 + r, y0 + r], fill=(226, 60, 60, 255))
        try:
            font = ImageFont.truetype("arialbd.ttf", 34)
        except Exception:
            font = ImageFont.load_default()
        txt = num if len(num) == 1 else "9+"
        bbox = d.textbbox((0, 0), txt, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        d.text((x0 + (r - tw) / 2 - bbox[0], y0 + (r - th) / 2 - bbox[1]), txt,
               fill=(255, 255, 255, 255), font=font)
        im.save(dst)
        return dst
    except Exception:
        return base_png

def register_agent(agent_id: str, label: str, bridge_dir: str, log=print, dry: bool = False) -> bool:
    """把分身注册进 Orca 智能体下拉框（改 app.asar，需要管理员，会重启 Orca）。"""
    import subprocess
    import tempfile
    acp = os.path.join(bridge_dir, "doubao_acp.py")
    if not os.path.exists(acp):
        log("没有桥，无法注册（跳过）")
        return False
    py = os.path.join(os.path.dirname(sys.executable or "python"), "python.exe")  # 不用 pythonw，要看输出
    node = os.environ.get("WB_NODE") or sorted(glob.glob(os.path.expandvars(
        r"%USERPROFILE%\.workbuddy\binaries\node\versions\*\node.exe")) or ["node"])[-1]
    add = _deploy_tool("add_agent.py")
    if not os.path.exists(add):
        log("找不到 add_agent.py，跳过注册")
        return False
    ps = (
        "$env:NODE_EXE = '%s'\n"
        "& '%s' '%s' --id '%s' --label '%s' --command '%s' --args '%s' --icon '%s'%s\n"
        "exit $LASTEXITCODE\n"
        % (node, py, add, agent_id, label, py,
           ('["%s","--acp"]' % acp.replace('"', '\\\\"')),
           (make_badge_icon(agent_id) or _find_file("doubao-icon.png", _db2_dir())), " --dry-run" if dry else "")
    )
    fd, tmp = tempfile.mkstemp(suffix=".ps1")
    os.close(fd)
    with open(tmp, "w", encoding="utf-8-sig") as fh:
        fh.write(ps)
    try:
        log("注册到 Orca：%s（会弹一次管理员确认，Orca 会重启）" % agent_id)
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                            "Start-Process powershell -Verb RunAs -Wait -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','%s'" % tmp],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode:
            log("注册未完成（用户取消或失败）：%s" % ((r.stderr or "").strip()[:120]))
            return False
        log("注册命令已执行完毕")
        return True
    finally:
        try:
            os.remove(tmp)
        except Exception:
            pass

def csc_path() -> str:
    """编译启动垫片用的 csc.exe（Windows 自带的 .NET Framework 里有）。"""
    for p in (r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe",
              r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"):
        if os.path.exists(p):
            return p
    return ""


def ensure_shim(agent_id: str, bridge_dir: str, log=print, force: bool = False):
    """给分身配一个自己的启动垫片：<agent_id>.exe，和主豆包的 doubao.exe 放在一起（%APPDATA%\npm）。

    Orca 里这个分身的「启动程序」就写这个名字，和豆包、WorkBuddy、千问办公是同一种写法。
    垫片旁边放一个 <agent_id>.exe.txt，写着这个分身自己的桥在哪；垫片启动时读它。
    返回 (是否成功, 说明)。
    """
    import subprocess
    acp = os.path.join(bridge_dir, "doubao_acp.py")
    if not os.path.exists(acp):
        return False, "分身自己的桥不在了：%s" % acp
    src = _find_file("doubao_shim.cs", os.path.join(_deploy_root(), "doubao-agent"),
                     os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "doubao"))
    if not src:
        return False, "找不到垫片源码 doubao_shim.cs"
    csc = csc_path()
    if not csc:
        return False, "找不到编译垫片用的 csc.exe（.NET Framework 4）"
    npm = os.path.join(os.environ.get("APPDATA", ""), "npm")
    os.makedirs(npm, exist_ok=True)
    exe = os.path.join(npm, agent_id + ".exe")
    with open(exe + ".txt", "w", encoding="utf-8") as fh:
        fh.write(acp)
    if os.path.exists(exe) and not force:
        return True, exe
    r = subprocess.run([csc, "/nologo", "/target:exe", "/out:" + exe, src],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if os.path.exists(exe):
        return True, exe
    return False, "启动垫片编译失败：" + ((r.stdout or "") + (r.stderr or "")).strip()[:200]


def remove_shim(agent_id: str, log=print) -> None:
    npm = os.path.join(os.environ.get("APPDATA", ""), "npm")
    for p in (os.path.join(npm, agent_id + ".exe"), os.path.join(npm, agent_id + ".exe.txt")):
        try:
            if os.path.exists(p):
                os.remove(p)
                log("已删除：%s" % p)
        except Exception as exc:
            log("没删掉 %s：%r" % (p, exc))


def unique_name(name: str, parent: str = "") -> str:
    """分身名字不能重复，冲突就把尾部数字往上加：豆包2 → 豆包3 → 豆包4。

    名字里没有数字，就从 2 开始接：豆包分身 → 豆包分身2 → 豆包分身3。

    名字就是目录名，所以除了登记过的分身和桌面快捷方式，存放位置（parent）下已有的文件夹也算占用，
    免得新分身写进旧分身留下的数据里。
    """
    import re as _re
    base = (name or "豆包分身").strip()
    used = set()
    try:
        for c in load_clones():
            used.add((c.get("name") or "").strip())
    except Exception:
        pass
    try:
        for fn in os.listdir(DESKTOP):
            if fn.lower().endswith(".lnk"):
                used.add(os.path.splitext(fn)[0].strip())
    except Exception:
        pass
    if parent and os.path.isdir(parent):
        try:
            for fn in os.listdir(parent):
                if os.path.isdir(os.path.join(parent, fn)):
                    used.add(fn.strip())
        except Exception:
            pass
    if base not in used:
        return base
    m = _re.search(r"^(.*?)(\d+)$", base)
    if m:
        stem, num = m.group(1), int(m.group(2))
        n = num + 1
        while ("%s%d" % (stem, n)) in used:
            n += 1
        return "%s%d" % (stem, n)
    n = 2
    while ("%s%d" % (base, n)) in used:
        n += 1
    return "%s%d" % (base, n)

def create_clone(target: str, name: str = "", do_bridge: bool = True, log=print, do_register: bool = False) -> dict:
    exe = doubao_exe()
    if not os.path.exists(exe):
        raise RuntimeError("找不到豆包程序（找不到时可以用环境变量 DOUBAO_EXE 指定）：%s" % exe)
    target = os.path.abspath(target)
    name = (name or "").strip()
    if name:
        bad = set('\\/:*?"<>|') & set(name)
        if bad:
            raise RuntimeError("名字里不能有这些字符（目录要用它命名）：%s" % "".join(sorted(bad)))
        parent = os.path.dirname(target)
    elif os.path.basename(target) == "doubao-clones":
        # 只给了存放位置（…\doubao-clones），没给名字：按默认名字取一个没用过的
        parent = target
    else:
        parent = os.path.dirname(target)
        name = os.path.basename(target) or "豆包分身"
    # 名字就是目录名：目录固定是「存放位置\名字」。名字已被别的分身、桌面快捷方式或已有的文件夹
    # 占用时，自动改成「名字2」「名字3」，目录跟着名字变，不会出现名字一个样、目录另一个样。
    _uniq = unique_name(name, parent)
    if _uniq != name:
        log("名字「%s」已被占用，改用「%s」" % (name, _uniq))
        name = _uniq
    target = os.path.join(parent, name)
    log("分身目录：%s" % target)
    user_data = os.path.join(target, "UserData")
    os.makedirs(user_data, exist_ok=True)
    log("数据目录：%s" % user_data)

    port = pick_port()
    log("调试端口：%d" % port)

    bridge_dir = os.path.join(target, "bridge")
    if do_bridge:
        os.makedirs(bridge_dir, exist_ok=True)
        # 和 install.ps1 部署出来的位置一致：豆包桥本体在 doubao-agent\，取字脚本的配套文件在 db\v2\
        root = _deploy_root()
        acp_src = _find_file("doubao_acp.py", os.path.join(root, "doubao-agent"),
                             os.path.join(root, "db", "v2"),
                             os.path.join(root, "doubao"))
        # 同时兼容「部署目录（D:\Tools）」和「GitHub 仓库根目录」两种运行来源：
        # 桥本体 doubao_acp.py 和 session_core.py 在仓库 doubao/ 下，bridge_common.py 在仓库根。
        src_dirs = (os.path.join(root, "db", "v2"), os.path.join(root, "doubao-agent"),
                    os.path.join(root, "doubao"), root)
        for fn in BRIDGE_FILES:
            src = _find_file(fn, *src_dirs)
            if src:
                shutil.copy2(src, os.path.join(bridge_dir, fn))
        if acp_src:
            shutil.copy2(acp_src, os.path.join(bridge_dir, "doubao_acp.py"))
        # doubao_acp.py 硬依赖 bridge/ 包（bridge/orca_mail.py），必须连同子包一起拷到桥旁边
        for _sd in src_dirs:
            _pkg_src = os.path.join(_sd, "bridge")
            if os.path.isfile(os.path.join(_pkg_src, "orca_mail.py")):
                _pkg_dst = os.path.join(bridge_dir, "bridge")
                os.makedirs(_pkg_dst, exist_ok=True)
                for _fn in sorted(os.listdir(_pkg_src)):
                    if _fn.endswith(".py"):
                        shutil.copy2(os.path.join(_pkg_src, _fn), os.path.join(_pkg_dst, _fn))
                break
        for _need in ("session_core.py", "bridge_common.py"):
            if not os.path.isfile(os.path.join(bridge_dir, _need)):
                raise RuntimeError("分身桥缺依赖文件 %s（源目录里没找到），已停止，不建跑不起来的桥" % _need)
        if not os.path.isfile(os.path.join(bridge_dir, "bridge", "orca_mail.py")):
            raise RuntimeError("分身桥缺 bridge/orca_mail.py 共用包，已停止，不建跑不起来的桥")
        dbask = os.path.join(bridge_dir, "dbask.py")
        if os.path.exists(dbask):
            patch(dbask, [
                ('os.environ.get("DOUBAO_CDP", "http://127.0.0.1:9222")',
                 'os.environ.get("DOUBAO_CDP", "http://127.0.0.1:%d")' % port),
                ('os.environ.get("DOUBAO_CDP_PORT", "9222")',
                 'os.environ.get("DOUBAO_CDP_PORT", "%d")' % port),
            ])
            # 端口没改成功的话，这个分身的桥会去连主豆包的窗口，两个桥互相抢——宁可在这里停住
            with open(dbask, encoding="utf-8") as fh:
                if ('"http://127.0.0.1:%d"' % port) not in fh.read():
                    raise RuntimeError("分身的桥没能改成独立端口（%d），已停止，避免和主豆包抢同一个窗口" % port)
        acp = os.path.join(bridge_dir, "doubao_acp.py")
        if os.path.exists(acp):
            # 桥里「取字脚本」的备用位置：从部署目录里的那份改成这个分身自己带的那份
            for old in {os.path.join(root, "db", "v2", "dbask.py"), r"D:\Tools\db\v2\dbask.py"}:
                patch(acp, [(old, os.path.join(bridge_dir, "dbask.py"))])
        log("桥已复制到：%s" % bridge_dir)

    # 登记到 clones.json：orca 智能体增加工具靠它认识分身（按名字扫是扫不到的）
    agent_id = ""
    try:
        # 必须和「orca智能体增加」扫描的是同一个文件，否则它看不到分身
        reg = clones_path()
        os.makedirs(os.path.dirname(reg), exist_ok=True)
        data = {"clones": []}
        if os.path.exists(reg):
            with open(reg, encoding="utf-8") as fh:
                data = json.load(fh) or {"clones": []}
        used = {c.get("agent") for c in data.get("clones", [])}
        n = 2
        while ("doubao%d" % n) in used:
            n += 1
        agent_id = "doubao%d" % n
        data.setdefault("clones", []).append({
            "agent": agent_id, "name": name, "port": port,
            "bridge": bridge_dir if do_bridge else "", "user_data": user_data,
            "created": time.strftime("%Y-%m-%d %H:%M:%S")})
        with open(reg, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
        log("已登记：%s → %s（Orca 智能体 id=%s）" % (name, reg, agent_id))
        if do_bridge and os.path.exists(acp):
            ok, msg = ensure_shim(agent_id, bridge_dir, log)
            log("Orca 用的启动程序：%s" % msg if ok else "启动程序没做好：%s" % msg)
        if do_register and do_bridge:
            register_agent(agent_id, name, bridge_dir, log)
    except Exception as exc:
        log("登记失败（不影响分身使用）：%r" % (exc,))
    starter = os.path.join(target, "启动%s.bat" % name)
    with open(starter, "w", encoding="gbk") as fh:
        fh.write('@echo off\r\nstart "" "%s" --remote-debugging-port=%d '
                 '--user-data-dir="%s"\r\n' % (exe, port, user_data))
    log("启动脚本：%s" % starter)

    lnk = os.path.join(DESKTOP, "%s.lnk" % name)
    try:
        create_shortcut(lnk, exe,
                        '--remote-debugging-port=%d --user-data-dir="%s"' % (port, user_data),
                        os.path.dirname(exe),
                        "%s（独立数据目录与端口 %d）" % (name, port))
        log("桌面快捷方式：%s" % lnk)
    except Exception as exc:
        log("快捷键创建失败（可手动用启动脚本）：%r" % (exc,))

    return {"target": target, "name": name, "port": port, "agent": agent_id,
            "user_data": user_data, "bridge": bridge_dir if do_bridge else "",
            "starter": starter, "lnk": lnk}


def clones_path() -> str:
    """必须和「orca智能体增加」里 CLONES_JSON 指向同一个文件，否则扫描器看不到分身。"""
    return os.path.join(_db2_dir(), "clones.json")


def load_clones() -> list:
    try:
        with open(clones_path(), encoding="utf-8") as fh:
            return (json.load(fh) or {}).get("clones") or []
    except Exception:
        return []


def save_clones(items: list) -> None:
    with open(clones_path(), "w", encoding="utf-8") as fh:
        json.dump({"clones": items}, fh, ensure_ascii=False, indent=1)


def _kill_clone(entry: dict, log=print) -> None:
    """结束这个分身自己的窗口和桥（按数据目录/桥路径精确匹配，不碰别人的）。"""
    import subprocess
    ud = (entry.get("user_data") or "").lower()
    br = (entry.get("bridge") or "").lower()
    try:
        ps = ("Get-CimInstance Win32_Process | Where-Object { ($_.CommandLine -and "
              "($_.CommandLine.ToLower().Contains('%s') -or $_.CommandLine.ToLower().Contains('%s'))) } | "
              "ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop; "
              "\"killed \" + $_.ProcessId } catch {} }" % (ud, br))
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=60)
        out = (r.stdout or "").strip()
        log(out or "没有在运行的进程")
    except Exception as exc:
        log("结束进程失败：%r" % (exc,))


def _uninstall_agent(agent_id: str, log=print) -> None:
    """从 Orca 智能体名单里删掉（会重启 Orca）。先按现用的 Orca 版本用对应的办法，不行再用 1.4.290 那套。"""
    try:
        import agent_adder
        done, _ = agent_adder.uninstall(agent_id, agent_id)
        if done:
            log("已从 Orca 移除")
            return
    except Exception as exc:
        log("按现用版本移除没成功，改用旧办法：%r" % (exc,))
    import subprocess
    import tempfile
    tool = _deploy_tool("uninstall_agent.py")
    if not os.path.exists(tool):
        log("找不到 uninstall_agent.py，跳过（Orca 里可能残留这个智能体）")
        return
    py = sys.executable
    ps = "& '%s' '%s' --id '%s'\nexit $LASTEXITCODE\n" % (py, tool, agent_id)
    fd, tmp = tempfile.mkstemp(suffix=".ps1")
    os.close(fd)
    with open(tmp, "w", encoding="utf-8-sig") as fh:
        fh.write(ps)
    try:
        log("从 Orca 移除智能体 %s（会弹管理员确认、Orca 重启）" % agent_id)
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "Start-Process powershell -Verb RunAs -Wait -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','%s'" % tmp],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode:
            log("移除未完成（取消或失败）")
        else:
            log("已从 Orca 移除")
    finally:
        try:
            os.remove(tmp)
        except Exception:
            pass


def delete_clone(entry: dict, remove_data: bool = True, log=print) -> None:
    """删一个分身：结束进程 → 从 Orca 移除智能体 → 数据目录改名封存 → 删桌面快捷方式 → 出登记表。"""
    name = entry.get("name") or entry.get("agent")
    log("—— 开始删除「%s」——" % name)
    _kill_clone(entry, log)

    if entry.get("agent"):
        # 没加进 Orca 的不用去移除：移除一次 Orca 就要重启一次，会白白打断正在干活的机器人。
        # 读不到 Orca 主程序时没法确认，按老办法照常移除一次。
        where = "不确定"
        try:
            import agent_adder
            if agent_adder._asar_data():
                where = "在 Orca 里" if agent_adder.in_orca(entry["agent"]) else "不在 Orca 里"
        except Exception as exc:
            log("查不到它在不在 Orca 里：%r" % (exc,))
        if where == "不在 Orca 里":
            log("它不在 Orca 里，不用从 Orca 移除（Orca 不会重启）")
        else:
            _uninstall_agent(entry["agent"], log)
        remove_shim(entry["agent"], log)

    if remove_data:
        ud = entry.get("user_data") or ""
        if ud and os.path.isdir(ud):
            aside = "%s.deleted-%s" % (ud.rstrip("\\"), time.strftime("%Y%m%d-%H%M%S"))
            try:
                os.rename(ud, aside)
                log("数据目录已封存（没真删）：%s" % aside)
            except Exception as exc:
                log("数据目录改名失败（可能被占用）：%r" % (exc,))

    lnk = os.path.join(DESKTOP, "%s.lnk" % name)
    if os.path.exists(lnk):
        try:
            trash = os.path.join(os.path.dirname(clones_path()), "_已删快捷方式")
            os.makedirs(trash, exist_ok=True)
            shutil.move(lnk, os.path.join(trash, "%s-%s.lnk" % (name, time.strftime("%H%M%S"))))
            log("桌面快捷方式已移走")
        except Exception as exc:
            log("快捷方式处理失败：%r" % (exc,))

    items = [c for c in load_clones() if (c.get("agent") != entry.get("agent"))]
    save_clones(items)
    log("已从登记表移除")

def run_gui() -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title("豆包分身创建器")
    root.geometry("620x430")
    root.resizable(False, False)

    tk.Label(root, text="给豆包再开一个独立账号的窗口", font=("Microsoft YaHei UI", 13, "bold")).pack(pady=(14, 2))
    tk.Label(root, text="数据、登录信息、端口都与主豆包分开，互不影响",
             fg="#666").pack()

    frm = tk.Frame(root)
    frm.pack(fill="x", padx=18, pady=(12, 6))
    tk.Label(frm, text="分身名称").grid(row=0, column=0, sticky="w", pady=4)
    name_var = tk.StringVar(value="豆包2")
    tk.Entry(frm, textvariable=name_var, width=22).grid(row=0, column=1, sticky="w", padx=(8, 0))

    tk.Label(frm, text="存放位置").grid(row=1, column=0, sticky="w", pady=4)
    path_var = tk.StringVar(value=default_clone_dir())
    tk.Entry(frm, textvariable=path_var, width=40).grid(row=1, column=1, sticky="w", padx=(8, 0))

    def browse():
        d = filedialog.askdirectory(title="选择分身的存放目录")
        if d:
            path_var.set(os.path.join(d, name_var.get() or "豆包分身"))

    tk.Button(frm, text="选择…", command=browse).grid(row=1, column=2, padx=(6, 0))

    reg_var = tk.BooleanVar(value=False)
    tk.Checkbutton(frm, text="同时注册到 Orca 智能体下拉框（会重启一次 Orca）",
                   variable=reg_var).grid(row=3, column=1, sticky="w", padx=(8, 0))
    bridge_var = tk.BooleanVar(value=True)
    tk.Checkbutton(frm, text="同时部署一套桥（供 Orca 调用）", variable=bridge_var).grid(
        row=2, column=1, sticky="w", padx=(8, 0), pady=(6, 0))

    log_box = tk.Text(root, height=9, width=78, state="disabled", bg="#111", fg="#9fe",
                      font=("Consolas", 9))
    log_box.pack(padx=18, pady=8)

    def log(msg: str) -> None:
        log_box.configure(state="normal")
        log_box.insert("end", "%s  %s\n" % (time.strftime("%H:%M:%S"), msg))
        log_box.see("end")
        log_box.configure(state="disabled")
        root.update()

    def do_create() -> None:
        target = path_var.get().strip()
        if not target:
            messagebox.showwarning("缺目录", "请先选择存放位置")
            return
        try:
            info = create_clone(target, name_var.get().strip(), bridge_var.get(), log,
                            reg_var.get())
        except Exception as exc:
            messagebox.showerror("创建失败", str(exc))
            return
        messagebox.showinfo(
            "创建成功",
            "「%s」已创建。\n\n端口：%d\n数据目录：%s\n\n现在去桌面双击「%s」打开，\n第一次打开要登录你的第二个账号。"
            % (info["name"], info["port"], info["target"], info["name"]))

    def open_manager() -> None:
        win = tk.Toplevel(root)
        win.title("分身管理")
        win.geometry("720x380")
        tk.Label(win, text="已创建的分身（删除会一并把它从 Orca 里移除）",
                 font=("Microsoft YaHei UI", 11, "bold")).pack(anchor="w", padx=12, pady=(10, 4))
        box = tk.Listbox(win, height=12, font=("Microsoft YaHei UI", 10))
        box.pack(fill="both", expand=True, padx=12)

        def refresh() -> None:
            box.delete(0, "end")
            for c in load_clones():
                box.insert("end", "%s   · 端口 %s   · %s" % (
                    c.get("name") or c.get("agent"), c.get("port", "?"), c.get("user_data", "")))

        def do_delete() -> None:
            sel = box.curselection()
            items = load_clones()
            if not sel or sel[0] >= len(items):
                messagebox.showinfo("请选择", "先在列表里点一个分身")
                return
            entry = items[sel[0]]
            name = entry.get("name") or entry.get("agent")
            if not messagebox.askyesno("确认删除",
                                       "删除「%s」？\n\n会做四件事：\n"
                                       "1. 结束它的窗口和桥\n"
                                       "2. 从 Orca 智能体里移除（会重启 Orca）\n"
                                       "3. 数据目录改名封存（不真删，可恢复）\n"
                                       "4. 移走桌面快捷方式" % name):
                return
            delete_clone(entry, True, log)
            refresh()
            messagebox.showinfo("已删除", "「%s」已删除。\n数据目录改名封存，没真删。" % name)

        bar = tk.Frame(win)
        bar.pack(fill="x", padx=12, pady=(6, 10))
        tk.Button(bar, text="刷新", command=refresh).pack(side="left")
        tk.Button(bar, text="删除选中分身", command=do_delete,
                  bg="#c0392b", fg="white").pack(side="right")
        refresh()

    tk.Button(root, text="管理分身", height=2, width=14, command=open_manager).pack(pady=(0, 6))

    tk.Button(root, text="创建分身", height=2, width=18, bg="#2d7ef7", fg="white",
              font=("Microsoft YaHei UI", 11, "bold"), command=do_create).pack(pady=(0, 12))

    root.mainloop()
    return 0


def main() -> int:
    if "--auto" in sys.argv:
        i = sys.argv.index("--auto")
        target = sys.argv[i + 1] if len(sys.argv) > i + 1 else default_clone_dir()
        info = create_clone(target)
        print(info)
        return 0
    return run_gui()


if __name__ == "__main__":
    sys.exit(main())