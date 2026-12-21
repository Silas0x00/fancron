#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""本地预览：起一个假后端 + 真实前端，用于看界面渲染效果。仅开发期使用。"""
import json
import os
import random
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "package", "app", "ui")
sys.path.insert(0, os.path.join(ROOT, "package", "app", "server"))
import fancfg  # noqa: E402  （与真实后端共用同一套清洗与冲突校验）
PORT = int(os.environ.get("FANCRON_PREVIEW_PORT", "18099"))

# 挂载前缀。默认为根路径；带上真实网关前缀跑一次，能提前发现
# 「路径里带点导致静态资源取不到」这类问题 —— 包名改成带点的
# com.silasspace.fancron 之后，页面能开但 CSS/JS 全 404 是最典型的翻车方式。
BASE = sys.argv[1] if len(sys.argv) > 1 else ""
if BASE and not BASE.startswith("/"):
    BASE = "/" + BASE
BASE = BASE.rstrip("/")

NOW = time.time()
SAMPLES = []
for i in range(360):
    # 与真实后端一致：每 20 秒一个采样点，这里演示最近 2 小时
    t = NOW - (360 - i) * 20
    cpu = 38 + 6 * (i % 37) / 37 + random.uniform(-0.8, 0.8)
    mode = 1 if (i % 240) < 120 else 2
    SAMPLES.append({"t": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t)),
                     "cpu": round(cpu, 1), "gpu": 34.0, "mode": mode,
                     "thermal": "normal"})

#: 预览温度曲线的几种状态（用 FANCRON_PREVIEW_HISTORY 切，方便看占位效果）：
#: ok（默认）/ nosensor 传感器不可用 / empty 暂无记录 / single 只有一条 / fail 接口失败
HISTORY_MODE = os.environ.get("FANCRON_PREVIEW_HISTORY", "ok")
FAN_VALUE = os.environ.get("FANCRON_PREVIEW_FAN_RPM", "1260")
FAN_RPM = None if FAN_VALUE.lower() in ("", "none", "null") else int(FAN_VALUE)

STATE = {
    "ok": True,
    "state": {
        "now": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "mode": 2, "reason": "按计划", "rule_id": None,
        "rule_label": "没有时段覆盖，按均衡算", "thermal_state": "normal",
        "last_error": None, "last_change": "2026-10-28T20:30:35",
        "source": "schedule", "cpu": 42.4,
        "fan_rpm": FAN_RPM,
        "sysinfo_gear": 1,
        "next_switch_at": "22:00", "next_switch_to": "静音",
        "override_until": None,
    },
    "config": {
        "version": 3,
        "rules": [
            {"start": "22:00", "end": "08:00", "mode": 1},
        ],
    },
    "modes": {"1": "静音", "2": "均衡"},
}

# 与真实后端一致：switch.log 是追加写的，entries() 返回最旧在前
LOG_ENTRIES = [
    "2026-10-27 08:00:01  静音 → 均衡  按计划",
    "2026-10-27 20:31:10  均衡 → 静音  按计划",
    "2026-10-28 08:00:02  静音 → 均衡  按计划",
    "2026-10-28 20:30:35  均衡 → 静音  按计划",
]


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            payload = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            payload = body.encode()
        else:
            payload = body
        self.send_response(code)
        for header_name, header_value in (("Content-Type", ctype),
                                          ("Content-Length", str(len(payload)))):
            self.send_header(header_name, header_value)
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        path = self.path.split("?")[0]
        # 去掉挂载前缀后再路由，等价于网关把 /app/xxx/* 转给 app.sock 后的样子。
        if BASE:
            if path == BASE:
                path = "/"
            elif path.startswith(BASE + "/"):
                path = path[len(BASE):]
            else:
                return self._send(404, {"error": "not found"})
        if path in ("/", "/index.html"):
            html = open(os.path.join(UI, "index.html"), encoding="utf-8").read()
            return self._send(200, html.replace("__FC_BASE__", BASE + "/"), "text/html; charset=utf-8")
        if path == "/api/log":
            return self._send(200, {"ok": True, "entries": LOG_ENTRIES})
        if path == "/api/status":
            return self._send(200, STATE)
        if path == "/api/history":
            if HISTORY_MODE == "fail":
                return self._send(500, {"ok": False, "error": "模拟接口失败"})
            if HISTORY_MODE == "nosensor":
                return self._send(200, {"ok": True, "samples": [], "sensor": False})
            if HISTORY_MODE == "empty":
                return self._send(200, {"ok": True, "samples": [], "sensor": True})
            if HISTORY_MODE == "single":
                return self._send(200, {"ok": True, "samples": SAMPLES[:1], "sensor": True})
            return self._send(200, {"ok": True, "samples": SAMPLES, "sensor": True})
        if path == "/api/config":
            return self._send(200, STATE["config"])
        if path == "/app.js":
            return self._send(200, open(os.path.join(UI, "app.js"), encoding="utf-8").read(),
                              "application/javascript; charset=utf-8")
        if path == "/dial.js":
            return self._send(200, open(os.path.join(UI, "dial.js"), encoding="utf-8").read(),
                              "application/javascript; charset=utf-8")
        if path == "/style.css":
            return self._send(200, open(os.path.join(UI, "style.css"), encoding="utf-8").read(),
                              "text/css; charset=utf-8")
        if path.startswith("/images/"):
            p = os.path.join(UI, path.lstrip("/"))
            if os.path.isfile(p):
                return self._send(200, open(p, "rb").read(), "image/png")
        self._send(404, {"error": "not found"})

    def do_POST(self):
        path = self.path.split("?")[0]
        if BASE:
            if path.startswith(BASE + "/"):
                path = path[len(BASE):]
            else:
                return self._send(404, {"error": "not found"})
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except ValueError:
            body = {}

        if path == "/api/config":
            cleaned = fancfg.normalise(body)
            conflict = fancfg.describe_conflicts(cleaned["rules"])
            if conflict:
                return self._send(400, {"ok": False, "error": conflict})
            STATE["config"] = cleaned
            return self._send(200, {"ok": True, "config": STATE["config"]})
        if path == "/api/mode":
            mode = body.get("mode")
            if mode in (None, "auto", 0):
                STATE["state"]["override_until"] = None
                STATE["state"]["reason"] = "按计划"
                return self._send(200, {"ok": True, "mode": "auto"})
            STATE["state"]["mode"] = int(mode)
            STATE["state"]["override_until"] = STATE["state"]["next_switch_at"]
            STATE["state"]["reason"] = "手动设定"
            return self._send(200, {"ok": True, "mode": mode})
        if path == "/api/apply":
            return self._send(200, {"ok": True})
        self._send(404, {"error": "not found"})


ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
