"""RAW 相机图片支持（VV-Agent v3.6）

给聊天直连「看看这张 RAW / 帮我打开这张相机照片」用。只读、离线：
- `inspect_raw(bytes, ext)`：识别 RAW 类型并尽量产出 PNG 预览。
    优先用 vendored **rawpy**（LibRaw）解析并提取内嵌缩略图；rawpy 不可用/解析失败时，
    退回到「在 RAW 字节里扫描内嵌 JPEG（SOI FFD8FF … EOI FFD9）取最大一块」，用 PIL 转 PNG；
    再不行返回 ok=True + 无预览 + 中文提示（导出 TIF/JPG 或用相机厂商软件）。
- `find_openers(path)`：注册表文件关联 + 开始菜单快捷方式 + 常见安装路径，
    返回本机可打开 RAW 的软件列表（去重 + recommended）。
- `open_with(path, opener, dry_run=...)`：subprocess.Popen 启动指定软件打开 RAW；--dry-run 只返回命令。

CLI：
    python app\\rawimage.py inspect <raw> --out preview.png
    python app\\rawimage.py find-openers <raw>
    python app\\rawimage.py open <raw> --opener Photoshop [--dry-run]

依赖：标准库 + app/vendor 里的 rawpy/Pillow（rawpy 缺失也能工作，只是没有 LibRaw 解析）。
"""

from __future__ import annotations

import ctypes
import glob
import io
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
VENDOR_DIR = BASE_DIR / "app" / "vendor"
APP_DIR = Path(__file__).resolve().parent

# 支持的 RAW 扩展名
RAW_EXTENSIONS = (
    ".cr2", ".cr3", ".nef", ".arw", ".dng", ".raw", ".rw2", ".orf", ".raf", ".srw", ".pef",
)

# 常见相机厂商 / RAW 软件关键词（用于开始菜单快捷方式与常见路径匹配）
_OPENER_KEYWORDS = (
    "photoshop", "lightroom", "camera raw", "bridge",
    "wps", "photos", "照片", "acdsee", "XnView", "faststone",
    "digital photo professional", "eos utility", "viewnx", "imaging edge",
    "silkypix", "capture one", "darktable", "rawtherapee", "affinity photo",
    "canon", "nikon", "sony", "fujifilm", "olympus", "panasonic", "leica", "pentax",
    "相机", "相册", "图片", "看图",
)

_EXCLUDED_LNK_NAMES = (
    "配置", "卸载", "更新", "帮助", "设置", "config", "uninstall", "update", "help",
    "setup", "readme", "安装",
)
_EXCLUDED_EXE_NAMES = {
    "ksolaunch.exe", "ksomisc.exe", "photoviewer.dll", "uninstall.exe", "unins000.exe",
    "update.exe", "setup.exe", "install.exe",
}
_JPEG_SOI = b"\xff\xd8\xff"
_JPEG_EOI = b"\xff\xd9"


# ---------------------------------------------------------------------------
# 路径 / 依赖
# ---------------------------------------------------------------------------

def _ensure_vendor() -> None:
    vendor = str(VENDOR_DIR)
    if vendor not in sys.path:
        sys.path.insert(0, vendor)


def _load_pil():
    _ensure_vendor()
    from PIL import Image  # noqa: WPS433 - lazy import

    return Image


def _load_rawpy():
    _ensure_vendor()
    try:
        import rawpy  # noqa: WPS433 - lazy import

        return rawpy
    except Exception:
        return None


def is_raw_extension(ext: str) -> bool:
    return str(ext or "").lower() in RAW_EXTENSIONS


# ---------------------------------------------------------------------------
# 文件头解析（不依赖 rawpy 的相机信息兜底）
# ---------------------------------------------------------------------------

def _tiff_camera(data: bytes) -> dict:
    """从 TIFF 结构（CR2/NEF/ARW/DNG/RW2/ORF/...）里读 Make/Model/尺寸。"""
    info = {}
    if len(data) < 8:
        return info
    if data[:4] == b"II*\x00":
        endian = "little"
    elif data[:4] == b"MM\x00*":
        endian = "big"
    else:
        return info

    def u16(offset):
        return int.from_bytes(data[offset:offset + 2], endian)

    def u32(offset):
        return int.from_bytes(data[offset:offset + 4], endian)

    def read_value(entry_offset, count, field_type, size):
        """读取 IFD 条目值；值放不下时跟随偏移。"""
        type_size = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1}.get(field_type, 1)
        total = count * type_size
        if total <= 4:
            payload = data[entry_offset:entry_offset + total]
        else:
            pointer = u32(entry_offset)
            payload = data[pointer:pointer + total]
        if field_type == 2:  # ASCII
            return payload.split(b"\x00", 1)[0].decode("utf-8", "replace").strip()
        if field_type in (3, 4) and len(payload) >= type_size:
            number = int.from_bytes(payload[:type_size], endian)
            return number
        return None

    try:
        ifd_offset = u32(4)
        if ifd_offset <= 0 or ifd_offset + 2 > len(data):
            return info
        count = u16(ifd_offset)
        wanted = {
            0x0100: "width",
            0x0101: "height",
            0x010F: "make",
            0x0110: "model",
            0x0112: "orientation",
        }
        for index in range(min(count, 128)):
            entry = ifd_offset + 2 + index * 12
            if entry + 12 > len(data):
                break
            tag = u16(entry)
            if tag not in wanted:
                continue
            field_type = u16(entry + 2)
            value_count = u32(entry + 4)
            value = read_value(entry + 8, value_count, field_type, 4)
            if value in (None, ""):
                continue
            info[wanted[tag]] = value
    except (IndexError, ValueError, OverflowError):
        pass
    return info


def _detect_format(data: bytes, ext: str) -> str:
    """根据扩展名 + 文件头判断具体 RAW 格式。"""
    lowered = str(ext or "").lower().lstrip(".")
    if data[:4] == b"FUJIFILMCCD-RAW":
        return "RAF"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        brand = data[8:12]
        if brand in (b"crx ", b"crx2"):
            return "CR3"
        if brand == b"dng ":
            return "DNG"
    if data[:4] == b"II*\x00" or data[:4] == b"MM\x00*":
        # TIFF 容器：CR2 的 CR2 版本标记在 0x0008 附近（"CR"），但多数情况下按扩展名更准
        mapping = {"cr2": "CR2", "cr3": "CR3", "nef": "NEF", "arw": "ARW", "dng": "DNG",
                   "rw2": "RW2", "orf": "ORF", "srw": "SRW", "pef": "PEF", "raw": "RAW"}
        return mapping.get(lowered, "TIFF")
    if data[:4] == b"MRM\x00" or data[:8] == b"IIRO\x08\x00\x00\x00":
        return "ORF"
    if lowered:
        return lowered.upper()
    return "unknown"


# ---------------------------------------------------------------------------
# 预览提取
# ---------------------------------------------------------------------------

def _jpeg_to_png(jpeg_bytes: bytes, max_side: int = 0):
    """JPEG → PNG bytes（失败返回 None）；max_side>0 时长边先等比缩小，避免生成巨大 PNG。"""
    try:
        Image = _load_pil()
        image = Image.open(io.BytesIO(jpeg_bytes))
        image.load()
        if max_side and max_side > 0 and max(image.size) > max_side:
            image.thumbnail((max_side, max_side), Image.LANCZOS)
        if image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        buffer = io.BytesIO()
        image.save(buffer, format="PNG", optimize=True)
        return buffer.getvalue(), image.width, image.height
    except Exception:
        return None


def _find_embedded_jpegs(data: bytes, max_candidates: int = 64) -> list:
    """扫描 RAW 字节里所有完整的 JPEG（SOI…EOI）片段，按长度从大到小返回。"""
    segments = []
    position = 0
    total = len(data)
    while position < total and len(segments) < max_candidates:
        start = data.find(_JPEG_SOI, position)
        if start < 0:
            break
        end = data.find(_JPEG_EOI, start + len(_JPEG_SOI))
        if end < 0:
            break
        segment = data[start:end + 2]
        if len(segment) > 64:
            segments.append(segment)
        position = end + 2
    segments.sort(key=len, reverse=True)
    return segments


def _preview_from_embedded_jpeg(data: bytes, max_side: int = 0) -> dict:
    segments = _find_embedded_jpegs(data)
    for segment in segments[:8]:
        converted = _jpeg_to_png(segment, max_side)
        if not converted:
            continue
        png_bytes, width, height = converted
        return {
            "preview_png": png_bytes,
            "width": width,
            "height": height,
            "method": "embedded-jpeg",
            "jpeg_bytes": len(segment),
        }
    return {}


def _preview_from_rawpy(data: bytes, max_side: int = 0) -> dict:
    rawpy = _load_rawpy()
    if rawpy is None:
        return {}
    handle = None
    try:
        handle = rawpy.imread(io.BytesIO(data))
        # 1) 首选内嵌缩略图（快、体积小）
        try:
            thumb = handle.extract_thumb()
            if thumb.format == rawpy.ThumbFormat.JPEG:
                converted = _jpeg_to_png(bytes(thumb.data), max_side)
                if converted:
                    png_bytes, width, height = converted
                    sizes = getattr(handle, "sizes", None)
                    return {
                        "preview_png": png_bytes,
                        "width": getattr(sizes, "width", width) or width,
                        "height": getattr(sizes, "height", height) or height,
                        "method": "rawpy-thumb",
                        "camera": _camera_from_rawpy(handle),
                    }
            elif thumb.format == rawpy.ThumbFormat.BITMAP:
                try:
                    import numpy as np

                    array = np.asarray(thumb.data)
                    if array.dtype != np.uint8:
                        array = array.clip(0, 65535)
                        array = (array / 257.0).astype("uint8") if array.max() > 255 else array.astype("uint8")
                    Image = _load_pil()
                    image = Image.fromarray(array)
                    if max_side and max_side > 0 and max(image.size) > max_side:
                        image.thumbnail((max_side, max_side), Image.LANCZOS)
                    buffer = io.BytesIO()
                    image.save(buffer, format="PNG", optimize=True)
                    sizes = getattr(handle, "sizes", None)
                    return {
                        "preview_png": buffer.getvalue(),
                        "width": getattr(sizes, "width", image.width) or image.width,
                        "height": getattr(sizes, "height", image.height) or image.height,
                        "method": "rawpy-thumb-bitmap",
                        "camera": _camera_from_rawpy(handle),
                    }
                except Exception:
                    pass
        except Exception:
            pass

        # 2) 没有缩略图：完整解码成 RGB（较慢，但保证有预览）
        try:
            rgb = handle.postprocess(use_camera_wb=True, half_size=True, no_auto_bright=False)
            import numpy as np

            Image = _load_pil()
            image = Image.fromarray(np.asarray(rgb))
            if max_side and max_side > 0 and max(image.size) > max_side:
                image.thumbnail((max_side, max_side), Image.LANCZOS)
            buffer = io.BytesIO()
            image.save(buffer, format="PNG", optimize=True)
            sizes = getattr(handle, "sizes", None)
            return {
                "preview_png": buffer.getvalue(),
                "width": getattr(sizes, "width", image.width) or image.width,
                "height": getattr(sizes, "height", image.height) or image.height,
                "method": "rawpy-decode",
                "camera": _camera_from_rawpy(handle),
            }
        except Exception:
            return {}
    except Exception:
        return {}
    finally:
        try:
            if handle is not None:
                handle.close()
        except Exception:
            pass


def _camera_from_rawpy(handle) -> str:
    for attribute in ("camera", "metadata"):
        try:
            value = getattr(handle, attribute)
        except Exception:
            continue
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


# ---------------------------------------------------------------------------
# 主入口：inspect_raw
# ---------------------------------------------------------------------------

def inspect_raw(data: bytes, ext: str = "", *, max_side: int = 0) -> dict:
    """识别 RAW 并尽量生成 PNG 预览；纯内存操作，不写文件。

    max_side > 0 时预览图长边会等比缩到该像素内（默认 0 = 不缩放）。
    返回：{ok, format, size, is_raw, preview_png(可选), width?, height?, camera?, method, warning?}
    """
    if isinstance(data, (bytearray, memoryview)):
        data = bytes(data)
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError("inspect_raw 需要 bytes 数据")
    extension = str(ext or "").lower()
    if extension and not extension.startswith("."):
        extension = "." + extension
    is_raw = is_raw_extension(extension)
    result = {
        "ok": True,
        "format": _detect_format(data, extension),
        "size": len(data),
        "is_raw": is_raw,
        "method": "none",
        "preview_png": None,
    }
    warnings_list = []
    if not data:
        result["ok"] = False
        result["warning"] = "文件内容为空，无法识别为 RAW 图片。"
        return result
    if not is_raw:
        warnings_list.append("扩展名 {0} 不在支持的 RAW 列表里（仍尝试扫描内嵌 JPEG 预览）".format(extension or "(无)"))

    camera = ""
    tiff_info = _tiff_camera(data)
    if tiff_info:
        make = str(tiff_info.get("make") or "").strip()
        model = str(tiff_info.get("model") or "").strip()
        if model and make and model.lower().startswith(make.lower()):
            camera = model
        else:
            camera = (make + " " + model).strip()
        if tiff_info.get("width"):
            result["width"] = int(tiff_info["width"])
        if tiff_info.get("height"):
            result["height"] = int(tiff_info["height"])

    preview = {}
    rawpy_available = _load_rawpy() is not None
    if rawpy_available:
        preview = _preview_from_rawpy(data, max_side)
        if preview.get("camera"):
            camera = preview["camera"] or camera
    if not preview:
        preview = _preview_from_embedded_jpeg(data, max_side)

    if preview.get("preview_png"):
        result["preview_png"] = preview["preview_png"]
        result["width"] = int(preview.get("width") or result.get("width") or 0) or None
        result["height"] = int(preview.get("height") or result.get("height") or 0) or None
        result["method"] = preview.get("method") or "embedded-jpeg"
    else:
        result["method"] = "none"
        warnings_list.append(
            "暂时无法离线解析这张 RAW 的预览图；可以先用相机厂商软件/Photoshop 导出 TIF/JPG，"
            "或把导出的 JPG 发给我看。"
        )
    if camera:
        result["camera"] = camera
    if rawpy_available:
        result["libraw_available"] = True
    else:
        result["libraw_available"] = False
        warnings_list.append("未找到 rawpy（LibRaw），已使用内嵌 JPEG 预览扫描方案。")
    if warnings_list:
        result["warning"] = "；".join(warnings_list)
    return result


def _downscale_png(png_bytes: bytes, max_side: int) -> bytes:
    """预览图长边超过 max_side 时等比缩小，避免聊天/存储传输几十 MB 的 PNG。"""
    if not max_side or max_side <= 0:
        return png_bytes
    try:
        Image = _load_pil()
        image = Image.open(io.BytesIO(png_bytes))
        image.load()
        if max(image.size) <= max_side:
            return png_bytes
        image.thumbnail((max_side, max_side), Image.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG", optimize=True)
        return buffer.getvalue()
    except Exception:
        return png_bytes


def inspect_raw_file(path, *, out=None, max_side: int = 2048) -> dict:
    """读取 RAW 文件并调用 inspect_raw；out 指定时把预览 PNG 写出去。

    max_side：预览图长边上限（默认 2048，超过则等比缩小；0 = 不缩放）。
    """
    file_path = Path(str(path)).expanduser().resolve()
    if not file_path.exists():
        return {"ok": False, "format": file_path.suffix.lstrip(".").upper(), "size": 0,
                "is_raw": is_raw_extension(file_path.suffix), "preview_png": None,
                "warning": "文件不存在：{0}".format(file_path), "method": "none"}
    data = file_path.read_bytes()
    result = inspect_raw(data, file_path.suffix, max_side=max_side)
    preview = result.get("preview_png")
    if preview and max_side and max_side > 0:
        preview = _downscale_png(preview, max_side)
    if preview and out:
        out_path = Path(str(out))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(preview)
        result["preview_path"] = str(out_path)
    result["path"] = str(file_path)
    if isinstance(preview, bytes):
        result["preview_png"] = None  # 避免 JSON/日志里出现巨大 bytes
        result["preview_size"] = len(preview)
        result["_preview_bytes"] = preview
    return result


# ---------------------------------------------------------------------------
# 注册表 / 开始菜单 / 常见路径
# ---------------------------------------------------------------------------

def _command_exe(command_line: str) -> str:
    """从注册表 open command 里取出可执行文件路径。"""
    text = (command_line or "").strip()
    if not text:
        return ""
    try:
        parts = _split_windows_command(text)
        if parts:
            return parts[0]
    except Exception:
        pass
    if text.startswith('"'):
        end = text.find('"', 1)
        return text[1:end] if end > 1 else text
    return text.split(" ", 1)[0]


def _split_windows_command(command_line: str) -> list:
    """按 Windows 命令行规则切分（含引号）；失败退回 shlex。"""
    try:
        shell32 = ctypes.windll.shell32
        kernel32 = ctypes.windll.kernel32
        argc = ctypes.c_int(0)
        argv = shell32.CommandLineToArgvW(command_line, ctypes.byref(argc))
        if not argv:
            raise OSError("CommandLineToArgvW 失败")
        try:
            return [ctypes.wstring_at(argv[index]) for index in range(argc.value)]
        finally:
            kernel32.LocalFree(argv)
    except Exception:
        return shlex.split(command_line, posix=False)


def _registry_openers(extension: str) -> list:
    """查 HKCR/HKCU 文件关联，返回 registry 类型的 opener。"""
    if os.name != "nt":
        return []
    import winreg

    openers = []
    seen = set()
    candidates = []

    def read_open_command(prog_id: str):
        for hive in (winreg.HKEY_CLASSES_ROOT,):
            for subkey in (
                r"{0}\shell\open\command".format(prog_id),
                r"SystemFileAssociations\{0}\shell\open\command".format(extension),
            ):
                try:
                    with winreg.OpenKey(hive, subkey) as key:
                        value, _ = winreg.QueryValueEx(key, "")
                        if value:
                            return str(value), subkey
                except OSError:
                    continue
        return "", ""

    # 1) HKCR\.cr2 的默认 ProgID
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, extension) as key:
            try:
                prog_id, _ = winreg.QueryValueEx(key, "")
            except OSError:
                prog_id = ""
            if prog_id:
                candidates.append(str(prog_id))
            try:
                content_type, _ = winreg.QueryValueEx(key, "Content Type")
            except OSError:
                content_type = ""
    except OSError:
        content_type = ""
    # 2) HKCU 用户选择
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\{0}\UserChoice".format(extension),
        ) as key:
            user_choice, _ = winreg.QueryValueEx(key, "ProgId")
            if user_choice:
                candidates.append(str(user_choice))
    except OSError:
        pass
    # 3) SystemFileAssociations
    candidates.append("SystemFileAssociations\\" + extension)

    for prog_id in candidates:
        if not prog_id:
            continue
        command, subkey = read_open_command(prog_id)
        if not command:
            continue
        exe = _command_exe(command)
        if not exe or exe.lower() in seen:
            continue
        seen.add(exe.lower())
        name = os.path.splitext(exe)[0]
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog_id) as key:
                try:
                    name = winreg.QueryValueEx(key, "")[0] or name
                except OSError:
                    pass
        except (OSError, ImportError):
            pass
        openers.append({
            "name": str(name),
            "path": exe,
            "type": "registry",
            "open_command": command,
            "prog_id": prog_id,
        })
    return openers


def _startmenu_openers() -> list:
    """扫描开始菜单 .lnk，找出可能打开 RAW 的软件。"""
    if os.name != "nt":
        return []
    roots = []
    for env_name in ("ProgramData", "APPDATA"):
        base = os.environ.get(env_name)
        if base:
            roots.append(Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    roots = [root for root in roots if root.is_dir()]
    if not roots:
        return []
    script = (
        "$ErrorActionPreference='SilentlyContinue'; "
        "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false); "
        "$sh=New-Object -ComObject WScript.Shell; "
        "$items=@(); "
        "foreach($root in @('" + "','".join(str(root).rstrip('\\') for root in roots) + "')){ "
        "  Get-ChildItem -LiteralPath $root -Recurse -Filter *.lnk -ErrorAction SilentlyContinue | ForEach-Object { "
        "    $s=$sh.CreateShortcut($_.FullName); "
        "    if($s.TargetPath){ $items += [pscustomobject]@{ Name=$_.BaseName; Target=$s.TargetPath; Args=$s.Arguments } } } }; "
        "if($items){ ConvertTo-Json -InputObject @($items) -Depth 3 } else { '[]' }"
    )
    try:
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=15, creationflags=0x08000000 if os.name == "nt" else 0,
        )
    except (subprocess.TimeoutExpired, OSError):
        return []
    if completed.returncode != 0 or not completed.stdout.strip():
        return []
    try:
        data = json.loads(completed.stdout.strip())
    except json.JSONDecodeError:
        return []
    if isinstance(data, dict):
        data = [data]
    openers = []
    seen = set()
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("Name") or "")
        target = str(item.get("Target") or "")
        blobs = (name + " " + target).lower()
        if not any(keyword.lower() in blobs for keyword in _OPENER_KEYWORDS):
            continue
        if not target.lower().endswith(".exe"):
            continue
        exe_name = os.path.basename(target).lower()
        if exe_name in _EXCLUDED_EXE_NAMES:
            continue
        if any(token.lower() in name.lower() for token in _EXCLUDED_LNK_NAMES):
            continue
        key = target.lower()
        if key in seen:
            continue
        seen.add(key)
        openers.append({"name": name, "path": target, "type": "startmenu"})
    return openers


def _known_openers(extension: str) -> list:
    """常见安装路径探测（Photoshop / WPS / 相机厂商软件）。"""
    patterns = []
    program_files = [os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")]
    local_appdata = os.environ.get("LOCALAPPDATA") or ""
    for base in program_files:
        if not base:
            continue
        patterns.extend([
            os.path.join(base, "Adobe", "Adobe Photoshop*", "Photoshop.exe"),
            os.path.join(base, "Adobe", "Adobe Lightroom*", "Lightroom.exe"),
            os.path.join(base, "Adobe", "Adobe Bridge*", "Bridge.exe"),
            os.path.join(base, "Kingsoft", "WPS Office", "**", "wps.exe"),
            os.path.join(base, "ACDSee*", "ACDSee*.exe"),
        ])
    if local_appdata:
        patterns.append(os.path.join(local_appdata, "Kingsoft", "WPS Office", "*", "office6", "wps.exe"))
        patterns.append(os.path.join(local_appdata, "Microsoft", "WindowsApps", "Photos*", "*.exe"))
    openers = []
    seen = set()
    for pattern in patterns:
        for match in glob.glob(pattern, recursive=True):
            if not os.path.isfile(match):
                continue
            key = match.lower()
            if key in seen:
                continue
            seen.add(key)
            base_name = os.path.splitext(os.path.basename(match))[0]
            if "photoshop" in base_name.lower():
                name = "Adobe Photoshop"
            elif base_name.lower() == "wps":
                name = "WPS Office"
            elif "lightroom" in base_name.lower():
                name = "Adobe Lightroom"
            elif "bridge" in base_name.lower():
                name = "Adobe Bridge"
            else:
                name = base_name
            openers.append({"name": name, "path": match, "type": "known"})
    # Windows 自带「照片」：通过系统默认关联打开
    openers.append({
        "name": "Windows 默认看图/照片",
        "path": "",
        "type": "known",
        "open_command": "default",
        "description": "用系统默认关联程序打开（Windows 照片/看图工具）",
    })
    return openers


def _normalize_key(item: dict) -> str:
    path = str(item.get("path") or "").lower()
    if path:
        return path
    return "name:" + str(item.get("name") or "").lower()


def find_openers(path=None) -> dict:
    """返回本机可打开 RAW 的软件列表 + recommended。

    返回 {ok, extension, openers:[{name,path,type,open_command?}], recommended}
    """
    extension = ""
    if path is not None:
        extension = Path(str(path)).suffix.lower()
    if not extension:
        extension = ".cr2"
    openers = []
    for source in (
        _registry_openers(extension),
        _startmenu_openers(),
        _known_openers(extension),
    ):
        for item in source:
            item = dict(item)
            openers.append(item)
    # 去重（同路径只留第一份，registry 优先）
    deduped = []
    seen = set()
    for item in openers:
        key = _normalize_key(item)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)

    # 同一产品多版本（如 WPS 12.1.0.29161 / 12.1.0.29690）只保留版本较新的一个
    def _version_score(path_text):
        numbers = re.findall(r"\d+", str(path_text or ""))
        return tuple(int(number) for number in numbers)

    by_product = {}
    ordered = []
    for item in deduped:
        product = (
            str(item.get("name") or "").lower(),
            os.path.basename(str(item.get("path") or "")).lower(),
        )
        existing = by_product.get(product)
        if existing is None:
            by_product[product] = item
            ordered.append(item)
            continue
        if _version_score(item.get("path")) > _version_score(existing.get("path")):
            ordered[ordered.index(existing)] = item
            by_product[product] = item
    deduped = ordered

    # 推荐顺序：Photoshop > Lightroom/Bridge > 注册表关联 > 其它已知 > 系统默认
    def score(item):
        blob = (str(item.get("name") or "") + " " + str(item.get("path") or "")).lower()
        if "photoshop" in blob:
            return 0
        if "lightroom" in blob or "camera raw" in blob or "bridge" in blob:
            return 1
        if item.get("type") == "registry":
            return 2
        if item.get("type") == "startmenu" and ("wps" in blob or "photos" in blob or "照片" in blob):
            return 3
        if item.get("type") == "known" and item.get("open_command") == "default":
            return 9
        return 4

    deduped.sort(key=score)
    recommended = deduped[0] if deduped else None
    return {
        "ok": True,
        "extension": extension,
        "openers": deduped,
        "recommended": recommended,
        "count": len(deduped),
    }


# ---------------------------------------------------------------------------
# 打开
# ---------------------------------------------------------------------------

def _resolve_opener(raw_path: Path, opener) -> dict:
    """把 name / path / dict 解析成 opener 字典。"""
    if isinstance(opener, dict):
        return dict(opener)
    if opener is None or str(opener).strip() == "":
        info = find_openers(raw_path)
        if info.get("recommended"):
            return info["recommended"]
        raise ValueError("没有找到可以打开 RAW 的软件，请指定 --opener <程序名或路径>")
    text = str(opener).strip()
    # 直接给可执行文件路径
    candidate = Path(text)
    if candidate.exists() and candidate.is_file():
        return {"name": candidate.stem, "path": str(candidate), "type": "path"}
    info = find_openers(raw_path)
    needle = text.lower()
    exact = [item for item in info["openers"] if needle in str(item.get("name") or "").lower()]
    if not exact:
        exact = [item for item in info["openers"] if needle in str(item.get("path") or "").lower()]
    if exact:
        return exact[0]
    raise ValueError("没有找到名为「{0}」的软件。可用：{1}".format(
        text, "、".join(str(item.get("name")) for item in info["openers"][:10]) or "(无)"))


def open_with(path, opener=None, *, dry_run: bool = False) -> dict:
    """用指定软件打开 RAW 文件；dry_run=True 时只返回将执行的命令。"""
    raw_path = Path(str(path)).expanduser().resolve()
    if not raw_path.exists():
        return {"ok": False, "error": "文件不存在：{0}".format(raw_path), "dry_run": bool(dry_run)}
    try:
        resolved = _resolve_opener(raw_path, opener)
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "dry_run": bool(dry_run)}

    name = resolved.get("name") or resolved.get("path") or ""
    command_template = resolved.get("open_command")
    exe = str(resolved.get("path") or "")

    if command_template == "default" or (not exe and not command_template):
        command_display = ["<系统默认程序>", str(raw_path)]
        if dry_run:
            return {
                "ok": True, "dry_run": True, "opener": name, "command": command_display,
                "note": "将用系统默认关联程序打开（os.startfile）",
            }
        try:
            os.startfile(str(raw_path))  # noqa: S606 - 用户明确要求打开
            return {"ok": True, "dry_run": False, "opener": name, "command": command_display, "pid": None}
        except OSError as exc:
            return {"ok": False, "error": "用系统默认程序打开失败：{0}".format(exc), "dry_run": False}

    if command_template and command_template != "default":
        command = [part.replace("%1", str(raw_path)).replace("%L", str(raw_path))
                   for part in _split_windows_command(str(command_template))]
        if not command:
            return {"ok": False, "error": "软件关联命令为空，无法打开：{0}".format(name), "dry_run": bool(dry_run)}
    else:
        command = [exe, str(raw_path)]

    executable = command[0]
    if not os.path.isfile(executable):
        return {
            "ok": False,
            "error": "找不到程序：{0}（软件可能已卸载，请重新运行 find-openers 或指定 --opener 路径）".format(executable),
            "dry_run": bool(dry_run),
        }
    if dry_run:
        return {"ok": True, "dry_run": True, "opener": name, "command": command}
    try:
        flags = 0
        process = subprocess.Popen(command, close_fds=True, creationflags=flags)
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": "启动「{0}」失败：{1}".format(name, exc), "dry_run": False}
    return {
        "ok": True,
        "dry_run": False,
        "opener": name,
        "pid": process.pid,
        "command": command,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _print_json(data: dict) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _cmd_inspect(args) -> int:
    result = inspect_raw_file(args.raw, out=args.out)
    preview_bytes = result.pop("_preview_bytes", None)
    if args.out and preview_bytes:
        result["preview_path"] = args.out
    if args.json:
        result.pop("preview_png", None)
        _print_json(result)
    else:
        lines = [
            "RAW 识别：{0}".format(result.get("format")),
            "大小：{0} 字节，是否 RAW：{1}".format(result.get("size"), "是" if result.get("is_raw") else "否"),
            "解析方式：{0}".format(result.get("method")),
        ]
        if result.get("camera"):
            lines.append("相机：{0}".format(result["camera"]))
        if result.get("width") and result.get("height"):
            lines.append("尺寸：{0} × {1}".format(result["width"], result["height"]))
        if preview_bytes:
            lines.append("预览：已生成 PNG（{0} 字节）".format(len(preview_bytes)))
            if args.out:
                lines.append("已保存：{0}".format(args.out))
        if result.get("warning"):
            lines.append("提示：" + str(result["warning"]))
        print("\n".join(lines))
    return 0 if result.get("ok") else 1


def _cmd_find_openers(args) -> int:
    data = find_openers(args.raw)
    if args.json:
        _print_json(data)
    else:
        print("可打开 {0} 的软件（{1} 个）：".format(args.raw, data["count"]))
        for index, item in enumerate(data["openers"], 1):
            marker = " ★推荐" if data.get("recommended") and item is data["recommended"] else ""
            print("  {0}. {1}{2}  [{3}]  {4}".format(index, item.get("name"), marker, item.get("type"), item.get("path") or ""))
        if data.get("recommended"):
            print("\n推荐：{0}".format(data["recommended"].get("name")))
    return 0


def _cmd_open(args) -> int:
    result = open_with(args.raw, args.opener, dry_run=args.dry_run)
    if args.json:
        _print_json(result)
    else:
        if not result.get("ok"):
            print("打开失败：" + str(result.get("error")))
            return 1
        if result.get("dry_run"):
            print("DRY-RUN（未真正启动）：")
            print("  软件：" + str(result.get("opener")))
            print("  命令：" + " ".join(str(part) for part in result.get("command") or []))
        else:
            print("已启动 {0} 打开文件（PID {1}）。".format(result.get("opener"), result.get("pid")))
    return 0 if result.get("ok") else 1


def main(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="VV-Agent RAW 相机图片支持（离线）")
    subparsers = parser.add_subparsers(dest="command", required=True)

    inspect_parser = subparsers.add_parser("inspect", help="识别 RAW 并生成 PNG 预览")
    inspect_parser.add_argument("raw")
    inspect_parser.add_argument("--out", help="把预览 PNG 写到这个路径")
    inspect_parser.add_argument("--json", action="store_true")
    inspect_parser.set_defaults(func=_cmd_inspect)

    find_parser = subparsers.add_parser("find-openers", help="列出可打开 RAW 的软件")
    find_parser.add_argument("raw")
    find_parser.add_argument("--json", action="store_true")
    find_parser.set_defaults(func=_cmd_find_openers)

    open_parser = subparsers.add_parser("open", help="用指定软件打开 RAW")
    open_parser.add_argument("raw")
    open_parser.add_argument("--opener", help="软件名称（Photoshop/WPS/…）或可执行文件路径")
    open_parser.add_argument("--dry-run", action="store_true", help="只打印命令，不真正启动")
    open_parser.add_argument("--json", action="store_true")
    open_parser.set_defaults(func=_cmd_open)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
