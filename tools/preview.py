#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地预览：用一份样例数据启动界面，不需要真实的磁盘与 smartctl。

用法：
    python tools/preview.py            # http://127.0.0.1:18208
    APP_PORT=18209 python tools/preview.py

只用于界面调试，生产环境由 app/server/app.py 提供真实数据。
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app", "server"))

import health  # noqa: E402
import app as server  # noqa: E402

NOW = 1794540000


def sample_payload():
    disks = [
        {
            "name": "sda", "dev": "/dev/sda", "kind": "hdd", "kind_text": "HDD",
            "transport": "sata", "transport_text": "SATA", "model": "WDC WD80EFAX-68KNBN0",
            "vendor": "ATA", "serial": "VAGXXXXX", "firmware": "81.00A81", "size": 8001563222016,
            "size_text": "7.28 TB", "level": "normal", "score": 96, "health_text": "健康",
            "headline": "运行状态良好", "temp": 38, "power_on_hours": 12876, "power_cycles": 214,
            "wear_used": None, "smart_available": True, "smart_passed": True, "smart_protocol": "SATA",
            "standby": False, "smart_error": "", "self_test": {"status": "Completed without error", "passed": True, "hours": 1200, "running": False},
            "issues": [], "mounts": [{"mount": "/vol1", "fstype": "btrfs", "percent": 62.4}],
            "arrays": ["md1"], "btrfs_errors": None,
            "metrics": [
                {"label": "重映射扇区", "value": "0", "level": "normal", "hint": "05 坏道"},
                {"label": "待映射扇区", "value": "0", "level": "normal", "hint": "C5 危险项"},
                {"label": "通电时间", "value": "12876 小时（1.5 年）", "level": "normal", "hint": "累计使用"},
                {"label": "温度", "value": "38°C", "level": "normal", "hint": "当前温度"},
            ],
            "history": [[NOW - 3600 * i, 37 + (i % 3), 96] for i in range(10, 0, -1)],
        },
        {
            "name": "sdb", "dev": "/dev/sdb", "kind": "hdd", "kind_text": "HDD",
            "transport": "sata", "transport_text": "SATA", "model": "ST4000VN008-2DR166",
            "vendor": "ATA", "serial": "ZDHXXXXX", "firmware": "SC60", "size": 4000787030016,
            "size_text": "3.64 TB", "level": "warning", "score": 58, "health_text": "警告",
            "headline": "待映射（待定）扇区 12 个", "temp": 44, "power_on_hours": 41230, "power_cycles": 980,
            "wear_used": None, "smart_available": True, "smart_passed": True, "smart_protocol": "SATA",
            "standby": False, "smart_error": "", "self_test": None,
            "issues": [
                {"level": "danger", "text": "存在 12 个待映射扇区，读取可能报错"},
                {"level": "warning", "text": "重映射扇区 24 个，磁盘介质已明显劣化"},
                {"level": "attention", "text": "接口 CRC 错误 8 次，建议更换 SATA 数据线"},
            ],
            "mounts": [{"mount": "/vol1", "fstype": "btrfs", "percent": 62.4}],
            "arrays": ["md1"], "btrfs_errors": {"read_io_errs": 0, "write_io_errs": 2, "corruption_errs": 0, "generation_errs": 0},
            "metrics": [
                {"label": "重映射扇区", "value": "24", "level": "danger", "hint": "05 坏道"},
                {"label": "待映射扇区", "value": "12", "level": "danger", "hint": "C5 危险项"},
                {"label": "通电时间", "value": "41230 小时（4.7 年）", "level": "normal", "hint": "累计使用"},
                {"label": "温度", "value": "44°C", "level": "normal", "hint": "当前温度"},
            ],
            "history": [[NOW - 3600 * i, 42 + (i % 4), 58] for i in range(10, 0, -1)],
        },
        {
            "name": "nvme0n1", "dev": "/dev/nvme0n1", "kind": "nvme", "kind_text": "NVMe",
            "transport": "nvme", "transport_text": "PCIe", "model": "Samsung SSD 970 EVO Plus 500GB",
            "vendor": "NVMe", "serial": "S4EXXXXX", "firmware": "2B2QEXM7", "size": 500107862016,
            "size_text": "465.8 GB", "level": "attention", "score": 72, "health_text": "注意",
            "headline": "已用寿命 82%，建议开始规划更换", "temp": 51, "power_on_hours": 8412, "power_cycles": 640,
            "wear_used": 82, "smart_available": True, "smart_passed": True, "smart_protocol": "NVMe",
            "standby": False, "smart_error": "", "self_test": None,
            "issues": [{"level": "attention", "text": "已用寿命 82%，建议开始规划更换"}],
            "mounts": [{"mount": "/", "fstype": "ext4", "percent": 41.2}],
            "arrays": [], "btrfs_errors": None,
            "metrics": [
                {"label": "已用寿命", "value": "82%", "level": "attention", "hint": "设计寿命消耗"},
                {"label": "备用空间", "value": "100%", "level": "normal", "hint": "NAND 备用块"},
                {"label": "介质错误", "value": "0", "level": "normal", "hint": "累计不可修正错误"},
                {"label": "温度", "value": "51°C", "level": "normal", "hint": "当前温度"},
            ],
            "history": [[NOW - 3600 * i, 48 + (i % 5), 72] for i in range(10, 0, -1)],
        },
        {
            "name": "mmcblk0", "dev": "/dev/mmcblk0", "kind": "emmc", "kind_text": "eMMC",
            "transport": "mmc", "transport_text": "MMC", "model": "BJTD4R", "vendor": "SanDisk/Western Digital（MID 0x45）",
            "serial": "0x12345678", "firmware": "0x0", "size": 31268536320, "size_text": "29.1 GB",
            "level": "normal", "score": 97, "health_text": "健康",
            "headline": "寿命消耗 15%，状态良好", "temp": None, "power_on_hours": None, "power_cycles": None,
            "wear_used": 15, "smart_available": False, "smart_passed": None, "smart_protocol": "",
            "standby": False, "smart_error": "", "self_test": None, "issues": [],
            "mounts": [], "arrays": [], "btrfs_errors": None,
            "mmc": {"life_a": 2, "life_b": 2, "life_a_range": "10%-20%", "life_b_range": "10%-20%",
                    "life_a_percent": 15, "life_b_percent": 15, "pre_eol": 1, "pre_eol_text": "正常",
                    "ext_csd_rev": "1.8", "manfid": "0x45", "date": "05/2023"},
            "metrics": [
                {"label": "Life Time A", "value": "10%-20%", "level": "normal", "hint": "寿命估算 A"},
                {"label": "Life Time B", "value": "10%-20%", "level": "normal", "hint": "寿命估算 B"},
                {"label": "Pre EOL", "value": "正常", "level": "normal", "hint": "寿命终止预警"},
                {"label": "容量", "value": "29.1 GB", "level": "normal", "hint": "设备容量"},
            ],
            "history": [],
        },
        {
            "name": "sdc", "dev": "/dev/sdc", "kind": "hdd", "kind_text": "HDD",
            "transport": "usb", "transport_text": "USB", "model": "Elements 25A3",
            "vendor": "WD", "serial": "WXHXXXXX", "firmware": "1021", "size": 2000398934016,
            "size_text": "1.82 TB", "level": "unknown", "score": None, "health_text": "休眠",
            "headline": "硬盘休眠中，未唤醒读取 SMART（刷新时不会唤醒磁盘）", "temp": None,
            "power_on_hours": None, "power_cycles": None, "wear_used": None,
            "smart_available": True, "smart_passed": None, "smart_protocol": "", "standby": True,
            "smart_error": "", "self_test": None, "issues": [], "mounts": [], "arrays": [],
            "btrfs_errors": None,
            "metrics": [
                {"label": "容量", "value": "1.82 TB", "level": "normal", "hint": "设备容量"},
                {"label": "状态", "value": "休眠", "level": "unknown", "hint": "使用 smartctl -n standby"},
            ],
            "history": [],
        },
    ]

    arrays = [{
        "name": "md1", "dev": "/dev/md1", "level": "raid1", "level_text": "RAID 1",
        "state": "clean", "size": 2000398934016, "size_text": "1.82 TB",
        "raid_devices": 2, "active_devices": 2, "failed_devices": 0, "spare_devices": 0,
        "up_map": "UU", "sync": None, "level_tag": "normal", "issues": [],
        "members": [
            {"dev": "/dev/sda3", "slot": 0, "state": "active sync", "disk": "sda", "faulty": False},
            {"dev": "/dev/sdb3", "slot": 1, "state": "active sync", "disk": "sdb", "faulty": False},
        ],
    }]

    filesystems = [
        {"source": "/dev/md1", "device": "md1", "mount": "/vol1", "fstype": "btrfs",
         "total": 2000398934016, "total_text": "1.82 TB", "used": 1248278618112,
         "used_text": "1.14 TB", "free": 752120315904, "free_text": "700.5 GB",
         "percent": 62.4, "read_only": False, "disks": ["sda", "sdb"], "array": "md1",
         "level": "normal", "issues": [], "errors": {"total": {"read_io_errs": 0, "write_io_errs": 2}}},
        {"source": "/dev/nvme0n1p2", "device": "nvme0n1p2", "mount": "/", "fstype": "ext4",
         "total": 500107862016, "total_text": "465.8 GB", "used": 206110343168,
         "used_text": "192.0 GB", "free": 294 - 0, "free_text": "273.8 GB", "percent": 41.2,
         "read_only": False, "disks": ["nvme0n1"], "array": "", "level": "normal", "issues": [], "errors": None},
    ]

    alerts = [
        {"level": "danger", "scope": "disk", "target": "sdb", "title": "ST4000VN008-2DR166（/dev/sdb）",
         "text": "存在 12 个待映射扇区，读取可能报错"},
        {"level": "warning", "scope": "disk", "target": "sdb", "title": "ST4000VN008-2DR166（/dev/sdb）",
         "text": "重映射扇区 24 个，磁盘介质已明显劣化"},
        {"level": "attention", "scope": "disk", "target": "nvme0n1", "title": "Samsung SSD 970 EVO Plus 500GB（/dev/nvme0n1）",
         "text": "已用寿命 82%，建议开始规划更换"},
    ]

    return {
        "ok": True, "version": "1.0.0", "scanned_at": NOW, "duration": 3.42,
        "host": {"hostname": "fnOS-nas", "kernel": "6.1.0-fnos", "uptime": "12 天 6 小时"},
        "environment": {"root": True, "smartctl": "/usr/sbin/smartctl", "smartctl_version": "7.4",
                        "mdadm": "/usr/sbin/mdadm", "btrfs": "/usr/bin/btrfs", "wake_disks": False,
                        "data_dir": "/var/apps/Storage-Health/var/data"},
        "summary": {"level": "danger", "level_text": "危险", "score": 58, "avg_score": 78,
                    "counts": {"total": 5, "normal": 2, "attention": 1, "warning": 1, "danger": 0, "unknown": 1},
                    "capacity": 15010600000000, "capacity_text": "13.65 TB", "max_temp": 51,
                    "max_temp_disk": "nvme0n1", "arrays": 1, "degraded_arrays": 0, "filesystems": 2, "alerts": 2},
        "disks": disks, "arrays": arrays, "filesystems": filesystems, "alerts": alerts,
        "notes": ["SMART 只能作为健康趋势参考，重要数据请保持多份备份。"],
    }


SAMPLE = sample_payload()


def fake_snapshot(force=False):
    return SAMPLE


def fake_detail(name):
    for disk in SAMPLE["disks"]:
        if disk["name"] == name:
            break
    else:
        return {"ok": False, "error": "未找到该磁盘"}
    attributes = [
        {"id": 1, "name": "Raw_Read_Error_Rate", "label": "底层读取错误率", "value": 100, "worst": 253, "thresh": 51, "raw": 0, "raw_text": "0", "failed": ""},
        {"id": 5, "name": "Reallocated_Sector_Ct", "label": "重映射扇区数", "value": 100, "worst": 100, "thresh": 10, "raw": 24, "raw_text": "24", "failed": ""},
        {"id": 9, "name": "Power_On_Hours", "label": "通电时间", "value": 88, "worst": 88, "thresh": 0, "raw": 41230, "raw_text": "41230", "failed": ""},
        {"id": 190, "name": "Airflow_Temperature_Cel", "label": "气流温度", "value": 56, "worst": 45, "thresh": 40, "raw": 44, "raw_text": "44 (Min/Max 39/52)", "failed": ""},
        {"id": 197, "name": "Current_Pending_Sector", "label": "待映射扇区数", "value": 100, "worst": 100, "thresh": 0, "raw": 12, "raw_text": "12", "failed": ""},
        {"id": 198, "name": "Offline_Uncorrectable", "label": "离线不可修正扇区", "value": 100, "worst": 100, "thresh": 0, "raw": 0, "raw_text": "0", "failed": ""},
        {"id": 199, "name": "UDMA_CRC_Error_Count", "label": "接口 CRC 错误", "value": 200, "worst": 200, "thresh": 0, "raw": 8, "raw_text": "8", "failed": ""},
    ]
    raw = "smartctl 7.4 2023-08-01 r5530 [x86_64-linux-6.1.0-fnos] (local build)\n\n" \
          "=== START OF INFORMATION SECTION ===\n" \
          "Model Family:     Seagate IronWolf\n" \
          "Device Model:     ST4000VN008-2DR166\n" \
          "Serial Number:    ZDHXXXXX\n" \
          "LU WWN Device Id: 5 000c50 0b1d2e3f4\n" \
          "Firmware Version: SC60\n" \
          "User Capacity:    4,000,787,030,016 bytes [4.00 TB]\n" \
          "Sector Size:      512 bytes logical/physical\n" \
          "Rotation Rate:    5900 rpm\n" \
          "Device is:        In smartctl database 7.3/5528\n" \
          "ATA Version is:   ACS-2, ACS-3 T13/2161-D revision 3b\n" \
          "SATA Version is:  SATA 3.1, 6.0 Gb/s (current: 6.0 Gb/s)\n" \
          "Local Time is:    Thu Nov 13 10:24:31 2026 CST\n" \
          "SMART support is: Available - device has SMART capability.\n" \
          "SMART support is: Enabled\n\n" \
          "=== START OF READ SMART DATA SECTION ===\n" \
          "SMART overall-health self-assessment test result: PASSED\n\n" \
          "SMART Attributes Data Structure revision number: 10\n" \
          "ID# ATTRIBUTE_NAME          FLAG     VALUE WORST THRESH TYPE      UPDATED  WHEN_FAILED RAW_VALUE\n" \
          "  5 Reallocated_Sector_Ct   0x0033   100   100   010    Pre-fail  Always       -       24\n" \
          "197 Current_Pending_Sector  0x0012   100   100   000    Old_age   Always       -       12\n" \
          "199 UDMA_CRC_Error_Count    0x003e   200   200   000    Old_age   Always       -       8\n"
    return {"ok": True, "disk": disk, "attributes": attributes, "raw": raw,
            "smart": {"protocol": disk.get("smart_protocol") or "SATA", "health": True,
                      "form_factor": "3.5 inches", "rotation_rate": 5900, "smartctl_version": "7.4"},
            "history": disk.get("history") or []}


def main():
    health.snapshot = fake_snapshot
    health.disk_detail = fake_detail
    os.environ.setdefault("APP_PORT", "18208")
    os.environ.setdefault("APP_WWW_DIR", os.path.join(ROOT, "app", "www"))
    server.PORT = int(os.environ.get("APP_PORT"))
    server.WWW_DIR = os.environ["APP_WWW_DIR"]
    server.APP_VERSION = "1.0.0-preview"
    print("预览服务：http://127.0.0.1:%d" % server.PORT)
    server.main()


if __name__ == "__main__":
    main()
