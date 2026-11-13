# Storage-Health

飞牛存储健康监测 —— 面向 **飞牛 fnOS** 的第三方应用，集中查看 NAS 上硬盘、SSD、NVMe、eMMC 的健康状态。

<p align="center">
  <img src="docs/screenshot-light.png" alt="存储健康（浅色）" width="880">
</p>

<p align="center">
  <img src="docs/screenshot-dark.png" alt="存储健康（深色）" width="880">
</p>

> 截图使用内置的样例数据（`tools/preview.py`），不代表真实设备。

---

## 项目简介

`Storage-Health` 是一个飞牛（fnOS）应用：后端用 Python 标准库读取 `smartctl` 与内核 `sysfs`，
前端是一个不依赖构建工具的静态页面。它把散落在 SMART、`/proc/mdstat`、`/proc/mounts` 里的信息，
整理成「整体状态 → 磁盘 → 阵列 → 文件系统」四层视图。

eMMC 寿命（Life Time A/B、Pre EOL）的判读方式参考了 iStoreOS 的 eMMC-Health 插件，
并按 NAS 的多盘场景做了扩展（同时覆盖 SATA / SAS / USB / NVMe）。

---

## 功能特性

- **物理磁盘识别**：SATA / SAS / USB / NVMe / eMMC / SD，自动过滤分区、loop、dm、md 等虚拟设备
- **SMART 健康检测**：整体自检结果、温度、通电时间/次数、坏道相关属性（05/187/197/198/199）
- **SSD / NVMe 寿命**：已用寿命百分比、可用备用空间、介质错误、NVMe 关键警告位
- **eMMC 寿命**：`life_time` / `pre_eol_info` / `ext_csd rev`，读不到 debugfs 时自动降级
- **RAID 状态**：`/proc/mdstat` + `mdadm --detail`，显示阵列等级、成员、故障盘与重建进度
- **文件系统**：容量使用率、只读挂载告警、`btrfs device stats` 的 I/O 与校验错误计数
- **健康评分**：0–100 分 + 五档状态（健康 / 注意 / 警告 / 危险 / 未知），并给出中文处置建议
- **趋势曲线**：每块盘的温度与评分采样写入历史文件，详情页展示温度走势
- **SMART 自检**：页面内直接发起短自检 / 长自检 / 中止（需 root）
- **不唤醒休眠盘**：读取时使用 `smartctl -n standby`，休眠盘显示「休眠」而不是被唤醒
- **一键补依赖**：未安装 `smartmontools` 时，页面提示并提供一键安装（`apt-get`）

---

## 界面说明

| 区域 | 内容 |
| --- | --- |
| 顶部总览 | 综合评分、整体状态、磁盘数、总容量、最高温度、阵列数 |
| 告警条 | 只显示危险 / 警告级问题，点击可跳到对应磁盘详情 |
| 物理磁盘 | 卡片列表，可按 HDD / SSD / NVMe / eMMC 筛选，点击打开详情 |
| 磁盘详情 | 基础信息、异常项、温度趋势、SMART 属性表、自检按钮、`smartctl` 原始输出 |
| RAID 阵列 | 等级、状态、成员盘、故障数量、同步进度 |
| 文件系统 | 挂载点、容量条、已用/可用、btrfs 错误（悬停查看） |
| 运行日志 | 页脚「运行日志」，最近 400 行 |

页面支持浅色 / 深色主题（默认跟随系统），并适配移动端宽度。

---

## 目录结构

```text
Storage-Health/
├── manifest                  # 飞牛应用清单（名称、版本、端口）
├── app/
│   ├── server/
│   │   ├── app.py            # HTTP 服务与 JSON API
│   │   └── health.py         # 数据采集、评分、历史记录
│   ├── ui/                   # 桌面图标与入口配置
│   └── www/                  # 前端页面（index.html / style.css / app.js）
├── cmd/                      # 生命周期脚本（main 启动服务）
├── config/
│   ├── privilege             # 以 root 运行（读取 SMART 必需）
│   └── resource              # 数据共享声明
├── tools/
│   └── preview.py            # 本地界面预览（样例数据）
└── docs/                     # 截图
```

---

## 安装

### 1. 打包

```bash
# 在仓库上一级目录执行，产物为 Storage-Health.fpk
fnpack build Storage-Health
```

`fnpack` 由飞牛应用开发工具提供；也可以直接把本目录交给飞牛应用打包流程。

### 2. 安装

在飞牛「应用中心 → 手动安装」选择生成的 `.fpk`，或上传到 NAS 后由系统安装。
安装完成后，桌面会出现「存储健康」图标，入口地址为 `http://<NAS>:18207/`
（端口在 `manifest` 的 `service_port` 与 `app/ui/config` 的 `port` 中保持一致）。

### 3. 打开方式（桌面窗口，重要）

`app/ui/config` 决定飞牛怎么打开这个应用：

```json
"Storage-Health.Application": {
    "title": "存储健康",
    "icon": "images/icon_{0}.png",
    "type": "iframe",
    "protocol": "http",
    "port": "18207",
    "url": "/",
    "allUsers": false
}
```

- `type` 必须是 **`iframe`**，飞牛桌面才会用「应用窗口」在桌面内悬浮加载；
  写成 `url` 会变成浏览器新标签（甚至被拦截弹窗，看起来像「点了没反应」）。
- 桌面窗口用 `http://<NAS-IP>:18207/` 加载页面，所以服务必须监听 `0.0.0.0`（默认已是）。
  只监听 `127.0.0.1` 会导致窗口空白、点击无反应。
- 页面静态资源与接口都用相对路径，因此被挂在子路径下也能正常加载，且不发送
  `X-Frame-Options`，可安全内嵌。

**点了「打开」没反应的排查顺序**（SSH）：

```bash
cat /var/apps/Storage-Health/var/info.log        # 看服务是否启动、listen 是否为 1
ss -ltn | grep 18207                             # 应看到 0.0.0.0:18207
curl -I http://127.0.0.1:18207/                  # 应返回 200
curl -I http://<NAS-IP>:18207/                   # 局域网地址也要能通
```

若 `listen: 0`，先看日志里的 python 路径与异常。改过 `ui/config` 后必须重新打包安装
（`manifest` 的 `version` 要递增），覆盖安装后如果桌面入口还是旧的，在 NAS 上执行：

```bash
systemctl restart trim_app_center.service   # 刷新飞牛应用中心 / 桌面入口缓存
```

然后刷新浏览器页面再点「打开」。

### 4. 权限说明（重要）

读取 SMART 需要直接访问块设备，因此 `config/privilege` 使用：

```json
{
    "defaults": { "run-as": "root" },
    "username": "storage-health",
    "groupname": "storage-health"
}
```

- 以 root 运行的应用**无法上架飞牛官方应用中心**，只适合侧载 / 社区分发；
- 如果改成 `package`，页面仍可打开，但只显示容量、阵列与文件系统，SMART 全部为「未知」，
  页面会给出「应用未以 root 身份运行」的提示；
- 服务监听 `0.0.0.0`（桌面窗口需要），因此局域网内可直连 `http://<NAS-IP>:18207/`。
  该地址没有飞牛账号鉴权，请只在可信内网使用；写操作（自检、安装依赖）已加同源校验，
  降低被跨站伪造的风险。需要收紧时可设置 `APP_HOST=127.0.0.1`，但桌面窗口会无法加载。

### 5. 依赖

| 依赖 | 说明 |
| --- | --- |
| `python3` | 飞牛自带；脚本也会尝试 `/var/apps/python3xx/target/bin/python3` |
| `smartmontools` | 可选但强烈建议。安装脚本会尝试自动安装，页面也提供「一键安装」 |
| `mdadm` / `btrfs-progs` | 飞牛自带，用于阵列与文件系统信息 |

---

## 健康评分规则

评分从 100 分开始扣减，等级取「扣分项等级」与「总分等级」中更差的一个：

| 检查项 | 判定 |
| --- | --- |
| SMART 整体自检未通过 | 危险，-55 |
| 待映射扇区（197 / C5）> 0 | 危险，-40 起 |
| 重映射扇区（05）1–9 / ≥10 | 警告 -15 / 危险 -30 |
| 离线不可修正（198）> 0 | 警告 -20，≥10 危险 -35 |
| 无法修正读取（187）> 0 | 警告 -15 |
| 接口 CRC 错误（199）> 0 | 注意 -8（通常先换 SATA 线） |
| 已用寿命 ≥80% / ≥90% / ≥100% | 注意 / 警告 / 危险 |
| NVMe 备用空间低于阈值 | 警告；≤5% 危险 |
| NVMe 介质错误 > 0 | 警告 -25 |
| NVMe 关键警告位 | 危险 -40 |
| 温度超过机型阈值 | 注意 / 警告 / 危险 |
| 通电时间 ≥ 60000 小时 | 注意 -5 |
| eMMC Pre EOL 警告 / 危险 | 警告 / 危险 |
| eMMC 寿命消耗 ≥70% / ≥85% / ≥95% | 注意 / 警告 / 危险 |
| 阵列降级 / 未激活 / 有故障盘 | 危险 |
| 文件系统使用率 ≥80% / ≥90% / ≥95% | 注意 / 警告 / 危险 |
| btrfs 校验错误 / I/O 错误 | 危险 / 警告 |

总分等级：≥85 健康、≥65 注意、≥40 警告、其余危险。

> 这些阈值是通用经验值，不同厂商对 SMART 属性的定义存在差异，页面结果仅供参考，重要数据请保持多份备份。

---

## HTTP API

服务仅监听本机，供前端调用：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 整体快照（30 秒缓存） |
| GET | `/api/disk?name=sdb` | 单盘详情（SMART 属性表 + `smartctl -a` 原始输出） |
| GET | `/api/logs` | 最近日志 |
| GET | `/api/config` | 版本、端口、`smartctl` 路径等运行环境 |
| POST | `/api/refresh` | 强制重新扫描 |
| POST | `/api/selftest` | `{"name":"sdb","action":"short\|long\|abort"}` |
| POST | `/api/install-smartctl` | 尝试 `apt-get install smartmontools` |

---

## 环境变量

由 `cmd/main` 注入，也可以本地覆盖：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `APP_PORT` | `18207` | 监听端口 |
| `APP_HOST` | `0.0.0.0` | 监听地址（飞牛桌面窗口需要 0.0.0.0） |
| `APP_WWW_DIR` | `app/www` | 静态页面目录 |
| `APP_DATA_DIR` | `${TRIM_PKGVAR}/data` | 历史曲线目录 |
| `APP_CACHE_TTL` | `30` | 快照缓存秒数 |
| `APP_SMART_TIMEOUT` | `25` | 单次 `smartctl` 超时 |
| `APP_WAKE_DISKS` | `0` | 设为 `1` 时允许唤醒休眠硬盘读取 SMART |

---

## 本地预览

不需要真实磁盘即可调试界面：

```bash
python tools/preview.py
# 打开 http://127.0.0.1:18208/
```

样例数据覆盖健康 HDD、坏道警告盘、高磨损 NVMe、eMMC 与休眠盘五种场景，
以及 RAID 阵列、文件系统和详情弹层。

---

## 已知限制

- 深度休眠（USB 桥接、部分 SATA 待机）的磁盘可能完全读不到 SMART，此时显示「未知」；
- USB 硬盘盒需要 `-d sat` 之类的桥接参数，代码会依次尝试，仍失败时会给出提示；
- 部分企业级 SAS 盘的寿命与错误计数来自 SCSI 日志，字段完整度取决于固件；
- 应用以 root 运行，请只从可信来源安装，并注意 `manifest` 中的维护者信息。

---

## License

[MIT](LICENSE)
