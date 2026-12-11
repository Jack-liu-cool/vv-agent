#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""随机挑选 CET4 真题套组并合并 PDF。

用法：
    python tools/random_exam_picker.py --folder "<文件夹>" --count 2 --out "<输出目录>"

功能：递归扫描指定文件夹下的 .pdf / .docx 文件，按「完整路径 + 文件名」关键词分类为
「考题」和「答案」，按 (年份目录, 套号) 配对成套，随机抽取 count 套，分别合并成
考题 PDF 和答案 PDF。答案里的 .docx 会先用 Word COM 转成 PDF 再合并。
只读源文件，不删除不修改。
"""

from __future__ import annotations

import argparse
import json
import random
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

# 基于 __file__ 定位包根，再定位 app/vendor
_THIS_FILE = Path(__file__).resolve()
_PKG_ROOT = _THIS_FILE.parent.parent
_VENDOR_DIR = _PKG_ROOT / "app" / "vendor"

EXAM_KEYWORDS = ("试题", "题目", "真题", "试卷")
ANSWER_KEYWORDS = ("答案", "解析")

# 年份目录：包含「YYYY年M月」的最近一级
_YEAR_DIR_RE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月")
# 套号：优先「第N套」，其次「_N套」/「-N套」
_SET_NO_RE = re.compile(r"第\s*([0-9一二三四五六七八九十]+)\s*套")
_SET_NO_ALT_RE = re.compile(r"[_\-]\s*([0-9]+)\s*套?")

_CN_DIGITS = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}


def _ensure_vendor_on_path():
    """把 app/vendor 根目录加入 sys.path，便于 import pypdf。
    注意：不要把 vendor 的每个子目录都塞进 sys.path，否则 numpy/typing 等子目录会遮蔽标准库。
    """
    if _VENDOR_DIR.is_dir():
        sp = str(_VENDOR_DIR)
        if sp not in sys.path:
            sys.path.insert(0, sp)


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
        raise RuntimeError("PDF 组件缺失（app/vendor/pypdf），请确认运行包完整")


def _classify(path: Path):
    """按「完整路径 + 文件名」分类，返回 'exam' / 'answer' / None。答案优先。"""
    text = str(path)
    # 答案优先判断，避免「答案解析」被误判为考题
    if any(k in text for k in ANSWER_KEYWORDS):
        return "answer"
    if any(k in text for k in EXAM_KEYWORDS):
        return "exam"
    return None


def _parse_cn_number(token: str):
    """把「1」「一」「十二」等转成 int，失败返回 None。"""
    token = (token or "").strip()
    if not token:
        return None
    if token.isdigit():
        try:
            return int(token)
        except ValueError:
            return None
    # 中文数字：支持 一~九十九 的常见写法
    if token == "十":
        return 10
    if "十" in token:
        head, _, tail = token.partition("十")
        tens = _CN_DIGITS.get(head, 1) if head else 1
        ones = _CN_DIGITS.get(tail, 0) if tail else 0
        return tens * 10 + ones
    if token in _CN_DIGITS:
        return _CN_DIGITS[token]
    return None


def _extract_set_no(path: Path):
    """从文件名提取套号，取不到返回 None。"""
    name = path.stem
    match = _SET_NO_RE.search(name)
    if match:
        value = _parse_cn_number(match.group(1))
        if value is not None:
            return value
    match = _SET_NO_ALT_RE.search(name)
    if match:
        try:
            return int(match.group(1))
        except ValueError:
            return None
    return None


def _find_year_dir(path: Path):
    """返回 (年份目录名, 年份目录 Path)；找不到返回 (None, None)。"""
    for parent in path.parents:
        match = _YEAR_DIR_RE.search(parent.name)
        if match:
            return parent.name, parent
    return None, None


def _scan(folder: Path):
    """递归扫描 .pdf / .docx（大小写不敏感），返回 [(path, kind), ...]。"""
    items = []
    for path in folder.rglob("*"):
        try:
            if not path.is_file():
                continue
        except OSError:
            continue
        if path.suffix.lower() not in (".pdf", ".docx"):
            continue
        kind = _classify(path)
        if kind is None:
            continue
        items.append((path, kind))
    return items


def _build_sets(items):
    """按 (年份目录, 套号) 配对，返回 (sets, warnings)。

    sets: [{'year': str, 'set': int, 'exam': Path, 'answer': Path}, ...]
    """
    warnings = []
    buckets = {}
    for path, kind in items:
        year_name, year_dir = _find_year_dir(path)
        if year_dir is None:
            # 没有年份目录的散文件，用其父目录名兜底，避免直接丢弃
            year_name = path.parent.name or "(未知年份)"
            year_dir = path.parent
        set_no = _extract_set_no(path)
        key = (str(year_dir), year_name)
        bucket = buckets.setdefault(key, {"exam": [], "answer": []})
        bucket[kind].append((set_no, path))

    sets = []
    for (year_dir_str, year_name), bucket in buckets.items():
        exams = bucket["exam"]
        answers = bucket["answer"]
        if not exams or not answers:
            continue
        # 套号缺失时按该年份内排序序号补齐
        exams_sorted = sorted(exams, key=lambda item: (item[0] is None, item[0] or 0, str(item[1])))
        answers_sorted = sorted(answers, key=lambda item: (item[0] is None, item[0] or 0, str(item[1])))
        exam_map = {}
        for index, (set_no, path) in enumerate(exams_sorted, 1):
            exam_map[set_no if set_no is not None else index] = path
        answer_map = {}
        for index, (set_no, path) in enumerate(answers_sorted, 1):
            answer_map[set_no if set_no is not None else index] = path
        for set_no in sorted(set(exam_map.keys()) & set(answer_map.keys())):
            sets.append({
                "year": year_name,
                "set": set_no,
                "exam": exam_map[set_no],
                "answer": answer_map[set_no],
            })
    return sets, warnings


def _convert_docx_to_pdf(docx_path: Path, out_dir: Path):
    """用 Word COM 把 .docx 转成 PDF，返回 PDF 路径；失败抛 RuntimeError。"""
    tmp_dir = out_dir / "_tmp"
    try:
        tmp_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise RuntimeError("无法创建临时目录：{}（{}）".format(tmp_dir, e))
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    pdf_path = tmp_dir / ("{}_{}.pdf".format(docx_path.stem, stamp))
    # 用 PowerShell 调 Word COM；路径用单引号包裹并转义单引号
    src = str(docx_path.resolve()).replace("'", "''")
    dst = str(pdf_path.resolve()).replace("'", "''")
    script = (
        "$ErrorActionPreference = 'Stop'; "
        "$word = New-Object -ComObject Word.Application; "
        "$word.Visible = $false; "
        "try { "
        "$doc = $word.Documents.Open('{}', $false, $true); "
        "$doc.SaveAs([ref]'{}', [ref]17); "
        "$doc.Close($false); "
        "}} finally {{ "
        "$word.Quit(); "
        "}}"
    ).format(src, dst)
    command = [
        "powershell.exe", "-NoProfile", "-NoLogo", "-ExecutionPolicy", "Bypass",
        "-Command", script,
    ]
    try:
        proc = subprocess.run(command, capture_output=True, timeout=180)
    except FileNotFoundError:
        raise RuntimeError("找不到 Windows PowerShell，无法转换 docx：{}".format(docx_path))
    except subprocess.TimeoutExpired:
        raise RuntimeError("Word 转换 docx 超时：{}".format(docx_path))
    if proc.returncode != 0 or not pdf_path.is_file():
        detail = (proc.stderr or proc.stdout or b"").decode("utf-8", "replace").strip()
        raise RuntimeError("Word 转换 docx 失败：{}（{}）".format(docx_path, detail[:300] or "未知错误"))
    return pdf_path


def _merge_pdfs(pypdf, sources, out_path: Path):
    """把 sources 里的 PDF 按顺序合并到 out_path，返回总页数。"""
    writer = pypdf.PdfWriter()
    total_pages = 0
    for src in sources:
        try:
            reader = pypdf.PdfReader(str(src))
        except Exception as e:
            raise RuntimeError("读取 PDF 失败：{}（{}）".format(src, e))
        try:
            if getattr(reader, "is_encrypted", False):
                try:
                    reader.decrypt("")
                except Exception:
                    raise RuntimeError("PDF 已加密，无法合并：{}".format(src))
        except RuntimeError:
            raise
        except Exception:
            pass
        try:
            pages = list(reader.pages)
        except Exception as e:
            raise RuntimeError("读取 PDF 页失败：{}（{}）".format(src, e))
        for page in pages:
            writer.add_page(page)
        total_pages += len(pages)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(out_path, "wb") as fh:
            writer.write(fh)
    except Exception as e:
        raise RuntimeError("写入合并 PDF 失败：{}（{}）".format(out_path, e))
    return total_pages


def _fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    sys.exit(1)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="从指定文件夹递归挑选 CET4 真题套组，随机抽 count 套并合并考题/答案 PDF")
    parser.add_argument("--folder", required=True, help="要扫描的文件夹")
    parser.add_argument("--count", type=int, default=2, help="随机抽取套数，默认 2")
    parser.add_argument("--out", required=True, help="输出目录")
    args = parser.parse_args(argv)

    folder = Path(args.folder).expanduser()
    if not folder.is_dir():
        _fail("文件夹不存在或不是目录：{}".format(folder))

    count = args.count
    if count <= 0:
        _fail("抽取套数必须大于 0")

    out_dir = Path(args.out).expanduser()
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        _fail("无法创建输出目录：{}（{}）".format(out_dir, e))

    try:
        items = _scan(folder)
    except Exception as e:
        _fail("扫描文件夹失败：{}".format(e))

    sets, warnings = _build_sets(items)
    if not sets:
        _fail("没有找到同时包含考题和答案的套组（请检查文件名是否含「试题/题目/真题/试卷」和「答案/解析」）")

    # 只对"可合并"的套组做随机抽取：考题必须是 PDF，答案可以是 PDF 或 DOCX
    mergeable = []
    for item in sets:
        exam_ok = item["exam"].suffix.lower() == ".pdf"
        answer_ok = item["answer"].suffix.lower() in (".pdf", ".docx")
        if exam_ok and answer_ok:
            mergeable.append(item)
        else:
            warnings.append("跳过不可合并的套组：{} / {}".format(
                item["exam"].name, item["answer"].name))
    if len(mergeable) < count:
        _fail("可用套组不足：需要 {} 套，实际只有 {} 套".format(count, len(mergeable)))

    random.shuffle(mergeable)
    selected = mergeable[:count]

    try:
        pypdf = _import_pypdf()
    except RuntimeError as e:
        _fail(str(e))

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    exam_pdf = (out_dir / "exam_{}.pdf".format(stamp)).resolve()
    answers_pdf = (out_dir / "answers_{}.pdf".format(stamp)).resolve()

    exam_sources = []
    answer_sources = []
    selected_info = []
    for item in selected:
        exam_path = item["exam"]
        answer_path = item["answer"]
        if exam_path.suffix.lower() != ".pdf":
            continue
        if answer_path.suffix.lower() == ".docx":
            try:
                answer_pdf = _convert_docx_to_pdf(answer_path, out_dir)
            except RuntimeError as e:
                warnings.append(str(e))
                continue
        else:
            answer_pdf = answer_path
        exam_sources.append(exam_path)
        answer_sources.append(answer_pdf)
        selected_info.append({
            "year": item["year"],
            "set": item["set"],
            "exam": str(exam_path.resolve()),
            "answer": str(answer_path.resolve()),
        })

    # 若 docx 答案转换失败导致不足，继续从未抽中的可合组里补足
    if len(exam_sources) < count:
        for item in mergeable:
            if len(exam_sources) >= count:
                break
            if item in selected:
                continue
            exam_path = item["exam"]
            answer_path = item["answer"]
            if answer_path.suffix.lower() == ".docx":
                try:
                    answer_pdf = _convert_docx_to_pdf(answer_path, out_dir)
                except RuntimeError as e:
                    warnings.append(str(e))
                    continue
            else:
                answer_pdf = answer_path
            exam_sources.append(exam_path)
            answer_sources.append(answer_pdf)
            selected_info.append({
                "year": item["year"],
                "set": item["set"],
                "exam": str(exam_path.resolve()),
                "answer": str(answer_path.resolve()),
            })

    if not exam_sources:
        _fail("选中的套组都无法合并（{}）".format("；".join(warnings) if warnings else "未知原因"))

    try:
        exam_pages = _merge_pdfs(pypdf, exam_sources, exam_pdf)
        answer_pages = _merge_pdfs(pypdf, answer_sources, answers_pdf)
    except RuntimeError as e:
        _fail(str(e))

    result = {
        "ok": True,
        "selected": selected_info,
        "exam_pdf": str(exam_pdf),
        "answers_pdf": str(answers_pdf),
        "exam_pages": exam_pages,
        "answer_pages": answer_pages,
        "warnings": warnings,
    }
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
