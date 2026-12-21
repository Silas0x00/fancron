#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""fancron 的配置模型（只用标准库）。

配置只描述一件事：一天里各个时段分别用哪个档位。

  * `rules` 是若干条「开始 → 结束 → 档位」；档位只有静音(1) 和均衡(2)。
  * 按星期筛选、启停开关、性能档、过热保护与温度阈值都已移除。
  * `normalise` 永不抛异常：拿不准的值退回默认，非法规则保留并标 `invalid`。
  * 配置文件损坏时区分「损坏」与「不存在」，由调用方决定备份后再写默认。
  * 读写一律显式 UTF-8：fnOS 注入的环境不保证有 LANG/LC_ALL。
  * 写入是原子的：临时文件 → fsync → rename → fsync 目录。
"""

from __future__ import annotations

import copy
import json
import os
import re
import tempfile
from datetime import datetime

CONFIG_VERSION = 3

#: 只有两档：静音与均衡。
MODE_QUIET = 1
MODE_BALANCE = 2
VALID_MODES = (MODE_QUIET, MODE_BALANCE)

#: 没被任何规则覆盖时使用的档位。均衡是安全默认值。
DEFAULT_MODE = MODE_BALANCE

#: 冲突提示里用的档位中文名（与前后端展示保持一致）。
MODE_TEXT = {MODE_QUIET: "静音", MODE_BALANCE: "均衡"}

_HHMM = re.compile(r"^([0-9]{1,2}):([0-9]{2})$")

#: 默认只给一条夜间静音规则。白天交给 DEFAULT_MODE 兜底，避免用户一装好
#: 就看到两条时间表，误以为要在两套计划里挑一套启用。
DEFAULT_CONFIG = {
    "version": CONFIG_VERSION,
    "rules": [
        {"start": "22:00", "end": "08:00", "mode": MODE_QUIET},
    ],
}


def _bounded_int(value, low, high, default):
    """尽量转成整数并夹到 [low, high]；转不了就用 default。"""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    if number < low:
        return low
    if number > high:
        return high
    return number


def _parse_hhmm(value):
    """把 'HH:MM' 解析成 (时, 分)；不合法返回 None。"""
    if not isinstance(value, str):
        return None
    found = _HHMM.match(value.strip())
    if not found:
        return None
    hour, minute = int(found.group(1)), int(found.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute


def _format_hhmm(value, default):
    parsed = _parse_hhmm(value)
    if parsed is None:
        return default
    return "%02d:%02d" % parsed


def _sanitize_rules(raw):
    """逐条校验规则。

    非法条目不静默丢弃 —— 用户填的表是核心数据，丢一条却只显示「还剩几条」
    是最难排查的故障。保留它并标上 `invalid`，页面才能标红提示。
    """
    if not isinstance(raw, (list, tuple)):
        return copy.deepcopy(DEFAULT_CONFIG["rules"])

    cleaned = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        issues = []
        if _parse_hhmm(entry.get("start")) is None:
            issues.append("开始时间不是 HH:MM")
        if _parse_hhmm(entry.get("end")) is None:
            issues.append("结束时间不是 HH:MM")
        try:
            mode = int(entry.get("mode"))
        except (TypeError, ValueError):
            mode = None
        if mode not in VALID_MODES:
            issues.append("档位只能是 静音 或 均衡")
            mode = DEFAULT_MODE
        rule = {
            "start": _format_hhmm(entry.get("start"), "00:00"),
            "end": _format_hhmm(entry.get("end"), "00:00"),
            "mode": mode,
        }
        if issues:
            rule["invalid"] = "；".join(issues)
        cleaned.append(rule)
    return cleaned


def migrate(raw):
    """按版本号把旧配置逐级升到 v3。

    v1 的规则带 days / enabled / id，v2 只留 start / end / mode，
    v3 再去掉「性能」档与 thermal 整段。
    """
    if not isinstance(raw, dict):
        return {}
    data = dict(raw)
    version = _bounded_int(raw.get("version"), 0, 99, 1)

    if version < 2:
        legacy_rules = data.get("rules")
        if isinstance(legacy_rules, list):
            data["rules"] = [
                {"start": item.get("start"), "end": item.get("end"), "mode": item.get("mode")}
                for item in legacy_rules if isinstance(item, dict)
            ]
        data["version"] = 2

    if version < 3:
        # v2 的档位还包含「性能」(3)，v3 只留两档：归到均衡。
        # 其它非法值留给清洗阶段标记，不在这里一并抹平。
        current_rules = data.get("rules")
        if isinstance(current_rules, list):
            for item in current_rules:
                if isinstance(item, dict) and item.get("mode") == 3:
                    item["mode"] = MODE_BALANCE
        data["version"] = 3

    data.pop("thermal", None)
    return data


def normalise(raw):
    """把任意输入清洗成合法配置。永不抛异常。"""
    data = migrate(raw if isinstance(raw, dict) else {})
    return {
        "version": CONFIG_VERSION,
        "rules": _sanitize_rules(data.get("rules")),
    }


def rule_intervals(rule):
    """把一条规则展开成当天的分钟区间列表 [(开始, 结束), ...]，左闭右开。

    跨零点规则拆成两段，起止相同按全天算。非法规则返回空列表。
    后端与前端用同一套区间算法，冲突判断才不会两边不一致。
    """
    parsed_start = _parse_hhmm(rule.get("start") if isinstance(rule, dict) else None)
    parsed_end = _parse_hhmm(rule.get("end") if isinstance(rule, dict) else None)
    if parsed_start is None or parsed_end is None:
        return []
    start = parsed_start[0] * 60 + parsed_start[1]
    end = parsed_end[0] * 60 + parsed_end[1]
    if start == end:
        return [(0, 1440)]
    if start < end:
        return [(start, end)]
    return [(start, 1440), (0, end)]


def _minutes_text(value):
    """分钟数转 HH:MM，只用于冲突区间展示。"""
    return "%02d:%02d" % (value // 60, value % 60)


def _valid_intervals(rules):
    """收集有效规则的 (索引, 区间列表)，跳过非法条目。"""
    collected = []
    for index, rule in enumerate(rules or []):
        if not isinstance(rule, dict) or rule.get("invalid"):
            continue
        intervals = rule_intervals(rule)
        if intervals:
            collected.append((index, intervals))
    return collected


def find_conflicts(rules):
    """找出时间重叠的规则对。

    返回 [{"first": 前一条索引, "second": 后一条索引, "start": "HH:MM", "end": "HH:MM"}, ...]，
    索引是 0 基的 rules 下标。重叠意味着同一时刻有两条规则想生效，
    而 match_schedule 只认第一条，后面那条会被静默盖掉 —— 必须让用户看见。
    """
    valid = _valid_intervals(rules)
    found = []
    for position, (first_index, first_intervals) in enumerate(valid):
        for second_index, second_intervals in valid[position + 1:]:
            for a_start, a_end in first_intervals:
                for b_start, b_end in second_intervals:
                    low, high = max(a_start, b_start), min(a_end, b_end)
                    if low < high:
                        found.append({"first": first_index, "second": second_index,
                                      "start": _minutes_text(low),
                                      "end": _minutes_text(high)})
    found.sort(key=lambda item: (item["first"], item["second"], item["start"]))
    return found


def _rule_span_text(rule):
    """把一条规则写成一句话里的时段，例如「22:00-次日 08:00（静音）」。"""
    start = rule.get("start")
    end = rule.get("end")
    mode = MODE_TEXT.get(rule.get("mode"), "未知档位")
    if start == end:
        return "全天（%s）" % mode
    parsed_start = _parse_hhmm(start)
    parsed_end = _parse_hhmm(end)
    if parsed_start is not None and parsed_end is not None:
        start_min = parsed_start[0] * 60 + parsed_start[1]
        end_min = parsed_end[0] * 60 + parsed_end[1]
        if end_min < start_min:
            return "%s-次日 %s（%s）" % (start, end, mode)
    return "%s-%s（%s）" % (start, end, mode)


class RuleConflict(ValueError):
    """规则时段重叠：保存被拒绝，调用方应把消息原样展示给用户。"""


def describe_conflicts(rules):
    """把重叠规则整理成一句中文说明；没有重叠返回 None。

    新交互不允许保存带重叠的配置，这段说明用于接口拒绝时告诉用户
    具体是哪两条时段、重叠在哪一段。历史遗留的重叠配置只在页面提示修复，
    不在这里处理。
    """
    conflicts = find_conflicts(rules)
    if not conflicts:
        return None
    parts = []
    for item in conflicts[:2]:
        first = rules[item["first"]]
        second = rules[item["second"]]
        parts.append("%s 与 %s 在 %s-%s 重叠" % (
            _rule_span_text(first), _rule_span_text(second),
            item["start"], item["end"]))
    text = "；".join(parts)
    if len(conflicts) > 2:
        text += "；另有 %d 处重叠" % (len(conflicts) - 2)
    return "时段重叠：" + text + "。请调整时间，时段之间不能重叠"


def load(path):
    """读配置文件，返回 (配置, 状态)。

    状态是 "ok" / "missing" / "corrupt"。损坏时只返回默认配置，不写盘 ——
    是否备份、写不写新文件由调用方决定。
    """
    try:
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
    except FileNotFoundError:
        return normalise(None), "missing"
    except OSError:
        return normalise(None), "corrupt"
    try:
        data = json.loads(text)
    except ValueError:
        return normalise(None), "corrupt"
    if not isinstance(data, dict):
        return normalise(None), "corrupt"
    return normalise(data), "ok"


def save(path, config):
    """原子写配置：同目录临时文件 → fsync 文件 → rename → fsync 目录。"""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    payload = json.dumps(config, ensure_ascii=False, indent=2).encode("utf-8")

    fd, temp_path = tempfile.mkstemp(prefix=".config-", suffix=".json", dir=folder)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, 0o600)
        os.replace(temp_path, path)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise

    # 目录项也要落盘，否则断电时新文件名可能根本没进目录。
    try:
        dir_fd = os.open(folder, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass


def backup_corrupt(path):
    """把损坏的配置文件改名留档，返回备份路径；失败返回 None。"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = "%s.corrupt-%s" % (path, stamp)
    try:
        os.replace(path, target)
    except OSError:
        return None
    return target
