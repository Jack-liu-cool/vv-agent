#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""VV-Agent v3.3 · 自主进化引擎（只用标准库）

流程（后台线程，同一时间只允许 1 个任务）：
  1. 云端大脑（DeepSeek / OpenAI 兼容）根据需求规划要读的文件（≤6 个）
  2. 发送所选文件内容（每文件 ≤60k、总 ≤150k 字符），让模型输出严格 JSON ops：
     {"files":[{"path","ops":[{"op":"replace","old","new"} | {"op":"create","content"} |
                              {"op":"append","content"}]}],"changelog","rationale"}
  3. 校验：路径白名单/黑名单、新内容禁词、replace old 唯一、≤8 文件、≤400KB
  4. 在 evolution/sandbox/ 复制 app/、tools/、config.json、preferences.json，
     runtime/models 用 junction 链接（不复制 secrets），应用 ops
  5. 自测：py_compile 改动的 .py、node --check 改动的 .js、
     启动 sandbox server（VV_NATIVE=1，120s 内就绪）验证 /api/status 200、
     无 token 403、GET / 200 含 VV-Agent；失败不碰 live
  6. 通过后备份 live 文件到 evolution/backups/<job_id>/（manifest+sha256），
     覆盖应用，写 docs/EVOLUTION-LOG.md 与 memory/evolution.jsonl

对外接口（供 app/server.py 调用）：
    configure(base, api_token="") / start_job(requirement) / status() / history(limit=20)
    rollback(backup_id) / cancel() / restart() / summary() / settings()

安全：secrets.json 不进入 prompt、不打印 key；sandbox 不含 secrets；ops 禁词过滤。
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import secrets
import secure_secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

VERSION = "1.0.0"

DEFAULT_EVOLUTION = {
    "enabled": True,
    "auto_apply": True,
    "auto_restart": False,
    "max_files": 8,
    "max_total_chars": 150000,
}

MAX_FILE_CONTEXT = 60000          # 每个文件发给模型的字符上限
MAX_OPS_BYTES = 400 * 1024        # 单次变更总字节上限
MAX_REQUIREMENT = 4000
SANDBOX_TIMEOUT = 120             # 沙箱服务启动超时（秒）
CLOUD_TIMEOUT = 240

ALLOWED_EXACT = {
    "app/server.py", "app/plus.py", "app/agent.py", "app/search_index.py",
    "app/persona.md", "app/doc_extract.py", "README.md",
}
ALLOWED_PREFIXES = ("app/ui/", "tools/", "docs/")
BANNED_PREFIXES = (
    "runtime/", "models/", "memory/", "outbox/", "app/vendor/",
    "app/evolve.py", "app/__pycache__/", ".git/",
)
BANNED_EXACT = {
    "secrets.json", "preferences.json", "config.json",
    "start.bat", "start-browser.bat", "启动 vv-agent.bat", "stop.bat",
}
BANNED_CONTENT = ("secrets.json", "cloud_api_key", "api_key", "webbrowser", "os.system")
# v3.6.7 安全加固：自我进化禁止改动鉴权 / 路径校验 / 密钥 / 进化安全检查代码
PROTECTED_CHANGE_PATTERNS = (
    ("鉴权/令牌", re.compile(r"X-VV-Token|API_TOKEN|token_urlsafe|Authorization", re.I)),
    ("路径校验", re.compile(r"def check_path|def check_write|allowed_roots|grant_path|_gate_file_task|_task_for_files", re.I)),
    ("密钥/隐私", re.compile(r"secrets\.json|cloud_api_key|SECRETS_PATH", re.I)),
    ("进化安全", re.compile(r"BANNED_CONTENT|BANNED_EXACT|_path_allowed|_check_new_content", re.I)),
)
_ALLOWED_EXACT_LOW = {item.lower() for item in ALLOWED_EXACT}

BASE = None
EVOLUTION_DIR = None
SANDBOX_DIR = None
BACKUP_DIR = None
AUDIT_PATH = None          # memory/evolution.jsonl
DOC_LOG_PATH = None        # docs/EVOLUTION-LOG.md
SECRETS_PATH = None
API_TOKEN = ""

_LOCK = threading.RLock()
_JOB = None
_JOB_THREAD = None
_CANCEL = threading.Event()
_SANDBOX_PROC = None

try:
    import plus  # type: ignore
except Exception:  # pragma: no cover
    plus = None


class EvolveError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = int(status)


# ---------------------------------------------------------------------------
# 基础
# ---------------------------------------------------------------------------

def configure(base, api_token=""):
    global BASE, EVOLUTION_DIR, SANDBOX_DIR, BACKUP_DIR, AUDIT_PATH, DOC_LOG_PATH
    global SECRETS_PATH, API_TOKEN
    resolved = Path(base).resolve()
    BASE = resolved
    EVOLUTION_DIR = resolved / "evolution"
    SANDBOX_DIR = EVOLUTION_DIR / "sandbox"
    BACKUP_DIR = EVOLUTION_DIR / "backups"
    AUDIT_PATH = resolved / "memory" / "evolution.jsonl"
    DOC_LOG_PATH = resolved / "docs" / "EVOLUTION-LOG.md"
    SECRETS_PATH = resolved / "secrets.json"
    API_TOKEN = str(api_token or "")
    return True


def _ensure_configured():
    if BASE is None:
        raise EvolveError("进化引擎未初始化", 500)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _new_job_id() -> str:
    return "ev-{}-{}".format(datetime.now().strftime("%Y%m%d-%H%M%S"),
                             secrets.token_hex(3))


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


def _settings() -> dict:
    data = dict(DEFAULT_EVOLUTION)
    try:
        section = _load_prefs().get("evolution") or {}
        if isinstance(section, dict):
            data.update({k: v for k, v in section.items() if v is not None})
    except Exception:
        pass
    return data


def _deep_merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _append_jsonl(path: Path, obj: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        with open(path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(obj, ensure_ascii=False) + "\n")


def _tail_jsonl(path: Path, limit=20):
    if not path or not path.exists():
        return []
    records = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if isinstance(obj, dict):
                    records.append(obj)
    except Exception:
        return []
    return list(reversed(records[-limit:]))


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_atomic(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".evolve-tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# 路径 / ops 校验（可单测）
# ---------------------------------------------------------------------------

def _norm_rel(path) -> str:
    text = str(path or "").strip().replace("\\", "/")
    if not text:
        raise EvolveError("文件路径不能为空")
    if text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise EvolveError("不允许绝对路径：{}".format(text))
    parts = text.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise EvolveError("路径不合法（包含 .. / 空段）：{}".format(text))
    if any(ch in text for ch in ("\x00", "\n", "\r")):
        raise EvolveError("路径包含非法字符")
    return text


def _path_allowed(rel: str) -> bool:
    low = rel.lower()
    if low in BANNED_EXACT:
        return False
    if re.match(r"^start.*\.bat$", low):
        return False
    for prefix in BANNED_PREFIXES:
        if low.startswith(prefix):
            return False
    if low in _ALLOWED_EXACT_LOW:
        return True
    for prefix in ALLOWED_PREFIXES:
        if low.startswith(prefix) and not low.endswith("/"):
            return True
    return False


def _check_path(rel: str) -> str:
    normalized = _norm_rel(rel)
    if not _path_allowed(normalized):
        raise EvolveError("不允许修改的文件（路径黑名单）：{}".format(normalized))
    return normalized


def _check_new_content(text: str, rel: str):
    low = text.lower()
    for word in BANNED_CONTENT:
        if word.lower() in low:
            raise EvolveError("修改后的 {} 含有禁止内容：{}".format(rel, word))
    for label, pattern in PROTECTED_CHANGE_PATTERNS:
        if pattern.search(text):
            raise EvolveError("修改后的 {} 触碰到受保护代码（{}），已拒绝自动应用".format(rel, label))
    if len(text.encode("utf-8")) > MAX_OPS_BYTES:
        raise EvolveError("单个文件修改后超过 400KB：{}".format(rel))


def _coerce_text(value):
    """把模型常见的非字符串写法（数组/对象/None）尽量转成字符串，提高 ops 通过率。"""
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            else:
                parts.append(json.dumps(item, ensure_ascii=False))
        return "\n".join(parts)
    if isinstance(value, dict):
        for key in ("content", "text", "code", "value", "lines"):
            if isinstance(value.get(key), str):
                return value[key]
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def validate_ops(payload, base=None) -> dict:
    """校验模型 ops，返回 {files:[{path,ops,original,new_text}],changelog,rationale}。"""
    base = Path(base or BASE)
    if not isinstance(payload, dict):
        raise EvolveError("模型输出不是 JSON 对象", 502)
    files = payload.get("files")
    if not isinstance(files, list) or not files:
        raise EvolveError("模型没有给出 files/ops", 502)
    settings = _settings()
    max_files = int(settings.get("max_files") or DEFAULT_EVOLUTION["max_files"])
    if len(files) > max_files:
        raise EvolveError("一次最多修改 {} 个文件，模型给了 {} 个".format(
            max_files, len(files)), 502)
    seen = set()
    normalized_files = []
    total_bytes = 0
    for entry in files:
        if not isinstance(entry, dict):
            raise EvolveError("files 项格式错误", 502)
        rel = _check_path(entry.get("path"))
        if rel in seen:
            raise EvolveError("重复的文件路径：{}".format(rel))
        seen.add(rel)
        ops = entry.get("ops")
        if isinstance(ops, str):
            ops = [{"op": "append", "content": ops}]
        elif isinstance(ops, dict):
            ops = [ops]
        if not isinstance(ops, list) or not ops:
            raise EvolveError("文件 {} 没有 ops".format(rel))
        target = base / rel
        existed = target.is_file()
        try:
            original = target.read_text(encoding="utf-8") if existed else None
        except Exception as exc:
            raise EvolveError("读取 {} 失败：{}".format(rel, exc))
        text = original or ""
        for op in ops:
            if isinstance(op, str):
                op = {"op": "append", "content": op}
            if not isinstance(op, dict):
                raise EvolveError("{} 的 op 格式错误".format(rel))
            kind = str(op.get("op") or "").strip().lower()
            if kind in ("append", "add", "insert"):
                kind = "append"
            elif kind in ("create", "new", "new_file"):
                kind = "create"
            elif kind in ("replace", "update", "edit", "patch"):
                kind = "replace"
            if kind == "replace":
                old = _coerce_text(op.get("old"))
                new = _coerce_text(op.get("new"))
                if not old:
                    raise EvolveError("{} 的 replace.old 必须是非空字符串".format(rel))
                count = text.count(old)
                if count != 1:
                    raise EvolveError("{} 的 replace.old 必须恰好出现 1 次（实际 {} 次）".format(
                        rel, count))
                _check_new_content(new, rel)
                text = text.replace(old, new, 1)
            elif kind == "create":
                content = _coerce_text(op.get("content") if "content" in op
                                       else op.get("code") or op.get("text"))
                if not content.strip():
                    raise EvolveError("{} 的 create.content 必须是非空字符串".format(rel))
                if existed:
                    raise EvolveError("create 目标已存在：{}".format(rel))
                _check_new_content(content, rel)
                text = content
                existed = True
            elif kind == "append":
                content = _coerce_text(op.get("content") if "content" in op
                                       else op.get("code") or op.get("text"))
                if not content.strip():
                    raise EvolveError("{} 的 append.content 必须是非空字符串".format(rel))
                if not isinstance(original, str):
                    raise EvolveError("append 目标不存在：{}".format(rel))
                _check_new_content(content, rel)
                text = text + content
            else:
                raise EvolveError("{} 里出现不支持的 op：{}".format(rel, kind))
        if len(text.encode("utf-8")) > MAX_OPS_BYTES:
            raise EvolveError("单个文件修改后超过 400KB：{}".format(rel))
        total_bytes += len(text.encode("utf-8"))
        normalized_files.append({
            "path": rel,
            "ops": ops,
            "original": original,
            "new_text": text,
        })
    if total_bytes > MAX_OPS_BYTES:
        raise EvolveError("本次修改总大小超过 400KB（{} 字节）".format(total_bytes), 502)
    return {
        "files": normalized_files,
        "changelog": str(payload.get("changelog") or "").strip()[:3000],
        "rationale": str(payload.get("rationale") or "").strip()[:3000],
        "total_bytes": total_bytes,
    }


def apply_validated(base, validated) -> list:
    """把校验后的修改写进 base 目录（sandbox 或 live），返回改动路径列表。"""
    base = Path(base or BASE)
    changed = []
    for item in validated.get("files") or []:
        rel = _check_path(item["path"])
        target = base / rel
        _write_atomic(target, item["new_text"].encode("utf-8"))
        if rel not in changed:
            changed.append(rel)
    return changed


# ---------------------------------------------------------------------------
# 云端规划 / 生成
# ---------------------------------------------------------------------------

def _cloud_config():
    llm = _load_prefs().get("llm") or {}
    provider = str(llm.get("provider") or "local").strip().lower()
    cloud = llm.get("cloud") or {}
    base_url = str(cloud.get("base_url") or "").strip().rstrip("/")
    model = str(cloud.get("model") or "").strip()
    key = ""
    try:
        if SECRETS_PATH and SECRETS_PATH.exists():
            data = secure_secrets.load(SECRETS_PATH)
            if isinstance(data, dict):
                key = str(data.get("cloud_api_key") or data.get("api_key") or "")
    except Exception:
        key = ""
    if not key:
        key = str(cloud.get("api_key") or "")
    if provider != "cloud" or not key or not base_url or not model:
        raise EvolveError("云端大脑未配置（需要 preferences.llm.provider=cloud + secrets.json key）", 503)
    return {"base_url": base_url, "model": model, "api_key": key.strip()}


def _cloud_url(base_url: str) -> str:
    url = base_url.rstrip("/")
    if url.endswith("/v1"):
        return url + "/chat/completions"
    if url.endswith("/chat/completions"):
        return url
    return url + "/v1/chat/completions"


def _cloud_chat(messages, temperature=0.1, max_tokens=8000, timeout=CLOUD_TIMEOUT) -> str:
    conf = _cloud_config()
    payload = {
        "model": conf["model"],
        "messages": messages,
        "temperature": float(temperature),
        "max_tokens": int(max_tokens),
        "stream": False,
    }
    request = urllib.request.Request(
        _cloud_url(conf["base_url"]),
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + conf["api_key"],
            "User-Agent": "VV-Agent/3.3 evolve",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(16 * 1024 * 1024)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read(2000).decode("utf-8", "replace").strip()
        except Exception:
            pass
        raise EvolveError("云端模型调用失败：HTTP {} {}".format(
            getattr(exc, "code", "?"), detail[:200]), 502)
    except Exception as exc:
        raise EvolveError("云端模型调用失败：{}".format(exc), 502)
    try:
        obj = json.loads(raw.decode("utf-8", "replace"))
        choices = obj.get("choices") or []
        text = (choices[0].get("message") or {}).get("content") or ""
    except Exception as exc:
        raise EvolveError("云端模型返回无法解析：{}".format(exc), 502)
    if not text.strip():
        raise EvolveError("云端模型返回为空", 502)
    return text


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


def _allowed_files() -> list:
    """列出可修改文件（相对路径，posix），用于让模型选文件。"""
    _ensure_configured()
    found = []
    for rel in sorted(ALLOWED_EXACT):
        path = BASE / rel
        if path.is_file():
            found.append(rel)
    for prefix in ALLOWED_PREFIXES:
        directory = BASE / prefix
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*")):
            if not path.is_file():
                continue
            try:
                rel = path.relative_to(BASE).as_posix()
            except ValueError:
                continue
            if _path_allowed(rel):
                found.append(rel)
    seen = set()
    result = []
    for rel in found:
        if rel not in seen:
            seen.add(rel)
            result.append(rel)
    return result


def _fallback_plan(requirement: str) -> list:
    text = requirement.lower()
    picks = []
    if any(word in text for word in ("界面", "按钮", "样式", "ui", "前端", "页面")):
        picks.extend(["app/ui/app.js", "app/ui/index.html", "app/ui/style.css"])
    if any(word in text for word in ("ppt", "演示", "工作台", "文档", "视频")):
        picks.extend(["app/plus.py", "app/ui/app.js"])
    if any(word in text for word in ("pdf", "ocr", "docx", "论文")):
        picks.insert(0, "app/doc_extract.py")
    picks.insert(0, "app/server.py")
    if "persona" in text or "人格" in text:
        picks.insert(0, "app/persona.md")
    available = set(_allowed_files())
    result = []
    for rel in picks:
        if rel in available and rel not in result:
            result.append(rel)
    return result[:6]


def _plan_files(requirement: str) -> list:
    files = _allowed_files()
    lines = ["可用文件（相对路径 / 字节数）："]
    for rel in files[:250]:
        try:
            size = (BASE / rel).stat().st_size
        except OSError:
            size = 0
        lines.append("- {} ({})".format(rel, size))
    prompt = (
        "你是 VV-Agent 的自主进化规划器。用户需求：\n{}\n\n{}\n\n"
        "请选择最多 6 个需要阅读的文件（选与需求直接相关、且很可能需要修改的文件）。"
        "只输出严格 JSON：{{\"files\":[\"app/server.py\", ...]}}，不要输出其它内容。"
    ).format(requirement, "\n".join(lines))
    try:
        text = _cloud_chat([
            {"role": "system", "content": "你只输出严格 JSON，不输出 Markdown 围栏或解释。"},
            {"role": "user", "content": prompt},
        ], temperature=0.1, max_tokens=1000, timeout=120)
        obj = _extract_json(text) or {}
        raw = obj.get("files") if isinstance(obj, dict) else None
        picks = []
        if isinstance(raw, list):
            for item in raw[:6]:
                try:
                    rel = _check_path(item)
                except EvolveError:
                    continue
                if rel in files and rel not in picks:
                    picks.append(rel)
        if picks:
            return picks
    except EvolveError:
        raise
    except Exception:
        pass
    fallback = _fallback_plan(requirement)
    if not fallback:
        raise EvolveError("没有可修改的文件（白名单为空）", 500)
    return fallback


def _segments_for_file(text: str, requirement: str = "", budget=MAX_FILE_CONTEXT) -> str:
    if len(text) <= budget:
        return text
    ranges = []

    def add(start, end):
        start = max(0, start)
        end = min(len(text), end)
        if end > start:
            ranges.append((start, end))

    add(0, 6000)
    keywords = ["def do_GET", "def do_POST", "def api_status", "def api_chat",
                "def api_", "def main", "class Handler", "def load_cloud_config",
                "def build_system_prompt", "def get_free_port"]
    # 前端类需求：把上传/文档/事件绑定等关键片段也带进上下文，避免模型只能看到文件开头
    keywords += ["onFilePicked", "openFilePicker", "dom.fileInput", "btnAttach",
                 "function apiFetch", "function jsonPost", "function toast",
                 "docChip", "addEventListener", "function showDoc", "evolveDrawer"]
    for keyword in keywords:
        pos = text.find(keyword)
        if pos >= 0:
            add(pos - 1500, pos + 5000)
    ranges.sort()
    merged = []
    for start, end in ranges:
        if merged and start <= merged[-1][1] + 200:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    pieces = []
    total = 0
    for start, end in merged:
        piece = text[start:end]
        header = "\n...（前文省略）...\n" if start > 0 else ""
        footer = "\n...（后文省略）...\n" if end < len(text) else ""
        chunk = header + piece + footer
        if total + len(chunk) > budget:
            chunk = chunk[:max(0, budget - total)]
        pieces.append(chunk)
        total += len(chunk)
        if total >= budget:
            break
    return "".join(pieces)


def _context_bundle(picks: list) -> str:
    settings = _settings()
    total_limit = int(settings.get("max_total_chars") or DEFAULT_EVOLUTION["max_total_chars"])
    pieces = []
    total = 0
    for rel in picks:
        path = BASE / rel
        try:
            text = path.read_text(encoding="utf-8")
        except Exception as exc:
            raise EvolveError("读取 {} 失败：{}".format(rel, exc))
        piece = _segments_for_file(text)
        block = "\n===== {} =====\n{}\n===== end {} =====\n".format(rel, piece, rel)
        if total + len(block) > total_limit:
            remaining = max(0, total_limit - total)
            block = block[:remaining]
        if block:
            pieces.append(block)
            total += len(block)
        if total >= total_limit:
            break
    return "".join(pieces)


def _generate_ops(requirement: str, picks: list):
    settings = _settings()
    context = _context_bundle(picks)
    prompt = (
        "你是 VV-Agent 的自主进化代码修改器，要直接修改它自己的代码。\n"
        "用户需求：\n{}\n\n"
        "请阅读下面文件内容（长文件是节选，片段间有「省略」标记；replace.old 必须从给出的原文中逐字复制）。\n\n"
        "{}\n\n"
        "只输出严格 JSON，不要输出 Markdown 围栏或解释：\n"
        "{{\"files\":[{{\"path\":\"app/server.py\",\"ops\":[{{\"op\":\"replace\",\"old\":\"唯一原文\","
        "\"new\":\"替换后内容\"}}]}}],\"changelog\":\"一句话说明\",\"rationale\":\"为什么这么改\"}}\n"
        "三种 op 的格式必须严格遵守：\n"
        "- {{\"op\":\"replace\",\"old\":\"从文件中逐字复制的唯一原文\",\"new\":\"替换后的字符串\"}}\n"
        "- {{\"op\":\"create\",\"content\":\"新文件的完整内容字符串\"}}\n"
        "- {{\"op\":\"append\",\"content\":\"要追加的完整代码字符串\"}}\n"
        "重要：content / old / new 都必须是**字符串**；不能是数组、对象、代码块列表或多个字符串的列表。\n"
        "如果要增加前端交互（拖拽、按钮、快捷键等），优先只 append 一个独立的 IIFE 到 app/ui/app.js 末尾：\n"
        "通过 document.getElementById / querySelector 获取现有元素，不要改动文件其他部分；\n"
        "需要复用现有逻辑时，直接触发已有 DOM 元素的事件（例如设置 input 的 files 后 dispatchEvent(new Event('change'))）。\n"
        "规则：\n"
        "1. op 只能是 replace / create / append；replace.old 必须在目标文件中恰好出现 1 次。\n"
        "2. 一次最多 8 个文件，总修改内容 ≤400KB；新内容禁止出现 secrets.json / cloud_api_key / api_key / webbrowser / os.system。\n"
        "3. 允许修改：app/server.py、app/plus.py、app/agent.py、app/search_index.py、app/doc_extract.py、"
        "app/persona.md、app/ui/*、tools/*、docs/*、README.md。禁止改 runtime/、models/、memory/、outbox/、"
        "app/vendor/、app/evolve.py、secrets.json、preferences.json、config.json、start*.bat。\n"
        "4. 保持现有行为不变，只实现需求；Python 代码必须能被 py_compile 通过。\n"
        "5. 如新增 HTTP 接口，必须同时在 server.py 的 Handler.do_GET / do_POST 路由里注册。"
    ).format(requirement, context)
    system_msg = "你只输出严格 JSON；不要泄露任何密钥；不要修改禁止文件。"
    last_err = ""
    for attempt in range(2):
        user_prompt = prompt
        if attempt:
            user_prompt = (
                prompt
                + "\n\n【重要修正】你上一次输出没有通过校验：{}\n"
                  "请重新输出修正后的严格 JSON。特别注意：append/content 必须是字符串（用 \\n 转义换行），"
                  "不能是数组或对象；replace.old 必须与文件原文逐字一致且只出现一次。".format(last_err)
            )
        text = _cloud_chat([
            {"role": "system", "content": system_msg},
            {"role": "user", "content": user_prompt},
        ], temperature=0.1, max_tokens=8000, timeout=CLOUD_TIMEOUT)
        obj = _extract_json(text)
        if obj is None:
            obj = _extract_json("{" + text + "}") if "{" not in text else None
        if obj is None:
            last_err = "云端没有返回可解析的 ops JSON"
            continue
        try:
            validated = validate_ops(obj, BASE)
        except EvolveError as exc:
            last_err = str(exc)
            continue
        validated["provider"] = "cloud"
        validated["model"] = _cloud_config().get("model", "")
        return validated
    raise EvolveError("云端生成的修改未通过校验：{}".format(last_err), 502)


# ---------------------------------------------------------------------------
# 沙箱
# ---------------------------------------------------------------------------

def _is_junction(path: Path) -> bool:
    if not path.exists():
        return False
    try:
        return os.path.isdir(path) and os.path.islink(path)
    except OSError:
        return False


def _remove_junction(path: Path):
    if not path.exists():
        return
    try:
        if os.path.isdir(path) and os.path.islink(path):
            os.rmdir(path)
            return
    except OSError:
        pass
    try:
        subprocess.run(["cmd", "/c", "rmdir", str(path)], capture_output=True, timeout=30)
    except Exception:
        pass


def _clear_sandbox():
    if not SANDBOX_DIR or not SANDBOX_DIR.exists():
        return
    for name in ("runtime", "models"):
        path = SANDBOX_DIR / name
        if not path.exists():
            continue
        _remove_junction(path)
        if path.exists():
            raise EvolveError("无法安全移除沙箱 junction：{}（已中止，避免误删 live 目录）".format(
                name), 500)
    shutil.rmtree(str(SANDBOX_DIR), ignore_errors=True)


def _make_junction(link: Path, target: Path):
    if not target.exists():
        raise EvolveError("沙箱联接目标不存在：{}".format(target), 500)
    link.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["cmd", "/c", "rmdir", str(link)], capture_output=True, timeout=30)
    proc = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                          capture_output=True, timeout=60)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or b"").decode("utf-8", "replace").strip()
        raise EvolveError("创建沙箱 junction 失败：{} {}".format(link.name, detail[:200]), 500)


def _copy_tree(src: Path, dst: Path, ignore=None):
    if not src.exists():
        return
    shutil.copytree(str(src), str(dst), ignore=ignore,
                    ignore_dangling_symlinks=True)


def _build_sandbox(progress):
    _ensure_configured()
    progress("prepare", "running", "清理旧沙箱")
    _clear_sandbox()
    SANDBOX_DIR.mkdir(parents=True, exist_ok=True)
    (SANDBOX_DIR / "logs").mkdir(parents=True, exist_ok=True)
    (SANDBOX_DIR / "runtime-data").mkdir(parents=True, exist_ok=True)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
    progress("prepare", "running", "复制 app/ 与 tools/")
    _copy_tree(BASE / "app", SANDBOX_DIR / "app", ignore=ignore)
    _copy_tree(BASE / "tools", SANDBOX_DIR / "tools", ignore=ignore)
    for name in ("config.json", "preferences.json"):
        src = BASE / name
        if src.is_file():
            shutil.copy2(str(src), str(SANDBOX_DIR / name))
    progress("prepare", "running", "创建 runtime/models junction")
    _make_junction(SANDBOX_DIR / "runtime", BASE / "runtime")
    _make_junction(SANDBOX_DIR / "models", BASE / "models")
    return SANDBOX_DIR


def _py_compile(paths):
    python = sys.executable
    errors = []
    for rel in paths:
        if not rel.endswith(".py"):
            continue
        target = SANDBOX_DIR / rel
        proc = subprocess.run([python, "-m", "py_compile", str(target)],
                              capture_output=True, timeout=120)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or b"").decode("utf-8", "replace")
            errors.append("py_compile {} 失败：\n{}".format(rel, detail[-1500:]))
    if errors:
        raise EvolveError("\n".join(errors), 502)


def _node_check(paths):
    node = BASE / "runtime" / "node" / "node.exe"
    if not node.is_file():
        node = shutil.which("node") or ""
    js = [rel for rel in paths if rel.endswith(".js")]
    if not js:
        return
    if not node:
        raise EvolveError("runtime/node/node.exe 不存在，无法检查 JS", 500)
    for rel in js:
        proc = subprocess.run([str(node), "--check", str(SANDBOX_DIR / rel)],
                              capture_output=True, timeout=60)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or b"").decode("utf-8", "replace")
            raise EvolveError("node --check {} 失败：{}".format(rel, detail[-1000:]), 502)


def _sandbox_env(sandbox: Path):
    env = os.environ.copy()
    env["VV_NATIVE"] = "1"
    env["VV_RUNTIME_DIR"] = str(sandbox / "runtime-data")
    env["VV_LOG_DIR"] = str(sandbox / "logs")
    env["VV_LLAMA_DIR"] = str(sandbox / "runtime" / "llama")
    return env


def _http_json(host_port, path, token="", timeout=20):
    host, port = host_port
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    headers = {}
    if token:
        headers["X-VV-Token"] = token
    conn.request("GET", path, headers=headers)
    resp = conn.getresponse()
    body = resp.read()
    status = resp.status
    conn.close()
    data = {}
    try:
        data = json.loads(body.decode("utf-8", "replace")) if body else {}
    except Exception:
        data = {"_raw": body[:300].decode("utf-8", "replace")}
    return status, data, body


def _kill_sandbox(proc):
    if proc is None:
        return
    pid = proc.pid
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                       capture_output=True, timeout=30)
    except Exception:
        pass
    deadline = time.time() + 12
    while time.time() < deadline:
        if proc.poll() is not None:
            return
        time.sleep(0.3)
    # taskkill 失败时兜底：直接 TerminateProcess 整个进程
    try:
        proc.kill()
    except Exception:
        pass
    try:
        proc.wait(timeout=5)
        return
    except Exception:
        pass
    try:
        os.kill(pid, 9)
    except Exception:
        pass
    try:
        proc.wait(timeout=5)
    except Exception:
        pass


def _run_sandbox(progress, changed_paths):
    global _SANDBOX_PROC
    _ensure_configured()
    progress("sandbox", "running", "py_compile / node --check")
    _py_compile(changed_paths)
    _node_check(changed_paths)
    python = sys.executable
    server_py = SANDBOX_DIR / "app" / "server.py"
    log_path = SANDBOX_DIR / "logs" / "sandbox-server.log"
    progress("sandbox", "running", "启动 sandbox server（VV_NATIVE=1）")
    _SANDBOX_PROC = subprocess.Popen(
        [python, str(server_py)],
        cwd=str(SANDBOX_DIR),
        env=_sandbox_env(SANDBOX_DIR),
        stdout=open(str(log_path), "ab"),
        stderr=subprocess.STDOUT,
        creationflags=0x08000000 if os.name == "nt" else 0,
    )
    sandbox = SANDBOX_DIR
    runtime_dir = sandbox / "runtime-data"
    url_file = runtime_dir / "url.txt"
    token_file = runtime_dir / "token.txt"
    deadline = time.time() + SANDBOX_TIMEOUT
    url = ""
    token = ""
    try:
        while time.time() < deadline:
            if _CANCEL.is_set():
                raise EvolveError("任务已取消", 499)
            if _SANDBOX_PROC.poll() is not None:
                tail = ""
                try:
                    tail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
                except Exception:
                    pass
                raise EvolveError("sandbox server 启动失败（退出码 {}）\n{}".format(
                    _SANDBOX_PROC.returncode, tail), 500)
            if url_file.is_file() and token_file.is_file():
                try:
                    url = url_file.read_text(encoding="utf-8").strip()
                    token = token_file.read_text(encoding="utf-8").strip()
                except Exception:
                    url = ""
                if url and token:
                    break
            time.sleep(0.5)
        if not url or not token:
            raise EvolveError("sandbox server 在 {} 秒内未就绪".format(SANDBOX_TIMEOUT), 500)
        parsed = urllib.parse.urlsplit(url)
        host_port = (parsed.hostname or "127.0.0.1", parsed.port or 80)
        progress("sandbox", "running", "验证 /api/status 200 / 无 token 403 / GET / 200")
        status, data, _ = _http_json(host_port, "/api/status", token=token)
        if status != 200:
            raise EvolveError("sandbox /api/status 返回 {}".format(status), 502)
        status_no_token, _, _ = _http_json(host_port, "/api/status", token="")
        if status_no_token != 403:
            raise EvolveError("sandbox 无 token 访问未返回 403（实际 {}）".format(
                status_no_token), 502)
        status_root, _, body = _http_json(host_port, "/", token="")
        if status_root != 200 or b"VV-Agent" not in body:
            raise EvolveError("sandbox GET / 校验失败（status={}）".format(status_root), 502)
        return {"url": url, "checks": ["/api/status=200", "no-token=403", "GET /=200"]}
    finally:
        _kill_sandbox(_SANDBOX_PROC)
        _SANDBOX_PROC = None


# ---------------------------------------------------------------------------
# 备份 / 应用 / 回滚
# ---------------------------------------------------------------------------

def _backup_live(job_id: str, validated) -> Path:
    _ensure_configured()
    backup = BACKUP_DIR / job_id
    if backup.exists():
        shutil.rmtree(str(backup), ignore_errors=True)
    backup.mkdir(parents=True, exist_ok=True)
    manifest = {"job_id": job_id, "ts": _now_iso(), "files": []}
    for item in validated.get("files") or []:
        rel = _check_path(item["path"])
        live = BASE / rel
        record = {"path": rel, "existed": live.is_file()}
        if live.is_file():
            data = live.read_bytes()
            record["sha256"] = _sha256_bytes(data)
            dest = backup / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        manifest["files"].append(record)
    (backup / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return backup


def _apply_live(job_id: str, validated) -> list:
    _ensure_configured()
    backup = BACKUP_DIR / job_id
    changed = []
    try:
        for item in validated.get("files") or []:
            rel = _check_path(item["path"])
            live = BASE / rel
            original = item.get("original")
            if original is None:
                if live.exists():
                    raise EvolveError("apply 前 live 文件已存在（create 冲突）：{}".format(rel), 409)
            else:
                try:
                    current = live.read_text(encoding="utf-8")
                except Exception as exc:
                    raise EvolveError("读取 live {} 失败：{}".format(rel, exc), 500)
                if current != original:
                    raise EvolveError("live 文件在进化期间被修改，已放弃应用：{}".format(rel), 409)
            _write_atomic(live, item["new_text"].encode("utf-8"))
            changed.append(rel)
    except Exception:
        # 回滚本次已经写入的文件
        for rel in changed:
            backup_file = backup / rel
            live = BASE / rel
            try:
                if backup_file.is_file():
                    _write_atomic(live, backup_file.read_bytes())
                elif live.is_file():
                    live.unlink()
            except Exception:
                pass
        raise
    return changed


def _append_doc_log(entry: str):
    _ensure_configured()
    DOC_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    header = ""
    if not DOC_LOG_PATH.exists():
        header = "# VV-Agent 自主进化日志\n\n> 由 `app/evolve.py` 自动维护；每条记录对应 `evolution/backups/` 下的备份。\n\n"
    with _LOCK:
        with open(DOC_LOG_PATH, "a", encoding="utf-8", newline="\n") as handle:
            if header:
                handle.write(header)
            handle.write(entry)


def _record(status: str, job, extra=None):
    record = {
        "job_id": job["job_id"],
        "ts": _now_iso(),
        "requirement": job.get("requirement", ""),
        "status": status,
        "files": job.get("files_changed") or [],
        "changelog": job.get("changelog", ""),
        "rationale": job.get("rationale", ""),
        "provider": job.get("provider", "cloud"),
        "model": job.get("model", ""),
        "duration_ms": int((time.time() - job.get("_started", time.time())) * 1000),
        "backup_id": job.get("backup_id", ""),
    }
    if extra:
        record.update(extra)
    _append_jsonl(AUDIT_PATH, record)
    return record


def _doc_entry(job, status_text):
    files = job.get("files_changed") or []
    lines = [
        "## {} · {}".format(job["job_id"], _now_iso()),
        "",
        "- 需求：{}".format(job.get("requirement", "")),
        "- 结果：{}".format(status_text),
        "- 改动文件：{}".format("、".join(files) if files else "（无）"),
    ]
    if job.get("changelog"):
        lines.append("- 变更说明：{}".format(job["changelog"]))
    if job.get("backup_id"):
        lines.append("- 备份：`evolution/backups/{}`".format(job["backup_id"]))
    if job.get("error"):
        lines.append("- 错误：{}".format(str(job["error"])[:1000]))
    return "\n".join(lines) + "\n\n"


def rollback(backup_id: str) -> dict:
    _ensure_configured()
    key = str(backup_id or "").strip()
    if not re.match(r"^ev-[A-Za-z0-9\-]{6,80}$", key):
        raise EvolveError("backup_id 不合法", 400)
    backup = BACKUP_DIR / key
    manifest_path = backup / "manifest.json"
    if not manifest_path.is_file():
        raise EvolveError("备份不存在：{}".format(key), 404)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise EvolveError("备份清单损坏：{}".format(exc), 500)
    restored = []
    for item in manifest.get("files") or []:
        rel = _check_path(item.get("path"))
        live = BASE / rel
        backed = backup / rel
        if item.get("existed"):
            if not backed.is_file():
                raise EvolveError("备份文件缺失：{}".format(rel), 500)
            expected = item.get("sha256")
            data = backed.read_bytes()
            if expected and _sha256_bytes(data) != expected:
                raise EvolveError("备份文件校验失败（sha256 不一致）：{}".format(rel), 500)
            _write_atomic(live, data)
        else:
            if live.is_file():
                live.unlink()
        restored.append(rel)
    entry = {
        "job_id": "rollback-" + key,
        "ts": _now_iso(),
        "requirement": "回滚 {}".format(key),
        "status": "rolled_back",
        "files": restored,
        "changelog": "从备份恢复",
        "duration_ms": 0,
        "backup_id": key,
    }
    _append_jsonl(AUDIT_PATH, entry)
    _append_doc_log("## rollback · {} · {}\n\n- 回滚备份：`evolution/backups/{}`\n- 恢复文件：{}\n\n".format(
        key, _now_iso(), key, "、".join(restored) if restored else "（无）"))
    return {"ok": True, "backup_id": key, "restored": restored}


# ---------------------------------------------------------------------------
# 任务执行
# ---------------------------------------------------------------------------

STAGE_DEFS = [
    ("prepare", "准备沙箱"),
    ("plan", "云端规划文件"),
    ("generate", "生成修改 ops"),
    ("validate", "校验 ops"),
    ("sandbox", "沙箱自测"),
    ("apply", "备份并应用"),
]


def _new_stages():
    return [{"name": name, "title": title, "state": "pending", "detail": ""}
            for name, title in STAGE_DEFS]


def _stage(job, name, state=None, detail=None):
    with _LOCK:
        for stage in job.get("stages") or []:
            if stage["name"] == name:
                if state:
                    stage["state"] = state
                if detail is not None:
                    stage["detail"] = str(detail)[:2000]
                break
        if state == "running":
            job["stage"] = name


def _job_public(job=None):
    job = job or _JOB
    if not job:
        return {
            "ok": True,
            "status": "idle",
            "stage": "",
            "stages": [],
            "files_changed": [],
            "changelog": "",
            "rationale": "",
            "error": "",
            "job_id": "",
            "elapsed": 0,
            "backup_id": "",
            "settings": _settings(),
        }
    started = job.get("_started", time.time())
    ended = job.get("finished") or time.time()
    elapsed = int((ended - started) * 1000)
    settings = _settings()
    hint = ""
    if (job.get("status") == "done" and job.get("applied")
            and settings.get("auto_restart")):
        hint = "代码已更新，可调用 /api/evolve/restart 使修改生效"
    return {
        "ok": True,
        "status": job.get("status", "idle"),
        "stage": job.get("stage", ""),
        "stages": [dict(stage) for stage in job.get("stages") or []],
        "files_changed": list(job.get("files_changed") or []),
        "changelog": job.get("changelog", ""),
        "rationale": job.get("rationale", ""),
        "error": job.get("error", ""),
        "job_id": job.get("job_id", ""),
        "elapsed": elapsed,
        "backup_id": job.get("backup_id", ""),
        "applied": bool(job.get("applied")),
        "settings": settings,
        "auto_restart": bool(settings.get("auto_restart")),
        "restart_hint": hint,
    }


def status() -> dict:
    with _LOCK:
        job = _JOB
    return _job_public(job)


def summary() -> dict:
    info = status()
    return {
        "enabled": bool(_settings().get("enabled")),
        "status": info.get("status"),
        "stage": info.get("stage"),
        "job_id": info.get("job_id"),
        "elapsed": info.get("elapsed", 0),
        "files_changed": info.get("files_changed", []),
        "error": info.get("error", ""),
    }


def history(limit=20) -> dict:
    try:
        limit = max(1, min(int(limit), 100))
    except (TypeError, ValueError):
        limit = 20
    return {"ok": True, "items": _tail_jsonl(AUDIT_PATH, limit)}


def start_job(requirement: str) -> dict:
    global _JOB, _JOB_THREAD
    _ensure_configured()
    settings = _settings()
    if not settings.get("enabled", True):
        raise EvolveError("自主进化已在偏好中关闭", 403)
    text = str(requirement or "").strip()
    if not text:
        raise EvolveError("需求不能为空", 400)
    if len(text) > MAX_REQUIREMENT:
        raise EvolveError("需求太长（上限 {} 字）".format(MAX_REQUIREMENT), 400)
    with _LOCK:
        if _JOB is not None and _JOB.get("status") == "running":
            raise EvolveError("已有进化任务正在运行，请等待完成或先取消", 409)
        _CANCEL.clear()
        job = {
            "job_id": _new_job_id(),
            "requirement": text,
            "status": "running",
            "stage": "prepare",
            "stages": _new_stages(),
            "files_changed": [],
            "changelog": "",
            "rationale": "",
            "error": "",
            "backup_id": "",
            "applied": False,
            "_started": time.time(),
        }
        _JOB = job
        _JOB_THREAD = threading.Thread(target=_run_job, args=(job,), daemon=True)
        _JOB_THREAD.start()
    return {"ok": True, "job_id": job["job_id"], "status": "running"}


def _run_job(job):
    global _SANDBOX_PROC
    job_id = job["job_id"]
    try:
        settings = _settings()
        if _CANCEL.is_set():
            raise EvolveError("任务已取消", 499)
        _stage(job, "prepare", "running", "复制 app/tools 并创建 junction")
        _build_sandbox(lambda name, state, detail: _stage(job, name, state, detail))
        _stage(job, "prepare", "ok", "沙箱已准备")

        if _CANCEL.is_set():
            raise EvolveError("任务已取消", 499)
        _stage(job, "plan", "running", "请求云端选择要读的文件")
        picks = _plan_files(job["requirement"])
        job["planned_files"] = picks
        _stage(job, "plan", "ok", "读取文件：" + "、".join(picks))

        if _CANCEL.is_set():
            raise EvolveError("任务已取消", 499)
        _stage(job, "generate", "running", "云端生成修改 ops")
        validated = _generate_ops(job["requirement"], picks)
        job["changelog"] = validated.get("changelog", "")
        job["rationale"] = validated.get("rationale", "")
        job["provider"] = validated.get("provider", "cloud")
        job["model"] = validated.get("model", "")
        _stage(job, "generate", "ok", "生成 {} 个文件 / {} 字节".format(
            len(validated["files"]), validated.get("total_bytes", 0)))

        if _CANCEL.is_set():
            raise EvolveError("任务已取消", 499)
        _stage(job, "validate", "running", "校验路径白名单 / old 唯一 / 禁词 / 大小")
        _stage(job, "validate", "ok", "校验通过")

        _stage(job, "sandbox", "running", "应用 ops 到沙箱")
        changed = apply_validated(SANDBOX_DIR, validated)
        _stage(job, "sandbox", "running", "沙箱自测")
        checks = _run_sandbox(lambda name, state, detail: _stage(job, name, state, detail),
                              changed)
        job["sandbox_checks"] = checks
        _stage(job, "sandbox", "ok", "；".join(checks.get("checks", [])))

        if _CANCEL.is_set():
            raise EvolveError("任务已取消", 499)
        _stage(job, "apply", "running", "备份 live 文件")
        auto_apply = bool(settings.get("auto_apply", True))
        if auto_apply:
            backup = BACKUP_DIR / job_id
            _backup_live(job_id, validated)
            _stage(job, "apply", "running", "应用修改到 live")
            live_changed = _apply_live(job_id, validated)
            job["files_changed"] = live_changed
            job["backup_id"] = job_id
            job["applied"] = True
            job["status"] = "done"
            _stage(job, "apply", "ok", "已应用并备份：evolution/backups/{}".format(job_id))
            _record("applied", job, {"sandbox_checks": checks.get("checks", [])})
            _append_doc_log(_doc_entry(job, "已应用（自动备份 {}）".format(backup.name)))
        else:
            job["files_changed"] = changed
            job["status"] = "done"
            job["applied"] = False
            _stage(job, "apply", "ok", "auto_apply=false，修改仅保留在沙箱")
            _record("sandbox_only", job, {"auto_apply": False})
            _append_doc_log(_doc_entry(job, "沙箱测试通过（未自动应用）"))
        job["finished"] = time.time()
    except EvolveError as exc:
        with _LOCK:
            job["status"] = "cancelled" if exc.status == 499 else "failed"
            job["error"] = str(exc)
            job["finished"] = time.time()
        current = job.get("stage") or "prepare"
        _stage(job, current, "failed", str(exc)[:1000])
        if job["status"] != "cancelled":
            _record("failed", job, {"error": str(exc)[:2000]})
            _append_doc_log(_doc_entry(job, "失败（未触碰 live）"))
    except Exception as exc:  # 兜底
        with _LOCK:
            job["status"] = "failed"
            job["error"] = "内部错误：{}".format(exc)
            job["finished"] = time.time()
        _stage(job, job.get("stage") or "prepare", "failed", str(exc)[:1000])
        _record("failed", job, {"error": str(exc)[:2000]})
        _append_doc_log(_doc_entry(job, "失败（内部错误，未触碰 live）"))
    finally:
        if _SANDBOX_PROC is not None:
            _kill_sandbox(_SANDBOX_PROC)
            _SANDBOX_PROC = None


def cancel() -> dict:
    global _JOB
    _CANCEL.set()
    with _LOCK:
        job = _JOB
        if job and job.get("status") == "running":
            job["status"] = "cancelled"
            job["error"] = "任务已取消"
            job["finished"] = time.time()
    if _SANDBOX_PROC is not None:
        _kill_sandbox(_SANDBOX_PROC)
    return {"ok": True, "cancelled": True}


def restart() -> dict:
    """返回给 server.py 的提示；真正关闭由 server 路由处理（Electron 会自动拉起）。

    浏览器模式下提示用户重新打开；不在这里直接 os._exit，便于先把 HTTP 响应发出去。
    """
    _ensure_configured()
    return {
        "ok": True,
        "restarting": True,
        "message": "正在重启 VV-Agent；原生窗口会自动恢复，浏览器模式请重新打开页面",
    }
