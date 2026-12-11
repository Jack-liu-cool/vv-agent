"""Bio-Rad `.pcrd` 文件识别（VV-Agent v3.5）

`.pcrd` 是 Bio-Rad CFX（CFX Manager / CFX Maestro）的**运行数据文件**：它本质上是一个 ZIP 容器，
里面通常有 `datafile.pcrd`（加密的二进制运行数据）以及一些可读的元数据。加密内容无法离线解析，
所以本模块只做**识别 + 给用户可执行的下一步建议**，不尝试破解、不联网。

入口：
    inspect_pcrd(path) -> dict
        {ok, path, file_name, is_zip, encrypted, entries, suggested_file, candidates, message, warnings}

推荐流程（会写进 message 返回给聊天）：
    - 用 CFX Maestro / CFX Manager 打开 .pcrd → 导出「数据」为 Excel/CSV（含 逐孔数据 / 相对定量）；
    - 或直接把密码/已导出的 Excel 给我。

若 .pcrd 同目录有导出的 xlsx（如 `*数据分析.xlsx`、`*相对丰度*数据.xlsx`），会作为建议文件返回。
"""

from __future__ import annotations

import os
import re
import zipfile
from pathlib import Path

__all__ = ["inspect_pcrd", "analyze_pcrd"]

# .pcrd 的 ZIP 内常见的文件名
_PCRD_ENTRY_RE = re.compile(r"(datafile\.pcrd|\.pcrd$|metadata\.xml|runinfo)", re.IGNORECASE)
_EXPORT_HINTS = ("数据分析", "相对丰度", "相对定量", "定量", "结果", "导出", "export", "quant", "cq", "ct")
_EXPORT_EXTS = (".xlsx", ".xls", ".csv", ".txt")


def _similarity(a: str, b: str) -> float:
    """两个文件名的相似度（0~1），用于给 .pcrd 找同目录的导出文件。"""
    a, b = a.lower(), b.lower()
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    # 公共前缀
    prefix = 0
    for char_a, char_b in zip(a, b):
        if char_a != char_b:
            break
        prefix += 1
    ratio = 0.0
    try:
        from difflib import SequenceMatcher

        ratio = SequenceMatcher(None, a, b).ratio()
    except Exception:
        ratio = 0.0
    return max(prefix / max(len(a), len(b)), ratio)


def _split_tokens(text: str) -> set:
    return {token for token in re.split(r"[\s\-_()（）.\[\]]+", text.lower()) if token}


def _candidate_exports(pcrd_path: Path) -> list:
    """同目录（及一层子目录）里的 Excel/CSV 导出文件，按“像不像这次实验”排序。"""
    folder = pcrd_path.parent
    pcrd_stem = pcrd_path.stem
    pcrd_tokens = _split_tokens(pcrd_stem)
    candidates = []
    search_dirs = [folder]
    try:
        for child in folder.iterdir():
            if child.is_dir() and not child.name.startswith("."):
                search_dirs.append(child)
    except OSError:
        pass
    seen = set()
    for directory in search_dirs:
        try:
            files = list(directory.iterdir())
        except OSError:
            continue
        for item in files:
            if not item.is_file() or item.suffix.lower() not in _EXPORT_EXTS:
                continue
            if item.name in seen:
                continue
            seen.add(item.name)
            stem = item.stem
            score = _similarity(pcrd_stem, stem) * 2.0
            tokens = _split_tokens(stem)
            overlap = len(pcrd_tokens & tokens)
            score += overlap * 1.5
            lowered = stem.lower()
            score += sum(0.6 for hint in _EXPORT_HINTS if hint.lower() in lowered)
            try:
                score += 0.2 if item.stat().st_size > 2000 else 0.0
            except OSError:
                pass
            candidates.append({"path": str(item), "name": item.name, "score": round(score, 3)})
    candidates.sort(key=lambda item: (-item["score"], item["name"]))
    return candidates


def _zip_info(pcrd_path: Path) -> dict:
    info = {
        "is_zip": False,
        "encrypted": False,
        "entries": [],
        "has_datafile": False,
        "error": None,
    }
    if not zipfile.is_zipfile(str(pcrd_path)):
        return info
    info["is_zip"] = True
    try:
        with zipfile.ZipFile(str(pcrd_path), "r") as archive:
            entries = []
            for entry in archive.infolist():
                encrypted = bool(entry.flag_bits & 0x1)
                entries.append({
                    "name": entry.filename,
                    "size": entry.file_size,
                    "compressed_size": entry.compress_size,
                    "encrypted": encrypted,
                })
                if _PCRD_ENTRY_RE.search(entry.filename):
                    info["has_datafile"] = info["has_datafile"] or entry.filename.lower().endswith(".pcrd")
                info["encrypted"] = info["encrypted"] or encrypted
            info["entries"] = entries
    except (zipfile.BadZipFile, OSError) as exc:
        info["error"] = str(exc)
    return info


def inspect_pcrd(path) -> dict:
    """识别 .pcrd：是否 ZIP、是否加密、给出导出/替代建议文件。"""
    file_path = Path(str(path)).expanduser().resolve()
    result = {
        "ok": False,
        "path": str(file_path),
        "file_name": file_path.name,
        "is_zip": False,
        "encrypted": False,
        "entries": [],
        "suggested_file": None,
        "candidates": [],
        "message": "",
        "warnings": [],
    }
    if not file_path.exists():
        result["message"] = "文件不存在：{0}".format(file_path)
        return result
    if file_path.suffix.lower() != ".pcrd":
        result["warnings"].append("扩展名不是 .pcrd，仍按 Bio-Rad PCRD 规则检查")

    zip_info = _zip_info(file_path)
    result.update({
        "is_zip": zip_info["is_zip"],
        "encrypted": zip_info["encrypted"],
        "entries": zip_info["entries"],
    })
    if zip_info["error"]:
        result["warnings"].append("读取 ZIP 结构失败：{0}".format(zip_info["error"]))

    candidates = _candidate_exports(file_path)
    result["candidates"] = candidates
    if candidates:
        result["suggested_file"] = candidates[0]["path"]

    if not zip_info["is_zip"]:
        result["message"] = (
            "这不是有效的 .pcrd 容器（不是 ZIP 格式）。如果文件来自 CFX 软件，可能已损坏或未导出完成。"
        )
        return result

    if zip_info["encrypted"]:
        result["ok"] = True
        message = (
            "这是 Bio-Rad CFX 的 .pcrd 运行文件：ZIP 容器里包含**加密**的 datafile.pcrd，"
            "加密内容无法离线解析（不破解、不联网）。请用 CFX Maestro / CFX Manager 打开它，"
            "把「逐孔数据 / 相对定量」导出成 Excel/CSV 后再拿给我分析；或把密码/已导出的文件给我。"
        )
        if result["suggested_file"]:
            message += " 同目录发现可能的导出文件：{0}，可以直接分析这个。".format(Path(result["suggested_file"]).name)
        result["message"] = message
        return result

    # 未加密的 pcrd：理论上可以尝试读取，但二进制格式仍非公开，仍建议导出
    result["ok"] = True
    datafile = next((item for item in zip_info["entries"] if item["name"].lower().endswith(".pcrd")), None)
    message = (
        ".pcrd 是 Bio-Rad CFX 运行文件（ZIP 容器，未发现 ZIP 级加密），但内部 datafile.pcrd 是私有二进制格式，"
        "离线无法可靠解析；建议用 CFX Maestro / CFX Manager 导出 Excel/CSV 后再分析。"
    )
    if datafile:
        result["warnings"].append("datafile 未加密（{0}，{1} 字节），但格式未公开".format(datafile["name"], datafile["size"]))
    if result["suggested_file"]:
        message += " 同目录可能的导出文件：{0}。".format(Path(result["suggested_file"]).name)
    result["message"] = message
    return result


# 兼容命名：有的调用方更习惯 analyze_pcrd
analyze_pcrd = inspect_pcrd


if __name__ == "__main__":
    import json
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else ""
    if not target:
        print("usage: python app/pcrd.py <file.pcrd>")
        raise SystemExit(2)
    print(json.dumps(inspect_pcrd(target), ensure_ascii=False, indent=2))
