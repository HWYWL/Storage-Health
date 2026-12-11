#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Storage-Health 数据采集模块（仅依赖 Python 标准库）。

采集范围：
1. 物理磁盘：SATA / SAS / USB / NVMe / eMMC / SD
2. SMART：smartctl -x -j，休眠盘用 -n standby 避免唤醒
3. eMMC 寿命：sysfs life_time / pre_eol_info，debugfs ext_csd 兜底
4. RAID：/proc/mdstat + mdadm --detail
5. 文件系统：/proc/mounts + statvfs + btrfs device stats
6. 历史：每块盘的温度 / 评分曲线，落在 ${APP_DATA_DIR}/history.json

对外接口：
    snapshot(force=False)      整体快照（带缓存）
    disk_detail(name)          单盘详情（SMART 属性表 + 原始输出）
    run_selftest(name, action) 启动 / 中止 SMART 自检
    install_smartmontools()    尝试安装 smartmontools
    logs()                     最近日志
"""

import collections
import json
import os
import re
import socket
import subprocess
import threading
import time

APP_VERSION = os.environ.get("APP_VERSION") or "1.0.4"
DEFAULT_DATA_DIR = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data")
)
DATA_DIR = os.environ.get("APP_DATA_DIR") or DEFAULT_DATA_DIR
HISTORY_FILE = os.path.join(DATA_DIR, "history.json")
BIN_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
CACHE_TTL = float(os.environ.get("APP_CACHE_TTL") or 30)
WAKE_DISKS = os.environ.get("APP_WAKE_DISKS") == "1"
SMART_TIMEOUT = int(os.environ.get("APP_SMART_TIMEOUT") or 25)
CMD_TIMEOUT = 6

RUN_ENV = {
    "PATH": BIN_PATH,
    "LANG": "C",
    "LC_ALL": "C",
    "HOME": "/root",
    "TERM": "dumb",
}

LEVEL_ORDER = {"unknown": 0, "normal": 1, "attention": 2, "warning": 3, "danger": 4}
LEVEL_TEXT = {
    "normal": "健康",
    "attention": "注意",
    "warning": "警告",
    "danger": "危险",
    "unknown": "未知",
}
KIND_TEXT = {
    "hdd": "HDD",
    "ssd": "SSD",
    "nvme": "NVMe",
    "emmc": "eMMC",
    "sdcard": "SD",
    "unknown": "Disk",
}
TRANSPORT_TEXT = {
    "sata": "SATA",
    "sas": "SAS",
    "usb": "USB",
    "nvme": "PCIe",
    "mmc": "MMC",
    "virtio": "VirtIO",
    "ide": "IDE",
    "unknown": "未知",
}
REAL_FS = {
    "ext2", "ext3", "ext4", "btrfs", "xfs", "f2fs", "vfat", "exfat",
    "ntfs", "ntfs3", "zfs", "iso9660", "udf",
}
SKIP_MOUNT_PREFIX = (
    "/var/lib/docker", "/var/lib/containers", "/var/lib/kubelet",
    "/var/lib/lxcfs", "/snap", "/proc", "/sys", "/dev",
)
SKIP_MOUNT_TYPES = ("squashfs", "tmpfs", "devtmpfs", "overlay", "aufs", "proc", "sysfs")

# ATA SMART 属性 ID -> (中文名, 内部键)
ATA_ATTRS = {
    1: ("底层读取错误率", "read_error_rate"),
    5: ("重映射扇区数", "reallocated"),
    9: ("通电时间", "power_on_hours"),
    12: ("通电次数", "power_cycles"),
    177: ("磨损范围", "wear_level"),
    187: ("无法修正的读取错误", "reported_uncorrect"),
    188: ("命令超时", "command_timeout"),
    190: ("气流温度", "airflow_temp"),
    194: ("温度", "temperature"),
    196: ("重映射事件数", "reallocated_events"),
    197: ("待映射扇区数", "pending"),
    198: ("离线不可修正扇区", "offline_uncorrectable"),
    199: ("接口 CRC 错误", "crc"),
    231: ("SSD 剩余寿命", "ssd_life"),
    233: ("介质磨损指数", "media_wearout"),
}

LOG = collections.deque(maxlen=400)
LOG_LOCK = threading.Lock()

_CACHE = {"ts": 0.0, "payload": None}
_CACHE_LOCK = threading.Lock()
_SCAN_LOCK = threading.Lock()
_SMART_CACHE = {}
_SMART_LOCK = threading.Lock()
_HISTORY = {"disks": {}}
_HISTORY_LOCK = threading.Lock()
_HISTORY_LOADED = False


# ------------------------------------------------------------------ 基础工具

def log(message):
    line = "%s %s" % (time.strftime("%H:%M:%S"), message)
    print(line, flush=True)
    with LOG_LOCK:
        LOG.append(line)


def logs():
    with LOG_LOCK:
        return list(LOG)


def which(name):
    for directory in BIN_PATH.split(":"):
        path = os.path.join(directory, name)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return ""


def read_text(path, default=""):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fp:
            return fp.read().strip()
    except OSError:
        return default


def read_int(path, default=0):
    text = read_text(path)
    if not text:
        return default
    try:
        return int(text.split()[0])
    except (ValueError, IndexError):
        return default


def first_text(paths):
    for path in paths:
        value = read_text(path)
        if value:
            return value.replace("\x00", "").strip()
    return ""


def run(cmd, timeout=CMD_TIMEOUT):
    """执行命令，返回 (code, stdout, stderr)，永不抛异常。"""
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            env=RUN_ENV,
            close_fds=True,
        )
        return (
            proc.returncode,
            proc.stdout.decode("utf-8", "replace"),
            proc.stderr.decode("utf-8", "replace"),
        )
    except subprocess.TimeoutExpired:
        return 124, "", "命令执行超时（%ss）" % timeout
    except FileNotFoundError:
        return 127, "", "命令不存在：%s" % (cmd[0] if cmd else "")
    except Exception as exc:  # noqa: BLE001
        return 1, "", str(exc)


def human_size(num):
    if not num or num <= 0:
        return "未知"
    units = ["B", "KB", "MB", "GB", "TB", "PB"]
    value = float(num)
    index = 0
    while value >= 1024.0 and index < len(units) - 1:
        value /= 1024.0
        index += 1
    if index >= 4:
        return "%.2f %s" % (value, units[index])
    if index >= 3:
        return "%.1f %s" % (value, units[index])
    return "%.0f %s" % (value, units[index])


def human_hours(hours):
    if hours is None:
        return "未知"
    try:
        hours = int(hours)
    except (TypeError, ValueError):
        return "未知"
    years = hours / 24.0 / 365.0
    if years >= 1:
        return "%d 小时（%.1f 年）" % (hours, years)
    return "%d 小时" % hours


def worst(*levels):
    best = "unknown"
    for level in levels:
        if LEVEL_ORDER.get(level, 0) > LEVEL_ORDER.get(best, 0):
            best = level
    return best


def level_from_score(score):
    """评分兜底：单项扣分都已带等级，这里只处理多项叠加后的整体劣化。"""
    if score is None:
        return "unknown"
    if score >= 85:
        return "normal"
    if score >= 65:
        return "attention"
    if score >= 40:
        return "warning"
    return "danger"


def _json_load(text):
    if not text:
        return None
    index = text.find("{")
    if index < 0:
        return None
    try:
        return json.loads(text[index:])
    except ValueError:
        try:
            return json.loads(text)
        except ValueError:
            return None


def _to_int(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        try:
            return int(float(text))
        except ValueError:
            return None


# ------------------------------------------------------------------ 磁盘枚举

def list_disk_names():
    try:
        entries = os.listdir("/sys/block")
    except OSError:
        return []
    names = []
    for name in sorted(entries):
        if name.startswith(("loop", "ram", "zram", "sr", "nbd", "fd", "dm-", "md")):
            continue
        if "boot" in name or "rpmb" in name:
            continue
        if not re.match(r"^(sd[a-z]+|nvme\d+n\d+|mmcblk\d+|vd[a-z]+|hd[a-z]+|xvd[a-z]+)$", name):
            continue
        if read_int("/sys/block/%s/size" % name) <= 0:
            continue
        names.append(name)
    return names


def transport_of(name):
    if name.startswith("nvme"):
        return "nvme"
    if name.startswith("mmcblk"):
        return "mmc"
    if name.startswith("vd"):
        return "virtio"
    if name.startswith("hd"):
        return "ide"
    real = os.path.realpath("/sys/block/%s/device" % name).lower()
    if "usb" in real:
        return "usb"
    if "sas" in real:
        return "sas"
    if "ata" in real or "sata" in real:
        return "sata"
    return "unknown"


def basic_disk(name):
    sysdir = "/sys/block/%s" % name
    devdir = "%s/device" % sysdir
    sectors = read_int("%s/size" % sysdir)
    size = sectors * 512 if sectors > 0 else 0
    transport = transport_of(name)
    rotational = read_int("%s/queue/rotational" % sysdir, -1)
    removable = read_int("%s/removable" % sysdir, 0)

    if name.startswith("nvme"):
        ctrl = "nvme0"
        match = re.match(r"^(nvme\d+)", name)
        if match:
            ctrl = match.group(1)
        model = first_text(["/sys/class/nvme/%s/model" % ctrl, "%s/model" % devdir])
        serial = first_text(["/sys/class/nvme/%s/serial" % ctrl, "%s/serial" % devdir])
        firmware = first_text(["/sys/class/nvme/%s/firmware_rev" % ctrl, "%s/firmware_rev" % devdir])
        vendor = "NVMe"
        kind = "nvme"
    elif name.startswith("mmcblk"):
        model = first_text(["%s/name" % devdir, "%s/type" % devdir])
        serial = first_text(["%s/serial" % devdir])
        firmware = first_text(["%s/fwrev" % devdir])
        mid = first_text(["%s/manfid" % devdir])
        vendor = mmc_vendor_name(mid)
        kind = "emmc" if os.path.exists("%s/life_time" % devdir) else "sdcard"
    else:
        model = first_text(["%s/model" % devdir])
        vendor = first_text(["%s/vendor" % devdir])
        serial = first_text(["%s/serial" % devdir, "%s/vpd_pg80" % devdir])
        firmware = first_text(["%s/rev" % devdir, "%s/firmware_rev" % devdir])
        if rotational == 0:
            kind = "ssd"
        else:
            kind = "hdd"

    return {
        "name": name,
        "dev": "/dev/%s" % name,
        "size": size,
        "size_text": human_size(size),
        "model": model or "未知型号",
        "vendor": vendor,
        "serial": serial,
        "firmware": firmware,
        "transport": transport,
        "transport_text": TRANSPORT_TEXT.get(transport, transport),
        "rotational": rotational,
        "removable": bool(removable),
        "kind": kind,
        "kind_text": KIND_TEXT.get(kind, "Disk"),
        "level": "unknown",
        "score": None,
        "health_text": "未知",
        "headline": "",
        "issues": [],
        "metrics": [],
        "mounts": [],
        "arrays": [],
        "temp": None,
        "power_on_hours": None,
        "power_cycles": None,
        "wear_used": None,
        "smart_available": False,
        "smart_passed": None,
        "smart_protocol": "",
        "smart_error": "",
        "standby": False,
        "self_test": None,
        "btrfs_errors": None,
    }


# ------------------------------------------------------------------ eMMC / SD

LIFE_RANGE = {
    0x01: "0%-10%", 0x02: "10%-20%", 0x03: "20%-30%", 0x04: "30%-40%",
    0x05: "40%-50%", 0x06: "50%-60%", 0x07: "60%-70%", 0x08: "70%-80%",
    0x09: "80%-90%", 0x0A: "90%-100%", 0x0B: "超过设计寿命",
}
LIFE_PERCENT = {
    0x01: 5, 0x02: 15, 0x03: 25, 0x04: 35, 0x05: 45, 0x06: 55,
    0x07: 65, 0x08: 75, 0x09: 85, 0x0A: 95, 0x0B: 100,
}
PRE_EOL_TEXT = {0x01: "正常", 0x02: "警告", 0x03: "危险"}
EXT_CSD_REV = {
    0x00: "1.0", 0x01: "1.1", 0x02: "1.2", 0x03: "1.3", 0x04: "1.4",
    0x05: "1.5", 0x06: "1.6", 0x07: "1.7", 0x08: "1.8",
}


def _hex_value(text):
    if not text:
        return None
    text = text.strip().split()[0]
    try:
        return int(text, 16)
    except ValueError:
        return None


def _mmc_extcsd_rev(name):
    """从 debugfs 的 ext_csd 里取 EXT_CSD_REV（byte 192）。"""
    card_path = os.path.realpath("/sys/block/%s/device" % name)
    card = os.path.basename(card_path)
    host = os.path.basename(os.path.dirname(card_path))
    if not card or not host:
        return None, ""
    for path in ("/sys/kernel/debug/%s/%s/ext_csd" % (host, card),):
        hexdump = read_text(path)
        if not hexdump:
            continue
        compact = re.sub(r"[^0-9a-fA-F]", "", hexdump)
        if len(compact) < 386:
            continue
        rev = _hex_value(compact[384:386])
        return rev, path
    return None, ""


MMC_MID = {
    0x01: "Panasonic",
    0x02: "Kingston",
    0x03: "Toshiba/Kioxia",
    0x04: "SanDisk/Western Digital",
    0x08: "Fujitsu",
    0x09: "ATP",
    0x0C: "Macronix",
    0x0D: "Winbond",
    0x0E: "Phison",
    0x0F: "SMI/Silicon Motion",
    0x10: "NEC/Renesas",
    0x11: "Toshiba/Kioxia",
    0x12: "GigaStone",
    0x13: "Micron",
    0x15: "Samsung",
    0x27: "Apacer",
    0x2C: "Micron",
    0x2D: "BIWIN",
    0x2E: "GigaDevice",
    0x2F: "Macronix",
    0x30: "Raysun",
    0x31: "Comay",
    0x37: "KingMax",
    0x44: "ATP",
    0x45: "SanDisk/Western Digital",
    0x5D: "Swissbit",
    0x70: "Kingston",
    0x88: "FORESEE/Longsys",
    0x90: "SK Hynix",
    0x9B: "YMTC",
    0x9F: "Kingston",
    0xD6: "FORESEE/Longsys",
    0xFE: "Micron/Numonyx",
}


def mmc_vendor_name(mid_text):
    if not mid_text:
        return ""
    value = _hex_value(mid_text) if mid_text.lower().startswith("0x") else _to_int(mid_text)
    if value is None:
        return mid_text
    name = MMC_MID.get(value)
    if name:
        return "%s（MID 0x%02x）" % (name, value)
    return "MID 0x%02x" % value


def read_mmc(name):
    devdir = "/sys/block/%s/device" % name
    life_raw = read_text("%s/life_time" % devdir)
    pre_raw = read_text("%s/pre_eol_info" % devdir)
    if not life_raw and not pre_raw:
        return None
    parts = life_raw.split()
    life_a = _hex_value(parts[0]) if len(parts) > 0 else None
    life_b = _hex_value(parts[1]) if len(parts) > 1 else None
    pre = _hex_value(pre_raw)
    rev, extcsd_path = _mmc_extcsd_rev(name)
    return {
        "life_a": life_a,
        "life_b": life_b,
        "life_a_range": LIFE_RANGE.get(life_a, "未知"),
        "life_b_range": LIFE_RANGE.get(life_b, "未知"),
        "life_a_percent": LIFE_PERCENT.get(life_a, 0),
        "life_b_percent": LIFE_PERCENT.get(life_b, 0),
        "pre_eol": pre,
        "pre_eol_text": PRE_EOL_TEXT.get(pre, "未知"),
        "ext_csd_rev": EXT_CSD_REV.get(rev, "未知"),
        "ext_csd_path": extcsd_path,
        "manfid": read_text("%s/manfid" % devdir),
        "oemid": read_text("%s/oemid" % devdir),
        "date": read_text("%s/date" % devdir),
    }


# ------------------------------------------------------------------ SMART 解析

def smart_binary():
    return which("smartctl")


def _has_smart(data):
    if not isinstance(data, dict):
        return False
    for key in (
        "smart_status",
        "ata_smart_attributes",
        "nvme_smart_health_information_log",
        "scsi_error_counter_log",
        "scsi_grown_defect_list",
        "ata_smart_data",
    ):
        if key in data:
            return True
    return False


def smart_read(dev, transport):
    """读取一块盘的 SMART JSON，返回 dict。"""
    binary = smart_binary()
    if not binary:
        return {"available": False, "error": "未安装 smartmontools", "data": None}

    base = [binary, "-x", "-j", "-T", "permissive"]
    if not WAKE_DISKS:
        base += ["-n", "standby"]

    attempts = [[]]
    if transport == "usb":
        attempts = [["-d", "sat"], ["-d", "usbjmicron"], ["-d", "usbcypress"], []]
    elif transport == "sas":
        attempts = [[], ["-d", "scsi"]]

    last_error = ""
    raw = ""
    for extra in attempts:
        code, out, err = run(base + extra + [dev], timeout=SMART_TIMEOUT)
        raw = out or err
        data = _json_load(out)
        if data is None:
            detail = (err or out or "").strip()[:400]
            if "Permission denied" in detail or "Operation not permitted" in detail:
                detail = "权限不足，无法读取 SMART（smartctl 需要 root 权限）"
            last_error = detail or "smartctl 输出无法解析"
            continue
        info = data.get("smartctl") or {}
        exit_status = _to_int(info.get("exit_status")) or 0
        if code == 2 or (exit_status & 2):
            return {"available": True, "standby": True, "data": data, "error": ""}
        if _has_smart(data):
            return {"available": True, "standby": False, "data": data, "error": ""}
        messages = info.get("messages") or []
        text = "; ".join(
            str(item.get("string") or "") for item in messages if isinstance(item, dict)
        ).strip()
        if text:
            last_error = text[:400]
    return {
        "available": True,
        "standby": False,
        "data": None,
        "error": last_error or "无法读取 SMART 数据",
    }


def _attr_table(data):
    rows = (data.get("ata_smart_attributes") or {}).get("table") or []
    table = []
    by_id = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        attr_id = _to_int(row.get("id"))
        if attr_id is None:
            continue
        raw = row.get("raw") or {}
        raw_value = _to_int(raw.get("value"))
        entry = {
            "id": attr_id,
            "name": str(row.get("name") or ""),
            "value": _to_int(row.get("value")),
            "worst": _to_int(row.get("worst")),
            "thresh": _to_int(row.get("thresh")),
            "raw": raw_value,
            "raw_text": str(raw.get("string") or ("" if raw_value is None else raw_value)),
            "failed": str(row.get("when_failed") or ""),
            "label": ATA_ATTRS.get(attr_id, ("", ""))[0],
        }
        table.append(entry)
        by_id[attr_id] = entry
    return table, by_id


def parse_smart(data):
    """把 smartctl JSON 归一成统一字段。"""
    s = {
        "protocol": "",
        "health": None,
        "temp": None,
        "power_on_hours": None,
        "power_cycles": None,
        "reallocated": None,
        "pending": None,
        "offline_uncorrectable": None,
        "reported_uncorrect": None,
        "crc": None,
        "command_timeout": None,
        "wear_used": None,
        "percentage_used": None,
        "available_spare": None,
        "spare_threshold": None,
        "critical_warning": 0,
        "media_errors": None,
        "grown_defects": None,
        "uncorrected_read": None,
        "uncorrected_write": None,
        "rotation_rate": None,
        "form_factor": "",
        "firmware": "",
        "model": "",
        "serial": "",
        "capacity": None,
        "smartctl_version": "",
        "attributes": [],
    }

    info = data.get("smartctl") or {}
    version = info.get("version")
    if isinstance(version, list) and version:
        s["smartctl_version"] = str(version[0])
    device = data.get("device") or {}
    s["protocol"] = str(device.get("type") or "").lower()
    if s["protocol"] == "sat" or s["protocol"] == "ata":
        s["protocol_text"] = "SATA"
    elif s["protocol"] == "nvme":
        s["protocol_text"] = "NVMe"
    elif s["protocol"] == "scsi":
        s["protocol_text"] = "SCSI/SAS"
    else:
        s["protocol_text"] = s["protocol"] or "未知"

    passed = (data.get("smart_status") or {}).get("passed")
    if passed is not None:
        s["health"] = bool(passed)

    temp = (data.get("temperature") or {}).get("current")
    s["temp"] = _to_int(temp)

    s["power_on_hours"] = _to_int((data.get("power_on_time") or {}).get("hours"))
    s["power_cycles"] = _to_int(data.get("power_cycle_count"))

    table, by_id = _attr_table(data)
    s["attributes"] = table

    def attr(attr_id):
        item = by_id.get(attr_id)
        if not item:
            return None
        return item["raw"]

    s["reallocated"] = attr(5)
    s["reported_uncorrect"] = attr(187)
    s["command_timeout"] = attr(188)
    s["pending"] = attr(197)
    s["offline_uncorrectable"] = attr(198)
    s["crc"] = attr(199)
    if s["power_on_hours"] is None:
        s["power_on_hours"] = attr(9)
    if s["power_cycles"] is None:
        s["power_cycles"] = attr(12)
    if s["temp"] is None:
        s["temp"] = attr(194) or attr(190)

    # SSD 磨损：优先用归一化 VALUE（100 = 全新），换算成已用百分比
    worn = None
    for attr_id in (231, 177, 233):
        item = by_id.get(attr_id)
        if not item:
            continue
        if attr_id == 233:
            raw = item["raw"]
            if raw is None:
                continue
            worn = 100 - int(raw) if raw <= 100 else None
        else:
            value = item["value"]
            if value is None:
                continue
            worn = max(0, 100 - int(value))
        if worn is not None:
            break
    s["wear_used"] = worn

    nvme = data.get("nvme_smart_health_information_log") or {}
    if nvme:
        s["protocol_text"] = "NVMe"
        s["percentage_used"] = _to_int(nvme.get("percentage_used"))
        s["available_spare"] = _to_int(nvme.get("available_spare"))
        s["spare_threshold"] = _to_int(nvme.get("available_spare_threshold"))
        s["media_errors"] = _to_int(nvme.get("media_errors"))
        s["critical_warning"] = _to_int(nvme.get("critical_warning")) or 0
        if s["temp"] is None:
            s["temp"] = _to_int(nvme.get("temperature"))
        if s["power_on_hours"] is None:
            s["power_on_hours"] = _to_int(nvme.get("power_on_hours"))
        if s["power_cycles"] is None:
            s["power_cycles"] = _to_int(nvme.get("power_cycles"))
        if s["percentage_used"] is not None:
            s["wear_used"] = s["percentage_used"]
        if s["critical_warning"] == 0 and s["health"] is None:
            s["health"] = True

    scsi = data.get("scsi_error_counter_log") or {}
    read = (scsi.get("read") or {}).get("total_uncorrected_errors")
    write = (scsi.get("write") or {}).get("total_uncorrected_errors")
    s["uncorrected_read"] = _to_int(read)
    s["uncorrected_write"] = _to_int(write)
    s["grown_defects"] = _to_int(data.get("scsi_grown_defect_list"))

    s["rotation_rate"] = _to_int(data.get("rotation_rate"))
    s["form_factor"] = str((data.get("form_factor") or {}).get("name") or "")
    s["firmware"] = str(data.get("firmware_version") or "")
    s["model"] = str(data.get("model_name") or data.get("device", {}).get("name") or "")
    s["serial"] = str(data.get("serial_number") or "")
    s["capacity"] = _to_int((data.get("user_capacity") or {}).get("bytes"))
    s["self_test"] = parse_self_test(data)
    return s


def parse_self_test(data):
    """解析最近一次 / 进行中的 SMART 自检。"""
    result = None
    ata_status = ((data.get("ata_smart_data") or {}).get("self_test") or {}).get("status") or {}
    if ata_status:
        result = {
            "running": bool(ata_status.get("remaining_percent")),
            "status": str(ata_status.get("string") or ""),
            "passed": ata_status.get("passed"),
            "remaining": _to_int(ata_status.get("remaining_percent")),
            "type": "",
            "hours": None,
        }

    table = ((data.get("ata_smart_self_test_log") or {}).get("standard") or {}).get("table") or []
    last = None
    for row in table:
        if not isinstance(row, dict):
            continue
        item = {
            "type": str((row.get("type") or {}).get("string") or ""),
            "status": str((row.get("status") or {}).get("string") or ""),
            "passed": (row.get("status") or {}).get("passed"),
            "hours": _to_int(row.get("lifetime_hours")),
            "remaining": _to_int((row.get("status") or {}).get("remaining_percent")),
        }
        if last is None or (item["hours"] or 0) >= (last["hours"] or 0):
            last = item
    if last and (not result or not result.get("status")):
        result = {
            "running": False,
            "status": last["status"],
            "passed": last["passed"],
            "remaining": last["remaining"],
            "type": last["type"],
            "hours": last["hours"],
        }
    elif last and result:
        result["type"] = last["type"]
        result["hours"] = last["hours"]
        if not result.get("passed") and last.get("passed") is not None:
            result["passed"] = last["passed"]
        if not result.get("status"):
            result["status"] = last["status"]

    nvme_log = data.get("nvme_self_test_log") or {}
    if nvme_log and not result:
        result = {
            "running": bool(nvme_log.get("current_operation")),
            "status": str(nvme_log.get("current_operation") or ""),
            "passed": None,
            "remaining": None,
            "type": "",
            "hours": None,
        }
    return result


# ------------------------------------------------------------------ 健康评估

def _metric(label, value, level="normal", hint=""):
    return {"label": label, "value": value, "level": level, "hint": hint}


def _temp_thresholds(kind):
    if kind in ("hdd",):
        return 50, 55, 62
    if kind in ("ssd", "nvme"):
        return 65, 72, 82
    if kind in ("emmc", "sdcard"):
        return 60, 70, 80
    return 55, 65, 75


def evaluate_smart(disk, smart):
    """根据 SMART 数据计算评分、等级与问题列表。"""
    score = 100
    level = "normal"
    issues = []

    def penalty(sev, points, text):
        nonlocal score, level
        score = max(0, score - points)
        level = worst(level, sev)
        if text and text not in [item["text"] for item in issues]:
            issues.append({"level": sev, "text": text})

    disk["smart_available"] = True
    disk["smart_passed"] = smart.get("health")
    disk["smart_protocol"] = smart.get("protocol_text") or ""
    disk["temp"] = smart.get("temp")
    disk["power_on_hours"] = smart.get("power_on_hours")
    disk["power_cycles"] = smart.get("power_cycles")
    disk["wear_used"] = smart.get("wear_used")
    disk["self_test"] = smart.get("self_test")

    if smart.get("model") and disk.get("model") in ("未知型号", "", None):
        disk["model"] = smart["model"]
    if smart.get("serial") and not disk.get("serial"):
        disk["serial"] = smart["serial"]
    if smart.get("firmware") and not disk.get("firmware"):
        disk["firmware"] = smart["firmware"]

    if smart.get("health") is False:
        penalty("danger", 55, "SMART 整体自检未通过，硬盘即将失效")

    pending = smart.get("pending")
    if pending:
        penalty("danger", min(60, 40 + pending), "存在 %d 个待映射扇区，读取可能报错" % pending)
    reallocated = smart.get("reallocated")
    if reallocated:
        if reallocated >= 10:
            penalty("danger", 30, "重映射扇区 %d 个，磁盘介质已明显劣化" % reallocated)
        else:
            penalty("warning", 15, "重映射扇区 %d 个，建议关注变化趋势" % reallocated)
    offline = smart.get("offline_uncorrectable")
    if offline:
        sev = "danger" if offline >= 10 else "warning"
        penalty(sev, 20 if offline < 10 else 35, "离线不可修正扇区 %d 个" % offline)
    reported = smart.get("reported_uncorrect")
    if reported:
        penalty("warning", 15, "无法修正的读取错误 %d 次" % reported)
    crc = smart.get("crc")
    if crc:
        penalty("attention", 8, "接口 CRC 错误 %d 次，建议更换 SATA 数据线" % crc)
    timeout = smart.get("command_timeout")
    if timeout:
        penalty("attention", 6, "命令超时 %d 次，可能与线材或供电有关" % timeout)

    wear = smart.get("wear_used")
    if wear is not None:
        wear = max(0, min(120, int(wear)))
        if wear >= 100:
            penalty("danger", 40, "已用寿命达到 %d%%，超出设计寿命" % wear)
        elif wear >= 90:
            penalty("warning", 25, "已用寿命 %d%%，接近寿命末期" % wear)
        elif wear >= 80:
            penalty("attention", 12, "已用寿命 %d%%，建议开始规划更换" % wear)

    spare = smart.get("available_spare")
    threshold = smart.get("spare_threshold")
    if spare is not None:
        if spare <= 5:
            penalty("danger", 30, "可用备用空间仅剩 %d%%" % spare)
        elif threshold is not None and spare <= threshold + 5:
            penalty("warning", 18, "可用备用空间 %d%%，低于预警阈值" % spare)

    media_errors = smart.get("media_errors")
    if media_errors:
        penalty("warning", 25, "NVMe 介质错误 %d 次" % media_errors)

    critical = smart.get("critical_warning") or 0
    if critical:
        flags = []
        if critical & 0x01:
            flags.append("备用空间低于阈值")
        if critical & 0x02:
            flags.append("温度超限")
        if critical & 0x04:
            flags.append("可靠性降低")
        if critical & 0x08:
            flags.append("进入只读模式")
        if critical & 0x10:
            flags.append("易失缓存备份失败")
        penalty("danger", 40, "NVMe 关键警告：" + ("、".join(flags) or str(critical)))

    if smart.get("grown_defects"):
        penalty("warning", 20, "SCSI 增长缺陷表 %d 项" % smart["grown_defects"])

    temp = smart.get("temp")
    attention_temp, warn_temp, danger_temp = _temp_thresholds(disk["kind"])
    if temp:
        if temp >= danger_temp:
            penalty("danger", 30, "温度 %d°C 过高，请检查散热与风道" % temp)
        elif temp >= warn_temp:
            penalty("warning", 18, "温度 %d°C 偏高" % temp)
        elif temp >= attention_temp:
            penalty("attention", 8, "温度 %d°C，略高于常规区间" % temp)

    hours = smart.get("power_on_hours")
    if hours and hours >= 60000:
        penalty("attention", 5, "通电时间 %s，属于高龄硬盘" % human_hours(hours))

    # 指标卡片
    if disk["kind"] == "nvme" or smart.get("percentage_used") is not None:
        disk["metrics"] = [
            _metric("已用寿命", ("%d%%" % wear) if wear is not None else "未知",
                    _wear_level(wear), "设计寿命消耗"),
            _metric("备用空间", ("%d%%" % spare) if spare is not None else "未知",
                    "normal" if spare is None or spare > 20 else "attention", "NAND 备用块"),
            _metric("介质错误", str(media_errors if media_errors is not None else 0),
                    "normal" if not media_errors else "warning", "累计不可修正错误"),
            _metric("温度", ("%d°C" % temp) if temp else "未知",
                    _temp_level(disk["kind"], temp), "当前温度"),
        ]
    else:
        disk["metrics"] = [
            _metric("重映射扇区", str(reallocated if reallocated is not None else "-"),
                    "normal" if not reallocated else ("warning" if reallocated < 10 else "danger"), "05 坏道"),
            _metric("待映射扇区", str(pending if pending is not None else "-"),
                    "normal" if not pending else "danger", "C5 危险项"),
            _metric("通电时间", human_hours(hours), "normal" if not hours or hours < 60000 else "attention", "累计使用"),
            _metric("温度", ("%d°C" % temp) if temp else "未知",
                    _temp_level(disk["kind"], temp), "当前温度"),
        ]

    score = max(0, min(100, score))
    disk["score"] = score
    disk["level"] = worst(level, level_from_score(score))
    disk["issues"] = issues
    disk["headline"] = _headline(disk["level"], issues)


def _wear_level(percent):
    if percent is None:
        return "unknown"
    if percent >= 95:
        return "danger"
    if percent >= 85:
        return "warning"
    if percent >= 70:
        return "attention"
    return "normal"


def _temp_level(kind, temp):
    if not temp:
        return "unknown"
    attention, warn, danger = _temp_thresholds(kind)
    if temp >= danger:
        return "danger"
    if temp >= warn:
        return "warning"
    if temp >= attention:
        return "attention"
    return "normal"


def _mmc_score(wear):
    """eMMC 评分与寿命档位对齐：磨损越高，评分单调下降。"""
    if wear is None:
        return None
    wear = max(0, min(100, wear))
    if wear <= 60:
        return int(round(100 - wear * 0.2))
    if wear <= 85:
        return int(round(88 - (wear - 60) * 0.72))
    if wear <= 95:
        return int(round(70 - (wear - 85) * 2.0))
    return int(round(max(20, 50 - (wear - 95) * 3.0)))


def evaluate_mmc(disk, mmc):
    if not mmc:
        disk["level"] = "unknown"
        disk["score"] = None
        disk["headline"] = "该存储设备不支持寿命读取"
        disk["health_text"] = "未知"
        disk["metrics"] = [
            _metric("容量", disk["size_text"], "normal", "设备容量"),
            _metric("类型", disk["kind_text"], "normal", "存储介质"),
        ]
        return

    score = 100
    level = "normal"
    issues = []

    def penalty(sev, points, text):
        nonlocal score, level
        score = max(0, score - points)
        level = worst(level, sev)
        if text:
            issues.append({"level": sev, "text": text})

    if mmc["pre_eol"] == 0x03:
        penalty("danger", 60, "Pre EOL 已进入「危险」区间，请立即备份并准备更换")
    elif mmc["pre_eol"] == 0x02:
        penalty("warning", 35, "Pre EOL 进入「警告」区间，寿命接近末期")

    wear = max(mmc["life_a_percent"], mmc["life_b_percent"])
    if wear >= 95:
        penalty("danger", 40, "寿命消耗已达 %d%%" % wear)
    elif wear >= 85:
        penalty("warning", 25, "寿命消耗 %d%%，接近设计寿命" % wear)
    elif wear >= 70:
        penalty("attention", 12, "寿命消耗 %d%%，建议减少高频写入" % wear)

    disk["score"] = _mmc_score(wear)
    disk["level"] = level
    disk["issues"] = issues
    disk["headline"] = _headline(disk["level"], issues)
    disk["wear_used"] = wear
    disk["mmc"] = mmc
    disk["metrics"] = [
        _metric("Life Time A", mmc["life_a_range"], "normal" if wear < 70 else "attention", "寿命估算 A"),
        _metric("Life Time B", mmc["life_b_range"], "normal" if wear < 70 else "attention", "寿命估算 B"),
        _metric("Pre EOL", mmc["pre_eol_text"],
                {"正常": "normal", "警告": "warning", "危险": "danger"}.get(mmc["pre_eol_text"], "unknown"),
                "寿命终止预警"),
        _metric("容量", disk["size_text"], "normal", "设备容量"),
    ]


def _headline(level, issues):
    if level == "danger":
        return issues[0]["text"] if issues else "存在严重风险，请立即备份数据"
    if level == "warning":
        return issues[0]["text"] if issues else "存在异常指标，建议尽快备份"
    if level == "attention":
        return issues[0]["text"] if issues else "有轻微异常，建议持续观察"
    if level == "normal":
        return "运行状态良好"
    return "无法读取健康数据"


# ------------------------------------------------------------------ RAID / 文件系统

MDSTAT_DEV_RE = re.compile(r"([A-Za-z0-9_\-]+)\[(\d+)\](?:\(([A-Z])\))?")
MDSTAT_LEVEL_RE = re.compile(r"\b(raid\d+|linear|multipath)\b")


def parse_mdstat():
    text = read_text("/proc/mdstat")
    arrays = collections.OrderedDict()
    current = None
    for line in text.splitlines():
        match = re.match(r"^(md\d+)\s*:\s*(.*)$", line)
        if match:
            name, rest = match.group(1), match.group(2)
            level_match = MDSTAT_LEVEL_RE.search(rest)
            level = level_match.group(1) if level_match else ""
            members = []
            for dev, slot, flag in MDSTAT_DEV_RE.findall(rest.split("super")[0]):
                members.append({"dev": "/dev/%s" % dev, "slot": int(slot), "flag": flag or ""})
            current = {
                "name": name,
                "dev": "/dev/%s" % name,
                "level": level,
                "state": "active" if "active" in rest else ("inactive" if "inactive" in rest else ""),
                "members": members,
                "blocks": 0,
                "raid_devices": len(members),
                "active_devices": len(members),
                "up_map": "",
                "sync": None,
            }
            arrays[name] = current
            continue
        if current is None:
            continue
        stripped = line.strip()
        if not stripped:
            current = None
            continue
        blocks = re.match(r"^(\d+)\s+blocks", stripped)
        if blocks:
            current["blocks"] = int(blocks.group(1))
        counts = re.search(r"\[(\d+)/(\d+)\]", stripped)
        if counts:
            current["raid_devices"] = int(counts.group(1))
            current["active_devices"] = int(counts.group(2))
        upmap = re.search(r"\[([U_]+)\]", stripped)
        if upmap:
            current["up_map"] = upmap.group(1)
        sync = re.search(r"\[[=>.\s]+\]\s+(\w+)\s*=\s*([\d.]+)%", stripped)
        if sync:
            current["sync"] = {"action": sync.group(1), "percent": float(sync.group(2))}
        elif re.search(r"\b(recovery|resync|reshape|check)\b", stripped):
            action = re.search(r"\b(recovery|resync|reshape|check)\b", stripped).group(1)
            current["sync"] = {"action": action, "percent": None}
    return arrays


def parse_mdadm_detail(dev):
    code, out, _err = run([which("mdadm"), "--detail", dev], timeout=CMD_TIMEOUT)
    if code != 0 or not out:
        return None
    info = {}
    rows = []
    for line in out.splitlines():
        if ":" in line and not re.match(r"^\s*\d+\s", line):
            key, value = line.split(":", 1)
            info[key.strip().lower()] = value.strip()
        elif re.match(r"^\s*\d+\s+\d+\s+\d+\s+\d+\s", line):
            parts = line.split()
            if len(parts) >= 6:
                rows.append({
                    "slot": _to_int(parts[0]),
                    "state": " ".join(parts[4:-1]),
                    "dev": parts[-1],
                })
    return {"info": info, "members": rows}


def collect_arrays(known_names, disks_by_name):
    arrays = []
    entries = parse_mdstat()
    mdadm = which("mdadm")
    for name, item in entries.items():
        detail = parse_mdadm_detail(item["dev"]) if mdadm else None
        info = (detail or {}).get("info") or {}
        level = item["level"] or info.get("raid level", "")
        state = item["state"]
        raid_devices = item["raid_devices"]
        active_devices = item["active_devices"]
        failed_devices = 0
        spare_devices = 0
        array_size = item["blocks"] * 1024

        if info:
            state = info.get("state", state)
            raid_devices = _to_int(info.get("raid devices")) or raid_devices
            active_devices = _to_int(info.get("active devices")) or active_devices
            failed_devices = _to_int(info.get("failed devices")) or 0
            spare_devices = _to_int(info.get("spare devices")) or 0
            size_text = info.get("array size") or ""
            match = re.match(r"([\d.]+\s*\w+)", size_text)
            if match:
                array_size = array_size or 0

        members = []
        detail_rows = {row["dev"]: row for row in (detail or {}).get("members", [])}
        for member in item["members"]:
            dev = member["dev"]
            row = detail_rows.get(dev) or {}
            state_text = row.get("state") or ""
            if not state_text:
                state_text = {"F": "faulty", "S": "spare"}.get(member["flag"], "active sync")
            disk_name = disk_of_partition(os.path.basename(dev), known_names)
            members.append({
                "dev": dev,
                "slot": member["slot"],
                "state": state_text,
                "disk": disk_name,
                "faulty": "faulty" in state_text.lower() or member["flag"] == "F",
            })

        missing = max(0, raid_devices - active_devices)
        issues = []
        level_tag = "normal"
        if state == "inactive" or not item["active_devices"]:
            level_tag = "danger"
            issues.append({"level": "danger", "text": "阵列 %s 未激活，数据不可用" % name})
        if missing:
            level_tag = "danger"
            issues.append({"level": "danger", "text": "阵列 %s 降级，缺少 %d 块成员盘" % (name, missing)})
        if failed_devices:
            level_tag = "danger"
            issues.append({"level": "danger", "text": "阵列 %s 有 %d 块故障盘" % (name, failed_devices)})
        sync = item["sync"]
        if sync and level_tag == "normal":
            level_tag = "attention"
            percent_text = ("%.1f%%" % sync["percent"]) if sync.get("percent") is not None else "进行中"
            issues.append({"level": "attention", "text": "阵列 %s 正在 %s（%s）" % (name, sync["action"], percent_text)})

        arrays.append({
            "name": name,
            "dev": item["dev"],
            "level": level,
            "level_text": (level or "").upper().replace("RAID", "RAID ").replace("  ", " ").strip(),
            "state": state or "未知",
            "size": array_size,
            "size_text": human_size(array_size) if array_size else "未知",
            "raid_devices": raid_devices,
            "active_devices": active_devices,
            "failed_devices": failed_devices,
            "spare_devices": spare_devices,
            "up_map": item["up_map"],
            "members": members,
            "sync": sync,
            "level_tag": level_tag,
            "issues": issues,
        })

    for array in arrays:
        for member in array["members"]:
            disk = disks_by_name.get(member["disk"])
            if disk and array["name"] not in disk["arrays"]:
                disk["arrays"].append(array["name"])
    return arrays


def disk_of_partition(dev_name, known_names):
    """分区名（sda2 / nvme0n1p1）-> 整盘名，找不到返回空。"""
    if not dev_name:
        return ""
    if dev_name in known_names:
        return dev_name
    if os.path.exists("/sys/class/block/%s/partition" % dev_name):
        base = re.sub(r"p?\d+$", "", dev_name)
        if base in known_names:
            return base
    return ""


def resolve_backing(name, known, depth=0):
    """dm / md / 分区 -> 底层物理盘集合。"""
    if not name or depth > 5:
        return set()
    if name in known:
        return {name}
    if os.path.exists("/sys/class/block/%s/partition" % name):
        base = re.sub(r"p?\d+$", "", name)
        if base in known:
            return {base}
    slaves_dir = "/sys/class/block/%s/slaves" % name
    result = set()
    if os.path.isdir(slaves_dir):
        try:
            children = os.listdir(slaves_dir)
        except OSError:
            children = []
        for child in children:
            result |= resolve_backing(child, known, depth + 1)
    if result:
        return result
    if os.path.exists("/sys/class/block/%s/partition" % name):
        base = re.sub(r"p?\d+$", "", name)
        if base in known:
            return {base}
    return set()


def read_mounts():
    items = []
    for line in read_text("/proc/mounts").splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        source = parts[0].replace("\\040", " ").replace("\\011", "\t")
        mount = parts[1].replace("\\040", " ").replace("\\011", "\t")
        fstype = parts[2]
        options = parts[3]
        items.append({"source": source, "mount": mount, "fstype": fstype, "options": options})
    return items


def collect_filesystems(known_disks, arrays_by_name):
    mounts = read_mounts()
    array_names = set(arrays_by_name)
    grouped = collections.OrderedDict()
    for item in mounts:
        fstype = item["fstype"]
        if fstype in SKIP_MOUNT_TYPES or fstype not in REAL_FS:
            continue
        mount = item["mount"]
        if any(mount == prefix or mount.startswith(prefix + "/") for prefix in SKIP_MOUNT_PREFIX):
            continue
        source = item["source"]
        if not source.startswith("/dev/"):
            continue
        try:
            stat = os.statvfs(mount)
        except OSError:
            continue
        total = stat.f_blocks * stat.f_frsize
        if total <= 0:
            continue
        free = stat.f_bavail * stat.f_frsize
        used = total - stat.f_bfree * stat.f_frsize
        percent = round(used * 100.0 / total, 1) if total else 0
        key = source
        existing = grouped.get(key)
        if existing and len(existing["mount"]) <= len(mount):
            continue
        base = os.path.basename(source)
        backing = resolve_backing(base, known_disks)
        grouped[key] = {
            "source": source,
            "device": base,
            "mount": mount,
            "fstype": fstype,
            "total": total,
            "total_text": human_size(total),
            "used": used,
            "used_text": human_size(used),
            "free": free,
            "free_text": human_size(free),
            "percent": percent,
            "read_only": "ro" in item["options"].split(","),
            "disks": sorted(backing),
            "array": base if base in array_names else "",
            "level": "normal",
            "issues": [],
            "errors": None,
        }

    filesystems = list(grouped.values())
    btrfs = which("btrfs")
    btrfs_error_total = {}
    if btrfs:
        for fs in filesystems:
            if fs["fstype"] != "btrfs":
                continue
            code, out, err = run([btrfs, "device", "stats", fs["mount"]], timeout=CMD_TIMEOUT)
            if code != 0:
                continue
            errors = {}
            for line in out.splitlines():
                match = re.match(r"^\[(.+?)\]\.(\w+)\s+(\d+)$", line.strip())
                if not match:
                    continue
                dev, key, value = match.group(1), match.group(2), int(match.group(3))
                errors.setdefault(dev, {})[key] = value
            if not errors:
                continue
            totals = {"read_io_errs": 0, "write_io_errs": 0, "flush_io_errs": 0,
                      "corruption_errs": 0, "generation_errs": 0}
            dev_map = {}
            for dev, counts in errors.items():
                dev_map[dev] = counts
                for key in totals:
                    totals[key] += counts.get(key, 0)
                for disk in resolve_backing(os.path.basename(dev), known_disks):
                    bucket = btrfs_error_total.setdefault(disk, dict(totals))
                    for key in totals:
                        bucket[key] = bucket.get(key, 0) + counts.get(key, 0)
            fs["errors"] = {"devices": dev_map, "total": totals}
            bad = totals["corruption_errs"] + totals["generation_errs"]
            io_errors = totals["read_io_errs"] + totals["write_io_errs"] + totals["flush_io_errs"]
            if bad:
                fs["level"] = "danger"
                fs["issues"].append({"level": "danger", "text": "Btrfs 校验错误 %d 次，可能存在静默损坏" % bad})
            elif io_errors:
                fs["level"] = "warning"
                fs["issues"].append({"level": "warning", "text": "Btrfs I/O 错误 %d 次" % io_errors})

    for fs in filesystems:
        if fs["percent"] >= 95:
            fs["level"] = worst(fs["level"], "danger")
            fs["issues"].append({"level": "danger", "text": "空间使用率 %.0f%%，几乎写满" % fs["percent"]})
        elif fs["percent"] >= 90:
            fs["level"] = worst(fs["level"], "warning")
            fs["issues"].append({"level": "warning", "text": "空间使用率 %.0f%%，建议清理" % fs["percent"]})
        elif fs["percent"] >= 80:
            fs["level"] = worst(fs["level"], "attention")
            fs["issues"].append({"level": "attention", "text": "空间使用率 %.0f%%" % fs["percent"]})
        if fs["read_only"] and fs["fstype"] == "btrfs":
            fs["level"] = worst(fs["level"], "warning")
            fs["issues"].append({"level": "warning", "text": "文件系统以只读方式挂载"})

    return filesystems, btrfs_error_total


# ------------------------------------------------------------------ 历史曲线

def _load_history():
    global _HISTORY, _HISTORY_LOADED
    if _HISTORY_LOADED:
        return
    _HISTORY_LOADED = True
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as fp:
            data = json.load(fp)
        if isinstance(data, dict) and isinstance(data.get("disks"), dict):
            _HISTORY = {"disks": data["disks"]}
    except (OSError, ValueError):
        _HISTORY = {"disks": {}}


def _save_history():
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = HISTORY_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fp:
            json.dump(_HISTORY, fp, ensure_ascii=False)
        os.replace(tmp, HISTORY_FILE)
    except OSError as exc:
        log("写入历史数据失败：%s" % exc)


def record_history(disks):
    now = int(time.time())
    changed = False
    with _HISTORY_LOCK:
        _load_history()
        series_map = _HISTORY.setdefault("disks", {})
        alive = set()
        for disk in disks:
            name = disk["name"]
            alive.add(name)
            series = series_map.setdefault(name, [])
            point = [now, disk.get("temp"), disk.get("score")]
            if series and now - series[-1][0] < 240:
                series[-1] = point
            else:
                series.append(point)
            del series[:-360]
            changed = True
        for name in list(series_map):
            if name not in alive:
                del series_map[name]
                changed = True
        if changed:
            _save_history()


def history_of(name):
    with _HISTORY_LOCK:
        _load_history()
        return list((_HISTORY.get("disks") or {}).get(name) or [])


# ------------------------------------------------------------------ 采集入口

def _collect_disks():
    disks = []
    for name in list_disk_names():
        try:
            disk = _collect_one(name)
        except Exception as exc:  # noqa: BLE001
            log("读取 %s 失败：%s" % (name, exc))
            continue
        disk["health_text"] = LEVEL_TEXT.get(disk["level"], "未知")
        disks.append(disk)
    return disks


def _collect_one(name):
    disk = basic_disk(name)
    if disk["kind"] in ("emmc", "sdcard"):
        evaluate_mmc(disk, read_mmc(name))
        return disk

    result = smart_read(disk["dev"], disk["transport"])
    disk["smart_available"] = bool(result.get("available"))
    disk["smart_error"] = result.get("error") or ""
    if result.get("standby"):
        disk["standby"] = True
        disk["level"] = "unknown"
        disk["score"] = None
        disk["health_text"] = "休眠"
        disk["headline"] = "硬盘休眠中，未唤醒读取 SMART（刷新时不会唤醒磁盘）"
        disk["metrics"] = [
            _metric("容量", disk["size_text"], "normal", "设备容量"),
            _metric("状态", "休眠", "unknown", "使用 smartctl -n standby"),
        ]
    elif result.get("data"):
        smart = parse_smart(result["data"])
        with _SMART_LOCK:
            _SMART_CACHE[disk["name"]] = (time.time(), result["data"])
        evaluate_smart(disk, smart)
    else:
        disk["level"] = "unknown"
        disk["score"] = None
        disk["health_text"] = "未知"
        if not result.get("available"):
            disk["headline"] = "未安装 smartmontools，无法读取 SMART 数据"
        else:
            disk["headline"] = disk["smart_error"] or "该设备未提供 SMART 数据"
            disk["issues"] = [{"level": "attention", "text": disk["headline"]}]
        disk["metrics"] = [
            _metric("容量", disk["size_text"], "normal", "设备容量"),
            _metric("类型", disk["kind_text"], "normal", disk["transport_text"]),
        ]
    return disk


def _summary(disks, arrays, filesystems, alerts):
    counts = {"total": len(disks), "normal": 0, "attention": 0, "warning": 0, "danger": 0, "unknown": 0}
    scores = []
    capacity = 0
    max_temp = None
    max_temp_disk = ""
    for disk in disks:
        counts[disk["level"]] = counts.get(disk["level"], 0) + 1
        if disk.get("score") is not None:
            scores.append(disk["score"])
        capacity += disk.get("size") or 0
        temp = disk.get("temp")
        if temp and (max_temp is None or temp > max_temp):
            max_temp = temp
            max_temp_disk = disk["name"]

    levels = [disk["level"] for disk in disks]
    levels += [array["level_tag"] for array in arrays]
    levels += [fs["level"] for fs in filesystems]
    known_levels = [item for item in levels if item != "unknown"]
    overall = worst(*known_levels) if known_levels else "unknown"

    degraded = len([a for a in arrays if a["level_tag"] == "danger"])
    return {
        "level": overall,
        "level_text": LEVEL_TEXT.get(overall, "未知"),
        "score": min(scores) if scores else None,
        "avg_score": round(sum(scores) / float(len(scores))) if scores else None,
        "counts": counts,
        "capacity": capacity,
        "capacity_text": human_size(capacity),
        "max_temp": max_temp,
        "max_temp_disk": max_temp_disk,
        "arrays": len(arrays),
        "degraded_arrays": degraded,
        "filesystems": len(filesystems),
        "alerts": len([a for a in alerts if a["level"] in ("warning", "danger")]),
    }


def _collect_alerts(disks, arrays, filesystems, smart_ok, is_root):
    alerts = []
    for disk in disks:
        for issue in disk.get("issues") or []:
            alerts.append({
                "level": issue["level"],
                "scope": "disk",
                "target": disk["name"],
                "title": "%s（%s）" % (disk["model"], disk["dev"]),
                "text": issue["text"],
            })
    for array in arrays:
        for issue in array.get("issues") or []:
            alerts.append({
                "level": issue["level"],
                "scope": "array",
                "target": array["name"],
                "title": "阵列 %s" % array["name"],
                "text": issue["text"],
            })
    for fs in filesystems:
        for issue in fs.get("issues") or []:
            alerts.append({
                "level": issue["level"],
                "scope": "filesystem",
                "target": fs["mount"],
                "title": "文件系统 %s" % fs["mount"],
                "text": issue["text"],
            })
    if not smart_ok:
        alerts.append({
            "level": "warning",
            "scope": "system",
            "target": "smartctl",
            "title": "未检测到 smartmontools",
            "text": "硬盘 SMART 数据无法读取，可在应用内一键安装，或执行 apt install smartmontools",
        })
    elif not is_root:
        alerts.append({
            "level": "warning",
            "scope": "system",
            "target": "root",
            "title": "应用缺少读取 SMART 的权限",
            "text": "当前以非 root 身份运行，smartctl 无法直通读取磁盘。请升级到 1.0.4 或联系开发者。",
        })
    order = {"danger": 0, "warning": 1, "attention": 2, "normal": 3, "unknown": 4}
    alerts.sort(key=lambda item: order.get(item["level"], 9))
    return alerts


def _uptime_text():
    text = read_text("/proc/uptime")
    if not text:
        return ""
    try:
        seconds = int(float(text.split()[0]))
    except (ValueError, IndexError):
        return ""
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return "%d 天 %d 小时" % (days, hours)
    if hours:
        return "%d 小时 %d 分钟" % (hours, minutes)
    return "%d 分钟" % minutes


def _scan():
    started = time.time()
    log("开始扫描存储健康状态")
    is_root = hasattr(os, "geteuid") and os.geteuid() == 0
    smartctl = smart_binary()
    smart_version = ""
    if smartctl:
        code, out, _err = run([smartctl, "--version"], timeout=CMD_TIMEOUT)
        if code == 0 and out:
            match = re.search(r"smartctl\s+([\d.]+)", out)
            smart_version = match.group(1) if match else out.splitlines()[0][:40]

    disks = _collect_disks()
    names = [disk["name"] for disk in disks]
    disk_by_name = {disk["name"]: disk for disk in disks}
    try:
        arrays = collect_arrays(set(names), disk_by_name)
    except Exception as exc:  # noqa: BLE001
        log("读取 RAID 阵列失败：%s" % exc)
        arrays = []
    try:
        filesystems, btrfs_errors = collect_filesystems(set(names), {a["name"]: a for a in arrays})
    except Exception as exc:  # noqa: BLE001
        log("读取文件系统失败：%s" % exc)
        filesystems, btrfs_errors = [], {}

    for disk in disks:
        disk["mounts"] = [
            {"mount": fs["mount"], "fstype": fs["fstype"], "percent": fs["percent"]}
            for fs in filesystems if disk["name"] in fs["disks"]
        ]
        errors = btrfs_errors.get(disk["name"])
        if errors:
            disk["btrfs_errors"] = errors
            bad = errors.get("corruption_errs", 0) + errors.get("generation_errs", 0)
            io_errors = errors.get("read_io_errs", 0) + errors.get("write_io_errs", 0) + errors.get("flush_io_errs", 0)
            if bad:
                disk["level"] = worst(disk["level"], "danger")
                disk["issues"].append({"level": "danger", "text": "Btrfs 校验错误 %d 次" % bad})
            elif io_errors:
                disk["level"] = worst(disk["level"], "warning")
                disk["issues"].append({"level": "warning", "text": "Btrfs I/O 错误 %d 次" % io_errors})
            if disk["issues"]:
                disk["headline"] = _headline(disk["level"], disk["issues"])
            disk["health_text"] = LEVEL_TEXT.get(disk["level"], "未知")

    alerts = _collect_alerts(disks, arrays, filesystems, bool(smartctl), is_root)
    record_history(disks)
    for disk in disks:
        disk["history"] = history_of(disk["name"])

    payload = {
        "ok": True,
        "version": APP_VERSION,
        "scanned_at": int(time.time()),
        "duration": round(time.time() - started, 2),
        "host": {
            "hostname": socket.gethostname(),
            "kernel": read_text("/proc/sys/kernel/osrelease"),
            "uptime": _uptime_text(),
        },
        "environment": {
            "root": is_root,
            "smartctl": smartctl,
            "smartctl_version": smart_version,
            "mdadm": which("mdadm"),
            "btrfs": which("btrfs"),
            "wake_disks": WAKE_DISKS,
            "data_dir": DATA_DIR,
        },
        "summary": _summary(disks, arrays, filesystems, alerts),
        "disks": disks,
        "arrays": arrays,
        "filesystems": filesystems,
        "alerts": alerts,
        "notes": [
            "SMART 只能作为健康趋势参考，重要数据请保持多份备份。",
            "休眠中的硬盘默认不会唤醒读取 SMART，可通过 APP_WAKE_DISKS=1 改变该行为。",
        ],
    }
    log("扫描完成：磁盘 %d 块、阵列 %d 个、用时 %.2fs" % (len(disks), len(arrays), payload["duration"]))
    return payload


def snapshot(force=False):
    now = time.time()
    with _CACHE_LOCK:
        cached = _CACHE["payload"]
        if not force and cached is not None and now - _CACHE["ts"] < CACHE_TTL:
            return cached
    with _SCAN_LOCK:
        with _CACHE_LOCK:
            cached = _CACHE["payload"]
            if not force and cached is not None and time.time() - _CACHE["ts"] < CACHE_TTL:
                return cached
        payload = _scan()
        with _CACHE_LOCK:
            _CACHE["payload"] = payload
            _CACHE["ts"] = time.time()
        return payload


def invalidate():
    with _CACHE_LOCK:
        _CACHE["ts"] = 0.0


def _find_disk(name):
    payload = snapshot()
    for disk in payload["disks"]:
        if disk["name"] == name:
            return payload, disk
    return payload, None


def _smart_json_of(name):
    with _SMART_LOCK:
        cached = _SMART_CACHE.get(name)
    if cached and time.time() - cached[0] < 120:
        return cached[1]
    payload, disk = _find_disk(name)
    if not disk:
        return None
    result = smart_read(disk["dev"], disk["transport"])
    if result.get("data"):
        with _SMART_LOCK:
            _SMART_CACHE[name] = (time.time(), result["data"])
        return result["data"]
    return None


def disk_detail(name):
    payload, disk = _find_disk(name)
    if not disk:
        return {"ok": False, "error": "未找到该磁盘"}
    data = _smart_json_of(name)
    smart = parse_smart(data) if data else None
    attributes = smart.get("attributes") if smart else []

    raw = ""
    if disk.get("kind") not in ("emmc", "sdcard"):
        binary = smart_binary()
        if binary:
            cmd = [binary, "-a", "-T", "permissive", "-n", "standby"]
            if disk["transport"] == "usb":
                cmd += ["-d", "sat"]
            cmd.append(disk["dev"])
            code, out, err = run(cmd, timeout=SMART_TIMEOUT)
            raw = (out or err or "").strip()
            if code != 0 and not raw:
                raw = "smartctl 返回码 %s" % code

    return {
        "ok": True,
        "disk": disk,
        "attributes": attributes,
        "raw": raw,
        "smart": {
            "protocol": (smart or {}).get("protocol_text", ""),
            "health": (smart or {}).get("health"),
            "form_factor": (smart or {}).get("form_factor", ""),
            "rotation_rate": (smart or {}).get("rotation_rate"),
            "smartctl_version": (smart or {}).get("smartctl_version", ""),
        } if smart else None,
        "history": history_of(name),
    }


def run_selftest(name, action):
    action = (action or "short").lower()
    if action not in ("short", "long", "abort", "conveyance"):
        return {"ok": False, "error": "不支持的自检类型"}
    payload, disk = _find_disk(name)
    if not disk:
        return {"ok": False, "error": "未找到该磁盘"}
    binary = smart_binary()
    if not binary:
        return {"ok": False, "error": "未安装 smartmontools"}
    if not (hasattr(os, "geteuid") and os.geteuid() == 0):
        return {"ok": False, "error": "需要 root 权限"}
    if disk["transport"] == "usb":
        cmd = [binary, "-d", "sat", "-t", action, disk["dev"]]
    else:
        cmd = [binary, "-t", action, disk["dev"]]
    if action == "abort":
        cmd = [binary, "-X", disk["dev"]]
    code, out, err = run(cmd, timeout=SMART_TIMEOUT)
    text = (out or err or "").strip()
    log("SMART 自检 %s %s -> %s" % (name, action, text.splitlines()[0] if text else code))
    invalidate()
    if code == 0:
        return {"ok": True, "message": text or "自检指令已下发"}
    return {"ok": False, "error": text or ("smartctl 返回码 %s" % code)}


def install_smartmontools():
    if smart_binary():
        return {"ok": True, "message": "smartmontools 已安装"}
    if not (hasattr(os, "geteuid") and os.geteuid() == 0):
        return {"ok": False, "error": "需要 root 权限才能安装系统软件，请升级到 1.0.4 或联系开发者"}
    apt = which("apt-get")
    if not apt:
        return {"ok": False, "error": "未找到 apt-get，请手动安装 smartmontools"}
    steps = []
    install_cmd = [
        apt, "-o", "Dpkg::Options::=--force-confdef",
        "-o", "Dpkg::Options::=--force-confold",
        "install", "-y", "smartmontools",
    ]
    code, out, err = run(install_cmd, timeout=300)
    steps.append({"cmd": " ".join(install_cmd), "code": code, "output": (out + err)[-3000:]})
    if code != 0 and not smart_binary():
        update_cmd = [apt, "update"]
        code, out, err = run(update_cmd, timeout=300)
        steps.append({"cmd": " ".join(update_cmd), "code": code, "output": (out + err)[-3000:]})
        code, out, err = run(install_cmd, timeout=300)
        steps.append({"cmd": " ".join(install_cmd), "code": code, "output": (out + err)[-3000:]})
    ok = bool(smart_binary())
    invalidate()
    if ok:
        log("smartmontools 安装成功")
        return {"ok": True, "message": "smartmontools 安装完成", "steps": steps}
    return {"ok": False, "error": "安装失败，请查看输出或手动执行 apt install smartmontools", "steps": steps}
