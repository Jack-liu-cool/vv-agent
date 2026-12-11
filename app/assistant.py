#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""VV-Agent v3.4 · 聊天直连助手（文献→PPT / 模板模仿 / 图片生成 / 系统信息 / 会话文档）

职责（由 app/server.py 调用）：
  - 会话文档固定：memory/session_docs.json 原子读写
  - 聊天直接做 PPT：云端（失败回退本地）生成大纲，优先用 tools/make_pptx.py；
    若当前文档是上传的 .pptx 模板，则用 python-pptx 打开模板、保留母版/版式生成新 PPT
  - 直接生成图片：prefs.image.online_api（OpenAI 兼容）→ outbox/image/*.png；
    未配置但联网开启 → cataas.com 免费猫图（明确标注非 AI 生成）；都不可用抛 503
  - 系统信息：app/sysinfo.py（缺失时兜底），供 /api/system/info 与聊天直答
  - 会话文档绑定：GET/POST /api/session/doc 的后端实现

安全：只写 outbox/ 与 memory/；云端 prompt 只发文档/需求，不读取/发送 secrets。
"""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import re
import secrets
import secure_secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

VERSION = "1.0.0"

BASE = None
CONFIG = {}
GET_LLAMA = None
LOG = None

OUTBOX_DIR = None
PPT_DIR = None
IMAGE_DIR = None
SESSION_DOCS_PATH = None

_LOCK = threading.RLock()
_GPU_CACHE = {"ts": 0.0, "names": []}
_PENDING_PLANS = {}

ORGANIZE_RE = re.compile(r"(整理|归类|清理)", re.IGNORECASE)
_WIN_PATH_RE = re.compile(r'([A-Za-z]:[\\/][^，。！？!?；;\n\r"]+)')

IMAGE_RATIOS = {
    "1:1": (900, 900),
    "16:9": (1280, 720),
    "9:16": (720, 1280),
    "4:3": (1200, 900),
    "3:4": (900, 1200),
    "3:2": (1200, 800),
    "2:3": (800, 1200),
}
OPENAI_IMAGE_SIZES = {
    "1:1": "1024x1024",
    "16:9": "1792x1024",
    "9:16": "1024x1792",
    "4:3": "1024x1024",
    "3:4": "1024x1024",
    "3:2": "1792x1024",
    "2:3": "1024x1792",
}

PPT_RE = re.compile(
    r"(做|制作|生成|出|弄|来|写|整理|总结|汇总|转|改)(一?个|一份|份)?[^。！？\n]{0,10}"
    r"(PPT|ppt|幻灯片|演示文稿|汇报材料)|"
    r"(做成|变成|转成|总结成|整理成)[^。！？\n]{0,6}(PPT|ppt|幻灯片|演示文稿)|"
    r"(PPT|ppt|幻灯片|演示文稿)(大纲|汇报|总结)|汇报PPT",
    re.IGNORECASE,
)
IMAGE_RE = re.compile(
    r"(画|绘制|生成|做|来|给我|帮我|弄|搞|出)(一?张|一幅|一个|只|个)?[^。！？\n]{0,16}"
    r"(图|图片|照片|插画|海报|壁纸|头像|猫|狗|风景|插画)|"
    r"(来|要)(一?张|一幅)[^。！？\n]{0,10}(图|图片|照片|海报|猫)",
    re.IGNORECASE,
)
SYSTEM_RE = re.compile(
    r"(内存|运存|CPU|处理器|显卡|GPU|硬盘|磁盘|系统|电脑配置|本机配置|"
    r"多少G|多大内存|什么CPU)",
    re.IGNORECASE,
)

try:
    import plus  # type: ignore
except Exception:  # pragma: no cover
    plus = None


class AssistantError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = int(status)


# ---------------------------------------------------------------------------
# 初始化 / 基础
# ---------------------------------------------------------------------------

def configure(base, config=None, get_llama=None, log_func=None):
    global BASE, CONFIG, GET_LLAMA, LOG
    global OUTBOX_DIR, PPT_DIR, IMAGE_DIR, SESSION_DOCS_PATH
    resolved = Path(base).resolve()
    BASE = resolved
    CONFIG = dict(config or {})
    GET_LLAMA = get_llama
    LOG = log_func
    OUTBOX_DIR = resolved / "outbox"
    PPT_DIR = OUTBOX_DIR / "ppt"
    IMAGE_DIR = OUTBOX_DIR / "image"
    SESSION_DOCS_PATH = resolved / "memory" / "session_docs.json"
    for directory in (PPT_DIR, IMAGE_DIR, resolved / "memory"):
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
    return True


def _ensure_init():
    if BASE is None:
        raise AssistantError("助手模块未初始化", 500)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _log(msg):
    try:
        if callable(LOG):
            LOG(msg)
    except Exception:
        pass


def _load_prefs() -> dict:
    data = None
    try:
        if plus is not None and getattr(plus, "PREFS_PATH", None):
            loaded = plus.load_prefs()
            if isinstance(loaded, dict):
                data = loaded
    except Exception:
        data = None
    if data is None:
        try:
            path = (BASE / "preferences.json") if BASE else None
            if path and path.exists():
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
        except Exception:
            data = {}
    return data or {}


def _network_enabled() -> bool:
    try:
        return bool((_load_prefs().get("network") or {}).get("enabled"))
    except Exception:
        return False


def _safe_filename(text: str, fallback="VV", limit=60) -> str:
    value = re.sub(r"[^\w\u4e00-\u9fff\-]+", "-", str(text or "").strip(), flags=re.UNICODE)
    value = value.strip("-_ .")
    if not value:
        value = fallback
    return value[:limit]


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _write_json_atomic(path: Path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# 会话文档固定
# ---------------------------------------------------------------------------

def _load_session_store() -> dict:
    if not SESSION_DOCS_PATH or not SESSION_DOCS_PATH.exists():
        return {}
    try:
        data = json.loads(SESSION_DOCS_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def _save_session_store(data: dict):
    if not SESSION_DOCS_PATH:
        return
    _write_json_atomic(SESSION_DOCS_PATH, data)


def bind_session_doc(session: str, doc_id):
    """绑定/解绑会话文档；doc_id 为空表示解绑。返回 {session,doc_id,updated}。"""
    _ensure_init()
    key = str(session or "").strip()
    if not key:
        raise AssistantError("session 不能为空", 400)
    doc = str(doc_id or "").strip()
    with _LOCK:
        data = _load_session_store()
        if doc:
            data[key] = {"doc_id": doc, "updated": _now_iso()}
            if len(data) > 500:
                ordered = sorted(data.items(), key=lambda kv: kv[1].get("updated", ""))
                for old_key, _ in ordered[:len(data) - 500]:
                    data.pop(old_key, None)
        else:
            data.pop(key, None)
        _save_session_store(data)
        record = data.get(key) or {}
    return {"session": key, "doc_id": record.get("doc_id", ""),
            "updated": record.get("updated", "")}


def get_session_doc(session: str) -> dict:
    _ensure_init()
    key = str(session or "").strip()
    if not key:
        return {"session": "", "doc_id": "", "updated": ""}
    with _LOCK:
        data = _load_session_store()
    record = data.get(key) or {}
    return {"session": key, "doc_id": str(record.get("doc_id") or ""),
            "updated": str(record.get("updated") or "")}


# ---------------------------------------------------------------------------
# 系统信息
# ---------------------------------------------------------------------------

def _gpu_names():
    now = time.time()
    with _LOCK:
        if now - _GPU_CACHE["ts"] < 120 and _GPU_CACHE["names"]:
            return list(_GPU_CACHE["names"])
    names = []
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NoLogo", "-Command",
             "(Get-CimInstance Win32_VideoController).Name"],
            capture_output=True, timeout=12,
            creationflags=0x08000000 if os.name == "nt" else 0,
        )
        if proc.returncode == 0:
            raw = (proc.stdout or b"").decode("utf-8", "replace")
            names = [line.strip() for line in raw.splitlines() if line.strip()]
    except Exception:
        names = []
    with _LOCK:
        _GPU_CACHE["ts"] = now
        _GPU_CACHE["names"] = names
    return names


def _fallback_system_info() -> dict:
    import platform
    info = {"os": "{} {}".format(platform.system(), platform.version()),
            "hostname": platform.node(), "cpu": {"name": platform.processor() or "unknown",
                                                 "cores": os.cpu_count() or 1,
                                                 "load_percent": 0.0},
            "memory": {"total_gb": 0.0, "available_gb": 0.0, "used_percent": 0.0},
            "disks": [], "python": platform.python_version()}
    try:
        import ctypes
        class _MEM(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
                (name, ctypes.c_ulonglong) for name in
                ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
                 "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")]
        stat = _MEM()
        stat.dwLength = ctypes.sizeof(_MEM)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)) and stat.ullTotalPhys:
            info["memory"] = {
                "total_gb": round(stat.ullTotalPhys / 1024 ** 3, 1),
                "available_gb": round(stat.ullAvailPhys / 1024 ** 3, 1),
                "used_percent": float(stat.dwMemoryLoad),
            }
    except Exception:
        pass
    try:
        import shutil
        usage = shutil.disk_usage(str(BASE))
        info["disks"] = [{"drive": str(BASE)[:2], "total_gb": round(usage.total / 1024 ** 3, 1),
                          "free_gb": round(usage.free / 1024 ** 3, 1),
                          "used_percent": round(usage.used * 100.0 / usage.total, 1)}]
    except Exception:
        pass
    return info


def system_info() -> dict:
    _ensure_init()
    info = None
    try:
        sysinfo_path = Path(__file__).resolve().parent / "sysinfo.py"
        spec = importlib.util.spec_from_file_location("vv_sysinfo", str(sysinfo_path))
        if spec and spec.loader:
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            info = module.system_info()
    except Exception:
        info = None
    if not isinstance(info, dict):
        info = _fallback_system_info()
    try:
        names = _gpu_names()
        if names:
            info.setdefault("gpu", names)
    except Exception:
        pass
    return info


def format_system_info(info: dict) -> str:
    cpu = info.get("cpu") or {}
    memory = info.get("memory") or {}
    disks = info.get("disks") or []
    gpus = info.get("gpu") or []
    lines = ["本机实时系统信息：",
             "- 系统：{}（主机名 {}）".format(info.get("os", "未知"), info.get("hostname", "")),
             "- CPU：{}（{} 核，当前负载 {}%）".format(
                 cpu.get("name", "未知"), cpu.get("cores", "?"), cpu.get("load_percent", "?"))]
    if memory:
        lines.append("- 内存：共 {} GB，可用 {} GB（已用 {}%）".format(
            memory.get("total_gb", "?"), memory.get("available_gb", "?"),
            memory.get("used_percent", "?")))
    if disks:
        lines.append("- 硬盘：" + "；".join(
            "{} 共 {} GB / 可用 {} GB".format(d.get("drive", "?"), d.get("total_gb", "?"),
                                             d.get("free_gb", "?")) for d in disks))
    if gpus:
        lines.append("- 显卡：" + "、".join(gpus))
    return "\n".join(lines)


def system_chat_context(message: str) -> str:
    text = str(message or "").strip()
    if not text or not SYSTEM_RE.search(text):
        return ""
    try:
        return format_system_info(system_info())
    except Exception as exc:
        return "读取系统信息失败：{}".format(exc)


# ---------------------------------------------------------------------------
# 云端 / 本地模型
# ---------------------------------------------------------------------------

def _read_cloud_key() -> str:
    key = ""
    try:
        path = (BASE / "secrets.json") if BASE else None
        if path and path.exists():
            data = secure_secrets.load(path)
            if isinstance(data, dict):
                key = str(data.get("cloud_api_key") or data.get("api_key") or "")
    except Exception:
        key = ""
    if not key:
        try:
            cloud = (_load_prefs().get("llm") or {}).get("cloud") or {}
            key = str(cloud.get("api_key") or "")
        except Exception:
            key = ""
    return key.strip()


def _cloud_config():
    prefs = _load_prefs()
    llm = prefs.get("llm") or {}
    provider = str(llm.get("provider") or "local").lower()
    cloud = llm.get("cloud") or {}
    base_url = str(cloud.get("base_url") or "").strip().rstrip("/")
    model = str(cloud.get("model") or "").strip()
    key = _read_cloud_key()
    if provider != "cloud" or not base_url or not model or not key:
        return None
    return {"base_url": base_url, "model": model, "api_key": key}


def _cloud_url(base_url: str, suffix: str) -> str:
    url = base_url.rstrip("/")
    if url.endswith("/v1"):
        return url + suffix
    if url.endswith(suffix):
        return url
    return url + "/v1" + suffix


def _cloud_chat(messages, temperature=0.2, max_tokens=3000, timeout=180) -> str:
    conf = _cloud_config()
    if not conf:
        raise AssistantError("云端大脑未配置", 503)
    payload = {"model": conf["model"], "messages": messages,
               "temperature": float(temperature), "max_tokens": int(max_tokens),
               "stream": False}
    request = urllib.request.Request(
        _cloud_url(conf["base_url"], "/chat/completions"),
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + conf["api_key"],
                 "User-Agent": "VV-Agent/3.4 assistant"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(16 * 1024 * 1024)
        obj = json.loads(raw.decode("utf-8", "replace"))
        choices = obj.get("choices") or []
        return str((choices[0].get("message") or {}).get("content") or "")
    except Exception as exc:
        raise AssistantError("云端模型调用失败：{}".format(exc), 502)


def _local_chat(messages, temperature=0.3, max_tokens=1000, timeout=180) -> str:
    llama = None
    try:
        llama = GET_LLAMA() if callable(GET_LLAMA) else None
    except Exception:
        llama = None
    if llama is None:
        raise AssistantError("本地模型未就绪", 503)
    try:
        if not llama.alive():
            raise AssistantError("本地模型未就绪", 503)
        return str(llama.complete(messages, temperature=temperature,
                                  max_tokens=max_tokens, timeout=timeout) or "")
    except AssistantError:
        raise
    except Exception as exc:
        raise AssistantError("本地模型调用失败：{}".format(exc), 502)


def _extract_json(text: str):
    text = str(text or "").strip()
    cleaned = re.sub(r"```(?:json|JSON)?\s*", "", text).replace("```", "").strip()
    for candidate in (cleaned, text):
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    start = cleaned.find("{")
    while start != -1:
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(cleaned)):
            ch = cleaned[index]
            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
                continue
            if ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(cleaned[start:index + 1])
                        if isinstance(obj, dict):
                            return obj
                    except Exception:
                        pass
                    break
        start = cleaned.find("{", start + 1)
    return None


# ---------------------------------------------------------------------------
# PPT
# ---------------------------------------------------------------------------

def _ppt_theme() -> str:
    try:
        theme = str(((_load_prefs().get("ppt") or {}).get("theme") or "vv-dark")).strip()
    except Exception:
        theme = "vv-dark"
    return theme or "vv-dark"


def _normalize_outline(obj, doc) -> dict:
    if not isinstance(obj, dict):
        raise AssistantError("大纲不是 JSON 对象", 502)
    title = str(obj.get("title") or "").strip()
    if not title:
        title = Path(str(doc.get("name") or "未命名文档")).stem
        title = title[:60] or "文档汇报"
    raw_slides = obj.get("slides")
    if not isinstance(raw_slides, list) or not raw_slides:
        raise AssistantError("大纲没有 slides", 502)
    slides = []
    for item in raw_slides[:20]:
        if not isinstance(item, dict):
            continue
        stitle = str(item.get("title") or "").strip()[:80]
        bullets = item.get("bullets")
        if isinstance(bullets, str):
            bullets = [bullets]
        clean_bullets = []
        if isinstance(bullets, list):
            for bullet in bullets[:8]:
                text = str(bullet or "").strip()
                if text:
                    clean_bullets.append(text[:100])
        if stitle or clean_bullets:
            slides.append({"title": stitle or "要点", "bullets": clean_bullets})
    if not slides:
        raise AssistantError("大纲 slides 为空", 502)
    return {"title": title, "slides": slides,
            "theme": str(obj.get("theme") or _ppt_theme()).strip() or "vv-dark"}


def _fallback_outline(doc) -> dict:
    text = str(doc.get("text") or "")
    title = Path(str(doc.get("name") or "文档")).stem[:60] or "文档汇报"
    paragraphs = [line.strip() for line in re.split(r"[\n。！？!?]+", text) if line.strip()]
    slides = []
    if paragraphs:
        slides.append({"title": "内容概览", "bullets": [p[:40] for p in paragraphs[:4]]})
        chunk = max(1, len(paragraphs[4:]) // 5 or 1)
        rest = paragraphs[4:]
        for index in range(0, min(len(rest), chunk * 5), chunk):
            part = rest[index:index + chunk]
            slides.append({"title": part[0][:30],
                           "bullets": [p[:40] for p in part[1:4]] or [p[:40] for p in part]})
    if not slides:
        slides = [{"title": "文档摘要", "bullets": ["（文档没有可用文本）"]}]
    return {"title": title, "slides": slides[:8], "theme": _ppt_theme()}


def _outline_prompt(doc) -> list:
    text = str(doc.get("text") or "")
    name = str(doc.get("name") or "文档")
    body = text[:12000]
    content = (
        "请根据下面的文档生成一份中文汇报 PPT 大纲。\n"
        "要求：6-12 页；每页 2-5 条要点；每条不超过 30 字；不要编造文档没有的关键数据；"
        "主题使用 vv-dark。\n"
        "输出格式：{\"title\":\"PPT 标题\",\"slides\":[{\"title\":\"页标题\","
        "\"bullets\":[\"要点1\",\"要点2\"]}],\"theme\":\"vv-dark\"}\n\n"
        "文档名：" + name + "\n文档内容：\n" + body
    )
    return [
        {"role": "system",
         "content": "你是中文 PPT 大纲生成器，只输出严格 JSON，不要 Markdown 围栏或解释。"},
        {"role": "user", "content": content},
    ]


def generate_outline(doc) -> tuple:
    """返回 (outline, source)。云端失败回退本地，再失败用规则大纲。"""
    messages = _outline_prompt(doc)
    try:
        text = _cloud_chat(messages, temperature=0.2, max_tokens=3000, timeout=180)
        obj = _extract_json(text)
        if obj is not None:
            return _normalize_outline(obj, doc), "cloud"
    except AssistantError as exc:
        _log("PPT 大纲云端生成失败，回退本地：{}".format(exc))
    try:
        text = _local_chat(messages, temperature=0.3, max_tokens=1000, timeout=180)
        obj = _extract_json(text)
        if obj is not None:
            return _normalize_outline(obj, doc), "local"
    except AssistantError as exc:
        _log("PPT 大纲本地生成失败，使用规则大纲：{}".format(exc))
    return _fallback_outline(doc), "fallback"


def _load_make_pptx():
    path = BASE / "tools" / "make_pptx.py"
    if not path.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location("vv_make_pptx", str(path))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)  # type: ignore[union-attr]
        return module
    except Exception as exc:
        _log("加载 tools/make_pptx.py 失败：{}".format(exc))
        return None


def _spec_for_make_pptx(outline: dict) -> dict:
    slides = [{"layout": "title", "title": outline["title"],
               "subtitle": "由 VV-Agent 根据文档自动生成"},
              {"layout": "section", "title": "内容目录",
               "bullets": [item["title"] for item in outline["slides"][:8]]}]
    for item in outline["slides"]:
        slides.append({"layout": "bullets", "title": item["title"],
                       "bullets": item["bullets"] or ["（无要点）"]})
    slides.append({"layout": "end", "title": "谢谢观看",
                   "bullets": ["由 VV-Agent 生成"]})
    return {"title": outline["title"], "theme": outline["theme"], "slides": slides}


def _make_pptx_with_tools(outline: dict, out_path: Path) -> int:
    module = _load_make_pptx()
    if module is None:
        raise AssistantError("tools/make_pptx.py 不可用", 500)
    spec = _spec_for_make_pptx(outline)
    normalized = module.normalize_outline(spec)
    theme_name = outline.get("theme") or _ppt_theme()
    try:
        themes = module.load_themes(str(BASE / "tools" / "themes.json"))
        palette = module.theme_palette(module.pick_theme(themes, theme_name))
    except Exception:
        palette = module.theme_palette(module.BUILTIN_THEMES["vv-dark"])
    parts, _notes = module.render_deck_parts(normalized, palette)
    module.write_package(parts, str(out_path))
    return len(normalized["slides"])


def _import_pptx():
    vendor = BASE / "app" / "vendor"
    for path in (vendor, vendor / "pptx", vendor / "python-pptx", vendor / "python_pptx"):
        if path.is_dir() and str(path) not in sys.path:
            sys.path.insert(0, str(path))
    try:
        import pptx  # type: ignore
        return pptx
    except Exception as exc:
        raise AssistantError("PPTX 组件缺失（app/vendor/pptx + Pillow）：{}".format(exc), 501)


def _make_pptx_simple(outline: dict, out_path: Path) -> int:
    """tools/make_pptx.py 不可用时的兜底：vendor python-pptx 深色简洁版。"""
    pptx = _import_pptx()
    from pptx.dml.color import RGBColor
    from pptx.util import Inches, Pt

    presentation = pptx.Presentation()
    presentation.slide_width = Inches(13.333)
    presentation.slide_height = Inches(7.5)
    blank = presentation.slide_layouts[6]

    def add_slide(title, bullets, title_size=30):
        slide = presentation.slides.add_slide(blank)
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = RGBColor(0x0F, 0x17, 0x2A)
        box = slide.shapes.add_textbox(Inches(0.7), Inches(0.7), Inches(11.9), Inches(1.4))
        frame = box.text_frame
        frame.word_wrap = True
        frame.text = title
        frame.paragraphs[0].font.size = Pt(title_size)
        frame.paragraphs[0].font.bold = True
        frame.paragraphs[0].font.color.rgb = RGBColor(0xF2, 0xF6, 0xFC)
        if bullets:
            body = slide.shapes.add_textbox(Inches(0.9), Inches(2.2), Inches(11.6), Inches(4.8))
            body_frame = body.text_frame
            body_frame.word_wrap = True
            for index, bullet in enumerate(bullets[:8]):
                paragraph = body_frame.paragraphs[0] if index == 0 else body_frame.add_paragraph()
                paragraph.text = "• " + str(bullet)
                paragraph.font.size = Pt(19)
                paragraph.font.color.rgb = RGBColor(0xD5, 0xE0, 0xF0)
                paragraph.space_after = Pt(10)
        return slide

    add_slide(outline["title"], [], 36)
    for item in outline["slides"]:
        add_slide(item["title"], item["bullets"] or ["（无要点）"])
    add_slide("谢谢观看", ["由 VV-Agent 生成"])
    presentation.save(str(out_path))
    return len(presentation.slides)


def _fill_placeholder_text(shape, lines, size=None):
    if shape is None or not getattr(shape, "has_text_frame", False):
        return
    frame = shape.text_frame
    frame.clear()
    first = True
    for line in lines:
        paragraph = frame.paragraphs[0] if first else frame.add_paragraph()
        paragraph.text = line
        first = False
        if size:
            for run in paragraph.runs:
                run.font.size = size


def _make_pptx_with_template(template_path: Path, outline: dict, out_path: Path) -> int:
    pptx = _import_pptx()
    try:
        presentation = pptx.Presentation(str(template_path))
    except Exception as exc:
        raise AssistantError("打开 PPT 模板失败：{}".format(exc), 400)
    layouts = list(presentation.slide_layouts)
    if not layouts:
        raise AssistantError("PPT 模板没有可用版式", 400)
    # 删除模板里的旧 slide（保留母版/主题/版式）
    try:
        sld_ids = presentation.slides._sldIdLst  # noqa: SLF001
        for sld_id in list(sld_ids):
            r_id = sld_id.rId
            presentation.part.drop_rel(r_id)
            sld_ids.remove(sld_id)
    except Exception:
        pass
    title_layout = layouts[0]
    content_layout = layouts[1] if len(layouts) > 1 else layouts[0]

    def add_slide(layout, title, bullets):
        slide = presentation.slides.add_slide(layout)
        title_shape = slide.shapes.title
        if title_shape is not None:
            _fill_placeholder_text(title_shape, [title])
        if bullets:
            body = None
            for placeholder in slide.placeholders:
                try:
                    if placeholder.placeholder_format.idx != 0 and \
                            placeholder.placeholder_format.type in (2, 7):
                        body = placeholder
                        break
                except Exception:
                    continue
            if body is not None:
                _fill_placeholder_text(body, bullets)
            else:
                left = int(presentation.slide_width * 0.08)
                top = int(presentation.slide_height * 0.24)
                width = int(presentation.slide_width * 0.84)
                height = int(presentation.slide_height * 0.64)
                box = slide.shapes.add_textbox(left, top, width, height)
                _fill_placeholder_text(box, bullets)
        return slide

    add_slide(title_layout, outline["title"], [])
    for item in outline["slides"]:
        add_slide(content_layout, item["title"], item["bullets"] or ["（无要点）"])
    add_slide(title_layout, "谢谢观看", ["由 VV-Agent 生成"])
    try:
        presentation.save(str(out_path))
    except Exception as exc:
        raise AssistantError("写入 PPT 失败：{}".format(exc), 500)
    return len(presentation.slides)


def _ppt_path(title: str) -> Path:
    PPT_DIR.mkdir(parents=True, exist_ok=True)
    base = _safe_filename(title, "PPT")
    stamp = _stamp()
    candidate = PPT_DIR / "{}-{}.pptx".format(base, stamp)
    counter = 2
    while candidate.exists() and counter < 100:
        candidate = PPT_DIR / "{}-{}-{}.pptx".format(base, stamp, counter)
        counter += 1
    return candidate


def generate_ppt(doc, requirement: str = "") -> dict:
    _ensure_init()
    if not isinstance(doc, dict) or not str(doc.get("text") or "").strip():
        raise AssistantError("当前会话还没有可用文档，请先上传 PDF/Word/文本/PPT 模板", 400)
    outline, source = generate_outline(doc)
    out_path = _ppt_path(outline["title"])
    theme = outline.get("theme") or _ppt_theme()
    template_path = None
    try:
        raw_template = str(doc.get("template_path") or "").strip()
        if raw_template:
            candidate = (BASE / raw_template).resolve()
            if candidate.is_file() and str(candidate).lower().endswith(".pptx"):
                template_path = candidate
    except Exception:
        template_path = None
    used_template = False
    warning = ""
    if template_path is not None:
        try:
            slides = _make_pptx_with_template(template_path, outline, out_path)
            used_template = True
        except AssistantError as exc:
            warning = "模板解析失败，已改用默认主题：{}".format(exc)
            _log(warning)
            try:
                slides = _make_pptx_with_tools(outline, out_path)
            except Exception as exc2:
                _log("默认主题生成失败，改用 vendor python-pptx：{}".format(exc2))
                slides = _make_pptx_simple(outline, out_path)
                warning += "（已用 python-pptx 兜底）"
    else:
        try:
            slides = _make_pptx_with_tools(outline, out_path)
        except Exception as exc:
            _log("tools/make_pptx.py 生成失败，改用 vendor python-pptx：{}".format(exc))
            slides = _make_pptx_simple(outline, out_path)
            warning = "make_pptx 不可用，已用 python-pptx 深色简洁版兜底"
    if not out_path.is_file() or out_path.stat().st_size <= 0:
        raise AssistantError("PPT 文件生成失败", 500)
    return {
        "ok": True,
        "file": out_path.name,
        "path": str(out_path.resolve()),
        "rel_path": "outbox/ppt/{}".format(out_path.name),
        "slides": int(slides),
        "theme": theme,
        "source": source,
        "template": used_template,
        "warning": warning,
        "outline": outline,
        "size": out_path.stat().st_size,
    }


def ppt_chat_reply(doc, requirement: str = "") -> dict:
    try:
        result = generate_ppt(doc, requirement)
    except AssistantError as exc:
        return {"kind": "ppt", "ok": False,
                "reply": "PPT 生成失败：{}".format(exc)}
    lines = []
    if result.get("template"):
        lines.append("已模仿上传模板的母版/版式生成 PPT：共 {} 页，主题沿用上传模板。".format(
            result["slides"]))
    else:
        lines.append("已根据《{}》生成 PPT：共 {} 页，主题 {}。".format(
            str(doc.get("name") or "文档"), result["slides"], result["theme"]))
    if result.get("warning"):
        lines.append(result["warning"])
    lines.append("【PPT已生成】{}".format(result["path"]))
    return {"kind": "ppt", "ok": True, "reply": "\n".join(lines),
            "file": result["path"], "slides": result["slides"]}


# ---------------------------------------------------------------------------
# 图片
# ---------------------------------------------------------------------------

def _image_api_config() -> dict:
    prefs = _load_prefs()
    image = prefs.get("image") or {}
    api = image.get("online_api") or {}
    return {
        "enabled": bool(api.get("enabled")),
        "base_url": str(api.get("base_url") or "").strip().rstrip("/"),
        "api_key": str(api.get("api_key") or "").strip(),
        "model": str(api.get("model") or "").strip(),
    }


def _ratio(ratio: str) -> str:
    value = str(ratio or "").strip().lower().replace(" ", "")
    if value in IMAGE_RATIOS:
        return value
    aliases = {"正方形": "1:1", "方图": "1:1", "横图": "16:9", "横版": "16:9",
               "竖图": "9:16", "竖版": "9:16"}
    return aliases.get(value, "1:1")


def _save_image(data: bytes, prompt: str, ext: str) -> Path:
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    base = _safe_filename(prompt, "图", limit=30)
    path = IMAGE_DIR / "{}-{}.{}".format(base, _stamp(), ext)
    counter = 2
    while path.exists() and counter < 100:
        path = IMAGE_DIR / "{}-{}-{}.{}".format(base, _stamp(), counter, ext)
        counter += 1
    path.write_bytes(data)
    return path


def _detect_image_ext(data: bytes) -> str:
    if data.startswith(b"\x89PNG"):
        return "png"
    if data.startswith(b"\xff\xd8"):
        return "jpg"
    if data.startswith(b"GIF8"):
        return "gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp"
    return "png"


def _download(url: str, timeout=60) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "VV-Agent/3.4"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = response.read(20 * 1024 * 1024 + 1)
    if len(data) > 20 * 1024 * 1024:
        raise AssistantError("图片超过 20MB 限制", 502)
    return data


def _generate_image_online(prompt: str, ratio: str) -> dict:
    cfg = _image_api_config()
    if not (cfg["base_url"] and cfg["api_key"] and cfg["model"]):
        raise AssistantError("未配置在线生图 API", 503)
    size = OPENAI_IMAGE_SIZES.get(ratio, "1024x1024")
    payload = {"model": cfg["model"], "prompt": prompt, "n": 1,
               "size": size, "response_format": "b64_json"}
    request = urllib.request.Request(
        _cloud_url(cfg["base_url"], "/images/generations"),
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + cfg["api_key"],
                 "User-Agent": "VV-Agent/3.4 assistant"},
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            raw = response.read(32 * 1024 * 1024)
        obj = json.loads(raw.decode("utf-8", "replace"))
    except Exception as exc:
        raise AssistantError("在线生图失败：{}".format(exc), 502)
    items = obj.get("data") or []
    if not items:
        raise AssistantError("在线生图没有返回图片：{}".format(str(obj)[:300]), 502)
    first = items[0] or {}
    if first.get("b64_json"):
        try:
            data = base64.b64decode(first["b64_json"])
        except Exception as exc:
            raise AssistantError("在线生图 base64 解码失败：{}".format(exc), 502)
    elif first.get("url"):
        try:
            data = _download(str(first["url"]))
        except Exception as exc:
            raise AssistantError("下载在线图片失败：{}".format(exc), 502)
    else:
        raise AssistantError("在线生图响应缺少 b64_json/url", 502)
    if not data:
        raise AssistantError("在线生图返回空图片", 502)
    ext = _detect_image_ext(data)
    path = _save_image(data, prompt, ext)
    return {"ok": True, "file": path.name, "path": str(path.resolve()),
            "rel_path": "outbox/image/{}".format(path.name),
            "source": "online", "note": "在线 AI 生图（{}）".format(cfg["model"]),
            "size": len(data)}


def _generate_image_free(prompt: str, ratio: str) -> dict:
    if not _network_enabled():
        raise AssistantError(
            "未配置在线生图 API，且联网未开启；请在「偏好」配置图片 API，或开启联网使用免费图源", 503)
    width, height = IMAGE_RATIOS.get(ratio, (900, 900))
    url = "https://cataas.com/cat?width={}&height={}".format(width, height)
    try:
        data = _download(url, timeout=60)
    except Exception as exc:
        raise AssistantError("免费图源获取失败：{}".format(exc), 502)
    if not data:
        raise AssistantError("免费图源返回空图片", 502)
    ext = _detect_image_ext(data)
    path = _save_image(data, prompt, ext)
    return {"ok": True, "file": path.name, "path": str(path.resolve()),
            "rel_path": "outbox/image/{}".format(path.name),
            "source": "free",
            "note": "免费图源获取（cataas.com），不是 AI 生成",
            "size": len(data)}


def generate_image(prompt: str, ratio: str = "1:1") -> dict:
    _ensure_init()
    text = str(prompt or "").strip()
    if not text:
        raise AssistantError("图片描述不能为空", 400)
    text = text[:500]
    ratio = _ratio(ratio)
    cfg = _image_api_config()
    if cfg["base_url"] and cfg["api_key"] and cfg["model"]:
        return _generate_image_online(text, ratio)
    if _network_enabled():
        return _generate_image_free(text, ratio)
    raise AssistantError(
        "图片生成不可用：未配置在线生图 API，且联网未开启。请到「偏好」配置图片 API，或开启联网使用免费图源。",
        503)


def image_chat_reply(message: str, prompt: str = "", ratio: str = "1:1") -> dict:
    try:
        result = generate_image(prompt or message, ratio)
    except AssistantError as exc:
        return {"kind": "image", "ok": False,
                "reply": "图片生成失败：{}".format(exc)}
    if result.get("source") == "free":
        lines = ["已获取一张图片（{}）。".format(result.get("note")),
                 "【图片已生成】{}".format(result["path"])]
    else:
        lines = ["图片已生成（{}）。".format(result.get("note")),
                 "【图片已生成】{}".format(result["path"])]
    return {"kind": "image", "ok": True, "reply": "\n".join(lines),
            "file": result["path"], "source": result.get("source", "")}


def _extract_image_prompt(message: str) -> str:
    text = re.sub(r"[，。！？!?,.；;：:\n]+", " ", message or "").strip()
    text = re.sub(r"^(帮我|帮忙|请|给我|来|画|绘制|生成|做|弄|搞|出)+", " ", text).strip()
    text = re.sub(r"^(一张|一幅|一个|只|个)+", " ", text).strip()
    text = re.sub(r"\s+", " ", text).strip()
    return text[:200] or str(message or "").strip()[:200]


def _detect_ratio(message: str) -> str:
    match = re.search(r"(\d{1,2})\s*[:：]\s*(\d{1,2})", message or "")
    if match:
        ratio = "{}:{}".format(match.group(1), match.group(2))
        return ratio if ratio in IMAGE_RATIOS else "1:1"
    if "竖" in (message or ""):
        return "9:16"
    if "横" in (message or ""):
        return "16:9"
    return "1:1"


# ---------------------------------------------------------------------------
# 文件夹整理（对接 app/organizer.py，两段式：先规划、确认后只移动不删除）
# ---------------------------------------------------------------------------

def _import_organizer():
    try:
        import organizer  # type: ignore
        return organizer
    except Exception:
        pass
    path = Path(__file__).resolve().parent / "organizer.py"
    if not path.is_file():
        raise AssistantError("文件夹整理模块缺失（app/organizer.py）", 500)
    spec = importlib.util.spec_from_file_location("vv_organizer", str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def _known_dir(kind: str):
    home = Path.home()
    one = os.environ.get("OneDrive") or ""
    one_path = Path(one) if one else None
    mapping = {
        "desktop": [home / "Desktop", home / "桌面", (one_path / "Desktop") if one_path else None],
        "downloads": [home / "Downloads", home / "下载", (one_path / "Downloads") if one_path else None],
        "documents": [home / "Documents", home / "文档", (one_path / "Documents") if one_path else None],
    }
    for candidate in mapping.get(kind, []):
        if candidate is None:
            continue
        try:
            if candidate.is_dir():
                return candidate
        except OSError:
            continue
    return None


def _resolve_organize_path(message: str):
    text = str(message or "")
    match = _WIN_PATH_RE.search(text)
    if match:
        return match.group(1).strip().strip('"').rstrip(".")
    if "桌面" in text:
        return str(_known_dir("desktop") or "")
    if "下载" in text:
        return str(_known_dir("downloads") or "")
    if "文档" in text:
        return str(_known_dir("documents") or "")
    return ""


def _organize_summary(plan: dict) -> str:
    lines = ["整理计划（只读扫描，未移动任何文件）：",
             "- 目录：{}".format(plan.get("path", "")),
             "- 文件总数：{} 个，共 {:.1f} MB".format(
                 plan.get("total_files", 0), float(plan.get("total_size", 0)) / 1024 / 1024)]
    groups = plan.get("groups") or []
    if groups:
        parts = []
        for group in groups[:8]:
            ext = group.get("ext") or "无扩展名"
            parts.append("{}×{}".format(ext, group.get("count", 0)))
        lines.append("- 按类型：" + "、".join(parts))
    if plan.get("large"):
        lines.append("- 大文件：{} 个（>100MB）".format(len(plan["large"])))
    if plan.get("old"):
        lines.append("- 旧文件：{} 个（>180 天）".format(len(plan["old"])))
    if plan.get("duplicates"):
        lines.append("- 重名/疑似重复：{} 组".format(len(plan["duplicates"])))
    moves = plan.get("suggested_moves") or []
    lines.append("- 建议移动：{} 个文件（移动到「整理_<类别>/」子文件夹，只移动不删除）".format(
        len(moves)))
    for item in moves[:5]:
        try:
            name = Path(str(item.get("file"))).name
            target = Path(str(item.get("to"))).parent.name
            lines.append("  · {} → {}/".format(name, target))
        except Exception:
            continue
    if len(moves) > 5:
        lines.append("  · …还有 {} 个".format(len(moves) - 5))
    lines.append("回复『确认整理』执行；回复其它内容则放弃本次整理。")
    return "\n".join(lines)


def organize_reply(message: str, session: str = "") -> dict:
    """聊天里的整理意图：规划 → 等待『确认整理』→ 执行。返回 {} 表示不匹配。"""
    text = str(message or "").strip()
    key = str(session or "").strip()
    if not text:
        return {}
    if "确认整理" in text:
        with _LOCK:
            pending = _PENDING_PLANS.pop(key, None) if key else None
        if not pending:
            return {"kind": "organize", "ok": False,
                    "reply": "当前没有待确认的整理任务，请先告诉我要整理哪个文件夹。"}
        try:
            organizer = _import_organizer()
            result = organizer.apply_plan(pending["path"], pending["plan"])
        except Exception as exc:
            return {"kind": "organize", "ok": False,
                    "reply": "整理执行失败：{}".format(exc)}
        lines = ["整理完成：移动 {} 个文件，跳过 {} 个。".format(
            result.get("moved", 0), result.get("skipped", 0))]
        if result.get("manifest"):
            lines.append("manifest：{}".format(result["manifest"]))
        if result.get("errors"):
            lines.append("有 {} 个文件未能移动，详见 manifest。".format(len(result["errors"])))
        return {"kind": "organize", "ok": True, "reply": "\n".join(lines),
                "moved": result.get("moved", 0), "manifest": result.get("manifest", "")}
    if not ORGANIZE_RE.search(text):
        with _LOCK:
            _PENDING_PLANS.pop(key, None) if key else None
        return {}
    folder = _resolve_organize_path(text)
    if not folder:
        return {"kind": "organize", "ok": False,
                "reply": "请告诉我要整理的文件夹路径（例如 D:\\下载），或直接说 桌面/下载/文档。"}
    try:
        organizer = _import_organizer()
        plan = organizer.plan_folder(folder)
    except Exception as exc:
        return {"kind": "organize", "ok": False,
                "reply": "整理计划生成失败：{}".format(exc)}
    if not plan.get("total_files"):
        return {"kind": "organize", "ok": True,
                "reply": "目录 {} 里没有可整理的文件（只扫描一层）。".format(plan.get("path", folder))}
    with _LOCK:
        if key:
            _PENDING_PLANS[key] = {"path": plan.get("path") or folder, "plan": plan,
                                   "ts": time.time()}
    return {"kind": "organize", "ok": True, "reply": _organize_summary(plan),
            "plan": plan}


# ---------------------------------------------------------------------------
# 聊天动作入口（供 server.api_chat 调用）
# ---------------------------------------------------------------------------

def chat_action(message: str, doc=None, session: str = "", requirement: str = "") -> dict:
    text = str(message or "").strip()
    if not text:
        return {}
    organize = organize_reply(text, session)
    if organize:
        return organize
    if IMAGE_RE.search(text):
        prompt = _extract_image_prompt(text)
        return image_chat_reply(text, prompt, _detect_ratio(text))
    if PPT_RE.search(text):
        if not isinstance(doc, dict) or not str(doc.get("text") or "").strip():
            return {"kind": "ppt", "ok": False,
                    "reply": "当前会话还没有可用文档。请先上传 PDF/Word/文本/PPT 模板，"
                             "再对我说「把这份文献做成 PPT」。"}
        return ppt_chat_reply(doc, requirement or text)
    return {}
