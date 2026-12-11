#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""VV-Agent v3.5 · 文件访问 / 权限 / 数据·文件夹·诊断直连

只读浏览用户文件（三档权限都可读）；写操作（整理 apply）按 permissions.file_mode：
  view       仅可查看，禁止任何写（organize apply 返回中文 403）
  workspace  只允许修改 VV-Agent 包内 / outbox / memory / agent-workspace（默认）
  full       完全电脑权限（可整理任意用户文件夹）

由 app/server.py 调用；所有路径用 pathlib 解析并拒绝 `..` 穿越。
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

VERSION = "1.0.0"

BASE = None
CONFIG = {}
LOG = None

MAX_TEXT_CHARS = 200000
MAX_RAW_BYTES = 30 * 1024 * 1024
MAX_LIST_LIMIT = 2000

MODE_INFO = {
    "view": "仅可查看：浏览/读取文件，禁止整理、改写等写操作",
    "workspace": "工作区权限：只能修改 VV-Agent 包内、outbox、memory、agent-workspace",
    "full": "完全电脑权限：可整理任意用户文件夹（仍不删除文件）",
}

TEXT_EXTS = {".txt", ".md", ".csv", ".tsv", ".py", ".json", ".log", ".xml", ".yaml",
             ".yml", ".ini", ".cfg", ".conf", ".html", ".htm", ".js", ".css", ".bat",
             ".ps1", ".sh", ".sql", ".c", ".cpp", ".h", ".java", ".go", ".rs"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff"}
PDF_EXTS = {".pdf"}
XLSX_EXTS = {".xlsx", ".xlsm", ".xls"}
PCRD_EXTS = {".pcrd"}

SKIP_NAMES = {
    "$recycle.bin", "system volume information", "windows", "program files",
    "program files (x86)", "programdata", "appdata", "node_modules", ".git",
    "__pycache__", ".venv", "venv", "desktop.ini",
}

_PATH_RE = re.compile(r'["“]([A-Za-z]:[\\/][^"”]+)["”]')
_WIN_PATH_RE = re.compile(r'([A-Za-z]:[\\/][^，。！？!?；;\n\r]+)')
_DESKTOP_ALIASES = ("桌面", "desktop")
_DOWNLOAD_ALIASES = ("下载", "downloads")
_DOC_ALIASES = ("文档", "documents")


class FilesApiError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = int(status)


# ---------------------------------------------------------------------------
# 初始化 / 基础
# ---------------------------------------------------------------------------

def configure(base, config=None, log_func=None):
    global BASE, CONFIG, LOG
    BASE = Path(base).resolve()
    CONFIG = dict(config or {})
    LOG = log_func
    return True


def _ensure_init():
    if BASE is None:
        raise FilesApiError("文件模块未初始化", 500)


def _log(msg):
    try:
        if callable(LOG):
            LOG(msg)
    except Exception:
        pass


def _prefs_path() -> Path:
    return BASE / "preferences.json"


def _load_prefs() -> dict:
    try:
        path = _prefs_path()
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _save_prefs(data: dict):
    path = _prefs_path()
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def get_file_mode() -> str:
    try:
        mode = str(((_load_prefs().get("permissions") or {}).get("file_mode") or "workspace")).strip()
    except Exception:
        mode = "workspace"
    return mode if mode in MODE_INFO else "workspace"


def modes_info() -> dict:
    return {
        "file_mode": get_file_mode(),
        "modes": dict(MODE_INFO),
        "options": [{"value": key, "label": key, "description": desc}
                    for key, desc in MODE_INFO.items()],
    }


def set_file_mode(mode) -> dict:
    value = str(mode or "").strip().lower()
    if value not in MODE_INFO:
        raise FilesApiError("file_mode 必须是 view / workspace / full 之一", 400)
    data = _load_prefs()
    permissions = data.get("permissions")
    if not isinstance(permissions, dict):
        permissions = {}
    permissions["file_mode"] = value
    data["permissions"] = permissions
    try:
        _save_prefs(data)
    except Exception as exc:
        raise FilesApiError("保存权限设置失败：{}".format(exc), 500)
    return modes_info()


def check_write(path) -> tuple:
    """返回 (allowed, reason)。view 全拒绝；workspace 仅包内；full 不限。"""
    _ensure_init()
    mode = get_file_mode()
    if mode == "view":
        return False, "当前权限为「仅可查看」（view），已拒绝写操作；请到设置里切换到工作区或完全权限。"
    if mode == "full":
        return True, ""
    try:
        resolved = Path(str(path)).expanduser().resolve()
        resolved.relative_to(BASE.resolve())
        return True, ""
    except Exception:
        return False, ("当前权限为「工作区」（workspace），只能修改 VV-Agent 包内、"
                       "outbox、memory、agent-workspace；已拒绝：{}".format(path))


def _desktop() -> Path:
    candidates = [Path.home() / "Desktop", Path.home() / "桌面"]
    one = os.environ.get("OneDrive")
    if one:
        candidates += [Path(one) / "Desktop", Path(one) / "桌面"]
    for path in candidates:
        try:
            if path.is_dir():
                return path
        except OSError:
            continue
    return Path.home()


def _clean_raw_path(value) -> str:
    text = str(value or "").strip().strip('"').strip("'")
    if not text:
        return ""
    parts = re.split(r"[\\/]+", text)
    if any(part == ".." for part in parts):
        raise FilesApiError("路径不能包含 ..（拒绝路径穿越）", 400)
    return text


def _alias_root(raw: str):
    key = str(raw or "").strip().replace("\\", "/").strip("/").lower()
    if key in ("desktop", "桌面"):
        return _desktop().resolve()
    if key in ("downloads", "download", "下载"):
        for name in ("Downloads", "下载"):
            path = Path.home() / name
            if path.is_dir():
                return path.resolve()
    if key in ("documents", "document", "文档"):
        for name in ("Documents", "文档"):
            path = Path.home() / name
            if path.is_dir():
                return path.resolve()
    if key in ("project", "项目"):
        return BASE.resolve()
    if key in ("outbox", "输出", "outputs"):
        return (BASE / "outbox").resolve()
    if key in ("memory", "记忆"):
        return (BASE / "memory").resolve()
    if key in ("agent-workspace", "workspace", "工作区"):
        return (BASE / "agent-workspace").resolve()
    if key in ("package", "base", "包"):
        return BASE.resolve()
    return None


def resolve_path(value, default_desktop=False) -> Path:
    _ensure_init()
    raw = _clean_raw_path(value)
    if not raw:
        if default_desktop:
            return _desktop().resolve()
        raise FilesApiError("path 不能为空", 400)
    alias = _alias_root(raw)
    if alias is not None:
        return alias
    expanded = Path(raw).expanduser()
    if not expanded.is_absolute():
        first = raw.replace("\\", "/").split("/")[0].lower()
        package_relative = {"memory", "outbox", "agent-workspace", "app", "tools",
                            "docs", "runtime", "models", "train", "skills"}
        if first in package_relative:
            expanded = BASE / expanded
        else:
            expanded = _desktop() / expanded
    try:
        return expanded.resolve()
    except OSError as exc:
        raise FilesApiError("路径解析失败：{}".format(exc), 400)


def _is_hidden_or_reparse(path: Path) -> bool:
    try:
        name = path.name
        if name.startswith("."):
            return True
        if name.lower() in SKIP_NAMES:
            return True
        stat = path.lstat()
        attrs = getattr(stat, "st_file_attributes", 0)
        if attrs & 0x2 or attrs & 0x4:  # HIDDEN / SYSTEM
            return True
        if attrs & 0x400:  # REPARSE_POINT（junction/symlink）
            return True
        return path.is_symlink()
    except OSError:
        return True


def _entry(path: Path, depth: int) -> dict:
    try:
        stat = path.stat()
        size = int(stat.st_size) if path.is_file() else 0
        mtime = datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds")
    except OSError:
        size = 0
        mtime = ""
    ext = path.suffix.lower().lstrip(".")
    return {"name": path.name, "path": str(path), "is_dir": path.is_dir(),
            "size": size, "mtime": mtime, "ext": ext, "depth": depth}


def list_files(path="", depth=1, limit=800) -> dict:
    _ensure_init()
    root = resolve_path(path, default_desktop=True)
    if not root.is_dir():
        raise FilesApiError("目录不存在或不是文件夹：{}".format(root), 404)
    try:
        depth = max(1, min(3, int(depth)))
    except (TypeError, ValueError):
        depth = 1
    try:
        limit = max(1, min(MAX_LIST_LIMIT, int(limit)))
    except (TypeError, ValueError):
        limit = 800
    entries = []
    truncated = False
    stack = [(root, 1)]
    while stack:
        folder, level = stack.pop()
        try:
            children = sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError:
            continue
        for child in children:
            if _is_hidden_or_reparse(child):
                continue
            try:
                is_dir = child.is_dir()
            except OSError:
                continue
            entries.append(_entry(child, level))
            if len(entries) > limit:
                truncated = True
                break
            if is_dir and level < depth:
                stack.append((child, level + 1))
        if truncated:
            break
    entries = entries[:limit]
    return {"ok": True, "path": str(root), "entries": entries,
            "count": len(entries), "truncated": truncated,
            "depth": depth, "limit": limit}


def _vendor_path():
    vendor = BASE / "app" / "vendor"
    if vendor.is_dir():
        sp = str(vendor)
        if sp not in sys.path:
            sys.path.insert(0, sp)
    return vendor


def _read_text(path: Path) -> tuple:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise FilesApiError("读取文件失败：{}".format(exc), 400)
    text = ""
    for encoding in ("utf-8-sig", "utf-8", "gbk", "gb18030"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if not text:
        text = raw.decode("utf-8", "replace")
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    truncated = len(text) > MAX_TEXT_CHARS
    return text[:MAX_TEXT_CHARS], truncated


def _read_pdf(path: Path, max_pages=20) -> tuple:
    _vendor_path()
    try:
        import pypdf  # type: ignore
    except Exception as exc:
        raise FilesApiError("PDF 组件缺失（app/vendor/pypdf）：{}".format(exc), 501)
    try:
        reader = pypdf.PdfReader(str(path))
    except Exception as exc:
        raise FilesApiError("PDF 解析失败：{}".format(exc), 400)
    pages = list(reader.pages)
    chunks = []
    for page in pages[:max_pages]:
        try:
            chunks.append(page.extract_text() or "")
        except Exception:
            chunks.append("")
    text = "\n\n".join(chunk.strip() for chunk in chunks if chunk.strip())
    truncated = len(pages) > max_pages or len(text) > MAX_TEXT_CHARS
    return text[:MAX_TEXT_CHARS], truncated, len(pages)


def _import_data_analysis():
    app = str(BASE / "app")
    if app not in sys.path:
        sys.path.insert(0, app)
    try:
        import data_analysis  # type: ignore
        return data_analysis
    except Exception as exc:
        _log("data_analysis 不可用：{}".format(exc))
        return None


def _import_pcrd():
    app = str(BASE / "app")
    if app not in sys.path:
        sys.path.insert(0, app)
    try:
        import pcrd  # type: ignore
        return pcrd
    except Exception as exc:
        _log("pcrd 不可用：{}".format(exc))
        return None


def _import_diagnostics():
    app = str(BASE / "app")
    if app not in sys.path:
        sys.path.insert(0, app)
    try:
        import diagnostics  # type: ignore
        return diagnostics
    except Exception as exc:
        _log("diagnostics 不可用：{}".format(exc))
        return None


def _summary_text(summary: dict) -> str:
    lines = []
    for sheet in summary.get("sheets") or []:
        lines.append("表「{}」：{} 行 × {} 列".format(
            sheet.get("name"), sheet.get("total_rows"), len(sheet.get("columns") or [])))
        columns = sheet.get("columns") or []
        if columns:
            lines.append("  列：" + "、".join(str(item) for item in columns[:20]))
        numeric = sheet.get("numeric") or {}
        for column, stats in list(numeric.items())[:6]:
            lines.append("  - {}：n={}，均值={}，中位数={}，min={}，max={}".format(
                column, stats.get("count"), stats.get("mean"), stats.get("median"),
                stats.get("min"), stats.get("max")))
        for row in (sheet.get("preview") or [])[:5]:
            lines.append("  预览：" + " | ".join(
                "{}={}".format(key, value) for key, value in list(row.items())[:8]))
    for warning in summary.get("warnings") or []:
        lines.append("提示：" + str(warning))
    return "\n".join(lines)


def _read_xlsx(path: Path) -> tuple:
    data_analysis = _import_data_analysis()
    if data_analysis is None:
        raise FilesApiError("Excel 解析模块缺失（app/data_analysis.py）", 501)
    try:
        summary = data_analysis.summarize_table(path)
    except Exception as exc:
        raise FilesApiError("读取 Excel 失败：{}".format(exc), 400)
    text = _summary_text(summary)
    truncated = len(text) > MAX_TEXT_CHARS
    return text[:MAX_TEXT_CHARS], truncated, summary


def _pcrd_inspect(path: Path) -> dict:
    pcrd = _import_pcrd()
    if pcrd is None:
        raise FilesApiError("PCRD 识别模块缺失（app/pcrd.py）", 501)
    func = getattr(pcrd, "inspect_pcrd", None) or getattr(pcrd, "inspect", None)
    if not callable(func):
        raise FilesApiError("pcrd 模块缺少 inspect_pcrd()", 501)
    try:
        return func(path)
    except Exception as exc:
        raise FilesApiError("读取 PCRD 失败：{}".format(exc), 400)


def _pcrd_text(info: dict) -> str:
    lines = ["【PCRD 文件】{}".format(info.get("file_name") or info.get("path") or "")]
    if info.get("message"):
        lines.append(str(info["message"]))
    candidates = info.get("candidates") or []
    if candidates:
        lines.append("同目录可分析的导出文件：")
        for item in candidates[:8]:
            if isinstance(item, dict):
                lines.append("  - {}（相似度 {}）".format(item.get("path"), item.get("score")))
    return "\n".join(lines)


def read_file(path) -> dict:
    _ensure_init()
    target = resolve_path(path)
    if not target.is_file():
        raise FilesApiError("文件不存在：{}".format(target), 404)
    ext = target.suffix.lower()
    if ext in IMAGE_EXTS:
        return {"ok": True, "kind": "image", "path": str(target), "chars": 0,
                "preview": "图片文件，可用 /api/files/raw?path= 预览",
                "is_image": True}
    if ext in TEXT_EXTS:
        text, truncated = _read_text(target)
        return {"ok": True, "kind": "text", "path": str(target), "chars": len(text),
                "preview": text[:500], "text": text, "truncated": truncated}
    if ext in PDF_EXTS:
        text, truncated, pages = _read_pdf(target)
        return {"ok": True, "kind": "pdf", "path": str(target), "chars": len(text),
                "preview": text[:500], "text": text, "truncated": truncated,
                "pages": pages}
    if ext in XLSX_EXTS:
        text, truncated, summary = _read_xlsx(target)
        preview_rows = []
        for sheet in summary.get("sheets") or []:
            rows = sheet.get("preview") or []
            if rows:
                preview_rows = rows[:200]
                break
        return {"ok": True, "kind": "xlsx", "path": str(target), "chars": len(text),
                "preview": preview_rows if preview_rows else text[:500],
                "preview_text": text[:500],
                "text": text, "truncated": truncated,
                "sheets": len(summary.get("sheets") or [])}
    if ext in PCRD_EXTS:
        info = _pcrd_inspect(target)
        text = _pcrd_text(info)
        return {"ok": True, "kind": "pcrd", "path": str(target), "chars": len(text),
                "preview": text[:500], "text": text,
                "encrypted": bool(info.get("encrypted")),
                "suggested_file": info.get("suggested_file") or "",
                "inspect": info}
    raise FilesApiError("暂不支持读取这种文件：{}（支持 txt/md/csv/pdf/xlsx/pcrd/图片）".format(
        ext or "无扩展名"), 400)


def _mime_for(path: Path) -> str:
    ext = path.suffix.lower()
    custom = {
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12",
        ".tif": "image/tiff", ".tiff": "image/tiff",
        ".pcrd": "application/octet-stream",
    }
    if ext in custom:
        return custom[ext]
    mime, _ = mimetypes.guess_type(str(path))
    return mime or "application/octet-stream"


def raw_file(path) -> tuple:
    target = resolve_path(path)
    if not target.is_file():
        raise FilesApiError("文件不存在：{}".format(target), 404)
    try:
        size = target.stat().st_size
    except OSError as exc:
        raise FilesApiError("读取文件信息失败：{}".format(exc), 400)
    if size > MAX_RAW_BYTES:
        raise FilesApiError("文件超过 30MB 限制（{:.1f}MB），已拒绝预览".format(
            size / 1024.0 / 1024.0), 413)
    try:
        data = target.read_bytes()
    except OSError as exc:
        raise FilesApiError("读取文件失败：{}".format(exc), 400)
    return data, _mime_for(target), target.name


# ---------------------------------------------------------------------------
# 聊天意图
# ---------------------------------------------------------------------------

def _find_desktop_dir(keyword: str):
    desktop = _desktop()
    matches = []
    try:
        for child in desktop.iterdir():
            if child.is_dir() and not child.name.startswith("."):
                if keyword.lower() in child.name.lower():
                    matches.append(child)
    except OSError:
        pass
    if not matches:
        return None
    keyword_lower = keyword.lower()
    matches.sort(key=lambda p: (0 if p.name.lower().startswith(keyword_lower) else 1,
                                -(p.stat().st_mtime if p.exists() else 0)))
    return matches[0]


def _extract_candidate_paths(text: str) -> list:
    candidates = []
    for match in _PATH_RE.finditer(text):
        candidates.append(match.group(1).strip())
    for match in _WIN_PATH_RE.finditer(text):
        candidates.append(match.group(1).strip())
    cleaned = []
    suffixes = ("文件夹", "目录", "里的文件", "里有什么", "内容", "的文件", "文件", "中", "下")
    for raw in candidates:
        item = raw.strip().strip('"').rstrip("。，；;!！?？ ")
        for suffix in suffixes:
            if item.endswith(suffix) and len(item) > len(suffix):
                item = item[:-len(suffix)].rstrip()
                break
        if item and item not in cleaned:
            cleaned.append(item)
    return cleaned


def _user_roots() -> list:
    roots = [_desktop()]
    for name in ("Downloads", "下载", "Documents", "文档"):
        path = Path.home() / name
        if path.is_dir() and path not in roots:
            roots.append(path)
    return roots


def _scan_named_folders(text: str):
    """扫描 Desktop/Downloads/Documents 一层子目录，返回消息中出现的最长目录名。"""
    message = str(text or "")
    if not message:
        return None
    candidates = []
    for root in _user_roots():
        try:
            for child in root.iterdir():
                try:
                    if not child.is_dir() or child.name.startswith("."):
                        continue
                except OSError:
                    continue
                name = child.name.strip()
                if len(name) >= 2 and name not in (
                        "Desktop", "Downloads", "Documents", "桌面", "下载", "文档",
                        "新建文件夹", "文件夹"):
                    candidates.append((name, child))
        except OSError:
            continue
    # 「名字叫 X / 文件夹是 X」里的目录名也纳入匹配
    for match in re.finditer(r"(?:名字叫|名字是|文件夹叫|文件夹是|叫)\s*([^\s，。！？!?；;]{2,50})",
                             message):
        name = match.group(1).strip().rstrip("。，,;；")
        if name.endswith("文件夹"):
            name = name[:-3].strip()
        if len(name) >= 2:
            for root in _user_roots():
                candidate = root / name
                if candidate.is_dir():
                    candidates.append((name, candidate))
    best = None
    best_len = 0
    for name, path in candidates:
        if name in message and len(name) > best_len:
            best = path
            best_len = len(name)
    if best is not None:
        try:
            return best.resolve()
        except OSError:
            return best
    return None


def _resolve_from_text(text: str, default: str = ""):
    for raw in _extract_candidate_paths(text):
        base_text = str(raw).strip().rstrip("。，；;!！?？ ")
        for end in range(len(base_text), 2, -1):
            candidate_text = base_text[:end].rstrip(" .，,;；:：")
            if not candidate_text or candidate_text.endswith(("\\", "/")):
                continue
            try:
                path = Path(candidate_text).expanduser()
                if not path.is_absolute():
                    path = _desktop() / path
                if path.exists():
                    return path.resolve()
            except OSError:
                continue
    # v3.6.3：先按「用户桌面/下载/文档里的子目录名」匹配，避免把桌面整个列出
    named = _scan_named_folders(text)
    if named is not None:
        return named
    # 特定关键词优先于泛化别名（例如「桌面四级文件夹」应找桌面的四级目录）
    if default == "四级" and "四级" in text:
        found = _find_desktop_dir("四级")
        if found:
            return found.resolve()
    if default == "qPCR" and ("qpcr" in text.lower() or "pcr" in text.lower()):
        found = _find_desktop_dir("qPCR")
        if found:
            return found.resolve()
    # 别名
    if any(alias in text.lower() for alias in _DESKTOP_ALIASES) or "桌面" in text:
        return _desktop().resolve()
    if "下载" in text:
        for name in ("Downloads", "下载"):
            path = Path.home() / name
            if path.is_dir():
                return path.resolve()
    if "文档" in text:
        for name in ("Documents", "文档"):
            path = Path.home() / name
            if path.is_dir():
                return path.resolve()
    if default == "qPCR":
        found = _find_desktop_dir("qPCR")
        if found:
            return found.resolve()
    if default == "四级":
        found = _find_desktop_dir("四级")
        if found:
            return found.resolve()
    return None


def _fmt_size(size: int) -> str:
    try:
        value = float(size)
    except (TypeError, ValueError):
        return "-"
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return "{:.1f}{}".format(value, unit) if unit != "B" else "{}B".format(int(value))
        value /= 1024.0
    return "{:.1f}GB".format(value)


def _folder_tree_reply(root: Path) -> str:
    result = list_files(str(root), depth=2, limit=800)
    entries = result.get("entries") or []
    lines = ["目录结构：{}（共 {} 项{}）".format(
        root, result.get("count", 0), "，已截断" if result.get("truncated") else "")]
    shown = 0
    for item in entries:
        if shown >= 60:
            lines.append("……（仅显示前 60 项，完整列表可用 /api/files/list）")
            break
        indent = "  " * max(0, int(item.get("depth") or 1) - 1)
        name = item.get("name") or ""
        if item.get("is_dir"):
            lines.append("{}- {}/".format(indent, name))
        else:
            lines.append("{}- {}（{}）".format(indent, name, _fmt_size(item.get("size") or 0)))
        shown += 1
    if not entries:
        lines.append("（文件夹为空，或只有隐藏/系统文件）")
    return "\n".join(lines)


def find_named_folder(message):
    """在 Desktop/Downloads/Documents 一层子目录里按消息中的目录名匹配。"""
    return _scan_named_folders(str(message or ""))


def folder_tree_text(path) -> str:
    target = resolve_path(path, default_desktop=False)
    if not target.is_dir():
        raise FilesApiError("不是文件夹：{}".format(target), 400)
    return _folder_tree_reply(target)


def correction_result(message, guard=None):
    """纠错里提到文件夹/文件时，直接给出正确的目录结构或分析结果。"""
    text = str(message or "")
    target = find_named_folder(text)
    if target is None:
        for raw in _extract_candidate_paths(text):
            try:
                candidate = Path(str(raw)).expanduser()
                if not candidate.is_absolute():
                    candidate = _desktop() / candidate
                if candidate.exists():
                    target = candidate.resolve()
                    break
            except OSError:
                continue
    if target is None:
        return None
    reason = _guard_denied(guard, target)
    if reason:
        return {"ok": False, "kind": "permission", "reply": reason, "path": str(target)}
    if target.is_dir():
        return {"ok": True, "kind": "folder", "path": str(target),
                "reply": _folder_tree_reply(target)}
    ext = target.suffix.lower()
    if ext in XLSX_EXTS or ext in (".csv", ".tsv", ".txt"):
        return {"ok": True, "kind": "analysis", "path": str(target),
                "reply": _analysis_reply(target, text, guard)}
    try:
        info = read_file(str(target))
    except FilesApiError as exc:
        return {"ok": False, "kind": "correction", "reply": str(exc), "path": str(target)}
    preview = str(info.get("text") or info.get("preview") or "")
    return {"ok": True, "kind": str(info.get("kind") or "file"), "path": str(target),
            "reply": "已重新读取 {}：\n{}".format(target.name, preview[:2000])}


def _latest_files(root: Path, suffixes: tuple, limit=200):
    files = []
    try:
        for path in root.rglob("*"):
            try:
                if not path.is_file() or path.name.startswith("~$"):
                    continue
                if path.suffix.lower() in suffixes:
                    files.append(path)
                    if len(files) >= limit:
                        break
            except OSError:
                continue
    except OSError:
        pass
    files.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
    return files


def _charts_markers(charts) -> list:
    lines = []
    for item in charts or []:
        try:
            path = Path(str(item))
            if not path.is_absolute():
                path = (BASE / path).resolve()
            lines.append("【图片已生成】{}".format(path))
        except Exception:
            continue
    return lines


def _analysis_reply(target, message: str, guard=None) -> str:
    reason = _guard_denied(guard, target)
    if reason:
        return reason
    data_analysis = _import_data_analysis()
    if data_analysis is None:
        return "数据分析模块暂不可用（app/data_analysis.py 缺失）。"
    out_dir = (BASE / "outbox" / "charts")
    if target.is_file():
        result = data_analysis.analyze_file(str(target), out_dir=str(out_dir))
        if not result.get("ok"):
            return "数据分析失败：{}".format(result.get("report_text") or result.get("type"))
        lines = [str(result.get("report_text") or "分析完成")]
        lines.extend(_charts_markers(result.get("charts")))
        return "\n".join(lines)
    # 目录：找最新 xlsx / pcrd
    xlsx_files = _latest_files(target, tuple(XLSX_EXTS))
    pcrd_files = _latest_files(target, tuple(PCRD_EXTS))
    parts = ["分析文件夹：{}".format(target)]
    if pcrd_files:
        info = _pcrd_inspect(pcrd_files[0])
        parts.append(_pcrd_text(info))
        suggested = info.get("suggested_file")
        if suggested and Path(str(suggested)).is_file():
            if not xlsx_files:
                xlsx_files = [Path(str(suggested))]
    if xlsx_files:
        result = data_analysis.analyze_file(str(xlsx_files[0]), out_dir=str(out_dir))
        if result.get("ok"):
            parts.append(str(result.get("report_text") or ""))
            parts.extend(_charts_markers(result.get("charts")))
        else:
            parts.append("分析 {} 失败：{}".format(xlsx_files[0].name,
                                                  result.get("report_text") or "未知错误"))
    if not pcrd_files and not xlsx_files:
        parts.append("没有找到可分析的 .xlsx / .pcrd 文件（已递归查找）。")
    return "\n".join(parts)


def _pcrd_reply(path: Path, message: str, guard=None) -> str:
    reason = _guard_denied(guard, path)
    if reason:
        return reason
    info = _pcrd_inspect(path)
    parts = [_pcrd_text(info)]
    suggested = info.get("suggested_file")
    if suggested and Path(str(suggested)).is_file():
        suggested_reason = _guard_denied(guard, suggested)
        if suggested_reason:
            parts.append("同目录 Excel 未授权，跳过分析：{}".format(suggested_reason))
            return "\n".join(parts)
        parts.append("已找到同目录导出的 Excel，继续分析：")
        data_analysis = _import_data_analysis()
        if data_analysis is not None:
            result = data_analysis.analyze_file(str(suggested),
                                                out_dir=str(BASE / "outbox" / "charts"))
            if result.get("ok"):
                parts.append(str(result.get("report_text") or ""))
                parts.extend(_charts_markers(result.get("charts")))
            else:
                parts.append("Excel 分析失败：{}".format(result.get("report_text") or ""))
        else:
            parts.append("数据分析模块暂不可用，无法读取该 Excel。")
    return "\n".join(parts)


def _run_random_exam(message: str, guard=None) -> dict:
    count_match = re.search(r"(\d+)\s*(套|份|个)", message)
    try:
        count = int(count_match.group(1)) if count_match else 2
    except (TypeError, ValueError):
        count = 2
    count = max(1, min(10, count))
    folder = _resolve_from_text(message, default="四级")
    if folder is None:
        folder = _find_desktop_dir("四级")
    if folder is None:
        return {"ok": False, "reply": "没有找到四级真题文件夹。请告诉我文件夹路径，或把文件夹放在桌面并包含「四级」。"}
    if not folder.is_dir():
        return {"ok": False, "reply": "文件夹不存在：{}".format(folder)}
    reason = _guard_denied(guard, folder)
    if reason:
        return {"ok": False, "kind": "permission", "reply": reason}
    out_dir = (BASE / "outbox" / "exam").resolve()
    tool = BASE / "tools" / "random_exam_picker.py"
    if not tool.is_file():
        return {"ok": False, "reply": "抽题工具缺失：{}".format(tool)}
    cmd = [sys.executable, str(tool), "--folder", str(folder),
           "--count", str(count), "--out", str(out_dir)]
    _log("random_exam: {}".format(" ".join(cmd)))
    try:
        proc = subprocess.run(cmd, cwd=str(BASE), capture_output=True, timeout=600,
                              text=True, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return {"ok": False, "reply": "抽题超时（600 秒），请缩小文件夹或减少套数。"}
    except Exception as exc:
        return {"ok": False, "reply": "抽题工具启动失败：{}".format(exc)}
    output = (proc.stdout or "").strip()
    payload = None
    for line in reversed(output.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                payload = json.loads(line)
                break
            except Exception:
                continue
    if not payload:
        detail = (proc.stderr or output or "").strip()[-800:]
        return {"ok": False, "reply": "抽题失败（工具未返回 JSON）：{}".format(detail or "未知错误")}
    if not payload.get("ok"):
        return {"ok": False, "reply": "抽题失败：{}".format(payload.get("error") or "未知错误")}
    lines = ["已从「{}」随机抽取 {} 套真题（答案与考题分开）：".format(folder.name, count),
             "- 考题 PDF：{}（{} 页）".format(payload.get("exam_pdf"), payload.get("exam_pages")),
             "- 答案 PDF：{}（{} 页）".format(payload.get("answers_pdf"), payload.get("answer_pages"))]
    if payload.get("exam_pdf"):
        lines.append("【文件已生成】{}".format(payload["exam_pdf"]))
    if payload.get("answers_pdf"):
        lines.append("【文件已生成】{}".format(payload["answers_pdf"]))
    return {"ok": True, "reply": "\n".join(lines), "exam_pdf": payload.get("exam_pdf", ""),
            "answers_pdf": payload.get("answers_pdf", ""),
            "file": payload.get("exam_pdf") or payload.get("answers_pdf") or ""}


def _diagnostics_reply(message: str, guard=None) -> dict:
    reason = _guard_denied(guard, None)
    if reason:
        return {"ok": False, "kind": "permission", "reply": reason}
    diagnostics = _import_diagnostics()
    if diagnostics is None:
        return {"ok": False, "reply": "诊断模块暂不可用（app/diagnostics.py 尚未就绪）。"}
    known = ["WPS", "Office", "Word", "Excel", "PowerPoint", "QQ", "微信", "WeChat",
             "Chrome", "Edge", "浏览器", "Photoshop", "Prism", "Origin", "Fiji"]
    name = next((item for item in known if item.lower() in message.lower()), "")
    if not name:
        match = re.search(r"([A-Za-z][\w .-]{1,20}|[\u4e00-\u9fff]{2,10})\s*"
                          r"(为什么|打不开|不能用|闪退|崩溃|报错|无法启动)", message)
        if match:
            name = match.group(1).strip()
    if not name:
        name = "WPS" if "wps" in message.lower() else ""
    if not name:
        return {"ok": False, "reply": "请告诉我是哪个软件（例如：WPS 为什么打不开）。"}
    try:
        report = diagnostics.diagnose_app(name)
    except Exception as exc:
        return {"ok": False, "reply": "诊断 {} 失败：{}".format(name, exc)}
    if isinstance(report, dict):
        text = (report.get("report_text") or report.get("message") or report.get("report")
                or report.get("summary"))
        if not text:
            text = json.dumps(report, ensure_ascii=False, indent=2)[:4000]
    else:
        text = str(report)
    return {"ok": True, "reply": str(text)}


def _guard_denied(guard, path):
    if not callable(guard):
        return ""
    try:
        allowed, reason = guard(path)
    except Exception as exc:
        return "任务权限校验失败：{}".format(exc)
    if allowed:
        return ""
    return str(reason or "当前任务权限不足，无法访问该路径。")


def organizer_target(message: str):
    """给 server 判断整理意图目标用；返回 Path 或 None。"""
    try:
        return _resolve_from_text(str(message or ""), default="")
    except Exception:
        return None


CODE_RE = re.compile(
    r"(写|生成|实现|帮我写|给我写).{0,10}(代码|脚本|程序|函数|python|py|html|网页|js|javascript|批处理|bat)",
    re.IGNORECASE)


def _import_assistant():
    try:
        import assistant as vv_assistant  # type: ignore
        return vv_assistant
    except Exception:
        return None


def code_chat_reply(message: str, guard=None) -> dict:
    """聊天里直接写代码：生成代码文件保存到桌面/指定目录（需要完全权限）。"""
    text = str(message or "").strip()
    if not text or not CODE_RE.search(text):
        return {}
    target_dir = None
    for raw in _extract_candidate_paths(text):
        try:
            candidate = Path(raw).expanduser()
            if not candidate.is_absolute():
                candidate = _desktop() / candidate
            if candidate.is_dir():
                target_dir = candidate.resolve()
                break
        except OSError:
            continue
    if target_dir is None:
        target_dir = (_desktop() / "VV工作区").resolve()
    reason = _guard_denied(guard, target_dir)
    if reason:
        return {"kind": "code", "ok": False,
                "reply": reason + "\n写代码需要把任务权限切到「完全权限」。"}
    assistant = _import_assistant()
    if assistant is None:
        return {"kind": "code", "ok": False, "reply": "代码生成模块不可用（app/assistant.py 缺失）。"}
    prompt = (
        "请根据用户需求写一个可直接运行/使用的代码文件。用户需求：\n{}\n\n"
        "只输出严格 JSON（不要 Markdown 围栏）："
        "{{\"filename\":\"文件名.扩展名\",\"language\":\"python/html/js/...\",\"code\":\"完整代码字符串\","
        "\"notes\":\"一句话说明怎么用\"}}。代码要完整、可运行，路径/文件名不要包含危险字符。"
    ).format(text)
    messages = [
        {"role": "system", "content": "你是资深程序员，只输出严格 JSON。"},
        {"role": "user", "content": prompt},
    ]
    try:
        raw = assistant._cloud_chat(messages, temperature=0.2, max_tokens=6000, timeout=180)
    except Exception as exc:
        return {"kind": "code", "ok": False, "reply": "云端代码生成失败：{}（需要云端大脑已配置）".format(exc)}
    obj = assistant._extract_json(raw)
    if not isinstance(obj, dict) or not str(obj.get("code") or "").strip():
        return {"kind": "code", "ok": False, "reply": "模型没有返回可解析的代码，请把需求写得更具体再试。"}
    filename = str(obj.get("filename") or "vv_script.py").strip().replace("\\", "/").split("/")[-1]
    filename = re.sub(r"[^A-Za-z0-9._\u4e00-\u9fff-]", "_", filename)[:120] or "vv_script.py"
    if not filename.lower().endswith((".py", ".html", ".js", ".css", ".bat", ".ps1", ".txt", ".md", ".json", ".sql")):
        filename += ".py"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / filename
    code = str(obj.get("code") or "")
    try:
        target.write_text(code, encoding="utf-8")
    except OSError as exc:
        return {"kind": "code", "ok": False, "reply": "写入代码文件失败：{}".format(exc)}
    check = ""
    if filename.lower().endswith(".py"):
        try:
            compile(code, str(target), "exec")
            check = "语法检查通过。"
        except SyntaxError as exc:
            check = "语法检查失败（已保存，请人工检查）：{} 第 {} 行".format(exc.msg, exc.lineno)
    notes = str(obj.get("notes") or "").strip()
    lines = ["已写好代码文件：{}".format(target),
             "语言：{}；{}".format(obj.get("language") or filename.rsplit(".", 1)[-1], check)]
    if notes:
        lines.append("说明：" + notes)
    lines.append("【文件已生成】{}".format(target))
    if filename.lower().endswith(".py"):
        lines.append("需要运行的话说「运行这个脚本：{}」，我会先给你确认命令。".format(target))
    return {"kind": "code", "ok": True, "reply": "\n".join(lines), "file": str(target)}


def ppt_from_folder_chat(message: str, guard=None) -> dict:
    """从桌面/本机文件夹直接抽取 PDF 做 PPT（无需先上传文档），如"桌面4级文件夹抽两套题做PPT"。"""
    try:
        import assistant as vv_assistant  # type: ignore
    except Exception:
        return {}
    text = str(message or "").strip()
    if not getattr(vv_assistant, "PPT_RE", None) or not vv_assistant.PPT_RE.search(text):
        return {}
    folder = None
    for raw in _extract_candidate_paths(text):
        try:
            candidate = Path(raw).expanduser()
            if not candidate.is_absolute():
                candidate = _desktop() / candidate
            if candidate.is_dir():
                folder = candidate.resolve()
                break
            if candidate.is_file() and candidate.suffix.lower() == ".pdf":
                folder = candidate.parent.resolve()
                break
        except OSError:
            continue
    if folder is None:
        wants_cet4 = any(k in text for k in ("四级", "4级", "CET4", "cet4", "英语四级"))
        if wants_cet4:
            keywords = ("四级", "4级", "cet4", "cet-4")
            try:
                for child in _desktop().iterdir():
                    name = child.name.lower()
                    if child.is_dir() and any(k.lower() in name for k in keywords):
                        folder = child.resolve()
                        break
            except OSError:
                pass
    if folder is None:
        keyword = next((k for k in ("四级", "4级", "CET4", "cet4") if k in text), "")
        if keyword:
            try:
                for child in _desktop().iterdir():
                    if child.is_dir() and keyword.lower() in child.name.lower():
                        folder = child.resolve()
                        break
            except OSError:
                pass
    if folder is None:
        return {"kind": "ppt", "ok": False,
                "reply": "请告诉我桌面上的文件夹名称或完整路径（例如：桌面\\四级--26.12.9），我直接读取里面的 PDF 做 PPT。"}
    reason = _guard_denied(guard, folder)
    if reason:
        return {"kind": "ppt", "ok": False, "reply": reason}
    try:
        pdfs = [p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() == ".pdf"]
    except OSError as exc:
        return {"kind": "ppt", "ok": False, "reply": "读取文件夹失败：{}".format(exc)}
    if not pdfs:
        return {"kind": "ppt", "ok": False, "reply": "文件夹里没有找到 PDF：{}".format(folder)}
    no_answer = ("不要答案" in text or "无答案" in text or "只要题" in text
                 or "不要解析" in text)
    answer_words = ("答案", "解析", "answer", "Answer", "ANS")
    exam_words = ("试题", "真题", "题目", "试卷", "题")

    def is_answer(p):
        return any(w in str(p) for w in answer_words)

    candidates = [p for p in pdfs if not is_answer(p)]
    if not no_answer:
        candidates = pdfs
    elif not candidates:
        candidates = pdfs
    structured = [p for p in candidates if any(w in str(p) for w in exam_words)]
    if structured:
        candidates = structured
    count = 2
    match = re.search(r"([0-9一二三四五六七八九十两]+)\s*套", text)
    if match:
        token = match.group(1)
        mapping = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6}
        try:
            count = int(token) if token.isdigit() else mapping.get(token, 2)
        except ValueError:
            count = 2
    count = max(1, min(5, count))
    import random
    random.shuffle(candidates)
    chosen = candidates[:count]
    vendor = BASE / "app" / "vendor"
    if vendor.is_dir() and str(vendor) not in sys.path:
        sys.path.insert(0, str(vendor))
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception:
        return {"kind": "ppt", "ok": False, "reply": "PDF 解析组件缺失（app/vendor/pypdf）。"}
    chunks = []
    total = 0
    for path in chosen:
        try:
            reader = PdfReader(str(path))
            part = []
            for page in reader.pages[:12]:
                value = page.extract_text() or ""
                if value.strip():
                    part.append(value)
            piece = "\n".join(part).strip()
        except Exception:
            piece = ""
        if not piece:
            continue
        if total + len(piece) > 12000:
            piece = piece[:max(0, 12000 - total)]
        chunks.append("【{}】\n{}".format(path.stem, piece))
        total += len(piece)
        if total >= 12000:
            break
    if not chunks:
        return {"kind": "ppt", "ok": False,
                "reply": "选中的 PDF 没有可提取文本（可能是扫描件），请改用可复制文字的 PDF 或先 OCR。"}
    doc = {
        "name": "{}（随机{}套）".format(folder.name, len(chosen)),
        "text": "\n\n".join(chunks),
        "chars": total,
        "type": "pdf",
    }
    try:
        result = vv_assistant.generate_ppt(doc, requirement=text)
    except Exception as exc:
        return {"kind": "ppt", "ok": False, "reply": "PPT 生成失败：{}".format(exc)}
    lines = ["已从「{}」随机抽取 {} 套（不含答案）并生成 PPT：".format(folder.name, len(chosen))]
    for path in chosen:
        lines.append("- {}".format(path.name))
    lines.append("共 {} 页，主题 {}。".format(result.get("slides"), result.get("theme")))
    lines.append("【PPT已生成】{}".format(result.get("path")))
    return {"kind": "ppt", "ok": True, "reply": "\n".join(lines),
            "file": result.get("path", ""), "files": [str(p) for p in chosen],
            "slides": result.get("slides"), "theme": result.get("theme")}


def chat_action(message: str, session: str = "", guard=None) -> dict:
    """聊天直连：文件夹结构 / 随机真题 / 数据分析 / pcrd / 软件诊断 / RAW 找软件。"""
    _ensure_init()
    text = str(message or "").strip()
    if not text:
        return {}
    code_action = code_chat_reply(text, guard)
    if code_action:
        return code_action
    # 0) RAW 相机图片：找能打开它的软件
    raw_exts = {".cr2", ".cr3", ".nef", ".arw", ".dng", ".raw", ".rw2",
                ".orf", ".raf", ".srw", ".pef"}
    raw_path = None
    for raw in _extract_candidate_paths(text):
        try:
            candidate = Path(raw).expanduser()
            if not candidate.is_absolute():
                candidate = _desktop() / candidate
            if candidate.is_file() and candidate.suffix.lower() in raw_exts:
                raw_path = candidate.resolve()
                break
        except OSError:
            continue
    raw_words = ("raw", "cr2", "cr3", "nef", "arw", "dng", "rw2", "orf", "raf", "srw", "pef")
    wants_raw = bool(re.search(r"(打开|软件|程序|预览|查看|怎么|如何|用啥|用什么)", text)) and \
        (raw_path is not None or any(w in text.lower() for w in raw_words))
    if wants_raw:
        if raw_path is None:
            return {"kind": "raw", "ok": False,
                    "reply": "请把 RAW 原图的完整路径发我（例如 桌面\\相机素材\\DSC00009.ARW），我帮你找本机能打开的软件。"}
        reason = _guard_denied(guard, raw_path)
        if reason:
            return {"kind": "permission", "ok": False, "reply": reason}
        try:
            import rawimage  # type: ignore
            info = rawimage.find_openers(str(raw_path))
        except Exception as exc:
            return {"kind": "raw", "ok": False, "reply": "查找 RAW 打开软件失败：{}".format(exc)}
        openers = info.get("openers") or []
        if not openers:
            return {"kind": "raw", "ok": False,
                    "reply": "没有在本机找到能打开 {} 的软件；可以安装 Photoshop / WPS / 相机厂商软件，或先把 RAW 导出成 TIF/JPG。".format(raw_path.name)}
        lines = ["可以在本机用这些软件打开 {}：".format(raw_path.name)]
        for item in openers[:6]:
            lines.append("- {}（{}）".format(item.get("name") or "?", item.get("path") or ""))
        rec = info.get("recommended") or {}
        if rec.get("name"):
            lines.append("推荐：{}".format(rec.get("name")))
        lines.append("（我不会自动启动外部程序；需要的话说「用 Photoshop 打开它」，或在文件预览里点打开。）")
        return {"kind": "raw", "ok": True, "reply": "\n".join(lines),
                "openers": openers, "recommended": rec, "raw_file": str(raw_path)}
    # 1) 明确路径的 .pcrd
    pcrd_path = None
    for raw in _extract_candidate_paths(text):
        try:
            candidate = Path(raw).expanduser()
            if not candidate.is_absolute():
                candidate = _desktop() / candidate
            if candidate.is_file() and candidate.suffix.lower() == ".pcrd":
                pcrd_path = candidate.resolve()
                break
        except OSError:
            continue
    if pcrd_path is not None:
        try:
            return {"kind": "pcrd", "ok": True, "reply": _pcrd_reply(pcrd_path, text, guard)}
        except FilesApiError as exc:
            return {"kind": "pcrd", "ok": False, "reply": str(exc)}
    if "pcrd" in text.lower():
        folder = _resolve_from_text(text, default="qPCR")
        if folder is not None:
            reason = _guard_denied(guard, folder)
            if reason:
                return {"kind": "permission", "ok": False, "reply": reason}
            found = _latest_files(folder if folder.is_dir() else folder.parent, tuple(PCRD_EXTS), limit=1)
            if found:
                try:
                    return {"kind": "pcrd", "ok": True,
                            "reply": _pcrd_reply(found[0], text, guard)}
                except FilesApiError as exc:
                    return {"kind": "pcrd", "ok": False, "reply": str(exc)}
    # 2) 软件诊断
    if re.search(r"(打不开|不能用|闪退|崩溃|无法启动|报错).{0,12}(软件|应用|程序)?|"
                 r"(软件|应用|程序).{0,12}(打不开|不能用|闪退|崩溃|无法启动|报错)", text):
        result = _diagnostics_reply(text, guard)
        result.setdefault("kind", "diagnostics")
        return result
    # 3) 随机抽真题
    if ((re.search(r"(随机|抽|选)", text) and re.search(r"(套|份|真题|试卷|试题)", text))
            or "答案和考题分开" in text or "答案与考题分开" in text):
        result = _run_random_exam(text, guard)
        result.setdefault("kind", "exam")
        return result
    # 4) 数据分析
    analysis_words = ("分析", "统计", "解读", "处理", "看看数据", "看下数据")
    data_words = (".xlsx", ".xlsm", ".xls", "excel", "表格", "qPCR", "pcrd", "数据")
    is_analysis = (any(word in text for word in analysis_words)
                   and (any(word.lower() in text.lower() for word in data_words)
                        or _extract_candidate_paths(text) and ".xlsx" in text.lower()))
    if is_analysis:
        folder = _resolve_from_text(text, default="qPCR")
        if folder is not None:
            try:
                return {"kind": "analysis", "ok": True,
                        "reply": _analysis_reply(folder, text, guard)}
            except FilesApiError as exc:
                return {"kind": "analysis", "ok": False, "reply": str(exc)}
        return {"kind": "analysis", "ok": False,
                "reply": "请告诉我要分析的 .xlsx 文件或 qPCR 数据文件夹路径。"}
    # 5) 文件夹结构
    folder_words = bool(re.search(r"(文件夹|目录|递归结构|递归目录|目录树)", text))
    listing_words = bool(re.search(r"(有什么|有哪些|列出|结构|里面|内容|查看|看下|看看)", text))
    has_path = bool(_extract_candidate_paths(text))
    folder_intent = (folder_words and listing_words) or (
        listing_words and has_path and "分析" not in text)
    root = None
    if folder_intent:
        root = _resolve_from_text(text, default="qPCR" if "qPCR" in text else "")
    elif listing_words:
        # 没有"文件夹/目录"字样，但消息里出现了桌面/下载/文档下的子目录名（如"小鼠体重分组里面有哪些文件"）
        candidate = _resolve_from_text(text, default="")
        if candidate is not None:
            root = candidate
            folder_intent = True
    if folder_intent:
        if root is None:
            return {"kind": "folder", "ok": False,
                    "reply": "请告诉我文件夹路径，或说「桌面 / 下载 / 文档」。"}
        reason = _guard_denied(guard, root)
        if reason:
            return {"kind": "permission", "ok": False, "reply": reason}
        if not root.is_dir():
            return {"kind": "folder", "ok": False,
                    "reply": "不是文件夹：{}".format(root)}
        try:
            return {"kind": "folder", "ok": True, "reply": _folder_tree_reply(root)}
        except FilesApiError as exc:
            return {"kind": "folder", "ok": False, "reply": str(exc)}
    return {}
