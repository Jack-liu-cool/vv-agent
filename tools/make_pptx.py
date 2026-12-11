#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""VV-Plus · 离线 PPTX 生成器（纯标准库，零依赖）

从零用 zipfile + OOXML 拼装可编辑的 16:9 .pptx，不依赖 python-pptx。
生成的文件可被 PowerPoint / WPS / python-pptx 正常打开，文本框可编辑。

用法：
    python tools/make_pptx.py --spec outline.json --out out.pptx --theme vv-dark

输入 outline.json：
    {"title": "...", "subtitle": "...", "theme": "vv-dark",
     "slides": [{"layout": "title|bullets|section|quote|two_col|end",
                 "title": "...", "bullets": ["..."], "notes": "..."}]}

说明：
    - 幻灯片尺寸 12192000 x 6858000 EMU（13.333in x 7.5in，16:9）
    - 每页都是可编辑文本框（p:sp + a:txBody），不是图片
    - 主题配色/字体来自 tools/themes.json
    - 自动字号：按文本长度与容器尺寸估算行数，缩字号避免溢出
    - 页码、页脚、演讲者备注（notesSlide）一并生成
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import re
import sys
import zipfile
from xml.sax.saxutils import escape

APP_NAME = "VV-Plus make_pptx"
VERSION = "1.0.0"

EMU_PER_INCH = 914400
SLIDE_W = 12192000          # 13.333 in
SLIDE_H = 6858000           # 7.5 in
NOTES_W = 6858000
NOTES_H = 9144000

NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
NS_ROOT = 'xmlns:a="%s" xmlns:r="%s" xmlns:p="%s"' % (NS_A, NS_R, NS_P)

XML_HEADER = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'

REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
RT = {
    "officeDocument": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument",
    "core": "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties",
    "app": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties",
    "slideMaster": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster",
    "slideLayout": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout",
    "slide": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide",
    "theme": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme",
    "presProps": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/presProps",
    "viewProps": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/viewProps",
    "tableStyles": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/tableStyles",
    "notesMaster": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster",
    "notesSlide": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide",
}

CLR_MAP = (
    '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" '
    'accent1="accent1" accent2="accent2" accent3="accent3" '
    'accent4="accent4" accent5="accent5" accent6="accent6" '
    'hlink="hlink" folHlink="folHlink"/>'
)

# 版式尺寸（EMU）
MARGIN_X = int(round(0.90 * EMU_PER_INCH))
CONTENT_W = SLIDE_W - 2 * MARGIN_X
TITLE_Y = int(round(0.55 * EMU_PER_INCH))
TITLE_H = int(round(1.00 * EMU_PER_INCH))
BODY_Y = int(round(1.95 * EMU_PER_INCH))
BODY_H = int(round(4.42 * EMU_PER_INCH))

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
# 通用小工具
# ---------------------------------------------------------------------------

def emu(inches):
    return int(round(float(inches) * EMU_PER_INCH))


def hex_color(value, fallback="FFFFFF"):
    s = str(value or "").strip().lstrip("#")
    if _HEX_RE.match(s):
        return s.upper()
    fb = str(fallback or "FFFFFF").strip().lstrip("#")
    return fb.upper() if _HEX_RE.match(fb) else "FFFFFF"


def _rgb(h):
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def blend(a, b, t):
    """线性混合两个 #RRGGBB 颜色，t=0 取 a，t=1 取 b。"""
    ra, ga, ba = _rgb(hex_color(a))
    rb, gb, bb = _rgb(hex_color(b))
    out = [int(round(x + (y - x) * float(t))) for x, y in zip((ra, ga, ba), (rb, gb, bb))]
    return "%02X%02X%02X" % tuple(max(0, min(255, v)) for v in out)


def esc(value):
    return escape(str(value))


def attr(value):
    return escape(str(value), {'"': "&quot;", "'": "&apos;"})


def clean_text(value):
    """把任意 JSON 值转成安全文本（去控制字符、统一换行）。"""
    if value is None:
        return ""
    if isinstance(value, dict):
        for key in ("text", "title", "label", "content", "name"):
            if key in value:
                return clean_text(value[key])
        return ""
    if isinstance(value, (list, tuple)):
        return " ".join(clean_text(v) for v in value if clean_text(v))
    text = str(value)
    text = "".join(ch for ch in text if ch in "\t\n\r" or ord(ch) >= 32)
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def solid(color, alpha_pct=None):
    """返回 <a:solidFill>；alpha_pct 为 0~100 的透明度百分比。"""
    if alpha_pct is None:
        return '<a:solidFill><a:srgbClr val="%s"/></a:solidFill>' % hex_color(color)
    return '<a:solidFill><a:srgbClr val="%s"><a:alpha val="%d"/></a:srgbClr></a:solidFill>' % (
        hex_color(color), int(round(float(alpha_pct) * 1000)))


def font_faces(font):
    face = attr(font)
    return '<a:latin typeface="%s"/><a:ea typeface="%s"/><a:cs typeface="%s"/>' % (face, face, face)


def xfrm_xml(x, y, w, h):
    return '<a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm>' % (
        int(x), int(y), max(1, int(w)), max(1, int(h)))


# ---------------------------------------------------------------------------
# 文本尺寸估算
# ---------------------------------------------------------------------------

def em_width(text):
    """估算文本宽度，单位为 em（中文=1，英文约 0.56）。"""
    total = 0.0
    for ch in str(text):
        o = ord(ch)
        if o == 32:
            total += 0.30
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


def wrap_lines(text, box_w, size_pt, inset_x):
    """按给定字号估算换行后的行数。"""
    avail_pt = max(1.0, (float(box_w) - float(inset_x)) / 12700.0)
    capacity = max(1.0, avail_pt / max(1.0, float(size_pt)))
    total = 0
    for segment in str(text).split("\n"):
        total += max(1, int(math.ceil(em_width(segment) / capacity - 1e-6)))
    return max(1, total)


def fit_block(text, box_w, box_h, candidates, line_mult=1.20, inset_x=None, inset_y=None):
    """为标题/引用等单块文本选一个能放进容器的最大字号。"""
    inset_x = 2 * emu(0.05) if inset_x is None else inset_x
    inset_y = 2 * emu(0.03) if inset_y is None else inset_y
    avail_h = max(1.0, (float(box_h) - float(inset_y)) / 12700.0)
    for size in candidates:
        lines = wrap_lines(text, box_w, size, inset_x)
        if lines * size * line_mult <= avail_h:
            return size
    return candidates[-1]


def fit_bullets(items, box_w, box_h, line_mult=1.30, gap_pt=9.0, inset_x=None, inset_y=None):
    """为要点列表选字号：行数*行高 + 段间距 不超过容器高度。"""
    inset_x = 2 * emu(0.05) if inset_x is None else inset_x
    inset_y = 2 * emu(0.03) if inset_y is None else inset_y
    avail_h = max(1.0, (float(box_h) - float(inset_y)) / 12700.0)
    candidates = (22, 20, 18, 17, 16, 15, 14, 13, 12, 11, 10)
    for size in candidates:
        total = 0.0
        for i, item in enumerate(items):
            total += wrap_lines(item, box_w, size, inset_x) * size * line_mult
            if i:
                total += gap_pt
        if total <= avail_h:
            return size
    return candidates[-1]


def bullets_fit(items, box_w, box_h, size, line_mult=1.30, gap_pt=9.0,
                inset_x=None, inset_y=None):
    """判断一组要点在指定字号下是否放得下。"""
    inset_x = 2 * emu(0.05) if inset_x is None else inset_x
    inset_y = 2 * emu(0.03) if inset_y is None else inset_y
    avail_h = max(1.0, (float(box_h) - float(inset_y)) / 12700.0)
    total = 0.0
    for i, item in enumerate(items):
        total += wrap_lines(item, box_w, size, inset_x) * size * line_mult
        if i:
            total += gap_pt
    return total <= avail_h


# ---------------------------------------------------------------------------
# XML 片段
# ---------------------------------------------------------------------------

def run_xml(text, size, color, bold=False, italic=False, font=None,
            alpha_pct=None, spc=None):
    attrs = ' lang="zh-CN" altLang="en-US" sz="%d"' % int(round(float(size) * 100))
    if bold:
        attrs += ' b="1"'
    if italic:
        attrs += ' i="1"'
    if spc is not None:
        attrs += ' spc="%d"' % int(round(float(spc)))
    rpr = "<a:rPr%s>" % attrs
    if color:
        rpr += solid(color, alpha_pct)
    if font:
        rpr += font_faces(font)
    rpr += "</a:rPr>"
    return "<a:r>%s<a:t>%s</a:t></a:r>" % (rpr, esc(text))


def runs_with_breaks(text, size, color, bold=False, italic=False, font=None, alpha_pct=None):
    parts = str(text).split("\n")
    out = []
    for i, part in enumerate(parts):
        if i:
            out.append("<a:br/>")
        if part:
            out.append(run_xml(part, size, color, bold, italic, font, alpha_pct))
    return "".join(out)


def paragraph(text, size, color, bold=False, align="l", font=None, line_pct=120,
              before_pt=0, after_pt=0, bullet=None, bullet_color=None,
              marL=0, indent=0, alpha_pct=None, spc=None):
    ppr = '<a:pPr algn="%s"' % align
    if marL:
        ppr += ' marL="%d"' % int(marL)
    if indent:
        ppr += ' indent="%d"' % int(indent)
    ppr += ">"
    ppr += '<a:lnSpc><a:spcPct val="%d"/></a:lnSpc>' % int(round(float(line_pct) * 1000))
    if before_pt:
        ppr += '<a:spcBef><a:spcPts val="%d"/></a:spcBef>' % int(round(float(before_pt) * 100))
    if after_pt:
        ppr += '<a:spcAft><a:spcPts val="%d"/></a:spcAft>' % int(round(float(after_pt) * 100))
    if bullet:
        bcol = bullet_color or color
        ppr += '<a:buClr>%s</a:buClr><a:buSzPct val="90000"/><a:buFont typeface="Arial"/>' \
               '<a:buChar char="%s"/>' % (
                   '<a:srgbClr val="%s"/>' % hex_color(bcol), attr(bullet))
    else:
        ppr += "<a:buNone/>"
    ppr += "</a:pPr>"
    body = runs_with_breaks(text, size, color, bold, font=font, alpha_pct=alpha_pct)
    return "<a:p>%s%s</a:p>" % (ppr, body)


def textbox_xml(sid, name, x, y, w, h, paras, anchor="t",
                margins=(0.05, 0.03, 0.05, 0.03)):
    l, t, r, b = [emu(v) for v in margins]
    body = (
        '<p:txBody><a:bodyPr wrap="square" anchor="%s" lIns="%d" tIns="%d" rIns="%d" bIns="%d">'
        '<a:noAutofit/></a:bodyPr><a:lstStyle/>%s</p:txBody>'
        % (anchor, l, t, r, b, "".join(paras))
    )
    sp_pr = (
        '<p:spPr>%s<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
        '<a:noFill/><a:ln><a:noFill/></a:ln></p:spPr>' % xfrm_xml(x, y, w, h)
    )
    return (
        '<p:sp><p:nvSpPr><p:cNvPr id="%d" name="%s"/>'
        '<p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>%s%s</p:sp>'
        % (sid, attr(name), sp_pr, body)
    )


def shape_xml(sid, name, prst, x, y, w, h, fill=None, alpha_pct=None,
              line=None, line_pt=1.0, line_alpha=None, adj=None):
    geom = '<a:prstGeom prst="%s">' % prst
    if adj is not None:
        geom += '<a:avLst><a:gd name="adj" fmla="val %d"/></a:avLst>' % int(adj)
    else:
        geom += "<a:avLst/>"
    geom += "</a:prstGeom>"
    sp_pr = "<p:spPr>%s%s" % (xfrm_xml(x, y, w, h), geom)
    sp_pr += solid(fill, alpha_pct) if fill else "<a:noFill/>"
    if line:
        sp_pr += '<a:ln w="%d">%s</a:ln>' % (
            max(1, int(round(float(line_pt) * 12700))), solid(line, line_alpha))
    else:
        sp_pr += "<a:ln><a:noFill/></a:ln>"
    sp_pr += "</p:spPr>"
    return (
        '<p:sp><p:nvSpPr><p:cNvPr id="%d" name="%s"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
        "%s</p:sp>" % (sid, attr(name), sp_pr)
    )


def sp_tree_xml(shapes):
    return (
        "<p:spTree>"
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
        '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        "%s</p:spTree>" % shapes
    )


def slide_xml(bg, shapes):
    return (
        XML_HEADER
        + '<p:sld %s><p:cSld><p:bg><p:bgPr>%s<a:effectLst/></p:bgPr></p:bg>%s</p:cSld>'
        "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>"
        % (NS_ROOT, solid(bg), sp_tree_xml(shapes))
    )


def rels_xml(items):
    body = "".join(
        '<Relationship Id="%s" Type="%s" Target="%s"/>' % (rid, rtype, attr(target))
        for rid, rtype, target in items
    )
    return XML_HEADER + '<Relationships xmlns="%s">%s</Relationships>' % (REL_NS, body)


# ---------------------------------------------------------------------------
# 主题 / 母版 / 版式 / 备注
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
                if isinstance(value, dict) and str(key).strip():
                    data[str(key).strip()] = value
    themes = {}
    for key, value in BUILTIN_THEMES.items():
        themes[key] = dict(value)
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


def theme_xml(p):
    fg, bg = p["fg"], p["bg"]
    muted, surface = p["muted"], p["surface"]
    primary, accent = p["primary"], p["accent"]
    a3 = blend(primary, fg, 0.45)
    a4 = blend(accent, fg, 0.45)
    a5 = blend(primary, accent, 0.50)
    a6 = blend(muted, primary, 0.30)
    clr = (
        '<a:clrScheme name="%s">' % attr(p["name"])
        + '<a:dk1><a:srgbClr val="%s"/></a:dk1>' % fg
        + '<a:lt1><a:srgbClr val="%s"/></a:lt1>' % bg
        + '<a:dk2><a:srgbClr val="%s"/></a:dk2>' % muted
        + '<a:lt2><a:srgbClr val="%s"/></a:lt2>' % surface
        + '<a:accent1><a:srgbClr val="%s"/></a:accent1>' % primary
        + '<a:accent2><a:srgbClr val="%s"/></a:accent2>' % accent
        + '<a:accent3><a:srgbClr val="%s"/></a:accent3>' % a3
        + '<a:accent4><a:srgbClr val="%s"/></a:accent4>' % a4
        + '<a:accent5><a:srgbClr val="%s"/></a:accent5>' % a5
        + '<a:accent6><a:srgbClr val="%s"/></a:accent6>' % a6
        + '<a:hlink><a:srgbClr val="%s"/></a:hlink>' % primary
        + '<a:folHlink><a:srgbClr val="%s"/></a:folHlink>' % accent
        + "</a:clrScheme>"
    )
    face = attr(p["font"])
    font = (
        '<a:fontScheme name="VV-Plus">'
        '<a:majorFont><a:latin typeface="%s"/><a:ea typeface="%s"/><a:cs typeface="%s"/>'
        "</a:majorFont>"
        '<a:minorFont><a:latin typeface="%s"/><a:ea typeface="%s"/><a:cs typeface="%s"/>'
        "</a:minorFont></a:fontScheme>" % (face, face, face, face, face, face)
    )
    fmt = (
        '<a:fmtScheme name="VV-Plus">'
        "<a:fillStyleLst>"
        '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
        '<a:solidFill><a:schemeClr val="phClr"><a:tint val="65000"/></a:schemeClr></a:solidFill>'
        '<a:solidFill><a:schemeClr val="phClr"><a:shade val="80000"/></a:schemeClr></a:solidFill>'
        "</a:fillStyleLst>"
        "<a:lnStyleLst>"
        '<a:ln w="9525" cap="flat" cmpd="sng" algn="ctr"><a:solidFill>'
        '<a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/></a:ln>'
        '<a:ln w="25400" cap="flat" cmpd="sng" algn="ctr"><a:solidFill>'
        '<a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/></a:ln>'
        '<a:ln w="38100" cap="flat" cmpd="sng" algn="ctr"><a:solidFill>'
        '<a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/></a:ln>'
        "</a:lnStyleLst>"
        "<a:effectStyleLst>"
        "<a:effectStyle><a:effectLst/></a:effectStyle>"
        "<a:effectStyle><a:effectLst/></a:effectStyle>"
        "<a:effectStyle><a:effectLst/></a:effectStyle>"
        "</a:effectStyleLst>"
        "<a:bgFillStyleLst>"
        '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
        '<a:solidFill><a:schemeClr val="phClr"><a:tint val="95000"/></a:schemeClr></a:solidFill>'
        '<a:solidFill><a:schemeClr val="phClr"><a:shade val="90000"/></a:schemeClr></a:solidFill>'
        "</a:bgFillStyleLst></a:fmtScheme>"
    )
    return (
        XML_HEADER
        + '<a:theme xmlns:a="%s" name="%s"><a:themeElements>%s%s%s</a:themeElements>'
        "<a:objectDefaults/><a:extraClrSchemeLst/></a:theme>"
        % (NS_A, attr("VV-Plus " + p["name"]), clr, font, fmt)
    )


def slide_master_xml(p):
    return (
        XML_HEADER
        + '<p:sldMaster %s><p:cSld><p:bg><p:bgPr>%s<a:effectLst/></p:bgPr></p:bg>%s</p:cSld>'
        "%s<p:sldLayoutIdLst>"
        '<p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst></p:sldMaster>'
        % (NS_ROOT, solid(p["bg"]), sp_tree_xml(""), CLR_MAP)
    )


def slide_layout_xml(p):
    return (
        XML_HEADER
        + '<p:sldLayout %s type="blank" preserve="1"><p:cSld name="Blank">%s</p:cSld>'
        "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>"
        % (NS_ROOT, sp_tree_xml(""))
    )


NOTES_IMAGE_PH = (
    '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Slide Image Placeholder"/>'
    '<p:cNvSpPr><a:spLocks noGrp="1" noRot="1" noChangeAspect="1"/></p:cNvSpPr>'
    '<p:nvPr><p:ph type="sldImg" idx="2"/></p:nvPr></p:nvSpPr>'
    '<p:spPr><a:xfrm><a:off x="685800" y="1143000"/>'
    '<a:ext cx="5486400" cy="3086100"/></a:xfrm>'
    '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/>'
    '<a:ln w="12700"><a:solidFill><a:schemeClr val="accent1"/></a:solidFill></a:ln>'
    "</p:spPr></p:sp>"
)

NOTES_BODY_PH = (
    '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Notes Body Placeholder"/>'
    '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
    '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr>'
    '<p:spPr><a:xfrm><a:off x="685800" y="4400550"/>'
    '<a:ext cx="5486400" cy="3600450"/></a:xfrm>'
    '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/><a:ln><a:noFill/></a:ln>'
    "</p:spPr><p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp>"
)


def notes_master_xml(p):
    return (
        XML_HEADER
        + '<p:notesMaster %s><p:cSld><p:bg><p:bgPr>%s<a:effectLst/></p:bgPr></p:bg>%s</p:cSld>'
        "%s</p:notesMaster>"
        % (NS_ROOT, solid(p["bg"]), sp_tree_xml(NOTES_IMAGE_PH + NOTES_BODY_PH), CLR_MAP)
    )


def notes_slide_xml(text, p):
    paras = []
    for line in str(text).split("\n"):
        line = line.strip()
        if line:
            paras.append(paragraph(line, 12, p["fg"], line_pct=120, font=p["font"]))
    body = "".join(paras)
    placeholder = (
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Notes Placeholder 1"/>'
        '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
        '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr>'
        '<p:spPr><a:xfrm><a:off x="685800" y="4400550"/>'
        '<a:ext cx="5486400" cy="3600450"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/><a:ln><a:noFill/></a:ln>'
        "</p:spPr><p:txBody><a:bodyPr/><a:lstStyle/>%s</p:txBody></p:sp>" % body
    )
    return (
        XML_HEADER
        + "<p:notes %s><p:cSld>%s</p:cSld>"
        "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:notes>"
        % (NS_ROOT, sp_tree_xml(placeholder))
    )


def presentation_xml(slide_count, notes_master_rid):
    sld_ids = "".join(
        '<p:sldId id="%d" r:id="rId%d"/>' % (256 + i, i + 2)
        for i in range(slide_count)
    )
    return (
        XML_HEADER
        + '<p:presentation %s saveSubsetFonts="1">'
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
        '<p:notesMasterIdLst><p:notesMasterId r:id="%s"/></p:notesMasterIdLst>'
        "<p:sldIdLst>%s</p:sldIdLst>"
        '<p:sldSz cx="%d" cy="%d"/><p:notesSz cx="%d" cy="%d"/>'
        "</p:presentation>"
        % (NS_ROOT, notes_master_rid, sld_ids, SLIDE_W, SLIDE_H, NOTES_W, NOTES_H)
    )


def pres_props_xml():
    return XML_HEADER + '<p:presentationPr %s/>' % NS_ROOT


def view_props_xml():
    return (
        XML_HEADER
        + '<p:viewPr %s><p:normalViewPr><p:restoredLeft sz="15620"/>'
        '<p:restoredTop sz="94660"/></p:normalViewPr>'
        '<p:gridSpacing cx="72008" cy="72008"/></p:viewPr>' % NS_ROOT
    )


def table_styles_xml():
    return (
        XML_HEADER
        + '<a:tblStyleLst xmlns:a="%s" def="{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}"/>' % NS_A
    )


def core_props_xml(title):
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return (
        XML_HEADER
        + '<cp:coreProperties '
        'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        "<dc:title>%s</dc:title><dc:creator>VV-Plus</dc:creator>"
        "<cp:lastModifiedBy>VV-Plus</cp:lastModifiedBy>"
        '<dcterms:created xsi:type="dcterms:W3CDTF">%s</dcterms:created>'
        '<dcterms:modified xsi:type="dcterms:W3CDTF">%s</dcterms:modified>'
        "</cp:coreProperties>" % (esc(title), stamp, stamp)
    )


def app_props_xml(slide_count, notes_count):
    return (
        XML_HEADER
        + '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" '
        'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
        "<Application>%s</Application><PresentationFormat>On-screen Show (16:9)</PresentationFormat>"
        "<Slides>%d</Slides><Notes>%d</Notes><Company>VV-Plus</Company></Properties>"
        % (esc(APP_NAME), slide_count, notes_count)
    )


# ---------------------------------------------------------------------------
# 版式渲染
# ---------------------------------------------------------------------------

class Canvas:
    """单页画布：收集形状 XML。"""

    def __init__(self, palette):
        self.p = palette
        self.parts = []
        self._sid = 1

    def _next_id(self):
        self._sid += 1
        return self._sid

    def text(self, name, x, y, w, h, paras, anchor="t"):
        self.parts.append(textbox_xml(self._next_id(), name, x, y, w, h, paras, anchor))

    def add_shape(self, name, prst, x, y, w, h, fill=None, alpha_pct=None,
                  line=None, line_pt=1.0, line_alpha=None, adj=None):
        self.parts.append(shape_xml(self._next_id(), name, prst, x, y, w, h,
                                    fill, alpha_pct, line, line_pt, line_alpha, adj))

    def xml(self):
        return slide_xml(self.p["bg"], "".join(self.parts))


def _render_footer(cv, idx, total, p):
    cv.add_shape("Footer Line", "rect", MARGIN_X, emu(6.62), CONTENT_W, emu(0.012),
                 fill=p["line"])
    cv.text("Footer Brand", MARGIN_X, emu(6.70), emu(5.0), emu(0.32),
            [paragraph("VV-Plus · 演化工坊", 9, p["muted"], line_pct=100, spc=60)])
    cv.text("Page Number", SLIDE_W - MARGIN_X - emu(1.4), emu(6.70), emu(1.4), emu(0.32),
            [paragraph("%d / %d" % (idx, total), 9, p["muted"], align="r", line_pct=100)])


def _render_title(cv, slide, outline, p):
    # 右侧装饰圆环/光斑
    cv.add_shape("Glow Ring", "ellipse", emu(9.10), -emu(0.90), emu(5.60), emu(5.60),
                 line=p["primary"], line_pt=1.2, line_alpha=22)
    cv.add_shape("Glow Disc", "ellipse", emu(10.50), emu(2.60), emu(3.40), emu(3.40),
                 fill=p["primary"], alpha_pct=8)
    cv.add_shape("Glow Disc 2", "ellipse", emu(8.60), emu(4.60), emu(1.60), emu(1.60),
                 fill=p["accent"], alpha_pct=12)

    cv.add_shape("Title Rule", "rect", MARGIN_X, emu(2.35), emu(0.09), emu(1.55),
                 fill=p["primary"])
    cv.text("Kicker", MARGIN_X + emu(0.28), emu(1.72), emu(8.0), emu(0.45),
            [paragraph("VV-PLUS · 演化工坊", 12, p["primary"], bold=True,
                       line_pct=100, spc=180, font=p["font"])])

    title = slide["title"] or outline["title"]
    tsize = fit_block(title, CONTENT_W - emu(0.9), emu(2.05),
                      (44, 40, 36, 32, 28, 24), line_mult=1.12)
    cv.text("Title", MARGIN_X + emu(0.28), emu(2.05), CONTENT_W - emu(0.9), emu(2.05),
            [paragraph(title, tsize, p["fg"], bold=True, line_pct=112, font=p["font"])])
    cv.add_shape("Underline", "rect", MARGIN_X + emu(0.28), emu(4.28), emu(1.5), emu(0.055),
                 fill=p["accent"])

    subtitle = slide.get("subtitle") or ""
    if not subtitle and slide["bullets"]:
        subtitle = "  ".join(slide["bullets"])
    if subtitle:
        ssize = fit_block(subtitle, CONTENT_W - emu(1.2), emu(0.95),
                          (20, 18, 16, 14), line_mult=1.25)
        cv.text("Subtitle", MARGIN_X + emu(0.28), emu(4.55), CONTENT_W - emu(1.2), emu(0.95),
                [paragraph(subtitle, ssize, p["muted"], line_pct=125, font=p["font"])])

    cv.add_shape("Footer Line", "rect", MARGIN_X, emu(6.55), CONTENT_W, emu(0.012),
                 fill=p["line"])
    cv.text("Brand", MARGIN_X, emu(6.62), emu(5.0), emu(0.32),
            [paragraph("VV-Plus", 10, p["muted"], line_pct=100, spc=300, font=p["font"])])


def _render_section(cv, slide, idx, total, p):
    cv.text("Section Number", emu(8.20), emu(0.70), emu(4.30), emu(2.10),
            [paragraph("%02d" % idx, 110, p["primary"], bold=True, align="r",
                       line_pct=100, alpha_pct=18, font=p["font"])])
    cv.add_shape("Section Rule", "rect", MARGIN_X, emu(2.60), emu(0.09), emu(1.75),
                 fill=p["primary"])
    cv.text("Part Label", MARGIN_X + emu(0.30), emu(2.55), emu(6.0), emu(0.45),
            [paragraph("PART %02d" % idx, 13, p["primary"], bold=True,
                       line_pct=100, spc=200, font=p["font"])])
    title = slide["title"] or "章节"
    tsize = fit_block(title, emu(7.0), emu(1.95), (40, 36, 32, 28, 24), line_mult=1.12)
    cv.text("Title", MARGIN_X + emu(0.30), emu(3.00), emu(7.0), emu(1.95),
            [paragraph(title, tsize, p["fg"], bold=True, line_pct=112, font=p["font"])])
    if slide["bullets"]:
        sub = "  ·  ".join(slide["bullets"][:3])
        ssize = fit_block(sub, emu(7.0), emu(0.90), (16, 15, 14, 12), line_mult=1.3)
        cv.text("Section Sub", MARGIN_X + emu(0.30), emu(5.25), emu(7.0), emu(0.90),
                [paragraph(sub, ssize, p["muted"], line_pct=130, font=p["font"])])
    _render_footer(cv, idx, total, p)


def _table_title(cv, slide, p):
    title = slide["title"] or "要点"
    tsize = fit_block(title, CONTENT_W, TITLE_H, (32, 30, 28, 26, 24, 22), line_mult=1.10)
    cv.text("Title", MARGIN_X, TITLE_Y, CONTENT_W, TITLE_H,
            [paragraph(title, tsize, p["fg"], bold=True, line_pct=110, font=p["font"])])
    cv.add_shape("Rule Accent", "rect", MARGIN_X, emu(1.60), emu(0.90), emu(0.055),
                 fill=p["primary"])
    cv.add_shape("Rule Base", "rect", MARGIN_X + emu(1.02), emu(1.615),
                 CONTENT_W - emu(1.02), emu(0.012), fill=p["line"])


def _bullet_paras(items, size, p):
    paras = []
    for i, item in enumerate(items):
        paras.append(paragraph(
            item, size, p["fg"], line_pct=128,
            before_pt=0 if i == 0 else 10,
            bullet="•", bullet_color=p["primary"],
            marL=emu(0.40), indent=-emu(0.28), font=p["font"],
        ))
    return paras


def _render_bullets(cv, slide, idx, total, p):
    _table_title(cv, slide, p)
    bullets = slide["bullets"]
    if bullets:
        inset = 2 * emu(0.05) + emu(0.40)
        single_size = fit_bullets(bullets, CONTENT_W, BODY_H, inset_x=inset)
        single_ok = bullets_fit(bullets, CONTENT_W, BODY_H, single_size, inset_x=inset)
        use_columns = False
        # 要点多到单栏字号要小于 12pt（或 10pt 仍放不下）时，自动降级成双栏，
        # 让字号回到可读范围，同时保证内容不丢、页数不变。
        if len(bullets) >= 4 and (single_size < 12 or not single_ok):
            gutter = emu(0.55)
            col_w = int((CONTENT_W - gutter) / 2)
            half = (len(bullets) + 1) // 2
            groups = [bullets[:half], bullets[half:]]
            col_sizes = [fit_bullets(items, col_w, BODY_H, inset_x=inset)
                         for items in groups if items]
            if col_sizes and min(col_sizes) > single_size:
                use_columns = True
            elif not single_ok and col_sizes and all(
                    bullets_fit(items, col_w, BODY_H, size, inset_x=inset)
                    for items, size in zip([g for g in groups if g], col_sizes)):
                use_columns = True
        if use_columns:
            _render_bullet_columns(cv, bullets, p)
        else:
            cv.text("Bullets", MARGIN_X, BODY_Y, CONTENT_W, BODY_H,
                    _bullet_paras(bullets, single_size, p))
    else:
        cv.text("Empty", MARGIN_X, BODY_Y, CONTENT_W, emu(0.80),
                [paragraph("（本页无要点）", 18, p["muted"], line_pct=125, font=p["font"])])
    _render_footer(cv, idx, total, p)


def _render_bullet_columns(cv, bullets, p):
    gutter = emu(0.55)
    col_w = int((CONTENT_W - gutter) / 2)
    half = (len(bullets) + 1) // 2
    columns = [bullets[:half], bullets[half:]]
    inset = 2 * emu(0.05) + emu(0.40)
    for ci, items in enumerate(columns):
        if not items:
            continue
        x = MARGIN_X + ci * (col_w + gutter)
        bsize = fit_bullets(items, col_w, BODY_H, inset_x=inset)
        cv.text("Column %d" % (ci + 1), x, BODY_Y, col_w, BODY_H,
                _bullet_paras(items, bsize, p))
    if columns[0] and columns[1]:
        cv.add_shape("Column Divider", "rect", MARGIN_X + col_w + gutter // 2,
                     BODY_Y, emu(0.012), BODY_H, fill=p["line"])


def _render_two_col(cv, slide, idx, total, p):
    _table_title(cv, slide, p)
    bullets = slide["bullets"]
    half = (len(bullets) + 1) // 2
    columns = [bullets[:half], bullets[half:]]
    gutter = emu(0.55)
    col_w = int((CONTENT_W - gutter) / 2)
    inset = 2 * emu(0.05) + emu(0.40)
    for ci, items in enumerate(columns):
        if not items:
            continue
        x = MARGIN_X + ci * (col_w + gutter)
        bsize = fit_bullets(items, col_w, BODY_H, inset_x=inset)
        cv.text("Column %d" % (ci + 1), x, BODY_Y, col_w, BODY_H,
                _bullet_paras(items, bsize, p))
    if bullets:
        cv.add_shape("Column Divider", "rect", MARGIN_X + col_w + gutter // 2,
                     BODY_Y, emu(0.012), BODY_H, fill=p["line"])
    _render_footer(cv, idx, total, p)


def _render_quote(cv, slide, idx, total, p):
    bullets = slide["bullets"]
    if slide["title"]:
        quote_text = slide["title"]
        attribution = bullets[0] if bullets else ""
    else:
        quote_text = bullets[0] if bullets else ""
        attribution = bullets[1] if len(bullets) > 1 else ""
    cv.text("Quote Mark", emu(0.95), emu(0.95), emu(1.40), emu(1.40),
            [paragraph("“", 110, p["accent"], bold=True, line_pct=100,
                       alpha_pct=35, font=p["font"])])
    qsize = fit_block(quote_text, emu(10.2), emu(2.55),
                      (36, 32, 30, 28, 26, 24, 22, 20), line_mult=1.30)
    cv.text("Quote", emu(1.55), emu(2.30), emu(10.2), emu(2.60),
            [paragraph(quote_text, qsize, p["fg"], line_pct=130, font=p["font"])])
    cv.add_shape("Quote Rule", "rect", emu(1.55), emu(5.10), emu(1.10), emu(0.05),
                 fill=p["primary"])
    if attribution:
        cv.text("Attribution", emu(1.55), emu(5.35), emu(9.50), emu(0.70),
                [paragraph("— " + attribution, 16, p["muted"], line_pct=120,
                           font=p["font"])])
    _render_footer(cv, idx, total, p)


def _render_end(cv, slide, outline, p):
    cv.add_shape("Glow Disc", "ellipse", emu(4.60), emu(0.20), emu(4.20), emu(4.20),
                 fill=p["primary"], alpha_pct=6)
    cv.add_shape("End Rule", "rect", (SLIDE_W - emu(1.30)) // 2, emu(2.35),
                 emu(1.30), emu(0.06), fill=p["primary"])
    title = slide["title"] or "感谢观看"
    tsize = fit_block(title, CONTENT_W, emu(1.35), (46, 42, 38, 34, 30), line_mult=1.12)
    cv.text("End Title", MARGIN_X, emu(2.60), CONTENT_W, emu(1.35),
            [paragraph(title, tsize, p["fg"], bold=True, align="ctr",
                       line_pct=112, font=p["font"])])
    bullets = slide["bullets"] or ([outline["subtitle"]] if outline.get("subtitle") else [])
    if bullets:
        line = "  ·  ".join(bullets[:4])
        ssize = fit_block(line, CONTENT_W, emu(0.95), (20, 18, 16, 14), line_mult=1.25)
        cv.text("End Sub", MARGIN_X, emu(4.15), CONTENT_W, emu(0.95),
                [paragraph(line, ssize, p["muted"], align="ctr", line_pct=125,
                           font=p["font"])])
    cv.text("Brand", MARGIN_X, emu(6.55), CONTENT_W, emu(0.35),
            [paragraph("VV-Plus", 10, p["muted"], align="ctr", line_pct=100,
                       spc=300, font=p["font"])])


# ---------------------------------------------------------------------------
# outline 规整
# ---------------------------------------------------------------------------

_LAYOUT_ALIASES = {
    "title": "title", "cover": "title", "intro": "title", "标题": "title",
    "bullets": "bullets", "bullet": "bullets", "content": "bullets",
    "points": "bullets", "要点": "bullets",
    "section": "section", "chapter": "section", "part": "section", "章节": "section",
    "quote": "quote", "quotation": "quote", "引用": "quote",
    "two_col": "two_col", "two-col": "two_col", "twocol": "two_col",
    "columns": "two_col", "two_column": "two_col", "双栏": "two_col",
    "end": "end", "ending": "end", "thanks": "end", "closing": "end", "结尾": "end",
}


def normalize_outline(raw):
    if not isinstance(raw, dict):
        raise SystemExit("outline 必须是 JSON 对象")
    if "slides" not in raw and isinstance(raw.get("outline"), dict):
        raw = raw["outline"]
    title = clean_text(raw.get("title")) or "未命名演示"
    subtitle = clean_text(raw.get("subtitle"))
    theme = clean_text(raw.get("theme")) or "vv-dark"
    top_notes = clean_text(raw.get("notes"))

    raw_slides = raw.get("slides")
    if not isinstance(raw_slides, list):
        raw_slides = []

    slides = []
    for item in raw_slides:
        if not isinstance(item, dict):
            continue
        key = clean_text(item.get("layout") or item.get("type") or "bullets")
        key = key.lower().replace(" ", "_").replace("-", "_")
        layout = _LAYOUT_ALIASES.get(key, "bullets")
        slide = {
            "layout": layout,
            "title": clean_text(item.get("title")),
            "bullets": [],
            "notes": clean_text(item.get("notes")),
        }
        if layout == "title":
            slide["subtitle"] = clean_text(item.get("subtitle"))
        candidate = item.get("bullets")
        if not isinstance(candidate, list):
            for alt in ("points", "items", "content", "lines"):
                if isinstance(item.get(alt), list):
                    candidate = item[alt]
                    break
        if isinstance(candidate, list):
            for bullet in candidate:
                text = clean_text(bullet)
                if text:
                    slide["bullets"].append(text)
        slides.append(slide)

    if not slides:
        slides = [
            {"layout": "title", "title": title, "subtitle": subtitle,
             "bullets": [], "notes": top_notes},
            {"layout": "end", "title": "感谢观看",
             "bullets": [subtitle] if subtitle else [], "notes": ""},
        ]
    else:
        if slides[0]["layout"] != "title":
            slides.insert(0, {"layout": "title", "title": title, "subtitle": subtitle,
                              "bullets": [], "notes": ""})
        if slides[-1]["layout"] != "end":
            slides.append({"layout": "end", "title": "感谢观看",
                           "bullets": [subtitle] if subtitle else [], "notes": ""})

    for slide in slides:
        if slide["layout"] == "title":
            if not slide.get("title"):
                slide["title"] = title
            if not slide.get("subtitle"):
                slide["subtitle"] = subtitle
        if slide["layout"] == "end" and not slide["title"]:
            slide["title"] = "感谢观看"

    return {"title": title, "subtitle": subtitle, "theme": theme, "slides": slides}


# ---------------------------------------------------------------------------
# 打包
# ---------------------------------------------------------------------------

def render_deck_parts(outline, palette):
    """返回 (parts dict, notes_count)。"""
    slides = outline["slides"]
    total = len(slides)
    parts = {}
    notes_count = 0

    for idx, slide in enumerate(slides, 1):
        cv = Canvas(palette)
        layout = slide["layout"]
        if layout == "title":
            _render_title(cv, slide, outline, palette)
        elif layout == "section":
            _render_section(cv, slide, idx, total, palette)
        elif layout == "two_col":
            _render_two_col(cv, slide, idx, total, palette)
        elif layout == "quote":
            _render_quote(cv, slide, idx, total, palette)
        elif layout == "end":
            _render_end(cv, slide, outline, palette)
        else:
            _render_bullets(cv, slide, idx, total, palette)

        parts["ppt/slides/slide%d.xml" % idx] = cv.xml()
        rels = [("rId1", RT["slideLayout"], "../slideLayouts/slideLayout1.xml")]
        notes_text = slide.get("notes") or ""
        if notes_text:
            notes_count += 1
            parts["ppt/notesSlides/notesSlide%d.xml" % idx] = notes_slide_xml(notes_text, palette)
            parts["ppt/notesSlides/_rels/notesSlide%d.xml.rels" % idx] = rels_xml([
                ("rId1", RT["notesMaster"], "../notesMasters/notesMaster1.xml"),
                ("rId2", RT["slide"], "../slides/slide%d.xml" % idx),
            ])
            rels.append(("rId2", RT["notesSlide"], "../notesSlides/notesSlide%d.xml" % idx))
        parts["ppt/slides/_rels/slide%d.xml.rels" % idx] = rels_xml(rels)

    parts["ppt/theme/theme1.xml"] = theme_xml(palette)
    # 备注母版需要独立的 theme 部件：与幻灯片母版共用同一个 theme 会被 PowerPoint
    # 判定为包损坏（0x80070570），这里按标准结构给 notesMaster 单独一份 theme2。
    parts["ppt/theme/theme2.xml"] = theme_xml(palette)
    parts["ppt/slideMasters/slideMaster1.xml"] = slide_master_xml(palette)
    parts["ppt/slideMasters/_rels/slideMaster1.xml.rels"] = rels_xml([
        ("rId1", RT["slideLayout"], "../slideLayouts/slideLayout1.xml"),
        ("rId2", RT["theme"], "../theme/theme1.xml"),
    ])
    parts["ppt/slideLayouts/slideLayout1.xml"] = slide_layout_xml(palette)
    parts["ppt/slideLayouts/_rels/slideLayout1.xml.rels"] = rels_xml([
        ("rId1", RT["slideMaster"], "../slideMasters/slideMaster1.xml"),
    ])
    parts["ppt/notesMasters/notesMaster1.xml"] = notes_master_xml(palette)
    parts["ppt/notesMasters/_rels/notesMaster1.xml.rels"] = rels_xml([
        ("rId1", RT["theme"], "../theme/theme2.xml"),
    ])
    parts["ppt/presProps.xml"] = pres_props_xml()
    parts["ppt/viewProps.xml"] = view_props_xml()
    parts["ppt/tableStyles.xml"] = table_styles_xml()

    theme_rid = total + 2
    pres_rels = [("rId1", RT["slideMaster"], "slideMasters/slideMaster1.xml")]
    for idx in range(1, total + 1):
        pres_rels.append(("rId%d" % (idx + 1), RT["slide"], "slides/slide%d.xml" % idx))
    pres_rels.extend([
        ("rId%d" % theme_rid, RT["theme"], "theme/theme1.xml"),
        ("rId%d" % (theme_rid + 1), RT["presProps"], "presProps.xml"),
        ("rId%d" % (theme_rid + 2), RT["viewProps"], "viewProps.xml"),
        ("rId%d" % (theme_rid + 3), RT["tableStyles"], "tableStyles.xml"),
        ("rId%d" % (theme_rid + 4), RT["notesMaster"], "notesMasters/notesMaster1.xml"),
    ])
    notes_master_rid = "rId%d" % (theme_rid + 4)
    parts["ppt/presentation.xml"] = presentation_xml(total, notes_master_rid)
    parts["ppt/_rels/presentation.xml.rels"] = rels_xml(pres_rels)

    parts["_rels/.rels"] = rels_xml([
        ("rId1", RT["officeDocument"], "ppt/presentation.xml"),
        ("rId2", RT["core"], "docProps/core.xml"),
        ("rId3", RT["app"], "docProps/app.xml"),
    ])
    parts["docProps/core.xml"] = core_props_xml(outline["title"])
    parts["docProps/app.xml"] = app_props_xml(total, notes_count)
    return parts, notes_count


CONTENT_TYPES = {
    "ppt/presentation.xml":
        "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
    "ppt/slideMasters/slideMaster1.xml":
        "application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml",
    "ppt/slideLayouts/slideLayout1.xml":
        "application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml",
    "ppt/notesMasters/notesMaster1.xml":
        "application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml",
    "ppt/theme/theme1.xml":
        "application/vnd.openxmlformats-officedocument.theme+xml",
    "ppt/presProps.xml":
        "application/vnd.openxmlformats-officedocument.presentationml.presProps+xml",
    "ppt/viewProps.xml":
        "application/vnd.openxmlformats-officedocument.presentationml.viewProps+xml",
    "ppt/tableStyles.xml":
        "application/vnd.openxmlformats-officedocument.presentationml.tableStyles+xml",
    "docProps/core.xml":
        "application/vnd.openxmlformats-package.core-properties+xml",
    "docProps/app.xml":
        "application/vnd.openxmlformats-officedocument.extended-properties+xml",
}


def content_type_for(path):
    if path in CONTENT_TYPES:
        return CONTENT_TYPES[path]
    if path.startswith("ppt/slides/slide") and path.endswith(".xml"):
        return "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"
    if path.startswith("ppt/notesSlides/notesSlide") and path.endswith(".xml"):
        return "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"
    if path.startswith("ppt/theme/theme") and path.endswith(".xml"):
        return "application/vnd.openxmlformats-officedocument.theme+xml"
    return None


def content_types_xml(parts):
    defaults = (
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
    )
    overrides = []
    for path in sorted(parts):
        if path.endswith(".rels"):
            continue
        ctype = content_type_for(path)
        if ctype:
            overrides.append('<Override PartName="/%s" ContentType="%s"/>' % (path, ctype))
    return (
        XML_HEADER
        + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        + defaults + "".join(overrides) + "</Types>"
    )


def write_package(parts, out_path):
    all_parts = dict(parts)
    all_parts["[Content_Types].xml"] = content_types_xml(all_parts)
    order = ["[Content_Types].xml", "_rels/.rels"]
    order += [name for name in sorted(all_parts) if name not in order]
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in order:
            data = all_parts[name]
            if isinstance(data, str):
                data = data.encode("utf-8")
            zf.writestr(name, data)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_arg_parser():
    parser = argparse.ArgumentParser(
        prog="make_pptx.py",
        description="VV-Plus 离线 PPTX 生成器（纯标准库，可编辑 16:9）",
    )
    parser.add_argument("--spec", required=True, help="outline JSON 文件路径")
    parser.add_argument("--out", required=True, help="输出 .pptx 路径")
    parser.add_argument("--theme", default=None,
                        help="主题名（默认取 outline.theme，再回退 vv-dark）")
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
        outline = normalize_outline(raw)

        script_dir = os.path.dirname(os.path.abspath(__file__))
        themes_path = args.templates or os.path.join(script_dir, "themes.json")
        themes = load_themes(themes_path)
        theme_name = clean_text(args.theme) or outline["theme"] or "vv-dark"
        palette = theme_palette(pick_theme(themes, theme_name))

        parts, notes_count = render_deck_parts(outline, palette)

        out_path = os.path.abspath(args.out)
        out_dir = os.path.dirname(out_path)
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        write_package(parts, out_path)

        result = {
            "ok": True,
            "out": out_path,
            "file": os.path.basename(out_path),
            "slides": len(outline["slides"]),
            "notes": notes_count,
            "theme": theme_name,
            "theme_name": palette["name"],
            "size": os.path.getsize(out_path),
        }
        # 方便后端直接拼 outbox 相对路径（cwd=包根时即 "outbox/ppt/xxx.pptx"）
        try:
            rel = os.path.relpath(out_path)
            if not rel.startswith("..") and not os.path.isabs(rel):
                result["path"] = rel.replace(os.sep, "/")
        except ValueError:
            pass
        line = json.dumps(result, ensure_ascii=True) + "\n"
        sys.stdout.write(line)
        return 0
    except SystemExit:
        raise
    except Exception as exc:  # 给后端一个可读的失败信息
        sys.stderr.write("make_pptx.py 生成失败：%s\n" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
