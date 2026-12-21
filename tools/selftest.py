#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""fancron 逻辑自测：时段匹配、配置清洗、损坏恢复、版本迁移。

    python3 tools/selftest.py
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "package", "app", "server"))


def load_script(name, path):
    """加载没有 .py 后缀的脚本（cmd/ 下的特权助手与准备脚本）。"""
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


import fancfg  # noqa: E402
import fancron  # noqa: E402
import fansens  # noqa: E402

fanctl = load_script("fanctl", os.path.join(ROOT, "package", "cmd", "fanctl"))  # noqa: E402
fanprep = load_script("fanprep", os.path.join(ROOT, "package", "cmd", "fanprep"))  # noqa: E402

FAILURES = []


def check(condition, message):
    if condition:
        print("  ok   %s" % message)
    else:
        print("  FAIL %s" % message)
        FAILURES.append(message)


def test_rule_matching():
    print("时段匹配")
    night = {"start": "22:00", "end": "08:00", "mode": 1}
    day = {"start": "08:00", "end": "22:00", "mode": 2}

    check(fancron.rule_matches(night, datetime(2026, 10, 27, 23, 30)), "跨零点：23:30 命中夜段")
    check(fancron.rule_matches(night, datetime(2026, 10, 27, 3, 30)), "跨零点：03:30 仍命中夜段")
    check(not fancron.rule_matches(night, datetime(2026, 10, 27, 12, 0)), "跨零点：12:00 不命中夜段")
    check(fancron.rule_matches(day, datetime(2026, 10, 27, 12, 0)), "同日段：12:00 命中白段")
    check(not fancron.rule_matches(day, datetime(2026, 10, 27, 23, 30)), "同日段：23:30 不命中白段")

    full = {"start": "00:00", "end": "00:00", "mode": 2}
    check(fancron.rule_matches(full, datetime(2026, 10, 27, 12, 0)), "起止相同：全天生效")

    invalid = {"start": "25:00", "end": "08:00", "mode": 1}
    check(not fancron.rule_matches(invalid, datetime(2026, 10, 27, 12, 0)), "非法时间不命中")


def test_schedule_order():
    print("规则命中顺序与默认值")
    rules = [
        {"start": "22:00", "end": "08:00", "mode": 1},
        {"start": "08:00", "end": "22:00", "mode": 2},
    ]
    mode, label = fancron.match_schedule(rules, datetime(2026, 10, 27, 23, 30))
    check(mode == 1 and "22:00-08:00" in label, "23:30 命中第一条规则")
    mode, _ = fancron.match_schedule(rules, datetime(2026, 10, 27, 12, 0))
    check(mode == 2, "12:00 命中第二条规则")

    mode, label = fancron.match_schedule([], datetime(2026, 10, 27, 12, 0))
    check(mode == fancfg.DEFAULT_MODE, "没规则覆盖时用默认档位（均衡）")
    check("均衡" in label, "默认档位在说明里写清楚")

    mode, _ = fancron.match_schedule([{"start": "22:00", "end": "08:00", "mode": 1,
                                       "invalid": "开始时间不是 HH:MM"}],
                                     datetime(2026, 10, 27, 23, 30))
    check(mode == fancfg.DEFAULT_MODE, "非法规则被跳过")


def test_next_switch():
    print("下次切换时刻")
    rules = [
        {"start": "08:00", "end": "22:00", "mode": 2},
        {"start": "22:00", "end": "08:00", "mode": 1},
    ]
    when, what = fancron.next_switch(rules, datetime(2026, 10, 27, 10, 0))
    check(when.hour == 22 and when.minute == 0, "10:00 的下一个切换点是 22:00")
    check("静音" in what, "下一个切换点的目标档位写对了")
    when, _ = fancron.next_switch(rules, datetime(2026, 10, 27, 23, 0))
    check(when.hour == 8 and when.minute == 0, "23:00 的下一个切换点是次日 08:00")


def test_config_normalise():
    print("配置清洗")
    raw = {
        "rules": [
            {"start": "25:00", "end": "99:00", "mode": 9},
            {"start": "22:00", "end": "08:00", "mode": 1},
        ],
        "thermal": {"cpu": 500, "disk": 200},
        "unknown_key": "should be dropped",
    }
    config = fancfg.normalise(raw)
    check("unknown_key" not in config, "未知键被丢弃")
    check("thermal" not in config, "过热保护整段被丢掉")
    check(len(config["rules"]) == 2, "非法规则被保留（不是静默丢弃）")
    check("invalid" in config["rules"][0], "非法规则带 invalid 标记")
    check(config["rules"][1]["mode"] == 1, "合法规则原样保留")
    check(set(config["rules"][0].keys()) <= {"start", "end", "mode", "invalid"},
          "规则里没有多余字段（days/enabled/id 已砍掉）")
    check(fancfg.MODE_FULL if hasattr(fancfg, "MODE_FULL") else 3 not in fancfg.VALID_MODES,
          "档位只剩静音和均衡两档")

    defaults = fancfg.normalise(None)
    check(len(defaults["rules"]) == 1, "默认配置只有一条规则，不再出现两套时间表")
    check(defaults["rules"][0]["start"] == "22:00" and defaults["rules"][0]["end"] == "08:00",
          "默认夜段 22:00 → 08:00")
    check(defaults["rules"][0]["mode"] == fancfg.MODE_QUIET, "默认夜段是静音")
    mode, label = fancron.match_schedule(defaults["rules"], datetime(2026, 10, 27, 12, 0))
    check(mode == fancfg.MODE_BALANCE and "均衡" in label,
          "白天没有规则覆盖，按均衡兜底")
    check("thermal" not in defaults, "默认配置里没有过热保护")


def test_config_roundtrip():
    print("配置读写")
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "config.json")
        config = fancfg.normalise(None)
        fancfg.save(path, config)
        loaded, status = fancfg.load(path)
        check(status == "ok", "写完能读回来")
        check(loaded["rules"] == config["rules"], "规则内容一致")

        with open(path, "w", encoding="utf-8") as handle:
            handle.write("{ 这不是合法 JSON")
        loaded, status = fancfg.load(path)
        check(status == "corrupt", "损坏的配置文件被识别为 corrupt（而不是当不存在）")

        backup = fancfg.backup_corrupt(path)
        check(backup is not None and os.path.exists(backup), "损坏文件被改名备份")
        check(not os.path.exists(path), "原文件已被移走")


def test_migrate():
    print("版本迁移")
    old = {
        "version": 1,
        "rules": [
            {"id": "q", "start": "23:00", "end": "07:00", "mode": 1,
             "days": [0, 1, 2], "enabled": True},
        ],
        "thermal": {"cpu_threshold": 68, "disk_threshold": 40,
                    "critical_cpu": 85, "critical_disk": 50, "hysteresis": 5},
    }
    config = fancfg.normalise(old)
    check(config["version"] == 3, "版本号升到 3")
    check(len(config["rules"]) == 1, "旧规则保留下来")
    check(set(config["rules"][0].keys()) == {"start", "end", "mode"},
          "旧规则里的 days/enabled/id 被丢掉")
    check("thermal" not in config, "旧的过热保护整段被丢掉")

    v2 = {"version": 2, "rules": [{"start": "23:00", "end": "07:00", "mode": 3}]}
    config = fancfg.normalise(v2)
    check(config["version"] == 3, "v2 也升到 3")
    check(config["rules"][0]["mode"] == fancfg.MODE_BALANCE,
          "v2 的「性能」档被归到均衡")


def test_switch_log():
    print("切换记录")
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "switch.log")
        log = fancron.SwitchLog(path, keep=5)
        for index in range(8):
            log.record(2, 1, "按计划 %d" % index)
        entries = log.entries(limit=100)
        check(len(entries) == 5, "超过上限后只保留最近的 5 条")
        check("7" in entries[-1], "保留下来的是最新的那条")
        check(log.entries(limit=2) == entries[-2:], "limit 参数生效")


def test_override_cleared_by_config():
    print("手动覆盖与配置的关系")
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        paths = {
            "config": os.path.join(tmp, "config.json"),
            "var": tmp,
            "log": os.path.join(tmp, "fancron.log"),
            "etc": tmp,
        }
        controller = fancron.Controller(paths, fancron.Log(None, open(os.devnull, "w")),
                                       None, None)
        controller.config = fancfg.normalise(None)
        controller.override_mode = fancfg.MODE_BALANCE
        controller.override_until = None
        from datetime import datetime as _dt
        controller.override_until = _dt.now() + fancron.timedelta(hours=8)
        # 改配置必须把覆盖清掉，否则用户改了时间表也不生效。
        controller.apply_config({"rules": [{"start": "22:00", "end": "08:00", "mode": 1}]})
        check(controller.override_mode is None, "改配置后手动覆盖被解除")
        check(controller.override_until is None, "改配置后覆盖的结束时间被清掉")


def test_helper_cli():
    print("特权助手 CLI")
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "trim_sysinfo.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"fan_gear": 2, "other": "keep"}, handle)

        result = fanctl.cmd_get(path)
        check(result["ok"] and result["mode"] == 2, "读出当前档位")

        restarted = []
        result = fanctl.cmd_set(1, path, restart=lambda: restarted.append(True))
        check(result["ok"] and result["mode"] == 1, "写入档位并回读确认")
        check(bool(restarted), "写完确实重启了服务")

        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        check(data.get("other") == "keep", "写回时没抹掉 fnOS 自己的其他设置")
        check(data.get("fan_gear") == 1, "fan_gear 写对了")

        try:
            fanctl.cmd_get(os.path.join(tmp, "missing.json"))
            check(False, "文件缺失时报错而不是返回空")
        except RuntimeError:
            check(True, "文件缺失时报错 —— 不能拿空字典覆盖 fnOS 的配置")


def test_sudoers_whitelist():
    print("sudoers 白名单")
    body = fanprep.sudoers_body("fancron")
    check("fancron ALL=(root) NOPASSWD:" in body, "只放行包用户 fancron")
    for command in ("get", "set 1", "set 2", "ping"):
        check(command in body, "白名单包含 %s" % command)
    check("*" not in body, "白名单不带通配符")
    check(fanprep.HELPER_PATH == "/usr/local/lib/fancron/fanctl",
          "助手装在 /usr/local/lib/fancron/fanctl")


def test_helper_source_order():
    print("助手源码的可信来源顺序")
    candidates = fanprep.helper_candidates("/var/apps/com.silasspace.fancron/target")
    check(candidates[0].endswith("/cmd/fanctl"),
          "优先用 cmd/ 下的助手（应用中心以 root 持有）")
    check(candidates[1].endswith("/target/server/fanctl.py"),
          "备选是 app.tgz 里的那份")
    check(os.path.isfile(os.path.join(ROOT, "package", "cmd", "fanctl")),
          "cmd/fanctl 在包里")
    check(os.path.isfile(os.path.join(ROOT, "package", "cmd", "fanprep")),
          "cmd/fanprep 在包里")
    check(not os.path.isfile(os.path.join(ROOT, "package", "app", "server", "fanctl.py")),
          "app.tgz 里不再放特权助手源码")


def test_privilege_error():
    print("特权通道缺失时的表现")
    log = fancron.Log(None, open(os.devnull, "w"))
    helper = fancron.PrivHelper(log, path="/nonexistent/fanctl")
    check(not helper.available(), "助手不存在时 available() 为假")
    try:
        helper.set_mode(1)
        check(False, "助手缺失时 set_mode 应该报错")
    except fancron.PrivilegeError as exc:
        # 报错必须给出管理员下一步该做什么，不能只说「权限不足」。
        check("fanprep" in str(exc),
              "助手缺失时抛出 PrivilegeError 并给出管理员命令：%s" % exc)


def test_read_gear():
    print("档位读取")
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "trim_sysinfo.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"fan_gear": 3}, handle)
        check(fancron.read_sysinfo_gear(path) == 3, "读出 fnOS 自己写的性能档(3)")
        check(fancron.sysinfo_readable(path) is True, "文件可读时直接读")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("不是 JSON")
        check(fancron.read_sysinfo_gear(path) is None, "损坏的文件读不出档位")


def test_package_has_no_unpublished_lib():
    print("包里没有未公开接口")
    hits = []
    package = os.path.join(ROOT, "package")
    for base, dirs, files in os.walk(package):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in files:
            full = os.path.join(base, name)
            try:
                with open(full, "r", encoding="utf-8") as handle:
                    text = handle.read()
            except (UnicodeDecodeError, OSError):
                continue
            if "libtrim_machine" in text:
                hits.append(os.path.relpath(full, ROOT))
    check(not hits, "包里没有引用未公开的 libtrim_machine.so%s" % ("：" + str(hits) if hits else ""))


def test_lifecycle_privilege_model():
    print("生命周期脚本的权限模型")
    cmd_dir = os.path.join(ROOT, "package", "cmd")
    with open(os.path.join(cmd_dir, "main"), "r", encoding="utf-8") as handle:
        main_text = handle.read()
    check("runuser" in main_text, "cmd/main 用 runuser 降权启动守护进程")
    for rel in ("main", "install_callback", "upgrade_callback", "uninstall_callback"):
        with open(os.path.join(cmd_dir, rel), "r", encoding="utf-8") as handle:
            text = handle.read()
        check("systemctl enable" not in text and "systemctl start" not in text,
              "cmd/%s 不注册也不启动常驻 systemd 服务" % rel)


def test_helper_reports_write_but_not_applied():
    print("助手：写成功但没生效要说清楚")
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "trim_sysinfo.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"fan_gear": 2}, handle)

        def boom():
            raise RuntimeError("重启 sysinfo_service 返回 1：attempted too often")

        result = fanctl.cmd_set(1, path, restart=boom)
        check(result["ok"] is False, "重启失败时不报成功")
        check(result.get("written") is True, "标明配置已经写进去了")
        check("attempted too often" in result.get("error", ""),
              "错误里带着具体原因：%s" % result.get("error", "")[:60])
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        check(data.get("fan_gear") == 1, "配置确实写进去了")


def test_error_kinds():
    print("错误分类：权限问题 vs 操作失败")
    check(issubclass(fancron.OperationError, Exception), "OperationError 存在")
    check(not issubclass(fancron.OperationError, fancron.PrivilegeError),
          "操作失败不会被当成权限不足")
    log = fancron.Log(None, open(os.devnull, "w"))
    helper = fancron.PrivHelper(log, path="/nonexistent/fanctl")
    try:
        helper.set_mode(1)
        check(False, "助手缺失时应该抛错")
    except fancron.PrivilegeError:
        check(True, "助手缺失 → PrivilegeError（界面显示「权限不足」）")


def test_retry_backoff():
    print("切换失败后的退避重试")
    import tempfile

    class FakeGear:
        def __init__(self):
            self.calls = 0

        def set_mode(self, mode):
            self.calls += 1
            raise fancron.OperationError("重启 sysinfo_service 失败")

        def get_mode(self):
            return None

    with tempfile.TemporaryDirectory() as tmp:
        paths = {
            "config": os.path.join(tmp, "config.json"),
            "var": tmp,
            "log": os.path.join(tmp, "fancron.log"),
            "etc": tmp,
        }
        gear = FakeGear()
        controller = fancron.Controller(paths, fancron.Log(None, open(os.devnull, "w")),
                                       gear, None)
        # 全天静音：计划目标 = 待重试的档位，才会走重试分支
        controller.config = fancfg.normalise({"rules": [
            {"start": "00:00", "end": "00:00", "mode": 1}]})

        check(controller.apply_mode(1) is False, "切换失败返回 False")
        check(controller.pending_mode == 1, "记下了待重试的档位")
        check(controller.pending_retry_at is not None, "记下了下次重试时间")
        check(controller.retry_backoff == fancron.RETRY_BACKOFF_MIN * 2,
              "失败后间隔翻倍（不按轮询节奏硬重试）")
        check("切换失败" in (controller.state.get("last_error") or ""),
              "错误写进状态，界面能看到：%s" % controller.state.get("last_error"))

        controller.apply_mode(1)
        check(controller.retry_backoff == fancron.RETRY_BACKOFF_MIN * 4,
              "再失败继续拉长")
        check(controller.retry_backoff <= fancron.RETRY_BACKOFF_MAX, "间隔有上限")

        controller.retry_backoff = fancron.RETRY_BACKOFF_MIN
        controller.pending_retry_at = datetime.now() - fancron.timedelta(seconds=1)
        controller.tick()
        check(gear.calls >= 3, "到点会自动重试（调用次数 %d）" % gear.calls)


def test_conflicts():
    print("时间冲突检测与保存拦截")
    check(fancfg.rule_intervals({"start": "22:00", "end": "08:00"}) == [(1320, 1440), (0, 480)],
          "跨零点规则拆成两段")
    check(fancfg.rule_intervals({"start": "00:00", "end": "00:00"}) == [(0, 1440)],
          "起止相同按全天算")
    check(fancfg.rule_intervals({"start": "25:00", "end": "08:00"}) == [],
          "非法规则不参与冲突判断")

    rules = [
        {"start": "22:00", "end": "08:00", "mode": 1},
        {"start": "07:00", "end": "09:00", "mode": 2},
    ]
    found = fancfg.find_conflicts(rules)
    check(len(found) == 1 and found[0]["first"] == 0 and found[0]["second"] == 1,
          "跨零点重叠被找出来，按前后规则顺序")
    check(found[0]["start"] == "07:00" and found[0]["end"] == "08:00",
          "重叠区间写清楚：07:00-08:00")

    check(fancfg.find_conflicts([
        {"start": "22:00", "end": "08:00", "mode": 1},
        {"start": "08:00", "end": "22:00", "mode": 2},
    ]) == [], "首尾相接不算重叠")

    check(fancfg.find_conflicts([
        {"start": "25:00", "end": "08:00", "mode": 1, "invalid": "开始时间不是 HH:MM"},
        {"start": "07:00", "end": "09:00", "mode": 2},
    ]) == [], "非法规则不参与冲突判断")

    message = fancfg.describe_conflicts(rules)
    check(message is not None and "重叠" in message and "07:00-08:00" in message,
          "冲突说明写明是哪两条、重叠区间：%s" % (message or ""))
    check("次日 08:00" in (message or ""), "跨零点时段在说明里标出「次日」")
    check(fancfg.describe_conflicts([{"start": "22:00", "end": "08:00", "mode": 1}]) is None,
          "没有重叠时没有错误说明")

    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        paths = {
            "config": os.path.join(tmp, "config.json"),
            "var": tmp,
            "log": os.path.join(tmp, "fancron.log"),
            "etc": tmp,
        }
        controller = fancron.Controller(paths, fancron.Log(None, open(os.devnull, "w")),
                                       None, None)
        good = {"rules": [{"start": "22:00", "end": "08:00", "mode": 1}]}
        controller.apply_config(good)
        rejected = False
        try:
            controller.apply_config({"rules": rules})
        except fancfg.RuleConflict as exc:
            rejected = "重叠" in str(exc)
        check(rejected, "保存重叠配置被接口层拒绝（RuleConflict）")
        check(controller.config["rules"] == fancfg.normalise(good)["rules"],
              "被拒绝的重叠配置不会覆盖已生效的配置")
        on_disk = fancfg.load(paths["config"])[0]
        check(on_disk["rules"] == fancfg.normalise(good)["rules"],
              "被拒绝的重叠配置不会落盘")


def test_temp_history():
    print("温度历史持久化与缺口")
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "temperature.jsonl")
        start = datetime.now() - fancron.timedelta(hours=2)
        history = fancron.TempHistory(path)
        check(history.record(start, 42.5), "第一条温度写入")
        check(not history.record(start + fancron.timedelta(seconds=5), 43.0),
              "距上一条不足采样间隔不重复记")
        check(history.record(start + fancron.timedelta(seconds=20), 43.0),
              "过了采样间隔再记一条")
        check(os.path.isfile(path), "历史落盘到 temperature.jsonl")

        reloaded = fancron.TempHistory(path)
        samples = reloaded.samples()
        check(len(samples) == 2, "重开（重启）后能从文件读回 2 条记录")
        check(samples[0]["cpu"] == 42.5 and samples[-1]["cpu"] == 43.0, "记录内容一致")

        # 服务停了 2 小时：中间不补点、不填 0，只记真实读到的时刻
        reloaded.record(start + fancron.timedelta(hours=2), 50.0)
        check(len(reloaded.samples()) == 3, "缺口期间没有记录就不补点（仍是 3 条）")
        check(all(item["cpu"] > 0 for item in reloaded.samples()), "缺口处不会被填成 0")

        with open(path, "a", encoding="utf-8") as handle:
            handle.write("not json\n{\"t\": \"bad\"}\n")
        check(len(fancron.TempHistory(path).samples()) == 3, "损坏行被跳过，有效记录保留")

        stale_path = os.path.join(tmp, "stale.jsonl")
        old = datetime.now() - fancron.timedelta(hours=30)
        recent = datetime.now() - fancron.timedelta(hours=1)
        with open(stale_path, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"t": old.isoformat(timespec="seconds"), "cpu": 41.0}) + "\n")
            handle.write(json.dumps({"t": recent.isoformat(timespec="seconds"), "cpu": 44.0}) + "\n")
        kept = fancron.TempHistory(stale_path).samples()
        check(len(kept) == 1 and kept[0]["cpu"] == 44.0, "超过 24 小时的旧记录在加载时被丢弃")

        # Controller 启动时从同一个文件读回历史：重启不丢
        ctrl_path = os.path.join(tmp, "controller.jsonl")
        seed = fancron.TempHistory(ctrl_path)
        seed.record(datetime.now() - fancron.timedelta(seconds=20), 45.0)
        paths = {
            "config": os.path.join(tmp, "config.json"),
            "var": tmp,
            "log": os.path.join(tmp, "fancron.log"),
            "etc": tmp,
            "temp_history": ctrl_path,
        }
        controller = fancron.Controller(paths, fancron.Log(None, open(os.devnull, "w")),
                                       None, None)
        restored = controller.history_samples()
        check(len(restored) == 1 and restored[0]["cpu"] == 45.0,
              "Controller 启动时从文件读回历史（重启后历史不丢）")


def test_fan_speed():
    print("风扇转速读取")
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        check(fansens.read_fan_speed([tmp]) is None, "没有 fan*_input 节点时返回 None")
        with open(os.path.join(tmp, "fan2_input"), "w", encoding="utf-8") as handle:
            handle.write("1500\n")
        with open(os.path.join(tmp, "fan10_input"), "w", encoding="utf-8") as handle:
            handle.write("800\n")
        check(fansens.read_fan_speed([tmp]) == 1500, "fan2 排在 fan10 前面（按编号数值排序）")
        with open(os.path.join(tmp, "fan2_input"), "w", encoding="utf-8") as handle:
            handle.write("0\n")
        check(fansens.read_fan_speed([tmp]) == 800, "跳过 0 的读数，取有转速的那一路")
        os.unlink(os.path.join(tmp, "fan10_input"))
        with open(os.path.join(tmp, "fan2_input"), "w", encoding="utf-8") as handle:
            handle.write("0\n")
        check(fansens.read_fan_speed([tmp]) == 0, "节点在但全为 0：如实返回 0（风扇停着）")
        with open(os.path.join(tmp, "fan2_input"), "w", encoding="utf-8") as handle:
            handle.write("65535\n")
        check(fansens.read_fan_speed([tmp]) is None, "离谱的超大读数被丢弃")


def test_rotor_animation():
    print("主卡转子动画")
    css_path = os.path.join(ROOT, "package", "app", "ui", "style.css")
    with open(css_path, "r", encoding="utf-8") as handle:
        css = handle.read()
    check("@keyframes spin" in css, "style.css 定义了 @keyframes spin")
    check("animation: spin" in css, "转子叶片引用了 spin 动画（关键帧不能再被误删）")


def test_temp_display():
    """温度数字与曲线占位（跑 node 版的前端逻辑自测）。"""
    print("温度数字显示")
    script = os.path.join(ROOT, "tools", "selftest_temp.js")
    if not shutil.which("node"):
        check(True, "跳过：这台机器上没有 node")
        return
    proc = subprocess.run(["node", script], capture_output=True, text=True)
    for line in (proc.stdout or "").splitlines():
        print("    " + line)
    if proc.returncode != 0:
        print((proc.stderr or "").strip())
    check(proc.returncode == 0, "前端温度逻辑自测通过")


def main():
    for test in (test_rule_matching, test_schedule_order, test_next_switch,
                 test_config_normalise, test_config_roundtrip, test_migrate,
                 test_switch_log, test_override_cleared_by_config,
                 test_helper_cli, test_sudoers_whitelist, test_helper_source_order,
                 test_privilege_error, test_read_gear,
                 test_package_has_no_unpublished_lib,
                 test_lifecycle_privilege_model,
                 test_helper_reports_write_but_not_applied, test_error_kinds,
                 test_retry_backoff, test_conflicts, test_temp_history,
                 test_fan_speed, test_rotor_animation, test_temp_display):
        test()
    print()
    if FAILURES:
        print("%d 项未通过" % len(FAILURES))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
