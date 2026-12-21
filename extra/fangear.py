#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""fangear — fnOS 风扇档位读写助手（独立进程，只用标准库）。**不在应用包里。**

/usr/trim/lib/libtrim_machine.so 是 fnOS 未公开的接口，开发者协议禁止应用
使用未公开或不受支持的接口，所以应用包（package/）里不含任何 .so 调用：
正式路径是「写 trim_sysinfo.json + 重启 sysinfo_service」，全程只用公开的
文件与服务接口。

这个脚本只留作管理员的应急工具：某些机型上如果重启服务没有把档位真正应用到
硬件，可以手动跑一次，直接把档位写进硬件。需要 root。

用法：
  echo '{"op":"get"}' | sudo python3 extra/fangear.py
  echo '{"op":"set","mode":1}' | sudo python3 extra/fangear.py

协议：stdin 每行一个 JSON 请求，stdout 每行一个 JSON 响应。
  {"op": "get"} / {"op": "set", "mode": 2} / {"op": "ping"}

注意：裸进程里调这个 C 库有概率触发 general protection fault（它依赖 fnOS
服务进程初始化的设备 IO 映射表）。真要手动跑，挑风扇不重要的时刻。
"""

from __future__ import annotations

import ctypes
import glob
import json
import sys

#: fnOS 各机型暴露的 IO 映射表所在的库。优先用具体版本文件。
LIB_GLOB = "/usr/trim/lib/libtrim_machine.so*"

#: 档位值与 fnOS 官方接口一致。
MODE_QUIET = 1
MODE_BALANCE = 2
MODE_FULL = 3
VALID_MODES = (MODE_QUIET, MODE_BALANCE, MODE_FULL)

#: 这台机器上只有 (device=1, index=0) 这一路有效，其余组合返回 -1001。
#: 换机器时先跑 fancron 的「诊断」页确认，再改这里。
DEVICE = 1
INDEX = 0


class GearError(Exception):
    pass


def load_library():
    candidates = sorted(glob.glob(LIB_GLOB))
    # .so 是软链，排到最后；优先用具体版本文件。
    candidates.sort(key=lambda path: (path.endswith(".so"), path))
    if not candidates:
        raise GearError("找不到 %s" % LIB_GLOB)
    lib = ctypes.CDLL(candidates[-1])
    lib.trim_fan_gear_get.restype = ctypes.c_int
    lib.trim_fan_gear_get.argtypes = [ctypes.c_int, ctypes.c_int]
    lib.trim_fan_gear_set.restype = ctypes.c_int
    lib.trim_fan_gear_set.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
    return lib


class Gear:
    def __init__(self):
        self.lib = load_library()

    def get(self):
        code = self.lib.trim_fan_gear_get(DEVICE, INDEX)
        if code < 0:
            raise GearError("读取风扇档位失败，错误码 %d" % code)
        if code not in VALID_MODES:
            raise GearError("风扇档位返回值异常：%d" % code)
        return code

    def set(self, mode):
        mode = int(mode)
        if mode not in VALID_MODES:
            raise GearError("非法档位：%d" % mode)
        code = self.lib.trim_fan_gear_set(DEVICE, INDEX, mode)
        if code < 0:
            raise GearError("设置风扇档位失败，错误码 %d" % code)
        # 回读确认，别把「返回 0」当成「生效了」。
        actual = self.get()
        if actual != mode:
            raise GearError("写入后回读不一致：期望 %d，实际 %d" % (mode, actual))
        return actual


def main():
    try:
        gear = Gear()
    except Exception as exc:  # noqa: BLE001
        sys.stdout.write(json.dumps({"ok": False, "error": str(exc)}) + "\n")
        sys.stdout.flush()
        return 1

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except ValueError:
            response = {"ok": False, "error": "请求不是合法 JSON"}
        else:
            op = request.get("op")
            try:
                if op == "get":
                    response = {"ok": True, "mode": gear.get()}
                elif op == "set":
                    response = {"ok": True, "mode": gear.set(request.get("mode"))}
                elif op == "ping":
                    response = {"ok": True, "pong": True}
                else:
                    response = {"ok": False, "error": "未知操作：%r" % (op,)}
            except Exception as exc:  # noqa: BLE001
                response = {"ok": False, "error": str(exc)}
        sys.stdout.write(json.dumps(response) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
