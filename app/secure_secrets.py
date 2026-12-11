# -*- coding: utf-8 -*-
"""secrets.json 安全存储（Windows DPAPI）。

- 新写入：DPAPI 加密（绑定当前 Windows 用户），磁盘上不出现明文 Key。
- 旧文件：兼容读取明文 JSON；首次读取后自动迁移为加密格式。
- 换电脑：DPAPI 无法解密 → 返回空配置，UI 提示重新填写 API Key（这是预期安全行为）。
- 非 Windows：退回明文 JSON（并给出警告），避免破坏其他平台。
"""

from __future__ import annotations

import base64
import ctypes
import json
import os
import sys
import time
from ctypes import POINTER, Structure, byref, c_char, c_int
from pathlib import Path

SCHEME = "dpapi"
VERSION = 1

if os.name == "nt":
    class _DATA_BLOB(Structure):
        _fields_ = [("cbData", c_int), ("pbData", POINTER(c_char))]

    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32

    def _blob(data: bytes):
        buffer = ctypes.create_string_buffer(data)
        blob = _DATA_BLOB(len(data), ctypes.cast(buffer, POINTER(c_char)))
        return blob, buffer

    def _protect(data: bytes) -> bytes:
        in_blob, _in_buf = _blob(data)
        out_blob = _DATA_BLOB()
        ok = _crypt32.CryptProtectData(
            byref(in_blob), None, None, None, None, 0x1, byref(out_blob)
        )
        if not ok:
            raise OSError("DPAPI CryptProtectData failed: {}".format(ctypes.GetLastError()))
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            _kernel32.LocalFree(out_blob.pbData)

    def _unprotect(data: bytes) -> bytes:
        in_blob, _in_buf = _blob(data)
        out_blob = _DATA_BLOB()
        ok = _crypt32.CryptUnprotectData(
            byref(in_blob), None, None, None, None, 0x1, byref(out_blob)
        )
        if not ok:
            raise OSError("DPAPI CryptUnprotectData failed: {}".format(ctypes.GetLastError()))
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            _kernel32.LocalFree(out_blob.pbData)
else:  # pragma: no cover - portable target is Windows
    def _protect(data: bytes) -> bytes:
        return data

    def _unprotect(data: bytes) -> bytes:
        return data


class SecretsError(Exception):
    pass


def _read_json(path: Path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def is_encrypted(path: Path) -> bool:
    if not path.is_file():
        return False
    data = _read_json(path)
    return str(data.get("scheme") or "") == SCHEME and bool(data.get("data"))


def load(path: Path) -> dict:
    """读取 secrets 字典；加密失败/损坏时返回空 dict（不会抛给上层导致崩溃）。"""
    path = Path(path)
    if not path.is_file():
        return {}
    data = _read_json(path)
    if str(data.get("scheme") or "") == SCHEME:
        try:
            raw = base64.b64decode(str(data.get("data") or "").encode("ascii"))
            plain = _unprotect(raw)
            decoded = json.loads(plain.decode("utf-8"))
            return decoded if isinstance(decoded, dict) else {}
        except Exception:
            return {}
    return data  # 兼容旧明文


def save(path: Path, data: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data if isinstance(data, dict) else {}, ensure_ascii=False).encode("utf-8")
    if os.name == "nt":
        encrypted = _protect(payload)
        doc = {
            "scheme": SCHEME,
            "version": VERSION,
            "updated": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "data": base64.b64encode(encrypted).decode("ascii"),
        }
    else:
        doc = dict(data if isinstance(data, dict) else {})
        doc.setdefault("_warning", "non-Windows plaintext fallback")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def migrate(path: Path) -> bool:
    """旧明文 secrets.json → DPAPI 加密；返回是否发生了迁移。"""
    path = Path(path)
    if not path.is_file() or is_encrypted(path):
        return False
    data = load(path)
    if not data:
        return False
    save(path, data)
    return True
