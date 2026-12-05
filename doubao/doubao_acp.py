# -*- coding: utf-8 -*-
"""doubao_acp.py — 让 Orca 把「豆包」当成一个原生聊天智能体（ACP 协议）。

Orca 的 bot / 原生聊天走 ACP（Agent Client Protocol）：stdin/stdout 上的
ndJSON JSON-RPC。本脚本实现最小可用的一版，把 session/prompt 转给
dbask.py（CDP 驱动豆包桌面版），再把答案以 agent_message_chunk 流回去。

用法：
    python doubao_acp.py --acp          # ACP 服务（Orca 用）
    python doubao_acp.py --version      # 版本探测（Orca 检测用）
    python doubao_acp.py "问题"          # 一次性问一句（终端里试）
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import uuid

VERSION = "0.1.0"
PROTOCOL_VERSION = 1

HERE = os.path.dirname(os.path.abspath(__file__))
DBASK = os.environ.get("DOUBAO_DBASK", r"D:\Tools\db\v2\dbask.py")
PYTHON = os.environ.get("DOUBAO_PYTHON", r"C:\Users\fz\AppData\Local\Programs\Python\Python312\python.exe")

# 一次问句最多等多久（秒）；dbask 自己还会补「继续」
ASK_TIMEOUT = int(os.environ.get("DOUBAO_ASK_TIMEOUT", "900"))
ASK_IDLE = int(os.environ.get("DOUBAO_ASK_IDLE", "8"))
ASK_MAX_CONTINUE = int(os.environ.get("DOUBAO_ASK_MAX_CONTINUE", "3"))


LOG_FILE = os.environ.get("DOUBAO_BRIDGE_LOG", r"D:\Tools\doubao-agent\bridge.log")

# ---------------------------------------------------------------- 模型目录
DBMODEL = os.environ.get("DOUBAO_DBMODEL", r"D:\Tools\db\v2\dbmodel.py")
CATALOG_CACHE = os.path.join(HERE, "models.json")
CATALOG_TTL = 6 * 3600

# 兜底清单（dbmodel.py 读不到豆包浮层时用），保证 Orca 里模型下拉始终有内容
FALLBACK_MODELS = [
    "自动", "豆包 2.1 Lite", "豆包 2.1 Pro", "DeepSeek V4.1 Flash", "GLM 5.4",
    "Qwen 4 Max", "Kimi K3.1 Pro", "Kimi K3.1 Pro 高速", "Kimi K3", "GLM 5.3",
    "GLM 5.3 Flash", "DeepSeek V4 Pro", "Qwen 3.8 Max", "Qwen 3.8 Flash",
    "MiniMax M4", "Step 5", "MiMo V2.6 Pro", "MiMo V2.6 Flash",
]
FALLBACK_EFFORTS = ["低", "中", "高", "极高", "最高"]


def _utf8_env():
    """子进程必须显式用 UTF-8 输出。

    Windows 下 Python 的 stdout 默认跟 locale 走（中文机器是 cp936），
    Orca 拉起桥时环境里通常没有 PYTHONUTF8，于是 dbmodel/dbask 打出来的
    中文会是 GBK 字节，父进程按 UTF-8 解就全成了「锟斤拷」。这里两边都钉死。
    """
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def _run_dbmodel(args, timeout=45):
    py = PYTHON if os.path.exists(PYTHON) else "python"
    try:
        proc = subprocess.run([py, DBMODEL] + args, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=_utf8_env(),
                              text=True, encoding="utf-8", errors="replace",
                              timeout=timeout)
    except Exception as e:
        log("dbmodel %r failed: %r" % (args, e))
        return None
    out = (proc.stdout or "").strip()
    if not out:
        log("dbmodel %r empty (rc=%s) err=%s" % (args, proc.returncode, (proc.stderr or "")[:200]))
        return None
    try:
        return json.loads(out.splitlines()[-1])
    except Exception:
        log("dbmodel %r bad json: %s" % (args, out[:200]))
        return None


def load_catalog(force=False):
    """返回 {models, efforts, current_model, current_effort}，优先用缓存。

    注意：推理强度档位是**跟着模型走的**（有的模型只有「自动」一档），
    所以缓存里额外记一个 efforts_model；模型变了就得重读。
    """
    if not force and os.path.exists(CATALOG_CACHE):
        try:
            with open(CATALOG_CACHE, encoding="utf-8") as fh:
                data = json.load(fh)
            if time.time() - float(data.get("ts") or 0) < CATALOG_TTL and data.get("models"):
                return data
        except Exception:
            pass
    data = {"ts": time.time(), "models": list(FALLBACK_MODELS),
            "efforts": list(FALLBACK_EFFORTS), "current_model": None, "current_effort": None,
            "efforts_model": None}
    res = _run_dbmodel(["--list"])
    if res and res.get("ok"):
        models = [m["name"] for m in res.get("models") or [] if m.get("name")]
        efforts = []
        for e in res.get("efforts") or []:
            raw = (e.get("raw") or "").replace("推理强度", "").strip()
            if raw:
                efforts.append(raw)
        if models:
            data["models"] = models
        if len(efforts) >= 2:
            data["efforts"] = efforts
        cur = (res.get("current") or "").split("|")
        if cur:
            data["current_model"] = cur[0].strip() or None
        if len(cur) > 1:
            data["current_effort"] = cur[1].strip() or None
        data["efforts_model"] = data["current_model"]
        log("catalog refreshed: %d models, %d efforts, current=%s/%s"
            % (len(data["models"]), len(data["efforts"]),
               data["current_model"], data["current_effort"]))
    else:
        log("catalog: 读不到豆包浮层，用兜底清单")
    try:
        with open(CATALOG_CACHE, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
    except Exception:
        pass
    return data


def save_catalog(data):
    try:
        data["ts"] = time.time()
        with open(CATALOG_CACHE, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
    except Exception:
        pass


def persist_current(data):
    """只把「当前模型/档位」写回缓存，不动 ts（否则模型清单永远不会过期重读）。"""
    try:
        with open(CATALOG_CACHE, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
    except Exception:
        pass


def live_current():
    """读豆包桌面版输入框上真正显示的「模型 | 推理强度」。

    Orca 的 options 状态里有一条 adoptSatisfiedWrite：如果我们上报的
    currentValue 已经等于用户在下拉里选的值，Orca 会认为「已经满足」，
    **根本不发 session/set_config_option**。所以上报值必须是豆包的真实值，
    不能用缓存里的旧值——否则用户在 Orca 里选了模型，豆包这边不会动。
    """
    res = _run_dbmodel(["--current-json"], timeout=25)
    if not res or not res.get("ok"):
        return None, None
    parts = [p.strip() for p in (res.get("info") or "").split("|")]
    model = parts[0] if parts and parts[0] else None
    effort = parts[1] if len(parts) > 1 and parts[1] else None
    return model, effort



def log(msg: str) -> None:
    try:
        sys.stderr.write("[doubao-acp] %s\n" % msg)
        sys.stderr.flush()
    except Exception:
        pass
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write("%s pid=%d %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), os.getpid(), msg))
    except Exception:
        pass


# ---------------------------------------------------------------- dbask 调用

def run_dbask(question: str, new_task: bool, on_chunk=None, cancel_flag=None):
    """调 dbask.py 问豆包，返回 (ok, answer, error)。"""
    if not os.path.exists(PYTHON):
        PY = "python"
    else:
        PY = PYTHON
    args = [PY, DBASK, question, "--json",
            "--timeout", str(ASK_TIMEOUT),
            "--idle", str(ASK_IDLE),
            "--max-continue", str(ASK_MAX_CONTINUE)]
    if new_task:
        args.append("--new")
    log("ask: %s%s" % (question[:80], " (new task)" if new_task else ""))
    t0 = time.time()
    try:
        proc = subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=_utf8_env(),
            text=True, encoding="utf-8", errors="replace", bufsize=1)
    except Exception as e:
        return False, "", "启动 dbask 失败：%r" % (e,)
    log("spawned in %.2fs" % (time.time() - t0))

    out_lines = []
    err_lines = []

    def pump(stream, sink, tag):
        for line in stream:
            sink.append(line)
            if tag == "err":
                log("dbask: " + line.rstrip()[:300])

    t_out = threading.Thread(target=pump, args=(proc.stdout, out_lines, "out"), daemon=True)
    t_err = threading.Thread(target=pump, args=(proc.stderr, err_lines, "err"), daemon=True)
    t_out.start()
    t_err.start()

    while proc.poll() is None:
        if cancel_flag is not None and cancel_flag.is_set():
            try:
                proc.terminate()
            except Exception:
                pass
            return False, "", "cancelled"
        time.sleep(0.3)
    log("dbask exited rc=%s after %.2fs" % (proc.returncode, time.time() - t0))
    t_out.join(timeout=5)
    t_err.join(timeout=5)
    log("pumps joined after %.2fs (out=%d err=%d lines)" % (time.time() - t0, len(out_lines), len(err_lines)))

    answer = ""
    ok = False
    for line in reversed(out_lines):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                data = json.loads(line)
            except Exception:
                continue
            answer = data.get("answer") or ""
            ok = bool(data.get("ok")) or bool(answer.strip())
            break
    if not answer:
        tail = "".join(out_lines[-6:])[:400] or "".join(err_lines[-6:])[:400]
        return False, "", "豆包没返回答案（dbask 退出码 %s）：%s" % (proc.returncode, tail.strip())
    return ok, answer, ""


# ---------------------------------------------------------------- ACP 服务

class AcpServer:
    def __init__(self):
        self.sessions = {}          # sessionId -> dict
        self.lock = threading.Lock()
        self.write_lock = threading.Lock()
        self.current = None         # 正在跑的 prompt 线程信息
        self.mode = "default"       # 当前上报给 Orca 的权限模式（agent 侧取值）
        self.catalog = None
        self.intended = {}          # Orca 明确要求过的 model / effort
        self.reported = {}          # 上一次报给 Orca 的 model / effort

    def get_catalog(self):
        if self.catalog is None:
            self.catalog = load_catalog()
        return self.catalog

    def config_options(self, refresh=True):
        """当前会话的 configOptions。

        - mode 必须带 category='mode'，否则 Orca 读不到权限模式，会被判成
          「需要重新获取权限」而无限 evict 重启（已踩过）。
        - model / thought_level 分别是 Orca 的模型下拉和思考深度下拉。
        - currentValue 必须是豆包桌面版此刻的真实值（refresh=True 时现读），
          否则 Orca 的 adoptSatisfiedWrite 会误判「已经是这个模型了」而跳过下发。
        """
        cat = self.get_catalog()
        models = cat.get("models") or list(FALLBACK_MODELS)
        efforts = cat.get("efforts") or list(FALLBACK_EFFORTS)
        if refresh:
            model, effort = live_current()
            if model:
                cat["current_model"] = model
                if effort:
                    cat["current_effort"] = effort
                persist_current(cat)
            # 推理强度档位跟着模型走：模型换了就重读一次浮层
            if model and cat.get("efforts_model") != model:
                fresh = load_catalog(force=True)
                self.catalog = fresh
                cat = fresh
                models = cat.get("models") or models
                efforts = cat.get("efforts") or efforts
        cur_model = cat.get("current_model") or models[0]
        cur_effort = cat.get("current_effort") or efforts[min(2, len(efforts) - 1)]
        if cur_effort not in efforts:
            efforts = list(efforts) + [cur_effort]
        self.reported = {"model": cur_model, "effort": cur_effort}
        return [
            {
                "id": "mode",
                "name": "权限模式",
                "type": "select",
                "category": "mode",
                "currentValue": self.mode,
                "options": [
                    {"value": "default", "name": "每次询问"},
                    {"value": "fullAccess", "name": "完全访问"},
                ],
            },
            {
                "id": "model",
                "name": "模型",
                "type": "select",
                "category": "model",
                "currentValue": cur_model,
                "options": [{"value": m, "name": m} for m in models],
            },
            {
                "id": "effort",
                "name": "推理强度",
                "type": "select",
                "category": "thought_level",
                "currentValue": cur_effort,
                "options": [{"value": e, "name": e} for e in efforts],
            },
        ]

    def apply_config(self, cfg_id, value):
        """真的去豆包桌面版里切模型 / 推理强度。"""
        cat = self.get_catalog()
        if cfg_id == "model":
            self.intended["model"] = str(value)
            res = _run_dbmodel(["--set-model", str(value)], timeout=60)
            ok = bool(res and res.get("ok"))
            info = (res or {}).get("info") or ""
            log("apply model=%r ok=%s info=%s" % (value, ok, info))
            if info:
                parts = info.split("|")
                cat["current_model"] = parts[0].strip() or cat.get("current_model")
                if len(parts) > 1:
                    cat["current_effort"] = parts[1].strip() or cat.get("current_effort")
                persist_current(cat)
            return ok
        if cfg_id == "effort":
            self.intended["effort"] = str(value)
            res = _run_dbmodel(["--set-effort", str(value)], timeout=60)
            ok = bool(res and res.get("ok"))
            info = (res or {}).get("info") or ""
            log("apply effort=%r ok=%s info=%s" % (value, ok, info))
            if info:
                parts = info.split("|")
                if parts[0].strip():
                    cat["current_model"] = parts[0].strip()
                if len(parts) > 1 and parts[1].strip():
                    cat["current_effort"] = parts[1].strip()
                persist_current(cat)
            return ok
        return True

    def sync_model(self, sid):
        """发问前把豆包桌面版对齐到 Orca 选定的模型 / 推理强度。

        Orca 有两处会「觉得已经满足」而根本不下发（adoptSatisfiedWrite /
        matchesNativeRestoredOption），所以不能只等它发 set_config_option；
        这里在每轮 prompt 前实测一次，不一致就自己补上，并把真实值回推给
        Orca 的下拉（config_option_update），避免两边显示不一样。
        """
        want_model = self.intended.get("model")
        want_effort = self.intended.get("effort")
        model, effort = live_current()
        if not model:
            return
        if want_model and model != want_model:
            log("sync: 豆包当前是 %r，Orca 要 %r → 重新切" % (model, want_model))
            self.apply_config("model", want_model)
            model, effort = live_current() or (want_model, effort)
        if want_effort and effort and effort != want_effort:
            log("sync: 推理强度当前 %r，Orca 要 %r → 重新切" % (effort, want_effort))
            self.apply_config("effort", want_effort)
            model, effort = live_current() or (model, want_effort)
        if (model, effort) != (self.reported.get("model"), self.reported.get("effort")):
            log("sync: 豆包侧已变 %r/%r，回推给 Orca" % (model, effort))
            cat = self.get_catalog()
            cat["current_model"] = model or cat.get("current_model")
            if effort:
                cat["current_effort"] = effort
            persist_current(cat)
            self.notify("session/update", {
                "sessionId": sid,
                "update": {
                    "sessionUpdate": "config_option_update",
                    "configOptions": self.config_options(refresh=False),
                },
            })


    # ---- 传输 ----
    def send(self, obj):
        line = json.dumps(obj, ensure_ascii=False)
        with self.write_lock:
            sys.stdout.write(line + "\n")
            sys.stdout.flush()

    def notify(self, method, params):
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def reply(self, rid, result=None, error=None):
        if error is not None:
            self.send({"jsonrpc": "2.0", "id": rid, "error": error})
        else:
            self.send({"jsonrpc": "2.0", "id": rid, "result": result if result is not None else {}})

    # ---- 方法 ----
    def handle(self, msg):
        method = msg.get("method")
        rid = msg.get("id")
        params = msg.get("params") or {}
        if method == "initialize":
            self.reply(rid, {
                "protocolVersion": PROTOCOL_VERSION,
                "agentCapabilities": {
                    "loadSession": True,
                    "promptCapabilities": {
                        "image": False,
                        "audio": False,
                        "embeddedContext": True,
                    },
                    "sessionCapabilities": {},
                },
                "authMethods": [],
            })
            return
        if method == "authenticate":
            self.reply(rid, {})
            return
        if method == "session/new":
            sid = "doubao-%s" % uuid.uuid4().hex[:16]
            meta = params.get("_meta") or {}
            sys_prompt = ""
            try:
                sys_prompt = ((meta.get("doubao") or {}).get("systemPrompt") or "").strip()
            except Exception:
                sys_prompt = ""
            with self.lock:
                self.sessions[sid] = {
                    "cwd": params.get("cwd") or os.getcwd(),
                    "first": True,
                    "system_prompt": sys_prompt,
                    "cancelled": threading.Event(),
                }
            log("session/new -> %s (cwd=%s, systemPrompt=%d chars)"
                % (sid, params.get("cwd"), len(sys_prompt)))
            self.reply(rid, {"sessionId": sid, "configOptions": self.config_options()})
            return
        if method == "session/load":
            # Orca 会用已保存的 sessionId 重新打开会话；豆包侧无法真正恢复上下文，
            # 这里按同一 sessionId 接管，并在下一次 prompt 时新开豆包任务。
            sid = params.get("sessionId") or ("doubao-%s" % uuid.uuid4().hex[:16])
            meta = params.get("_meta") or {}
            try:
                sys_prompt = ((meta.get("doubao") or {}).get("systemPrompt") or "").strip()
            except Exception:
                sys_prompt = ""
            with self.lock:
                self.sessions[sid] = {
                    "cwd": params.get("cwd") or os.getcwd(),
                    "first": True,
                    "system_prompt": sys_prompt,
                    "cancelled": threading.Event(),
                }
            log("session/load -> %s (systemPrompt=%d chars)" % (sid, len(sys_prompt)))
            self.reply(rid, {"configOptions": self.config_options()})
            return
        if method in ("session/set_mode", "session/set_session_mode"):
            self.reply(rid, {})
            return
        if method == "session/set_model":
            model = params.get("modelId") or params.get("model") or params.get("value")
            if model:
                self.apply_config("model", model)
            self.reply(rid, {"configOptions": self.config_options()})
            return
        # Orca 会发 session/set_config_option（mode / 权限等），必须应答，
        # 且返回的 configOptions 里要有一条 id=该 configId 的项，其 currentValue 必须等于请求值，
        # 否则 Orca 会报 "Permission mode could not be confirmed" 并关掉会话。
        if method in ("session/set_config_option", "session/update_config", "session/config"):
            log("set_config_option: %r" % (params,))
            cfg_id = params.get("configId") or "mode"
            value = params.get("value")
            is_bool = params.get("type") == "boolean" or isinstance(value, bool)
            if cfg_id == "mode":
                if value in ("default", "fullAccess"):
                    self.mode = value
                self.reply(rid, {"configOptions": self.config_options()})
                return
            if cfg_id in ("model", "effort"):
                self.apply_config(cfg_id, value)
                self.reply(rid, {"configOptions": self.config_options()})
                return
            # 未知 configId：原样回显一条，避免 Orca 判死
            name = str(cfg_id)
            if is_bool:
                option = {"id": cfg_id, "name": name, "type": "boolean",
                          "currentValue": bool(value)}
            else:
                option = {"id": cfg_id, "name": name, "type": "select",
                          "currentValue": value if value is not None else "",
                          "options": [{"value": value, "name": str(value)}] if value is not None else []}
            self.reply(rid, {"configOptions": [option]})
            return
        if method == "session/cancel":
            sid = params.get("sessionId")
            with self.lock:
                sess = self.sessions.get(sid)
            if sess:
                sess["cancelled"].set()
            if rid is not None:
                self.reply(rid, {})
            return
        if method == "session/prompt":
            self.start_prompt(rid, params)
            return
        if rid is not None:
            # 未知但带 id 的方法：回一个空结果而不是报错，避免宿主把会话判死
            log("unknown method (replying {}): %s" % method)
            self.reply(rid, {})

    def start_prompt(self, rid, params):
        sid = params.get("sessionId")
        with self.lock:
            sess = self.sessions.get(sid)
        if not sess:
            self.reply(rid, error={"code": -32602, "message": "unknown sessionId"})
            return
        sess["cancelled"].clear()

        blocks = params.get("prompt") or []
        parts = []
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text":
                parts.append(b.get("text") or "")
            elif b.get("type") == "resource_link":
                parts.append("[文件] %s" % (b.get("uri") or ""))
            elif b.get("type") == "resource":
                res = b.get("resource") or {}
                if res.get("text"):
                    parts.append(res["text"])
        question = "\n".join(p for p in parts if p).strip()
        if not question:
            self.reply(rid, {"stopReason": "end_turn"})
            return

        first = sess["first"]
        sess["first"] = False
        sys_prompt = (sess.get("system_prompt") or "").strip()
        if first and sys_prompt:
            # 常驻设定可能有几万字（Orca 的 bot 框架提示），豆包输入框吃不下，截断到 3000 字
            if len(sys_prompt) > 3000:
                sys_prompt = sys_prompt[:3000] + "\n……（其余设定已省略）"
            question = "【以下是你在这个对话里的常驻设定，请严格遵守】\n%s\n\n【用户消息】\n%s" % (
                sys_prompt, question)
            sess["system_prompt"] = ""

        def worker():
            try:
                self.sync_model(sid)
            except Exception as e:
                log("sync_model failed: %r" % (e,))
            ok, answer, err = run_dbask(question, new_task=first,
                                       cancel_flag=sess["cancelled"])
            if err == "cancelled":
                self.reply(rid, {"stopReason": "cancelled"})
                return
            if not answer:
                self.notify("session/update", {
                    "sessionId": sid,
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "（豆包没有返回内容：%s）" % err},
                    },
                })
                self.reply(rid, {"stopReason": "end_turn"})
                return
            # 分片流回去，Orca 侧看起来像在逐段输出
            step = 400
            for i in range(0, len(answer), step):
                if sess["cancelled"].is_set():
                    self.reply(rid, {"stopReason": "cancelled"})
                    return
                self.notify("session/update", {
                    "sessionId": sid,
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": answer[i:i + step]},
                    },
                })
                time.sleep(0.02)
            self.reply(rid, {"stopReason": "end_turn"})

        threading.Thread(target=worker, daemon=True).start()

    def serve(self):
        # 注意：不能用 `for line in sys.stdin`——管道下它会预读缓冲，
        # 上一条消息处理完才吐下一条，表现为「发出去的 prompt 迟迟不响应」。
        # readline() 拿到完整一行就返回。
        log("serve start argv=%r" % (sys.argv,))
        while True:
            try:
                raw = sys.stdin.buffer.readline()
            except Exception as e:
                log("stdin read error: %r" % (e,))
                return
            if not raw:
                log("stdin EOF -> exit")
                return
            line = raw.decode("utf-8", errors="replace").strip()
            log("recv: %s" % line[:160])
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                log("bad json: %s" % line[:200])
                continue
            try:
                self.handle(msg)
            except Exception as e:
                log("handler error: %r" % (e,))
                if msg.get("id") is not None:
                    self.reply(msg["id"], error={"code": -32603, "message": repr(e)[:300]})


def main() -> int:
    argv = sys.argv[1:]
    if "--version" in argv or "-v" in argv:
        print(VERSION)
        return 0
    if "--help" in argv or "-h" in argv:
        print(__doc__)
        return 0
    if "--acp" in argv or "--acp-transport" in argv:
        AcpServer().serve()
        return 0
    # 一次性问一句
    question = " ".join(a for a in argv if not a.startswith("-")).strip()
    if not question:
        print("用法：python doubao_acp.py --acp | --version | \"问题\"")
        return 2
    ok, answer, err = run_dbask(question, new_task=False)
    if err:
        print(err)
        return 2
    print(answer)
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    sys.exit(main())
