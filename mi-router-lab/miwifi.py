# -*- coding: utf-8 -*-
"""
小米路由器 API 客户端
====================

对标 MiWiFi 原厂后台的本地接口，用管理密码登录后拿到 stok，
之后所有业务接口都挂在 stok 后面。

认证流程（逆向自固件前端的 Encrypt.oldPwd）
------------------------------------------------
    key     = 页面里的 Encrypt.key（默认 a2ffa5c9...，每台机器固定）
    nonce   = "0_" + 本机MAC + "_" + Unix秒 + "_" + 随机数(1000-9999)
    内层    = hash(密码 + key)
    外层    = hash(nonce + 内层)
    password= 外层

其中 hash 有两套，取决于固件：
    老固件（4A 千兆版 2.28.x / 2.30.x）→ SHA1
    新固件（BE5000 等）                → SHA256
    判据：/api/xqsystem/init_info 返回的 newEncryptMode == 1 则为 SHA256。
    本模块会自动探测，失败时再兜底互换重试一次。

两个容易踩的坑（已在下面处理）
--------------------------------
1. code=1582 "Invalid nonce"：同一秒内重复登录、或旧会话未释放时出现。
   这不是密码错，不能换算法，只能等 2 秒后用同一算法重试。
2. nonce 必须是 4 段。某些固件会严格校验段数，5 段直接判 not auth。

设计约束：只用标准库，不引入第三方依赖。
"""
import hashlib
import json
import os
import random
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar

# ---------------------------------------------------------------- 常量

# 固件前端 Encrypt.key，老固件全系通用
DEFAULT_PUBLIC_KEY = "a2ffa5c9be07488bbb04a3a47d3c5f6a"

# 业务接口（相对 stok 的路径）
API_INIT_INFO = "/api/xqsystem/init_info"
API_LOGIN = "/api/xqsystem/login"
API_LOGOUT = "/web/logout"
API_STATUS = "/api/misystem/status"
API_DEVICE_LIST = "/api/misystem/device_list"
API_DEVICE_LIST_OLD = "/api/xqsystem/device_list"
API_NEWSTATUS = "/api/misystem/newstatus"
API_SYSTEM_STATUS = "/api/xqsystem/status"
API_WIFI_DETAIL_ALL = "/api/xqnetwork/wifi_detail_all"
API_WIFI_DETAIL = "/api/xqnetwork/wifi_detail"
API_SET_WIFI = "/api/xqnetwork/set_wifi"
API_WIFI_UP = "/api/xqnetwork/wifi_up"
API_WIFI_DOWN = "/api/xqnetwork/wifi_down"
API_LAN_WAN = "/api/xqsystem/lan_wan"
API_WAN_INFO = "/api/xqnetwork/wan_info"
API_PPPOE_STATUS = "/api/xqnetwork/pppoe_status"
API_REBOOT = "/api/xqsystem/reboot"
API_CHECK_UPDATE = "/api/xqsystem/check_rom_update"
API_TOPO_GRAPH = "/api/misystem/topo_graph"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

INVALID_NONCE_CODE = 1582
NONCE_RETRY_DELAY = 2
MAX_NONCE_RETRIES = 2


class MiWiFiAuthError(Exception):
    """认证失败：密码错误或算法不匹配。"""


class MiWiFiConnectionError(Exception):
    """网络不通、路由器无响应。"""


def _now():
    return time.strftime("%H:%M:%S")


class MiWiFiClient:
    """MiWiFi 路由器客户端。线程安全：所有请求经同一把锁串行化。

    stok 策略——一直用，直到路由器拒绝：
    路由器自己有服务端会话，客户端不主动过期。
    拿到 401/403 或响应体 code=401 时，清掉 stok 重新登录再重试一次。
    """

    def __init__(self, host="192.168.31.1", password="", timeout=12,
                 force_hash=None, verbose=True):
        self.host = host
        self.password = password
        self.timeout = timeout
        self.verbose = verbose

        self._stok = None
        self._hash_name = "SHA1"
        self._hash_fn = hashlib.sha1
        self._hash_detected = False
        self._tried_hashes = set()
        self._public_key = DEFAULT_PUBLIC_KEY
        self._device_id = ""
        self._model = ""
        self._firmware = ""
        self._mac = ""
        self._router_id = ""
        self._is_redmi = False
        self._new_encrypt_mode = None
        self._init_info = {}
        self._first_login = True
        self._lock = threading.RLock()
        self._jar = CookieJar()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self._jar),
            _NoRedirect(),
        )

    # ------------------------------------------------------------ 日志

    def _log(self, msg):
        if self.verbose:
            print("[%s] %s" % (_now(), msg))

    # ------------------------------------------------------------ 工具

    @property
    def base(self):
        return "http://%s" % self.host

    def _stok_url(self, endpoint, prefix="/cgi-bin/luci"):
        """拼带 stok 的完整 URL。

        prefix 决定接口挂在哪儿：
            "/cgi-bin/luci"  老固件（绝大多数）
            ""                新固件裸 /api
        """
        # prefix 末尾补斜杠，拼出 /cgi-bin/luci/;stok=xxx/api/...
        if prefix and not prefix.endswith("/"):
            prefix += "/"
        return "%s%s;stok=%s%s" % (self.base, prefix, self._stok, endpoint)

    @staticmethod
    def _client_mac():
        """取本机 MAC 拼进 nonce。固件会校验 nonce 的 MAC 段。"""
        try:
            node = uuid_getnode()
            s = "%012x" % node
            return ":".join(s[i:i + 2] for i in range(0, 12, 2))
        except Exception:
            return "00:00:00:00:00:00"

    def _nonce_macs(self):
        """nonce 里 MAC 段的候选，按优先级。

        固件前端 JS 里写死的是路由器自己的 deviceId（渲染页面时注入），
        但社区的成熟实现（hass-miwifi、HA 集成）用的是客户端本机 MAC，
        两种都能过。实测优先用路由器 deviceId，不行再退回本机 MAC。
        """
        macs = []
        if self._device_id:
            macs.append(self._device_id.lower())
        local = self._client_mac()
        if local not in macs:
            macs.append(local)
        return macs

    def _nonce(self, mac=None):
        """4 段 nonce：0_MAC_时间戳_随机数。

        严格保持 4 段——某些固件对段数做校验，多一段就判 not auth。
        """
        mac = mac or self._client_mac()
        return "0_%s_%d_%d" % (
            mac, int(time.time()), random.randint(1000, 9999))

    def _hash(self, text):
        return self._hash_fn(text.encode("utf-8")).hexdigest()

    def _build_password(self, nonce):
        """password = hash(nonce + hash(密码 + key))"""
        inner = self._hash(self.password + self._public_key)
        return self._hash(nonce + inner)

    # ------------------------------------------------------------ 底层请求

    def _raw(self, method, url, data=None, headers=None, timeout=None):
        """发一次请求，返回 (status, headers, body_text)。不抛 HTTP 错误。"""
        timeout = timeout or self.timeout
        body = None
        hdrs = {"User-Agent": UA, "Accept": "*/*"}
        if headers:
            hdrs.update(headers)
        if data is not None:
            body = urllib.parse.urlencode(data).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
        try:
            resp = self._opener.open(req, timeout=timeout)
            status, rhdrs, raw = resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            status, rhdrs, raw = e.code, e.headers, e.read()
        except urllib.error.URLError as e:
            raise MiWiFiConnectionError("无法连接路由器 %s：%s" % (self.host, e.reason))
        except Exception as e:
            raise MiWiFiConnectionError("请求 %s 失败：%s" % (url, e))
        return status, rhdrs, raw.decode("utf-8", "replace")

    def _json(self, method, url, data=None, headers=None, timeout=None):
        """发请求并解析 JSON。解析失败返回 None。"""
        status, _, text = self._raw(method, url, data, headers, timeout)
        text = (text or "").strip()
        if not text:
            return None
        try:
            return json.loads(text)
        except Exception:
            # 有些固件返回 jsonp 包裹
            m = re.search(r"\{.*\}", text, re.S)
            if m:
                try:
                    return json.loads(m.group(0))
                except Exception:
                    return None
            return None

    # ------------------------------------------------------------ 探测

    def _detect_hash_algo(self):
        """读 init_info 判断哈希算法。

        两个 URL 形态都要试：新固件 /api/...，老固件 /cgi-bin/luci/api/...
        newEncryptMode == 1 → SHA256，否则 SHA1。
        """
        if self._hash_detected:
            return
        paths = [
            self.base + API_INIT_INFO,
            self.base + "/cgi-bin/luci" + API_INIT_INFO,
        ]
        for url in paths:
            try:
                data = self._json("GET", url, timeout=6)
            except MiWiFiConnectionError:
                break
            if not isinstance(data, dict):
                continue
            if "code" in data or "hardware" in data or "romversion" in data:
                self._init_info = data
                mode = data.get("newEncryptMode")
                self._new_encrypt_mode = mode
                hw = data.get("hardware") or {}
                if isinstance(hw, dict):
                    self._model = hw.get("displayName") or self._model
                    self._firmware = hw.get("version") or self._firmware
                    self._mac = hw.get("mac") or data.get("mac") or self._mac
                self._model = data.get("displayName") or data.get("model") or self._model
                self._firmware = data.get("romversion") or self._firmware
                self._mac = data.get("mac") or self._mac
                self._router_id = data.get("routerId") or data.get("id") or ""
                self._is_redmi = bool(data.get("isRedmi"))
                if mode == 1:
                    self._set_hash("SHA256")
                else:
                    self._set_hash("SHA1")
                self._hash_detected = True
                self._log("探测到固件 %s / %s，哈希算法 %s（newEncryptMode=%s）"
                          % (self._model, self._firmware, self._hash_name, mode))
                return
        self._log("init_info 探测失败，默认 SHA1，登录失败会兜底换 SHA256")

    def _detect_device_id(self):
        """从登录页 HTML 里抓 deviceId。

        固件前端 JS 里 nonce 用的是路由器 deviceId（形如 aa:af:b2:e0:e5:bf），
        init_info 里没有这个字段，它随页面一起渲染。
        """
        if self._device_id:
            return
        for url in (self.base + "/cgi-bin/luci/web", self.base + "/"):
            try:
                _, _, text = self._raw("GET", url, timeout=6)
            except MiWiFiConnectionError:
                break
            if not text:
                continue
            m = re.search(r"deviceId\s*[:=]\s*['\"]([0-9a-fA-F:]{12,17})['\"]", text)
            if not m:
                m = re.search(r"var\s+deviceId\s*=\s*['\"]([0-9a-fA-F:]{12,17})['\"]", text)
            if m:
                self._device_id = m.group(1).lower()
                self._log("抓到 deviceId：%s" % self._device_id)
                return

    def _set_hash(self, name):
        self._hash_name = name
        self._hash_fn = hashlib.sha256 if name == "SHA256" else hashlib.sha1

    def _switch_hash(self):
        """换成另一种哈希算法。两种都试过则返回 False。"""
        self._tried_hashes.add(self._hash_name)
        for name in ("SHA1", "SHA256"):
            if name not in self._tried_hashes:
                self._set_hash(name)
                self._log("切换哈希算法 → %s" % name)
                return True
        return False

    # ------------------------------------------------------------ 登录

    def login(self, force=False):
        """登录拿 stok。返回 stok 字符串。

        流程：探测算法 → 试当前算法 → 失败换另一种再试一次。
        code=1582 不换算法，等 2 秒用同一算法重试。
        """
        with self._lock:
            if self._stok and not force:
                return self._stok

            self._detect_hash_algo()
            self._detect_device_id()
            if force:
                self._tried_hashes.clear()
                self._hash_detected = False

            # 首次登录前清掉可能残留的旧会话，避免 not auth
            if self._first_login:
                self._logout_quiet()
                self._first_login = False

            order = [self._hash_name]
            other = "SHA256" if self._hash_name == "SHA1" else "SHA1"
            if other not in self._tried_hashes:
                order.append(other)

            last_err = ""
            for algo in order:
                self._set_hash(algo)
                nonce_retry = 0
                macs = self._nonce_macs()
                mac_idx = 0
                while True:
                    mac = macs[mac_idx] if mac_idx < len(macs) else macs[-1]
                    nonce = self._nonce(mac)
                    pwd = self._build_password(nonce)
                    data = self._json("POST", self.base + API_LOGIN, data={
                        "username": "admin",
                        "password": pwd,
                        "logtype": 2,
                        "nonce": nonce,
                    })
                    if not isinstance(data, dict):
                        last_err = "登录返回无法解析"
                        break

                    code = data.get("code")
                    if code == 0:
                        stok = data.get("token") or ""
                        if not stok:
                            url = data.get("url") or ""
                            m = re.search(r";stok=([^/]+)", url)
                            stok = m.group(1) if m else ""
                        if not stok:
                            last_err = "登录成功但未取到 stok"
                            break
                        self._stok = stok
                        self._tried_hashes.add(algo)
                        self._hash_detected = True
                        self._log("登录成功（%s，nonce MAC %s）" % (algo, mac))
                        return stok

                    msg = str(data.get("msg", ""))
                    last_err = "code=%s msg=%s" % (code, msg)

                    if code == INVALID_NONCE_CODE:
                        # nonce 被拒：等一会用同一算法重试，不换算法
                        if nonce_retry < MAX_NONCE_RETRIES:
                            nonce_retry += 1
                            self._log("nonce 无效（1582），%d 秒后重试同一算法"
                                      % NONCE_RETRY_DELAY)
                            time.sleep(NONCE_RETRY_DELAY)
                            continue
                        break

                    # 其它错误码＝密码或算法不对
                    # 先在同一算法下换 nonce MAC 试一轮（路由器 deviceId / 本机 MAC）
                    if mac_idx + 1 < len(macs):
                        mac_idx += 1
                        self._log("登录失败（%s），换 nonce MAC %s 重试"
                                  % (algo, macs[mac_idx]))
                        continue

                    self._log("登录失败（%s）：%s" % (algo, last_err))
                    break

            raise MiWiFiAuthError(
                "认证失败：管理密码不正确，或哈希算法不匹配（%s）" % last_err)

    def _logout_quiet(self):
        """静默登出，清理服务端会话。失败不致命。"""
        if not self._stok:
            return
        try:
            self._raw("GET", self._stok_url(API_LOGOUT), timeout=5)
        except Exception:
            pass
        self._stok = None

    def logout(self):
        with self._lock:
            self._logout_quiet()

    # ------------------------------------------------------------ 业务请求

    def api_get(self, endpoint, timeout=None, retry=True, prefix="/cgi-bin/luci"):
        """带 stok 的 GET。401 时重登一次再试。

        prefix 覆盖接口路径前缀，默认老固件的 /cgi-bin/luci。
        """
        with self._lock:
            if not self._stok:
                self.login()
            url = self._stok_url(endpoint, prefix)
            data = self._json("GET", url, timeout=timeout)
            if self._is_auth_fail(data) and retry:
                self._log("stok 失效，重新登录后重试：%s" % endpoint)
                self._stok = None
                self.login(force=True)
                data = self._json("GET", self._stok_url(endpoint, prefix), timeout=timeout)
            return data

    def api_post(self, endpoint, payload=None, timeout=None, retry=True,
                 prefix="/cgi-bin/luci"):
        """带 stok 的 POST。"""
        with self._lock:
            if not self._stok:
                self.login()
            url = self._stok_url(endpoint, prefix)
            data = self._json("POST", url, data=payload or {}, timeout=timeout)
            if self._is_auth_fail(data) and retry:
                self._log("stok 失效，重新登录后重试：%s" % endpoint)
                self._stok = None
                self.login(force=True)
                data = self._json("POST", self._stok_url(endpoint, prefix),
                                  data=payload or {}, timeout=timeout)
            return data

    @staticmethod
    def _is_auth_fail(data):
        if not isinstance(data, dict):
            return False
        code = data.get("code")
        # 部分固件用 code=401 或 code=403 表示会话失效
        return code in (401, 403, 1000)

    # ------------------------------------------------------------ 业务封装

    def get_init_info(self):
        """硬件/固件信息。这个接口通常不需要 stok。"""
        with self._lock:
            if not self._init_info:
                self._detect_hash_algo()
            if self._init_info:
                return self._init_info
            for url in (self.base + API_INIT_INFO,
                        self.base + "/cgi-bin/luci" + API_INIT_INFO):
                data = self._json("GET", url, timeout=6)
                if isinstance(data, dict) and data.get("code") == 0:
                    self._init_info = data
                    return data
            return {}

    def get_status(self):
        """实时状态：WAN 速率、CPU、内存、在线数。"""
        return self.api_get(API_STATUS) or {}

    def get_device_list(self):
        """全部终端列表（含每台设备的实时速率）。"""
        data = self.api_get(API_DEVICE_LIST)
        if not self._looks_like_device_list(data):
            data = self.api_get(API_DEVICE_LIST_OLD)
        return data or {}

    @staticmethod
    def _looks_like_device_list(data):
        if not isinstance(data, dict):
            return False
        if data.get("code") not in (0, None):
            return False
        for key in ("list", "dev"):
            if key in data:
                return True
        return False

    def get_wifi_detail(self):
        """WiFi 各频段配置（SSID、加密、信道、密码等）。"""
        return self.api_get(API_WIFI_DETAIL_ALL) or {}

    def set_wifi(self, wifi_index, ssid=None, password=None, encryption=None):
        """改 WiFi。参数为 None 表示不改动该项。"""
        payload = {"wifiIndex": wifi_index}
        if ssid is not None:
            payload["ssid"] = ssid
        if password is not None:
            payload["pwd"] = password
        if encryption is not None:
            payload["encryption"] = encryption
        return self.api_post(API_SET_WIFI, payload)

    def set_wifi_switch(self, up=True):
        """开关整个 WiFi。"""
        return self.api_post(API_WIFI_UP if up else API_WIFI_DOWN)

    def get_lan_wan(self):
        """网口与 WAN 统计。"""
        return self.api_get(API_LAN_WAN) or {}

    def reboot(self):
        """重启路由器。"""
        return self.api_get(API_REBOOT)

    def check_update(self):
        """检查固件更新。"""
        return self.api_get(API_CHECK_UPDATE) or {}

    def state(self):
        """面板顶部的机型摘要。"""
        return {
            "host": self.host,
            "model": self._model,
            "firmware": self._firmware,
            "mac": self._mac,
            "routerId": self._router_id,
            "isRedmi": self._is_redmi,
            "hash": self._hash_name,
            "newEncryptMode": self._new_encrypt_mode,
            "logged": bool(self._stok),
        }


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟随重定向——小米登录接口用 302 表达成功，抓包时需要看原始状态。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def uuid_getnode():
    """取本机 MAC 整数，跨平台（Windows 用 uuid.getnode 走 GetAdaptersAddresses）。"""
    import uuid
    return uuid.getnode()


def reachable(host, timeout=2.0):
    """快速探活：能不能 TCP 连上。

    host 里可以带端口（"192.168.31.1" 或 "192.168.31.1:8080"），
    小米的 Web 后台固定在 80 端口，所以默认用 80。
    """
    port = 80
    h = host
    if ":" in host:
        h, p = host.rsplit(":", 1)
        try:
            port = int(p)
        except ValueError:
            port = 80
    try:
        s = socket.create_connection((h, port), timeout=timeout)
        s.close()
        return True
    except Exception:
        return False
