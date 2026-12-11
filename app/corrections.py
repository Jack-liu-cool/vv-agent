#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""VV-Agent v3.6.3 · 纠错记忆（memory/corrections.jsonl）

- 检测「不对/错了/搞错了/不是这个/你理解错/我说的是/应该是/重新看/没看懂」等纠错；
- 原子追加，最多保留最近 200 条；
- 给 system prompt 注入最近 8 条（"主人此前纠正过你，请遵守"）。
"""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime
from pathlib import Path

BASE = None
PATH = None
_LOCK = threading.RLock()

CORRECTION_RE = re.compile(
    r"(不对|错了|搞错了|不是这个|你理解错|我说的是|应该是|重新看|没看懂|看错了|弄错了)"
)
_QUESTION_PREFIX_RE = re.compile(r"^(为什么|怎么|为啥|是否|是不是|能不能|可不可以)")


def configure(base):
    global BASE, PATH
    BASE = Path(base).resolve()
    PATH = BASE / "memory" / "corrections.jsonl"
    try:
        PATH.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return True


def _ensure():
    if PATH is None:
        raise RuntimeError("纠错模块未初始化")


def is_correction(message) -> bool:
    text = str(message or "").strip()
    if not text:
        return False
    # 普通提问（「为什么不对？」「对不对？」）不算纠错
    if text.endswith(("?", "？")):
        if _QUESTION_PREFIX_RE.search(text) and not re.search(
                r"(我说的是|搞错|错了|不是这个|你理解错|重新看)", text):
            return False
        if "对不对" in text and not re.search(r"(我说的是|搞错|错了|不是这个)", text):
            return False
    if "对不对" in text and not re.search(r"(我说的是|搞错|错了|不是这个|重新看)", text):
        return False
    return bool(CORRECTION_RE.search(text))


def _read_all() -> list:
    _ensure()
    if not PATH.is_file():
        return []
    rows = []
    try:
        for line in PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except Exception:
                continue
            if isinstance(item, dict):
                rows.append(item)
    except Exception:
        return []
    return rows


def _write_all(rows: list):
    _ensure()
    tmp = PATH.with_name(PATH.name + ".tmp")
    tmp.write_text("\n".join(json.dumps(item, ensure_ascii=False) for item in rows) + "\n",
                   encoding="utf-8")
    os.replace(tmp, PATH)


def append(session, text) -> dict:
    _ensure()
    value = str(text or "").strip()[:2000]
    if not value:
        return {}
    record = {"ts": datetime.now().astimezone().isoformat(timespec="seconds"),
              "session": str(session or ""), "text": value}
    with _LOCK:
        try:
            PATH.parent.mkdir(parents=True, exist_ok=True)
            with open(PATH, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            rows = _read_all()
            if len(rows) > 200:
                _write_all(rows[-200:])
        except Exception:
            pass
    return record


def recent(limit=8) -> list:
    try:
        rows = _read_all()
    except Exception:
        return []
    try:
        limit = max(1, min(int(limit), 200))
    except (TypeError, ValueError):
        limit = 8
    return rows[-limit:]


def context_block(limit=8) -> str:
    rows = recent(limit)
    if not rows:
        return ""
    lines = ["主人此前纠正过你，请遵守以下纠正（不要重复犯错）："]
    for item in rows:
        text = str(item.get("text") or "").strip()
        if text:
            lines.append("- " + text[:300])
    return "\n".join(lines)
