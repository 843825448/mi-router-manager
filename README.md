<div align="center">

# 小米路由管家

**给小米路由器做的一套第三方管理面板。**
原厂后台太难用，换一个干净的。

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.7+](https://img.shields.io/badge/python-3.7+-green.svg)](https://www.python.org/)
[![Dependencies](https://img.shields.io/badge/dependencies-0-blue.svg)](#依赖)
[![Tested](https://img.shields.io/badge/tests-22%20passed-success.svg)](#测试)

</div>

---

## 这是什么

一个跑在**你自己电脑上**的本地服务，用路由器的管理密码登录后，
把 MiWiFi 原厂后台那堆绕口的接口，包成一套干净的 JSON API + 单文件前端。

**不刷机、不拆机、不往路由器里装任何东西。** 只是换了个界面。

```
┌──────────────┐   HTTP   ┌──────────────┐   内部 API   ┌──────────────┐
│  浏览器 / 手机 │ ───────→ │  本地面板服务  │ ──────────→ │  小米路由器   │
│  (你的电脑)   │ ←─────── │  panel.py    │ ←────────── │  192.168.31.1│
└──────────────┘          └──────────────┘              └──────────────┘
```

## 解决什么问题

MiWiFi 原厂后台的痛点：

| 原厂的问题 | 这里的做法 |
|---|---|
| 页面臃肿、广告位多、功能藏得深 | 五个标签页，一屏看完核心信息 |
| 终端管理要下 App，网页端残缺 | 网页直接列出每台设备的实时速率、接入方式、信号 |
| 接口路径在不同固件上不一致，改机就瞎 | 兼容层自动探测，命中的接口缓存下来 |
| 想扩展功能就得改固件 | 抓包代理 + 模拟器，补适配不用碰路由器 |

## 功能一览

### 概览

- **实时带宽** —— WAN 上下行速率、累计下载/上传流量，带占用比例条
- **系统状态** —— CPU 负载、核心数与主频、内存占用率
- **设备信息** —— 机型、固件版本、MAC、序列号、认证算法
- **在线统计** —— 当前在线数 / 历史登记总数

### 终端

- 每台设备的**名称、MAC、IP、接入方式**（2.4G / 5G / 有线，颜色标签区分）
- **信号强度**（dBm）、已在线时长
- **实时上下行速率**、累计流量、历史峰值速率
- 在线设备排前、离线排后；速率大的排前面

### WiFi

- 各频段独立卡片：**2.4G / 5G / 访客网络**
- 直接改 **SSID、密码、加密方式**（WPA2 / WPA/WPA2 混合 / 无密码）
- 显示开关状态、接口名、当前信道
- 可整体开关无线

### 网口

- 每个网口的**链路速率与连接状态**（1 WAN + 2 LAN，全千兆）

### 系统

- **固件更新检查** —— 有无新版本
- **兼容性检测** —— 探测本机实际可用的接口，输出可复制的诊断报告
- 退出登录、重启路由器

### 开发工具（不在面板里，单独运行）

- **抓包代理** —— 把原厂后台代理到本机，记录每一条请求与响应
- **模拟器** —— 复刻 4A 千兆版固件接口，无真机也能开发

---

## 快速开始

### 环境要求

- **Python 3.7+**
- **零第三方依赖** —— 标准库就够，不用 pip install 任何东西
- 与路由器在同一局域网

### 运行

```bash
git clone https://github.com/843825448/mi-router-manager.git
cd mi-router-manager/mi-router-lab

python panel.py                    # 默认 192.168.31.1，端口 8900
python panel.py 192.168.1.1 8900   # 指定路由器地址和面板端口
```

Windows 也可以直接双击 `run.bat`。

打开 <http://127.0.0.1:8900/>，输入**路由器的管理密码**（就是原厂后台那个密码），即可。

### 用手机访问

```bash
MI_BIND=0.0.0.0 python panel.py
```

启动时会打印一个带**访问码**的局域网地址，手机浏览器直接打开。
访问码用于防止同网段里其他人乱动你的路由器。

> 安全提醒：面板**没有远程访问能力**，只能在局域网内用。这是有意的。

### 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `MI_HOST` | `192.168.31.1` | 路由器地址 |
| `MI_PORT` | `8900` | 面板端口 |
| `MI_BIND` | `127.0.0.1` | 监听地址，设 `0.0.0.0` 允许局域网访问 |
| `MI_TOKEN` | 自动生成 | 访问码，`MI_BIND` 非本地时自动启用 |

---

## 项目结构

```
mi-router-manager/
├── mi-router-lab/              主体
│   ├── miwifi.py               API 客户端：认证、stok 管理、请求封装
│   ├── compat.py               兼容层：固件族判定、接口探测、缓存
│   ├── panel.py                本地服务：JSON API + 静态页托管
│   ├── panel.html              前端面板（单文件，无构建步骤）
│   ├── server.py               抓包代理：代理原厂后台并记录请求
│   ├── run.bat / run.sh        启动脚本
│   └── logs/                   探测缓存与抓包日志
├── fake-router/                离线开发
│   ├── fake_router.py          模拟 4A 千兆版固件
│   ├── test_scenarios.py       场景矩阵测试
│   └── mode.txt                场景开关
└── README.md
```

### 分层设计

```
panel.html  ──HTTP──→  panel.py  ──→  compat.py  ──→  miwifi.py  ──→  路由器
  前端面板              JSON API      兼容层         API 客户端
```

- **`miwifi.py`** 只管「怎么跟路由器说话」：认证、stok、重试
- **`compat.py`** 只管「跟哪台机器说话」：固件族判定、接口探测、缓存
- **`panel.py`** 只管「怎么给人用」：JSON API 编排
- **`panel.html`** 只管「怎么显示」

---

## 它是怎么工作的

### 认证

小米的登录不是明文密码，而是一次双层哈希：

```
key      = 页面里的 Encrypt.key（每台机器固定）
nonce    = "0_" + 路由器deviceId + "_" + Unix秒 + "_" + 随机数(1000-9999)
内层      = hash(密码 + key)
外层      = hash(nonce + 内层)
password = 外层
```

`hash` 有两套，取决于固件：

| 固件 | 机型举例 | 算法 |
|---|---|---|
| 老固件 | **4A 千兆版 2.28.x / 2.30.x**、AX3600、AC2100 | **SHA1** |
| 新固件 | BE5000、BE6500 等 | **SHA256** |

判据是 `/api/xqsystem/init_info` 返回的 `newEncryptMode == 1`。

本项目会自动探测，探测不到或登录失败时**自动换另一种再试一次**，
所以新旧固件都能用，不需要用户配置。

登录成功拿到 `stok`，之后所有请求挂在 URL 的 `;stok=xxx` 段里：

```
http://192.168.31.1/cgi-bin/luci/;stok=<stok>/api/misystem/status
```

stok 一直用到路由器拒绝为止（客户端不主动过期），被拒就自动重登并重试原请求。

### 两个必踩的坑

**坑 1：`code=1582 Invalid nonce` ≠ 密码错**

这是同一秒内重复登录、或旧会话还没释放时出现的。
换算法没有意义 —— 正确做法是**等 2 秒用同一算法重试**。
社区实现里很多人在这里把算法切来切去，反而永远登不进去。

**坑 2：nonce 必须严格 4 段**

某些固件会校验 nonce 的段数，5 段直接判 `not auth`。
社区实现曾因改成 5 段而集体翻车。

### 兼容层

同一个接口在新老固件上路径会变：

```
老固件  /cgi-bin/luci/api/xqsystem/init_info
新固件  /api/xqsystem/init_info
```

终端列表接口更分裂：

```
/api/misystem/device_list    较新，字段全（含 connectionType 接入方式）
/api/xqsystem/device_list    较老
```

所以兼容层对每类资源维护一组**候选接口**，逐个探测，谁通用谁，
结果缓存到 `logs/compat.json`。换机或升级固件后点一次「重新检测」即可刷新。

面板底部的「兼容性检测」会输出完整报告：

```
固件族    : 经典固件（luci 前缀）（classic）
哈希算法  : SHA1（newEncryptMode=0）
机型      : xiaomi.router.ra04 / 固件 2.28.58
画像      : 小米路由器 4A 千兆版，1 WAN + 2 LAN（全千兆）

接口探测：
  [命中] 设备信息           → /cgi-bin/luci/api/misystem/status
  [命中] 终端列表           → /cgi-bin/luci/api/misystem/device_list
  [命中] 无线配置           → /cgi-bin/luci/api/xqnetwork/wifi_detail_all
  [命中] 网口与 WAN        → /cgi-bin/luci/api/xqsystem/lan_wan
  [命中] 固件更新检查        → /cgi-bin/luci/api/xqsystem/check_rom_update
  [命中] 组网拓扑           → /cgi-bin/luci/api/misystem/topo_graph
```

**换个机型发这份报告过来，照着补适配就行。**

---

## 抓包补适配

遇到面板没覆盖的功能，用抓包代理看原厂后台到底调了什么接口：

```bash
cd mi-router-lab
python server.py                    # 默认代理 192.168.31.1
python server.py 192.168.1.1 8899

# 浏览器打开 http://127.0.0.1:8899/__ui
# 在里面正常操作原厂后台
# 回到 http://127.0.0.1:8899/__log 看请求流水
```

- 所有请求记录到 `logs/requests.jsonl`
- **写操作**单独记录到 `logs/capture.jsonl`，含完整请求头、请求体、响应，
  用来核对参数名和 stok 用法
- 只监听 `127.0.0.1`，不对外网开放，不上传任何数据

---

## 离线开发

没有真机也能开发。真机接口的口径已经被复刻成模拟器：

```bash
cd fake-router
python fake_router.py 8931         # 模拟一台 4A 千兆版

cd ../mi-router-lab
MI_HOST=127.0.0.1:8931 python panel.py
```

模拟器密码：`test1234`（也接受 `admin` / `12345678` / `password`）

### 场景开关

写在 `fake-router/mode.txt`：

| 场景 | 作用 |
|---|---|
| `normal` | 老固件 + SHA1 + 新版终端接口（默认） |
| `sha256` | 新固件 + SHA256，验证算法自动切换 |
| `oldstyle` | 终端列表只走老接口，验证回退降级 |
| `noauth` | 登录恒返回 401，验证错误提示路径 |

> 改完 `mode.txt` 需要**重启模拟器**（部分响应字段在模块导入时固化了）。

---

## 测试

```bash
cd fake-router
python test_scenarios.py
```

覆盖 5 个场景、**22 项断言**：

```
场景 1：老固件 SHA1 + 新版终端接口
  [PASS] 识别机型                    xiaomi.router.ra04
  [PASS] 识别固件                    2.28.58
  [PASS] 判定算法为 SHA1             SHA1
  [PASS] 登录拿到 stok
  [PASS] 读到 WAN 速率
  [PASS] 读到在线数
  [PASS] 终端列表非空                4 台
  [PASS] 终端带实时速率
  [PASS] WiFi 频段数 = 3
  [PASS] WiFi 带密码字段
  [PASS] 网口 3 个
  [PASS] 改 WiFi 成功
  [PASS] 改完能读回

场景 2：新固件 SHA256
  [PASS] init_info 报 newEncryptMode=1
  [PASS] 直接判定为 SHA256
  [PASS] SHA256 登录成功
  [PASS] SHA256 下能读数据

场景 3：终端列表只走老接口
  [PASS] 回退到老接口并读到数据

场景 4：登录被拒的错误提示
  [PASS] 正确抛出认证异常
  [PASS] 错误信息含 401

场景 5：错误密码必须被拒
  [PASS] 正确拒绝错误密码
```

测试脚本自己管理模拟器进程（记录 PID 精确终止），跑完不留残留。

---

## 已知限制

- **不改固件，所以写操作受限于原厂开放的接口。**
  设备限速、端口转发、定时断网这类功能，原厂是通过 App + 小米云实现的，
  本地接口拿不到。需要这些得刷 OpenWrt 或开 SSH 另做一套。
- **WiFi 修改可能需要重启生效**，各家固件行为不一致，建议改完到原厂后台确认一下。
- **终端列表在不同固件上返回的详细程度不同。** 老固件可能少几个字段（比如接入方式）。
- **只做局域网访问，没有远程管理。** 这是有意的。

---

## 安全说明

- 管理密码**只存在内存里**，面板退出即清空，**不落盘**
- 抓包日志里的登录请求包含密码**哈希**（不是明文），但仍建议不要把 `logs/` 分享给别人
- 面板默认只监听 `127.0.0.1`；要用手机访问必须显式设 `MI_BIND=0.0.0.0`，
  此时会自动启用访问码
- **不会**修改路由器配置，除非你在面板里主动点了保存

---

## 路线图

- [ ] 设备限速 / 定时断网（需研究原厂接口或走 SSH）
- [ ] 端口转发规则管理
- [ ] 实时网速曲线（历史采样）
- [ ] 终端重命名、MAC 绑定
- [ ] 固件升级入口
- [ ] 更多机型适配（BE6500、AX6000、红米系列）
- [ ] 安卓 App

---

## 致谢

- **[Mastid/zte-router-manager](https://github.com/Mastid/zte-router-manager)** ——
  本项目的兼容层与抓包代理设计源自该项目。它面向中兴路由器，
  本项目把同样的三层架构平移到了小米体系上。
- **[小米路由器 API 文档](https://github.com/azwhikaru/xiaomi_router_api_document)** ——
  接口清单与字段说明
- **[新小米路由器登录算法详解](https://www.52pojie.cn/thread-1832133-1-10.html)** ——
  认证流程的逆向分析
- **[miwifi_router](https://github.com/tiejiang29/miwifi_router)** ——
  Home Assistant 集成，实测过的实现

## License

[MIT](LICENSE)
