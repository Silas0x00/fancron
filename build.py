#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""fancron 的 FPK 打包器。

fnOS 官方打包器 fnpack 只存在于 fnOS 本机（/usr/local/bin/fnpack），开发机上
没有。本脚本按 fnOS 的 .fpk 容器格式复刻打包，产出与 fnpack 等价的安装包：

    <appname>.fpk  =  tar.gz
      manifest          键值对文本，含 checksum = md5(app.tgz)
      app.tgz          tar.gz，内容是 package/app/ 下的文件（路径去掉 app/ 前缀）
      ICON.PNG         64x64 包图标
      ICON_256.PNG     256x256 应用中心用图标
      config/privilege 运行身份与权限声明
      config/resource  资源声明
      cmd/*            生命周期脚本（install/uninstall/upgrade/config）

用法：
    python3 build.py              # 打包到 dist/
    python3 build.py --check      # 只做源码自检，不产出安装包
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import os
import re
import shutil
import struct
import sys
import tarfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGE = os.path.join(HERE, "package")
DIST = os.path.join(HERE, "dist")

# 打包时保持可执行位的路径前缀；其余文件一律 0644。
EXECUTABLE_PREFIXES = ("cmd/", "wizard/")

# fnpack 用 configparser 解析 manifest，值里的 ';' 会被当成行内注释截断。
FORBIDDEN_IN_VALUE = ";"

# 源码树里必须存在的文件（缺一个 build --check 就报错）。
MANDATORY_FILES = (
    "manifest", "ICON.PNG", "ICON_256.PNG",
    # 生命周期脚本与特权通道
    "cmd/main",
    "cmd/install_init", "cmd/install_callback",
    "cmd/upgrade_init", "cmd/upgrade_callback",
    "cmd/uninstall_init", "cmd/uninstall_callback",
    "cmd/fanctl", "cmd/fanprep",
    # 权限与资源声明
    "config/privilege", "config/resource",
    # Web 管理页
    "app/ui/config", "app/ui/index.html", "app/ui/app.js",
    "app/ui/dial.js", "app/ui/style.css",
    # 守护进程
    "app/server/fancron.py", "app/server/fansens.py", "app/server/fancfg.py",
)

# 打包时跳过的目录 / 后缀 / 文件名。
SKIP_DIRS = {"__pycache__", "node_modules", ".git", "dist", "build"}
SKIP_SUFFIXES = (".pyc", ".pyo", ".swp", ".tmp", ".fpk", ".orig", ".rej")
SKIP_NAMES = {".DS_Store", "Thumbs.db"}


class BuildError(Exception):
    pass


def read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def read_manifest_lines(path: str):
    """把 manifest 拆成 (键, 值) 列表，保留原顺序；空行和注释记为 (None, 原文)。"""
    rows = []
    for raw in read_text(path).splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or "=" not in raw:
            rows.append((None, raw))
            continue
        name, body = raw.split("=", 1)
        rows.append((name.strip(), body.strip()))
    return rows


def manifest_mapping(entries):
    return {key: value for key, value in entries if key}


def mode_for_entry(name: str, is_dir: bool) -> int:
    """目录与可执行路径 0755，其余 0644。"""
    if is_dir:
        return 0o755
    for prefix in EXECUTABLE_PREFIXES:
        if name.startswith(prefix):
            return 0o755
    return 0o644


def iter_package_files():
    """产出 (绝对路径, 包内相对路径) 列表，跳过垃圾文件。"""
    found = []
    for base, dirs, files in os.walk(PACKAGE):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            if name in SKIP_NAMES or name.endswith(SKIP_SUFFIXES):
                continue
            full = os.path.join(base, name)
            if os.path.islink(full):
                raise BuildError("包内不允许软链接：%s" % full)
            rel = os.path.relpath(full, PACKAGE).replace(os.sep, "/")
            found.append((full, rel))
    return found


def build_app_tgz() -> bytes:
    """把 package/app/ 打成 app.tgz，路径去掉 app/ 前缀。"""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz", format=tarfile.GNU_FORMAT) as out:
        base = os.path.join(PACKAGE, "app")
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            rel_dir = os.path.relpath(dirpath, base)
            rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
            if rel_dir:
                info = tarfile.TarInfo(rel_dir)
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                out.addfile(info)
            for name in sorted(filenames):
                if name in SKIP_NAMES or name.endswith(SKIP_SUFFIXES):
                    continue
                full = os.path.join(dirpath, name)
                if os.path.islink(full):
                    raise BuildError("app.tgz 内不允许软链接：%s" % full)
                rel = os.path.relpath(full, base).replace(os.sep, "/")
                with open(full, "rb") as handle:
                    payload = handle.read()
                info = tarfile.TarInfo(rel)
                info.size = len(payload)
                info.mode = 0o644
                out.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


def render_manifest(entries, checksum: str) -> bytes:
    lines = []
    for key, value in entries:
        if key is None:
            lines.append(value)
        elif key == "checksum":
            lines.append("checksum        = %s" % checksum)
        else:
            lines.append("%-15s = %s" % (key, value))
    return ("\n".join(lines) + "\n").encode("utf-8")


def build_fpk(entries, app_tgz: bytes) -> bytes:
    checksum = hashlib.md5(app_tgz).hexdigest()
    manifest = render_manifest(entries, checksum)
    members = {
        "manifest": manifest,
        "app.tgz": app_tgz,
    }
    for full, rel in iter_package_files():
        if rel.startswith("app/"):
            continue
        if rel == "manifest":
            continue
        with open(full, "rb") as handle:
            members[rel] = handle.read()

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz", format=tarfile.GNU_FORMAT) as out:
        for name in sorted(members):
            payload = members[name]
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            info.mode = mode_for_entry(name, False)
            out.addfile(info, io.BytesIO(payload))
        for name in sorted({n.rsplit("/", 1)[0] for n in members if "/" in n}):
            info = tarfile.TarInfo(name)
            info.type = tarfile.DIRTYPE
            info.mode = 0o755
            out.addfile(info)
    return buffer.getvalue()


def export_source_archives(appname: str, version: str) -> None:
    """源码包：同一棵树的 tar.gz 与 zip，便于审计。"""
    base = appname + "-" + version
    tar_path = os.path.join(DIST, base + "-source.tar.gz")
    zip_path = os.path.join(DIST, base + "-source.zip")
    entries = sorted(
        (full, rel)
        for full, rel in iter_package_files()
        if not rel.startswith("app/")
        or rel in ("app/ui/config", "app/ui/index.html", "app/ui/app.js",
                   "app/ui/dial.js", "app/ui/style.css", "app/server/fancron.py",
                   "app/server/fanctl.py", "app/server/fanprep.py")
    )
    with tarfile.open(tar_path, "w:gz", format=tarfile.GNU_FORMAT) as out:
        for full, rel in entries:
            out.add(full, arcname=os.path.join(base, rel))
        for extra in ("build.py", "README.md"):
            path = os.path.join(HERE, extra)
            if os.path.isfile(path):
                out.add(path, arcname=os.path.join(base, extra))
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for full, rel in entries:
            zf.write(full, arcname=os.path.join(base, rel))
        for extra in ("build.py", "README.md"):
            path = os.path.join(HERE, extra)
            if os.path.isfile(path):
                zf.write(path, arcname=os.path.join(base, extra))


def shell_var(text: str, name: str) -> str:
    """取 shell 脚本里某个变量的字面量赋值。"""
    match = re.search(r'^\s*%s\s*=\s*"([^"]*)"' % re.escape(name), text, re.M)
    return match.group(1) if match else ""


def public_prefix() -> str:
    """从 cmd/main 里解析出实际生效的公开路径。

    cmd/main 用 shell 变量拼这个前缀（PUBLIC_PATH="/app/com-silasspace-fancron"），
    所以不能直接取引号里的字面量 —— 得把变量替换成它自己的赋值。
    """
    try:
        text = read_text(os.path.join(PACKAGE, "cmd", "main"))
    except OSError:
        return ""
    match = re.search(r'--gateway-prefix\s+"([^"]+)"', text)
    if not match:
        return ""
    value = match.group(1)
    for _ in range(4):
        replaced = re.sub(r'\$([A-Z_][A-Z0-9_]*)',
                          lambda m: shell_var(text, m.group(1)), value)
        if replaced == value:
            break
        value = replaced
    return value


def extract_blade():
    """从 tools/make_icons.py 里取出叶片路径（纯 AST，不引入 PIL 依赖）。"""
    path = os.path.join(HERE, "tools", "make_icons.py")
    try:
        tree = ast.parse(read_text(path))
    except (OSError, SyntaxError):
        return None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if getattr(target, "id", "") == "BLADE":
                    try:
                        return ast.literal_eval(node.value)
                    except ValueError:
                        return None
    return None


def blade_numbers(blade):
    """叶片路径摊平成一串坐标数字（去掉段与段之间重复的接点）。"""
    if not blade:
        return []
    points = list(blade[0])
    for segment in blade[1:]:
        points.extend(segment[1:])
    numbers = []
    for point in points:
        numbers.extend([float(point[0]), float(point[1])])
    return numbers


def svg_path_numbers(markup, marker):
    """取 index.html 里某个 svg 路径的坐标数字。"""
    index = markup.find(marker)
    if index < 0:
        return None
    # 注意别用 find('d="')：那会先撞上 id="mark-blade" 里的 d="
    match = re.search(r'<path[^>]*\sd="([^"]+)"', markup[index:])
    if not match:
        return None
    path = match.group(1)
    # SVG 里数字可以紧贴命令字母（"12C12.2"），先把字母清掉再取数字
    cleaned = re.sub(r"[A-Za-z]", " ", path).replace(",", " ")
    numbers = []
    for chunk in cleaned.split():
        try:
            numbers.append(float(chunk))
        except ValueError:
            return None
    return numbers


def check_source(entries) -> list:
    problems = []
    for rel in MANDATORY_FILES:
        if not os.path.isfile(os.path.join(PACKAGE, rel)):
            problems.append("缺少 %s" % rel)

    # 上架文档要求：ICON.PNG 64x64，ICON_256.PNG 256x256。
    for rel, expected in (("ICON.PNG", 64), ("ICON_256.PNG", 256)):
        path = os.path.join(PACKAGE, rel)
        if os.path.isfile(path):
            with open(path, "rb") as handle:
                head = handle.read(24)
            if head[:8] != b"\x89PNG\r\n\x1a\n" or len(head) < 24:
                problems.append("%s 不是有效的 PNG" % rel)
            else:
                width, height = struct.unpack(">II", head[16:24])
                if (width, height) != (expected, expected):
                    problems.append("%s 必须为 %dx%d，当前 %dx%d"
                                    % (rel, expected, expected, width, height))

    fields = manifest_mapping(entries)
    for key in ("appname", "version", "display_name", "platform",
                "desktop_uidir", "desktop_applaunchname"):
        if not fields.get(key):
            problems.append("manifest 缺少 %s" % key)

    for key, value in fields.items():
        if FORBIDDEN_IN_VALUE in value:
            problems.append("manifest.%s 的值里有 ';'（fnpack 会当行内注释截断）" % key)

    # app/ui/config 的入口键必须与 desktop_applaunchname 一致，否则桌面图标 404。
    ui_config_path = os.path.join(PACKAGE, "app", "ui", "config")
    try:
        ui = json.loads(read_text(ui_config_path))
        entries_map = ui.get(".url", {})
        if len(entries_map) != 1:
            problems.append("app/ui/config 必须只有一个入口")
        name = next(iter(entries_map), "")
        entry = entries_map.get(name, {})
        if name != fields.get("desktop_applaunchname"):
            problems.append("入口键名与 desktop_applaunchname 不一致：%s" % name)
        if not name.startswith(fields.get("appname") or ""):
            problems.append("入口键名必须以 appname 开头")
        if entry.get("title") != fields.get("display_name"):
            problems.append("入口 title 与 display_name 不一致")
        if entry.get("type") != "iframe":
            problems.append("入口 type 必须是 iframe")
        # 网关路径必须与 cmd/main 传给守护进程的公开路径一致，
        # 否则网关不会把请求转给本应用。
        # 注意它不必等于 /app/{appname}：公开路径不能含点号（见后面的检查）。
        expected_prefix = public_prefix()
        if expected_prefix and entry.get("gatewayPrefix") != expected_prefix:
            problems.append("gatewayPrefix 必须是 %s（当前 %r）"
                            % (expected_prefix, entry.get("gatewayPrefix")))
        if not entry.get("gatewaySocket"):
            problems.append("入口缺少 gatewaySocket")
        icon = entry.get("icon", "")
        if "{0}" not in icon:
            problems.append("图标模板缺少 {0} 占位")
        for size in ("64", "256"):
            icon_file = icon.replace("{0}", size)
            if not os.path.isfile(os.path.join(PACKAGE, "app", "ui", icon_file)):
                problems.append("缺少图标文件 app/ui/%s" % icon_file)
    except (OSError, ValueError) as exc:
        problems.append("app/ui/config 无法解析：%s" % exc)

    # 守护进程里的 APP_NAME 必须和 manifest 对齐：改包名时漏改这一处，
    # 网关只代理新名字的路径，页面里所有资源请求都会 404。
    daemon_path = os.path.join(PACKAGE, "app", "server", "fancron.py")
    try:
        daemon_text = read_text(daemon_path)
        match = re.search(r'^APP_NAME\s*=\s*"([^"]+)"', daemon_text, re.M)
        if not match:
            problems.append("fancron.py 里找不到 APP_NAME 常量")
        elif match.group(1) != fields.get("appname"):
            problems.append("fancron.py 的 APP_NAME（%s）与 manifest.appname（%s）不一致"
                            % (match.group(1), fields.get("appname")))
    except OSError as exc:
        problems.append("读不到 fancron.py：%s" % exc)

    # manifest.version 与守护进程的 VERSION 常量必须一致，
    # 否则应用中心显示的版本和实际跑的不是一回事。
    try:
        daemon_text = read_text(daemon_path)
        match = re.search(r'^VERSION\s*=\s*"([^"]+)"', daemon_text, re.M)
        if not match:
            problems.append("fancron.py 里找不到 VERSION 常量")
        elif match.group(1) != fields.get("version"):
            problems.append("fancron.py 的 VERSION（%s）与 manifest.version（%s）不一致"
                            % (match.group(1), fields.get("version")))
    except OSError:
        pass

    # cmd/main 里的 APPNAME 也要一致（只影响日志名，但别留隐患）。
    cmd_main_path = os.path.join(PACKAGE, "cmd", "main")
    try:
        cmd_text = read_text(cmd_main_path)
        match = re.search(r'^APPNAME\s*=\s*"([^"]+)"', cmd_text, re.M)
        if not match:
            problems.append("cmd/main 里找不到 APPNAME 常量")
        elif match.group(1) != fields.get("appname"):
            problems.append("cmd/main 的 APPNAME（%s）与 manifest.appname（%s）不一致"
                            % (match.group(1), fields.get("appname")))
    except OSError as exc:
        problems.append("读不到 cmd/main：%s" % exc)

    try:
        privilege = json.loads(read_text(os.path.join(PACKAGE, "config", "privilege")))
        run_as = privilege.get("defaults", {}).get("run-as")
        if run_as not in ("root", "package"):
            problems.append("config/privilege 的 run-as 必须是 root 或 package")
    except (OSError, ValueError) as exc:
        problems.append("config/privilege 无法解析：%s" % exc)

    # --- 权限模型回归 -------------------------------------------------------
    # fnOS 上架规范：长期对外提供 Web 服务的进程不能长期是 root，
    # 特权只允许出现在安装期的一次性准备动作里。
    # 下面这几项一旦破了，机械审核就会拒收，所以写进构建自检。
    for rel in ("cmd/main", "cmd/install_callback", "cmd/upgrade_callback",
                "cmd/uninstall_callback"):
        path = os.path.join(PACKAGE, rel)
        try:
            text = read_text(path)
        except OSError:
            continue
        if re.search(r"systemctl\s+(?:enable|start)\b", text):
            problems.append("%s：注册或启动常驻 systemd 服务" % rel)

    # 旧版常驻特权 helper 的 socket 只允许出现在卸载清理里。
    for rel in ("cmd/main", "cmd/install_callback", "cmd/upgrade_callback"):
        path = os.path.join(PACKAGE, rel)
        try:
            text = read_text(path)
        except OSError:
            continue
        if "/tmp/fancron-helper.sock" in text:
            problems.append("%s：常驻特权 helper 的 socket" % rel)

    try:
        cmd_text = read_text(os.path.join(PACKAGE, "cmd", "main"))
        if "runuser" not in cmd_text:
            problems.append("cmd/main 必须用 runuser 把守护进程降权成包用户")
    except OSError:
        pass

    # etc/var 是应用根目录下的兄弟符号链接，不在 target 里。
    # 回退路径写成 ${APPDEST}/etc 的话，守护进程会往 @appcenter 里写配置，
    # 应用重启后配置就「丢了」—— 而且只有在环境变量缺失时才暴露，极难查。
    for rel in ("cmd/main", "cmd/install_callback", "cmd/upgrade_callback",
                "cmd/upgrade_init", "cmd/uninstall_callback"):
        path = os.path.join(PACKAGE, rel)
        try:
            text = read_text(path)
        except OSError:
            continue
        for bad in ("${APPDEST}/etc", "${APPDEST}/var"):
            if bad in text:
                problems.append("%s：etc/var 的回退路径不能挂在 target 下（%s）"
                                % (rel, bad))

    # 包内不许出现未公开的 C 库 —— 那是协议明令禁止的「未公开接口」。
    for full, rel in iter_package_files():
        try:
            text = read_text(full)
        except (UnicodeDecodeError, OSError):
            continue
        if "libtrim_machine" in text:
            problems.append("%s 引用了未公开的 libtrim_machine.so" % rel)

    # 特权助手与 sudoers 白名单必须配套，且白名单不能带通配符。
    try:
        prep_text = read_text(os.path.join(PACKAGE, "cmd", "fanprep"))
        if 'HELPER_DIR = "/usr/local/lib/fancron"' not in prep_text:
            problems.append("cmd/fanprep 的助手目录必须是 /usr/local/lib/fancron")
        if 'SUDOERS_PATH = os.path.join(SUDOERS_DIR, "fancron")' not in prep_text:
            problems.append("cmd/fanprep 必须写 /etc/sudoers.d/fancron 白名单")
        match = re.search(r"NOPASSWD:(.*)", prep_text)
        if not match:
            problems.append("cmd/fanprep 里找不到 sudoers 白名单")
        else:
            rule = match.group(1)
            if "*" in rule:
                problems.append("sudoers 白名单不能带通配符：%s" % rule.strip())
            for needed in ("get", "set 1", "set 2", "ping"):
                if needed not in rule:
                    problems.append("sudoers 白名单少了「%s」" % needed)
    except OSError as exc:
        problems.append("读不到 cmd/fanprep：%s" % exc)

    # 守护进程和安装脚本必须指向同一个助手；socket 必须留在 target 目录下；
    # pid 必须由守护进程自己写（cmd/main 外面包了一层 runuser，拿不到真 pid）。
    try:
        daemon_text = read_text(daemon_path)
        match = re.search(r'^HELPER_PATH\s*=\s*"([^"]+)"', daemon_text, re.M)
        helper_path = match.group(1) if match else ""
        if helper_path != "/usr/local/lib/fancron/fanctl":
            problems.append("fancron.py 的 HELPER_PATH 必须是 /usr/local/lib/fancron/fanctl"
                            "（当前 %r）" % helper_path)
        if '"socket": os.path.join(appdest, "app.sock")' not in daemon_text:
            problems.append("fancron.py 的 socket 必须留在 target 目录下（网关只认它）")
        if "fancron.pid" not in daemon_text:
            problems.append("fancron.py 必须自己写 pid 文件")
    except OSError:
        pass

    # 公开路径、网关前缀、桌面入口必须互相对齐。
    # fnOS 里公开路径就是网关前缀：cmd/main 把它传给守护进程 --gateway-prefix，
    # 守护进程再拿它注入前端的 __FC_BASE__；入口配置里的 gatewayPrefix 决定
    # 网关注册哪条路由，url 决定 iframe 打开哪里。三处只要有一处没跟着改，
    # 页面能打开但 CSS/JS 全 404 就是这么来的。
    appname = fields.get("appname")
    if appname:
        # cmd/main 的 APPNAME 一致性上面已经查过了，这里只管公开路径。
        rendered_prefix = ""
        try:
            rendered_prefix = public_prefix()
            if not rendered_prefix:
                problems.append("cmd/main 里找不到 --gateway-prefix")
            else:
                if not rendered_prefix.startswith("/app/"):
                    problems.append("cmd/main 的公开路径（%s）必须以 /app/ 开头"
                                    % rendered_prefix)
                # 官方文档明写「公开路径中避免使用点号」。
                # 带点的路径网关路由匹配不上：桌面窗口能开，iframe 里却是网关
                # 返回的纯文本 Not Found —— 1.0.11 就是这么白装了一回。
                if "." in rendered_prefix:
                    problems.append("公开路径（%s）不能含点号，网关路由匹配不上"
                                    % rendered_prefix)
        except OSError as exc:
            problems.append("读不到 cmd/main：%s" % exc)

        # 守护进程里的 PUBLIC_PATH 是前端 __FC_BASE__ 的来源，
        # 必须和 cmd/main 传过去的 --gateway-prefix 一模一样。
        try:
            daemon_text = read_text(daemon_path)
            match = re.search(r'^PUBLIC_PATH\s*=\s*"([^"]+)"', daemon_text, re.M)
            daemon_prefix = match.group(1) if match else ""
            if not daemon_prefix:
                problems.append("fancron.py 里找不到 PUBLIC_PATH 常量")
            elif rendered_prefix and daemon_prefix != rendered_prefix:
                problems.append("fancron.py 的 PUBLIC_PATH（%s）与 cmd/main 的公开路径（%s）不一致"
                                % (daemon_prefix, rendered_prefix))
        except OSError:
            pass

        try:
            entry = json.loads(read_text(os.path.join(PACKAGE, "app", "ui", "config")))
            urls = entry.get(".url", {})
            launch_id = fields.get("desktop_applaunchname")
            if launch_id and launch_id not in urls:
                problems.append("入口配置里没有 manifest.desktop_applaunchname 指定的入口 %s"
                                % launch_id)
            for name, spec in urls.items():
                # fnpack 对入口 ID 有 32 字符上限，超了打包直接失败。
                # 包名一旦带点，留给后缀的余量就很小 —— 这条提前拦在源码层。
                if len(name) > 32:
                    problems.append("入口 %s 的 ID 有 %d 个字符，超过 fnpack 的 32 字符上限"
                                    % (name, len(name)))
                prefix = spec.get("gatewayPrefix") or ""
                if prefix and rendered_prefix and prefix != rendered_prefix:
                    problems.append("入口 %s 的 gatewayPrefix（%s）与 cmd/main 的公开路径（%s）不一致"
                                    % (name, prefix, rendered_prefix))
                if prefix and "." in prefix:
                    problems.append("入口 %s 的 gatewayPrefix（%s）不能含点号，网关路由匹配不上"
                                    % (name, prefix))
                url = spec.get("url") or ""
                if url and url != prefix:
                    problems.append("入口 %s 的 url（%s）与 gatewayPrefix（%s）不一致"
                                    % (name, url, prefix))
        except (OSError, ValueError) as exc:
            problems.append("读不了 app/ui/config：%s" % exc)

    # 桌面图标、顶栏品牌标、主卡转子必须同源：图标生成器里的叶片路径
    # 要和 index.html 里两处 svg 完全一致。改一处漏一处，图标就会和界面
    # 对不上 —— 这条检查把它变成机器判定，不再靠人记。
    blade = extract_blade()
    if blade is None:
        problems.append("tools/make_icons.py 里找不到 BLADE 常量")
    else:
        numbers = blade_numbers(blade)
        try:
            markup = read_text(os.path.join(PACKAGE, "app", "ui", "index.html"))
        except OSError as exc:
            markup = ""
            problems.append("读不到 index.html：%s" % exc)
        for marker, label in (("mark-blade", "顶栏品牌标"), ("rotor-blades", "主卡转子")):
            other = svg_path_numbers(markup, marker)
            if other is None:
                problems.append("index.html 里找不到%s的叶片路径" % label)
            elif len(other) != len(numbers) or any(
                    abs(a - b) > 0.01 for a, b in zip(other, numbers)):
                problems.append("%s的叶片路径和 make_icons.py 里的 BLADE 不一致"
                                "（图标会和界面对不上）" % label)

    # 扫包内文本：不能出现 NAS 绝对路径或疑似硬编码的口令 / token。
    scan_rules = (
        (re.compile(r"/vol\d+/"), "NAS 绝对路径 /volN/"),
        (re.compile(r"(?i)\b(?:password|passwd|secret|api[_-]?key|token)\b"
                    r"\s*[:=]\s*[\"'][^\"'\s]{6,}[\"']"),
         "疑似口令 / token"),
    )
    text_exts = (".py", ".js", ".css", ".html", ".json", ".md", ".txt", ".sh", "")
    for full, rel in iter_package_files():
        if not rel.endswith(text_exts):
            continue
        try:
            content = read_text(full)
        except (UnicodeDecodeError, OSError):
            continue
        for rule, description in scan_rules:
            if rule.search(content):
                problems.append("%s：%s" % (rel, description))
    return problems


def inspect_fpk_artifact(path, appname):
    """回读产物，确认里面该有的东西都在。

    ui/config 这类文件源码树里有，不代表打进了产物：漏掉时桌面图标直接 404，
    而常规的源码检查可能全是绿的。所以这里回读 tar 包逐个核对。
    """
    problems = []
    with tarfile.open(path, "r:gz") as outer:
        entries = outer.getmembers()
        members = {entry.name for entry in entries}
        blobs = {}
        for entry in entries:
            if not entry.isfile():
                continue
            stream = outer.extractfile(entry)
            blobs[entry.name] = stream.read() if stream is not None else b""

    for required in ("manifest", "app.tgz", "config/privilege", "config/resource",
                     "cmd/main", "cmd/fanctl", "cmd/fanprep", "ICON.PNG"):
        if required not in members:
            problems.append("产物里缺少 %s" % required)
    if "app.tgz" not in blobs:
        return problems

    with tarfile.open(fileobj=io.BytesIO(blobs["app.tgz"]), mode="r:gz") as inner:
        inner_names = {m.name for m in inner.getmembers()}
    for required in ("ui/config", "ui/index.html", "ui/app.js", "ui/dial.js", "ui/style.css",
                     "server/fancron.py", "server/fansens.py", "server/fancfg.py"):
        if required not in inner_names:
            problems.append("app.tgz 里缺少 %s" % required)

    # 需要以 root 信任的代码必须在 cmd/ 下 —— app.tgz 解出来是包用户所有的，
    # 放在那里会因为属主检查被拒（1.0.5 真机上就栽在这）。
    for rel in ("app/server/fanctl.py", "app/server/fanprep.py"):
        if rel in inner_names:
            problems.append("app.tgz 里不该有 %s —— 特权代码必须放在 cmd/ 下" % rel)

    # 源码树里的每个 .py 都必须进包，否则运行时才炸 ImportError。
    for full, rel in iter_package_files():
        if rel.startswith("app/") and rel.endswith(".py"):
            inner_name = rel[len("app/"):]
            if inner_name not in inner_names:
                problems.append("app.tgz 里缺少 %s" % inner_name)

    if "manifest" in blobs:
        text = blobs["manifest"].decode("utf-8")
        # 逐行解析，不要用正则 ^key\s*=\s*(.*?)\s*$：
        # 遇到空值行（比如「install_dep_apps = 」）时，\s* 会把换行一起吃掉，
        # 紧接着的下一行会被当成值吞掉。
        fields = {}
        for line in text.splitlines():
            if not line.strip() or "=" not in line:
                continue
            key, value = line.split("=", 1)
            fields[key.strip()] = value.strip()
        if fields.get("appname") != appname:
            problems.append("manifest.appname 不对：%r" % fields.get("appname"))
        digest = hashlib.md5(blobs["app.tgz"]).hexdigest()
        if fields.get("checksum") != digest:
            problems.append("manifest.checksum 与 md5(app.tgz) 不符")
    return problems


def bump_version(old: str) -> str:
    """版本号补丁位 +1。

    manifest 的 version 与后端 fancron.py 的 VERSION 是同一个版本的两个副本，
    必须一起改 —— 装机时两边对不上就是自相矛盾。fnOS 也会拒绝同版本覆盖安装，
    所以每打一次包都要换版本号。
    """
    nums = []
    for part in (old or "0.0.0").split(".")[:3]:
        nums.append(int(part) if part.isdigit() else 0)
    while len(nums) < 3:
        nums.append(0)
    new = "%d.%d.%d" % (nums[0], nums[1], nums[2] + 1)

    manifest_path = os.path.join(PACKAGE, "manifest")
    text = read_text(manifest_path)
    text, count = re.subn(r"(?m)^(version\s*=\s*).*$",
                          lambda m: m.group(1) + new, text)
    if not count:
        raise BuildError("manifest 里找不到 version 字段")
    with open(manifest_path, "w", encoding="utf-8") as handle:
        handle.write(text)

    server_path = os.path.join(PACKAGE, "app", "server", "fancron.py")
    text = read_text(server_path)
    text, count = re.subn(r'(?m)^(VERSION = ")[^"]*(")$',
                          lambda m: m.group(1) + new + m.group(2), text)
    if not count:
        raise BuildError("fancron.py 里找不到 VERSION")
    with open(server_path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return new


def main() -> int:
    parser = argparse.ArgumentParser(description="打包 fancron FPK")
    parser.add_argument("--check", action="store_true", help="只做源码自检")
    parser.add_argument("--bump", action="store_true",
                        help="打包前把版本号 +1（manifest 与后端 VERSION 同步）")
    args = parser.parse_args()

    manifest_path = os.path.join(PACKAGE, "manifest")
    if not os.path.isfile(manifest_path):
        print("build: 找不到 package/manifest", file=sys.stderr)
        return 1
    entries = read_manifest_lines(manifest_path)
    fields = manifest_mapping(entries)

    if args.bump:
        previous = fields.get("version", "0.0.0")
        bumped = bump_version(previous)
        print("build: 版本号 %s → %s" % (previous, bumped))
        entries = read_manifest_lines(manifest_path)
        fields = manifest_mapping(entries)

    problems = check_source(entries)
    if problems:
        print("build: 源码自检未通过：", file=sys.stderr)
        for item in problems:
            print("  - %s" % item, file=sys.stderr)
        return 1
    print("build: 源码自检通过")

    if args.check:
        return 0

    app_tgz = build_app_tgz()
    fpk = build_fpk(entries, app_tgz)
    os.makedirs(DIST, exist_ok=True)
    appname = fields.get("appname", "fancron")
    version = fields.get("version", "0.0.0")
    platform = fields.get("platform", "x86")
    system = os.environ.get("SYSTEM", "fn")
    artifact = os.path.join(DIST, "%s-%s-%s-%s.fpk" % (appname, version, platform, system))

    with open(artifact, "wb") as handle:
        handle.write(fpk)
    os.chmod(artifact, 0o644)
    export_source_archives(appname, version)

    print("build: %s" % artifact)
    print("build: md5(app.tgz) = %s" % hashlib.md5(app_tgz).hexdigest())
    print("build: %d 字节" % len(fpk))

    problems = inspect_fpk_artifact(artifact, appname)
    if problems:
        print("build: 产物自检未通过：", file=sys.stderr)
        for item in problems:
            print("  - %s" % item, file=sys.stderr)
        return 1
    print("build: 产物自检通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
