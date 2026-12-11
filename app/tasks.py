#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""VV-Agent v3.6 · 任务/文件夹树 + 每任务权限（backend）

数据文件：memory/tasks.json（原子写）
{
  "folders": [{id,name,parent_id,order,created}],
  "tasks": [{id,session,name,folder_id,order,permission:{mode,allowed_roots},created,updated}]
}

权限语义（与 app/server.py + app/files_api.py 配合）：
  workspace: 只允许 VV-Agent 包内 / outbox / memory / agent-workspace（默认）
  full:      在 workspace 基础上，额外允许 allowed_roots 里的路径
  cloud:     不允许任何本机文件访问（仅云端聊天）
未带 task 的旧请求由 files_api 回退全局 preferences.permissions.file_mode。
"""

from __future__ import annotations

import json
import os
import re
import secrets
import threading
from datetime import datetime
from pathlib import Path

VERSION = "1.0.0"
MODES = ("workspace", "full", "cloud")
DEFAULT_PERMISSION = {"mode": "workspace", "allowed_roots": []}

BASE = None
TASKS_PATH = None
_LOCK = threading.RLock()

_ID_RE = re.compile(r"^(task|folder)-[A-Za-z0-9\-]{4,90}$")

CLOUD_REASON = ("当前任务权限为「仅云端」（cloud），不能访问本机文件；"
                "请把任务权限切到「工作区」或「完全权限」。")
WORKSPACE_REASON = ("当前任务权限为「工作区」（workspace），只能访问 VV-Agent 包内、"
                    "outbox、memory、agent-workspace；该路径未授权。")
FULL_REASON = ("当前任务权限为「完全权限」（full），但该路径不在已授权目录内；"
               "请先在任务里授权该目录。")


class TaskError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = int(status)


# ---------------------------------------------------------------------------
# 初始化 / 存储
# ---------------------------------------------------------------------------

def configure(base):
    global BASE, TASKS_PATH
    BASE = Path(base).resolve()
    TASKS_PATH = BASE / "memory" / "tasks.json"
    try:
        TASKS_PATH.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return True


def _ensure_init():
    if BASE is None or TASKS_PATH is None:
        raise TaskError("任务模块未初始化", 500)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _new_id(prefix: str) -> str:
    return "{}-{}-{}".format(prefix, _stamp(), secrets.token_hex(3))


def _default_store() -> dict:
    return {"folders": [], "tasks": []}


def _load() -> dict:
    _ensure_init()
    if not TASKS_PATH.is_file():
        return _default_store()
    try:
        data = json.loads(TASKS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return _default_store()
    if not isinstance(data, dict):
        return _default_store()
    folders = data.get("folders")
    tasks = data.get("tasks")
    if not isinstance(folders, list):
        folders = []
    if not isinstance(tasks, list):
        tasks = []
    clean_folders = []
    for item in folders:
        if not isinstance(item, dict):
            continue
        folder_id = str(item.get("id") or "")
        if not _ID_RE.match(folder_id) or not folder_id.startswith("folder-"):
            continue
        clean_folders.append({
            "id": folder_id,
            "name": str(item.get("name") or "未命名文件夹")[:120],
            "parent_id": item.get("parent_id") or None,
            "order": _to_int(item.get("order"), len(clean_folders)),
            "created": str(item.get("created") or _now()),
        })
    folder_ids = {item["id"] for item in clean_folders}
    clean_tasks = []
    for item in tasks:
        if not isinstance(item, dict):
            continue
        task_id = str(item.get("id") or "")
        if not _ID_RE.match(task_id) or not task_id.startswith("task-"):
            continue
        folder_id = item.get("folder_id") or None
        if folder_id is not None and folder_id not in folder_ids:
            folder_id = None
        try:
            permission = _normalize_permission(item.get("permission"))
        except TaskError:
            permission = _copy(DEFAULT_PERMISSION)
        clean_tasks.append({
            "id": task_id,
            "session": str(item.get("session") or "s-{}-{}".format(task_id, _stamp())),
            "name": str(item.get("name") or "未命名任务")[:120],
            "folder_id": folder_id,
            "order": _to_int(item.get("order"), len(clean_tasks)),
            "permission": permission,
            "created": str(item.get("created") or _now()),
            "updated": str(item.get("updated") or item.get("created") or _now()),
        })
    return {"folders": clean_folders, "tasks": clean_tasks}


def _save(data: dict):
    _ensure_init()
    TASKS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = TASKS_PATH.with_name(TASKS_PATH.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, TASKS_PATH)


def _to_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _next_order(items) -> int:
    values = [_to_int(item.get("order"), 0) for item in items if isinstance(item, dict)]
    return (max(values) + 1) if values else 0


def _copy(value):
    return json.loads(json.dumps(value, ensure_ascii=False))


# ---------------------------------------------------------------------------
# 权限 / 路径
# ---------------------------------------------------------------------------

def _alias_path(raw) -> str:
    text = str(raw or "").strip().strip('"').strip("'")
    if not text:
        return ""
    key = text.replace("\\", "/").strip("/").lower()
    home = Path.home()
    aliases = {
        "desktop": [home / "Desktop", home / "桌面"],
        "桌面": [home / "Desktop", home / "桌面"],
        "downloads": [home / "Downloads", home / "下载"],
        "download": [home / "Downloads", home / "下载"],
        "下载": [home / "Downloads", home / "下载"],
        "documents": [home / "Documents", home / "文档"],
        "document": [home / "Documents", home / "文档"],
        "文档": [home / "Documents", home / "文档"],
        "project": [BASE] if BASE else [],
        "项目": [BASE] if BASE else [],
    }
    for candidate in aliases.get(key, []):
        try:
            if candidate.is_dir():
                return str(candidate.resolve())
        except OSError:
            continue
    return text


def _normalize_root(raw, require_exists=False) -> str:
    _ensure_init()
    text = _alias_path(raw)
    if not text:
        raise TaskError("路径不能为空", 400)
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = BASE / path
    try:
        resolved = path.resolve()
    except OSError as exc:
        raise TaskError("路径解析失败：{}".format(exc), 400)
    if require_exists and not resolved.exists():
        raise TaskError("路径不存在：{}".format(resolved), 404)
    return str(resolved)


def _normalize_permission(raw) -> dict:
    source = raw if isinstance(raw, dict) else {}
    mode = str(source.get("mode") or "workspace").strip().lower()
    if mode not in MODES:
        raise TaskError("permission.mode 必须是 workspace / full / cloud", 400)
    roots = source.get("allowed_roots")
    if roots is None:
        roots = []
    if not isinstance(roots, list):
        raise TaskError("permission.allowed_roots 必须是数组", 400)
    normalized = []
    seen = set()
    for item in roots[:200]:
        try:
            value = _normalize_root(item, require_exists=False)
        except TaskError:
            continue
        key = os.path.normcase(value)
        if key not in seen:
            seen.add(key)
            normalized.append(value)
    return {"mode": mode, "allowed_roots": normalized}


def workspace_roots() -> list:
    _ensure_init()
    roots = [BASE, BASE / "outbox", BASE / "memory", BASE / "agent-workspace"]
    result = []
    seen = set()
    for path in roots:
        value = str(path.resolve())
        key = os.path.normcase(value)
        if key not in seen:
            seen.add(key)
            result.append(value)
    return result


def _is_within(path: str, root: str) -> bool:
    try:
        child = os.path.normcase(os.path.normpath(str(path)))
        parent = os.path.normcase(os.path.normpath(str(root)))
    except Exception:
        return False
    if child == parent:
        return True
    return child.startswith(parent.rstrip("\\/") + os.sep)


def check_path(task, path) -> tuple:
    """返回 (allowed, reason)；task 可为 dict 或 id。"""
    _ensure_init()
    if isinstance(task, str):
        task = get_task(task)
    if not isinstance(task, dict):
        return False, "任务不存在"
    permission = task.get("permission") or DEFAULT_PERMISSION
    mode = str(permission.get("mode") or "workspace")
    if mode == "cloud":
        return False, CLOUD_REASON
    try:
        resolved = _normalize_root(path, require_exists=False)
    except TaskError as exc:
        return False, str(exc)
    # 完全权限 = 整台电脑可读写，不再要求"授权目录"（用户明确要求）
    if mode == "full":
        return True, ""
    allowed_roots = workspace_roots()
    for root in allowed_roots:
        if _is_within(resolved, root):
            return True, ""
    if mode == "workspace":
        return False, WORKSPACE_REASON
    return False, FULL_REASON


def check_write(task, path) -> tuple:
    return check_path(task, path)


# ---------------------------------------------------------------------------
# 查询
# ---------------------------------------------------------------------------

def get_tree() -> dict:
    with _LOCK:
        data = _load()
    folders = sorted(data["folders"], key=lambda item: (_to_int(item.get("order")), item.get("created", "")))
    tasks = sorted(data["tasks"], key=lambda item: (_to_int(item.get("order")), item.get("created", "")))
    return {"folders": _copy(folders), "tasks": _copy(tasks)}


def get_folder(folder_id):
    key = str(folder_id or "").strip()
    if not key:
        return None
    with _LOCK:
        data = _load()
    for item in data["folders"]:
        if item["id"] == key:
            return _copy(item)
    return None


def get_task(task_id):
    key = str(task_id or "").strip()
    if not key:
        return None
    with _LOCK:
        data = _load()
    for item in data["tasks"]:
        if item["id"] == key:
            return _copy(item)
    return None


def find_by_session(session):
    key = str(session or "").strip()
    if not key:
        return None
    with _LOCK:
        data = _load()
    for item in data["tasks"]:
        if item.get("session") == key:
            return _copy(item)
    return None


def summary() -> dict:
    with _LOCK:
        data = _load()
    modes = {"workspace": 0, "full": 0, "cloud": 0}
    for task in data["tasks"]:
        mode = str((task.get("permission") or {}).get("mode") or "workspace")
        if mode in modes:
            modes[mode] += 1
    return {"folders": len(data["folders"]), "tasks": len(data["tasks"]), "modes": modes}


# ---------------------------------------------------------------------------
# 文件夹
# ---------------------------------------------------------------------------

def _validate_parent(data, parent_id, self_id=None):
    if not parent_id:
        return None
    parent_id = str(parent_id)
    folders = {item["id"]: item for item in data["folders"]}
    if parent_id not in folders:
        raise TaskError("父文件夹不存在：{}".format(parent_id), 404)
    if self_id is not None:
        if parent_id == self_id:
            raise TaskError("文件夹不能作为自己的父文件夹", 400)
        cursor = parent_id
        seen = set()
        while cursor and cursor not in seen:
            seen.add(cursor)
            if cursor == self_id:
                raise TaskError("不能把文件夹移动到自己的子文件夹下", 400)
            cursor = folders.get(cursor, {}).get("parent_id")
    return parent_id


def create_folder(name, parent_id=None) -> dict:
    title = str(name or "").strip()[:120]
    if not title:
        raise TaskError("文件夹名称不能为空", 400)
    with _LOCK:
        data = _load()
        parent = _validate_parent(data, parent_id)
        folder = {"id": _new_id("folder"), "name": title, "parent_id": parent,
                  "order": _next_order(data["folders"]), "created": _now()}
        data["folders"].append(folder)
        _save(data)
    return _copy(folder)


def update_folder(folder_id, patch: dict) -> dict:
    key = str(folder_id or "").strip()
    patch = patch if isinstance(patch, dict) else {}
    with _LOCK:
        data = _load()
        folder = next((item for item in data["folders"] if item["id"] == key), None)
        if folder is None:
            raise TaskError("文件夹不存在：{}".format(key), 404)
        if "name" in patch:
            name = str(patch.get("name") or "").strip()[:120]
            if not name:
                raise TaskError("文件夹名称不能为空", 400)
            folder["name"] = name
        if "parent_id" in patch:
            folder["parent_id"] = _validate_parent(data, patch.get("parent_id"), self_id=key)
        if "order" in patch:
            folder["order"] = _to_int(patch.get("order"), folder.get("order", 0))
        _save(data)
    return _copy(folder)


def delete_folder(folder_id) -> dict:
    key = str(folder_id or "").strip()
    with _LOCK:
        data = _load()
        folder = next((item for item in data["folders"] if item["id"] == key), None)
        if folder is None:
            raise TaskError("文件夹不存在：{}".format(key), 404)
        child_folders = [item for item in data["folders"] if item.get("parent_id") == key]
        child_tasks = [item for item in data["tasks"] if item.get("folder_id") == key]
        if child_folders or child_tasks:
            raise TaskError(
                "文件夹「{}」里还有 {} 个子文件夹、{} 个任务，请先移走或删除后再删文件夹".format(
                    folder.get("name"), len(child_folders), len(child_tasks)), 400)
        data["folders"] = [item for item in data["folders"] if item["id"] != key]
        _save(data)
    return {"id": key, "deleted": True}


# ---------------------------------------------------------------------------
# 任务
# ---------------------------------------------------------------------------

def create_task(name=None, folder_id=None, permission=None) -> dict:
    title = str(name or "").strip()[:120] or "新任务"
    with _LOCK:
        data = _load()
        folder = None
        if folder_id:
            folder = _validate_parent(data, folder_id)
        perm = _normalize_permission(permission or DEFAULT_PERMISSION)
        task_id = _new_id("task")
        stamp = _stamp()
        task = {
            "id": task_id,
            "session": "s-{}-{}".format(task_id, stamp),
            "name": title,
            "folder_id": folder,
            "order": _next_order(data["tasks"]),
            "permission": perm,
            "created": _now(),
            "updated": _now(),
        }
        data["tasks"].append(task)
        _save(data)
    return _copy(task)


def update_task(task_id, patch: dict) -> dict:
    key = str(task_id or "").strip()
    patch = patch if isinstance(patch, dict) else {}
    with _LOCK:
        data = _load()
        task = next((item for item in data["tasks"] if item["id"] == key), None)
        if task is None:
            raise TaskError("任务不存在：{}".format(key), 404)
        if "name" in patch:
            name = str(patch.get("name") or "").strip()[:120]
            if not name:
                raise TaskError("任务名称不能为空", 400)
            task["name"] = name
        if "folder_id" in patch:
            folder_id = patch.get("folder_id")
            task["folder_id"] = _validate_parent(data, folder_id) if folder_id else None
        if "permission" in patch:
            raw = patch.get("permission")
            if not isinstance(raw, dict):
                raise TaskError("permission 必须是对象", 400)
            current = task.get("permission") or _copy(DEFAULT_PERMISSION)
            merged = {"mode": current.get("mode", "workspace"),
                      "allowed_roots": list(current.get("allowed_roots") or [])}
            if "mode" in raw:
                merged["mode"] = raw.get("mode")
            if "allowed_roots" in raw:
                merged["allowed_roots"] = raw.get("allowed_roots")
            task["permission"] = _normalize_permission(merged)
        if "order" in patch:
            task["order"] = _to_int(patch.get("order"), task.get("order", 0))
        task["updated"] = _now()
        _save(data)
    return _copy(task)


def delete_task(task_id) -> dict:
    key = str(task_id or "").strip()
    with _LOCK:
        data = _load()
        task = next((item for item in data["tasks"] if item["id"] == key), None)
        if task is None:
            raise TaskError("任务不存在：{}".format(key), 404)
        data["tasks"] = [item for item in data["tasks"] if item["id"] != key]
        _save(data)
    return {"id": key, "deleted": True, "session": task.get("session", "")}


def grant_path(task_id, path) -> dict:
    key = str(task_id or "").strip()
    with _LOCK:
        data = _load()
        task = next((item for item in data["tasks"] if item["id"] == key), None)
        if task is None:
            raise TaskError("任务不存在：{}".format(key), 404)
        permission = task.get("permission") or _copy(DEFAULT_PERMISSION)
        if permission.get("mode") != "full":
            raise TaskError("只有「完全权限」的任务才能授权目录；请先把任务权限切到 full", 400)
        value = _normalize_root(path, require_exists=True)
        roots = list(permission.get("allowed_roots") or [])
        keys = {os.path.normcase(item) for item in roots}
        if os.path.normcase(value) not in keys:
            roots.append(value)
        permission["allowed_roots"] = roots
        task["permission"] = permission
        task["updated"] = _now()
        _save(data)
    return _copy(task)


def set_permission(task_id, mode, allowed_roots=None) -> dict:
    key = str(task_id or "").strip()
    with _LOCK:
        data = _load()
        task = next((item for item in data["tasks"] if item["id"] == key), None)
        if task is None:
            raise TaskError("任务不存在：{}".format(key), 404)
        current = task.get("permission") or _copy(DEFAULT_PERMISSION)
        permission = {"mode": str(mode or current.get("mode") or "workspace"),
                      "allowed_roots": list(current.get("allowed_roots") or [])}
        if allowed_roots is not None:
            permission["allowed_roots"] = allowed_roots
        task["permission"] = _normalize_permission(permission)
        task["updated"] = _now()
        _save(data)
    return _copy(task)
