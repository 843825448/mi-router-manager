# -*- coding: utf-8 -*-
"""
场景矩阵测试 —— 验证客户端在各种固件形态下的行为
===================================================

覆盖场景：
  normal    老固件 + SHA1 + 新版终端接口
  sha256    新固件 + SHA256
  oldstyle  老固件 + 终端列表只走 xqsystem/device_list
  noauth    登录始终 401（错误提示路径）

用法：先启动 fake_router.py，再跑本脚本。
"""
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "mi-router-lab"))

from miwifi import MiWiFiAuthError, MiWiFiClient  # noqa: E402

MODE_FILE = os.path.join(HERE, "mode.txt")
HOST = "127.0.0.1:8931"
GOOD_PWD = "test1234"
BAD_PWD = "definitely-not-the-password"


def set_mode(m):
    with open(MODE_FILE, "w", encoding="utf-8") as f:
        f.write(m)


_ROUTER_PROC = [None]


def restart_router():
    """重启模拟器，让 mode 生效（有些字段在导入期固化）。

    记录 PID 精确终止，不用 pkill/taskkill —— Windows 上 pkill 不存在，
    taskkill /IM python.exe 又会误伤本脚本自己。
    """
    proc = _ROUTER_PROC[0]
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
    _ROUTER_PROC[0] = subprocess.Popen(
        [sys.executable, os.path.join(HERE, "fake_router.py"), "8931"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.2)


def cleanup():
    """收尾：停掉模拟器，避免占用 8931 端口。"""
    proc = _ROUTER_PROC[0]
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
    print("模拟器已停止，8931 端口已释放")


def check(label, cond, detail=""):
    mark = "PASS" if cond else "FAIL"
    print("  [%s] %-38s %s" % (mark, label, detail))
    return cond


def scenario_normal():
    print("\n场景 1：老固件 SHA1 + 新版终端接口")
    c = MiWiFiClient(host=HOST, password=GOOD_PWD)
    info = c.get_init_info()
    check("识别机型", info.get("model") == "xiaomi.router.ra04", info.get("model", ""))
    check("识别固件", info.get("romversion") == "2.28.58", info.get("romversion", ""))
    check("判定算法为 SHA1", c._hash_name == "SHA1", c._hash_name)

    stok = c.login()
    check("登录拿到 stok", bool(stok and len(stok) >= 16), stok[:12] + "...")

    st = c.get_status()
    check("读到 WAN 速率", st.get("wan", {}).get("downspeed", 0) > 0,
          str(st.get("wan", {}).get("downspeed")))
    check("读到在线数", st.get("count", {}).get("online", 0) > 0,
          str(st.get("count", {}).get("online")))

    dl = c.get_device_list()
    devs = dl.get("list", [])
    check("终端列表非空", len(devs) == 4, "%d 台" % len(devs))
    check("终端带实时速率",
          devs and devs[0].get("statistics", {}).get("downspeed", 0) > 0)

    wf = c.get_wifi_detail()
    bands = wf.get("list", [])
    check("WiFi 频段数 = 3", len(bands) == 3, "%d 个" % len(bands))
    check("WiFi 带密码字段", bands and bool(bands[0].get("password")))

    lw = c.get_lan_wan()
    check("网口 3 个", len(lw.get("list", [])) == 3,
          "%d 个" % len(lw.get("list", [])))

    res = c.set_wifi(2, ssid="TestSSID")
    check("改 WiFi 成功", res.get("code") == 0, str(res.get("msg", "")))
    wf2 = c.get_wifi_detail()
    changed = [b for b in wf2.get("list", []) if b.get("ssid") == "TestSSID"]
    check("改完能读回", len(changed) == 1)


def scenario_sha256():
    print("\n场景 2：新固件 SHA256")
    c = MiWiFiClient(host=HOST, password=GOOD_PWD)
    info = c.get_init_info()
    check("init_info 报 newEncryptMode=1", info.get("newEncryptMode") == 1,
          str(info.get("newEncryptMode")))
    check("直接判定为 SHA256", c._hash_name == "SHA256", c._hash_name)
    stok = c.login()
    check("SHA256 登录成功", bool(stok))
    st = c.get_status()
    check("SHA256 下能读数据", st.get("wan", {}).get("downspeed", 0) > 0)


def scenario_oldstyle():
    print("\n场景 3：终端列表只走老接口")
    c = MiWiFiClient(host=HOST, password=GOOD_PWD)
    c.login()
    dl = c.get_device_list()
    devs = dl.get("list", [])
    check("回退到老接口并读到数据", len(devs) > 0, "%d 台" % len(devs))


def scenario_noauth():
    print("\n场景 4：登录被拒的错误提示")
    c = MiWiFiClient(host=HOST, password=GOOD_PWD)
    try:
        c.login()
        check("应拒绝登录", False, "却登录成功了")
    except MiWiFiAuthError as e:
        check("正确抛出认证异常", True, str(e)[:48])
        check("错误信息含 401", "401" in str(e))


def scenario_wrong_password():
    print("\n场景 5：错误密码必须被拒")
    c = MiWiFiClient(host=HOST, password=BAD_PWD)
    try:
        c.login()
        check("应拒绝错误密码", False, "却登录成功了")
    except MiWiFiAuthError:
        check("正确拒绝错误密码", True)


def main():
    for mode_name, fn in (("normal", scenario_normal),
                          ("sha256", scenario_sha256),
                          ("oldstyle", scenario_oldstyle),
                          ("noauth", scenario_noauth)):
        set_mode(mode_name)
        restart_router()
        try:
            fn()
        except Exception as e:
            print("  [FAIL] 场景异常中断：%s: %s" % (type(e).__name__, e))

    set_mode("normal")
    restart_router()
    scenario_wrong_password()

    cleanup()
    print("\n" + "=" * 60)
    print("全部场景执行完毕")


if __name__ == "__main__":
    main()
