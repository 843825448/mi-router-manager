# -*- coding: utf-8 -*-
"""
小米路由器兼容层
================

一句话：同一套面板代码，适配多台小米路由器、多个固件分支。

三个概念
--------
1. **固件族（family）**：决定「怎么说话」——接口路径前缀、哈希算法。
2. **资源（resource）**：想拿到的业务数据（设备信息 / 无线 / 终端 / 网口…），
   每族下有一组候选接口，按顺序探测，谁通用谁。
3. **机型画像（profile）**：认出来的具体型号带来的差异（有无 Mesh、几个网口…），
   用于前端决定显示什么、禁用什么。

设计原则
--------
- **探测优先，型号字符串只做提示**：不靠型号硬猜能力，探测结果说了算。
- **失败可降级**：候选全不通就标记该能力不可用，界面隐藏而不是报错。
- **一切可诊断**：探测过程写日志，前端能一键导出报告。

为什么要这层？
    小米同一个接口在新老固件上路径会变：
      老固件  /cgi-bin/luci/api/xqsystem/init_info
      新固件  /api/xqsystem/init_info
    终端列表接口更分裂：
      /api/misystem/device_list   （较新，字段全）
      /api/xqsystem/device_list   （较老）
    不探测就只能写死赌运气。
"""
import json
import os
import re
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_FILE = os.path.join(BASE_DIR, "logs", "compat.json")
PROBE_LOG = os.path.join(BASE_DIR, "logs", "compat.log")

# ---------------------------------------------------------------- 固件族

# 老固件：接口挂在 /cgi-bin/luci/ 下，SHA1 哈希
FAMILY_CLASSIC = "classic"
# 新固件：接口直接挂在 /api/ 下，SHA256 哈希
FAMILY_MODERN = "modern"
FAMILY_UNKNOWN = "unknown"

FAMILY_INFO = {
    FAMILY_CLASSIC: {
        "label": "经典固件（luci 前缀）",
        "desc": "接口路径带 /cgi-bin/luci/ 前缀，登录用 SHA1 哈希",
        "login": "nonce + SHA1(SHA1(密码+key))",
    },
    FAMILY_MODERN: {
        "label": "新固件（裸 /api 路径）",
        "desc": "接口直接挂在 /api/ 下，登录用 SHA256 哈希",
        "login": "nonce + SHA256(SHA256(密码+key))",
    },
    FAMILY_UNKNOWN: {
        "label": "未识别",
        "desc": "接口特征与已知两族都不符，需要抓包补适配",
        "login": "未知",
    },
}

# ---------------------------------------------------------------- 资源候选

# 每个资源一组候选，按「最可能」到「兜底」排序。
# prefix 为 None 表示自动尝试两种路径前缀。
# probe 是命中判据：响应里应出现的标记（None 表示只要 code=0 就算命中）
RESOURCES = {
    "device": {
        "label": "设备信息",
        "cands": [
            {"path": "/api/misystem/status", "prefix": None, "probe": "wan"},
            {"path": "/api/xqsystem/status", "prefix": None, "probe": None},
            {"path": "/api/misystem/newstatus", "prefix": None, "probe": None},
        ],
    },
    "terminals": {
        "label": "终端列表",
        "cands": [
            {"path": "/api/misystem/device_list", "prefix": None, "probe": None},
            {"path": "/api/xqsystem/device_list", "prefix": None, "probe": None},
            {"path": "/api/misystem/status", "prefix": None, "probe": "dev"},
        ],
    },
    "wifi": {
        "label": "无线配置",
        "cands": [
            {"path": "/api/xqnetwork/wifi_detail_all", "prefix": None, "probe": None},
            {"path": "/api/xqnetwork/wifi_detail", "prefix": None, "probe": None},
        ],
    },
    "ports": {
        "label": "网口与 WAN",
        "cands": [
            {"path": "/api/xqsystem/lan_wan", "prefix": None, "probe": None},
            {"path": "/api/xqnetwork/wan_info", "prefix": None, "probe": None},
            {"path": "/api/xqnetwork/pppoe_status", "prefix": None, "probe": None},
        ],
    },
    "update": {
        "label": "固件更新检查",
        "cands": [
            {"path": "/api/xqsystem/check_rom_update", "prefix": None, "probe": None},
        ],
    },
    "topology": {
        "label": "组网拓扑",
        "cands": [
            {"path": "/api/misystem/topo_graph", "prefix": None, "probe": None},
        ],
    },
}

# ---------------------------------------------------------------- 机型画像

# 只用于「提示」和前端能力开关，真实能力以探测结果为准
PROFILES = {
    "xiaomi.router.ra04": {
        "label": "小米路由器 4A 千兆版",
        "mesh": False,
        "gigabit": True,
        "ports": "1 WAN + 2 LAN（全千兆）",
    },
    "xiaomi.router.r4a": {
        "label": "小米路由器 4A 千兆版",
        "mesh": False,
        "gigabit": True,
        "ports": "1 WAN + 2 LAN（全千兆）",
    },
    "xiaomi.router.ra70": {
        "label": "小米路由器 AX3600",
        "mesh": True,
        "gigabit": True,
        "ports": "1 WAN + 3 LAN（全千兆）",
    },
}


def profile_for(model, hardware=None):
    """按 model / hardware 猜机型画像。认不出来返回通用画像。"""
    keys = [k for k in (model, hardware) if k]
    for k in keys:
        if k in PROFILES:
            return PROFILES[k]
    # 4A 千兆版的 model 可能是 xiaomi.router.ra04 / ra05 等
    for k in keys:
        if k and re.search(r"ra0[45]|r4a|4a", k, re.I):
            return PROFILES["xiaomi.router.ra04"]
    return {
        "label": model or "小米路由器",
        "mesh": True,
        "gigabit": True,
        "ports": "以实际探测为准",
    }


# ---------------------------------------------------------------- 探测

def _load_cache():
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_cache(cache):
    try:
        os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _log(msg):
    try:
        os.makedirs(os.path.dirname(PROBE_LOG), exist_ok=True)
        with open(PROBE_LOG, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def detect_family(client):
    """判断固件族。依据：init_info 的 newEncryptMode + 接口路径前缀命中情况。"""
    init = client.get_init_info() or {}
    mode = init.get("newEncryptMode")
    if mode == 1:
        return FAMILY_MODERN, init
    # 老固件通常没有这个字段，或为 0
    if "newEncryptMode" in init or init.get("romversion"):
        return FAMILY_CLASSIC, init
    return FAMILY_UNKNOWN, init


def _prefixes(family):
    """固件族 → 候选路径前缀列表。"""
    if family == FAMILY_MODERN:
        return ["/cgi-bin/luci", ""]
    if family == FAMILY_CLASSIC:
        return ["/cgi-bin/luci", ""]
    return ["/cgi-bin/luci", ""]


def probe(client, resources=None, redetect=False):
    """逐资源探测可用接口。结果写缓存。

    返回报告 dict，直接给前端展示。
    """
    cache = {} if redetect else _load_cache()
    family, init = detect_family(client)
    report = {
        "family": family,
        "family_label": FAMILY_INFO.get(family, {}).get("label", family),
        "family_desc": FAMILY_INFO.get(family, {}).get("desc", ""),
        "hash": client._hash_name,
        "newEncryptMode": init.get("newEncryptMode"),
        "model": init.get("model") or init.get("displayName") or "",
        "firmware": init.get("romversion") or "",
        "profile": profile_for(init.get("model"), init.get("hardware")),
        "resources": {},
        "probed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }

    prefixes = _prefixes(family)
    targets = resources or RESOURCES

    for res_key, res in targets.items():
        cands = res.get("cands", [])
        hit = None
        tried = []

        # 先试缓存里上次命中的（除非强制重探）
        if not redetect:
            cached = cache.get(res_key)
            if cached:
                cand = next((c for c in cands if c["path"] == cached.get("path")), None)
                if cand:
                    hit = cached
                    tried.append({"path": cached.get("full"), "status": "缓存命中",
                                  "hit": True})

        if hit is None:
            for cand in cands:
                for prefix in prefixes:
                    full = prefix + cand["path"]
                    try:
                        data = client.api_get(cand["path"], prefix=prefix)
                    except Exception as e:
                        tried.append({"path": full, "status": "异常 %s" % e, "hit": False})
                        continue
                    ok = _is_hit(data, cand.get("probe"))
                    tried.append({"path": full, "status": "命中" if ok else "未命中",
                                  "hit": ok})
                    if ok:
                        hit = {"path": cand["path"], "prefix": prefix, "full": full}
                        break
                if hit:
                    break

        if hit:
            cache[res_key] = hit
        else:
            cache.pop(res_key, None)

        report["resources"][res_key] = {
            "label": res.get("label", res_key),
            "ok": bool(hit),
            "endpoint": hit.get("full") if hit else None,
            "tried": tried,
        }

    _save_cache(cache)
    _log("探测完成 family=%s hash=%s" % (family, client._hash_name))
    return report


def _is_hit(data, probe_mark):
    """判断一次响应算不算命中。"""
    if not isinstance(data, dict):
        return False
    code = data.get("code")
    if code not in (0, None):
        return False
    if probe_mark is None:
        # 只要是合法 JSON 且没报错就算命中
        return True
    if probe_mark == "dev":
        return isinstance(data.get("dev"), list)
    if probe_mark == "wan":
        return isinstance(data.get("wan"), dict)
    return probe_mark in data


def compat_report(client, redetect=False):
    """给前端用的探测接口。"""
    return probe(client, redetect=redetect)


def cached_endpoints():
    """读缓存里各资源命中的端点，供上层直接用。"""
    return _load_cache()
