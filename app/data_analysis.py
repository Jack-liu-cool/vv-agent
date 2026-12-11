"""数据文件分析（VV-Agent v3.5）

给聊天直连「分析本机数据文件」用，离线、只读、不联网。依赖 vendored openpyxl / xlsxwriter /
numpy / matplotlib（以及 xlrd，可选读取 .xls）。

主要入口：
    load_table(path)                 # xlsx/xls/csv -> {sheets: [{name, rows, headers}]}
    summarize_table(path)            # 每张表的行数/列/数值统计/前 20 行预览
    qpcr_analysis(path)              # qPCR 结果（xlsx）分组统计 + ΔCt/ΔΔCt/2^-ΔΔCt
    make_charts(path_or_result, out_dir)  # 生成 Ct 分布/分组均值±SD/相对表达图
    analyze_file(path, out_dir)      # 总入口：自动识别类型 -> {ok,type,summary,charts,report_text}

安全：只读输入文件；图表只写到 out_dir；限制单表 5000 行 / 100 列，超出截断并在结果里标记。
"""

from __future__ import annotations

import csv
import datetime as _dt
import io
import json
import math
import os
import re
import sys
import time
import warnings
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
VENDOR_DIR = BASE_DIR / "app" / "vendor"
DEFAULT_OUT_DIR = BASE_DIR / "outbox" / "analysis"

MAX_ROWS = 5000
MAX_COLS = 100

# 判读 qPCR 表格时的关键词
_HEADER_HINTS = (
    "孔位", "孔", "内容", "样品", "样本", "组别", "分组", "目标", "基因", "ct",
    "tm", "熔解", "相对丰度", "相对表达", "标准", "特征",
)
_REF_KEYWORDS = ("16s", "gapdh", "actb", "β-actin", "beta-actin", "内参", "参考", "reference")
_TARGET_KEYWORDS = ("目标", "目的", "target", "gene", "靶标")
_EXCLUDED_GROUPS = ("标准", "standard", "std", "ntc", "空", "blank", "空白", "阴性", "negative")
_CONTROL_PATTERN = re.compile(
    r"正常|对照|control|ctrl|空白|ck|nc|mock|0\s*d|0\s*天|day\s*0|第0天", re.IGNORECASE
)


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def _ensure_vendor_on_path() -> None:
    vendor = str(VENDOR_DIR)
    if vendor not in sys.path:
        sys.path.insert(0, vendor)


def _to_float(value):
    """把单元格转成 float；无法解析（空/ND/Undetermined 等）返回 None。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return None
        return float(value)
    text = str(value).strip().replace("\u3000", " ").replace(",", "")
    if not text:
        return None
    text = text.replace("%", "")
    try:
        return float(text)
    except ValueError:
        return None


def _is_number(value) -> bool:
    return _to_float(value) is not None


def _cell_json(value):
    """把单元格转成 JSON 友好的值。"""
    if value is None:
        return None
    if isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    if isinstance(value, (_dt.datetime, _dt.date, _dt.time)):
        return value.isoformat()
    return str(value)


def _normalize_headers(row) -> list:
    headers = []
    used = {}
    for index, cell in enumerate(row):
        name = "" if cell is None else str(cell).strip()
        if not name:
            name = "列{0}".format(index + 1)
        if name in used:
            used[name] += 1
            name = "{0}_{1}".format(name, used[name])
        else:
            used[name] = 1
        headers.append(name)
    return headers


def _row_is_empty(row) -> bool:
    return all(cell is None or (isinstance(cell, str) and not cell.strip()) for cell in row)


def _header_score(row) -> int:
    text = " ".join("" if cell is None else str(cell).lower() for cell in row)
    return sum(1 for hint in _HEADER_HINTS if hint in text)


def _find_header_row(rows, max_scan: int = 15, min_score: int = 3) -> int:
    """在前若干行里找最像表头的一行；找不到就返回 0（正常导出的第一行就是表头）。"""
    best_index = 0
    best_score = -1
    for index, row in enumerate(rows[:max_scan]):
        if _row_is_empty(row):
            continue
        score = _header_score(row)
        if score > best_score:
            best_score = score
            best_index = index
    return best_index if best_score >= min_score else 0


def _safe_stem(path) -> str:
    stem = Path(path).stem
    text = re.sub(r"[^0-9A-Za-z_\u4e00-\u9fff-]+", "_", stem).strip("_")
    return text[:60] or "data"


# ---------------------------------------------------------------------------
# 读取表格
# ---------------------------------------------------------------------------

def _read_xlsx_sheets(path: Path, max_rows: int, max_cols: int) -> list:
    _ensure_vendor_on_path()
    import openpyxl  # noqa: WPS433 - lazy import

    workbook = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
    sheets = []
    try:
        for worksheet in workbook.worksheets:
            rows = []
            truncated = False
            total_rows = 0
            for row in worksheet.iter_rows(values_only=True):
                total_rows += 1
                if len(rows) <= max_rows:
                    rows.append([_cell_json(cell) for cell in list(row)[:max_cols]])
                else:
                    truncated = True
            sheets.append({
                "name": worksheet.title,
                "rows": rows,
                "total_rows_available": total_rows,
                "truncated": truncated,
            })
    finally:
        workbook.close()
    return sheets


def _read_xls_sheets(path: Path, max_rows: int, max_cols: int) -> list:
    _ensure_vendor_on_path()
    import xlrd  # noqa: WPS433 - lazy import

    book = xlrd.open_workbook(str(path))
    sheets = []
    for sheet in book.sheets():
        rows = []
        truncated = False
        for row_index in range(min(sheet.nrows, max_rows + 1)):
            rows.append([_cell_json(value) for value in sheet.row_values(row_index)[:max_cols]])
        if sheet.nrows > max_rows + 1:
            truncated = True
        sheets.append({
            "name": sheet.name,
            "rows": rows,
            "total_rows_available": sheet.nrows,
            "truncated": truncated,
        })
    return sheets


def _read_csv_sheets(path: Path, max_rows: int, max_cols: int) -> list:
    raw = path.read_bytes()
    text = None
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "gbk", "latin-1"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("无法识别 CSV 编码：{0}".format(path))
    sample = text[:8192]
    delimiter = ","
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delimiter = dialect.delimiter
    except csv.Error:
        if "\t" in sample:
            delimiter = "\t"
        elif ";" in sample:
            delimiter = ";"
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows = []
    truncated = False
    total = 0
    for row in reader:
        total += 1
        if len(rows) <= max_rows:
            rows.append([_cell_json(cell) for cell in row[:max_cols]])
        else:
            truncated = True
    return [{
        "name": path.stem,
        "rows": rows,
        "total_rows_available": total,
        "truncated": truncated,
    }]


def load_table(path) -> dict:
    """读取 xlsx/xls/csv 为 {sheets: [{name, rows, headers}]}（最多 5000 行/100 列）。"""
    file_path = Path(str(path)).expanduser().resolve()
    if not file_path.exists():
        raise FileNotFoundError("文件不存在：{0}".format(file_path))
    suffix = file_path.suffix.lower()
    warnings_list = []
    if suffix in (".xlsx", ".xlsm"):
        sheets = _read_xlsx_sheets(file_path, MAX_ROWS, MAX_COLS)
        file_type = "xlsx"
    elif suffix == ".xls":
        sheets = _read_xls_sheets(file_path, MAX_ROWS, MAX_COLS)
        file_type = "xls"
    elif suffix in (".csv", ".tsv", ".txt"):
        sheets = _read_csv_sheets(file_path, MAX_ROWS, MAX_COLS)
        file_type = "csv"
    else:
        raise ValueError("暂不支持的文件类型：{0}（支持 xlsx/xls/csv）".format(suffix or "(无扩展名)"))

    normalized = []
    for sheet in sheets:
        rows = sheet.get("rows") or []
        if not rows:
            normalized.append({"name": sheet.get("name", ""), "rows": [], "headers": [], "total_rows": 0, "truncated": False})
            continue
        header_index = 0
        # 少数导出会在表头上方放标题行：只有首行完全没有列特征时才向后找
        if _header_score(rows[0]) == 0:
            header_index = _find_header_row(rows)
        headers = _normalize_headers(rows[header_index])
        data_rows = rows[header_index + 1:]
        if sheet.get("truncated"):
            warnings_list.append("工作表「{0}」超过 {1} 行，已截断为前 {1} 行".format(sheet.get("name"), MAX_ROWS))
        normalized.append({
            "name": sheet.get("name", ""),
            "rows": data_rows,
            "headers": headers,
            "total_rows": len(data_rows),
            "truncated": bool(sheet.get("truncated")),
        })
    return {
        "path": str(file_path),
        "file_name": file_path.name,
        "type": file_type,
        "sheets": normalized,
        "warnings": warnings_list,
    }


# ---------------------------------------------------------------------------
# 表格概览
# ---------------------------------------------------------------------------

def _numeric_column_stats(values: list) -> dict:
    numbers = [value for value in values if value is not None]
    if not numbers:
        return {}
    _ensure_vendor_on_path()
    import numpy as np  # noqa: WPS433 - lazy import

    array = np.array(numbers, dtype=float)
    return {
        "count": int(array.size),
        "min": round(float(np.min(array)), 4),
        "max": round(float(np.max(array)), 4),
        "mean": round(float(np.mean(array)), 4),
        "median": round(float(np.median(array)), 4),
        "sd": round(float(np.std(array, ddof=1)), 4) if array.size > 1 else 0.0,
    }


def summarize_table(path) -> dict:
    """每张表返回行数/列名/数值列统计/前 20 行预览。"""
    table = load_table(path)
    sheets_summary = []
    warnings_list = list(table.get("warnings") or [])
    for sheet in table["sheets"]:
        headers = sheet["headers"]
        rows = sheet["rows"]
        column_values = {header: [] for header in headers}
        for row in rows:
            for index, header in enumerate(headers):
                if index < len(row):
                    column_values[header].append(_to_float(row[index]))
        numeric = {}
        for header, values in column_values.items():
            stats = _numeric_column_stats(values)
            if stats:
                numeric[header] = stats
        preview = []
        for row in rows[:20]:
            item = {}
            for index, header in enumerate(headers):
                item[header] = row[index] if index < len(row) else None
            preview.append(item)
        sheets_summary.append({
            "name": sheet["name"],
            "total_rows": sheet["total_rows"],
            "columns": headers,
            "numeric": numeric,
            "preview": preview,
            "truncated": sheet["truncated"],
        })
    return {
        "ok": True,
        "path": table["path"],
        "file_name": table["file_name"],
        "type": table["type"],
        "sheets": sheets_summary,
        "warnings": warnings_list,
    }


# ---------------------------------------------------------------------------
# qPCR 解析
# ---------------------------------------------------------------------------

def _col_index(headers: list, include=(), exclude=()):
    """按关键词找列下标（include 全部命中 / exclude 任一命中则排除）。"""
    for index, header in enumerate(headers):
        text = str(header).lower()
        includes = (include,) if isinstance(include, str) else tuple(include)
        if not all(keyword.lower() in text for keyword in includes):
            continue
        excludes = (exclude,) if isinstance(exclude, str) else tuple(exclude or ())
        if any(keyword.lower() in text for keyword in excludes):
            continue
        return index
    return None


def _first_col(*indices):
    """返回第一个非 None 的列下标（列 0 也是合法值，不能用 or 链）。"""
    for index in indices:
        if index is not None:
            return index
    return None


def _cell(row, index):
    if index is None or index >= len(row):
        return None
    return row[index]


def _derive_group(sample_name: str) -> str:
    """从样品名推组别：'正常1' -> '正常'，'定植5-目标' 的样名已经是 '定植5'。"""
    text = str(sample_name).strip()
    match = re.match(r"^([^\d]+?)[\s\-_]*\d", text)
    if match:
        return match.group(1).strip()
    return re.sub(r"[\d\s\-_]+$", "", text) or text


def _detect_control_group(group_names: list):
    for name in group_names:
        if _CONTROL_PATTERN.search(str(name)):
            return name
    return None


def _mean(values: list):
    numbers = [value for value in values if value is not None]
    if not numbers:
        return None
    return sum(numbers) / len(numbers)


def _sd(values: list):
    numbers = [value for value in values if value is not None]
    if len(numbers) < 2:
        return 0.0 if numbers else None
    avg = sum(numbers) / len(numbers)
    variance = sum((value - avg) ** 2 for value in numbers) / (len(numbers) - 1)
    return math.sqrt(variance)


def _round(value, digits: int = 2):
    if value is None:
        return None
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    number = float(value)
    # 像 2^-ΔCt 这种 1e-7 量级的数，用普通四舍五入会变成 0，改成保留有效数字
    if number != 0 and abs(number) < 10 ** (-digits):
        return float("{0:.4e}".format(number))
    return round(number, digits)


def _classify_sheet(headers: list) -> str:
    text_headers = [str(header).lower() for header in headers]
    joined = " ".join(text_headers)
    has_well = any(keyword in joined for keyword in ("孔位", "孔"))
    has_content = any(keyword in joined for keyword in ("内容", "样品", "样本", "名称"))
    has_ct = any("ct" in header or "cq" in header for header in text_headers)
    has_group = any(keyword in header for header in text_headers for keyword in ("组别", "分组", "处理", "group"))
    has_fold = any(keyword in joined for keyword in ("相对丰度", "相对表达", "2^-", "倍数", "fold"))
    if has_well and has_content and has_ct:
        return "well"
    if has_group and (has_ct or has_fold):
        return "relative"
    if "标准" in joined and has_ct:
        return "standards"
    if any(keyword in joined for keyword in ("指标", "汇总", "summary")):
        return "summary"
    return "table"


def _parse_well_sheet(sheet: dict, warnings_list: list) -> dict:
    headers = sheet["headers"]
    rows = sheet["rows"]
    content_col = _first_col(
        _col_index(headers, include=("内容",)),
        _col_index(headers, include=("样品",)),
        _col_index(headers, include=("样本",)),
        _col_index(headers, include=("名称",)),
    )
    ct_col = _first_col(
        _col_index(headers, include=("ct",), exclude=("tm", "熔解")),
        _col_index(headers, include=("cq",)),
    )
    tm_col = _col_index(headers, include=("tm",))
    note_col = _col_index(headers, include=("备注",))
    if content_col is None or ct_col is None:
        warnings_list.append("工作表「{0}」看起来是孔位数据，但找不到『内容』或『Ct』列，已跳过".format(sheet["name"]))
        return {}

    standards = []
    samples = {}
    skipped = 0
    blank_count = 0
    for row in rows:
        content_raw = _cell(row, content_col)
        if content_raw is None or not str(content_raw).strip():
            continue
        content = str(content_raw).strip()
        lowered = content.lower()
        ct_value = _to_float(_cell(row, ct_col))
        if any(keyword in lowered for keyword in _EXCLUDED_GROUPS):
            if "标准" in lowered or "standard" in lowered or "std" in lowered:
                if ct_value is not None:
                    standards.append({"content": content, "ct": _round(ct_value, 3), "tm": _round(_to_float(_cell(row, tm_col)), 2)})
            else:
                blank_count += 1
            continue

        assay_kind = None
        if any(keyword in lowered for keyword in _REF_KEYWORDS):
            assay_kind = "reference"
        elif any(keyword in lowered for keyword in _TARGET_KEYWORDS):
            assay_kind = "target"

        sample = content
        if "-" in content:
            head, tail = content.rsplit("-", 1)
            tail_lower = tail.lower()
            if any(keyword in tail_lower for keyword in _REF_KEYWORDS):
                sample, assay_kind = head.strip(), "reference"
            elif any(keyword in tail_lower for keyword in _TARGET_KEYWORDS):
                sample, assay_kind = head.strip(), "target"
        if not sample:
            continue
        if assay_kind is None:
            assay_kind = "unknown"
        if ct_value is None:
            skipped += 1
            continue
        entry = samples.setdefault(sample, {"sample": sample, "group": _derive_group(sample), "target": [], "reference": [], "unknown": []})
        entry[assay_kind].append(ct_value)

    if skipped:
        warnings_list.append("工作表「{0}」有 {1} 个孔的 Ct 无法解析（如 Undetermined/空），已跳过".format(sheet["name"], skipped))
    if blank_count:
        warnings_list.append("工作表「{0}」剔除 NTC/空孔 {1} 个（不计入分组统计）".format(sheet["name"], blank_count))

    sample_rows = []
    for sample, entry in samples.items():
        target_values = entry["target"]
        ref_values = entry["reference"]
        target_mean = _mean(target_values)
        ref_mean = _mean(ref_values)
        if target_mean is None and ref_mean is None:
            continue
        dct = None
        if target_mean is not None and ref_mean is not None:
            dct = target_mean - ref_mean
        sample_rows.append({
            "sample": sample,
            "group": entry["group"],
            "n_target": len(target_values),
            "n_reference": len(ref_values),
            "target_ct": _round(target_mean, 3),
            "target_ct_sd": _round(_sd(target_values), 3),
            "reference_ct": _round(ref_mean, 3),
            "reference_ct_sd": _round(_sd(ref_values), 3),
            "dct": _round(dct, 3),
        })
    if not sample_rows:
        return {}
    return _build_group_result(
        sheet_name=sheet["name"],
        group_by="内容/样品",
        sample_rows=sample_rows,
        standards=standards,
        warnings_list=warnings_list,
        has_reference=any(row["reference_ct"] is not None for row in sample_rows),
    )


def _parse_relative_sheet(sheet: dict, warnings_list: list) -> dict:
    headers = sheet["headers"]
    rows = sheet["rows"]
    sample_col = _first_col(
        _col_index(headers, include=("样品",)),
        _col_index(headers, include=("样本",)),
        _col_index(headers, include=("小鼠",)),
        _col_index(headers, include=("名称",)),
    )
    group_col = _first_col(
        _col_index(headers, include=("组别",)),
        _col_index(headers, include=("分组",)),
        _col_index(headers, include=("处理",)),
    )
    target_col = _first_col(
        _col_index(headers, include=("目标", "ct")),
        _col_index(headers, include=("目的", "ct")),
        _col_index(headers, include=("靶", "ct")),
        _col_index(headers, include=("ct",), exclude=(
            "tm", "熔解", "16s", "gapdh", "actb", "内参", "参考", "dct", "δct",
            "delta", "相对", "倍数", "fold", "sd",
        )),
    )
    ref_col = _first_col(
        _col_index(headers, include=("16s", "ct")),
        _col_index(headers, include=("gapdh",)),
        _col_index(headers, include=("actb",)),
        _col_index(headers, include=("内参",)),
        _col_index(headers, include=("参考",)),
    )
    dct_col = _first_col(
        _col_index(headers, include=("dct",)),
        _col_index(headers, include=("δct",)),
        _col_index(headers, include=("delta", "ct")),
    )
    ddct_col = _first_col(
        _col_index(headers, include=("ddct",)),
        _col_index(headers, include=("δδct",)),
        _col_index(headers, include=("delta", "delta")),
    )
    fold_col = _first_col(
        _col_index(headers, include=("相对丰度",)),
        _col_index(headers, include=("相对表达",)),
        _col_index(headers, include=("fold",)),
        _col_index(headers, include=("倍数",)),
        _col_index(headers, include=("2^-",)),
        _col_index(headers, include=("表达量",)),
    )
    if group_col is None and sample_col is not None:
        group_col = sample_col
    if group_col is None and sample_col is None:
        warnings_list.append("工作表「{0}」看起来是相对定量表，但找不到『样品』/『组别』列，已跳过".format(sheet["name"]))
        return {}

    sample_rows = []
    for row in rows:
        sample_raw = _cell(row, sample_col) if sample_col is not None else None
        group_raw = _cell(row, group_col) if group_col is not None else None
        sample = "" if sample_raw is None else str(sample_raw).strip()
        group = "" if group_raw is None else str(group_raw).strip()
        if not sample and not group:
            break  # 空行 = 数据区结束（后面通常是附带的二次汇总表）
        if sample in ("组别", "样品", "样本", "分组", "处理") or group.lower() in ("n", "均值", "sd", "mean"):
            break  # 识别到尾部二次汇总表的表头，停止解析
        target = _to_float(_cell(row, target_col))
        ref = _to_float(_cell(row, ref_col))
        dct = _to_float(_cell(row, dct_col))
        ddct = _to_float(_cell(row, ddct_col))
        fold = _to_float(_cell(row, fold_col))
        if target is None and dct is None and fold is None:
            continue
        if dct is None and target is not None and ref is not None:
            dct = target - ref
        sample_rows.append({
            "sample": sample or group,
            "group": group or _derive_group(sample),
            "n_target": 1,
            "n_reference": 1 if ref is not None else 0,
            "target_ct": _round(target, 3),
            "target_ct_sd": None,
            "reference_ct": _round(ref, 3),
            "reference_ct_sd": None,
            "dct": _round(dct, 3),
            "ddct": _round(ddct, 3),
            "fold_given": _round(fold, 6) if fold is not None else None,
        })
    if not sample_rows:
        return {}
    return _build_group_result(
        sheet_name=sheet["name"],
        group_by="组别",
        sample_rows=sample_rows,
        standards=[],
        warnings_list=warnings_list,
        has_reference=any(row["reference_ct"] is not None for row in sample_rows),
    )


def _build_group_result(sheet_name, group_by, sample_rows, standards, warnings_list, has_reference) -> dict:
    sample_rows = [row for row in sample_rows if row.get("group")]
    groups = {}
    for row in sample_rows:
        groups.setdefault(row["group"], []).append(row)
    group_names = list(groups.keys())
    control_group = _detect_control_group(group_names)
    if has_reference is False:
        warnings_list.append("工作表「{0}」没有识别到内参基因列（16S/GAPDH/ACTB 等），只做描述统计，不计算 ΔCt/相对表达".format(sheet_name))

    # 对照组 ΔCt 均值 -> ΔΔCt / 2^-ΔΔCt
    control_dct_mean = None
    if control_group and control_group in groups:
        control_dct_mean = _mean([row.get("dct") for row in groups[control_group]])

    group_rows = []
    for name, rows in groups.items():
        target_values = [row.get("target_ct") for row in rows]
        ref_values = [row.get("reference_ct") for row in rows]
        dct_values = [row.get("dct") for row in rows]
        folds = [row["fold_given"] for row in rows if row.get("fold_given") is not None]
        ddcts = [row["ddct"] for row in rows if row.get("ddct") is not None]
        if not ddcts and control_dct_mean is not None:
            for row in rows:
                dct = row.get("dct")
                if dct is not None:
                    ddcts.append(dct - control_dct_mean)
        if not folds and control_dct_mean is not None:
            folds = [math.pow(2.0, -ddct) for ddct in ddcts]
        mean_fold = _mean(folds)
        group_rows.append({
            "name": name,
            "n": len(rows),
            "mean_ct": _round(_mean(target_values), 3),
            "sd_ct": _round(_sd(target_values), 3),
            "mean_reference_ct": _round(_mean(ref_values), 3),
            "sd_reference_ct": _round(_sd(ref_values), 3),
            "mean_dct": _round(_mean(dct_values), 3),
            "sd_dct": _round(_sd(dct_values), 3),
            "mean_ddct": _round(_mean(ddcts), 3),
            "sd_ddct": _round(_sd(ddcts), 3),
            "mean_fold": _round(mean_fold, 6),
            "sd_fold": _round(_sd(folds), 6),
            "median_fold": _round(sorted(folds)[len(folds) // 2], 6) if folds else None,
        })

    fold_block = None
    if group_rows and any(row["mean_fold"] is not None for row in group_rows):
        control_fold = None
        if control_group:
            for row in group_rows:
                if row["name"] == control_group:
                    control_fold = row["mean_fold"]
                    break
        fold_groups = []
        for row in group_rows:
            if row["mean_fold"] is None:
                continue
            fold_vs_control = None
            if control_fold:
                fold_vs_control = row["mean_fold"] / control_fold
            fold_groups.append({
                "name": row["name"],
                "n": row["n"],
                "mean_ddct": row["mean_ddct"],
                "mean_fold": row["mean_fold"],
                "sd_fold": row["sd_fold"],
                "fold_vs_control": _round(fold_vs_control, 4),
            })
        if fold_groups:
            fold_block = {
                "sheet": sheet_name,
                "control_group": control_group,
                "groups": fold_groups,
            }

    if not control_group and any(row.get("dct") is not None for row in sample_rows):
        warnings_list.append("工作表「{0}」没有识别到对照组（正常/对照/0d/Control 等），未计算 ΔΔCt/相对表达".format(sheet_name))

    return {
        "sheet": sheet_name,
        "group_by": group_by,
        "has_reference": bool(has_reference),
        "control_group": control_group,
        "samples": sample_rows,
        "groups": group_rows,
        "standards": standards,
        "fold_change": fold_block,
    }


def _parse_standards_sheet(sheet: dict) -> dict:
    headers = sheet["headers"]
    rows = sheet["rows"]
    std_col = _col_index(headers, include=("标准",))
    ct_col = _col_index(headers, include=("ct",))
    if std_col is None or ct_col is None:
        return {}
    points = []
    for row in rows:
        standard = _cell(row, std_col)
        ct_value = _to_float(_cell(row, ct_col))
        if standard is None or ct_value is None:
            continue
        points.append({"standard": str(standard), "ct": _round(ct_value, 3)})
    return {"sheet": sheet["name"], "points": points} if points else {}


def _parse_summary_sheet(sheet: dict) -> dict:
    headers = sheet["headers"]
    rows = sheet["rows"]
    if not headers or not rows:
        return {}
    key_col = _col_index(headers, include=("指标",))
    if key_col is None:
        key_col = 0
    result = {}
    for row in rows:
        key = _cell(row, key_col)
        if key is None or not str(key).strip():
            continue
        values = {}
        for index, header in enumerate(headers):
            if index == key_col:
                continue
            value = _cell(row, index)
            if value is None:
                continue
            number = _to_float(value)
            values[header] = _round(number, 6) if number is not None else str(value)
        if values:
            result[str(key).strip()] = values
    return {"sheet": sheet["name"], "rows": result} if result else {}


def qpcr_analysis(
    path,
    *,
    reference_gene: str = None,
    control_group: str = None,
) -> dict:
    """分析 qPCR 导出的 Excel（xlsx）：逐孔数据 / 相对定量 / 相对丰度 等格式自动识别。

    返回：
        {ok, kind:"qpcr", file, summary, groups, fold_change, warnings}
    """
    file_path = Path(str(path)).expanduser().resolve()
    table = load_table(file_path)
    warnings_list = list(table.get("warnings") or [])
    analyses = []
    standards_list = []
    summary_sheets = []
    for sheet in table["sheets"]:
        kind = _classify_sheet(sheet["headers"])
        if kind == "well":
            parsed = _parse_well_sheet(sheet, warnings_list)
        elif kind == "relative":
            parsed = _parse_relative_sheet(sheet, warnings_list)
        elif kind == "standards":
            parsed = _parse_standards_sheet(sheet)
            if parsed:
                standards_list.append(parsed)
            continue
        elif kind == "summary":
            parsed = _parse_summary_sheet(sheet)
            if parsed:
                summary_sheets.append(parsed)
            continue
        else:
            continue
        if parsed:
            analyses.append(parsed)

    # 参数覆盖：手动指定参考基因/对照组
    if control_group:
        for analysis in analyses:
            analysis["control_group"] = control_group
    if reference_gene:
        for analysis in analyses:
            analysis["has_reference"] = True

    fold_blocks = [analysis["fold_change"] for analysis in analyses if analysis.get("fold_change")]
    fold_change = fold_blocks[0] if fold_blocks else None
    if fold_change and control_group:
        fold_change["control_group"] = control_group

    used_reference_genes = []
    for analysis in analyses:
        if analysis.get("has_reference"):
            for sample in analysis.get("samples", []):
                if sample.get("reference_ct") is not None:
                    used_reference_genes.append("16S/GAPDH/ACTB（表内）")
                    break
    # 参考基因推断：先看列名（如「16S Ct」），再看孔位数据里的内参记录
    reference_names = set()
    for sheet in table["sheets"]:
        joined = " ".join(str(header) for header in sheet["headers"]).lower()
        for keyword in ("16s", "gapdh", "actb"):
            if keyword in joined:
                reference_names.add(keyword.upper())
    if not reference_names:
        for analysis in analyses:
            if analysis.get("has_reference"):
                reference_names.add("16S/内参")
                break

    unique_samples = set()
    unique_groups = set()
    for analysis in analyses:
        for sample in analysis.get("samples") or []:
            name = str(sample.get("sample") or "").strip()
            if name:
                unique_samples.add(name)
        for group in analysis.get("groups") or []:
            name = str(group.get("name") or "").strip()
            if name:
                unique_groups.add(name)
    summary = {
        "file_name": table["file_name"],
        "file_type": table["type"],
        "sheets": [
            {
                "name": analysis["sheet"],
                "kind": "well" if analysis["group_by"] != "组别" else "relative",
                "n_samples": len(analysis.get("samples") or []),
                "n_groups": len(analysis.get("groups") or []),
                "control_group": analysis.get("control_group"),
                "has_reference": bool(analysis.get("has_reference")),
            }
            for analysis in analyses
        ],
        "samples_total": len(unique_samples),
        "groups_total": len(unique_groups),
        "reference_gene": reference_gene or (", ".join(sorted(reference_names)) if reference_names else None),
        "control_group": (fold_change or {}).get("control_group") or (analyses[0]["control_group"] if analyses else None),
        "standards_sheets": [item["sheet"] for item in standards_list],
        "summary_sheets": [item["sheet"] for item in summary_sheets],
    }
    if summary_sheets:
        summary["overview"] = summary_sheets
    if standards_list:
        summary["standard_curves"] = standards_list

    if not analyses:
        warnings_list.append("没有识别到 qPCR 数据表（逐孔数据/相对定量/相对丰度），请确认这是 CFX/QuantStudio 导出的 Excel")
    return {
        "ok": bool(analyses),
        "kind": "qpcr",
        "file": str(file_path),
        "file_name": table["file_name"],
        "summary": summary,
        "groups": analyses,
        "fold_change": fold_change,
        "warnings": warnings_list,
    }


# ---------------------------------------------------------------------------
# 图表
# ---------------------------------------------------------------------------

_CHART_FONT_CANDIDATES = ("Microsoft YaHei", "Microsoft YaHei UI", "SimHei", "Noto Sans CJK SC", "Source Han Sans SC", "DejaVu Sans")


def _setup_matplotlib():
    """配置无界面后端 + 中文字体（微软雅黑优先），返回 matplotlib。"""
    _ensure_vendor_on_path()
    cache_dir = Path(os.environ.get("MPLCONFIGDIR") or (BASE_DIR / "runtime" / "matplotlib-cache"))
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        os.environ["MPLCONFIGDIR"] = str(cache_dir)
    except OSError:
        pass
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        import matplotlib
        matplotlib.use("Agg", force=True)
        from matplotlib import font_manager, rcParams
        installed = {font.name for font in font_manager.fontManager.ttflist}
        chosen = None
        for candidate in _CHART_FONT_CANDIDATES:
            if candidate in installed:
                chosen = candidate
                break
        rcParams["font.sans-serif"] = [chosen] if chosen else ["DejaVu Sans"]
        rcParams["axes.unicode_minus"] = False
        rcParams["figure.dpi"] = 110
    return matplotlib


def _figure_to_png(fig, path: Path) -> str:
    import matplotlib.pyplot as plt

    path.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(str(path), bbox_inches="tight")
    plt.close(fig)
    return str(path)


def _pick_chart_analysis(analysis) -> dict | None:
    if isinstance(analysis, dict) and analysis.get("kind") == "qpcr":
        candidates = analysis.get("groups") or []
    elif isinstance(analysis, dict) and "groups" in analysis and "summary" in analysis:
        candidates = analysis.get("groups") or []
    else:
        candidates = []
    if not candidates:
        return None
    # 优先带内参/相对表达的表
    for item in candidates:
        if item.get("fold_change"):
            return item
    return candidates[0]


def make_charts(source, out_dir=None) -> list:
    """生成 2~4 张 qPCR 图（Ct 分布 / 分组均值±SD / 相对表达），返回 PNG 路径列表。"""
    from pathlib import Path as _Path

    if isinstance(source, (str, _Path)):
        analysis = qpcr_analysis(source)
    else:
        analysis = source
    out_path = Path(str(out_dir)) if out_dir else DEFAULT_OUT_DIR
    out_path.mkdir(parents=True, exist_ok=True)
    item = _pick_chart_analysis(analysis)
    if not item:
        return []
    _setup_matplotlib()
    import matplotlib.pyplot as plt  # noqa: F401 - used by helpers
    import numpy as np

    stem = _safe_stem((analysis or {}).get("file_name") or "qpcr")
    charts = []
    groups = item.get("groups") or []
    samples = item.get("samples") or []
    control_group = item.get("control_group")
    fold = item.get("fold_change")

    # 1) 分组 Ct 均值 ± SD（目标基因 + 内参）
    if groups:
        names = [row["name"] for row in groups]
        means = [row["mean_ct"] if row["mean_ct"] is not None else 0 for row in groups]
        sds = [row["sd_ct"] if row["sd_ct"] is not None else 0 for row in groups]
        ref_means = [row["mean_reference_ct"] for row in groups]
        fig, ax = plt.subplots(figsize=(7.2, 4.2))
        x = np.arange(len(names))
        width = 0.38
        ax.bar(x - width / 2, means, width, yerr=sds, capsize=4, label="目标基因 Ct", color="#3fb6a8")
        if any(value is not None for value in ref_means):
            ref_values = [value if value is not None else 0 for value in ref_means]
            ref_sds = [row["sd_reference_ct"] if row["sd_reference_ct"] is not None else 0 for row in groups]
            ax.bar(x + width / 2, ref_values, width, yerr=ref_sds, capsize=4, label="内参基因 Ct", color="#6b8cff")
        ax.set_xticks(x)
        ax.set_xticklabels(names, rotation=0)
        ax.set_ylabel("Ct 值")
        ax.set_title("分组 Ct 均值 ± SD")
        ax.legend()
        charts.append(_figure_to_png(fig, out_path / "{0}_ct_by_group.png".format(stem)))

    # 2) 目标基因 Ct 分布
    target_values = [row.get("target_ct") for row in samples if row.get("target_ct") is not None]
    if len(target_values) >= 2:
        fig, ax = plt.subplots(figsize=(7.2, 4.2))
        ax.hist(target_values, bins=min(12, max(4, len(target_values) // 2)), color="#6b8cff", edgecolor="white")
        ax.set_xlabel("目标基因 Ct")
        ax.set_ylabel("样本数")
        ax.set_title("目标基因 Ct 分布（n={0}）".format(len(target_values)))
        charts.append(_figure_to_png(fig, out_path / "{0}_ct_distribution.png".format(stem)))

    # 3) 相对表达柱状图（对照=1）
    if fold and fold.get("groups"):
        names = [row["name"] for row in fold["groups"]]
        values = [row["mean_fold"] if row["mean_fold"] is not None else 0 for row in fold["groups"]]
        errors = [row["sd_fold"] if row.get("sd_fold") is not None else 0 for row in fold["groups"]]
        fig, ax = plt.subplots(figsize=(7.2, 4.2))
        x = np.arange(len(names))
        colors = ["#8f9bb3" if name == control_group else "#ff9f6b" for name in names]
        if control_group:
            relative = []
            control_value = None
            for name, value in zip(names, values):
                if name == control_group:
                    control_value = value or 1
            for value in values:
                relative.append(value / control_value if control_value else value)
            ax.bar(x, relative, yerr=[err / control_value if control_value else err for err in errors], capsize=4, color=colors)
            ax.axhline(1.0, color="#999999", linestyle="--", linewidth=1)
            ax.set_ylabel("相对表达量（对照=1）")
        else:
            ax.bar(x, values, yerr=errors, capsize=4, color=colors)
            ax.set_ylabel("2^-ΔΔCt / 相对丰度")
        ax.set_xticks(x)
        ax.set_xticklabels(names)
        ax.set_title("相对表达量（ΔΔCt 法）")
        charts.append(_figure_to_png(fig, out_path / "{0}_relative_expression.png".format(stem)))

    # 4) 目标 vs 内参 Ct 散点
    pairs = [(row.get("target_ct"), row.get("reference_ct")) for row in samples]
    pairs = [(target, ref) for target, ref in pairs if target is not None and ref is not None]
    if len(pairs) >= 3:
        fig, ax = plt.subplots(figsize=(5.2, 4.4))
        ax.scatter([ref for _, ref in pairs], [target for target, _ in pairs], color="#3fb6a8", alpha=0.8)
        ax.set_xlabel("内参基因 Ct")
        ax.set_ylabel("目标基因 Ct")
        ax.set_title("Ct 散点（ΔCt 越大表达越低）")
        charts.append(_figure_to_png(fig, out_path / "{0}_ct_scatter.png".format(stem)))

    return charts


def _make_table_charts(summary: dict, out_dir, stem: str) -> list:
    """普通表格的简易图：最多 2 个数值列画直方图。"""
    numeric_columns = []
    for sheet in summary.get("sheets") or []:
        for column, stats in (sheet.get("numeric") or {}).items():
            numeric_columns.append((sheet, column, stats))
    if not numeric_columns:
        return []
    _setup_matplotlib()
    import matplotlib.pyplot as plt

    out_path = Path(str(out_dir))
    out_path.mkdir(parents=True, exist_ok=True)
    charts = []
    for sheet, column, _stats in numeric_columns[:2]:
        values = []
        headers = sheet.get("columns") or []
        if column not in headers:
            continue
        index = headers.index(column)
        for row in sheet.get("preview") or []:
            number = _to_float(row.get(column))
            if number is not None:
                values.append(number)
        if len(values) < 3:
            continue
        fig, ax = plt.subplots(figsize=(6.4, 3.8))
        ax.hist(values, bins=min(10, max(3, len(values) // 2)), color="#6b8cff", edgecolor="white")
        ax.set_xlabel(column)
        ax.set_ylabel("频数")
        ax.set_title("「{0}」{1} 分布".format(sheet.get("name", ""), column))
        charts.append(_figure_to_png(fig, out_path / "{0}_{1}_{2}.png".format(stem, _safe_stem(sheet.get("name", "")), _safe_stem(column))))
    return charts


# ---------------------------------------------------------------------------
# 总入口 + 中文报告
# ---------------------------------------------------------------------------

def _fmt(value, digits: int = 2, default: str = "-") -> str:
    if value is None:
        return default
    try:
        number = float(value)
        if number != 0 and abs(number) < 10 ** (-digits):
            return "{0:.3e}".format(number)
        return "{0:.{1}f}".format(number, digits)
    except (TypeError, ValueError):
        return str(value)


def _qpcr_report_text(analysis: dict, charts: list) -> str:
    summary = analysis.get("summary") or {}
    lines = []
    lines.append("【qPCR 分析】{0}".format(analysis.get("file_name") or summary.get("file_name") or "数据文件"))
    sheets = summary.get("sheets") or []
    if sheets:
        lines.append("识别到的数据表：" + "；".join(
            "{0}（{1} 样本 / {2} 组）".format(item.get("name"), item.get("n_samples"), item.get("n_groups"))
            for item in sheets
        ))
    lines.append("样本总数：{0}，分组数：{1}".format(summary.get("samples_total"), summary.get("groups_total")))
    if summary.get("reference_gene"):
        lines.append("参考基因（内参）：{0}".format(summary.get("reference_gene")))
    if summary.get("control_group"):
        lines.append("对照组：{0}".format(summary.get("control_group")))
    for analysis_item in analysis.get("groups") or []:
        group_rows = analysis_item.get("groups") or []
        if not group_rows:
            continue
        lines.append("表「{0}」分组统计（按 {1}）：".format(analysis_item.get("sheet"), analysis_item.get("group_by")))
        for row in group_rows:
            lines.append(
                "  - {0}：n={1}，目标 Ct={2}±{3}，内参 Ct={4}，ΔCt={5}±{6}{7}".format(
                    row.get("name"), row.get("n"),
                    _fmt(row.get("mean_ct")), _fmt(row.get("sd_ct")),
                    _fmt(row.get("mean_reference_ct")), _fmt(row.get("mean_dct")), _fmt(row.get("sd_dct")),
                    "，相对表达={0}".format(_fmt(row.get("mean_fold"), 4)) if row.get("mean_fold") is not None else "",
                )
            )
        standards = analysis_item.get("standards") or []
        if standards:
            lines.append("  标准品孔 {0} 个（已从分组统计中剔除）".format(len(standards)))
    fold = analysis.get("fold_change")
    if fold and fold.get("groups"):
        lines.append("相对表达（ΔΔCt 法，对照={0}）：".format(fold.get("control_group") or "未指定"))
        for row in fold["groups"]:
            lines.append(
                "  - {0}：mean ΔΔCt={1}，2^-ΔΔCt={2}，相对对照倍数={3}".format(
                    row.get("name"), _fmt(row.get("mean_ddct")), _fmt(row.get("mean_fold"), 4),
                    _fmt(row.get("fold_vs_control"), 3),
                )
            )
    if charts:
        lines.append("已生成图表 {0} 张：{1}".format(len(charts), "；".join(Path(item).name for item in charts)))
    for warning in analysis.get("warnings") or []:
        lines.append("提示：" + warning)
    return "\n".join(lines)


def _table_report_text(summary: dict, charts: list) -> str:
    lines = ["【表格分析】{0}".format(summary.get("file_name"))]
    for sheet in summary.get("sheets") or []:
        numeric_names = list((sheet.get("numeric") or {}).keys())
        lines.append("表「{0}」：{1} 行 × {2} 列{3}".format(
            sheet.get("name"), sheet.get("total_rows"), len(sheet.get("columns") or []),
            "，数值列：" + "、".join(numeric_names[:8]) if numeric_names else "",
        ))
        for column, stats in list((sheet.get("numeric") or {}).items())[:6]:
            lines.append("  - {0}：n={1}，均值={2}，中位数={3}，min={4}，max={5}，SD={6}".format(
                column, stats.get("count"), _fmt(stats.get("mean")), _fmt(stats.get("median")),
                _fmt(stats.get("min")), _fmt(stats.get("max")), _fmt(stats.get("sd")),
            ))
    if charts:
        lines.append("已生成图表 {0} 张：{1}".format(len(charts), "；".join(Path(item).name for item in charts)))
    for warning in summary.get("warnings") or []:
        lines.append("提示：" + warning)
    return "\n".join(lines)


def analyze_file(path, out_dir=None) -> dict:
    """总入口：自动识别文件类型并分析，返回 {ok, type, summary, charts, report_text}。"""
    file_path = Path(str(path)).expanduser().resolve()
    if not file_path.exists():
        return {"ok": False, "type": "missing", "summary": {}, "charts": [], "report_text": "文件不存在：{0}".format(file_path)}
    suffix = file_path.suffix.lower()
    out_path = Path(str(out_dir)) if out_dir else DEFAULT_OUT_DIR

    if suffix == ".pcrd":
        try:
            from pcrd import inspect_pcrd  # noqa: WPS433 - app 目录在 sys.path 上
        except ImportError:
            app_dir = str(Path(__file__).resolve().parent)
            if app_dir not in sys.path:
                sys.path.insert(0, app_dir)
            from pcrd import inspect_pcrd  # noqa: WPS433
        info = inspect_pcrd(file_path)
        return {
            "ok": bool(info.get("ok")),
            "type": "pcrd",
            "summary": info,
            "charts": [],
            "report_text": info.get("message") or "PCRD 文件",
        }

    if suffix not in (".xlsx", ".xlsm", ".xls", ".csv", ".tsv", ".txt"):
        return {
            "ok": False,
            "type": "unsupported",
            "summary": {},
            "charts": [],
            "report_text": "暂不支持分析这种文件：{0}（支持 xlsx/xls/csv/pcrd）".format(suffix or "(无扩展名)"),
        }

    try:
        table_summary = summarize_table(file_path)
    except Exception as exc:  # noqa: BLE001 - 读取失败要变成可读提示
        return {
            "ok": False,
            "type": "error",
            "summary": {},
            "charts": [],
            "report_text": "读取表格失败：{0}".format(exc),
        }

    qpcr = None
    try:
        candidate = qpcr_analysis(file_path)
        if candidate.get("ok"):
            qpcr = candidate
    except Exception:
        qpcr = None

    if qpcr:
        charts = []
        try:
            charts = make_charts(qpcr, out_path)
        except Exception as exc:  # noqa: BLE001 - 图表失败不影响文字报告
            qpcr.setdefault("warnings", []).append("图表生成失败：{0}".format(exc))
        return {
            "ok": True,
            "type": "qpcr",
            "file": str(file_path),
            "summary": qpcr.get("summary"),
            "groups": qpcr.get("groups"),
            "fold_change": qpcr.get("fold_change"),
            "charts": charts,
            "report_text": _qpcr_report_text(qpcr, charts),
            "warnings": qpcr.get("warnings") or [],
        }

    charts = []
    try:
        charts = _make_table_charts(table_summary, out_path, _safe_stem(file_path))
    except Exception:
        charts = []
    return {
        "ok": True,
        "type": "table",
        "file": str(file_path),
        "summary": table_summary,
        "charts": charts,
        "report_text": _table_report_text(table_summary, charts),
        "warnings": table_summary.get("warnings") or [],
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="VV-Agent 数据文件分析（离线，只读）")
    parser.add_argument("path", help="xlsx/xls/csv/pcrd 文件路径")
    parser.add_argument("--out", default=None, help="图表输出目录（默认 outbox/analysis）")
    parser.add_argument("--json", action="store_true", help="输出完整 JSON 而不是中文报告")
    args = parser.parse_args()
    result = analyze_file(args.path, args.out)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(result.get("report_text", ""))
    raise SystemExit(0 if result.get("ok") else 1)
