#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
#
# fancron — 飞牛 NAS 风扇档位定时器。
#
# 只做两件事：
#   1. 按用户填的「时段 → 档位」表算出此刻该用哪一档。
#   2. 写档位：交给一次性特权助手执行 —— 写 fnOS 的持久化文件并重启拥有档位的
#      服务，让硬件、文件、服务缓存三者一致。
#
# 权限模型（对着 fnOS 的上架规范来）：
#   * 守护进程以包用户 fancron 运行，不碰 root。长期对外提供 Web 服务的进程
#     如果长期是 root，应用不能上架。
#   * 唯一需要特权的动作（写档位）交给 /usr/local/lib/fancron/fanctl：它由 root
#     拥有、包用户改不了，只能被 sudoers 白名单按固定参数调用，执行完立刻退出。
#     特权只在切档那一瞬间存在。
#   * 读温度、读档位、算时间表、存配置、跑 Web 服务 —— 全都不需要特权。
#
# 温度只读出来显示，不参与任何判断；硬盘温度整个不读。
#
# 只用 Python 标准库。
"""fancron 守护进程。"""

from __future__ import annotations

import argparse
import copy
import errno
import json
import os
import shutil
import signal
import socketserver
import subprocess
import sys
import threading
import time
import urllib.parse
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fancfg  # noqa: E402
import fansens  # noqa: E402

APP_NAME = "com.silasspace.fancron"

#: 应用的公开路径（统一网关前缀）。
#:
#: 第三方应用的网关前缀必须是 /app/{appname}，且公开路径里不能带点 ——
#: 官方应用 trim.sync_server 的前缀就是 /app/trim-sync_server/（点换短横），
#: 而 /app/trim.sync_server/ 是 404。所以包名里的点要换成短横。
#: 1.0.11 用 /app/com.silasspace.fancron（带点）404，
#: 1.0.12 用 /app/fancron（不带点但不是 /app/{appname}）同样 404。
PUBLIC_PATH = "/app/com-silasspace-fancron"

#: 管理员手动初始化切档特权通道的命令。
#: run-as=package 时安装期脚本没有 root，装不了助手，只能让管理员执行一次。
PRIV_SETUP_CMD = ("sudo python3 /var/apps/%s/cmd/fanprep --allow-user-owned-source"
                   % APP_NAME)
APP_TITLE = "风扇模式定时"
VERSION = "0.4.1"

MODE_QUIET = fancfg.MODE_QUIET
MODE_BALANCE = fancfg.MODE_BALANCE
MODE_NAMES = {MODE_QUIET: "静音", MODE_BALANCE: "均衡"}

#: fnOS 把风扇档位持久化在这里，界面读的就是它。
SYSINFO_PATH = "/usr/trim/etc/trim_sysinfo.json"

#: 一次性特权助手的安装位置。安装脚本以 root 装它，包用户只能经 sudoers
#: 白名单按固定参数调用它。特权只在切档那一瞬间存在。
HELPER_PATH = "/usr/local/lib/fancron/fanctl"

#: 内部节奏，不暴露给用户。
POLL_INTERVAL = 20

#: 温度曲线：控制器线程按 HISTORY_INTERVAL 秒采一次，落盘到 temperature.jsonl，
#: 滚动保留最近 HISTORY_RETAIN 秒（24 小时）。
#: 放在后端并持久化，是因为 NAS 是常驻服务 —— 页面关掉、服务重启这段时间都该留下记录。
#: 没读到温度的时刻不补点、不填 0：没有记录就是没有记录，曲线在缺口处断开。
HISTORY_INTERVAL = 20
HISTORY_RETAIN = 24 * 3600
HISTORY_MAX = HISTORY_RETAIN // HISTORY_INTERVAL
#: 追加写超过 HISTORY_MAX 这么多行后压缩一次文件（约每两小时一次，别每 20 秒重写）。
HISTORY_COMPACT_MARGIN = 360

#: 切换记录最多保留多少条。
LOG_KEEP = 200

#: 切换失败后的重试间隔（秒）：失败一次翻倍，封顶 RETRY_BACKOFF_MAX。
#: 必须比 systemd 的启动频率限制宽松，否则重试本身会把服务打进限流。
RETRY_BACKOFF_MIN = 60
RETRY_BACKOFF_MAX = 600

MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
}

#: 请求体上限。
MAX_BODY = 256 * 1024


class Log:
    """线程安全的追加日志：写文件（可选）同时写 stderr。

    用可重入锁 RLock：信号处理路径与普通日志可能落在同一个线程里重入，
    普通锁在这种情况下会自锁。
    """

    def __init__(self, path=None, stream=sys.stderr):
        self.path = path
        self.stream = stream
        self.lock = threading.RLock()

    @staticmethod
    def _stamped(message):
        return "%s - %s" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), message)

    def _write_file(self, line):
        if not self.path:
            return
        try:
            with open(self.path, "a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            pass

    def __call__(self, message):
        line = self._stamped(message)
        with self.lock:
            self._write_file(line)
            try:
                self.stream.write(line + "\n")
                self.stream.flush()
            except (OSError, ValueError):
                pass


# ------------------------------------------------------------------ helper ---


class PrivilegeError(Exception):
    """特权通道不可用：助手缺失、sudo 被拒 —— 换句话说，权限/安装问题。"""


class OperationError(Exception):
    """助手跑起来了，但操作本身失败（写配置、重启服务……）—— 不是权限问题。"""


class PrivHelper:
    """通过 sudo 调用一次性特权助手。

    助手在 /usr/local/lib/fancron/fanctl，由安装脚本以 root 装好，
    sudoers 只放行 get / set 1 / set 2 / ping 四条固定命令。

    这样安排的好处：特权只在切档那一瞬间存在，守护进程本身始终是包用户。
    """

    def __init__(self, log, path=None):
        self.log = log
        self.path = path or HELPER_PATH
        self.lock = threading.Lock()

    def available(self):
        return os.path.isfile(self.path) and os.access(self.path, os.X_OK)

    def _sudo(self):
        return shutil.which("sudo") or "/usr/bin/sudo"

    def _call(self, args, timeout=40):
        command = [self._sudo(), "-n", self.path] + list(args)
        env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"}
        try:
            result = subprocess.run(command, capture_output=True, text=True,
                                    timeout=timeout, env=env)
        except subprocess.TimeoutExpired:
            raise PrivilegeError("特权助手执行超时")
        except OSError as exc:
            raise PrivilegeError("无法执行 sudo：%s" % exc)

        lines = (result.stdout or "").strip().splitlines()
        payload = None
        if lines:
            try:
                payload = json.loads(lines[-1])
            except ValueError:
                payload = None
        if payload is None:
            detail = (result.stderr or "").strip()[:200]
            if "password is required" in detail:
                raise PrivilegeError("sudo 需要密码，特权通道没有生效")
            raise PrivilegeError("特权助手执行失败：%s" % (detail or "无输出"))
        if not payload.get("ok"):
            # 助手自己报的错 —— 是操作失败，不是权限不足。
            # 混为一谈会让人以为「装个权限」就能解决。
            raise OperationError(payload.get("error") or "特权助手执行失败")
        return payload

    def set_mode(self, mode):
        mode = int(mode)
        if mode not in (MODE_QUIET, MODE_BALANCE):
            raise PrivilegeError("非法档位：%d" % mode)
        if not self.available():
            raise PrivilegeError(self._missing_helper_message())
        with self.lock:
            payload = self._call(["set", str(mode)])
        return int(payload.get("mode", mode))

    def get_mode(self):
        if not self.available():
            raise PrivilegeError(self._missing_helper_message())
        with self.lock:
            payload = self._call(["get"])
        mode = payload.get("mode")
        return int(mode) if mode is not None else None

    def _missing_helper_message(self):
        """助手没装时的说法 —— 必须给出下一步该做什么，而不是只说「权限不足」。"""
        return ("特权助手 %s 还没装好，切档需要它。"
                "请管理员在 NAS 上执行一次：%s" % (self.path, PRIV_SETUP_CMD))

    def close(self):
        pass


# ------------------------------------------------------------------ 温度读数 ---


def round_temp(value, digits=1):
    """温度统一到一位小数。

    传感器原始值是毫摄氏度换算出来的（44.625），三位小数是噪声不是变化，
    显示出来只会让人以为机器出了毛病。后端先收好，前端就不用各写各的。
    """
    if value is None:
        return None
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ 档位 ---


def read_sysinfo_gear(path=SYSINFO_PATH):
    """读 fnOS 持久化文件里的档位。读不到返回 None。"""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    gear = data.get("fan_gear")
    # fnOS 自己可能写了 3（性能）——这里只是读出来展示，认一下。
    return gear if gear in (1, 2, 3) else None


def sysinfo_readable(path=SYSINFO_PATH):
    """持久化文件能不能直接读。

    不能读的话，档位只能问特权助手 —— 这时候要记住，别每 20 秒敲一次 sudo。
    """
    return os.access(path, os.R_OK)


# ------------------------------------------------------------------ 记录 ---


class SwitchLog:
    """切换记录：只记「档位变了」这件事。

    不记温度流水账 —— 用户真正会问的是「风扇怎么突然变吵了」，
    而答案就在这几十行里。
    """

    def __init__(self, path, keep=LOG_KEEP):
        self.path = path
        self.keep = keep
        self.lock = threading.Lock()

    def record(self, old_mode, new_mode, reason):
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = "%s  %s → %s  %s" % (
            stamp,
            MODE_NAMES.get(old_mode, old_mode),
            MODE_NAMES.get(new_mode, new_mode),
            reason or "",
        )
        with self.lock:
            try:
                with open(self.path, "a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
            except OSError:
                return None
            self._trim()
        return line

    def _trim(self):
        """只保留最近 keep 条。"""
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                lines = handle.read().splitlines()
        except OSError:
            return
        if len(lines) <= self.keep:
            return
        try:
            with open(self.path, "w", encoding="utf-8") as handle:
                handle.write("\n".join(lines[-self.keep:]) + "\n")
        except OSError:
            pass

    def entries(self, limit=50):
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                lines = [line for line in handle.read().splitlines() if line.strip()]
        except OSError:
            return []
        return lines[-limit:]


class TempHistory:
    """CPU 温度历史：内存 + JSONL 追加写文件，重启后接着用。

    只记录「真的读到了温度」的时刻：传感器读不到时什么都不写，不补 0、
    不插值。页面拿到缺口会断线展示 —— 没有记录的地方就是没有记录。
    文件在 $TRIM_PKGVAR/temperature.jsonl，每行一个
    {"t": "2026-12-20T10:00:00", "cpu": 42.5}。
    """

    def __init__(self, path=None, retain=HISTORY_RETAIN,
                 max_entries=HISTORY_MAX):
        self.path = path
        self.retain = retain
        self.max_entries = max_entries
        self.lock = threading.RLock()
        self.entries = []
        self._lines_on_disk = 0
        self._load()

    def _load(self):
        if not self.path:
            return
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                lines = handle.read().splitlines()
        except OSError:
            return
        self._lines_on_disk = len(lines)
        cutoff = datetime.now() - timedelta(seconds=self.retain)
        loaded = []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if not isinstance(item, dict):
                continue
            stamp = item.get("t")
            value = item.get("cpu")
            if not isinstance(stamp, str):
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            try:
                when = datetime.fromisoformat(stamp)
            except ValueError:
                continue
            if when < cutoff:
                continue
            loaded.append({"t": stamp, "cpu": float(value)})
        loaded.sort(key=lambda item: item["t"])
        self.entries = loaded[-self.max_entries:]

    def record(self, now, temp):
        """记一条。距上一条不足采样间隔就跳过；返回是否真的记下了。"""
        try:
            value = float(temp)
        except (TypeError, ValueError):
            return False
        with self.lock:
            if self.entries:
                try:
                    gap = (now - datetime.fromisoformat(self.entries[-1]["t"])).total_seconds()
                except (KeyError, TypeError, ValueError):
                    gap = HISTORY_INTERVAL
                if gap < HISTORY_INTERVAL:
                    return False
            self.entries.append({"t": now.isoformat(timespec="seconds"), "cpu": value})
            self._prune(now)
            self._append(self.entries[-1])
            return True

    def _prune(self, now):
        """内存里只留最近 retain 秒、最多 max_entries 条。"""
        cutoff = now - timedelta(seconds=self.retain)
        while len(self.entries) > self.max_entries:
            self.entries.pop(0)
        while self.entries:
            try:
                first = datetime.fromisoformat(self.entries[0]["t"])
            except (KeyError, TypeError, ValueError):
                self.entries.pop(0)
                continue
            if first < cutoff:
                self.entries.pop(0)
            else:
                break

    def _append(self, entry):
        if not self.path:
            return
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        try:
            directory = os.path.dirname(self.path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as handle:
                handle.write(line)
            self._lines_on_disk += 1
        except OSError:
            return
        if self._lines_on_disk > self.max_entries + HISTORY_COMPACT_MARGIN:
            self._rewrite()

    def _rewrite(self):
        """把文件重写成内存里当前保留的记录（写临时文件再原子替换）。"""
        if not self.path:
            return
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as handle:
                for item in self.entries:
                    handle.write(json.dumps(item, ensure_ascii=False) + "\n")
            os.replace(tmp, self.path)
            self._lines_on_disk = len(self.entries)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    def samples(self):
        with self.lock:
            return [dict(item) for item in self.entries]


# ------------------------------------------------------------- 时间表解析 ---


def minutes_of_day(text):
    """'22:00' -> 1320。非法返回 None。"""
    if not isinstance(text, str):
        return None
    parts = text.strip().split(":")
    if len(parts) != 2:
        return None
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    if hour > 23 or minute > 59 or hour < 0 or minute < 0:
        return None
    return hour * 60 + minute


def rule_matches(rule, now):
    """时段在 now 时刻是否生效。

    start == end 视为全天。
    start > end 表示跨零点：晚上 22:00 到次日 08:00 都算这一条。
    """
    start = minutes_of_day(rule.get("start"))
    end = minutes_of_day(rule.get("end"))
    if start is None or end is None:
        return False
    current = now.hour * 60 + now.minute
    if start == end:
        return True
    if start < end:
        return start <= current < end
    return current >= start or current < end


def match_schedule(rules, now):
    """返回 (档位, 规则说明)。命中数组里第一条。都没命中返回默认档位。"""
    for rule in rules or []:
        if not isinstance(rule, dict) or rule.get("invalid"):
            continue
        if rule_matches(rule, now):
            mode = rule.get("mode")
            if mode in (MODE_QUIET, MODE_BALANCE):
                label = "%s-%s → %s" % (rule.get("start"), rule.get("end"),
                                        MODE_NAMES[mode])
                return mode, label
    return fancfg.DEFAULT_MODE, "没有时段覆盖，按%s算" % MODE_NAMES[fancfg.DEFAULT_MODE]


def next_switch(rules, now):
    """下一次可能切换的时刻与说明。

    取所有时段的开始/结束时间里离现在最近的那个（今天或明天）。
    """
    candidates = set()
    for rule in rules or []:
        if not isinstance(rule, dict):
            continue
        for key in ("start", "end"):
            value = minutes_of_day(rule.get(key))
            if value is not None:
                candidates.add(value)
    if not candidates:
        return None, None
    current = now.hour * 60 + now.minute
    future = sorted(v for v in candidates if v > current)
    if future:
        delta = future[0] - current
    else:
        delta = (min(candidates) + 24 * 60) - current
    when = now + timedelta(minutes=delta)
    target, _ = match_schedule(rules, when)
    return when, MODE_NAMES.get(target, target)


# ------------------------------------------------------------------ 控制器 ---


class Controller:
    """调度核心：读温度 → 算档位 → 写硬件。"""

    def __init__(self, paths, log, gear, switch_log):
        self.paths = paths
        self.log = log
        self.gear = gear
        self.switch_log = switch_log
        self.lock = threading.RLock()
        self.stopping = threading.Event()
        self.config = fancfg.normalise(None)
        self.state = {
            "mode": None,
            "reason": "尚未评估",
            "rule_label": None,
            "last_error": None,
            "last_change": None,
            "source": "unknown",
        }
        self.override_mode = None
        self.override_until = None
        self.last_applied = None
        # 切换失败后的重试：待切的档位、下次重试时间、当前退避间隔。
        self.pending_mode = None
        self.pending_retry_at = None
        self.retry_backoff = RETRY_BACKOFF_MIN
        # 温度采样历史：启动时从 temperature.jsonl 读回，新样本接着追加落盘
        self.history = TempHistory(paths.get("temp_history"))

    # -- 配置 ---------------------------------------------------------------

    def load_config(self):
        config, status = fancfg.load(self.paths["config"])
        if status == "corrupt":
            backup = fancfg.backup_corrupt(self.paths["config"])
            self.log("配置文件损坏，已备份为 %s，改用默认配置"
                     % (backup or "(备份失败)"))
            fancfg.save(self.paths["config"], config)
        elif status == "missing":
            self.log("没有配置文件，写入默认配置")
            fancfg.save(self.paths["config"], config)
        with self.lock:
            self.config = config
        return config

    def apply_config(self, config):
        """校验 → 落盘 → 立即生效。落盘在锁内，避免并发写丢更新。

        改配置同时解除手动/外部覆盖 —— 用户改了时间表就说明他改主意了，
        之前那次手动设定不该继续压着新计划。之前没解这一步，表现就是
        「改了时间表也不生效」，只能重启应用。
        """
        cleaned = fancfg.normalise(config)
        conflict = fancfg.describe_conflicts(cleaned["rules"])
        if conflict:
            # 新交互要求时段互不重叠；前端已实时拦截，这里兜底防绕过接口。
            raise fancfg.RuleConflict(conflict)
        with self.lock:
            fancfg.save(self.paths["config"], cleaned)
            self.config = cleaned
            self.override_mode = None
            self.override_until = None
        # 立刻按新计划评估一次，别等下一个轮询周期。
        self.tick()
        return cleaned

    # -- 采集 ---------------------------------------------------------------

    def collect(self):
        return {"cpu": fansens.read_cpu_temperature()}

    # -- 评估 ---------------------------------------------------------------

    def evaluate(self, now=None):
        """算出此刻应处的档位和理由。"""
        now = now or datetime.now()
        with self.lock:
            rules = copy.deepcopy(self.config.get("rules", []))
        mode, label = match_schedule(rules, now)
        return {"mode": mode, "rule_label": label, "reason": "按计划"}

    # -- 执行 ---------------------------------------------------------------

    def current_mode(self):
        """读当前档位。

        优先读 fnOS 的持久化文件（非特权就够）；文件读不了才问特权助手。
        """
        gear = read_sysinfo_gear()
        if gear is not None:
            return gear
        if not sysinfo_readable():
            try:
                return self.gear.get_mode()
            except Exception as exc:  # noqa: BLE001
                self.state["last_error"] = "读取档位失败：%s" % exc
                return None
        return None

    def apply_mode(self, mode):
        """把档位写到硬件。

        走一次性特权助手：它以 root 写 fnOS 的持久化文件、重启拥有档位的服务，
        然后立刻退出 —— 特权只在这一瞬间存在，守护进程始终是包用户。

        两类失败要分开说：
          * 权限不足 —— 助手没装好、sudo 被拒，得管理员处理；
          * 切换失败 —— 助手跑起来了，但写配置或重启服务失败，会自动重试。
        两者都不能静默 —— 静默失败会让人以为计划还在跑，
        其实风扇根本没被管起来。
        """
        try:
            actual = self.gear.set_mode(mode)
        except PrivilegeError as exc:
            self.state["last_error"] = "权限不足：%s" % exc
            self.log("写入档位失败（权限不足）：%s" % exc)
            self._defer_retry(mode)
            return False
        except OperationError as exc:
            self.state["last_error"] = "切换失败：%s" % exc
            self.log("写入档位失败：%s" % exc)
            self._defer_retry(mode)
            return False
        except Exception as exc:  # noqa: BLE001
            self.state["last_error"] = "写入档位失败：%s" % exc
            self.log("写入档位失败：%s" % exc)
            self._defer_retry(mode)
            return False

        self._clear_retry()
        self.state["last_error"] = None
        self.last_applied = actual
        return True

    # -- 失败重试 -------------------------------------------------------------

    def _defer_retry(self, mode):
        """记下一次待重试的切换，间隔自动拉长。

        为什么要退避：每次切换都要重启 sysinfo_service，而 systemd 对
        「启动过于频繁」有硬限制（默认 10 秒 5 次）。失败后还按 20 秒的
        轮询节奏去重试，等于自己把服务打进限流，错误就永远好不了。
        """
        with self.lock:
            self.pending_mode = mode
            self.pending_retry_at = (datetime.now()
                                     + timedelta(seconds=self.retry_backoff))
            self.retry_backoff = min(self.retry_backoff * 2, RETRY_BACKOFF_MAX)
        self.log("将在 %d 秒后重试切换到档位 %s" % (self.retry_backoff // 2, mode))

    def _clear_retry(self):
        with self.lock:
            self.pending_mode = None
            self.pending_retry_at = None
            self.retry_backoff = RETRY_BACKOFF_MIN

    # -- 采样历史 ------------------------------------------------------------

    def sample_temperature(self, now=None):
        """把当前 CPU 温度记进历史。温度只用于展示，不参与任何判断。"""
        now = now or datetime.now()
        try:
            temp = fansens.read_cpu_temperature()
        except Exception:  # noqa: BLE001 - 采样失败不能影响调度
            return
        if temp is None:
            return
        self.history.record(now, temp)

    def history_samples(self):
        return self.history.samples()

    def tick(self):
        with self.lock:
            config = copy.deepcopy(self.config)
        now = datetime.now()
        evaluation = self.evaluate(now)
        self.sample_temperature(now)

        hardware = self.current_mode()
        with self.lock:
            self.state["mode"] = hardware
            self.state["rule_label"] = evaluation.get("rule_label")

        # 有人从别处（fnOS 界面）改了档位：记住它，别跟人抢。
        if hardware is not None and self.last_applied is not None \
                and hardware != self.last_applied:
            with self.lock:
                self.override_mode = hardware
                self.override_until = next_switch(config.get("rules"), now)[0]
            self.last_applied = hardware

        target = evaluation.get("mode")
        with self.lock:
            if (self.override_mode is not None
                    and self.override_until and now < self.override_until):
                target = self.override_mode
                evaluation["reason"] = "手动设定"

        # --- 上次切换失败过 ---
        # 失败一次就把档位记下来，等退避时间到了再试。
        # 不退避不行：每次切换都要重启 sysinfo_service，systemd 对
        # 「启动过于频繁」有硬限制（默认 10 秒 5 次），
        # 按轮询节奏硬重试等于自己把服务打进限流，错误就永远好不了。
        with self.lock:
            pending = self.pending_mode
            due = self.pending_retry_at
        if pending is not None:
            if target is not None and target != pending:
                # 计划变了 —— 旧的待重试作废，按新计划走
                self._clear_retry()
                pending = None
            elif due is not None and now >= due:
                self.log("重试切换到档位 %s" % pending)
                if self.apply_mode(pending):
                    hardware = self.current_mode()
                    with self.lock:
                        self.state["mode"] = hardware
                with self.lock:
                    pending = self.pending_mode
            if pending is not None:
                with self.lock:
                    self.state["reason"] = "切换失败，等待重试"
                    self.state["source"] = "schedule"
                return

        if hardware is None:
            return

        if target is None:
            with self.lock:
                self.state["reason"] = evaluation.get("reason")
            return

        if target != hardware:
            if self.apply_mode(target):
                with self.lock:
                    self.state["mode"] = target
                    self.state["last_change"] = now.isoformat(timespec="seconds")
                    self.state["source"] = "schedule"
                    self.state["reason"] = evaluation.get("reason")
                self.log("档位 %s → %s（%s）"
                         % (MODE_NAMES.get(hardware, hardware),
                            MODE_NAMES.get(target, target), evaluation.get("reason")))
                self.switch_log.record(hardware, target, evaluation.get("reason"))
        else:
            with self.lock:
                self.state["reason"] = evaluation.get("reason")
                self.state["source"] = "schedule"
                self.last_applied = hardware

    def manual_mode(self, mode):
        """界面上的手动切换：立即生效，并保持到下一个切换点。"""
        with self.lock:
            config = copy.deepcopy(self.config)
        now = datetime.now()
        previous = self.current_mode()
        ok = self.apply_mode(mode)
        if ok:
            with self.lock:
                self.override_mode = mode
                self.override_until = next_switch(config.get("rules"), now)[0]
                self.state["mode"] = mode
                self.state["source"] = "manual"
                self.state["reason"] = "手动设定"
                self.state["last_change"] = now.isoformat(timespec="seconds")
            # 切到自己本来就在的档位不算变化，不写记录。
            if previous != mode:
                self.switch_log.record(previous if previous is not None else mode,
                                       mode, "手动设定")
        return ok

    def clear_override(self):
        """清掉手动/外部覆盖，回到按计划走。"""
        with self.lock:
            self.override_mode = None
            self.override_until = None
        self.tick()
        return True

    def snapshot(self):
        with self.lock:
            state = dict(self.state)
            config = copy.deepcopy(self.config)
        now = datetime.now()
        when, what = next_switch(config.get("rules"), now)
        with self.lock:
            override_until = self.override_until
        state.update({
            "cpu": round_temp(fansens.read_cpu_temperature()),
            "fan_rpm": fansens.read_fan_speed(),
            "sysinfo_gear": read_sysinfo_gear(),
            "now": now.isoformat(timespec="seconds"),
            "next_switch_at": when.strftime("%H:%M") if when else None,
            "next_switch_to": what,
            "override_until": override_until.strftime("%H:%M") if override_until else None,
        })
        return state, config

    def run(self):
        self.log("%s %s 启动" % (APP_TITLE, VERSION))
        while not self.stopping.is_set():
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001 - 主循环必须活着
                self.log("调度循环异常：%s" % exc)
                with self.lock:
                    self.state["last_error"] = str(exc)
            self.stopping.wait(POLL_INTERVAL)
        self.log("%s 已停止" % APP_TITLE)

    def shutdown(self):
        self.stopping.set()


# ---------------------------------------------------------------- HTTP 层 ---


class UnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    """把 BaseHTTPRequestHandler 架在 Unix domain socket 上的多线程服务器。

    http.server 只提供 TCP 版本，但 BaseHTTPRequestHandler 本身只依赖流式
    读写，因此可以和 UnixStreamServer 组合。
    """

    daemon_threads = True
    request_queue_size = 64

    def __init__(self, socket_path, handler_class, app):
        self.socket_path = socket_path
        self.app = app
        self.base_path = "/"
        self.gateway_prefix = ""
        self.ui_dir = app.ui_dir
        # socket 权限 0600、属主是包用户 fancron：能连上的只有 fancron 自己
        # 和 root（fnOS 网关以 root 身份转发），本机其它用户连不上，
        # 因此没有网关身份头的请求可以视为可信直连。
        self.allow_direct = True
        socketserver.UnixStreamServer.__init__(self, socket_path, handler_class)

    def server_bind(self):
        socketserver.UnixStreamServer.server_bind(self)
        # BaseHTTPRequestHandler 会读这两个字段；Unix socket 没有 fqdn/端口，给占位值。
        self.server_name = "localhost"
        self.server_port = 0

    def server_close(self):
        socketserver.UnixStreamServer.server_close(self)
        try:
            os.unlink(self.socket_path)
        except OSError:
            pass


class Handler(BaseHTTPRequestHandler):
    """管理页的 HTTP 处理器：静态文件 + /api/*。

    鉴权约定：
      * 三个 X-Trim-* 身份头全都没有 → 视为本机直连 socket（socket 是 0600，
        只有包用户和 root 连得上）→ 放行；
      * 只要出现其中任意一个头 → 必须按网关身份完整校验：userid 与 username
        齐全、isadmin 为真，缺一项就拒绝。
    """

    server_version = "%s/%s" % (APP_NAME, VERSION)
    protocol_version = "HTTP/1.1"
    app = None

    def log_message(self, fmt, *args):
        pass

    # -- 响应 ---------------------------------------------------------------

    def _write(self, status, body, content_type="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _ok(self, payload):
        self._write(200, payload)

    def _fail(self, status, message):
        self._write(status, {"ok": False, "error": message})

    def _route_path(self):
        """取出去掉网关前缀、解码后的应用内路径。"""
        route = urllib.parse.urlparse(self.path).path
        prefix = self.server.gateway_prefix or ""
        if prefix and route.startswith(prefix):
            route = route[len(prefix):]
        route = "/" + route.lstrip("/")
        return urllib.parse.unquote(route)

    # -- 鉴权 ---------------------------------------------------------------

    def _identity(self):
        """读网关注入的三个身份头。"""
        def header(name):
            raw = self.headers.get(name)
            if raw is None:
                return None
            cleaned = raw.strip()
            return cleaned or None

        raw_admin = self.headers.get("X-Trim-Isadmin")
        return {
            "userid": header("X-Trim-Userid"),
            "username": header("X-Trim-Username"),
            "isadmin": (raw_admin or "").strip().lower() in ("1", "true", "yes"),
            "admin_raw": raw_admin,
        }

    def _require_admin(self):
        """鉴权通过返回 True；否则写好错误响应并返回 False。"""
        caller = self._identity()
        any_header = bool(caller["userid"] or caller["username"] or caller["admin_raw"])
        if not any_header:
            if getattr(self.server, "allow_direct", True):
                return True
            self._fail(401, "缺少身份信息")
            return False
        if not caller["userid"] or not caller["username"]:
            self._fail(403, "身份信息不完整")
            return False
        if not caller["isadmin"]:
            self._fail(403, "只有管理员可以操作风扇模式定时")
            return False
        return True

    def _read_json(self):
        """读 JSON 请求体。

        超长或 chunked 时必须把 body 读干净并断开连接，否则残留字节会被
        当成下一个请求的起始行（请求走私）。
        """
        encoding = (self.headers.get("Transfer-Encoding") or "").lower()
        if encoding == "chunked":
            self.close_connection = True
            return None
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self.close_connection = True
            return None
        if length <= 0:
            return None
        if length > MAX_BODY:
            self.close_connection = True
            unread = length
            while unread > 0:
                piece = self.rfile.read(min(65536, unread))
                if not piece:
                    break
                unread -= len(piece)
            return None
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None

    # -- 静态文件 -----------------------------------------------------------

    def _serve_static(self, relative):
        try:
            root = os.path.realpath(self.server.ui_dir)
            target = os.path.realpath(os.path.join(root, relative.lstrip("/")))
        except (ValueError, OSError):
            self._fail(400, "非法路径")
            return
        if target != root and not target.startswith(root + os.sep):
            self._fail(403, "越权访问")
            return
        if not os.path.isfile(target):
            self._fail(404, "找不到资源")
            return
        extension = os.path.splitext(target)[1].lower()
        content_type = MIME_TYPES.get(extension, "application/octet-stream")
        try:
            with open(target, "rb") as handle:
                payload = handle.read()
        except OSError as exc:
            self._fail(500, str(exc))
            return
        if extension == ".html":
            # 前端用 __FC_BASE__ 占位拼网关前缀。只替换 HTML；
            # JS / CSS 原样输出，里面不能出现这个占位符。
            payload = payload.replace(b"__FC_BASE__", self.server.base_path.encode("utf-8"))
        self._write(200, payload, content_type)

    # -- 路由 ---------------------------------------------------------------

    def do_GET(self):
        route = self._route_path()
        controller = self.app.controller

        if route == "/api/status":
            state, config = controller.snapshot()
            return self._ok({"ok": True, "state": state, "config": config})
        if route == "/api/config":
            if not self._require_admin():
                return
            with controller.lock:
                config = copy.deepcopy(controller.config)
            return self._ok(config)
        if route == "/api/log":
            if not self._require_admin():
                return
            entries = self.app.switch_log.entries(limit=200)
            return self._ok({"ok": True, "entries": entries})
        if route == "/api/history":
            if not self._require_admin():
                return
            sensor = fansens.read_cpu_temperature() is not None
            return self._ok({"ok": True, "samples": controller.history_samples(),
                             "sensor": sensor})
        if route in ("/", "/index.html"):
            return self._serve_static("index.html")
        # 其余路径都当静态资源。别用「/app. 开头就拒绝」去拦 CGI 命名空间：
        # 前端自己的 app.js 正好叫这个名字，会被一并拦掉变成 404。
        return self._serve_static(route.lstrip("/"))

    def do_POST(self):
        route = self._route_path()
        controller = self.app.controller
        body = self._read_json()
        if body is None:
            body = {}

        if route == "/api/config":
            if not self._require_admin():
                return
            if not isinstance(body, dict):
                return self._fail(400, "配置格式不对")
            try:
                config = controller.apply_config(body)
            except fancfg.RuleConflict as exc:
                return self._fail(400, str(exc))
            except OSError as exc:
                return self._fail(500, "保存配置失败：%s" % exc)
            return self._ok({"ok": True, "config": config})

        if route == "/api/mode":
            if not self._require_admin():
                return
            mode = body.get("mode")
            if mode in (None, "auto", 0):
                controller.clear_override()
                return self._ok({"ok": True, "mode": "auto"})
            if mode not in (MODE_QUIET, MODE_BALANCE):
                return self._fail(400, "档位只能是 静音(1) 或 均衡(2)")
            if not controller.manual_mode(int(mode)):
                return self._fail(500, controller.state.get("last_error") or "切换失败")
            return self._ok({"ok": True, "mode": mode})

        if route == "/api/apply":
            if not self._require_admin():
                return
            controller.tick()
            state, _ = controller.snapshot()
            return self._ok({"ok": True, "state": state})

        return self._fail(404, "找不到资源")


# ------------------------------------------------------------------ 入口 ---


class App:
    def __init__(self, paths, log, gear, switch_log):
        self.paths = paths
        self.log = log
        self.gear = gear
        self.switch_log = switch_log
        self.ui_dir = paths["ui"]
        self.controller = Controller(paths, log, gear, switch_log)


def collect_paths(args):
    appdest = args.appdest
    etc = args.etc
    var = args.var
    ui = args.ui or os.path.join(appdest, "ui")
    os.makedirs(etc, exist_ok=True)
    os.makedirs(var, exist_ok=True)
    return {
        "appdest": appdest,
        "etc": etc,
        "var": var,
        "ui": ui,
        "config": os.path.join(etc, "config.json"),
        "log": os.path.join(var, "fancron.log"),
        "switch_log": os.path.join(var, "switch.log"),
        "temp_history": os.path.join(var, "temperature.jsonl"),
        # 网关只认 target 目录下的 app.sock，这个路径不能挪。
        "socket": os.path.join(appdest, "app.sock"),
        # 守护进程自己写自己的 pid —— cmd/main 外面包了一层 runuser，
        # 拿到的 $! 是 runuser 的 pid，不是它的。
        "pid": os.path.join(var, "fancron.pid"),
    }


def write_pid_file(path):
    """把自己的 pid 写进文件。"""
    try:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("%d\n" % os.getpid())
    except OSError:
        pass


def remove_pid_file(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def cmd_run(args):
    paths = collect_paths(args)
    log = Log(paths["log"])

    # 特权通道：sudo 白名单调用一次性助手。
    gear = PrivHelper(log)
    if not gear.available():
        log("特权助手 %s 不存在或不可执行 —— 切换档位会失败。"
            "请管理员执行一次：%s" % (gear.path, PRIV_SETUP_CMD))
    else:
        log("特权助手就绪：%s" % gear.path)

    switch_log = SwitchLog(paths["switch_log"])
    app = App(paths, log, gear, switch_log)
    app.controller.load_config()

    socket_path = paths["socket"]
    try:
        os.unlink(socket_path)
    except OSError:
        pass

    # bind 前先收紧 umask：umask 生效期间建出来的 socket 是 0755，
    # 本机任何用户都能直连。
    old_mask = os.umask(0o077)
    try:
        server = UnixHTTPServer(socket_path, Handler, app)
    except OSError as exc:
        # 最常见的原因：target 目录属主不是包用户，建不出 socket。
        # 那样网关只会回一个 Not Found，看着像路由问题 —— 必须说清下一步。
        log("建 socket 失败（%s）：%s" % (socket_path, exc))
        if exc.errno in (errno.EACCES, errno.EPERM, errno.ENOENT):
            log("多半是 target 目录的属主不是包用户 %s。"
                "请管理员执行一次：%s" % (APP_NAME, PRIV_SETUP_CMD))
        raise
    finally:
        os.umask(old_mask)
    os.chmod(socket_path, 0o600)

    server.gateway_prefix = args.gateway_prefix
    server.base_path = (args.gateway_prefix.rstrip("/") + "/") if args.gateway_prefix else "/"
    Handler.app = app

    controller = app.controller
    controller_thread = threading.Thread(target=controller.run, daemon=True)
    http_thread = threading.Thread(target=server.serve_forever, daemon=True)

    stopping = threading.Event()

    def handle_signal(signum, frame):
        # 信号处理器里只置标志，不做 IO —— 抢日志锁会死锁。
        stopping.set()

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    # 先起 HTTP 再起控制循环：反过来的话绑定失败会带着硬件状态一起退出。
    http_thread.start()
    controller_thread.start()
    write_pid_file(paths["pid"])
    log("Web 管理页已就绪，网关前缀 %s" % (args.gateway_prefix or "(无)"))

    try:
        while not stopping.is_set():
            stopping.wait(1.0)
            if not http_thread.is_alive():
                log("HTTP 线程已退出，守护进程退出")
                break
            if not controller_thread.is_alive():
                log("调度线程已退出，守护进程退出")
                break
    finally:
        controller.shutdown()
        try:
            server.shutdown()
        except Exception:  # noqa: BLE001
            pass
        server.server_close()
        gear.close()
        remove_pid_file(paths["pid"])
        log("已退出")
    return 0


def cmd_init_config(args):
    paths = collect_paths(args)
    config, status = fancfg.load(paths["config"])
    if status == "ok":
        print("配置已存在，未改动")
        return 0
    if status == "corrupt":
        backup = fancfg.backup_corrupt(paths["config"])
        print("配置损坏，已备份为 %s" % (backup or "(备份失败)"))
    fancfg.save(paths["config"], config)
    print("已写入默认配置 %s" % paths["config"])
    return 0


def cmd_status(args):
    paths = collect_paths(args)
    config, status = fancfg.load(paths["config"])
    print(json.dumps({
        "config": paths["config"],
        "config_status": status,
        "rules": len(config.get("rules", [])),
        "socket": paths["socket"],
        "socket_exists": os.path.exists(paths["socket"]),
        "pid_file": paths["pid"],
        "uid": os.geteuid(),
        "helper": HELPER_PATH,
        "helper_exists": os.path.isfile(HELPER_PATH),
        "sysinfo_readable": sysinfo_readable(),
    }, ensure_ascii=False, indent=2))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description="fancron 守护进程")
    # 公共参数只挂在子解析器上。挂在主解析器上会被 argparse 判定为
    # 「必须出现在子命令之前」，而 cmd/main 是把参数放在 run 之后的。
    sub = parser.add_subparsers(dest="command")
    for name, handler in (("run", cmd_run), ("init-config", cmd_init_config),
                          ("status", cmd_status)):
        child = sub.add_parser(name)
        child.add_argument("--appdest", required=True)
        child.add_argument("--etc", required=True)
        child.add_argument("--var", required=True)
        child.add_argument("--ui", default="")
        child.add_argument("--gateway-prefix", default=PUBLIC_PATH)
        child.set_defaults(func=handler)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 1
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
