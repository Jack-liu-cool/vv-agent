# -*- coding: utf-8 -*-
"""find_raw_opener.py —— 在 Windows 上查找能打开相机 RAW 图片的软件（可选启动）。

用途：
    用户拿到一张 .cr2/.cr3/.nef/.arw/.dng/.raw/.rw2/.orf/.raf/.srw/.pef 等 RAW 文件，
    想知道本机有哪些软件能打开它，并可选直接启动其中一个。

做法（只读系统信息，不修改注册表、不写任何文件）：
    1) 用 winreg 查询 HKCR 里各 RAW 扩展名的默认 ProgID，再查
       <ProgID>\\shell\\open\\command，从命令行里解析出可执行文件路径（去掉参数）。
    2) 扫描开始菜单（ProgramData / APPDATA 两处）的 .lnk，用 PowerShell
       WScript.Shell 解析 TargetPath，按名称/目标关键词筛选常见图像软件。
    3) 补充探测常见安装路径（Adobe Photoshop、WPS 等）。
    4) 去重成 [{name,path,type,command?}]，选一个 recommended（优先 Photoshop，其次 WPS/照片）。

CLI：
    python tools/find_raw_opener.py --file <raw文件路径> [--open] [--dry-run]

输出：
    成功时向 stdout 输出一行 JSON：
        {"ok":true,"raw_file":...,"openers":[...],"recommended":{...}}
    失败时输出 {"ok":false,"error":"中文错误"} 并以退出码 1 结束。

注意：
    - 只依赖 Python 标准库（winreg / subprocess / json / argparse / pathlib 等）。
    - 非 Windows 平台会直接返回错误（本工具只针对 Windows）。
    - --open 时用 subprocess.Popen([exe, raw_file]) 启动；--dry-run 只输出将要执行的命令。
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

RAW_EXTS = [
    ".cr2", ".cr3", ".nef", ".arw", ".dng", ".raw",
    ".rw2", ".orf", ".raf", ".srw", ".pef",
]

# 开始菜单 / 常见路径里用于筛选的关键词（小写比较）
KEYWORDS = [
    "photoshop", "wps", "照片", "photos", "lightroom", "capture one",
    "affinity", "gimp", "acdsee", "canon", "nikon", "sony", "fujifilm",
    "olympus", "panasonic",
]

# 推荐优先级：数字越小越优先
PRIORITY = [
    ("photoshop", 0),
    ("wps", 1),
    ("照片", 2),
    ("photos", 2),
    ("lightroom", 3),
    ("capture one", 4),
    ("affinity", 5),
    ("acdsee", 6),
    ("gimp", 7),
]


def _fail(msg):
    """输出中文错误 JSON 并以退出码 1 结束。"""
    print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
    sys.exit(1)


def _norm(path):
    """规范化路径用于去重比较。"""
    try:
        return os.path.normcase(os.path.normpath(str(path)))
    except Exception:
        return str(path).lower()


def _parse_exe_from_command(command):
    """从注册表 shell\\open\\command 的命令行里解析出可执行文件路径（去掉参数）。

    支持：
        "C:\\Program Files\\X\\x.exe" "%1"
        C:\\Program Files\\X\\x.exe %1
        C:\\PROGRA~1\\X\\x.exe /open "%1"
    """
    if not command:
        return None
    cmd = command.strip()
    if not cmd:
        return None
    # 带引号的情况
    if cmd.startswith('"'):
        end = cmd.find('"', 1)
        if end > 1:
            return cmd[1:end]
    # 不带引号：取到第一个 .exe 为止（含 .exe）
    m = re.match(r"^(.*?\.exe)(?:\s|$)", cmd, re.IGNORECASE)
    if m:
        return m.group(1).strip()
    # 兜底：按空格切第一段
    return cmd.split()[0] if cmd.split() else None


def _query_registry_openers():
    """查询 HKCR 里各 RAW 扩展名的默认 ProgID 及其 open 命令。"""
    openers = []
    try:
        import winreg
    except Exception:
        return openers

    seen_progids = set()
    for ext in RAW_EXTS:
        progid = None
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, ext) as k:
                try:
                    progid, _ = winreg.QueryValueEx(k, "")
                except OSError:
                    progid = None
        except OSError:
            continue
        if not progid or not isinstance(progid, str):
            continue
        if progid in seen_progids:
            continue
        seen_progids.add(progid)

        command = None
        try:
            sub = progid + r"\shell\open\command"
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, sub) as k:
                try:
                    command, _ = winreg.QueryValueEx(k, "")
                except OSError:
                    command = None
        except OSError:
            command = None

        exe = _parse_exe_from_command(command) if command else None
        if not exe:
            continue
        name = Path(exe).stem or progid
        openers.append({
            "name": name,
            "path": exe,
            "type": "registry",
            "command": command,
        })
    return openers


def _start_menu_dirs():
    dirs = []
    programdata = os.environ.get("ProgramData")
    appdata = os.environ.get("APPDATA")
    if programdata:
        dirs.append(Path(programdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    if appdata:
        dirs.append(Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    return [d for d in dirs if d.is_dir()]


def _resolve_lnks_with_powershell(lnk_paths):
    """用 PowerShell WScript.Shell 批量解析 .lnk 的 TargetPath。

    返回 {lnk_path: target_path}。失败时返回空 dict（不中断主流程）。
    """
    if not lnk_paths:
        return {}
    # 把路径列表写成 PowerShell 数组字面量（单引号转义）
    def ps_quote(p):
        return "'" + str(p).replace("'", "''") + "'"

    arr = ",".join(ps_quote(p) for p in lnk_paths)
    script = (
        "$ErrorActionPreference='SilentlyContinue';"
        "$sh=New-Object -ComObject WScript.Shell;"
        "$paths=@(" + arr + ");"
        "$out=@();"
        "foreach($p in $paths){"
        "  try{$s=$sh.CreateShortcut($p);$out+=[pscustomobject]@{lnk=$p;target=$s.TargetPath}}"
        "  catch{$out+=[pscustomobject]@{lnk=$p;target=''}}"
        "};"
        "$out|ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
    except Exception:
        return {}
    if proc.returncode != 0 or not proc.stdout.strip():
        return {}
    try:
        data = json.loads(proc.stdout.strip())
    except Exception:
        return {}
    if isinstance(data, dict):
        data = [data]
    result = {}
    for item in data:
        if not isinstance(item, dict):
            continue
        lnk = item.get("lnk")
        target = item.get("target") or ""
        if lnk:
            result[lnk] = target
    return result


def _scan_start_menu():
    """扫描开始菜单 .lnk，按关键词筛选出可能的图像软件。"""
    openers = []
    lnks = []
    for d in _start_menu_dirs():
        try:
            for p in d.rglob("*.lnk"):
                lnks.append(str(p))
        except Exception:
            continue
    if not lnks:
        return openers

    # 先按文件名粗筛，减少 PowerShell 调用量
    def name_hit(name):
        low = name.lower()
        return any(k in low for k in KEYWORDS)

    candidates = [p for p in lnks if name_hit(Path(p).stem)]
    # 文件名没命中的也解析一下（目标路径可能命中），但限制数量避免过慢
    rest = [p for p in lnks if p not in candidates]
    if len(rest) > 400:
        rest = rest[:400]
    to_resolve = candidates + rest

    targets = _resolve_lnks_with_powershell(to_resolve)
    for lnk, target in targets.items():
        if not target:
            continue
        low_name = Path(lnk).stem.lower()
        low_target = target.lower()
        if not (any(k in low_name for k in KEYWORDS) or any(k in low_target for k in KEYWORDS)):
            continue
        if not target.lower().endswith(".exe"):
            continue
        openers.append({
            "name": Path(lnk).stem,
            "path": target,
            "type": "startmenu",
        })
    return openers


def _scan_known_paths():
    """探测常见安装路径。"""
    openers = []
    candidates = []

    # Adobe Photoshop
    for base in (r"C:\Program Files\Adobe", r"C:\Program Files (x86)\Adobe"):
        try:
            b = Path(base)
            if b.is_dir():
                for sub in b.glob("Adobe Photoshop *"):
                    exe = sub / "Photoshop.exe"
                    if exe.is_file():
                        candidates.append(("Adobe Photoshop", str(exe)))
        except Exception:
            pass

    # WPS
    for base in (r"C:\Program Files\WPS Office", r"C:\Program Files (x86)\WPS Office",
                 r"C:\Users\Public\WPS Office"):
        try:
            b = Path(base)
            if b.is_dir():
                for exe in b.rglob("wps.exe"):
                    candidates.append(("WPS Office", str(exe)))
                    break
        except Exception:
            pass

    # Windows 照片（系统自带）
    photos = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "SystemApps" / "Microsoft.Windows.Photos_8wekyb3d8bbwe" / "Photos.exe"
    if photos.is_file():
        candidates.append(("Windows 照片", str(photos)))

    for name, path in candidates:
        openers.append({"name": name, "path": path, "type": "known"})
    return openers


def _dedupe(openers):
    """按可执行文件路径去重，保留先出现的（registry > startmenu > known 的顺序由调用方保证）。"""
    seen = set()
    out = []
    for item in openers:
        key = _norm(item.get("path", ""))
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def _priority_of(opener):
    text = (opener.get("name", "") + " " + opener.get("path", "")).lower()
    best = 99
    for kw, pri in PRIORITY:
        if kw in text and pri < best:
            best = pri
    return best


def _pick_recommended(openers):
    if not openers:
        return None
    ranked = sorted(openers, key=lambda o: (_priority_of(o), o.get("name", "")))
    return ranked[0]


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="查找能打开相机 RAW 图片的软件（Windows）",
    )
    parser.add_argument("--file", required=True, help="RAW 文件路径")
    parser.add_argument("--open", action="store_true", help="用推荐的软件打开该文件")
    parser.add_argument("--dry-run", action="store_true", help="只输出将要执行的命令，不实际启动")
    args = parser.parse_args(argv)

    if os.name != "nt":
        _fail("本工具只支持 Windows 系统")

    raw_file = Path(args.file)
    if not raw_file.is_file():
        _fail("文件不存在：%s" % args.file)

    ext = raw_file.suffix.lower()
    if ext not in RAW_EXTS:
        # 不强制拒绝，只提示；仍继续查找
        pass

    openers = []
    openers.extend(_query_registry_openers())
    openers.extend(_scan_start_menu())
    openers.extend(_scan_known_paths())
    openers = _dedupe(openers)

    recommended = _pick_recommended(openers)

    result = {
        "ok": True,
        "raw_file": str(raw_file),
        "openers": openers,
        "recommended": recommended,
    }

    if args.open:
        if not recommended:
            _fail("没有找到能打开该 RAW 文件的软件")
        exe = recommended.get("path")
        if not exe or not Path(exe).is_file():
            _fail("推荐软件的可执行文件不存在：%s" % exe)
        cmd = [exe, str(raw_file)]
        if args.dry_run:
            result["dry_run"] = True
            result["command"] = cmd
        else:
            try:
                subprocess.Popen(cmd)
                result["launched"] = True
                result["command"] = cmd
            except Exception as exc:
                _fail("启动失败：%s" % exc)

    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
