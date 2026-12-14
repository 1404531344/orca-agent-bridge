# -*- coding: utf-8 -*-
"""三份桥：新建 bot 前的「开临时会话 → 读模型清单 → 删掉」这一套能不能走通。
运行：python doubao\\tests\\test_session_delete.py   （不连应用）"""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
BRIDGES = [os.path.join(ROOT, 'doubao', 'doubao_acp.py'),
           os.path.join(ROOT, 'qwenwork', 'qw_acp.py'),
           os.path.join(ROOT, 'workbuddy', 'wb_acp.py')]


def load(path, tag):
    os.environ['ORCA_AGENT_SESSION_ID'] = ''
    spec = importlib.util.spec_from_file_location('bridge_%s' % tag, path)
    m = importlib.util.module_from_spec(spec)
    sys.path.insert(0, os.path.dirname(path))
    spec.loader.exec_module(m)
    return m


def run(path, tag):
    bad = 0

    def ok(name, cond):
        nonlocal bad
        bad += 0 if cond else 1
        print(('  PASS  ' if cond else '  FAIL  ') + name)

    m = load(path, tag)
    cls = getattr(m, 'AcpServer', None) or getattr(m, 'LocalAcp')
    srv = cls()
    sent = []
    srv.send = sent.append
    srv.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    r1 = [o for o in sent if o.get('id') == 1][-1]
    caps = (r1.get('result') or {}).get('agentCapabilities') or {}
    ok("握手时声明了「能删会话」", 'delete' in (caps.get('sessionCapabilities') or {}))
    srv.handle({"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": os.path.join(HERE, '_tmp_probe'), "mcpServers": []}})
    r2 = [o for o in sent if o.get('id') == 2][-1]
    sid = (r2.get('result') or {}).get('sessionId')
    ok("临时会话开出来了", bool(sid))
    ok("回答里带着模型清单", bool(((r2.get('result') or {}).get('configOptions') or [{}])[-1].get('options')))
    srv.handle({"jsonrpc": "2.0", "id": 3, "method": "session/delete", "params": {"sessionId": sid}})
    r3 = [o for o in sent if o.get('id') == 3][-1]
    ok("删掉临时会话：Orca 收到成功的回答", 'result' in r3 and 'error' not in r3)
    ok("删掉以后桥里不再有这个会话", sid not in srv.sessions)
    srv.handle({"jsonrpc": "2.0", "id": 4, "method": "session/close", "params": {"sessionId": sid}})
    r4 = [o for o in sent if o.get('id') == 4][-1]
    ok("关一个已经不存在的会话也不报错", 'result' in r4 and 'error' not in r4)
    return bad


total = 0
for p in BRIDGES:
    print(os.path.basename(os.path.dirname(p)))
    total += run(p, os.path.basename(os.path.dirname(p)))
print('ALL PASS' if total == 0 else 'FAILED %d' % total)
sys.exit(1 if total else 0)
