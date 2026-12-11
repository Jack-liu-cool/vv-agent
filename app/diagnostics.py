"""基础软件诊断（VV-Agent v3.5）

`diagnose_app(name)` 给聊天直连「我的 XX 软件怎么打不开了/装没装」用：只读排查、不修复、不联网。

检查项：
    - 已安装软件：注册表 Uninstall（HKLM 64/32 位 + HKCU）+ App Paths + Program Files 目录名
    - 进程：是否正在运行（ctypes EnumProcesses + QueryFullProcessImageNameW 拿完整路径）
    - 服务：注册表 Services 里名字/路径匹配的服务及运行状态（sc query）
    - 最近 24h 应用错误：PowerShell Get-WinEvent Application 过滤软件名（超时 15s）
    - 磁盘/内存：是否充足（用 app/sysinfo.py，若不可用则用标准库兜底）
    - 常见运行库：VC++ 运行库 DLL、.NET Framework 4.x Release、dotnet runtimes（可选）

返回 dict：{ok, name, installed, processes, services, events, system, report, suggestions, warnings, elapsed_ms}
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
APP_DIR = Path(__file__).resolve().parent

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_MAX_PATH = 1024


# ---------------------------------------------------------------------------
# 通用命令执行
# ---------------------------------------------------------------------------

def _run(cmd: list, timeout: float = 10.0, encoding: str = "utf-8"):
    """执行外部命令，返回 (returncode, stdout, stderr)；超时/失败不抛异常。"""
    try:
        created = CREATE_NO_WINDOW if os.name == "nt" else 0
        completed = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout,
            creationflags=created,
            text=True,
            encoding=encoding,
            errors="replace",
        )
        return completed.returncode, completed.stdout or "", completed.stderr or ""
    except subprocess.TimeoutExpired:
        return -1, "", "timeout after {0}s".format(timeout)
    except (OSError, ValueError) as exc:
        return -2, "", str(exc)


# ---------------------------------------------------------------------------
# 已安装软件
# ---------------------------------------------------------------------------

def _uninstall_roots():
    import winreg

    roots = []
    for hive, flag in (
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
        (winreg.HKEY_CURRENT_USER, 0),
    ):
        for subkey in (
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
            r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
        ):
            try:
                roots.append(winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ | flag))
            except OSError:
                continue
    return roots


def _name_hit(text, needle: str) -> bool:
    """软件名匹配：要求 needle 是独立词元（避免 amdwps 这种把 wps 藏在单词里的误匹配）。

    - ASCII 名（wps/photoshop）要求前后不是字母数字：`wps.exe`、`WPS Office`、`\\wps\\` 命中，
      `amdwps`、`wpscloudsvr` 本身不命中（但它们所在路径/显示名里的 “WPS Office” 会命中）。
    - 中文名（微信等）按子串匹配。
    """
    if not text or not needle:
        return False
    text_lower = str(text).lower()
    needle_lower = needle.lower()
    if needle_lower not in text_lower:
        return False
    if not re.search(r"[a-z0-9]", needle_lower):
        return True  # 纯中文/符号名，直接子串
    pattern = r"(?<![a-z0-9])" + re.escape(needle_lower) + r"(?![a-z0-9])"
    return re.search(pattern, text_lower) is not None


def _installed_programs(name: str, limit: int = 12) -> list:
    if os.name != "nt":
        return []
    import winreg

    needle = name.lower()
    found = {}
    for root in _uninstall_roots():
        subkey_count = 0
        try:
            subkey_count = winreg.QueryInfoKey(root)[0]
        except OSError:
            subkey_count = 0
        for index in range(subkey_count):
            try:
                sub_name = winreg.EnumKey(root, index)
                with winreg.OpenKey(root, sub_name) as key:
                    def read(value_name):
                        try:
                            return winreg.QueryValueEx(key, value_name)[0]
                        except OSError:
                            return ""

                    display = str(read("DisplayName") or "")
                    location = str(read("InstallLocation") or "")
                    if not _name_hit(display, needle) and not _name_hit(location, needle):
                        continue
                    item = {
                        "name": display or sub_name,
                        "version": str(read("DisplayVersion") or ""),
                        "publisher": str(read("Publisher") or ""),
                        "install_location": location,
                        "source": "registry-uninstall",
                    }
                    key_id = (item["name"].lower(), item["version"].lower())
                    found.setdefault(key_id, item)
            except (OSError, ValueError):
                continue
        try:
            root.Close()
        except OSError:
            pass

    # App Paths：能发现一些没写 Uninstall 键的软件
    try:
        for subkey in (
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths",
            r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths",
        ):
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey) as root:
                count = winreg.QueryInfoKey(root)[0]
                for index in range(count):
                    try:
                        exe_name = winreg.EnumKey(root, index)
                        with winreg.OpenKey(root, exe_name) as key:
                            try:
                                path = winreg.QueryValueEx(key, "")[0]
                            except OSError:
                                path = ""
                        if _name_hit(exe_name, needle) and path:
                            item = {
                                "name": exe_name,
                                "version": "",
                                "publisher": "",
                                "install_location": str(Path(str(path)).parent),
                                "source": "registry-app-paths",
                            }
                            found.setdefault(("apppaths:" + exe_name.lower(), ""), item)
                    except (OSError, ValueError):
                        continue
    except OSError:
        pass

    # Program Files / Program Files (x86) 目录名兜底
    if len(found) < limit:
        for env_name in ("ProgramFiles", "ProgramFiles(x86)"):
            root = os.environ.get(env_name)
            if not root or not os.path.isdir(root):
                continue
            try:
                for entry in os.scandir(root):
                    if not entry.is_dir():
                        continue
                    if _name_hit(entry.name, needle):
                        item = {
                            "name": entry.name,
                            "version": "",
                            "publisher": "",
                            "install_location": entry.path,
                            "source": "program-files-dir",
                        }
                        found.setdefault(("dir:" + entry.name.lower(), ""), item)
            except OSError:
                continue

    # 同一安装目录只保留一条记录（优先注册表卸载项），并合并版本/发布者信息
    merged = {}
    priority = {"registry-uninstall": 0, "registry-app-paths": 1, "program-files-dir": 2}
    for item in found.values():
        location = (item.get("install_location") or "").strip().lower()
        key = location or ("name:" + (item.get("name") or "").lower())
        existing = merged.get(key)
        if existing is None:
            merged[key] = item
            continue
        if priority.get(item.get("source"), 9) < priority.get(existing.get("source"), 9):
            merged_item = dict(item)
            for field in ("version", "publisher"):
                if not merged_item.get(field) and existing.get(field):
                    merged_item[field] = existing[field]
            merged[key] = merged_item
        else:
            for field in ("version", "publisher"):
                if not existing.get(field) and item.get(field):
                    existing[field] = item[field]
    return list(merged.values())[:limit]


# ---------------------------------------------------------------------------
# 进程
# ---------------------------------------------------------------------------

def _list_processes() -> list:
    if os.name != "nt":
        return []
    kernel32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    count = 4096
    array = (ctypes.c_ulong * count)()
    needed = ctypes.c_ulong()
    if not psapi.EnumProcesses(ctypes.byref(array), ctypes.sizeof(array), ctypes.byref(needed)):
        return []
    process_count = int(needed.value) // ctypes.sizeof(ctypes.c_ulong)
    result = []
    for index in range(process_count):
        pid = int(array[index])
        if pid <= 0:
            continue
        handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            continue
        try:
            buffer = ctypes.create_unicode_buffer(_MAX_PATH)
            size = ctypes.c_ulong(_MAX_PATH)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                full_path = buffer.value
                if full_path:
                    result.append({
                        "pid": pid,
                        "name": os.path.basename(full_path),
                        "path": full_path,
                    })
        finally:
            kernel32.CloseHandle(handle)
    return result


def _matching_processes(name: str, installed: list, limit: int = 15) -> list:
    needle = name.lower()
    install_dirs = [item.get("install_location", "").lower() for item in installed if item.get("install_location")]
    matched = []
    for process in _list_processes():
        path = (process.get("path") or "").lower()
        exe = (process.get("name") or "").lower()
        hit = _name_hit(exe, needle) or _name_hit(path, needle)
        if not hit:
            for directory in install_dirs:
                if directory and path.startswith(directory):
                    hit = True
                    break
        if hit:
            matched.append(process)
            if len(matched) >= limit:
                break
    return matched


# ---------------------------------------------------------------------------
# 服务
# ---------------------------------------------------------------------------

def _matching_services(name: str, limit: int = 5) -> list:
    if os.name != "nt":
        return []
    import winreg

    needle = name.lower()
    found = []
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services")
    except OSError:
        return []
    try:
        count = winreg.QueryInfoKey(root)[0]
        for index in range(count):
            try:
                service_name = winreg.EnumKey(root, index)
                with winreg.OpenKey(root, service_name) as key:
                    def read(value_name):
                        try:
                            return winreg.QueryValueEx(key, value_name)[0]
                        except OSError:
                            return ""

                    display = str(read("DisplayName") or "")
                    image = str(read("ImagePath") or "")
                service_name_lower = service_name.lower()
                # 只认显示名/镜像路径/服务名的独立词元命中（避免 amdwps 这类单词内包含的假阳性）
                if (
                    not _name_hit(display, needle)
                    and not _name_hit(image, needle)
                    and not service_name_lower.startswith(needle)
                ):
                    continue
                status = "unknown"
                code, stdout, _stderr = _run(["sc", "query", service_name], timeout=5.0, encoding="gbk")
                if code == 0:
                    match = re.search(r"STATE\s*:\s*\d+\s+([A-Z_]+)", stdout)
                    if match:
                        status = match.group(1).lower()
                found.append({"name": service_name, "display_name": display, "state": status})
                if len(found) >= limit:
                    break
            except (OSError, ValueError):
                continue
    finally:
        try:
            root.Close()
        except OSError:
            pass
    return found[:limit]


# ---------------------------------------------------------------------------
# 最近 24h 应用错误事件
# ---------------------------------------------------------------------------

def _recent_events(name: str, hours: int = 24, timeout: float = 15.0) -> list:
    if os.name != "nt":
        return []
    escaped = name.replace("'", "''")
    script = (
        "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false); "
        "$ErrorActionPreference='SilentlyContinue'; "
        "$ev=Get-WinEvent -FilterHashtable @{{LogName='Application'; StartTime=(Get-Date).AddHours(-{hours})}} -MaxEvents 200 "
        "| Where-Object {{ $_.Message -and $_.Message -match [regex]::Escape('{name}') }} "
        "| Select-Object -First 10 "
        "| ForEach-Object {{ [pscustomobject]@{{ TimeCreated=$_.TimeCreated.ToString('yyyy-MM-ddTHH:mm:ss'); ProviderName=$_.ProviderName; Id=$_.Id; Level=$_.LevelDisplayName; "
        "Message=$(if($_.Message.Length -gt 300){{$_.Message.Substring(0,300)}}else{{$_.Message}}) }} }}; "
        "if($ev){{ ConvertTo-Json -InputObject @($ev) -Depth 3 }} else {{ '[]' }}"
    ).format(hours=hours, name=escaped)
    code, stdout, stderr = _run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
        timeout=timeout,
        encoding="utf-8",
    )
    if code != 0 or not stdout.strip():
        return []
    text = stdout.strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # PowerShell 单对象时可能输出对象而不是数组，按行尝试
        return []
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        return []
    events = []
    for item in data[:10]:
        if not isinstance(item, dict):
            continue
        events.append({
            "time": item.get("TimeCreated"),
            "provider": item.get("ProviderName"),
            "event_id": item.get("Id"),
            "level": item.get("Level"),
            "message": (item.get("Message") or "")[:300],
        })
    return events


# ---------------------------------------------------------------------------
# 系统资源 / 运行库
# ---------------------------------------------------------------------------

def _system_resources() -> dict:
    memory = {}
    disks = []
    try:
        if str(APP_DIR) not in sys.path:
            sys.path.insert(0, str(APP_DIR))
        import sysinfo  # noqa: WPS433 - app 模块

        info = sysinfo.system_info()
        memory = info.get("memory") or {}
        disks = info.get("disks") or []
    except Exception:
        memory = {}
        disks = []
    if not disks:
        try:
            target = BASE_DIR.anchor or str(BASE_DIR)
            usage = shutil.disk_usage(target)
            disks = [{
                "drive": str(target).rstrip("\\/"),
                "total_gb": round(usage.total / 1024 ** 3, 1),
                "free_gb": round(usage.free / 1024 ** 3, 1),
                "used_percent": round(usage.used * 100.0 / usage.total, 1),
            }]
        except OSError:
            disks = []
    return {"memory": memory, "disks": disks}


def _runtimes() -> dict:
    result = {
        "vcpp": {"vcruntime140": False, "vcruntime140_1": False, "msvcp140": False},
        "dotnet_framework": None,
        "dotnet": [],
    }
    if os.name != "nt":
        return result
    system32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    for dll in ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll"):
        key = dll.replace(".dll", "")
        try:
            result["vcpp"][key] = (system32 / dll).exists()
        except OSError:
            result["vcpp"][key] = False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full") as key:
            release, _ = winreg.QueryValueEx(key, "Release")
            result["dotnet_framework"] = int(release)
    except (OSError, ValueError):
        result["dotnet_framework"] = None
    code, stdout, _stderr = _run(["dotnet", "--list-runtimes"], timeout=5.0)
    if code == 0 and stdout:
        versions = sorted({line.split()[1] for line in stdout.splitlines() if len(line.split()) >= 2})
        result["dotnet"] = versions[:10]
    return result


def _dotnet_label(release) -> str:
    if release is None:
        return "未检测到 .NET Framework 4.x"
    mapping = [
        (528040, "4.8 或更高"),
        (528372, "4.8"),
        (461808, "4.7.2"),
        (460798, "4.7"),
        (394802, "4.6.2"),
        (393295, "4.6"),
    ]
    for threshold, label in mapping:
        if release >= threshold:
            return "已安装 .NET Framework {0}（Release={1}）".format(label, release)
    return "已安装 .NET Framework 4.x（Release={0}）".format(release)


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def _match_name(text: str, name: str) -> bool:
    return name.lower() in str(text or "").lower()


def diagnose_app(name: str) -> dict:
    """对本机软件做一次只读诊断，返回中文报告 + 建议。"""
    started = time.perf_counter()
    warnings_list = []
    suggestions = []
    clean_name = (name or "").strip()
    if not clean_name:
        return {
            "ok": False,
            "name": "",
            "report": "请告诉我要诊断的软件名称，例如「WPS」「Photoshop」「微信」。",
            "suggestions": [],
            "warnings": ["缺少软件名称"],
            "installed": [],
            "processes": [],
            "services": [],
            "events": [],
            "system": {},
            "elapsed_ms": 0.0,
        }

    installed = _installed_programs(clean_name)
    processes = _matching_processes(clean_name, installed)
    services = _matching_services(clean_name)
    events = _recent_events(clean_name)
    system_info_data = _system_resources()
    runtimes = _runtimes()

    memory = system_info_data.get("memory") or {}
    disks = system_info_data.get("disks") or []
    packages = [item for item in installed if item.get("source") != "program-files-dir"]
    folder_only = [item for item in installed if item.get("source") == "program-files-dir"]

    lines = []
    lines.append("【软件诊断】{0}".format(clean_name))
    if installed:
        lines.append("一、安装情况：")
        for item in installed[:8]:
            source_label = {
                "registry-uninstall": "注册表卸载项",
                "registry-app-paths": "App Paths",
                "program-files-dir": "安装目录",
            }.get(item.get("source"), item.get("source"))
            extra = []
            if item.get("version"):
                extra.append("版本 " + item["version"])
            if item.get("install_location"):
                extra.append("位置 " + item["install_location"])
            lines.append("  - {0}（{1}{2}）".format(
                item.get("name") or clean_name,
                source_label,
                "；" + "；".join(extra) if extra else "",
            ))
        if not packages and folder_only:
            lines.append("  提示：只在 Program Files 找到同名目录，注册表里没有卸载记录，可能是绿色版/残留目录。")
    else:
        lines.append("一、安装情况：未在注册表卸载项 / App Paths / Program Files 中找到「{0}」。".format(clean_name))
        suggestions.append("如果确实装过：确认安装到哪个盘（Program Files 或自定义目录），或重新运行安装包修复安装。")

    lines.append("二、进程状态：")
    if processes:
        lines.append("  正在运行 {0} 个进程：".format(len(processes)))
        for process in processes[:8]:
            lines.append("  - {0}（PID {1}）{2}".format(process.get("name"), process.get("pid"), process.get("path")))
        suggestions.append("软件已经装好也在运行：若界面打不开，先尝试结束这些进程后重启软件（我只诊断、不自动结束）。")
    else:
        lines.append("  没有检测到相关进程在运行。")
        if installed:
            suggestions.append("软件已安装但没在运行：试着从开始菜单/安装目录正常启动一次，观察是否报错。")

    lines.append("三、相关服务：")
    if services:
        for service in services:
            lines.append("  - {0}（{1}）：{2}".format(service.get("display_name") or service.get("name"), service.get("name"), service.get("state")))
        stopped = [service for service in services if service.get("state") not in ("running", "start_pending", "stop_pending")]
        if stopped:
            suggestions.append("有服务未运行（{0}）：可在「服务管理器」里查看启动类型/尝试启动。".format("、".join(service["name"] for service in stopped[:3])))
    else:
        lines.append("  没有发现名称/路径匹配的服务（很多软件没有独立服务，正常）。")

    lines.append("四、最近 24 小时应用错误：")
    if events:
        lines.append("  发现 {0} 条相关错误事件（最近 10 条）：".format(len(events)))
        for event in events[:5]:
            lines.append("  - {0} [{1}] {2}：{3}".format(
                event.get("time"), event.get("level") or "?", event.get("provider") or "?", (event.get("message") or "")[:120],
            ))
        suggestions.append("最近有应用错误：优先用系统自带「事件查看器 → Windows 日志 → 应用程序」看完整错误；常见处理是更新/修复安装软件。")
    else:
        lines.append("  没有过滤到相关错误事件（也可能软件名与事件里的模块名不一致）。")

    lines.append("五、系统资源：")
    if memory:
        lines.append("  内存：总 {0} GB，可用 {1} GB，使用率 {2}%".format(
            memory.get("total_gb"), memory.get("available_gb"), memory.get("used_percent")))
        if (memory.get("used_percent") or 0) >= 90:
            warnings_list.append("内存使用率偏高（{0}%），关闭其它大程序再试".format(memory.get("used_percent")))
            suggestions.append("内存接近满载：关掉浏览器/其它大程序后再启动软件。")
    if disks:
        for disk in disks[:4]:
            lines.append("  磁盘 {0}：总 {1} GB，可用 {2} GB（已用 {3}%）".format(
                disk.get("drive"), disk.get("total_gb"), disk.get("free_gb"), disk.get("used_percent")))
            if (disk.get("free_gb") or 0) < 5:
                warnings_list.append("磁盘 {0} 可用空间不足 5GB".format(disk.get("drive")))
                suggestions.append("磁盘 {0} 空间不足：清理临时文件/其它大文件后再试。".format(disk.get("drive")))

    lines.append("六、运行库：")
    vcpp_ok = runtimes["vcpp"].get("vcruntime140") and runtimes["vcpp"].get("msvcp140")
    lines.append("  VC++ 运行库：{0}（vcruntime140={1}，msvcp140={2}）".format(
        "已安装" if vcpp_ok else "可能缺失",
        "有" if runtimes["vcpp"].get("vcruntime140") else "无",
        "有" if runtimes["vcpp"].get("msvcp140") else "无",
    ))
    if not vcpp_ok:
        suggestions.append("VC++ 运行库可能缺失：安装「Microsoft Visual C++ Redistributable 2015-2022 x64」通常能解决很多启动报错。")
    lines.append("  " + _dotnet_label(runtimes.get("dotnet_framework")))
    if runtimes.get("dotnet"):
        lines.append("  .NET Runtimes：{0}".format("、".join(runtimes["dotnet"][:6])))

    lines.append("")
    lines.append("结论：")
    if processes:
        lines.append("  软件在运行；如果界面异常，先看上面错误事件，然后尝试「结束进程 → 重开」或更新/修复安装。")
    elif installed:
        lines.append("  软件已安装但未运行；建议从开始菜单启动并观察报错，再对照上面的运行库/错误事件。")
    else:
        lines.append("  未检测到安装；如果确定装过，可能是绿色版或装在非常规路径，请提供安装目录/报错截图。")
    lines.append("  本次诊断只读，没有修改系统设置、没有结束任何进程、没有联网。")

    if not suggestions:
        suggestions.append("如果问题依旧：提供软件版本、报错截图/错误码，我继续帮你定位。")

    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
    return {
        "ok": True,
        "name": clean_name,
        "installed": installed,
        "processes": processes,
        "services": services,
        "events": events,
        "system": {
            "memory": memory,
            "disks": disks,
            "runtimes": runtimes,
        },
        "report": "\n".join(lines),
        "suggestions": suggestions[:10],
        "warnings": warnings_list,
        "elapsed_ms": elapsed_ms,
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="VV-Agent 软件诊断（只读）")
    parser.add_argument("name", help="软件名称，如 WPS / Photoshop / 微信")
    parser.add_argument("--json", action="store_true", help="输出完整 JSON")
    args = parser.parse_args()
    data = diagnose_app(args.name)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(data.get("report", ""))
        print("\n建议：")
        for suggestion in data.get("suggestions") or []:
            print(" - " + suggestion)
    raise SystemExit(0 if data.get("ok") else 1)
