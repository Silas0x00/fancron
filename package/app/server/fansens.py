#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""CPU 温度读取（只用标准库）。

数据全部来自 /sys：不需要会话、不需要特权，也不会惊动休眠中的硬盘。
硬盘温度不读 —— 它既不参与任何判断，读取本身又可能重置某些硬盘的
spin-down 计时器，纯是副作用。
"""

from __future__ import annotations

import glob
import os
import re

#: CPU 温度优先按标签挑，越靠前越优先。
_LABEL_PREFERENCE = ("package id 0", "tctl", "tdie", "physical id 0", "package")

#: 视为 CPU 温度源的 hwmon 驱动名。
_CPU_CHIPS = frozenset(("coretemp", "k10temp", "zenpower", "k8temp", "cpu_thermal"))

#: 毫摄氏度上限：空置的热敏电阻常读在 111–115°C，放进来会让曲线完全失真。
_PLAUSIBLE_LIMIT_MC = 105 * 1000

#: x86 的 ACPI 包温度 thermal zone 类型；其它 type 可能是主板热区。
_ACPI_ZONE_TYPE = "x86_pkg_temp"

_HWMON_INDEX = re.compile(r"hwmon(\d+)$")

#: 风扇转速（fan*_input）的合理上限（RPM）。个别驱动在未接风扇时会给出 65535。
_FAN_RPM_LIMIT = 60000

_FAN_INPUT_INDEX = re.compile(r"fan(\d+)_input$")


def _read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return None


def _read_milli(path):
    text = _read_text(path)
    if text is None:
        return None
    try:
        return int(text.strip())
    except ValueError:
        return None


def _to_celsius(milli):
    """毫摄氏度 → 摄氏度；明显不合理的读数返回 None。"""
    if milli is None or milli <= 0 or milli > _PLAUSIBLE_LIMIT_MC:
        return None
    return milli / 1000.0


def _hwmon_list():
    """[(hwmon 目录, 驱动名)]，按 hwmon 编号的数值升序。

    字符串排序会把 hwmon10 排到 hwmon2 前面，通道优先级就错了。
    """
    entries = []
    for directory in glob.glob("/sys/class/hwmon/hwmon*"):
        driver = (_read_text(os.path.join(directory, "name")) or "").strip()
        if not driver:
            continue
        found = _HWMON_INDEX.search(directory)
        index = int(found.group(1)) if found else 0
        entries.append((index, directory, driver))
    entries.sort(key=lambda item: item[0])
    return [(directory, driver) for _, directory, driver in entries]


def _temperature_by_label(directory, preference):
    """按 temp*_label 的优先级取温度；没有匹配的标签返回 None。"""
    readings = []
    for label_path in sorted(glob.glob(os.path.join(directory, "temp*_label"))):
        label = (_read_text(label_path) or "").strip().lower()
        if not label:
            continue
        input_path = label_path.replace("_label", "_input")
        value = _to_celsius(_read_milli(input_path))
        if value is not None:
            readings.append((label, value))

    for candidate in preference:
        for label, value in readings:
            if candidate in label:
                return value
    return None


def _temperature_by_max(directory):
    """取该节点里最高的一个有效温度读数。"""
    highest = None
    for input_path in sorted(glob.glob(os.path.join(directory, "temp*_input"))):
        value = _to_celsius(_read_milli(input_path))
        if value is not None and (highest is None or value > highest):
            highest = value
    return highest


def _fan_sort_key(path):
    """fan2_input 排到 fan10_input 前面 —— 字符串排序会把编号顺序弄反。"""
    match = _FAN_INPUT_INDEX.search(path)
    return int(match.group(1)) if match else 0


def read_fan_speed(directories=None):
    """风扇转速（RPM）；读不到返回 None。

    只读 /sys/class/hwmon 的标准 fan*_input 节点：不需要特权，也不写任何 pwm
    控制文件。多路风扇时取编号最靠前且有非零读数的那一路（通常对应 CPU 风扇）；
    所有读数都是 0 时如实返回 0（传感器在，但风扇停着），和「没有节点」的 None 区分开。
    directories 参数只给自测用（传临时目录代替 /sys/class/hwmon/hwmonN）。
    """
    if directories is None:
        directories = [directory for directory, _driver in _hwmon_list()]
    zero_seen = False
    for directory in directories:
        paths = sorted(glob.glob(os.path.join(directory, "fan*_input")),
                       key=_fan_sort_key)
        for path in paths:
            value = _read_milli(path)
            if value is None or value < 0 or value > _FAN_RPM_LIMIT:
                continue
            if value == 0:
                zero_seen = True
                continue
            return int(value)
    return 0 if zero_seen else None


def read_cpu_temperature():
    """CPU 温度（摄氏度）；读不到返回 None。"""
    for directory, driver in _hwmon_list():
        if driver not in _CPU_CHIPS:
            continue
        value = _temperature_by_label(directory, _LABEL_PREFERENCE)
        if value is None:
            value = _temperature_by_max(directory)
        if value is not None:
            return value

    # 退路：ACPI 包温度热区。
    for zone in sorted(glob.glob("/sys/class/thermal/thermal_zone*")):
        kind = (_read_text(os.path.join(zone, "type")) or "").strip()
        if kind != _ACPI_ZONE_TYPE:
            continue
        value = _to_celsius(_read_milli(os.path.join(zone, "temp")))
        if value is not None:
            return round(value, 1)
    return None
