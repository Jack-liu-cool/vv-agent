#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""VV-Agent v3.2 · 文档文本提取（纯标准库 + 可选 vendored 组件）

支持：
  - .txt / .md / .csv ：UTF-8 → GBK → GB18030 回退解码
  - .pdf              ：app/vendor/pypdf（缺失时返回明确错误）
  - .docx             ：app/vendor/docx + lxml（缺失时返回明确错误）
  - .xlsx/.xlsm      ：app/vendor/openpyxl（缺失时返回明确错误）
  - .png/.jpg/.jpeg/.bmp/.tif/.tiff：tools/ocr_image.ps1（Windows.Media.Ocr 离线 OCR）

所有解析结果只落在 memory/documents/<doc_id>.json + .txt，
文件名只用于展示，磁盘用随机 doc_id，天然防路径穿越。
"""

from __future__ import annotations

import io
import json
import os
import re
import secrets
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

VERSION = "1.0.0"
MAX_FILE_BYTES = 20 * 1024 * 1024          # 上传文件上限 20MB
MAX_CHARS = 200000                         # 提取文本上限 20 万字符
OCR_TIMEOUT = 120                          # OCR 子进程超时（秒）

TEXT_EXTS = {".txt", ".md", ".csv"}
PDF_EXTS = {".pdf"}
DOCX_EXTS = {".docx"}
PPTX_EXTS = {".pptx"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}
XLSX_EXTS = {".xlsx", ".xlsm"}
RAW_EXTS = {".cr2", ".cr3", ".nef", ".arw", ".dng", ".raw", ".rw2", ".orf", ".raf", ".srw", ".pef"}

BASE = None
APP_DIR = None
VENDOR_DIR = None
DOCS_DIR = None
TEMPLATES_DIR = None
TOOLS_DIR = None
RAW_DIR = None
UPLOADS_DIR = None

_NAME_BAD_RE = re.compile(r"[\x00-\x1f\\/:*?\"<>|]")


class ExtractError(Exception):
    """可安全返回给前端的解析错误（status 为建议 HTTP 状态码）。"""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = int(status)


# ---------------------------------------------------------------------------
# 初始化 / 基础工具
# ---------------------------------------------------------------------------

def init(base):
    global BASE, APP_DIR, VENDOR_DIR, DOCS_DIR, TEMPLATES_DIR, TOOLS_DIR, RAW_DIR, UPLOADS_DIR
    resolved = Path(base).resolve()
    BASE = resolved
    APP_DIR = BASE / "app"
    VENDOR_DIR = APP_DIR / "vendor"
    DOCS_DIR = BASE / "memory" / "documents"
    TEMPLATES_DIR = BASE / "memory" / "templates"
    TOOLS_DIR = BASE / "tools"
    RAW_DIR = BASE / "memory" / "raw"
    UPLOADS_DIR = BASE / "memory" / "uploads"
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    _cleanup_temp()
    return True


def _ensure_init():
    if BASE is None or DOCS_DIR is None:
        raise ExtractError("文档模块未初始化", 500)


def _cleanup_temp():
    """清理上次异常退出残留的 OCR 临时文件（超过 1 天）。"""
    try:
        cutoff = time.time() - 24 * 3600
        for path in DOCS_DIR.glob("_tmp_*"):
            try:
                if path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink()
            except OSError:
                continue
    except Exception:
        pass


def _new_doc_id() -> str:
    return "doc-{}-{}".format(datetime.now().strftime("%Y%m%d-%H%M%S"),
                              secrets.token_hex(4))


def _clean_name(name: str) -> str:
    text = str(name or "").strip()
    if not text:
        return "document"
    # 只保留最后一段，防止带路径；控制字符/Windows 非法字符替换为 _
    text = text.replace("\\", "/").split("/")[-1]
    text = _NAME_BAD_RE.sub("_", text).strip(" .")
    if not text:
        text = "document"
    return text[:200]


def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gbk", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def _normalize_text(text: str) -> str:
    text = str(text or "").replace("\x00", "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # 去掉行尾空白并压缩连续空行，便于模型阅读
    lines = [line.rstrip() for line in text.split("\n")]
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{4,}", "\n\n\n", cleaned)
    return cleaned.strip()


def _vendor_sys_paths():
    paths = []
    if VENDOR_DIR is not None:
        paths.append(VENDOR_DIR)
        for name in ("pypdf", "docx", "python-docx", "python_docx",
                     "pptx", "python-pptx", "python_pptx"):
            candidate = VENDOR_DIR / name
            if candidate.is_dir():
                paths.append(candidate)
    return [str(p) for p in paths if p.is_dir()]


def _ensure_vendor_on_path():
    for path in _vendor_sys_paths():
        if path not in sys.path:
            sys.path.insert(0, path)


# ---------------------------------------------------------------------------
# 各类型提取
# ---------------------------------------------------------------------------

def _import_pypdf():
    _ensure_vendor_on_path()
    try:
        import pypdf  # type: ignore
        return pypdf
    except Exception:
        pass
    try:
        import PyPDF2 as pypdf  # type: ignore
        return pypdf
    except Exception:
        raise ExtractError(
            "PDF 解析组件缺失（app/vendor/pypdf），请重新解压完整运行包后再试", 501)


def _extract_pdf(data: bytes) -> str:
    pypdf = _import_pypdf()
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
    except Exception as e:
        raise ExtractError("PDF 解析失败：{}".format(e), 400)
    try:
        if getattr(reader, "is_encrypted", False):
            try:
                reader.decrypt("")
            except Exception:
                raise ExtractError("PDF 已加密，无法提取文本", 400)
    except ExtractError:
        raise
    except Exception:
        pass
    pages = []
    errors = 0
    try:
        total = len(reader.pages)
    except Exception:
        total = 0
    for index in range(total):
        try:
            page = reader.pages[index]
            pages.append(page.extract_text() or "")
        except Exception:
            errors += 1
            pages.append("")
    text = "\n\n".join(pages).strip()
    if not text:
        if errors and errors >= total:
            raise ExtractError("PDF 文本提取失败（文件可能损坏）", 400)
        raise ExtractError("PDF 中没有可提取的文本（可能是扫描件，请上传页面截图做 OCR）", 400)
    return text


def _import_docx():
    _ensure_vendor_on_path()
    try:
        import docx  # type: ignore
        return docx
    except Exception:
        raise ExtractError(
            "DOCX 解析组件缺失（app/vendor/docx + lxml），请重新解压完整运行包后再试", 501)


def _import_pptx():
    _ensure_vendor_on_path()
    try:
        import pptx  # type: ignore
        return pptx
    except Exception as e:
        raise ExtractError(
            "PPTX 解析组件缺失（app/vendor/pptx + Pillow）：{}".format(e), 501)


def _extract_pptx(data: bytes) -> str:
    """提取 PPTX 所有 slide 的标题/正文/表格/备注文字。"""
    pptx = _import_pptx()
    try:
        presentation = pptx.Presentation(io.BytesIO(data))
    except Exception as e:
        raise ExtractError("PPTX 解析失败：{}".format(e), 400)
    blocks = []
    for index, slide in enumerate(presentation.slides, 1):
        slide_texts = []
        for shape in slide.shapes:
            try:
                if getattr(shape, "has_text_frame", False):
                    value = (shape.text_frame.text or "").strip()
                    if value:
                        slide_texts.append(value)
                if getattr(shape, "has_table", False):
                    for row in shape.table.rows:
                        cells = [(cell.text or "").strip() for cell in row.cells]
                        cells = [cell for cell in cells if cell]
                        if cells:
                            slide_texts.append(" | ".join(cells))
            except Exception:
                continue
        try:
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
                note = (slide.notes_slide.notes_text_frame.text or "").strip()
                if note:
                    slide_texts.append("备注：" + note)
        except Exception:
            pass
        if slide_texts:
            blocks.append("【第 {} 页】\n{}".format(index, "\n".join(slide_texts)))
    return "\n\n".join(blocks).strip()


def _extract_docx(data: bytes) -> str:
    docx = _import_docx()
    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as e:
        raise ExtractError("DOCX 解析失败：{}".format(e), 400)
    blocks = []
    for paragraph in document.paragraphs:
        text = (paragraph.text or "").strip()
        if text:
            blocks.append(text)
    for table in document.tables:
        for row in table.rows:
            cells = []
            for cell in row.cells:
                value = (cell.text or "").strip()
                if value:
                    cells.append(value)
            if cells:
                blocks.append(" | ".join(cells))
    text = "\n".join(blocks).strip()
    if not text:
        raise ExtractError("DOCX 中没有可提取的文本", 400)
    return text


def _import_openpyxl():
    _ensure_vendor_on_path()
    try:
        import openpyxl  # type: ignore
        return openpyxl
    except Exception:
        raise ExtractError("XLSX 解析组件缺失（app/vendor/openpyxl）", 501)


def _extract_xlsx(data: bytes) -> str:
    """提取 XLSX/XLSM 所有工作表的表头与数据行。"""
    openpyxl = _import_openpyxl()
    try:
        workbook = openpyxl.load_workbook(
            io.BytesIO(data), data_only=True, read_only=True)
    except Exception as e:
        raise ExtractError("XLSX 解析失败：{}".format(e), 400)
    blocks = []
    total_chars = 0
    try:
        for sheet in workbook.worksheets:
            lines = []
            rows_read = 0
            for row in sheet.iter_rows(values_only=True):
                if rows_read >= 2000:
                    break
                rows_read += 1
                cells = []
                for value in row:
                    if value is None:
                        cells.append("")
                    else:
                        cells.append(str(value).strip())
                if not any(cells):
                    continue
                lines.append(" | ".join(cells))
            if not lines:
                continue
            block = "【工作表：{}】\n{}".format(sheet.title, "\n".join(lines))
            blocks.append(block)
            total_chars += len(block)
            if total_chars > MAX_CHARS:
                break
    finally:
        try:
            workbook.close()
        except Exception:
            pass
    text = "\n\n".join(blocks).strip()
    if not text:
        raise ExtractError("XLSX 中没有可提取的文本", 400)
    return text


def _ocr_script_path():
    if TOOLS_DIR is None:
        return None
    script = TOOLS_DIR / "ocr_image.ps1"
    return script if script.is_file() else None


def _extract_raw(name: str, data: bytes, ext: str) -> dict:
    """保存 RAW 原图到 memory/raw/<doc_id><ext>，返回占位文本与元数据。"""
    _ensure_init()
    doc_id = _new_doc_id()
    raw_file = RAW_DIR / (doc_id + ext)
    raw_file.write_bytes(data)
    raw_rel = str(raw_file.relative_to(BASE)).replace("\\", "/")
    text = (
        "【RAW 原图】已上传 {} 文件；当前版本不能直接预览 RAW 像素，"
        "原图已保存在 {}；可以用 Photoshop / 相机厂商软件打开"
        "（也可以问 VV 帮你找能打开的软件）。"
    ).format(ext, raw_rel)
    return {
        "doc_id": doc_id,
        "text": text,
        "doc_type": "raw",
        "raw_path": raw_rel,
    }


def _run_ocr_file(image_path: Path) -> str:
    """对单张图片执行 Windows OCR，返回文本；异常抛 ExtractError。"""
    script = _ocr_script_path()
    if script is None:
        raise ExtractError(
            "图片 OCR 组件缺失（tools/ocr_image.ps1），请重新解压完整运行包后再试", 501)
    out_path = image_path.with_suffix(".ocr.txt")
    try:
        powershell = "powershell.exe"
        command = [
            powershell, "-NoProfile", "-NoLogo", "-ExecutionPolicy", "Bypass",
            "-File", str(script), "-Path", str(image_path), "-Out", str(out_path),
        ]
        kwargs = {"capture_output": True, "timeout": OCR_TIMEOUT}
        if os.name == "nt":
            kwargs["creationflags"] = 0x08000000
        try:
            proc = subprocess.run(command, **kwargs)
        except FileNotFoundError:
            raise ExtractError("找不到 Windows PowerShell，无法执行图片 OCR", 500)
        except subprocess.TimeoutExpired:
            raise ExtractError("图片 OCR 超时（{} 秒）".format(OCR_TIMEOUT), 500)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or b"").decode("utf-8", "replace").strip()
            raise ExtractError("图片 OCR 失败：{}".format(detail[:300] or "未知错误"), 500)
        if not out_path.is_file():
            raise ExtractError("图片 OCR 没有输出结果文件", 500)
        return out_path.read_text(encoding="utf-8-sig", errors="replace")
    finally:
        try:
            if out_path.is_file():
                out_path.unlink()
        except OSError:
            pass


def _extract_image_ocr(data: bytes, ext: str) -> str:
    _ensure_init()
    stamp = "{}-{}".format(int(time.time() * 1000), secrets.token_hex(3))
    image_path = DOCS_DIR / ("_tmp_{}{}".format(stamp, ext))
    up_path = DOCS_DIR / ("_tmp_up_{}.png".format(stamp))
    try:
        image_path.write_bytes(data)
        text = _run_ocr_file(image_path)
        # 文本太少/几乎没有数字（常见于表格截图小字），放大 2 倍再 OCR 一次，取更长的结果
        digits = sum(1 for ch in text if ch.isdigit())
        if len(text.strip()) < 160 or digits < 4:
            try:
                from PIL import Image  # type: ignore
                import io
                im = Image.open(io.BytesIO(data)).convert("RGB")
                w, h = im.size
                scale = 2 if max(w, h) <= 1800 else 1
                if scale > 1:
                    im = im.resize((w * scale, h * scale), Image.LANCZOS)
                    im.save(up_path, format="PNG")
                    up_text = _run_ocr_file(up_path)
                    if len(up_text.strip()) > len(text.strip()):
                        text = up_text
                # 表格截图：2x2 分块再 OCR，取“数字更多”的结果（提升小字数字识别）
                if len(text.strip()) < 400 or sum(1 for ch in text if ch.isdigit()) < 12:
                    from PIL import Image as _Image
                    base_im = _Image.open(io.BytesIO(data)).convert("RGB")
                    bw, bh = base_im.size
                    ox, oy = bw // 12, bh // 12
                    boxes = [
                        (0, 0, bw // 2 + ox, bh // 2 + oy),
                        (bw // 2 - ox, 0, bw, bh // 2 + oy),
                        (0, bh // 2 - oy, bw // 2 + ox, bh),
                        (bw // 2 - ox, bh // 2 - oy, bw, bh),
                    ]
                    tile_texts = []
                    for index, box in enumerate(boxes):
                        tile = base_im.crop(box)
                        tw, th = tile.size
                        if tw < 40 or th < 40:
                            continue
                        tile = tile.resize((tw * 2, th * 2), _Image.LANCZOS)
                        tile_path = DOCS_DIR / ("_tmp_tile_{}_{}.png".format(stamp, index))
                        tile_path.parent.mkdir(parents=True, exist_ok=True)
                        tile.save(tile_path, format="PNG")
                        try:
                            tile_texts.append(_run_ocr_file(tile_path))
                        finally:
                            try:
                                tile_path.unlink()
                            except OSError:
                                pass
                    merged_lines = []
                    seen = set()
                    for tile_text in tile_texts:
                        for line in str(tile_text or "").splitlines():
                            clean = line.strip()
                            if clean and clean not in seen:
                                seen.add(clean)
                                merged_lines.append(clean)
                    merged = "\n".join(merged_lines)
                    old_digits = sum(1 for ch in text if ch.isdigit())
                    new_digits = sum(1 for ch in merged if ch.isdigit())
                    if merged and (new_digits > old_digits or (len(merged) > len(text) * 1.3)):
                        text = merged
            except Exception:
                pass
        if not text.strip():
            raise ExtractError("图片中没有识别到文字（OCR 结果为空）", 400)
        return text
    finally:
        for path in (image_path, up_path):
            try:
                if path.is_file():
                    path.unlink()
            except OSError:
                pass


# ---------------------------------------------------------------------------
# 对外接口
# ---------------------------------------------------------------------------

def extract(name: str, data: bytes) -> dict:
    """解析上传文件并落盘，返回 {doc_id,name,chars,preview,text,...}。"""
    _ensure_init()
    if not isinstance(data, (bytes, bytearray)):
        raise ExtractError("文件内容格式不正确", 400)
    data = bytes(data)
    if not data:
        raise ExtractError("文件内容为空", 400)
    if len(data) > MAX_FILE_BYTES:
        raise ExtractError("文件超过 20MB 限制（当前 {:.1f}MB）".format(
            len(data) / 1024.0 / 1024.0), 413)
    safe_name = _clean_name(name)
    ext = Path(safe_name).suffix.lower()
    raw_info = None
    if ext in RAW_EXTS:
        raw_info = _extract_raw(safe_name, data, ext)
        text = raw_info["text"]
        doc_type = raw_info["doc_type"]
    elif ext in TEXT_EXTS:
        text = _decode_text(data)
        doc_type = "text"
    elif ext in PDF_EXTS:
        text = _extract_pdf(data)
        doc_type = "pdf"
    elif ext in DOCX_EXTS:
        text = _extract_docx(data)
        doc_type = "docx"
    elif ext in PPTX_EXTS:
        text = _extract_pptx(data)
        doc_type = "pptx"
    elif ext in XLSX_EXTS:
        text = _extract_xlsx(data)
        doc_type = "xlsx"
    elif ext in IMAGE_EXTS:
        text = _extract_image_ocr(data, ext)
        doc_type = "image"
    else:
        raise ExtractError(
            "不支持的文件类型：{}（支持 .txt/.md/.csv/.pdf/.docx/.pptx/.xlsx/.xlsm/.png/.jpg/.jpeg/.bmp/.tif/.tiff/.cr2/.cr3/.nef/.arw/.dng/.raw/.rw2/.orf/.raf/.srw/.pef）".format(
                ext or "无扩展名"), 400)
    text = _normalize_text(text)
    if not text:
        if ext in PPTX_EXTS:
            text = "（模板 PPTX：未提取到文字内容）"
        else:
            raise ExtractError("没有提取到文本内容", 400)
    truncated = False
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS]
        truncated = True
    if raw_info is not None:
        doc_id = raw_info["doc_id"]
    else:
        doc_id = _new_doc_id()
    created = datetime.now().astimezone().isoformat(timespec="seconds")
    original_rel = ""
    if raw_info is None:
        try:
            UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
            original_file = UPLOADS_DIR / (doc_id + ext)
            original_file.write_bytes(data)
            original_rel = str(original_file.relative_to(BASE)).replace("\\", "/")
        except Exception as exc:
            log("保存上传原文件失败: {}".format(exc)) if "log" in globals() else None
    json_path = DOCS_DIR / (doc_id + ".json")
    text_path = DOCS_DIR / (doc_id + ".txt")
    text_path.write_text(text, encoding="utf-8")
    meta = {
        "id": doc_id,
        "name": safe_name,
        "ext": ext,
        "type": doc_type,
        "chars": len(text),
        "created": created,
        "truncated": truncated,
        "size_bytes": len(data),
        "file_path": original_rel,
    }
    if raw_info is not None:
        meta["raw_path"] = raw_info["raw_path"]
    template_path = ""
    if doc_type == "pptx":
        TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
        template_file = TEMPLATES_DIR / (doc_id + ".pptx")
        template_file.write_bytes(data)
        template_path = str(template_file.relative_to(BASE)).replace("\\", "/")
        meta["template_path"] = template_path
        meta["is_template"] = True
    json_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    result = {
        "doc_id": doc_id,
        "name": safe_name,
        "ext": ext,
        "type": doc_type,
        "chars": len(text),
        "created": created,
        "truncated": truncated,
        "preview": text[:200],
        "text": text,
        "path": str(text_path.relative_to(BASE)).replace("\\", "/"),
        "file_path": original_rel,
    }
    if template_path:
        result["template_path"] = template_path
        result["is_template"] = True
    if raw_info is not None:
        result["raw_path"] = raw_info["raw_path"]
    return result


_DOC_ID_RE = re.compile(r"^doc-[A-Za-z0-9\-]{6,80}$")


def _meta_path(doc_id: str) -> Path:
    return DOCS_DIR / (doc_id + ".json")


def _text_path(doc_id: str) -> Path:
    return DOCS_DIR / (doc_id + ".txt")


def load_document(doc_id: str):
    """按 doc_id 读取已保存的文档，返回 {...,text}；不存在返回 None。"""
    _ensure_init()
    key = str(doc_id or "").strip()
    if not _DOC_ID_RE.match(key):
        return None
    meta_path = _meta_path(key)
    text_path = _text_path(key)
    if not meta_path.is_file() or not text_path.is_file():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        text = text_path.read_text(encoding="utf-8")
    except Exception:
        return None
    if not isinstance(meta, dict):
        return None
    result = dict(meta)
    result["id"] = key
    result["doc_id"] = key
    result["text"] = text
    if TEMPLATES_DIR is not None:
        template_file = TEMPLATES_DIR / (key + ".pptx")
        if template_file.is_file():
            result["template_path"] = str(template_file.relative_to(BASE)).replace("\\", "/")
            result["is_template"] = True
    return result


def list_documents(limit: int = 200) -> list:
    """列出已保存文档（按创建时间倒序）。"""
    _ensure_init()
    try:
        limit = max(1, min(int(limit), 1000))
    except (TypeError, ValueError):
        limit = 200
    items = []
    for meta_path in DOCS_DIR.glob("doc-*.json"):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(meta, dict):
            continue
        doc_id = str(meta.get("id") or meta_path.stem)
        if not _DOC_ID_RE.match(doc_id):
            continue
        items.append({
            "id": doc_id,
            "name": str(meta.get("name") or ""),
            "chars": int(meta.get("chars") or 0),
            "created": str(meta.get("created") or ""),
            "type": str(meta.get("type") or "text"),
            "ext": str(meta.get("ext") or ""),
            "truncated": bool(meta.get("truncated")),
            "is_template": bool(meta.get("is_template")),
            "file_path": str(meta.get("file_path") or ""),
        })
    items.sort(key=lambda item: item.get("created") or "", reverse=True)
    return items[:limit]


def delete_document(doc_id: str) -> bool:
    """删除文档（json + txt），id 不存在返回 False。"""
    _ensure_init()
    key = str(doc_id or "").strip()
    if not _DOC_ID_RE.match(key):
        return False
    removed = False
    for path in (_meta_path(key), _text_path(key)):
        try:
            if path.is_file():
                path.unlink()
                removed = True
        except OSError:
            continue
    try:
        if UPLOADS_DIR is not None:
            for item in UPLOADS_DIR.glob(key + ".*"):
                item.unlink()
    except OSError:
        pass
    if TEMPLATES_DIR is not None:
        template_file = TEMPLATES_DIR / (key + ".pptx")
        try:
            if template_file.is_file():
                template_file.unlink()
                removed = True
        except OSError:
            pass
    if RAW_DIR is not None:
        try:
            for raw_file in RAW_DIR.glob(key + ".*"):
                try:
                    if raw_file.is_file():
                        raw_file.unlink()
                        removed = True
                except OSError:
                    continue
        except OSError:
            pass
    return removed
