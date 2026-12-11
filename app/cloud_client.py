# -*- coding: utf-8 -*-
"""云端模型代理（从 server.py 拆出，v3.6.8 / P1 第一步）。

- 只负责：读取云端配置、DPAPI secrets、OpenAI 兼容 SSE 流式转发。
- 不 import server，避免循环依赖；由 server.configure_cloud() 注入 CONFIG/prefs 读取器。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

import secure_secrets

CONFIG = {}
PREFS_LOADER = None
SECRETS_PATH = None


def configure(config, prefs_loader, secrets_path):
    global CONFIG, PREFS_LOADER, SECRETS_PATH
    CONFIG = config if isinstance(config, dict) else {}
    PREFS_LOADER = prefs_loader
    SECRETS_PATH = secrets_path


def _prefs() -> dict:
    if PREFS_LOADER is None:
        return {}
    try:
        data = PREFS_LOADER()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def read_cloud_key() -> str:
    key = ""
    try:
        if SECRETS_PATH is not None:
            data = secure_secrets.load(SECRETS_PATH)
            if isinstance(data, dict):
                key = str(data.get("cloud_api_key") or data.get("api_key") or "")
    except Exception:
        key = ""
    if not key:
        try:
            key = (_prefs().get("llm", {}).get("cloud", {}) or {}).get("api_key") or ""
        except Exception:
            key = ""
    return str(key).strip()


def load_cloud_config() -> dict:
    """读取云端配置；key 从 DPAPI secrets 读，永不回显。"""
    prefs = _prefs()
    llm = prefs.get("llm") or {}
    provider = str(llm.get("provider") or "local").strip().lower()
    if provider not in ("local", "cloud", "net"):
        provider = "local"
    cloud = llm.get("cloud") or {}
    base_url = str(cloud.get("base_url") or "").strip().rstrip("/")
    model = str(cloud.get("model") or "").strip()
    key = read_cloud_key()
    valid_url = False
    if base_url:
        try:
            parsed = urllib.parse.urlsplit(base_url)
            valid_url = parsed.scheme.lower() in ("http", "https") and bool(parsed.hostname)
        except Exception:
            valid_url = False
    cloud_ready = bool(key and base_url and model and valid_url)
    return {
        "provider": provider,
        "base_url": base_url,
        "model": model,
        "api_key": key,
        "cloud_ready": cloud_ready,
        "configured": cloud_ready,
    }


def cloud_configured() -> bool:
    return bool(load_cloud_config().get("cloud_ready"))


def selected_provider() -> str:
    return str(load_cloud_config().get("provider") or "local")


def brain_provider() -> str:
    return selected_provider()


def _cloud_chat_url(base_url: str) -> str:
    url = str(base_url or "").strip().rstrip("/")
    if url.endswith("/v1"):
        return url + "/chat/completions"
    if url.endswith("/chat/completions"):
        return url
    return url + "/v1/chat/completions"


def stream_cloud_chat(messages):
    """调用 OpenAI 兼容 /v1/chat/completions，逐段 yield 文本增量。"""
    conf = load_cloud_config()
    if not conf.get("cloud_ready", conf.get("configured")):
        raise RuntimeError("云端模型未配置完整（base_url/api_key/model）")
    payload = {
        "model": conf["model"],
        "messages": messages,
        "stream": True,
        "temperature": float(CONFIG.get("temperature", 0.75)),
        "top_p": float(CONFIG.get("top_p", 0.9)),
        "max_tokens": int(CONFIG.get("max_tokens", 512)),
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        _cloud_chat_url(conf["base_url"]),
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "Authorization": "Bearer " + conf["api_key"],
            "User-Agent": "VV-Agent/3.6 (cloud-brain)",
        },
    )
    try:
        response = urllib.request.urlopen(request, timeout=180)
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read(2000).decode("utf-8", "replace").strip()
        except Exception:
            pass
        raise RuntimeError("云端返回 HTTP {}：{}".format(
            getattr(e, "code", "?"), detail[:300] or "（无详情）"))
    except Exception as e:
        raise RuntimeError("无法连接云端模型：{}".format(e))
    try:
        content_type = (response.headers.get("Content-Type") or "").lower()
        if "application/json" in content_type:
            raw = response.read()
            try:
                obj = json.loads(raw.decode("utf-8", "replace"))
            except Exception:
                raise RuntimeError("云端返回了非 JSON 内容")
            choices = obj.get("choices") or []
            if choices:
                text = (choices[0].get("message") or {}).get("content") or ""
                if text:
                    yield text
            return
        for raw_line in response:
            line = raw_line.decode("utf-8", "replace").strip()
            if not line or line.startswith(":"):
                continue
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data:
                continue
            if data == "[DONE]":
                return
            try:
                obj = json.loads(data)
            except Exception:
                continue
            if isinstance(obj, dict) and obj.get("error"):
                message = obj.get("error")
                if isinstance(message, dict):
                    message = message.get("message") or json.dumps(message, ensure_ascii=False)
                raise RuntimeError("云端返回错误：{}".format(str(message)[:300]))
            choices = obj.get("choices") or []
            if not choices:
                continue
            delta = (choices[0].get("delta") or {}).get("content")
            if isinstance(delta, list):
                parts = []
                for part in delta:
                    if isinstance(part, dict):
                        parts.append(str(part.get("text") or ""))
                    else:
                        parts.append(str(part))
                delta = "".join(parts)
            if delta:
                yield delta
    finally:
        try:
            response.close()
        except Exception:
            pass
