#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""VV-Plus · 离线 SVG 示意图生成器（纯标准库，零依赖）

把结构图/流程图 JSON 画成 SVG：圆角矩形、圆形、菱形、带箭头连线、
文字居中自动换行、按主题自动配色、中文正常、画布随内容自适应。

用法：
    python tools/make_svg.py --spec diagram.json --out diagram.svg

输入 diagram.json：
    {"title": "...", "theme": "vv-dark", "width": 1280, "height": 720,
     "nodes": [{"id": "a", "shape": "rect|circle|diamond", "text": "...",
                "x": 100, "y": 100, "w": 200, "h": 80, "color": "#5eead4"}],
     "edges": [{"from": "a", "to": "b", "label": "...", "style": "arrow|line"}]}

说明：
    - 未给 x/y 时按连线自动分层布局（左→右分列，垂直居中）
    - 未给 w/h 时矩形默认 200x80
    - 未给 color 时按主题色循环自动配色，文字颜色自动取可读对比色
    - 未给 width/height 时默认 1280x720，内容超出会自动扩展画布
    - 主题来自 tools/themes.json（vv-dark / clean-light / warm）
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from xml.sax.saxutils import escape

APP_NAME = "VV-Plus make_svg"
VERSION = "1.0.0"

DEFAULT_WIDTH = 1280
DEFAULT_HEIGHT = 720
DEFAULT_NODE_W = 200.0
DEFAULT_NODE_H = 80.0
NODE_GAP_X = 90.0
NODE_GAP_Y = 36.0

BUILTIN_THEMES = {
    "vv-dark": {
        "name": "VV 深色科技",
        "bg": "#0B1220", "fg": "#E7ECF3", "muted": "#8A94A6",
        "primary": "#22D3EE", "accent": "#A78BFA",
        "font": "Microsoft YaHei", "surface": "#141C33", "line": "#26314F",
    },
    "clean-light": {
        "name": "清爽浅色",
        "bg": "#FFFFFF", "fg": "#1F2937", "muted": "#64748B",
        "primary": "#2563EB", "accent": "#0EA5E9",
        "font": "Microsoft YaHei", "surface": "#F1F5F9", "line": "#CBD5E1",
    },
    "warm": {
        "name": "暖调米白",
        "bg": "#FBF3E7", "fg": "#3D2C1E", "muted": "#8A7357",
        "primary": "#C2410C", "accent": "#B45309",
        "font": "Microsoft YaHei", "surface": "#F3E5D0", "line": "#E2CDB0",
    },
}

_HEX_RE = re.compile(r"^[0-9a-fA-F]{6}$")


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------

def hex_color(value, fallback="FFFFFF"):
    s = str(value or "").strip().lstrip("#")
    if _HEX_RE.match(s):
        return s.upper()
    fb = str(fallback or "FFFFFF").strip().lstrip("#")
    return fb.upper() if _HEX_RE.match(fb) else "FFFFFF"


def _rgb(h):
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def blend(a, b, t):
    ra, ga, ba = _rgb(hex_color(a))
    rb, gb, bb = _rgb(hex_color(b))
    out = [int(round(x + (y - x) * float(t))) for x, y in zip((ra, ga, ba), (rb, gb, bb))]
    return "%02X%02X%02X" % tuple(max(0, min(255, v)) for v in out)


def relative_lum(color):
    def chan(value):
        c = value / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = _rgb(hex_color(color))
    return 0.2126 * chan(r) + 0.7152 * chan(g) + 0.0722 * chan(b)


def contrast_ratio(a, b):
    la, lb = sorted((relative_lum(a), relative_lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def contrast_text(fill, palette):
    """在 fg/bg 中挑一个和填充色对比度更高的做文字颜色。"""
    fg, bg = palette["fg"], palette["bg"]
    return fg if contrast_ratio(fill, fg) >= contrast_ratio(fill, bg) else bg


def esc(value):
    return escape(str(value))


def attr(value):
    return escape(str(value), {'"': "&quot;", "'": "&apos;"})


def fmt(value):
    value = float(value)
    if abs(value - round(value)) < 1e-6:
        return str(int(round(value)))
    text = "%.2f" % value
    return text.rstrip("0").rstrip(".")


def clean_text(value):
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return "\n".join(clean_text(v) for v in value if clean_text(v))
    if isinstance(value, dict):
        for key in ("text", "label", "title", "content"):
            if key in value:
                return clean_text(value[key])
        return ""
    text = str(value)
    text = "".join(ch for ch in text if ch in "\t\n\r" or ord(ch) >= 32)
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def positive_float(value, fallback):
    try:
        number = float(value)
        if number > 0:
            return number
    except (TypeError, ValueError):
        pass
    return float(fallback)


def optional_float(value):
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# 主题
# ---------------------------------------------------------------------------

def load_themes(path):
    data = {}
    if path and os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8-sig") as fh:
                raw = json.load(fh)
        except Exception as exc:
            raise SystemExit("读取主题文件失败：%s（%s）" % (path, exc))
        if isinstance(raw, dict) and isinstance(raw.get("themes"), dict):
            raw = raw["themes"]
        if isinstance(raw, dict):
            for key, value in raw.items():
                if isinstance(value, dict):
                    data[str(key).strip()] = value
    themes = {key: dict(value) for key, value in BUILTIN_THEMES.items()}
    for key, value in data.items():
        base = dict(BUILTIN_THEMES.get(key, BUILTIN_THEMES["vv-dark"]))
        base.update(value)
        themes[key] = base
    return themes


def pick_theme(themes, name):
    key = str(name or "").strip()
    if key in themes:
        return themes[key]
    for candidate in themes:
        if candidate.lower() == key.lower():
            return themes[candidate]
    sys.stderr.write("警告：主题 %r 不存在，回退到 vv-dark。可用主题：%s\n"
                     % (name, "、".join(themes)))
    return themes.get("vv-dark") or list(themes.values())[0]


def theme_palette(theme):
    bg = hex_color(theme.get("bg"), "0B1220")
    fg = hex_color(theme.get("fg"), "E7ECF3")
    palette = {
        "name": clean_text(theme.get("name")) or "VV-Plus",
        "bg": bg,
        "fg": fg,
        "muted": hex_color(theme.get("muted"), "8A94A6"),
        "primary": hex_color(theme.get("primary"), "22D3EE"),
        "accent": hex_color(theme.get("accent"), "A78BFA"),
        "font": clean_text(theme.get("font")) or "Microsoft YaHei",
    }
    palette["surface"] = hex_color(theme.get("surface"), blend(bg, fg, 0.10))
    palette["line"] = hex_color(theme.get("line"), blend(bg, fg, 0.24))
    return palette


# ---------------------------------------------------------------------------
# 文本换行 / 字号
# ---------------------------------------------------------------------------

def em_width(text):
    total = 0.0
    for ch in str(text):
        o = ord(ch)
        if o == 32:
            total += 0.32
        elif o < 0x80:
            if ch in "il.,:;'|!`":
                total += 0.30
            elif ch in "MW@%":
                total += 0.85
            elif ch.isdigit() or ch.isupper():
                total += 0.62
            else:
                total += 0.56
        else:
            total += 1.0
    return total


def wrap_text(text, max_em):
    """按每行最大 em 宽度贪心换行，保留显式换行符。"""
    max_em = max(0.85, float(max_em))
    lines = []
    for paragraph in str(text).split("\n"):
        if paragraph == "":
            lines.append("")
            continue
        current = ""
        width = 0.0
        for ch in paragraph:
            cw = em_width(ch)
            if current and width + cw > max_em:
                lines.append(current)
                current = ch
                width = cw
            else:
                current += ch
                width += cw
        lines.append(current)
    return lines or [""]


def fit_text(text, box_w, box_h, max_size=20, min_size=9, line_mult=1.25):
    """选一个能放进 box 的字号，返回 (字号, 行列表)。"""
    box_w = max(8.0, float(box_w))
    box_h = max(8.0, float(box_h))
    for size in range(int(max_size), int(min_size) - 1, -1):
        max_em = max(1.0, box_w / float(size))
        lines = wrap_text(text, max_em)
        if len(lines) * size * line_mult <= box_h:
            return size, lines
    max_em = max(1.0, box_w / float(min_size))
    return int(min_size), wrap_text(text, max_em)


# ---------------------------------------------------------------------------
# 图数据规整 + 自动布局
# ---------------------------------------------------------------------------

_SHAPE_ALIASES = {
    "rect": "rect", "rectangle": "rect", "box": "rect", "square": "rect",
    "rounded": "rect", "roundedrect": "rect", "矩形": "rect", "方框": "rect",
    "circle": "circle", "ellipse": "circle", "oval": "circle", "round": "circle",
    "圆": "circle", "圆角": "circle",
    "diamond": "diamond", "decision": "diamond", "rhombus": "diamond",
    "菱形": "diamond", "判断": "diamond",
}


def normalize_diagram(raw):
    if not isinstance(raw, dict):
        raise SystemExit("diagram 必须是 JSON 对象")
    if "nodes" not in raw and isinstance(raw.get("diagram"), dict):
        raw = raw["diagram"]

    title = clean_text(raw.get("title"))
    theme = clean_text(raw.get("theme")) or "vv-dark"
    width = positive_float(raw.get("width"), DEFAULT_WIDTH)
    height = positive_float(raw.get("height"), DEFAULT_HEIGHT)

    nodes = []
    seen_ids = set()
    raw_nodes = raw.get("nodes")
    if not isinstance(raw_nodes, list):
        raw_nodes = []
    for index, item in enumerate(raw_nodes):
        if not isinstance(item, dict):
            continue
        node_id = clean_text(item.get("id")) or "n%d" % (index + 1)
        while node_id in seen_ids:
            node_id += "_"
        seen_ids.add(node_id)
        shape_key = clean_text(item.get("shape") or item.get("type") or "rect").lower()
        shape = _SHAPE_ALIASES.get(shape_key, "rect")
        text = clean_text(item.get("text") if "text" in item else item.get("label"))
        nodes.append({
            "id": node_id,
            "shape": shape,
            "text": text,
            "x": optional_float(item.get("x")),
            "y": optional_float(item.get("y")),
            "w": positive_float(item.get("w"), DEFAULT_NODE_W),
            "h": positive_float(item.get("h"), DEFAULT_NODE_H),
            "color": clean_text(item.get("color")),
        })

    if not nodes:
        return {"title": title, "theme": theme, "width": width, "height": height,
                "nodes": [], "edges": []}

    known = {node["id"] for node in nodes}
    edges = []
    raw_edges = raw.get("edges")
    if not isinstance(raw_edges, list):
        raw_edges = []
    for item in raw_edges:
        if not isinstance(item, dict):
            continue
        source = clean_text(item.get("from") or item.get("source"))
        target = clean_text(item.get("to") or item.get("target"))
        if source not in known or target not in known:
            continue
        style = clean_text(item.get("style") or "arrow").lower()
        if style not in ("arrow", "line"):
            style = "arrow"
        edges.append({"from": source, "to": target,
                      "label": clean_text(item.get("label")), "style": style})

    auto = any(node["x"] is None or node["y"] is None for node in nodes)
    if auto:
        width, height = layout_auto(nodes, edges, width, height, bool(title))
    else:
        max_x = max(node["x"] + node["w"] for node in nodes)
        max_y = max(node["y"] + node["h"] for node in nodes)
        width = max(width, max_x + 60.0, 800.0)
        height = max(height, max_y + 60.0, 480.0)
    return {"title": title, "theme": theme, "width": width, "height": height,
            "nodes": nodes, "edges": edges}


def _level_groups(nodes, edges):
    ids = [node["id"] for node in nodes]
    preds = {node_id: [] for node_id in ids}
    for edge in edges:
        if edge["from"] != edge["to"]:
            preds[edge["to"]].append(edge["from"])
    level = {node_id: 0 for node_id in ids}
    for _ in range(max(1, len(ids))):
        changed = False
        for node in nodes:
            for pred in preds[node["id"]]:
                if level[node["id"]] < level[pred] + 1:
                    level[node["id"]] = level[pred] + 1
                    changed = True
        if not changed:
            break

    grouped = {}
    for node in nodes:
        grouped.setdefault(level[node["id"]], []).append(node)
    groups = [grouped[key] for key in sorted(grouped)]

    # 没有任何连线时排成网格（最多 3 列），避免一列拉得过长
    if len(groups) == 1 and len(groups[0]) > 3:
        items = groups[0]
        cols = 3 if len(items) >= 5 else 2
        groups = [items[i:i + cols] for i in range(0, len(items), cols)]
    return groups


def layout_auto(nodes, edges, width, height, has_title):
    groups = _level_groups(nodes, edges)
    col_ws = [max(node["w"] for node in group) for group in groups]
    col_hs = [sum(node["h"] for node in group) + NODE_GAP_Y * (len(group) - 1)
              for group in groups]
    graph_w = sum(col_ws) + NODE_GAP_X * (len(groups) - 1)
    graph_h = max(col_hs) if col_hs else 0.0

    top = 120.0 if has_title else 44.0
    width = max(width, graph_w + 160.0, 800.0)
    height = max(height, top + graph_h + 80.0, 480.0)

    start_x = (width - graph_w) / 2.0
    area_h = height - top - 40.0
    cursor_x = start_x
    for index, group in enumerate(groups):
        col_w = col_ws[index]
        block_h = col_hs[index]
        cursor_y = top + max(8.0, (area_h - block_h) / 2.0)
        for node in group:
            node["x"] = cursor_x + (col_w - node["w"]) / 2.0
            node["y"] = cursor_y
            cursor_y += node["h"] + NODE_GAP_Y
        cursor_x += col_w + NODE_GAP_X
    return width, height


# ---------------------------------------------------------------------------
# 几何
# ---------------------------------------------------------------------------

def node_center(node):
    return node["x"] + node["w"] / 2.0, node["y"] + node["h"] / 2.0


def boundary_point(node, target_x, target_y):
    """从节点中心向目标点方向，求与节点轮廓的交点。"""
    cx, cy = node_center(node)
    dx, dy = target_x - cx, target_y - cy
    if abs(dx) < 1e-9 and abs(dy) < 1e-9:
        return cx, cy
    rx, ry = node["w"] / 2.0, node["h"] / 2.0
    shape = node["shape"]
    if shape == "circle":
        factor = math.hypot(dx / rx, dy / ry)
        t = 1.0 / factor if factor > 1e-9 else 0.0
    elif shape == "diamond":
        factor = abs(dx) / rx + abs(dy) / ry
        t = 1.0 / factor if factor > 1e-9 else 0.0
    else:
        tx = rx / abs(dx) if abs(dx) > 1e-9 else float("inf")
        ty = ry / abs(dy) if abs(dy) > 1e-9 else float("inf")
        t = min(tx, ty)
    return cx + dx * t, cy + dy * t


# ---------------------------------------------------------------------------
# SVG 渲染
# ---------------------------------------------------------------------------

def _text_style(palette):
    font = attr(palette["font"])
    return ("font-family=\"%s, 'Segoe UI', 'PingFang SC', 'Noto Sans CJK SC', sans-serif\""
            % font)


def _render_title(title, width, palette):
    text_style = _text_style(palette)
    avail = max(80.0, width - 140.0)
    units = max(1.0, em_width(title))
    size = min(26.0, avail / units)
    size = max(16.0, size)
    x = 48.0
    baseline = 30.0 + size
    return (
        '<rect x="48" y="30" width="5" height="%s" rx="2.5" fill="#%s"/>'
        '<text x="66" y="%s" font-size="%s" font-weight="700" fill="#%s" %s>%s</text>'
        % (fmt(size + 6), palette["primary"], fmt(baseline), fmt(size),
           palette["fg"], text_style, esc(title))
    )


def _resolve_node_colors(node, index, palette):
    if node["color"]:
        fill = hex_color(node["color"], palette["primary"])
        stroke = blend(fill, palette["bg"], 0.42)
    else:
        cycle = [
            palette["primary"],
            palette["accent"],
            blend(palette["primary"], palette["fg"], 0.35),
            blend(palette["accent"], palette["fg"], 0.35),
        ]
        stroke = cycle[index % len(cycle)]
        fill = blend(palette["bg"], stroke, 0.16)
    return fill, stroke


def _node_text_svg(node, fill, palette):
    text_style = _text_style(palette)
    shape = node["shape"]
    if shape == "circle":
        box_w, box_h = node["w"] * 0.68, node["h"] * 0.68
        max_size = 16
    elif shape == "diamond":
        box_w, box_h = node["w"] * 0.56, node["h"] * 0.56
        max_size = 16
    else:
        box_w, box_h = node["w"] - 24.0, node["h"] - 16.0
        max_size = 20

    text = node["text"] or node["id"]
    size, lines = fit_text(text, max(20.0, box_w), max(12.0, box_h), max_size=max_size)
    line_h = size * 1.25
    cx, cy = node_center(node)
    first = cy - (len(lines) - 1) * line_h / 2.0 + size * 0.36
    color = contrast_text(fill, palette)
    spans = "".join(
        '<tspan x="%s" y="%s">%s</tspan>'
        % (fmt(cx), fmt(first + i * line_h), esc(line))
        for i, line in enumerate(lines)
    )
    return (
        '<text x="%s" y="%s" text-anchor="middle" font-size="%s" '
        'font-weight="600" fill="#%s" %s>%s</text>'
        % (fmt(cx), fmt(first), fmt(size), color, text_style, spans)
    )


def _node_svg(node, index, palette):
    x, y, w, h = node["x"], node["y"], node["w"], node["h"]
    cx, cy = node_center(node)
    fill, stroke = _resolve_node_colors(node, index, palette)
    common = 'fill="#%s" stroke="#%s" stroke-width="2" filter="url(#soft-shadow)"' % (
        fill, stroke)
    if node["shape"] == "circle":
        shape = ('<ellipse cx="%s" cy="%s" rx="%s" ry="%s" %s/>'
                 % (fmt(cx), fmt(cy), fmt(w / 2.0), fmt(h / 2.0), common))
    elif node["shape"] == "diamond":
        points = "%s,%s %s,%s %s,%s %s,%s" % (
            fmt(cx), fmt(y), fmt(x + w), fmt(cy),
            fmt(cx), fmt(y + h), fmt(x), fmt(cy))
        shape = '<polygon points="%s" %s/>' % (points, common)
    else:
        radius = min(14.0, h / 2.0)
        shape = ('<rect x="%s" y="%s" width="%s" height="%s" rx="%s" ry="%s" %s/>'
                 % (fmt(x), fmt(y), fmt(w), fmt(h), fmt(radius), fmt(radius), common))
    return shape + _node_text_svg(node, fill, palette)


def _edge_svg(edge, nodes_by_id, palette, labels):
    source = nodes_by_id[edge["from"]]
    target = nodes_by_id[edge["to"]]
    color = palette["primary"]
    marker = ' marker-end="url(#arrowhead)"' if edge["style"] == "arrow" else ""

    if edge["from"] == edge["to"]:
        cx = source["x"] + source["w"] / 2.0
        top = source["y"]
        path = ("M %s %s C %s %s, %s %s, %s %s"
                % (fmt(cx - source["w"] * 0.18), fmt(top),
                   fmt(cx - source["w"] * 0.50), fmt(top - 72),
                   fmt(cx + source["w"] * 0.50), fmt(top - 72),
                   fmt(cx + source["w"] * 0.18), fmt(top)))
        if edge["label"]:
            labels.append((edge["label"], cx, top - 62))
        return ('<path d="%s" fill="none" stroke="#%s" stroke-width="2" '
                'stroke-linecap="round" opacity="0.9"%s/>' % (path, color, marker))

    scx, scy = node_center(source)
    tcx, tcy = node_center(target)
    x1, y1 = boundary_point(source, tcx, tcy)
    x2, y2 = boundary_point(target, scx, scy)
    if edge["label"]:
        mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / length, dx / length
        labels.append((edge["label"], mx + nx * 14.0, my + ny * 14.0))
    return ('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#%s" '
            'stroke-width="2" stroke-linecap="round" opacity="0.9"%s/>'
            % (fmt(x1), fmt(y1), fmt(x2), fmt(y2), color, marker))


def _label_svg(text, x, y, palette):
    text_style = _text_style(palette)
    size = 12.0
    width = em_width(text) * size
    pad_x, pad_y = 7.0, 4.0
    rect_w = width + pad_x * 2.0
    rect_h = size + pad_y * 2.0
    return (
        '<rect x="%s" y="%s" width="%s" height="%s" rx="6" fill="#%s" opacity="0.92"/>'
        '<text x="%s" y="%s" text-anchor="middle" font-size="%s" fill="#%s" %s>%s</text>'
        % (fmt(x - rect_w / 2.0), fmt(y - rect_h / 2.0), fmt(rect_w), fmt(rect_h),
           palette["bg"], fmt(x), fmt(y + size * 0.36), fmt(size),
           palette["muted"], text_style, esc(text))
    )


def render_svg(diagram, palette):
    width = diagram["width"]
    height = diagram["height"]
    nodes = diagram["nodes"]
    edges = diagram["edges"]
    text_style = _text_style(palette)
    pieces = []

    # defs：网格、阴影、箭头
    pieces.append(
        '<defs>'
        '<pattern id="grid" width="40" height="40" patternUnits="userSpaceOnUse">'
        '<path d="M 40 0 L 0 0 0 40" fill="none" stroke="#%s" '
        'stroke-width="0.7" opacity="0.5"/></pattern>'
        '<filter id="soft-shadow" x="-20%%" y="-20%%" width="140%%" height="150%%">'
        '<feDropShadow dx="0" dy="4" stdDeviation="6" flood-color="#000000" '
        'flood-opacity="0.28"/></filter>'
        '<marker id="arrowhead" viewBox="0 0 10 10" refX="9" refY="5" '
        'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
        '<path d="M 0 0 L 10 5 L 0 10 z" fill="#%s"/></marker>'
        "</defs>"
        % (palette["line"], palette["primary"])
    )
    pieces.append('<rect x="0" y="0" width="%s" height="%s" fill="#%s"/>'
                  % (fmt(width), fmt(height), palette["bg"]))
    pieces.append('<rect x="0" y="0" width="%s" height="%s" fill="url(#grid)" '
                  'opacity="0.55"/>' % (fmt(width), fmt(height)))

    if diagram["title"]:
        pieces.append(_render_title(diagram["title"], width, palette))

    labels = []
    nodes_by_id = {node["id"]: node for node in nodes}
    for edge in edges:
        pieces.append(_edge_svg(edge, nodes_by_id, palette, labels))
    for index, node in enumerate(nodes):
        pieces.append(_node_svg(node, index, palette))
    for text, x, y in labels:
        pieces.append(_label_svg(text, x, y, palette))

    if not nodes:
        pieces.append(
            '<text x="%s" y="%s" text-anchor="middle" font-size="20" fill="#%s" %s>'
            "（空图：nodes 为空）</text>"
            % (fmt(width / 2.0), fmt(height / 2.0), palette["muted"], text_style)
        )

    pieces.append(
        '<text x="%s" y="%s" text-anchor="end" font-size="12" fill="#%s" '
        'opacity="0.75" %s>VV-Plus · 示意图</text>'
        % (fmt(width - 24.0), fmt(height - 20.0), palette["muted"], text_style)
    )

    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<svg xmlns="http://www.w3.org/2000/svg" width="%s" height="%s" '
        'viewBox="0 0 %s %s" role="img" aria-label="%s">%s</svg>\n'
        % (fmt(width), fmt(height), fmt(width), fmt(height),
           attr(diagram["title"] or "VV-Plus diagram"), "".join(pieces))
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_arg_parser():
    parser = argparse.ArgumentParser(
        prog="make_svg.py",
        description="VV-Plus 离线 SVG 示意图生成器（纯标准库）",
    )
    parser.add_argument("--spec", required=True, help="diagram JSON 文件路径")
    parser.add_argument("--out", required=True, help="输出 .svg 路径")
    parser.add_argument("--theme", default=None,
                        help="主题名（默认取 diagram.theme，再回退 vv-dark）")
    parser.add_argument("--templates", default=None,
                        help="themes.json 路径（默认 tools/themes.json）")
    parser.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    return parser


def main(argv=None):
    args = build_arg_parser().parse_args(argv)
    try:
        spec_path = os.path.abspath(args.spec)
        with open(spec_path, "r", encoding="utf-8-sig") as fh:
            raw = json.load(fh)
        diagram = normalize_diagram(raw)

        script_dir = os.path.dirname(os.path.abspath(__file__))
        themes_path = args.templates or os.path.join(script_dir, "themes.json")
        themes = load_themes(themes_path)
        theme_name = clean_text(args.theme) or diagram["theme"] or "vv-dark"
        palette = theme_palette(pick_theme(themes, theme_name))

        svg = render_svg(diagram, palette)
        out_path = os.path.abspath(args.out)
        out_dir = os.path.dirname(out_path)
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(svg)

        result = {
            "ok": True,
            "out": out_path,
            "file": os.path.basename(out_path),
            "width": int(round(diagram["width"])),
            "height": int(round(diagram["height"])),
            "nodes": len(diagram["nodes"]),
            "edges": len(diagram["edges"]),
            "theme": theme_name,
            "theme_name": palette["name"],
            "size": os.path.getsize(out_path),
        }
        # 方便后端直接拼 outbox 相对路径（cwd=包根时即 "outbox/image/xxx.svg"）
        try:
            rel = os.path.relpath(out_path)
            if not rel.startswith("..") and not os.path.isabs(rel):
                result["path"] = rel.replace(os.sep, "/")
        except ValueError:
            pass
        sys.stdout.write(json.dumps(result, ensure_ascii=True) + "\n")
        return 0
    except SystemExit:
        raise
    except Exception as exc:
        sys.stderr.write("make_svg.py 生成失败：%s\n" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
