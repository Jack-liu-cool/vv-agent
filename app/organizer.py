"""文件夹整理器（VV-Agent v3.4）

两段式设计，**只读规划、只移不删**：

    plan = plan_folder(r"D:\\下载")          # 只扫描，不动任何文件
    plan["suggested_moves"]                  # 每条 = {"file": 原路径, "to": 目标路径}
    result = apply_plan(r"D:\\下载", plan)   # 只执行「移动到 xxx/整理_<类别>/」

安全底线
- 不删除任何东西：只用 shutil.move；目标已存在时自动改名「xxx (1).ext」，绝不覆盖。
- 拒绝磁盘根目录（C:\\、D:\\ …）、VV-Agent 程序目录（runtime / models / memory / app / vendor …）、
  Windows / Program Files / ProgramData 等系统目录、用户主目录本身。
- 只移动普通文件；符号链接、目录、隐藏系统文件一律跳过。
- apply 前先把 manifest 写到 memory/organize/<时间戳>.json，执行完再补写结果，方便追溯/回滚。
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

__all__ = ["plan_folder", "apply_plan"]

BASE_DIR = Path(__file__).resolve().parent.parent  # VV-Agent 包根目录
MANIFEST_ROOT = BASE_DIR / "memory" / "organize"

ORGANIZE_PREFIX = "整理_"
LARGE_BYTES = 100 * 1024 * 1024  # 100 MB
OLD_DAYS = 180

# 受保护的目录名：无论在哪一层，都不允许直接整理这些名字的目录
PROTECTED_DIR_NAMES = {
    "runtime",
    "models",
    "memory",
    "app",
    "vendor",
    "tools",
    "train",
    "node_modules",
    ".git",
}

# 扩展名 → 整理类别
CATEGORY_BY_EXT = {
    "图片": {
        ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg", ".ico",
        ".tif", ".tiff", ".heic", ".raw", ".psd",
    },
    "视频": {".mp4", ".mov", ".avi", ".mkv", ".wmv", ".webm", ".flv", ".m4v", ".ts"},
    "音频": {".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a", ".wma", ".opus"},
    "表格": {".xls", ".xlsx", ".xlsm", ".csv", ".tsv", ".ods"},
    "演示": {".ppt", ".pptx", ".odp", ".key"},
    "文档": {".pdf", ".doc", ".docx", ".txt", ".md", ".rtf", ".odt", ".epub", ".mobi", ".pages"},
    "压缩包": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso", ".cab"},
    "程序": {".exe", ".msi", ".apk", ".dmg", ".pkg", ".deb", ".rpm"},
    "代码": {
        ".py", ".js", ".ts", ".jsx", ".tsx", ".json", ".html", ".css", ".java",
        ".c", ".cpp", ".h", ".hpp", ".go", ".rs", ".sh", ".bat", ".ps1", ".sql",
    },
    "字体": {".ttf", ".otf", ".woff", ".woff2"},
}
_EXT_TO_CATEGORY = {ext: category for category, exts in CATEGORY_BY_EXT.items() for ext in exts}
FALLBACK_CATEGORY = "其他"


# ---------------------------------------------------------------------------
# 路径安全
# ---------------------------------------------------------------------------

def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _system_tree_dirs() -> list:
    """整棵子树都保护的系统目录。"""
    if os.name != "nt":
        return [Path("/etc"), Path("/usr"), Path("/bin"), Path("/sbin"), Path("/boot"), Path("/sys"), Path("/proc")]
    roots = []
    for env_name, fallback in (
        ("SystemRoot", r"C:\Windows"),
        ("ProgramFiles", r"C:\Program Files"),
        ("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        ("ProgramData", r"C:\ProgramData"),
    ):
        value = os.environ.get(env_name) or fallback
        try:
            roots.append(Path(value).resolve())
        except OSError:
            continue
    return roots


def _system_exact_dirs() -> set:
    """只保护目录本身（不保护其子目录）的系统目录。"""
    exact = set()
    try:
        system_drive = os.environ.get("SystemDrive")
        if system_drive:
            exact.add(Path(system_drive + "\\").resolve())
            if os.name == "nt":
                exact.add(Path(system_drive + "\\Users").resolve())
        user_profile = os.environ.get("USERPROFILE")
        if user_profile:
            exact.add(Path(user_profile).resolve())
        public = os.environ.get("PUBLIC")
        if public:
            exact.add(Path(public).resolve())
    except OSError:
        pass
    return exact


def guard_path(path) -> Path:
    """校验整理目标是否安全，返回规范化后的绝对 Path；不安全时抛 ValueError。"""
    raw = Path(str(path))
    try:
        target = raw.expanduser().resolve()
    except OSError as exc:
        raise ValueError("路径无效：{0}（{1}）".format(raw, exc)) from exc
    if not target.exists():
        raise ValueError("路径不存在：{0}".format(target))
    if not target.is_dir():
        raise ValueError("不是文件夹：{0}".format(target))
    if target == Path(target.anchor):
        raise ValueError("安全限制：磁盘根目录不能整理，请选择具体文件夹：{0}".format(target))
    if target.name.lower() in PROTECTED_DIR_NAMES:
        raise ValueError(
            "安全限制：受保护目录「{0}」（runtime/models/memory/app/vendor 等）不能整理".format(target.name)
        )
    if _is_within(target, BASE_DIR):
        raise ValueError("安全限制：VV-Agent 程序目录（含 runtime/models/memory/app/vendor）不能整理：{0}".format(target))
    for protected in _system_tree_dirs():
        if _is_within(target, protected):
            raise ValueError("安全限制：系统目录不能整理：{0}".format(protected))
    if target in _system_exact_dirs():
        raise ValueError("安全限制：用户目录/系统根目录本身不能整理：{0}".format(target))
    if target.name.startswith("$") or target.name.lower() in {"system volume information", "recycle.bin"}:
        raise ValueError("安全限制：系统保留目录不能整理：{0}".format(target))
    return target


def _category_for(ext: str) -> str:
    return _EXT_TO_CATEGORY.get((ext or "").lower(), FALLBACK_CATEGORY)


def _iso_mtime(timestamp: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(timestamp))


def _unique_path(path: Path) -> Path:
    """目标已存在时生成不冲突的「名字 (1).ext」路径（不覆盖任何文件）。"""
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    for index in range(1, 10000):
        candidate = path.with_name("{0} ({1}){2}".format(stem, index, suffix))
        if not candidate.exists():
            return candidate
    raise ValueError("目标文件同名过多，无法生成不冲突的文件名：{0}".format(path))


# ---------------------------------------------------------------------------
# 规划（只读）
# ---------------------------------------------------------------------------

def plan_folder(
    path,
    recursive: bool = False,
    *,
    large_bytes: int = LARGE_BYTES,
    old_days: int = OLD_DAYS,
    max_examples: int = 5,
) -> dict:
    """只读扫描文件夹，返回整理建议；不会移动/创建/删除任何文件。"""
    root = guard_path(path)
    old_seconds = max(0, int(old_days)) * 86400
    now = time.time()

    files = []
    if recursive:
        for entry in sorted(root.rglob("*")):
            if not entry.is_file() or entry.is_symlink():
                continue
            try:
                rel = entry.relative_to(root)
            except ValueError:
                continue
            if any(part.startswith(ORGANIZE_PREFIX) for part in rel.parts[:-1]):
                continue  # 跳过已经整理过的子目录
            files.append(entry)
    else:
        for entry in sorted(root.iterdir()):
            if entry.is_file() and not entry.is_symlink():
                files.append(entry)

    groups_map = {}
    large = []
    old = []
    duplicates_map = {}
    suggested_moves = []
    total_size = 0

    for file_path in files:
        try:
            stat = file_path.stat()
        except OSError:
            continue
        size = int(stat.st_size)
        total_size += size
        ext = file_path.suffix.lower()
        group = groups_map.setdefault(ext, {"ext": ext, "count": 0, "size": 0, "examples": []})
        group["count"] += 1
        group["size"] += size
        if len(group["examples"]) < max_examples:
            group["examples"].append(file_path.name)

        if size > large_bytes:
            large.append({"path": str(file_path), "size": size})
        if old_seconds and (now - stat.st_mtime) > old_seconds:
            old.append({"path": str(file_path), "mtime": _iso_mtime(stat.st_mtime)})
        duplicates_map.setdefault(file_path.name.lower(), []).append(str(file_path))

        category = _category_for(ext)
        suggested_moves.append({
            "file": str(file_path),
            "to": str(root / (ORGANIZE_PREFIX + category) / file_path.name),
            "category": category,
            "size": size,
        })

    groups = sorted(groups_map.values(), key=lambda item: (-item["count"], item["ext"]))
    duplicates = [
        {"name": os.path.basename(paths[0]), "paths": paths}
        for paths in duplicates_map.values()
        if len(paths) > 1
    ]
    duplicates.sort(key=lambda item: item["name"].lower())
    large.sort(key=lambda item: -item["size"])
    old.sort(key=lambda item: item["mtime"])

    return {
        "path": str(root),
        "recursive": bool(recursive),
        "total_files": len(files),
        "total_size": total_size,
        "groups": groups,
        "large": large,
        "old": old,
        "duplicates": duplicates,
        "suggested_moves": suggested_moves,
    }


# ---------------------------------------------------------------------------
# 执行（只移动，绝不删除）
# ---------------------------------------------------------------------------

def _write_manifest(manifest_file: Path, payload: dict) -> None:
    manifest_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = manifest_file.with_suffix(manifest_file.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(str(tmp), str(manifest_file))


def _new_manifest_file(manifest_dir=None) -> Path:
    root = Path(manifest_dir) if manifest_dir else MANIFEST_ROOT
    root.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    candidate = root / "{0}.json".format(stamp)
    index = 1
    while candidate.exists():
        candidate = root / "{0}-{1}.json".format(stamp, index)
        index += 1
    return candidate


def apply_plan(path, plan, *, manifest_dir=None) -> dict:
    """按 plan 把文件移动到各自「整理_<类别>」目录；只移动，绝不删除。

    返回 {"ok", "root", "moved", "skipped", "errors", "manifest"}。
    """
    root = guard_path(path)
    if not isinstance(plan, dict):
        raise ValueError("plan 必须是 plan_folder() 返回的字典")
    plan_root = plan.get("path")
    if plan_root and os.path.normcase(os.path.abspath(str(plan_root))) != os.path.normcase(str(root)):
        raise ValueError("plan 与目标文件夹不匹配：plan.path={0}，path={1}".format(plan_root, root))
    moves = plan.get("suggested_moves") or []
    if not isinstance(moves, list):
        raise ValueError("plan.suggested_moves 必须是列表")

    manifest_file = _new_manifest_file(manifest_dir)
    manifest = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "action": "organize_apply",
        "root": str(root),
        "status": "started",
        "planned": len(moves),
        "moved": 0,
        "skipped": 0,
        "errors": [],
        "moves": [],
    }
    _write_manifest(manifest_file, manifest)  # 先备份 manifest，再动手

    moved = 0
    skipped = 0
    errors = []
    records = []
    for item in moves:
        if not isinstance(item, dict):
            skipped += 1
            continue
        source_raw = item.get("file")
        target_raw = item.get("to")
        if not source_raw or not target_raw:
            skipped += 1
            errors.append({"file": str(source_raw), "error": "缺少 file/to"})
            continue
        try:
            source = Path(str(source_raw))
            if not source.is_absolute():
                source = root / source
            source = source.resolve()
            target = Path(str(target_raw))
            if not target.is_absolute():
                target = root / target
            target = target.resolve()
        except OSError as exc:
            skipped += 1
            errors.append({"file": str(source_raw), "error": "路径解析失败：{0}".format(exc)})
            continue

        # 只允许移动 root 内部的普通文件
        if not _is_within(source, root) or not _is_within(target, root):
            skipped += 1
            errors.append({"file": str(source), "error": "越界：源/目标必须在目标文件夹内"})
            continue
        if source == target:
            skipped += 1
            continue
        if target.parent == root:
            skipped += 1
            errors.append({"file": str(source), "error": "目标必须是子文件夹（整理_<类别>/）"})
            continue
        if not source.exists() or not source.is_file() or source.is_symlink():
            skipped += 1
            errors.append({"file": str(source), "error": "源文件不存在或不是普通文件（跳过）"})
            continue

        try:
            target = _unique_path(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(target))
        except Exception as exc:  # noqa: BLE001 - 任何失败都不能删文件，只记录
            skipped += 1
            errors.append({"file": str(source), "error": "{0}: {1}".format(type(exc).__name__, exc)})
            records.append({"file": str(source), "to": str(target), "ok": False})
            continue

        moved += 1
        records.append({"file": str(source), "to": str(target), "ok": True})

    manifest.update({
        "status": "done",
        "moved": moved,
        "skipped": skipped,
        "errors": errors,
        "moves": records,
    })
    _write_manifest(manifest_file, manifest)

    return {
        "ok": len(errors) == 0,
        "root": str(root),
        "moved": moved,
        "skipped": skipped,
        "errors": errors,
        "manifest": str(manifest_file),
    }


# ---------------------------------------------------------------------------
# 命令行小工具（方便手工验证）
#   python app/organizer.py plan  D:\some\folder [--recursive]
#   python app/organizer.py apply D:\some\folder D:\plan.json
# ---------------------------------------------------------------------------

def _main(argv: list) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="VV-Agent 文件夹整理器（只读规划 / 只移不删）")
    parser.add_argument("action", choices=["plan", "apply"])
    parser.add_argument("path")
    parser.add_argument("--recursive", action="store_true", help="递归扫描子目录（plan 时有效）")
    parser.add_argument("--plan", help="apply 时使用的 plan JSON 文件")
    args = parser.parse_args(argv)

    if args.action == "plan":
        plan = plan_folder(args.path, recursive=args.recursive)
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0

    if not args.plan:
        parser.error("apply 需要 --plan <plan.json>")
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    result = apply_plan(args.path, plan)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    import sys

    raise SystemExit(_main(sys.argv[1:]))
