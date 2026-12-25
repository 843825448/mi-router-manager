# -*- coding: utf-8 -*-
"""
小米路由抓包代理 / MiWiFi Router Lab
====================================

把路由器的 Web 后台代理到本机，方便在电脑上正常登录使用，
同时把每一条请求记录下来 —— 这些记录就是后续补适配的接口依据。

用法
----
    python server.py                       # 默认 192.168.31.1
    python server.py 192.168.1.1 8899      # 指定路由器和端口

然后浏览器打开 http://127.0.0.1:8899/__ui 登录，
后台 http://127.0.0.1:8899/__log 看请求流水。

只监听 127.0.0.1，不对外网开放，不上传任何数据。
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(BASE_DIR, "logs")
os.makedirs(LOG_DIR, exist_ok=True)
LOG_FILE = os.path.join(LOG_DIR, "requests.jsonl")

LISTEN_PORT = 8899
STATE = {"host": "192.168.31.1", "port": 80}

LOG = []
LOCK = threading.Lock()
SEQ = [0]

# 登录后自动抓一遍的关键接口，抓完存成原始响应
SNAP_TAGS = [
    ("/api/xqsystem/init_info", "设备信息"),
    ("/api/misystem/status", "实时状态"),
    ("/api/misystem/device_list", "终端列表"),
    ("/api/xqsystem/device_list", "终端列表(旧)"),
    ("/api/misystem/newstatus", "扩展状态"),
    ("/api/xqsystem/status", "系统状态"),
    ("/api/xqnetwork/wifi_detail_all", "无线配置"),
    ("/api/xqnetwork/wifi_detail", "无线配置(单频)"),
    ("/api/xqsystem/lan_wan", "网口状态"),
    ("/api/xqnetwork/wan_info", "WAN 信息"),
    ("/api/xqnetwork/pppoe_status", "PPPoE 状态"),
    ("/api/misystem/topo_graph", "组网拓扑"),
]

REQ_DROP = {"host", "connection", "accept-encoding", "content-length",
            "transfer-encoding", "proxy-connection", "upgrade", "keep-alive"}
RESP_DROP = {"connection", "transfer-encoding", "content-encoding",
             "content-length", "keep-alive", "content-security-policy",
             "x-frame-options", "strict-transport-security"}


def base_url():
    return "http://%s%s" % (STATE["host"], "" if STATE["port"] == 80 else ":%d" % STATE["port"])


def netloc():
    return STATE["host"] if STATE["port"] == 80 else "%s:%d" % (STATE["host"], STATE["port"])


def rewrite_urls(text):
    """把指向路由器的绝对地址改写成本地相对地址，保证流量继续走代理。"""
    for host in {STATE["host"], netloc(), base_url()}:
        text = text.replace("http://" + host, "")
        text = text.replace("https://" + host, "")
    return text


def record(entry):
    with LOCK:
        SEQ[0] += 1
        entry["id"] = SEQ[0]
        LOG.append(entry)
        if len(LOG) > 800:
            del LOG[:200]
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def forward(method, path, headers, body, timeout=25):
    """转发到路由器。返回 (status, headers列表, body字节, 耗时ms)。"""
    url = base_url() + path
    req = urllib.request.Request(url, data=body if body else None, method=method)
    for k, v in headers.items():
        if k.lower() in REQ_DROP:
            continue
        if k.lower() in ("referer", "origin"):
            v = rewrite_urls(v) or base_url()
            if v.startswith("/"):
                v = base_url() + v
        req.add_header(k, v)
    req.add_header("Accept-Encoding", "identity")

    started = time.time()
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
        status, rhdrs, raw = resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as e:
        status, rhdrs, raw = e.code, e.headers, e.read()
    except Exception as e:
        return 0, [], ("UPSTREAM_ERROR: %s" % e).encode("utf-8"), int((time.time() - started) * 1000)

    ctype = (rhdrs.get("Content-Type") or "").lower()
    if ("text/html" in ctype or "javascript" in ctype or "json" in ctype) and raw:
        try:
            text = raw.decode("utf-8", "replace")
            new = rewrite_urls(text)
            if new != text:
                raw = new.encode("utf-8")
        except Exception:
            pass

    out = []
    for k, v in rhdrs.items():
        if k.lower() in RESP_DROP:
            continue
        if k.lower() == "location":
            v = rewrite_urls(v) or v
        out.append((k, v))

    return status, out, raw, int((time.time() - started) * 1000)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "MiWiFiLab/1.0"

    def log_message(self, fmt, *args):
        pass

    def _send(self, status, body, ctype="text/plain; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or []):
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, status=200):
        self._send(status, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

    def _handle(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = ("?" + parsed.query) if parsed.query else ""
        full_path = path + query

        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""

        # ---- 面板自身的接口 ----
        if path == "/__ui":
            ui = os.path.join(BASE_DIR, "ui.html")
            try:
                with open(ui, "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            except Exception:
                self._send(200, "<h1>ui.html 未找到</h1>", "text/html; charset=utf-8")
            return

        if path == "/__state":
            self._json(STATE)
            return

        if path == "/__target" and self.command == "POST":
            try:
                data = json.loads(body.decode("utf-8") or "{}")
                host = (data.get("host") or "").strip()
                host = re.sub(r"^https?://", "", host).split("/")[0]
                if ":" in host:
                    host, p = host.rsplit(":", 1)
                    data["port"] = int(p)
                STATE["host"] = host or STATE["host"]
                STATE["port"] = int(data.get("port") or STATE["port"])
                self._json({"ok": True, "state": STATE})
            except Exception as e:
                self._json({"ok": False, "error": str(e)}, 400)
            return

        if path == "/__log":
            since = int(parsed.query.split("=")[-1]) if "since=" in parsed.query else 0
            with LOCK:
                items = [x for x in LOG if x["id"] > since]
            self._json({"items": items, "last": SEQ[0], "total": len(LOG)})
            return

        if path == "/__clear":
            with LOCK:
                LOG.clear()
            open(LOG_FILE, "w", encoding="utf-8").close()
            self._json({"ok": True})
            return

        # ---- 其余全部代理到路由器 ----
        hdrs = {k: v for k, v in self.headers.items()}
        status, rhdrs, raw, ms = forward(self.command, full_path, hdrs, body)

        ctype = "application/octet-stream"
        for k, v in rhdrs:
            if k.lower() == "content-type":
                ctype = v
                break

        entry = {
            "t": time.strftime("%H:%M:%S"),
            "method": self.command,
            "path": full_path,
            "status": status,
            "ctype": ctype,
            "ms": ms,
            "size": len(raw),
            "req": body[:300].decode("utf-8", "replace") if body else "",
            "resp": raw[:400].decode("utf-8", "replace") if raw else "",
        }
        record(entry)

        # 写操作单独存一份完整记录，用来核对参数名和 stok 用法
        if self.command == "POST" and "api/" in full_path:
            try:
                with open(os.path.join(LOG_DIR, "capture.jsonl"), "a", encoding="utf-8") as f:
                    f.write(json.dumps({
                        "t": time.strftime("%H:%M:%S"),
                        "path": full_path,
                        "status": status,
                        "req_headers": hdrs,
                        "req_body": body.decode("utf-8", "replace"),
                        "resp": raw[:2000].decode("utf-8", "replace"),
                    }, ensure_ascii=False) + "\n")
            except Exception:
                pass

        self._send(status or 502, raw, ctype, rhdrs)

    do_GET = _handle
    do_POST = _handle
    do_PUT = _handle
    do_DELETE = _handle
    do_HEAD = _handle


def main():
    import sys
    if len(sys.argv) > 1:
        STATE["host"] = sys.argv[1]
    port = int(sys.argv[2]) if len(sys.argv) > 2 else LISTEN_PORT
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print("=" * 58)
    print(" 小米路由抓包代理已启动")
    print(" 面板地址: http://127.0.0.1:%d/__ui" % port)
    print(" 当前目标: %s" % base_url())
    print(" 日志文件: %s" % LOG_FILE)
    print(" 关闭窗口即停止。")
    print("=" * 58)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
