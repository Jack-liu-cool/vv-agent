"""系统信息采集（VV-Agent v3.4）

`system_info()` 返回机器概况，供界面/工作台展示，也方便用户问「我电脑什么配置」。
纯标准库实现（ctypes + shutil + platform），一次调用 < 1 秒，不联网、不依赖 psutil。

返回结构：
{
  "os": "Windows 10.0.19045 (AMD64)",
  "hostname": "PC-NAME",
  "cpu": {"name": "Intel(R) Core(TM) ...", "cores": 8, "load_percent": 12.3},
  "memory": {"total_gb": 16.0, "available_gb": 7.5, "used_percent": 52.3},
  "disks": [{"drive": "C:", "total_gb": 476.9, "free_gb": 123.4, "used_percent": 74.1}],
  "python": "3.11.9"
}
"""

from __future__ import annotations

import ctypes
import os
import platform
import shutil
import string
import time

__all__ = ["system_info"]


# ---------------------------------------------------------------------------
# Windows 结构体 / API
# ---------------------------------------------------------------------------

class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


class _FILETIME(ctypes.Structure):
    _fields_ = [
        ("dwLowDateTime", ctypes.c_ulong),
        ("dwHighDateTime", ctypes.c_ulong),
    ]


def _filetime_to_int(ft: "_FILETIME") -> int:
    return (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)


def _is_windows() -> bool:
    return os.name == "nt"


# ---------------------------------------------------------------------------
# CPU
# ---------------------------------------------------------------------------

def _cpu_name() -> str:
    """优先读 Windows 注册表里的真实型号，其次 platform.processor()。"""
    if _is_windows():
        try:
            import winreg  # noqa: WPS433 - Windows only

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            ) as key:
                name, _ = winreg.QueryValueEx(key, "ProcessorNameString")
                if name and str(name).strip():
                    return " ".join(str(name).split())
        except Exception:
            pass
    try:
        proc = platform.processor()
        if proc:
            return " ".join(proc.split())
    except Exception:
        pass
    return os.environ.get("PROCESSOR_IDENTIFIER", "unknown")


def _cpu_load_windows(interval: float = 0.12) -> float | None:
    """用 GetSystemTimes 两次采样算 CPU 使用率（kernel 时间包含 idle）。"""
    try:
        kernel32 = ctypes.windll.kernel32
        idle1, kernel1, user1 = _FILETIME(), _FILETIME(), _FILETIME()
        if not kernel32.GetSystemTimes(
            ctypes.byref(idle1), ctypes.byref(kernel1), ctypes.byref(user1)
        ):
            return None
        i0 = _filetime_to_int(idle1)
        k0 = _filetime_to_int(kernel1)
        u0 = _filetime_to_int(user1)
        time.sleep(interval)
        idle2, kernel2, user2 = _FILETIME(), _FILETIME(), _FILETIME()
        if not kernel32.GetSystemTimes(
            ctypes.byref(idle2), ctypes.byref(kernel2), ctypes.byref(user2)
        ):
            return None
        d_idle = _filetime_to_int(idle2) - i0
        d_total = (_filetime_to_int(kernel2) - k0) + (_filetime_to_int(user2) - u0)
        if d_total <= 0:
            return None
        return round(max(0.0, min(100.0, (d_total - d_idle) * 100.0 / d_total)), 1)
    except Exception:
        return None


def _cpu_load() -> float | None:
    if _is_windows():
        load = _cpu_load_windows()
        if load is not None:
            return load
    try:
        loadavg = os.getloadavg()[0]
        cores = os.cpu_count() or 1
        return round(max(0.0, min(100.0, loadavg * 100.0 / cores)), 1)
    except Exception:
        return None


def _cpu_info() -> dict:
    cores = os.cpu_count() or 1
    load = _cpu_load()
    return {
        "name": _cpu_name(),
        "cores": int(cores),
        "load_percent": load if load is not None else 0.0,
    }


# ---------------------------------------------------------------------------
# 内存
# ---------------------------------------------------------------------------

def _memory_info_windows() -> dict | None:
    try:
        stat = _MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return None
        total_bytes = int(stat.ullTotalPhys)
        avail_bytes = int(stat.ullAvailPhys)
        if total_bytes <= 0:
            return None
        return {
            "total_gb": round(total_bytes / 1024 ** 3, 1),
            "available_gb": round(avail_bytes / 1024 ** 3, 1),
            "used_percent": round(int(stat.dwMemoryLoad), 1),
        }
    except Exception:
        return None


def _memory_info_posix() -> dict | None:
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            values = {}
            for line in fh:
                key, _, rest = line.partition(":")
                if key in ("MemTotal", "MemAvailable"):
                    values[key] = int(rest.strip().split()[0]) * 1024
        total = values.get("MemTotal", 0)
        avail = values.get("MemAvailable", 0)
        if total <= 0:
            return None
        used_percent = round((total - avail) * 100.0 / total, 1)
        return {
            "total_gb": round(total / 1024 ** 3, 1),
            "available_gb": round(avail / 1024 ** 3, 1),
            "used_percent": used_percent,
        }
    except Exception:
        return None


def _memory_info() -> dict:
    info = _memory_info_windows() if _is_windows() else _memory_info_posix()
    return info or {"total_gb": 0.0, "available_gb": 0.0, "used_percent": 0.0}


# ---------------------------------------------------------------------------
# 磁盘
# ---------------------------------------------------------------------------

def _disk_entry(drive: str) -> dict | None:
    root = drive if drive.endswith(os.sep) else drive + os.sep
    try:
        usage = shutil.disk_usage(root)
    except OSError:
        return None
    if usage.total <= 0:
        return None
    return {
        "drive": drive.rstrip("\\/"),
        "total_gb": round(usage.total / 1024 ** 3, 1),
        "free_gb": round(usage.free / 1024 ** 3, 1),
        "used_percent": round(usage.used * 100.0 / usage.total, 1),
    }


def _disks() -> list:
    entries = []
    if _is_windows():
        try:
            bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        except Exception:
            bitmask = 0
        for index, letter in enumerate(string.ascii_uppercase):
            if not (bitmask & (1 << index)):
                continue
            root = letter + ":\\"
            try:
                drive_type = ctypes.windll.kernel32.GetDriveTypeW(root)
            except Exception:
                drive_type = 0
            # 2=removable, 3=fixed, 4=network, 5=cdrom, 6=ramdisk
            if drive_type not in (2, 3, 4, 6):
                continue
            entry = _disk_entry(letter + ":")
            if entry:
                entries.append(entry)
    else:
        entry = _disk_entry("/")
        if entry:
            entries.append(entry)
    entries.sort(key=lambda item: item["drive"])
    return entries


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def _os_string() -> str:
    system = platform.system() or os.name
    version = platform.version() or platform.release() or ""
    machine = platform.machine() or ""
    if version and machine:
        return "{0} {1} ({2})".format(system, version, machine)
    return "{0} {1}".format(system, version or machine).strip()


def system_info() -> dict:
    """采集一次系统信息并返回字典（耗时 < 1 秒，不联网）。"""
    return {
        "os": _os_string(),
        "hostname": platform.node() or os.environ.get("COMPUTERNAME", ""),
        "cpu": _cpu_info(),
        "memory": _memory_info(),
        "disks": _disks(),
        "python": platform.python_version(),
    }


if __name__ == "__main__":
    import json

    started = time.perf_counter()
    payload = system_info()
    payload = {"system_info": payload, "elapsed_ms": round((time.perf_counter() - started) * 1000, 1)}
    print(json.dumps(payload, ensure_ascii=False, indent=2))
