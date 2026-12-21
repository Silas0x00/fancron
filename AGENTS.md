# AGENTS.md

给 AI 编码代理的项目操作手册。README 面向使用者，本文件面向 agent，内容不重复。
改构建流程、签名流程、版本规则或发布流程时，同步更新本文件。

## 项目概览

- fnOS（飞牛 NAS）第三方应用，按时间表自动切换风扇档位（静音 / 均衡）
- 包名 `com.silasspace.fancron`，网关公开路径 `/app/com-silasspace-fancron`
- 许可 MIT，全部源文件带 `SPDX-License-Identifier: MIT`
- 仓库 `https://github.com/Silas0x00/fancron`，默认分支 `main`
- 该仓库是 GitHub 的 **SHA-256 object format**（64 位 commit hash）。本地仓库必须同为 sha256，
  否则 fetch / push 报 `mismatched algorithms: client sha1; server sha256`

## 环境与凭据

- 本仓库已配置仓库级提交身份（`git config --local --list` 可查看），不需要修改
- `gh` 已登录并有推送权限，用 `gh auth status` 查看；需要重新授权时用设备流
  `gh auth login -h github.com -p https -w`，打开 `https://github.com/login/device` 输入一次性码
- 开发者证书已导入 fnpack，用 `fnpack cert status` 核验；私钥与证书在
  `~/Library/Application Support/fnpack/certificates/`
- `developer.crt` / `developer.csr` / `developer.key` 只在项目根之外或受保护目录，
  `.gitignore` 已排除 `*.key` `*.crt` `*.csr`，绝不提交进仓库或打进 `.fpk`
- 不要把 token、私钥、账号 ID、邮箱写进文档、命令输出或提交信息

## 构建与自检

```bash
python3 tools/selftest.py     # 逻辑自测：时段匹配、配置清洗、损坏恢复、迁移、前端温度逻辑
python3 build.py --check      # 只做源码自检
python3 build.py              # 打包到 dist/，自带源码与产物自检
python3 build.py --bump       # 版本号 +1 并打包
python3 tools/make_icons.py   # 重新生成图标（需要 Pillow）
python3 tools/preview.py      # 本地预览界面（假后端）
```

`build.py` 复刻 fnOS `.fpk` 容器格式，产出等价 `fnpack build --nosign` 的**无签名调试包**，
只用于本地调试与自检。提交任何改动前至少跑 `--check` 与 `selftest.py`。

`build.py --check` 会拦下：manifest 与 `app/ui/config` 的 gatewayPrefix、`fancron.py` 的
`APP_NAME` / `VERSION`、`cmd/main` 的公开路径不一致；图标尺寸不对；包内出现
`libtrim_machine.so` 引用。

## 签名与安装包

正式发布包用 fnOS 官方 `fnpack` 生成（需要已导入开发者证书）：

```bash
fnpack cert status
REPO="$(pwd)"   # 在 fancron 仓库根目录执行
cd /tmp/fancron-fnpack && fnpack build -d "$REPO/package"
```

产物是工作目录下的 `com.silasspace.fancron.fpk`，按规范命名复制到
`dist/com.silasspace.fancron-<版本>-all-fn.fpk`。包内由 fnpack 自动写入
`META-INF/signature.json`、`META-INF/checksums.json`、`META-INF/developer.crt`，
不要手工创建或修改。改过应用内容必须重新签名打包，开发者中心不接受无签名包。

本地调试包用 `fnpack build -d package --nosign`，或 `dist/` 里 `-nosign.fpk` 后缀的文件。
手动安装提示「未经验证应用」就是装到了这类包。

## 分支与迭代规范

- **每次都新建分支再改，绝不在 `main` 上直接修改代码或文档**。分支名用
  `feat/<主题>` / `fix/<主题>` / `docs/<主题>`（如 `feat/schedule-ux`），从当前 `main` 切出
- **每一次修改都要迭代对应版本号**（按下方「版本规则」：修复升 PATCH，向下兼容的新增/交互变更升 MINOR）
- **固定流程：先打包实测，通过后再合并发布**
  1. 在分支上改完，跑 `selftest.py`、`build.py --check` 与本地预览验证
  2. **不先合并**：直接在当前分支的工作区用 `fnpack build` 打签名测试包，按规范命名放到
     `dist/com.silasspace.fancron-<版本>-all-fn.fpk`，交给用户在 NAS 上实测
  3. 用户实测通过并明确说「合并 / 发布」后，才：合并回 `main` → `git push origin main`
     → 打 tag `vX.Y.Z` → 创建 GitHub Release（正文取自 CHANGELOG.md 对应版本章节）
     → 上传对应版本的签名包与源码包
  4. 用户实测发现问题的，回到同一分支继续改：**必须再迭代版本号并重新打签名包**交测
     （fnOS 拒绝同版本覆盖安装，不能悄悄改完复用旧版本号）
  5. 实测通过的包如果之后没有再改过任何应用文件，合并后可直接作为 Release 资产上传；
     只要动过 `package/` 或构建相关文件，就必须升版本号重打
- **用户实测确认前，不要自行合并、推送、打 tag 或创建 Release**

## 版本规则

- **每次版本迭代必须更新版本号**。一个版本号对应一份已发布的包，发布后内容不得修改，
  任何改动都要以新版本发行。这既是 SemVer 2.0.0 的硬性要求，也和 fnOS 拒绝同版本覆盖安装一致
- 版本号按 [语义化版本 2.0.0](https://semver.org/lang/zh-CN/) 设定，格式 `MAJOR.MINOR.PATCH`，
  三位非负整数，不带前导零
  - `MAJOR`：不兼容变更。配置格式 `CONFIG_VERSION` 升位、规则结构不兼容、公开路径或包名变化
  - `MINOR`：向下兼容的功能新增，递增时 `PATCH` 归零
  - `PATCH`：向下兼容的问题修复
  - `MAJOR` 递增时 `MINOR` 与 `PATCH` 归零
  - 当前处于 0.y.z 初始开发阶段，公共 API 未定型；对外宣布稳定时升到 `1.0.0`
  - 预发布可加 `-alpha.1` / `-beta.1` 后缀。fnOS manifest 与 fnpack 是否接受这类后缀
    尚未验证，使用前先确认
- 版本号两处同步：`package/manifest` 的 `version` 与 `package/app/server/fancron.py` 的 `VERSION`
- `python3 build.py --bump` 只会把 `PATCH` +1，适合修复类迭代。`MINOR` / `MAJOR` 升位要手工
  同步改两处，改完跑 `python3 build.py --check`
- 一次迭代同时更新：两处版本号 → `CHANGELOG.md` 顶部新增一节 → 分支上 `fnpack build` 签名打包交用户实测
  → 实测通过并合并推送后：tag `vX.Y.Z` → Release 标题与正文 → 上传签名包与源码包
- 当前版本以 `package/manifest` 的 version 为准。此前 1.0.x 系列为内部迭代与送审版本，已整体作废
- 测试机若装着旧版本，先卸载再装当前版本，跨系列或降级安装可能被拒
- tag 与 Release 标题统一用 `v` + semver，例如 `v0.2.0`

## 更新日志

- 唯一来源是仓库根目录的 `CHANGELOG.md`（2026-12-20 从 README 的「更新日志」章节迁出）
- 按版本倒序，新条目加在顶部；分类只用 新增 / 变更 / 修复，每条一句话，随改动在同一个提交里更新
- 已发布版本的条目不回溯改写
- README 的「更新日志」章节只保留指向 `CHANGELOG.md` 与 GitHub Releases 的说明，不复制版本条目
- GitHub Release 正文从 `CHANGELOG.md` 该版本章节摘取，标题用纯版本号

## 推送与 Release

```bash
git push origin main
gh release create v0.1.0 --title "v0.1.0" --notes-file .temp/release-notes-0.1.0.md <签名包> <源码包...>
gh release edit v0.1.0 --title "v0.1.0" --notes-file .temp/release-notes-0.1.0.md
gh release upload v0.1.0 <签名包> --clobber
```

- 该 gh 版本的 `release edit` 用 `--title`，没有 `--name`
- Release 只挂签名包与源码包，不挂 `-nosign` 调试包
- 仓库 topics：`fnos` / `nas` / `fan-control` / `python` / `fnos-app` / `home-lab`
- WorkBuddy 的 GitHub connector（集成 token）对该 SHA-256 仓库写文件、建树、读协作者列表
  都会返回 403 `Resource not accessible by integration`，重授权无效，用普通 git 凭据推

## 代码与注释约定

- **中文注释**，包注释讲解决什么问题，导出符号讲职责与调用前提，结构体逐字段说明，
  关键分支写清为什么这样判断
- 后端纯 Python 标准库，前端纯静态 HTML / CSS / JS，不引入第三方依赖
- 不调用未公开的 `libtrim_machine.so`，不写 `/sys/class/hwmon/*/pwm*`（开发者协议禁止）
- 需要 root 信任的代码放 `package/cmd/`。`app.tgz` 解出的 `app/` 属主是包用户，
  root 执行的脚本会拒绝非 root 拥有的源码
- 权限模型为 Root 模式：`config/privilege` 的 `run-as: root` 只作用于安装 / 升级 / 卸载
  回调，守护进程由 `cmd/main` 用 `runuser` 降为包用户 `fancron`
- 配置格式 `CONFIG_VERSION = 3`，切换记录磁盘 `LOG_KEEP = 200`，
  `/api/log` 返回最近 200 条，UI 标签写「最近 200 条」
- 规则时间区间算法在 `fancfg.py` 与 `app/ui/app.js` 各有一份等价实现，改一边要同步改另一边，
  `selftest.py` 与 `selftest_temp.js` 会分别覆盖
- 截图固定三张放 `docs/screenshots/`，README 用相对路径引用
- `README.md` 是英文默认版，`README.zh-CN.md` 是简体中文版，两份内容同步更新

## 禁止事项

- 不提交 `dist/`、`.temp/`、`.fnos-home/`、密钥、证书、签名材料
- 不手工修改签名包内 `META-INF` 三件套
- 不在远端 `main` 已有真实历史时 force push
- 不回溯改写已发布版本的更新日志条目
- 不把会话记忆当规范，接手发版先读本文件、README 与 `build.py --check`

## 故障速查

| 现象 | 原因 | 处理 |
|---|---|---|
| `mismatched algorithms: client sha1; server sha256` | 本地仓库是 SHA-1 | 用 `git init --object-format=sha256` 重建，再 `git fast-export \| git fast-import` 导历史 |
| `403 Resource not accessible by integration` | 集成 token 写不了这个 SHA-256 仓库 | 用 `gh` 普通用户凭据走 git |
| `Permission to ... denied` | 当前 `gh` 凭据无权限或已过期 | `gh auth login -h github.com -p https -w` 重新授权 |
| 安装提示「未经验证应用」 | 装了无签名调试包 | 换成 `fnpack build` 产出的签名包 |
| 页面 `Not Found` | 公开路径带点号或不匹配 | 固定 `/app/com-silasspace-fancron`，`build.py --check` 会拦 |
