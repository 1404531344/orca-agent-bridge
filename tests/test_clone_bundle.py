# -*- coding: utf-8 -*-
r"""test_clone_bundle.py — 全新安装与「创建豆包分身…」拷出的桥必须带齐重设计后的全部依赖。

防两类坑：
1. install.ps1 的 $layout 漏拷 session_core.py / bridge/ 包 / clone_doubao.py，导致装出来的新桥缺模块；
2. clone_doubao.py 按旧 BRIDGE_FILES 拷文件，漏拷 bridge_common.py / session_core.py / bridge/ 包，
   或用「创建豆包分身…」建出来的桥连错主豆包端口 / DBASK 指回主目录。
"""
import importlib.util
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PY = sys.executable
bad = 0


def ok(name, cond, detail=""):
    global bad
    if not cond:
        bad += 1
    print(("  PASS  " if cond else "  FAIL  ") + name + (("  -> " + detail) if (detail and not cond) else ""), flush=True)


# 1. install.ps1 $layout 静态核对
ps1 = io.open(os.path.join(ROOT, "install.ps1"), encoding="utf-8-sig").read()
pairs = re.findall(r"@\{\s*src\s*=\s*'([^']+)'\s*;\s*dst\s*=\s*'([^']+)'\s*\}", ps1)
norm = lambda s: s.replace("/", "\\").lower()
dst_map = {norm(d): s for s, d in pairs}
missing_src = [s for s, d in pairs if not os.path.isfile(os.path.join(ROOT, s))]
ok("install.ps1 $layout 里引用的仓库源文件全部存在", missing_src == [], str(missing_src))

must_have = [
    r"doubao-agent\session_core.py",
    r"db\v2\session_core.py",
    r"doubao-agent\bridge\__init__.py",
    r"doubao-agent\bridge\orca_mail.py",
    r"doubao-agent\bridge\store.py",
    r"doubao-agent\bridge_common.py",
    r"db\v2\bridge_common.py",
    r"orca\clone_doubao.py",
]
lack = [m for m in must_have if norm(m) not in dst_map]
ok("install.ps1 $layout 已包含 session_core / bridge 包 / clone_doubao 全部必需项", lack == [], str(lack))


# 2. clone_doubao.create_clone 在纯临时目录实测
TMP = tempfile.mkdtemp(prefix="clone_bundle_test_")
try:
    fake_root = os.path.join(TMP, "deploy")
    # 按 install.ps1 的 $layout 把豆包/orca 相关文件模拟拷到 fake_root
    for src_rel, dst_rel in pairs:
        if dst_rel.startswith(("doubao-agent\\", "db\\v2\\", "orca\\")):
            dst_f = os.path.join(fake_root, dst_rel)
            os.makedirs(os.path.dirname(dst_f), exist_ok=True)
            shutil.copy2(os.path.join(ROOT, src_rel), dst_f)
    ok("模拟 install.ps1 布局后 fake_root 含 session_core.py（两处）",
       os.path.isfile(os.path.join(fake_root, "doubao-agent", "session_core.py"))
       and os.path.isfile(os.path.join(fake_root, "db", "v2", "session_core.py")))

    spec = importlib.util.spec_from_file_location("clone_doubao_test", os.path.join(ROOT, "orca", "clone_doubao.py"))
    cd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cd)

    cd._deploy_root = lambda: fake_root
    cd.doubao_exe = lambda: PY  # 已存在的可执行文件路径即可，create_clone 只拿它写启动脚本
    cd.create_shortcut = lambda *a, **k: None
    cd.DESKTOP = os.path.join(TMP, "fake_desktop")
    os.makedirs(cd.DESKTOP, exist_ok=True)
    cd.pick_port = lambda start=9228: 19777
    cd.clones_path = lambda: os.path.join(TMP, "fake_db2", "clones.json")
    cd.ensure_shim = lambda *a, **k: (True, "test-shim-skip")

    info = cd.create_clone(os.path.join(fake_root, "doubao-clones"), name="测试分身9", do_bridge=True,
                           log=lambda *a: None, do_register=False)
    bdir = info["bridge"]

    need_files = ["doubao_acp.py", "dbask.py", "bridge_common.py", "session_core.py",
                  "dbmodel.py", os.path.join("bridge", "__init__.py"),
                  os.path.join("bridge", "orca_mail.py"), os.path.join("bridge", "store.py")]
    miss = [f for f in need_files if not os.path.isfile(os.path.join(bdir, f))]
    ok("新建分身 bridge 目录带齐全部依赖文件（含 session_core / bridge 包 / dbmodel）", miss == [], str(miss))

    dbask_txt = io.open(os.path.join(bdir, "dbask.py"), encoding="utf-8-sig").read()
    ok("新分身的 dbask.py 默认 CDP 端口已改成分身自己的端口而非 9222",
       '"http://127.0.0.1:19777"' in dbask_txt and '"http://127.0.0.1:9222"' not in dbask_txt)

    # 真实子进程验证：在该 bridge 目录里能 import 所有依赖
    check_py = (
        "import sys, os\n"
        "sys.path.insert(0, r'%s')\n"
        "import bridge_common\n"
        "import bridge.orca_mail\n"
        "import session_core\n"
        "import dbmodel\n"
        "import py_compile\n"
        "py_compile.compile(r'%s', cfile=os.path.join(os.environ['TEMP'], 'c_acp.pyc'), doraise=True)\n"
        "py_compile.compile(r'%s', cfile=os.path.join(os.environ['TEMP'], 'c_dbask.pyc'), doraise=True)\n"
        "print('IMPORT_OK', session_core.__file__)\n"
    ) % (bdir, os.path.join(bdir, "doubao_acp.py"), os.path.join(bdir, "dbask.py"))
    env = dict(os.environ)
    env["DOUBAO_SESSION_DB"] = os.path.join(TMP, "clone-session.db")
    r = subprocess.run([PY, "-X", "utf8", "-c", check_py], cwd=bdir, env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    ok("分身桥目录子进程 import bridge_common/bridge.orca_mail/session_core/dbmodel 全部成功",
       r.returncode == 0 and "IMPORT_OK" in r.stdout, (r.stderr or r.stdout)[-300:])

    # 从 GitHub 仓库根目录直接跑 clone_doubao 的目录布局也能找齐文件
    cd2 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cd2)
    cd2._deploy_root = lambda: ROOT  # 直接用仓库根目录当 _deploy_root
    cd2.doubao_exe = lambda: PY
    cd2.create_shortcut = lambda *a, **k: None
    cd2.DESKTOP = cd.DESKTOP
    cd2.pick_port = lambda start=9228: 19778
    cd2.clones_path = lambda: os.path.join(TMP, "fake_db2_2", "clones.json")
    cd2.ensure_shim = lambda *a, **k: (True, "test-shim-skip")
    info2 = cd2.create_clone(os.path.join(TMP, "repo_clones"), name="测试分身10", do_bridge=True,
                             log=lambda *a: None, do_register=False)
    bdir2 = info2["bridge"]
    ok("直接以仓库根目录为源创建分身同样带齐依赖",
       all(os.path.isfile(os.path.join(bdir2, f)) for f in need_files))
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print("ALL PASS" if bad == 0 else ("FAILED %d" % bad))
sys.exit(1 if bad else 0)
