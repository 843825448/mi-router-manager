# -*- coding: utf-8 -*-
"""
小米路由管家 —— 本地面板服务
==================================

把小米路由器的管理接口包成一套干净的 JSON API，前端是单文件面板。
不依赖第三方库，python3 直接跑。

启动：
    python panel.py                       # 默认 192.168.31.1
    python panel.py 192.168.1.1 8900      # 指定路由器和端口

环境变量：
    MI_HOST    路由器地址
    MI_PORT    面板端口
    MI_BIND    绑地址，0.0.0.0 可让手机访问（会自动启用访问码）
    MI_TOKEN   访问码
"""
import json
import os
import socket
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import compat
from miwifi import (MiWiFiAuthError, MiWiFiClient, MiWiFiConnectionError,
                    reachable)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
HOST = os.environ.get("MI_HOST", "192.168.31.1")
PORT = int(os.environ.get("MI_PORT", "8900"))
BIND = os.environ.get("MI_BIND", "127.0.0.1")
PWA_TOKEN = os.environ.get("MI_TOKEN", "")

if not PWA_TOKEN and BIND not in ("127.0.0.1", "localhost"):
    import secrets
    PWA_TOKEN = secrets.token_hex(3)

# 全局客户端与登录态
S = {"client": None, "pwd": None, "error": None, "logged": False,
     "at": 0, "compat": None}
LOCK = threading.RLock()


def client():
    with LOCK:
        if S["client"] is None:
            S["client"] = MiWiFiClient(host=HOST)
        return S["client"]


def ensure_logged():
    """确保已登录。返回 (是否成功, 错误信息)。"""
    with LOCK:
        c = client()
        if S["logged"] and c._stok:
            return True, None
        if not S["pwd"]:
            return False, "尚未提供管理密码"
        try:
            c.login(force=True)
            S["logged"] = True
            S["error"] = None
            S["at"] = time.time()
            # 登录成功就顺手做一次兼容层探测
            try:
                S["compat"] = compat.probe(c)
            except Exception:
                pass
            return True, None
        except MiWiFiAuthError as e:
            S["logged"] = False
            S["error"] = str(e)
            return False, str(e)
        except MiWiFiConnectionError as e:
            S["logged"] = False
            S["error"] = str(e)
            return False, str(e)


def relogin(password):
    """用新密码强制重新登录。

    登录接口必须走这条路，不能复用旧会话 ——
    否则带着有效 stok 时，任何密码都会被判为「登录成功」。
    """
    with LOCK:
        c = client()
        c.password = password
        S["pwd"] = password
        try:
            c.login(force=True)
            S["logged"] = True
            S["error"] = None
            S["at"] = time.time()
            try:
                S["compat"] = compat.probe(c)
            except Exception:
                pass
            return True, None
        except (MiWiFiAuthError, MiWiFiConnectionError) as e:
            S["logged"] = False
            S["error"] = str(e)
            return False, str(e)


# ---------------------------------------------------------------- 数据整理

def _num(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return default


def _float(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def read_overview():
    """概览：机型、固件、WAN 速率、CPU 内存、在线数。"""
    c = client()
    out = {"state": c.state(), "time": time.strftime("%H:%M:%S")}

    st = c.get_status() or {}
    wan = st.get("wan") or {}
    count = st.get("count") or {}
    cpu = st.get("cpu") or {}
    mem = st.get("mem") or {}

    out["wan"] = {
        "downspeed": _num(wan.get("downspeed")),
        "upspeed": _num(wan.get("upspeed")),
        "download": _num(wan.get("download")),
        "upload": _num(wan.get("upload")),
    }
    out["cpu"] = {"load": _float(cpu.get("load")), "core": _num(cpu.get("core")),
                  "hz": cpu.get("hz", "")}
    out["mem"] = {"usage": _float(mem.get("usage")), "total": mem.get("total", "")}
    out["count"] = {"online": _num(count.get("online")), "all": _num(count.get("all"))}
    out["online"] = out["count"]["online"]
    return out


def read_devices():
    """终端列表，附带每台的实时速率与连接方式。"""
    c = client()
    data = c.get_device_list() or {}
    raw = data.get("list") or data.get("dev") or []
    if isinstance(raw, dict):
        flat = []
        for v in raw.values():
            flat.extend(v if isinstance(v, list) else [v])
        raw = flat

    devs = []
    for d in raw:
        if not isinstance(d, dict):
            continue
        stats = d.get("statistics") or {}
        if not isinstance(stats, dict):
            stats = {}
        # 接入方式：新固件有 connectionType（1=2.4G 2=5G 4=有线），旧固件看 type
        ctype = d.get("connectionType")
        conn = "未知"
        if ctype == 1:
            conn = "2.4G"
        elif ctype == 2:
            conn = "5G"
        elif ctype == 4:
            conn = "有线"
        elif d.get("type") == "line":
            conn = "有线"
        elif d.get("type") == "wifi":
            conn = "无线"

        devs.append({
            "mac": (d.get("mac") or "").upper(),
            "name": d.get("devname") or d.get("name") or d.get("hostname")
                    or (d.get("mac") or "").upper(),
            "ip": d.get("ip") or stats.get("ip") or "",
            "online": _num(d.get("online")),
            "conn": conn,
            "channel": _num(d.get("channel")),
            "signal": _num(d.get("signal")),
            "oui": d.get("oui") or "",
            "isap": _num(d.get("isap")),
            "downspeed": _num(d.get("downspeed") or stats.get("downspeed")),
            "upspeed": _num(d.get("upspeed") or stats.get("upspeed")),
            "download": _num(d.get("download") or stats.get("download")),
            "upload": _num(d.get("upload") or stats.get("upload")),
            "maxdownspeed": _num(d.get("maxdownloadspeed") or stats.get("maxdownloadspeed")),
            "maxupspeed": _num(d.get("maxuploadspeed") or stats.get("maxuploadspeed")),
            "online_time": _num(stats.get("online")),
        })

    devs.sort(key=lambda x: (not x["online"], -x["downspeed"]))
    return {"devs": devs, "count": data.get("count") or {},
            "router_mac": data.get("mac") or ""}


def read_wifi():
    """WiFi 各频段配置。"""
    c = client()
    data = c.get_wifi_detail() or {}
    lst = data.get("list") or data.get("wifi") or []
    if isinstance(lst, dict):
        lst = list(lst.values())

    bands = []
    for w in lst:
        if not isinstance(w, dict):
            continue
        bands.append({
            "index": _num(w.get("index") or w.get("id"), 1),
            "name": w.get("name") or "",
            "ssid": w.get("ssid") or "",
            "encryption": w.get("encryption") or "",
            "password": w.get("password") or "",
            "hidden": _num(w.get("hidden")),
            "status": _num(w.get("status")),
            "channel": w.get("channel") if not isinstance(w.get("channel"), dict) else
                       (w.get("channel") or {}).get("channel"),
            "bandwidth": _num(w.get("bandwidth")),
            "txpwr": w.get("txpwr") or "",
            "ifname": w.get("ifname") or "",
        })
    return {"bands": bands}


def read_ports():
    """网口与 WAN 状态。"""
    c = client()
    data = c.get_lan_wan() or {}
    lst = data.get("list") or []
    ports = []
    for p in lst:
        if not isinstance(p, dict):
            continue
        ports.append({
            "name": p.get("name") or p.get("devname") or "",
            "devname": p.get("devname") or "",
            "type": p.get("type") or "",
            "speed": _num(p.get("speed")),
            "link": _num(p.get("link")),
        })
    return {
        "ports": ports,
        "wan": {
            "downspeed": _num(data.get("downspeed")),
            "upspeed": _num(data.get("upspeed")),
            "download": _num(data.get("download")),
            "upload": _num(data.get("upload")),
        },
    }


def read_update():
    """固件更新检查。"""
    c = client()
    data = c.check_update() or {}
    return {
        "needUpdate": _num(data.get("needUpdate")),
        "version": data.get("version") or "",
        "changeLog": data.get("changeLog") or "",
    }


# ---------------------------------------------------------------- 写操作

def write_wifi(body):
    """改 WiFi 配置。body: {index, ssid, password, encryption}"""
    c = client()
    index = _num(body.get("index"), 1)
    kwargs = {}
    for k_src, k_dst in (("ssid", "ssid"), ("password", "password"),
                         ("encryption", "encryption")):
        if body.get(k_src) not in (None, ""):
            kwargs[k_dst] = body[k_src]
    if not kwargs:
        return {"ok": False, "msg": "没有要修改的内容"}
    res = c.set_wifi(index, **kwargs) or {}
    return {"ok": res.get("code") == 0, "msg": res.get("msg", ""), "raw": res}


def write_wifi_switch(up):
    c = client()
    res = c.set_wifi_switch(up) or {}
    return {"ok": res.get("code") == 0, "msg": res.get("msg", "")}


def write_reboot():
    c = client()
    res = c.reboot() or {}
    return {"ok": res.get("code") == 0, "msg": res.get("msg", "")}


# ---------------------------------------------------------------- HTTP

def _lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("223.5.5.5", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return ""


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "MiPanel/1.0"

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
        self._send(status, json.dumps(obj, ensure_ascii=False),
                   "application/json; charset=utf-8")

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    def _authed(self):
        """局域网访问时校验访问码。"""
        if not PWA_TOKEN:
            return True
        parsed = urllib.parse.urlparse(self.path)
        tok = urllib.parse.parse_qs(parsed.query).get("t", [""])[0]
        if tok == PWA_TOKEN:
            return True
        hdr = self.headers.get("X-Panel-Token") or ""
        return hdr == PWA_TOKEN

    def _handle(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        # 前端页面
        if path in ("/", "/index.html"):
            try:
                with open(os.path.join(BASE_DIR, "panel.html"), "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            except Exception:
                self._send(200, "<h1>panel.html 未找到</h1>", "text/html; charset=utf-8")
            return

        if not self._authed():
            self._json({"ok": False, "msg": "访问码错误"}, 403)
            return

        # ---- 状态 ----
        if path == "/api/state":
            c = client()
            self._json({
                "ok": True,
                "host": HOST,
                "logged": S["logged"],
                "error": S["error"],
                "reachable": reachable(HOST),
                "token_required": bool(PWA_TOKEN),
                "client": c.state(),
            })
            return

        if path == "/api/login" and self.command == "POST":
            body = self._body()
            pwd = body.get("password") or ""
            ok, err = relogin(pwd)
            self._json({"ok": ok, "msg": err or "登录成功",
                        "client": client().state()})
            return

        if path == "/api/logout" and self.command == "POST":
            with LOCK:
                try:
                    client().logout()
                except Exception:
                    pass
                S["logged"] = False
            self._json({"ok": True})
            return

        # ---- 读 ----
        if path == "/api/overview":
            ok, err = ensure_logged()
            if not ok:
                self._json({"ok": False, "msg": err}, 401)
                return
            try:
                self._json({"ok": True, "data": read_overview()})
            except Exception as e:
                self._json({"ok": False, "msg": str(e)}, 500)
            return

        if path == "/api/devices":
            ok, err = ensure_logged()
            if not ok:
                self._json({"ok": False, "msg": err}, 401)
                return
            try:
                self._json({"ok": True, "data": read_devices()})
            except Exception as e:
                self._json({"ok": False, "msg": str(e)}, 500)
            return

        if path == "/api/wifi":
            ok, err = ensure_logged()
            if not ok:
                self._json({"ok": False, "msg": err}, 401)
                return
            try:
                self._json({"ok": True, "data": read_wifi()})
            except Exception as e:
                self._json({"ok": False, "msg": str(e)}, 500)
            return

        if path == "/api/ports":
            ok, err = ensure_logged()
            if not ok:
                self._json({"ok": False, "msg": err}, 401)
                return
            try:
                self._json({"ok": True, "data": read_ports()})
            except Exception as e:
                self._json({"ok": False, "msg": str(e)}, 500)
            return

        if path == "/api/update":
            ok, err = ensure_logged()
            if not ok:
                self._json({"ok": False, "msg": err}, 401)
                return
            try:
                self._json({"ok": True, "data": read_update()})
            except Exception as e:
                self._json({"ok": False, "msg": str(e)}, 500)
            return

        # ---- 兼容层 ----
        if path == "/api/compat":
            ok, err = ensure_logged()
            if not ok:
                self._json({"ok": False, "msg": err}, 401)
                return
            # POST 带 {"redetect":true} 表示强制重新探测
            redetect = False
            if self.command == "POST":
                redetect = bool(self._body().get("redetect"))
            try:
                S["compat"] = compat.probe(client(), redetect=redetect)
                self._json({"ok": True, "data": S["compat"]})
            except Exception as e:
                self._json({"ok": False, "msg": str(e)}, 500)
            return

        # ---- 写 ----
        if path == "/api/wifi/set" and self.command == "POST":
            ok, err = ensure_logged()
            if not ok:
                self._json({"ok": False, "msg": err}, 401)
                return
            try:
                self._json(write_wifi(self._body()))
            except Exception as e:
                self._json({"ok": False, "msg": str(e)}, 500)
            return

        if path == "/api/wifi/switch" and self.command == "POST":
            body = self._body()
            self._json(write_wifi_switch(bool(body.get("up", True))))
            return

        if path == "/api/reboot" and self.command == "POST":
            ok, err = ensure_logged()
            if not ok:
                self._json({"ok": False, "msg": err}, 401)
                return
            self._json(write_reboot())
            return

        self._json({"ok": False, "msg": "未知接口 %s" % path}, 404)

    do_GET = _handle
    do_POST = _handle


def main():
    global HOST, PORT
    if len(sys.argv) > 1:
        HOST = sys.argv[1]
    if len(sys.argv) > 2:
        PORT = int(sys.argv[2])

    print("=" * 62)
    print(" 小米路由管家 —— 本地面板")
    print(" 面板地址: http://127.0.0.1:%d/" % PORT)
    print(" 目标路由: %s" % HOST)
    if not reachable(HOST):
        print(" ⚠ 连不上 %s，请确认在同一局域网且地址正确" % HOST)
    if PWA_TOKEN:
        ip = _lan_ip() or "0.0.0.0"
        print(" 局域网访问: http://%s:%d/?t=%s" % (ip, PORT, PWA_TOKEN))
    print("=" * 62)
    srv = ThreadingHTTPServer((BIND, PORT), Handler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
