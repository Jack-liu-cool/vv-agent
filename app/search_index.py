#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""VV-Agent · 本机文件快速索引（纯标准库 SQLite）

职责：
  - 在后台线程里遍历 preferences.json 的 agent.search_roots，把文件元数据写进
    memory/file-index.db（表 files(path,name,dir,ext,size,mtime)）
  - 增量更新：只改变化的行、删除已不存在的行；不阻塞 API
  - 提供毫秒级 search(query, limit, ext) 与 status()

对外接口（供 app/agent.py 调用）：
    init(base)      # 绑定包根、建库建表（主线程调用一次）
    start()         # 启动后台索引线程（非阻塞）
    stop()          # 停止后台线程
    scan_once()     # 同步扫一轮（自测/手动刷新用，返回 status）
    search(query, limit=20, ext=None) -> [{"path","name","dir","size","mtime"}]
    status()        # {"indexed_files","indexing","searches","roots","last_scan","error","db"}

安全：
  - 只读取文件元数据，不读文件内容；不跟随符号链接/目录联接（防环）
  - 跳过 exclude_dirs 与无权限目录；单个根目录出错不影响其它根
  - 数据库只写在包内 memory/，随整包搬运
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

BASE = None                 # Path：VV-Agent 包根
DB_PATH = None              # Path：memory/file-index.db
MEM_DIR = None              # Path：memory/

DEFAULT_AGENT = {
    "search_roots": ["Desktop", "Documents", "Downloads", "D:\\", "E:\\"],
    "exclude_dirs": [
        ".git", "node_modules", "__pycache__", ".venv", "AppData",
        "$Recycle.Bin", "Windows", "Program Files", "Program Files (x86)",
        "ProgramData", "System Volume Information", ".svn", ".hg",
    ],
    "max_files": 300000,
    "index_interval_seconds": 300,
}

# Desktop / Documents / Downloads 别名 → 常见中英文目录名
ALIASES = {
    "desktop": ("Desktop", "桌面"),
    "documents": ("Documents", "文档"),
    "downloads": ("Downloads", "下载"),
}

_lock = threading.RLock()
_scan_lock = threading.Lock()
_stop = threading.Event()
_thread = None
_indexing = False
_searches = 0
_last_scan = ""
_last_error = ""
_roots_cache = []
_roots_cache_ts = 0.0


# ---------------------------------------------------------------------------
# 基础
# ---------------------------------------------------------------------------

def init(base):
    """绑定包根并建库建表（重复调用安全）。"""
    global BASE, DB_PATH, MEM_DIR
    resolved = Path(base).resolve()
    BASE = resolved
    MEM_DIR = BASE / "memory"
    DB_PATH = MEM_DIR / "file-index.db"
    MEM_DIR.mkdir(parents=True, exist_ok=True)
    _ensure_schema()
    _roots(force=True)
    return True


def _deep_merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _default_prefs() -> dict:
    return {"agent": json.loads(json.dumps(DEFAULT_AGENT))}


def _prefs() -> dict:
    data = {}
    try:
        path = (BASE / "preferences.json") if BASE else None
        if path and path.exists():
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
    except Exception:
        data = {}
    return _deep_merge(_default_prefs(), data)


def _connect(timeout=10.0, busy_ms=5000):
    conn = sqlite3.connect(str(DB_PATH), timeout=timeout)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout={}".format(int(busy_ms)))
    except Exception:
        pass
    return conn


def _ensure_schema():
    if not DB_PATH:
        return
    conn = _connect()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS files(
                path  TEXT PRIMARY KEY,
                name  TEXT NOT NULL,
                "dir" TEXT NOT NULL,
                ext   TEXT NOT NULL DEFAULT '',
                size  INTEGER NOT NULL DEFAULT 0,
                mtime REAL NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_files_name  ON files(name);
            CREATE INDEX IF NOT EXISTS idx_files_mtime ON files(mtime);
            CREATE INDEX IF NOT EXISTS idx_files_ext   ON files(ext);
            """
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 搜索根解析
# ---------------------------------------------------------------------------

def _onedrive_dirs():
    out = []
    for env in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        value = os.environ.get(env)
        if value:
            try:
                p = Path(value)
                if p.is_dir():
                    out.append(p)
            except OSError:
                pass
    return out


def _expand_root(item):
    """把配置项（别名 / 绝对路径 / 相对路径）解析成存在的目录 Path，失败返回 None。"""
    text = str(item or "").strip()
    if not text:
        return None
    text = os.path.expandvars(os.path.expanduser(text))
    low = text.lower()
    try:
        home = Path.home()
    except Exception:
        home = None
    candidates = []
    if low in ALIASES:
        bases = ([home] if home else []) + _onedrive_dirs()
        for base in bases:
            for name in ALIASES[low]:
                candidates.append(base / name)
    else:
        p = Path(text)
        if not p.is_absolute():
            if home is None:
                return None
            p = home / p
        candidates.append(p)
    for cand in candidates:
        try:
            resolved = cand.resolve()
            if resolved.is_dir():
                return resolved
        except OSError:
            continue
    return None


def _is_under(path: Path, root: Path) -> bool:
    try:
        path_s = os.path.normcase(str(path))
        root_s = os.path.normcase(str(root))
        return path_s == root_s or path_s.startswith(root_s.rstrip("\\/") + os.sep)
    except Exception:
        return False


def _roots(force=False):
    """当前生效的搜索根（Path 列表，去掉互相嵌套的重复项，60s 缓存）。"""
    global _roots_cache, _roots_cache_ts
    now = time.time()
    with _lock:
        if not force and _roots_cache and (now - _roots_cache_ts) < 60:
            return list(_roots_cache)
    items = _prefs().get("agent", {}).get("search_roots") or []
    found = []
    seen = set()
    for item in items:
        path = _expand_root(item)
        if path is None:
            continue
        key = os.path.normcase(str(path))
        if key in seen:
            continue
        seen.add(key)
        found.append(path)
    # 保留 preferences 里的声明顺序（Desktop/Documents/Downloads 先于 D:\、E:\），
    # 只去掉已被前面根目录包含的重复项，不按路径长度重排。
    final = []
    for path in found:
        if any(_is_under(path, kept) for kept in final):
            continue
        final.append(path)
    with _lock:
        _roots_cache = final
        _roots_cache_ts = now
    return list(final)


def roots():
    """返回当前搜索根（Path 列表）。供 agent 的 file_read 白名单复用。"""
    return _roots()


# ---------------------------------------------------------------------------
# 建索引
# ---------------------------------------------------------------------------

def _exclude_set(agent_prefs: dict) -> set:
    names = set()
    for item in agent_prefs.get("exclude_dirs") or []:
        text = str(item or "").strip().lower()
        if text:
            names.add(text)
    for item in DEFAULT_AGENT["exclude_dirs"]:
        names.add(item.lower())
    return names


def _walk(root: Path, excludes: set, budget: int):
    """按目录优先遍历，产出 (path, stat)。不跟随符号链接；跳过排除目录与无权限目录。"""
    stack = [str(root)]
    count = 0
    while stack and count < budget:
        if _stop.is_set():
            return
        current = stack.pop()
        try:
            entries = os.scandir(current)
        except OSError:
            continue
        try:
            for entry in entries:
                if count >= budget:
                    return
                try:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name.lower() in excludes:
                            continue
                        stack.append(entry.path)
                    elif entry.is_file(follow_symlinks=False):
                        try:
                            stat = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        yield entry.path, stat
                        count += 1
                except OSError:
                    continue
        finally:
            try:
                entries.close()
            except Exception:
                pass


def _sync_root(conn, root: Path, files: dict):
    """把某个根的扫描结果增量写入 DB：更新变化的、删除消失的。"""
    root_abs = os.path.abspath(str(root))
    prefix = os.path.normcase(root_abs).rstrip("\\/") + os.sep
    pattern = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    rows = conn.execute(
        "SELECT path, size, mtime FROM files WHERE path LIKE ? ESCAPE '\\'", (pattern,)
    ).fetchall()
    existing = {}
    for row in rows:
        old_path = row["path"]
        key = os.path.normcase(os.path.abspath(old_path))
        if not key.startswith(prefix):
            continue
        existing[key] = (old_path, int(row["size"] or 0), float(row["mtime"] or 0))

    updates = []
    for key, (path, size, mtime) in files.items():
        old = existing.get(key)
        if old is None or old[1] != int(size) or abs(old[2] - float(mtime)) > 0.001:
            updates.append((
                path,
                os.path.basename(path),
                os.path.dirname(path) or root_abs,
                Path(path).suffix.lower(),
                int(size),
                float(mtime),
            ))
    if updates:
        # 大批量（例如 D:\ 30 万文件）分批提交，避免单个巨大事务长时间占住写锁
        chunk = 5000
        for start in range(0, len(updates), chunk):
            conn.executemany(
                'INSERT OR REPLACE INTO files(path, name, "dir", ext, size, mtime) '
                "VALUES(?, ?, ?, ?, ?, ?)",
                updates[start:start + chunk],
            )
            conn.commit()
    deletes = [old[0] for key, old in existing.items() if key not in files]
    if deletes:
        chunk = 5000
        for start in range(0, len(deletes), chunk):
            conn.executemany("DELETE FROM files WHERE path = ?",
                             [(p,) for p in deletes[start:start + chunk]])
            conn.commit()


def scan_once():
    """同步扫描一轮（可重复调用；正在扫时直接返回当前 status）。"""
    global _indexing, _last_scan, _last_error
    if not DB_PATH:
        return status()
    if not _scan_lock.acquire(blocking=False):
        return status()
    _indexing = True
    try:
        prefs = _prefs()
        agent = prefs.get("agent", {}) or {}
        excludes = _exclude_set(agent)
        max_files = int(agent.get("max_files") or DEFAULT_AGENT["max_files"])
        roots_now = _roots(force=True)
        conn = _connect()
        total = 0
        try:
            for root in roots_now:
                if _stop.is_set():
                    break
                files = {}
                budget = max(0, max_files - total)
                for path, stat in _walk(root, excludes, budget):
                    files[os.path.normcase(os.path.abspath(path))] = (
                        path, stat.st_size, stat.st_mtime
                    )
                    total += 1
                _sync_root(conn, root, files)
                conn.commit()
        finally:
            conn.close()
        _last_scan = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        _last_error = ""
    except Exception as exc:  # 单个根/磁盘错误不影响整个索引线程
        _last_error = str(exc)
    finally:
        _indexing = False
        _scan_lock.release()
    return status()


# ---------------------------------------------------------------------------
# 查询 / 状态
# ---------------------------------------------------------------------------

def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _norm_ext(ext):
    if ext is None:
        return None
    text = str(ext).strip().lower()
    if not text:
        return None
    if not text.startswith("."):
        text = "." + text
    return text


def _fmt_mtime(value) -> str:
    try:
        return datetime.fromtimestamp(float(value)).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return ""


def _count() -> int:
    if not DB_PATH or not DB_PATH.exists():
        return 0
    try:
        conn = _connect()
        try:
            row = conn.execute("SELECT COUNT(*) FROM files").fetchone()
            return int(row[0] or 0)
        finally:
            conn.close()
    except Exception:
        return 0


def search(query, limit=20, ext=None):
    """文件名/路径 LIKE 搜索，按 mtime 倒序，返回 [{path,name,dir,size,mtime}]。"""
    global _searches
    if not DB_PATH:
        return []
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 20
    limit = max(1, min(limit, 100))
    tokens = [tok for tok in str(query or "").strip().split() if tok][:6]
    ext_norm = _norm_ext(ext)

    sql = 'SELECT path, name, "dir", size, mtime FROM files'
    where = []
    params = []
    if ext_norm:
        where.append("ext = ?")
        params.append(ext_norm)
    for token in tokens:
        pattern = "%" + _escape_like(token) + "%"
        where.append("(name LIKE ? ESCAPE '\\' OR path LIKE ? ESCAPE '\\')")
        params.extend([pattern, pattern])
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY mtime DESC LIMIT ?"
    params.append(limit)

    with _lock:
        _searches += 1
    try:
        # 短超时：索引大目录写库期间，搜索宁可快速返回空（UI 会显示"索引中"），
        # 也不要卡住界面十几秒。
        conn = _connect(timeout=0.8, busy_ms=800)
        try:
            rows = conn.execute(sql, params).fetchall()
        finally:
            conn.close()
    except Exception:
        return []
    return [
        {
            "path": row["path"],
            "name": row["name"],
            "dir": row["dir"],
            "size": int(row["size"] or 0),
            "mtime": _fmt_mtime(row["mtime"]),
        }
        for row in rows
    ]


def status() -> dict:
    return {
        "indexed_files": _count(),
        "indexing": bool(_indexing),
        "searches": int(_searches),
        "roots": [str(p) for p in _roots()],
        "last_scan": _last_scan,
        "error": _last_error,
        "db": str(DB_PATH) if DB_PATH else "",
    }


# ---------------------------------------------------------------------------
# 后台线程
# ---------------------------------------------------------------------------

def start():
    """启动后台索引线程（已有线程在跑时返回 False）。"""
    global _thread
    with _lock:
        if _thread is not None and _thread.is_alive():
            return False
        _stop.clear()
        _thread = threading.Thread(target=_worker, name="vv-file-index", daemon=True)
        _thread.start()
    return True


def _worker():
    # 启动时让模型/界面先起来，再开始扫盘
    time.sleep(1.0)
    while not _stop.is_set():
        try:
            scan_once()
        except Exception:
            pass
        try:
            interval = float(_prefs().get("agent", {}).get("index_interval_seconds") or 300)
        except (TypeError, ValueError):
            interval = 300.0
        deadline = time.time() + max(30.0, interval)
        while not _stop.is_set() and time.time() < deadline:
            _stop.wait(min(1.0, max(0.05, deadline - time.time())))


def stop():
    """停止后台线程（最多等 5 秒）。"""
    _stop.set()
    thread = _thread
    if thread is not None and thread.is_alive():
        thread.join(timeout=5)
    return True
