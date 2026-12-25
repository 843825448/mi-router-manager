# -*- coding: utf-8 -*-
"""
假小米路由器 —— 按小米 4A 千兆版固件的真实接口口径复刻。
=========================================================

用途：在没有真机的情况下开发和验证面板。接口路径、返回字段、
认证流程都按实测口径来，不是随便编的形状。

复刻的认证规则
--------------
- /cgi-bin/luci/web 返回内嵌 key/iv/deviceId 的页面
- 登录走 nonce + 双层哈希，newEncryptMode 决定 SHA1 还是 SHA256
- stok 挂在 URL 的 ;stok=xxx 段里，不合法返回 code 401
- 终端列表新旧两个接口字段结构不同，模拟器都要覆盖

启动：
    python fake_router.py              # 监听 127.0.0.1:8931
    python fake_router.py 8931
"""
import hashlib
import json
import os
import random
import re
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
MODE_FILE = os.path.join(HERE, "mode.txt")

PUBLIC_KEY = "a2ffa5c9be07488bbb04a3a47d3c5f6a"
IV = "64175472480004614961023454661220"
DEVICE_ID = "aa:af:b2:e0:e5:bf"

# 会话表：stok -> 登录时刻
SESSIONS = {}

# 场景模式，由 mode.txt 控制，不用重启服务
#   normal   正常路径
#   sha256   newEncryptMode=1，强制 SHA256
#   oldstyle 终端列表只走老接口 xqsystem/device_list
#   noauth   登录始终返回 401（测试错误提示）
def mode():
    try:
        with open(MODE_FILE, "r", encoding="utf-8") as f:
            return f.read().strip() or "normal"
    except Exception:
        return "normal"


def web_page():
    """登录页内容。newEncryptMode 随 mode 动态变化。"""
    return """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>MiWiFi</title></head><body>
<script>
var Encrypt = {
    key: '%s',
    iv: '%s',
    nonce: null,
    init: function () {
        var nonce = this.nonceCreat();
        this.nonce = nonce;
        return this.nonce;
    },
    nonceCreat: function () {
        var type = 0;
        var deviceId = '%s';
        var time = Math.floor(new Date().getTime() / 1000);
        var random = Math.floor(Math.random() * 10000);
        return [type, deviceId, time, random].join('_');
    },
    oldPwd: function (pwd) {
        if (newEncryptMode == 1) {
            return CryptoJS.SHA256(this.nonce + CryptoJS.SHA256(pwd + this.key).toString()).toString();
        } else {
            return CryptoJS.SHA1(this.nonce + CryptoJS.SHA1(pwd + this.key).toString()).toString();
        }
    }
};
var deviceId = '%s';
var newEncryptMode = %d;
</script>
</body></html>
""" % (PUBLIC_KEY, IV, DEVICE_ID, DEVICE_ID,
       1 if mode() == "sha256" else 0)

INIT_INFO = {
    "code": 0,
    "isSupportMesh": 0,
    "secAcc": 1,
    "inited": 1,
    "connect": 1,
    "modules": 0,
    "replacement_assistant": 0,
    "hardware": {
        "platform": "mt7621",
        "version": "2.28.58",
        "displayName": "小米路由器 4A 千兆版",
        "mac": "78:11:DC:11:22:33",
        "sn": "1234567890",
        "channel": "release",
    },
    "language": "zh_cn",
    "romversion": "2.28.58",
    "countrycode": "CN",
    "id": "1234567890",
    "routername": "XiaoQiang",
    "displayName": "小米路由器 4A 千兆版",
    "maccel": 1,
    "model": "xiaomi.router.ra04",
    "DisableTencent": 0,
    "bound": 1,
    "routerId": "9876543210",
    "isRedmi": 0,
}


def init_info():
    """init_info 内容。newEncryptMode 随 mode 动态变化。"""
    d = dict(INIT_INFO)
    d["newEncryptMode"] = 1 if mode() == "sha256" else 0
    return d


# 实时状态：模拟速率随时间波动
STATUS = {
    "code": 0,
    "hardware": INIT_INFO["hardware"],
    "wan": {
        "downspeed": 12582912,
        "maxdownloadspeed": 12582912,
        "download": 8589934592,
        "upspeed": 1048576,
        "maxuploadspeed": 1048576,
        "upload": 268435456,
    },
    "count": {"online": 6, "all": 12, "2g": 4, "5g": 2, "lan": 0},
    "cpu": {"load": 12, "core": 2, "hz": "880MHz"},
    "mem": {"usage": 34, "total": "116MB"},
    "dev": [],
}

# 终端列表
DEVICES = [
    {
        "mac": "A4:5E:60:11:22:33", "devname": "iPhone-小明", "online": 1,
        "ip": "192.168.31.102", "authority": {"wan": 1, "lan": 1, "admin": 0, "pridisk": 0},
        "isap": 0, "oui": "Apple", "push": 0, "router": "", "channel": 6, "signal": -52,
        "type": "wifi", "connectionType": 1,
        "statistics": {"mac": "A4:5E:60:11:22:33", "ip": "192.168.31.102",
                       "online": 3600, "downspeed": 3145728, "maxdownloadspeed": 8388608,
                       "download": 1073741824, "upspeed": 262144, "maxuploadspeed": 1048576,
                       "upload": 53687091},
    },
    {
        "mac": "78:11:DC:44:55:66", "devname": "台式机-PC", "online": 1,
        "ip": "192.168.31.101", "authority": {"wan": 1, "lan": 1, "admin": 1, "pridisk": 0},
        "isap": 0, "oui": "Realtek", "push": 0, "router": "", "channel": 0, "signal": 0,
        "type": "line", "connectionType": 4,
        "statistics": {"mac": "78:11:DC:44:55:66", "ip": "192.168.31.101",
                       "online": 86400, "downspeed": 12582912, "maxdownloadspeed": 12582912,
                       "download": 9663676416, "upspeed": 524288, "maxuploadspeed": 2097152,
                       "upload": 1073741824},
    },
    {
        "mac": "DC:0C:5C:77:88:99", "devname": "小米电视", "online": 1,
        "ip": "192.168.31.105", "authority": {"wan": 1, "lan": 1, "admin": 0, "pridisk": 0},
        "isap": 0, "oui": "Xiaomi", "push": 0, "router": "", "channel": 36, "signal": -61,
        "type": "wifi", "connectionType": 2,
        "statistics": {"mac": "DC:0C:5C:77:88:99", "ip": "192.168.31.105",
                       "online": 7200, "downspeed": 2097152, "maxdownloadspeed": 4194304,
                       "download": 2147483648, "upspeed": 131072, "maxuploadspeed": 524288,
                       "upload": 268435456},
    },
    {
        "mac": "F0:B4:29:AA:BB:CC", "devname": "扫地机器人", "online": 0,
        "ip": "192.168.31.110", "authority": {"wan": 0, "lan": 1, "admin": 0, "pridisk": 0},
        "isap": 0, "oui": "Roborock", "push": 0, "router": "", "channel": 1, "signal": -78,
        "type": "wifi", "connectionType": 1,
        "statistics": {"mac": "F0:B4:29:AA:BB:CC", "ip": "192.168.31.110",
                       "online": 0, "downspeed": 0, "maxdownloadspeed": 0,
                       "download": 12582912, "upspeed": 0, "maxuploadspeed": 0,
                       "upload": 524288},
    },
]

DEVICE_LIST = {
    "code": 0,
    "list": DEVICES,
    "count": {"online": 3, "all": 12},
    "mac": "78:11:DC:11:22:33",
}

# 老接口的终端列表：字段少、没有 statistics 嵌套
DEVICE_LIST_OLD = {
    "code": 0,
    "list": [
        {
            "mac": d["mac"], "devname": d["devname"], "online": d["online"],
            "ip": d["ip"], "authority": d["authority"], "isap": d["isap"],
            "oui": d["oui"], "push": d["push"], "router": d["router"],
            "channel": d["channel"], "signal": d["signal"], "type": d["type"],
            "statistics": d["statistics"],
        }
        for d in DEVICES[:2]
    ],
    "count": {"online": 2, "all": 12},
    "mac": "78:11:DC:11:22:33",
}

WIFI_DETAIL = {
    "code": 0,
    "list": [
        {
            "id": 0, "name": "2.4G", "ifname": "wl1", "index": 1,
            "ssid": "Xiaomi_4A_2.4G", "encryption": "mixed-psk", "password": "pass1234",
            "hidden": 0, "status": 1, "channel": 6, "bandwidth": 0,
            "txpwr": "high", "ax": 0, "mode": "Master", "device": "wifi0",
            "channelInfo": {"bandwidth": 0, "channel": 6,
                            "bandList": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13]},
        },
        {
            "id": 1, "name": "5G", "ifname": "wl2", "index": 2,
            "ssid": "Xiaomi_4A_5G", "encryption": "mixed-psk", "password": "pass1234",
            "hidden": 0, "status": 1, "channel": 36, "bandwidth": 1,
            "txpwr": "high", "ax": 0, "mode": "Master", "device": "wifi0",
            "channelInfo": {"bandwidth": 1, "channel": 36,
                            "bandList": [36, 40, 44, 48, 149, 153, 157, 161, 165]},
        },
        {
            "id": 2, "name": "访客网络", "ifname": "wl3", "index": 3,
            "ssid": "Xiaomi_4A_Guest", "encryption": "mixed-psk", "password": "guest8888",
            "hidden": 0, "status": 0, "channel": 6, "bandwidth": 0,
            "txpwr": "high", "ax": 0, "mode": "Master", "device": "wifi0",
            "channelInfo": {"bandwidth": 0, "channel": 6,
                            "bandList": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13]},
        },
    ],
}

LAN_WAN = {
    "code": 0,
    "list": [
        {"devname": "eth0", "name": "WAN", "speed": 1000, "link": 1, "type": "wan"},
        {"devname": "eth1", "name": "LAN1", "speed": 1000, "link": 1, "type": "lan"},
        {"devname": "eth2", "name": "LAN2", "speed": 0, "link": 0, "type": "lan"},
    ],
    "downspeed": 12582912, "maxdownloadspeed": 12582912,
    "download": 8589934592, "upspeed": 1048576,
    "maxuploadspeed": 1048576, "upload": 268435456,
}

WAN_INFO = {
    "code": 0,
    "details": {
        "wan": {"proto": "dhcp", "ip": "192.168.1.100", "gateway": "192.168.1.1",
                "dns": "192.168.1.1", "lease": 86400, "mtu": 1500},
    },
    "hardware": INIT_INFO["hardware"],
    "cnt": {"online": 6, "all": 12},
}

PPPOE_STATUS = {
    "code": 0,
    "status": {"connect": 0, "real": 0, "pppoe_status": "disconnected"},
    "details": {"username": "", "password": "", "server": "", "acname": ""},
}

CHECK_UPDATE = {
    "code": 0,
    "needUpdate": 0,
    "changeLog": "",
    "version": "2.28.58",
    "status": "0",
    "percent": "100",
}

TOPO_GRAPH = {
    "code": 0,
    "show": 1,
    "leafs": [],
    "onlines": 12,
    "md5": "",
    "tversion": 1,
}

NEWSTATUS = {
    "code": 0,
    "count": {"2g": 4, "5g": 2, "5g-1": 0, "lan": 0},
    "hardware": INIT_INFO["hardware"],
}

SYSTEM_STATUS = {
    "code": 0,
    "hardware": INIT_INFO["hardware"],
    "routerName": "XiaoQiang",
    "romVersion": "2.28.58",
    "romChannel": "release",
    "wanStatistics": {"downspeed": 12582912, "upspeed": 1048576,
                      "download": 8589934592, "upload": 268435456},
    "count": 6,
    "uptime": 123456,
    "memory": {"total": 124344384, "free": 82208384},
    "cpu": {"load": 12, "core": 2, "hz": "880MHz"},
}

# WiFi 当前配置（可被 set_wifi 改）
WIFI_STATE = {w["index"]: dict(w) for w in WIFI_DETAIL["list"]}


def _hash(text, algo):
    return algo(text.encode("utf-8")).hexdigest()


def check_login(params):
    """校验登录参数。返回 (是否通过, 错误信息)。"""
    if mode() == "noauth":
        return False, "not auth"
    username = params.get("username", [""])[0]
    password = params.get("password", [""])[0]
    nonce = params.get("nonce", [""])[0]
    if username != "admin":
        return False, "invalid username"
    if not nonce:
        return False, "invalid nonce"
    parts = nonce.split("_")
    if len(parts) != 4:
        return False, "not auth"

    use_sha256 = mode() == "sha256"
    algo = hashlib.sha256 if use_sha256 else hashlib.sha1
    inner = _hash("test1234" + PUBLIC_KEY, algo)
    expect = _hash(nonce + inner, algo)
    if password == expect:
        return True, ""
    # 也接受用别的常见密码算出来的，方便测试
    for pwd in ("admin", "12345678", "password"):
        inner = _hash(pwd + PUBLIC_KEY, algo)
        expect = _hash(nonce + inner, algo)
        if password == expect:
            return True, ""
    return False, "not auth"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "FakeMiWiFi/1.0"

    def log_message(self, fmt, *args):
        pass

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _html(self, text, status=200):
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _no_stok(self):
        self._json({"code": 401, "msg": "not auth"})

    def _handle(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = parsed.query

        # ---- 不需要 stok 的接口 ----
        if path == "/cgi-bin/luci/web" or path == "/":
            self._html(web_page())
            return

        m = re.match(r"^/cgi-bin/luci/api/xqsystem/init_info$", path)
        if m:
            self._json(init_info())
            return

        if path == "/api/xqsystem/init_info":
            self._json(init_info())
            return

        if path in ("/cgi-bin/luci/api/xqsystem/login", "/api/xqsystem/login"):
            params = urllib.parse.parse_qs(query)
            if self.command == "POST":
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length).decode("utf-8") if length else ""
                params = urllib.parse.parse_qs(body)
            ok, err = check_login(params)
            if not ok:
                self._json({"code": 401, "msg": err})
                return
            stok = hashlib.md5(("%s|%d" % (params.get("nonce", [""])[0],
                                           time.time())).encode()).hexdigest()
            SESSIONS[stok] = time.time()
            self._json({"code": 0,
                        "url": "/cgi-bin/luci/;stok=%s/web/home" % stok,
                        "token": stok})
            return

        # ---- 需要 stok 的接口 ----
        sm = re.match(r"^/cgi-bin/luci/;stok=([^/]+)(/api/.*)$", path)
        if not sm:
            sm = re.match(r"^/;stok=([^/]+)(/api/.*)$", path)
        if not sm:
            self._json({"code": 404, "msg": "not found"})
            return

        stok, endpoint = sm.group(1), sm.group(2)
        if stok not in SESSIONS:
            self._no_stok()
            return

        # ---- 业务接口 ----
        if endpoint == "/api/misystem/status":
            # 速率做点波动，看起来像活的
            st = dict(STATUS)
            jitter = random.randint(-800000, 800000)
            wan = dict(STATUS["wan"])
            wan["downspeed"] = max(0, STATUS["wan"]["downspeed"] + jitter)
            st["wan"] = wan
            self._json(st)
            return

        if endpoint == "/api/misystem/device_list":
            if mode() == "oldstyle":
                self._json(DEVICE_LIST_OLD)
            else:
                self._json(DEVICE_LIST)
            return

        if endpoint == "/api/xqsystem/device_list":
            self._json(DEVICE_LIST_OLD)
            return

        if endpoint == "/api/misystem/newstatus":
            self._json(NEWSTATUS)
            return

        if endpoint == "/api/xqsystem/status":
            self._json(SYSTEM_STATUS)
            return

        if endpoint == "/api/xqnetwork/wifi_detail_all":
            self._json({"code": 0, "list": list(WIFI_STATE.values())})
            return

        if endpoint == "/api/xqnetwork/wifi_detail":
            self._json({"code": 0, "list": list(WIFI_STATE.values())})
            return

        if endpoint == "/api/xqnetwork/set_wifi":
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length).decode("utf-8") if length else ""
            params = urllib.parse.parse_qs(body)
            try:
                idx = int(params.get("wifiIndex", ["1"])[0])
            except Exception:
                idx = 1
            cfg = WIFI_STATE.get(idx)
            if cfg is None:
                self._json({"code": 1, "msg": "invalid wifiIndex"})
                return
            if "ssid" in params:
                cfg["ssid"] = params["ssid"][0]
            if "pwd" in params:
                cfg["password"] = params["pwd"][0]
            if "encryption" in params:
                cfg["encryption"] = params["encryption"][0]
            self._json({"code": 0, "msg": "success"})
            return

        if endpoint in ("/api/xqnetwork/wifi_up", "/api/xqnetwork/wifi_down"):
            up = endpoint.endswith("wifi_up")
            for cfg in WIFI_STATE.values():
                if cfg["index"] in (1, 2):
                    cfg["status"] = 1 if up else 0
            self._json({"code": 0, "msg": "success"})
            return

        if endpoint == "/api/xqsystem/lan_wan":
            self._json(LAN_WAN)
            return

        if endpoint == "/api/xqnetwork/wan_info":
            self._json(WAN_INFO)
            return

        if endpoint == "/api/xqnetwork/pppoe_status":
            self._json(PPPOE_STATUS)
            return

        if endpoint == "/api/xqsystem/check_rom_update":
            self._json(CHECK_UPDATE)
            return

        if endpoint == "/api/misystem/topo_graph":
            self._json(TOPO_GRAPH)
            return

        if endpoint == "/api/xqsystem/reboot":
            self._json({"code": 0, "msg": "rebooting"})
            return

        self._json({"code": 404, "msg": "not found"})

    do_GET = _handle
    do_POST = _handle


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8931
    srv = HTTPServer(("127.0.0.1", port), Handler)
    print("=" * 58)
    print(" 假小米路由器已启动")
    print(" 地址: http://127.0.0.1:%d" % port)
    print(" 模式: %s" % mode())
    print(" 密码: test1234 / admin / 12345678 / password")
    print("=" * 58)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
