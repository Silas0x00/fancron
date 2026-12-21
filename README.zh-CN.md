# fancron · 风扇模式定时

[English](README.md) | 简体中文

飞牛 NAS（fnOS）的**风扇档位定时器**：填几条「几点到几点用什么档位」，到点自动切换。

[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-fnOS-lightgrey.svg)](#环境要求)

![fancron 主界面](docs/screenshots/main.png)

只有两档：**静音** 和 **均衡**，按时间表自动切换。

## 目录

- [功能](#功能)
- [截图](#截图)
- [环境要求](#环境要求)
- [安装](#安装)
- [使用说明](#使用说明)
- [配置](#配置)
- [切换记录](#切换记录)
- [温度记录](#温度记录)
- [工作原理](#工作原理)
- [权限模型](#权限模型)
- [健壮性与安全设计](#健壮性与安全设计)
- [项目结构](#项目结构)
- [开发](#开发)
- [常见问题](#常见问题)
- [更新日志](#更新日志)
- [许可](#许可)
- [声明](#声明)

## 功能

- **定时计划**：把一天切成若干条互不重叠的「开始 → 结束 → 档位」时段，
  没排到的时间段按**均衡**运行。冲突时段在编辑时就提示并禁止添加；改动即保存、立即生效。
- **24 小时时段表盘**：拖动圆环两端的手柄（或点时间后用方向键微调）一次调好开始与结束，支持跨零点；
  其他时段占用的弧段会在环上标出，重叠时「完成」按钮禁用并写明与哪条时段重叠。
- **立刻切换**：静音 / 均衡 两个按钮立即生效，并保持到下一个切换点；
  「回到计划」可以立刻交还给时间表。
- **温度曲线**：读取 CPU 温度显示并画出最近 24 小时的曲线，历史落盘保存，重开页面或重启应用都还在；没有记录的时间段留缺口、不补 0，曲线在缺口处断开。曲线区始终展示，没曲线时区分「传感器不可用 / 数据积累中 / 接口失败」三种占位提示。
- **风扇转速**：系统暴露 `hwmon` 的 `fan*_input` 节点时顺带显示风扇转速（只读，读不到就不显示）。
- **切换记录**：只记档位发生变化的那一刻，磁盘保留最近 200 条，页面折叠展示最近 200 条。
- **零外部依赖**：后端纯 Python 标准库，前端纯静态 HTML / CSS / JS；不开放 TCP 端口，只监听应用内 Unix socket。

## 截图

顶部是主界面：当前生效档位、下次切换时间、CPU 温度曲线、定时计划与「立刻切换」。

| 24 小时时段表盘 | 手动模式与切换记录 |
|---|---|
| ![时段表盘](docs/screenshots/schedule-editor.png) | ![手动切换](docs/screenshots/manual-mode.png) |

左图拖动圆环两端的手柄调整开始与结束时间，可一键「全天」；右图是手动临时切到静音，
显示「到点自动回到计划」，下方展开切换记录。
三张截图对应 `docs/screenshots/` 里的 `main.png`、`schedule-editor.png`、`manual-mode.png`。

## 环境要求

- fnOS **1.1.3100** 及以上
- 支持 fnOS 风扇档位（`fan_gear`）的机型；`x86_64` / `arm64` 均可（纯 Python 脚本，无架构相关二进制）
- 系统自带 Python 3（只用标准库，无第三方依赖）

## 安装

仓库不提交 `.fpk` 构建产物（`dist/` 已被 `.gitignore` 忽略）。两种方式取安装包：

1. 从 [Releases](https://github.com/Silas0x00/fancron/releases) 下载已发布的
   `com.silasspace.fancron-<版本>-all-fn.fpk`；
2. 按「[开发](#开发)」自己打包，产物在 `dist/`。

Releases 里的包已用开发者证书签名，包内含 `META-INF/signature.json`、`META-INF/checksums.json`
和 `META-INF/developer.crt`。手动安装时若提示「未经验证应用」，说明装的是无签名的本地调试包
（`--nosign` 产物），正式发布请用签名包。

在 fnOS 应用中心安装；也可以用 `fnos-cli`：

```bash
fnos-cli app install-fpk dist/com.silasspace.fancron-0.4.1-all-fn.fpk --volume-id 2 --yes
```

装完在 fnOS 桌面点「风扇模式定时」打开管理页。安装、升级、卸载时会自动准备 / 刷新 / 清理特权通道，
**无需手动命令**。安装日志在 `/var/log/fancron-install.log`。

## 使用说明

- **定时计划**：一条时段 = 开始时间 → 结束时间 → 档位，**时段之间互不重叠**；
  没有时段覆盖的时间按均衡运行（列表末尾的「其余时间 → 均衡（默认）」）。跨零点的时段
  （如 22:00 → 次日 08:00）**从开始那天算到次日结束**，列表里结束时间会标「次日」。
- **编辑时段**：点时段上的时间打开 24 小时表盘，拖动圆环两端的手柄或点时间后用方向键微调，
  可一键「全天」。弹层里同时可以选档位；**与其他时段重叠时直接提示重叠区间并禁用「完成 / 添加」**。
  默认只装一条 22:00–08:00 静音时段，白天由均衡兜底，安装即用。
- **添加时段**：默认填入当天最大的空档；全天已排满时提示先调整或删除现有时段。
- **即改即生效**：调时间、切档位、删除、新增都不需要点保存，改完自动提交并立即生效；
  顶栏右上角显示「保存中… / 已生效 / 未生效」，失败会回滚到上一次生效的配置。删除后可从浮层「撤销」。
- **规则状态**：当前生效的时段标「现在生效」。
- **立刻切换**：页面上点「静音 / 均衡」会立即生效，并**保持到下一个计划切换点**
  （页面显示「手动设定到 HH:MM」）。**改时间表会立刻解除这次手动设定** —— 你改了计划就说明改主意了；
  「回到计划」按钮也能立刻解除。
- 老版本留下的重叠配置会显示一次性修复条，可点「自动裁剪重叠部分」或手动调整。
- 页面上的修改即时生效，不用重启应用。

## 配置

配置存在 `$TRIM_PKGETC/config.json`（通常是 `/vol2/@appconf/fancron/config.json`）。

```json
{
  "version": 3,
  "rules": [
    { "start": "22:00", "end": "08:00", "mode": 1 },
    { "start": "08:00", "end": "22:00", "mode": 2 }
  ]
}
```

- `mode`：`1` 静音 / `2` 均衡
- 时段之间不允许重叠：接口保存带重叠的配置会返回 400 并说明是哪两条重叠；
  页面编辑时也会实时拦截。没有时段覆盖的时间段按均衡算
- 守护进程仍按数组顺序匹配，但新交互下时段互不重叠，顺序不再影响结果
- 示例里两条时段首尾相接，不算重叠；`start` 与 `end` 相同表示全天
- 旧版本（v1 / v2）的配置会自动迁移：按星期的筛选、性能档、启停开关、双层阈值都会被丢掉
- 配置文件损坏时**不会被静默覆盖**：原文件先改名备份为 `config.json.corrupt-<时间>`，再写默认配置
- 非法规则不会被丢弃，页面上会标红提示

## 切换记录

存在 `$TRIM_PKGVAR/switch.log`，只记档位变化：

```
2026-10-28 20:30:35  均衡 → 静音  按计划
2026-10-28 08:00:02  静音 → 均衡  按计划
```

磁盘与页面均保留最近 200 条。

## 温度记录

存在 `$TRIM_PKGVAR/temperature.jsonl`，每行一条采样（约每 20 秒记一次，滚动保留最近 24 小时）：

```json
{"t": "2026-12-20T10:00:00", "cpu": 42.5}
```

- 传感器读不到温度的时刻不写记录、不补 0：**没有记录就是没有记录**，曲线在缺口处断开，不跨缺口连线
- 页面每 15 秒拉一次历史；没有曲线时曲线区显示占位提示，区分传感器不可用、数据积累中、接口失败
- 文件损坏的行会被跳过，有效记录保留

## 工作原理

fnOS 把风扇档位持久化在 `/usr/trim/etc/trim_sysinfo.json` 的 `fan_gear` 字段。
fancron 走的是**官方同一条路**，不需要任何登录态：

```
写 /usr/trim/etc/trim_sysinfo.json 的 fan_gear
   → 重启 fnOS 的 sysinfo_service（它启动时会重读这个文件并把档位应用到硬件）
   → 硬件档位、持久化文件、服务内存缓存三者一致
```

重启服务这一步是必须的：`sysinfo_service` **只在启动时**重读配置文件（实测发 SIGHUP
不会触发重读），而 fnOS 界面显示的是它内存里的缓存。只改文件的话，硬件变了但界面
还是旧值 —— 这正是「设置看起来没生效」最常见的原因。重启期间（1-2 秒）系统信息类
接口不可用。

读档位不需要特权：直接读那个 json 就行。只有写档位需要。

## 权限模型

按 fnOS《应用权限》的 Root 模式：**root 只存在于安装准备和切档那一瞬间**，长期运行
的守护进程与 Web 服务全程以专用包用户 `fancron` 运行（`cmd/main` 用 `runuser` 降权）。

| 谁 | 身份 | 做什么 |
|---|---|---|
| `cmd/install_callback`、`cmd/upgrade_callback`、`cmd/uninstall_callback` | root（生命周期脚本） | 装 / 刷新 / 清理特权助手与 sudoers 白名单、修目录归属，执行完即退出 |
| `cmd/main` 起的守护进程 | 包用户 `fancron` | 算时间表、跑 Web 服务、读温度、读档位。**全程不碰 root** |
| `/usr/local/lib/fancron/fanctl` | root | 写 `trim_sysinfo.json` + 重启 `sysinfo_service`。执行完立刻退出 |

特权只存在于切档那一瞬间：包用户通过 sudoers 白名单调用一次性助手，助手以 root
身份写配置、重启服务，然后立刻退出。白名单只放行这一个助手的固定命令：

```
fancron ALL=(root) NOPASSWD: /usr/local/lib/fancron/fanctl get, \
  /usr/local/lib/fancron/fanctl set 1, /usr/local/lib/fancron/fanctl set 2, \
  /usr/local/lib/fancron/fanctl ping
```

助手是 root 拥有、0755、放在 `/usr/local/lib`，包用户改不了 —— 所以放行它不构成提权。
白名单没有通配符，包用户能做的事就这四件。

### 安装时自动完成，无需手动命令

`config/privilege` 用 `run-as: root`，`install_callback` / `upgrade_callback` /
`uninstall_callback` 由应用中心以 root 执行，自动完成特权助手的安装、刷新和清理。
装完的日志在 `/var/log/fancron-install.log`。

如果自动准备失败（例如源码属主不是 root），仍可由管理员手动执行一次兜底：

```bash
sudo python3 /var/apps/com.silasspace.fancron/cmd/fanprep --allow-user-owned-source
```

`--allow-user-owned-source` 只在管理员手动执行时才有意义 —— 自动安装（install_callback）
永远不允许安装非 root 拥有的源码。

### 可信代码放在 `cmd/` 里

fnOS 解包应用时分成两棵树：

| 目录 | 来源 | 属主 |
|---|---|---|
| `cmd/`（生命周期脚本、助手源码） | 应用中心单独解 | 不属于 app.tgz |
| `app/`（app.tgz 解出来的） | app.tgz | **包用户** |

需要 root 信任的代码必须放在 `cmd/` 里：

- `cmd/fanctl` —— 特权助手的源码，装机时复制到 `/usr/local/lib/fancron/fanctl`；
- `cmd/fanprep` —— 特权准备脚本，装助手、写白名单、清旧服务、修目录归属。

放在 `app/` 里一定会栽在属主检查上：解出来的文件属主是包用户，root 执行的脚本会
拒绝「不是 root 拥有的源码」（1.0.5 在真机上就是这么装不上助手的）。管理员手动执行
时用 `--allow-user-owned-source` 放行这一次 —— 那本来就是管理员自己的决定。

`cmd/main` 启动时会自检一次：助手不在就当场补装（run-as=root 时能补），
补不上就在日志里写清楚要管理员执行什么。

### 手动装特权通道（不想用准备脚本时）

```bash
sudo install -d -m 0755 -o root -g root /usr/local/lib/fancron
sudo install -m 0755 -o root -g root /var/apps/com.silasspace.fancron/cmd/fanctl /usr/local/lib/fancron/fanctl
sudo sh -c 'cat > /etc/sudoers.d/fancron' <<'EOF'
fancron ALL=(root) NOPASSWD: /usr/local/lib/fancron/fanctl get, /usr/local/lib/fancron/fanctl set 1, /usr/local/lib/fancron/fanctl set 2, /usr/local/lib/fancron/fanctl ping
EOF
sudo chmod 0440 /etc/sudoers.d/fancron
```

> 应用包里**不含**任何直连 `/usr/trim/lib/libtrim_machine.so` 的代码 —— 那是未公开
> 接口，协议明令禁止。需要时可用仓库里的 `extra/fangear.py` 手动处理（不进包）。

## 健壮性与安全设计

- **鉴权 fail-closed**：三个 `X-Trim-*` 身份头全缺时视为本机直连（socket 是 0600，
  只有包用户和 root 连得上）；只要出现了其中任何一个头，就必须完整通过网关身份
  校验（userid、username 齐全且 isadmin 为真），缺一项就拒绝。
- **请求体处理**：chunked 或超过上限的请求体会先读干净再断开连接，不让残留字节
  变成下一个请求的起始行；非法 JSON 不会当成空对象处理。
- **信号安全**：信号处理器只置停止标志、不做 IO；日志锁用可重入的 `RLock`。
- **配置损坏不静默覆盖**：区分「不存在」和「损坏」；损坏时先把原文件改名备份成
  `config.json.corrupt-<时间>` 再写默认配置；配置读写一律显式 UTF-8。
- **一致性检查写进构建**：manifest、`app/ui/config` 的 gatewayPrefix、守护进程的
  `APP_NAME`、`cmd/main` 的公开路径与版本号必须一致，`build.py --check` 会拦下任何
  一处漏改；`package/` 里出现未公开的 `libtrim_machine.so` 引用也会直接报错。

## 项目结构

```
fancron/
├── package/                  fnOS 应用源码
│   ├── manifest              应用元数据（包名、版本、显示名……）
│   ├── ICON.PNG              64×64 包图标
│   ├── ICON_256.PNG          256×256 应用中心图标
│   ├── config/
│   │   ├── privilege         运行身份与权限声明
│   │   └── resource          资源声明
│   ├── cmd/                  生命周期脚本（由应用中心以 root 持有并执行）
│   │   ├── main              start / stop / status；降权启动守护进程
│   │   ├── install_* / upgrade_* / uninstall_* / config_*
│   │   ├── fanprep           特权准备脚本（装助手、写白名单、修目录归属）
│   │   └── fanctl            一次性特权助手（写档位 + 重启 sysinfo_service）
│   └── app/
│       ├── server/           守护进程：fancron.py / fancfg.py / fansens.py
│       └── ui/               Web 管理页：index.html / app.js / dial.js / style.css / images/
├── tools/
│   ├── selftest.py           逻辑自测（含前端温度逻辑，需要 node）
│   ├── selftest_temp.js
│   ├── make_icons.py         图标生成（需要 Pillow）
│   └── preview.py            本地预览（假后端，只看渲染效果）
├── extra/
│   └── fangear.py            应急手动工具（不进应用包）
├── docs/screenshots/         README 截图（main / schedule-editor / manual-mode）
├── build.py                  FPK 打包器 + 源码 / 产物自检
├── .gitattributes            换行与二进制文件标记
├── AGENTS.md                 AI 编码代理的操作与发布规范
├── CHANGELOG.md              完整版本变更记录（唯一真源）
├── LICENSE
├── README.md                 英文 README（默认）
└── README.zh-CN.md           简体中文 README
```

## 开发

需要 Python 3；前端自测需要 Node.js；生成图标另需 Pillow。

```bash
python3 tools/selftest.py     # 逻辑自测：时段匹配、冲突检测、配置清洗、损坏恢复、版本迁移、前端温度逻辑
python3 build.py --check      # 只做源码自检
python3 build.py              # 打包到 dist/，自带源码与产物自检
python3 build.py --bump       # 版本号 +1 并打包到 dist/
python3 tools/make_icons.py   # 重新生成图标
python3 tools/preview.py      # 本地预览界面（假后端，只看渲染效果）
python3 tools/preview.py /app/com-silasspace-fancron   # 带网关前缀预览
```

**每次打包都要换版本号** —— fnOS 拒绝同版本覆盖安装，所以打包一律用
`python3 build.py --bump`：它把 `package/manifest` 的 `version` 和
`package/app/server/fancron.py` 的 `VERSION` 一起 +1（这两处是同一个版本的两份
副本，对不上就自相矛盾，`build.py --check` 会拦下来）。

`build.py` 按 fnOS 的 `.fpk` 容器格式复刻打包（tar.gz 内含 `manifest` / `app.tgz` /
`config/` / `cmd/` / 图标，`manifest` 里 `checksum = md5(app.tgz)`），自带源码与产物自检。
它产出的包不带签名，等价 `fnpack build --nosign`，只用于本地调试与自检。

正式发布包用 fnOS 官方 `fnpack` 生成，需要已导入开发者证书：

```bash
fnpack cert status                 # 确认证书有效
fnpack build -d package            # 生成签名包 <appname>.fpk 到当前目录
fnpack build -d package --nosign   # 本地调试包
```

`fnpack build` 会自动写入 `META-INF/signature.json`、`META-INF/checksums.json` 和
`META-INF/developer.crt`。改过应用内容就要重新签名打包，开发者中心不接受无签名包。

每次版本迭代都按 [语义化版本 2.0.0](https://semver.org/lang/zh-CN/) 更新版本号。
流程固定为：**在独立分支上开发并本地验证 → 分支上打签名测试包交给维护者实测 →
实测通过后再合并回 `main`、推送 GitHub 并发布对应版本的 Release 与签名包 / 源码包**；
实测发现问题则回到分支继续改，并升一个新版本号重新打包。完整规则见 [AGENTS.md](AGENTS.md)。

## 常见问题

**手动安装提示「未经验证应用」或没有签名？** 说明装的是 `build.py` 或
`fnpack build --nosign` 产出的调试包。从 Releases 下载签名包，或按「[开发](#开发)」用
`fnpack build` 重新签名打包。

**页面显示 Not Found？** 第三方应用的统一网关公开路径必须是 `/app/{appname}` 且不能带点。
包名 `com.silasspace.fancron` 里的点换成短横，公开路径定为 `/app/com-silasspace-fancron`。
当前版本已包含这项修复。

**点「静音 / 均衡」提示权限不足？** 说明特权通道没有准备好。先看安装日志
`/var/log/fancron-install.log`；仍失败可手动执行一次兜底：

```bash
sudo python3 /var/apps/com.silasspace.fancron/cmd/fanprep --allow-user-owned-source
```

**日志在哪？** 安装 `/var/log/fancron-install.log`，升级 `/var/log/fancron-upgrade.log`，
卸载 `/var/log/fancron-uninstall.log`。

## 更新日志

完整版本记录见 [CHANGELOG.md](CHANGELOG.md)，最新发布见
[GitHub Releases](https://github.com/Silas0x00/fancron/releases)。

问题与建议提到 [GitHub Issues](https://github.com/Silas0x00/fancron/issues)。

## 许可

本项目以 **MIT** 许可发布，全文见 [LICENSE](LICENSE)。源文件与脚本头部带
`SPDX-License-Identifier: MIT` 标识。

## 声明

本项目为第三方独立应用，与飞牛 NAS / fnOS 官方无隶属关系。应用包只调用 fnOS 公开的
文件与服务接口，不含任何第三方代码，也不上传任何数据。
