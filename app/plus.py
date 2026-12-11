# -*- coding: utf-8 -*-
"""VV-Plus 进化工作台扩展（由 app/server.py 导入）。

职责：
  - 偏好 preferences.json 的读写与 system prompt 注入
  - 技能库 skills/ 的扫描、检索、创建、删除、沉淀
  - 任务日志 memory/tasks.jsonl 与进化统计（同类任务 >=2 次时建议沉淀技能）
  - 工作台接口：PPT 大纲/渲染、示意图 SVG、在线生图（可选）、视频脚本
  - outbox/ 生成物下载

依赖：仅标准库；由 server.py 在运行时 init()。
"""

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

BASE = None
MEM = None
CONFIG = {}
SKILLS_DIR = None
OUTBOX_DIR = None
TOOLS_DIR = None
PREFS_PATH = None
TASKS_PATH = None

DEFAULT_PREFS = {
    "output_dir": "outbox",
    "language": "zh-CN",
    "ppt": {"theme": "vv-dark", "default_pages": 8,
            "style_hint": "简洁、少字、结论先行、适合中文汇报"},
    "image": {"style_hint": "",
              "online_api": {"enabled": False, "base_url": "", "api_key": "", "model": ""}},
    "video": {"duration_default": 30, "style_hint": "节奏快、口语化、有钩子"},
    "chat": {"tone": "简洁直接"},
    "agent": {
        "enabled": True,
        "max_steps": 6,
        "auto_approve_readonly": False,
        "search_roots": ["Desktop", "Documents", "Downloads", "D:\\", "E:\\"],
        "exclude_dirs": [".git", "node_modules", "__pycache__", ".venv", "AppData",
                         "$Recycle.Bin", "Windows", "Program Files",
                         "System Volume Information"],
        "max_read_bytes": 200000,
        "max_write_bytes": 400000,
        "command_timeout": 60,
        "allowed_commands": ["python", "python.exe", "node", "node.exe", "pip",
                             "where", "dir", "type", "mkdir", "copy", "xcopy",
                             "echo", "git"],
    },
    "network": {"enabled": False, "allow_domains": [], "deny_private_ips": True,
                "max_response_bytes": 2000000, "timeout_seconds": 20},
    "llm": {"provider": "local",
            "cloud": {"base_url": "https://api.deepseek.com", "api_key": "",
                      "model": "deepseek-chat"}},
}


def init(base: Path):
    global BASE, SKILLS_DIR, OUTBOX_DIR, TOOLS_DIR, PREFS_PATH, TASKS_PATH
    BASE = Path(base)
    SKILLS_DIR = BASE / "skills"
    OUTBOX_DIR = BASE / "outbox"
    TOOLS_DIR = BASE / "tools"
    PREFS_PATH = BASE / "preferences.json"
    TASKS_PATH = BASE / "memory" / "tasks.jsonl"
    for d in (SKILLS_DIR, OUTBOX_DIR, OUTBOX_DIR / "ppt",
              OUTBOX_DIR / "image", OUTBOX_DIR / "video",
              BASE / "memory"):
        d.mkdir(parents=True, exist_ok=True)
    if not PREFS_PATH.exists():
        save_prefs(DEFAULT_PREFS)


def set_runtime(mem, cfg):
    global MEM, CONFIG
    MEM = mem
    CONFIG = cfg


def now_iso() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


def stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


# ---------------------------------------------------------------------------
# 偏好
# ---------------------------------------------------------------------------

def _deep_merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_prefs() -> dict:
    try:
        if PREFS_PATH and PREFS_PATH.exists():
            data = json.loads(PREFS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return _deep_merge(DEFAULT_PREFS, data)
    except Exception:
        pass
    return json.loads(json.dumps(DEFAULT_PREFS))


def save_prefs(data: dict) -> dict:
    merged = _deep_merge(DEFAULT_PREFS, data if isinstance(data, dict) else {})
    PREFS_PATH.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    return merged


def prefs_prompt() -> str:
    p = load_prefs()
    ppt = p.get("ppt", {})
    vid = p.get("video", {})
    return ("主人偏好：输出到 {}；PPT 主题 {}、默认 {} 页、风格「{}」；视频默认 {} 秒。"
            "聊天语气：{}。").format(
        p.get("output_dir", "outbox"), ppt.get("theme", "vv-dark"),
        ppt.get("default_pages", 8), ppt.get("style_hint", ""),
        vid.get("duration_default", 30),
        p.get("chat", {}).get("tone", "简洁直接"))


def skills_prompt(query: str) -> str:
    skills = scan_skills()
    if not skills:
        return ""
    q = (query or "").lower()
    scored = []
    for s in skills:
        text = " ".join([s.get("name", ""), s.get("description", ""),
                         s.get("trigger", "")]).lower()
        score = sum(1 for kw in re.findall(r"[\u4e00-\u9fff]{2,}|[a-z]{3,}", q) if kw in text)
        scored.append((score, s))
    scored.sort(key=lambda x: x[0], reverse=True)
    best_score, best = scored[0]
    if best_score <= 0:
        names = "、".join(s.get("name", "") for s in skills[:4])
        return "主人沉淀过的技能：{}（需要时可在工作台 → 技能里查看）。".format(names)
    body = (read_skill(best["id"]) or "").replace("\r\n", "\n")
    if len(body) > 500:
        body = body[:500] + "…"
    return "相关技能【{}】触发：{}；{}\n{}".format(
        best.get("name", ""), best.get("trigger", ""), best.get("description", ""), body)


# ---------------------------------------------------------------------------
# 技能库
# ---------------------------------------------------------------------------

def _slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    if not s:
        s = "skill-" + datetime.now().strftime("%H%M%S")
    return s[:48]


def parse_skill_md(text: str, slug: str) -> dict:
    name = slug
    desc = ""
    trigger = ""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        s = line.strip()
        if i == 0 and s.startswith("#"):
            name = s.lstrip("#").strip() or slug
        m = re.match(r"^>\s*触发[:：]\s*(.+)$", s)
        if m:
            trigger = m.group(1).strip()
        m = re.match(r"^>\s*描述[:：]\s*(.+)$", s)
        if m:
            desc = m.group(1).strip()
    try:
        created = datetime.fromtimestamp(
            os.path.getmtime(SKILLS_DIR / slug / "SKILL.md")).strftime("%Y-%m-%d")
    except Exception:
        created = datetime.now().strftime("%Y-%m-%d")
    return {"id": slug, "name": name, "description": desc or (name + " 的可复用流程"),
            "trigger": trigger, "created": created, "path": "skills/{}/SKILL.md".format(slug)}


def scan_skills() -> list:
    out = []
    if not SKILLS_DIR or not SKILLS_DIR.exists():
        return out
    for d in sorted(SKILLS_DIR.iterdir()):
        if not d.is_dir() or d.name.startswith("_"):
            continue
        f = d / "SKILL.md"
        if not f.exists():
            continue
        try:
            out.append(parse_skill_md(f.read_text(encoding="utf-8"), d.name))
        except Exception:
            continue
    out.sort(key=lambda s: s.get("created", ""), reverse=True)
    return out


def read_skill(sid: str):
    d = SKILLS_DIR / sid
    f = d / "SKILL.md"
    if not f.exists():
        return None
    return f.read_text(encoding="utf-8")


def add_skill(name: str, description: str, content: str) -> dict:
    name = (name or "").strip()[:60]
    description = (description or "").strip()[:200]
    content = (content or "").strip()
    if not name:
        raise ValueError("技能名称不能为空")
    if len(content) < 20:
        raise ValueError("技能内容太短")
    slug = _slugify(name)
    target = SKILLS_DIR / slug
    n = 1
    while target.exists():
        n += 1
        slug = _slugify(name) + "-" + str(n)
        target = SKILLS_DIR / slug
    target.mkdir(parents=True, exist_ok=True)
    if not content.startswith("#"):
        content = "# {}\n> 描述：{}\n\n{}".format(name, description, content)
    (target / "SKILL.md").write_text(content, encoding="utf-8")
    return parse_skill_md(content, slug)


def delete_skill(sid: str) -> bool:
    if not re.match(r"^[a-z0-9\-]+$", sid or ""):
        return False
    d = SKILLS_DIR / sid
    if not d.is_dir():
        return False
    shutil.rmtree(d, ignore_errors=True)
    return True


def skills_prompt(query: str) -> str:
    skills = scan_skills()
    if not skills:
        return ""
    q = (query or "").lower()
    scored = []
    for s in skills:
        text = " ".join([s.get("name", ""), s.get("description", ""),
                         s.get("trigger", "")]).lower()
        score = sum(1 for kw in re.findall(r"[\u4e00-\u9fff]{2,}|[a-z]{3,}", q) if kw in text)
        scored.append((score, s))
    scored.sort(key=lambda x: x[0], reverse=True)
    best_score, best = scored[0]
    if best_score <= 0:
        names = "、".join(s.get("name", "") for s in skills[:4])
        return "主人沉淀过的技能：{}（需要时可在工作台 → 技能里查看）。".format(names)
    body = (read_skill(best["id"]) or "").replace("\r\n", "\n")
    if len(body) > 500:
        body = body[:500] + "…"
    return "相关技能【{}】触发：{}；{}\n{}".format(
        best.get("name", ""), best.get("trigger", ""), best.get("description", ""), body)


# ---------------------------------------------------------------------------
# 任务日志 / 进化统计
# ---------------------------------------------------------------------------

def log_task(ttype: str, topic: str, output: str = "", ok: bool = True):
    try:
        TASKS_PATH.parent.mkdir(parents=True, exist_ok=True)
        rec = {"id": "t-" + stamp() + "-" + base64.urlsafe_b64encode(os.urandom(3)).decode().strip("="),
               "ts": now_iso(), "type": ttype, "topic": (topic or "")[:200],
               "output": output, "ok": bool(ok)}
        with open(TASKS_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _read_tasks():
    out = []
    try:
        if TASKS_PATH and TASKS_PATH.exists():
            with open(TASKS_PATH, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            out.append(json.loads(line))
                        except Exception:
                            continue
    except Exception:
        pass
    return out


def evolution_status() -> dict:
    tasks = _read_tasks()
    by_type = {}
    for t in tasks:
        if t.get("ok"):
            by_type[t["type"]] = by_type.get(t["type"], 0) + 1
    try:
        episodes = len(MEM.episodes()) if MEM else 0
        facts = len(MEM.facts()) if MEM else 0
    except Exception:
        episodes = facts = 0
    last_reflection = ""
    try:
        rp = BASE / "memory" / "reflections.md"
        if rp.exists():
            txt = rp.read_text(encoding="utf-8").strip()
            last_reflection = txt[-300:] if txt else ""
    except Exception:
        pass
    suggest = any(v >= 2 for k, v in by_type.items() if k in ("ppt", "image", "video"))
    return {"tasks": len(tasks), "tasks_by_type": by_type,
            "skills": len(scan_skills()), "suggest_skill": suggest,
            "episodes": episodes, "facts": facts,
            "last_reflection": last_reflection}


# ---------------------------------------------------------------------------
# outbox
# ---------------------------------------------------------------------------

def outbox_files(limit=80) -> list:
    out = []
    if not OUTBOX_DIR or not OUTBOX_DIR.exists():
        return out
    for p in OUTBOX_DIR.rglob("*"):
        if p.is_file() and "_samples" not in p.parts:
            try:
                rel = p.relative_to(OUTBOX_DIR).as_posix()
                out.append({"name": rel, "size": p.stat().st_size,
                            "mtime": datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M"),
                            "url": "/outbox/" + urllib.parse.quote(rel)})
            except Exception:
                continue
    out.sort(key=lambda x: x["mtime"], reverse=True)
    return out[:limit]


def outbox_path(rel: str):
    try:
        rel = urllib.parse.unquote(rel or "")
        candidate = (OUTBOX_DIR / rel).resolve()
        if not str(candidate).startswith(str(OUTBOX_DIR.resolve())):
            return None
        return candidate if candidate.is_file() else None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# LLM 工具
# ---------------------------------------------------------------------------

def _llama_ok(llama) -> bool:
    try:
        return llama is not None and llama.alive()
    except Exception:
        return False


def extract_json(text: str):
    if not text:
        return None
    t = text.strip()
    t = re.sub(r"^```(?:json)?", "", t).strip()
    t = re.sub(r"```$", "", t).strip()
    for pattern in (r"\{.*\}", r"\[.*\]"):
        m = re.search(pattern, t, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                continue
    return None


def llm_complete(llama, messages, temperature=0.4, max_tokens=900, timeout=300) -> str:
    return llama.complete(messages, temperature=temperature,
                          max_tokens=max_tokens, timeout=timeout)


def ppt_outline(llama, topic: str, pages: int = 8, style_hint: str = "") -> dict:
    prompt = (
        "你是 PPT 策划。请为主题「{}」设计一份约 {} 页的演示大纲。风格要求：{}。\n"
        "只输出严格 JSON（不要 markdown 代码块），结构：\n"
        '{{"title":"总标题","subtitle":"副标题","slides":['
        '{{"layout":"title","title":"标题","subtitle":"副标题","notes":""}},'
        '{{"layout":"bullets","title":"页标题","bullets":["要点1","要点2"],"notes":"演讲备注"}}]}}\n'
        "要求：第 1 页 layout=title；中间页用 bullets / section / quote / two_col；"
        "最后一页 layout=end；每页 2~5 条要点，每条 8~24 个中文字；总共约 {} 页；全中文。"
    ).format(topic, pages, style_hint or "简洁、结论先行", pages)
    text = llm_complete(llama, [{"role": "user", "content": prompt}],
                        temperature=0.4, max_tokens=1200)
    obj = extract_json(text)
    if not isinstance(obj, dict) or not isinstance(obj.get("slides"), list):
        raise RuntimeError("模型没有返回有效的大纲 JSON，请重试")
    slides = []
    for i, s in enumerate(obj.get("slides", [])):
        if not isinstance(s, dict):
            continue
        layout = str(s.get("layout") or "bullets")
        if layout not in ("title", "bullets", "section", "quote", "two_col", "end"):
            layout = "bullets"
        bullets = s.get("bullets") if isinstance(s.get("bullets"), list) else []
        slides.append({
            "layout": layout,
            "title": str(s.get("title") or s.get("subtitle") or "")[:60],
            "subtitle": str(s.get("subtitle") or "")[:80],
            "bullets": [str(b)[:80] for b in bullets if str(b).strip()][:6],
            "notes": str(s.get("notes") or "")[:300],
        })
    if not slides:
        raise RuntimeError("大纲为空，请重试")
    # 页数硬约束：模型经常超页数，按"首尾保留 + 中间等距抽样"裁剪到目标页数
    try:
        target = max(3, int(pages or 8))
    except Exception:
        target = 8
    if len(slides) > target:
        keep_first = slides[:1]
        keep_last = slides[-1:]
        middle = slides[1:-1]
        need = target - 2
        if need <= 0:
            slides = slides[:target]
        else:
            step = len(middle) / float(need)
            picked = [middle[min(len(middle) - 1, int(i * step))] for i in range(need)]
            slides = keep_first + picked + keep_last
    return {"title": str(obj.get("title") or topic)[:60],
            "subtitle": str(obj.get("subtitle") or "")[:80],
            "theme": str(obj.get("theme") or load_prefs().get("ppt", {}).get("theme", "vv-dark")),
            "slides": slides}


def diagram_spec(llama, prompt: str, width=1280, height=720) -> dict:
    ask = (
        "把下面的描述转成一张结构图/流程图的 JSON。描述：{}\n"
        "只输出严格 JSON：{{\"title\":\"图标题\",\"nodes\":["
        "{{\"id\":\"a\",\"shape\":\"rect\",\"text\":\"节点文字\",\"x\":60,\"y\":100,\"w\":220,\"h\":80}}],"
        "\"edges\":[{{\"from\":\"a\",\"to\":\"b\",\"label\":\"\",\"style\":\"arrow\"}}]}}\n"
        "约束：画布 {}x{}；3~12 个节点；按从左到右或从上到下排布、互不重叠；"
        "shape 只取 rect/circle/diamond；文本不超过 14 个中文字；只输出 JSON。"
    ).format(prompt, width, height)
    text = llm_complete(llama, [{"role": "user", "content": ask}],
                        temperature=0.3, max_tokens=1000)
    obj = extract_json(text)
    if not isinstance(obj, dict) or not isinstance(obj.get("nodes"), list):
        raise RuntimeError("模型没有返回有效的图结构 JSON，请重试")
    nodes = []
    for i, n in enumerate(obj.get("nodes", [])[:12]):
        if not isinstance(n, dict):
            continue
        shape = str(n.get("shape") or "rect")
        if shape not in ("rect", "circle", "diamond"):
            shape = "rect"
        nodes.append({
            "id": str(n.get("id") or "n{}".format(i)),
            "shape": shape,
            "text": str(n.get("text") or "")[:40],
            "x": float(n.get("x") or 60 + i * 200),
            "y": float(n.get("y") or 200),
            "w": float(n.get("w") or 200),
            "h": float(n.get("h") or 80),
        })
    if not nodes:
        raise RuntimeError("图结构为空，请重试")
    edges = []
    ids = {n["id"] for n in nodes}
    for e in (obj.get("edges") or [])[:20]:
        if not isinstance(e, dict):
            continue
        if str(e.get("from")) in ids and str(e.get("to")) in ids:
            edges.append({"from": str(e["from"]), "to": str(e["to"]),
                          "label": str(e.get("label") or "")[:20],
                          "style": "line" if e.get("style") == "line" else "arrow"})
    return {"title": str(obj.get("title") or "示意图")[:40],
            "width": int(width), "height": int(height),
            "nodes": nodes, "edges": edges}


def video_script(llama, topic: str, duration: int = 30, style: str = "") -> str:
    prompt = (
        "请为一条约 {} 秒的短视频写分镜脚本。主题：{}；风格：{}。\n"
        "用中文 markdown 输出，包含：\n"
        "1. 标题与一句话简介\n2. 目标观众\n3. 分镜表（表格列：镜号｜时长｜画面｜旁白/字幕｜AI 生成提示词）\n"
        "4. 素材与拍摄清单\n5. BGM 与节奏建议\n"
        "要具体可执行，不要空话；不要写代码；总时长控制在 {} 秒左右。"
    ).format(duration, topic, style or "节奏快、口语化", duration)
    return llm_complete(llama, [{"role": "user", "content": prompt}],
                        temperature=0.5, max_tokens=1200, timeout=300)


def skill_draft(llama, session: str = "") -> dict:
    transcript = ""
    try:
        if session:
            msgs = MEM.history(session, limit=14) if MEM else []
            transcript = "\n".join("{}：{}".format(
                "主人" if m.get("role") == "user" else "VV", m.get("content", "")[:600])
                for m in msgs)[-6000:]
        if not transcript and MEM:
            eps = MEM.episodes(limit=8)
            transcript = "\n".join("主人：{}\nVV：{}".format(
                e.get("user", "")[:400], e.get("assistant", "")[:400]) for e in eps)[-6000:]
    except Exception:
        transcript = ""
    if not transcript:
        raise RuntimeError("还没有足够的对话可以沉淀成技能")
    prompt = (
        "下面是一段对话。请把其中「可以重复使用的流程/方法」沉淀成一个技能。\n"
        "只输出严格 JSON：{{\"name\":\"技能名\",\"description\":\"一句话描述\","
        "\"content\":\"markdown 正文\"}}。\n"
        "content 必须包含：# 技能名、> 触发：触发词、> 描述：一句话、"
        "## 步骤（编号步骤）、## 模板/规范、## 注意事项。全中文，务实，不要空话。\n\n"
        "对话：\n{}"
    ).format(transcript)
    text = llm_complete(llama, [{"role": "user", "content": prompt}],
                        temperature=0.3, max_tokens=1200)
    obj = extract_json(text)
    if not isinstance(obj, dict) or not obj.get("content"):
        raise RuntimeError("模型没有返回有效的技能草稿，请重试")
    name = str(obj.get("name") or "未命名技能")[:40]
    desc = str(obj.get("description") or "")[:160]
    content = str(obj.get("content") or "")
    if not content.lstrip().startswith("#"):
        content = "# {}\n> 描述：{}\n\n{}".format(name, desc, content)
    return {"name": name, "description": desc, "content": content}


# ---------------------------------------------------------------------------
# 工具执行
# ---------------------------------------------------------------------------

def _run_python_tool(script: Path, args: list, timeout=120) -> subprocess.CompletedProcess:
    if not script.exists():
        raise RuntimeError("工具脚本不存在: {}".format(script.name))
    cmd = [sys.executable, str(script)] + args
    return subprocess.run(cmd, cwd=str(BASE), capture_output=True, text=True,
                          timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _safe_filename(name: str, suffix: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', "", (name or "").strip())[:40] or "VV"
    name = re.sub(r"\s+", " ", name)
    return "{}-{}{}".format(name, stamp(), suffix)


def render_pptx(outline: dict, theme: str = "") -> dict:
    if not isinstance(outline, dict) or not isinstance(outline.get("slides"), list):
        raise ValueError("大纲格式不正确")
    theme = theme or load_prefs().get("ppt", {}).get("theme", "vv-dark")
    fn = _safe_filename(outline.get("title") or "演示文稿", ".pptx")
    out_path = OUTBOX_DIR / "ppt" / fn
    out_path.parent.mkdir(parents=True, exist_ok=True)
    spec = dict(outline)
    spec["theme"] = theme
    with tempfile.TemporaryDirectory() as td:
        spec_path = Path(td) / "outline.json"
        spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        cp = _run_python_tool(TOOLS_DIR / "make_pptx.py",
                              ["--spec", str(spec_path), "--out", str(out_path),
                               "--theme", theme], timeout=180)
    if cp.returncode != 0 or not out_path.exists():
        raise RuntimeError("生成 PPTX 失败：{}".format((cp.stderr or cp.stdout or "未知错误")[-400:]))
    rel = out_path.relative_to(OUTBOX_DIR).as_posix()
    log_task("ppt", str(outline.get("title", ""))[:120], "outbox/" + rel)
    return {"file": fn, "path": "outbox/" + rel, "size": out_path.stat().st_size,
            "url": "/outbox/" + urllib.parse.quote(rel)}


def render_svg(spec: dict) -> dict:
    if not isinstance(spec, dict) or not isinstance(spec.get("nodes"), list):
        raise ValueError("图结构格式不正确")
    fn = _safe_filename(spec.get("title") or "示意图", ".svg")
    out_path = OUTBOX_DIR / "image" / fn
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        spec_path = Path(td) / "diagram.json"
        spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        cp = _run_python_tool(TOOLS_DIR / "make_svg.py",
                              ["--spec", str(spec_path), "--out", str(out_path)], timeout=120)
    if cp.returncode != 0 or not out_path.exists():
        raise RuntimeError("生成示意图失败：{}".format((cp.stderr or cp.stdout or "未知错误")[-400:]))
    rel = out_path.relative_to(OUTBOX_DIR).as_posix()
    log_task("image", str(spec.get("title", ""))[:120], "outbox/" + rel)
    return {"file": fn, "path": "outbox/" + rel, "size": out_path.stat().st_size,
            "url": "/outbox/" + urllib.parse.quote(rel)}


def save_video_script(topic: str, content: str) -> dict:
    fn = _safe_filename(topic or "视频脚本", ".md")
    out_path = OUTBOX_DIR / "video" / fn
    out_path.parent.mkdir(parents=True, exist_ok=True)
    header = "# 视频脚本 · {}\n\n> 由 VV 生成于 {}。以下只是脚本/分镜，视频需要你在外部工具中制作。\n\n".format(
        topic or "未命名", datetime.now().strftime("%Y-%m-%d %H:%M"))
    out_path.write_text(header + content, encoding="utf-8")
    rel = out_path.relative_to(OUTBOX_DIR).as_posix()
    log_task("video", (topic or "")[:120], "outbox/" + rel)
    return {"file": fn, "path": "outbox/" + rel, "size": out_path.stat().st_size,
            "url": "/outbox/" + urllib.parse.quote(rel), "content": content}


def online_image(prompt: str, width=1024, height=1024) -> dict:
    api = (load_prefs().get("image", {}) or {}).get("online_api", {}) or {}
    if not api.get("enabled") or not api.get("base_url") or not api.get("api_key"):
        raise PermissionError("未配置在线生图 API：请到「偏好 → 在线生图」填写 base_url / api_key / model")
    base_url = str(api["base_url"]).rstrip("/")
    url = base_url + "/v1/images/generations"
    body = {"model": api.get("model") or "dall-e-3", "prompt": prompt,
            "n": 1, "size": "{}x{}".format(width, height), "response_format": "b64_json"}
    req = urllib.request.Request(
        url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + str(api["api_key"])})
    with urllib.request.urlopen(req, timeout=180) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    item = (data.get("data") or [{}])[0]
    fn = _safe_filename(prompt[:24] or "AI图片", ".png")
    out_path = OUTBOX_DIR / "image" / fn
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if item.get("b64_json"):
        out_path.write_bytes(base64.b64decode(item["b64_json"]))
    elif item.get("url"):
        with urllib.request.urlopen(item["url"], timeout=120) as r:
            out_path.write_bytes(r.read())
    else:
        raise RuntimeError("图片 API 没有返回图片数据")
    rel = out_path.relative_to(OUTBOX_DIR).as_posix()
    log_task("image", prompt[:120], "outbox/" + rel)
    return {"file": fn, "path": "outbox/" + rel, "size": out_path.stat().st_size,
            "url": "/outbox/" + urllib.parse.quote(rel)}


# ---------------------------------------------------------------------------
# system prompt 扩展
# ---------------------------------------------------------------------------

def prompt_context(query: str = "") -> str:
    parts = [prefs_prompt()]
    sk = skills_prompt(query)
    if sk:
        parts.append(sk)
    parts.append(
        "工作台：可离线生成可编辑 PPTX、离线示意图 SVG、视频脚本（本地不渲染视频，也不能操控剪映/PR）；"
        "AI 生图需主人在「偏好」配置在线图片 API；同类任务重复两次以上可提议沉淀为技能。")
    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# HTTP 路由（由 server.py 调用；返回 True 表示已处理）
# ---------------------------------------------------------------------------

def _json(h, code, obj):
    h._send_json(code, obj)


def _err(h, code, msg, **extra):
    obj = {"ok": False, "error": msg}
    obj.update(extra)
    h._send_json(code, obj)


def route(h, method, path):
    """返回 True 表示请求已被本模块处理。"""
    heavy = path.startswith("/api/tools/") or path == "/api/skills/sediment"
    if heavy:
        _set_busy(True)
    try:
        return _route_inner(h, method, path)
    finally:
        if heavy:
            _set_busy(False)


def _set_busy(val):
    try:
        import server as srv
        srv.BUSY = val
        srv.LAST_ACTIVITY = time.time()
    except Exception:
        pass


def _route_inner(h, method, path):
    try:
        if path.startswith("/outbox/"):
            if method != "GET":
                return False
            return _serve_outbox(h, path[len("/outbox/"):])
        if path == "/api/plus/status" and method == "GET":
            _json(h, 200, {"ok": True, "skills": scan_skills(),
                           "preferences": load_prefs(),
                           "output_dir": "outbox",
                           "outbox": outbox_files(),
                           "evolution": evolution_status()})
            return True
        if path == "/api/preferences" and method == "GET":
            _json(h, 200, {"ok": True, "preferences": load_prefs()})
            return True
        if path == "/api/preferences" and method == "POST":
            body = h._read_json()
            prefs = body.get("preferences") if isinstance(body, dict) else None
            if not isinstance(prefs, dict):
                _err(h, 400, "preferences 格式不正确")
                return True
            merged = save_prefs(prefs)
            _json(h, 200, {"ok": True, "preferences": merged})
            return True
        if path == "/api/skills" and method == "GET":
            _json(h, 200, {"ok": True, "skills": scan_skills()})
            return True
        if path == "/api/skills" and method == "POST":
            body = h._read_json()
            try:
                skill = add_skill(body.get("name", ""), body.get("description", ""),
                                  body.get("content", ""))
            except ValueError as e:
                _err(h, 400, str(e))
                return True
            _json(h, 200, {"ok": True, "skill": skill})
            return True
        m = re.match(r"^/api/skills/([a-z0-9\-]+)$", path)
        if m and method == "DELETE":
            _json(h, 200, {"ok": delete_skill(m.group(1))})
            return True
        if path == "/api/skills/sediment" and method == "POST":
            body = h._read_json()
            llama = h.server.llama_getter() if hasattr(h.server, "llama_getter") else None
            draft = skill_draft(llama, body.get("session", ""))
            _json(h, 200, {"ok": True, "draft": draft,
                           "suggested_preferences": load_prefs().get("ppt", {})})
            return True
        if path == "/api/tools/ppt/outline" and method == "POST":
            body = h._read_json()
            llama = h.server.llama_getter()
            if not _llama_ok(llama):
                _err(h, 503, "VV 还没准备好，请稍后再试")
                return True
            outline = ppt_outline(llama, str(body.get("topic", "")).strip(),
                                  int(body.get("pages", 8) or 8),
                                  str(body.get("style_hint", "") or ""))
            _json(h, 200, {"ok": True, "outline": outline})
            return True
        if path == "/api/tools/ppt/render" and method == "POST":
            body = h._read_json()
            try:
                result = render_pptx(body.get("outline") or {}, body.get("theme", ""))
            except Exception as e:
                _err(h, 500, "生成 PPTX 失败：{}".format(e))
                return True
            _json(h, 200, dict({"ok": True}, **result))
            return True
        if path == "/api/tools/image" and method == "POST":
            body = h._read_json()
            prompt = str(body.get("prompt", "")).strip()
            if not prompt:
                _err(h, 400, "请填写图片描述")
                return True
            kind = body.get("kind", "diagram")
            try:
                if kind == "online":
                    result = online_image(prompt, int(body.get("width", 1024)),
                                          int(body.get("height", 1024)))
                else:
                    llama = h.server.llama_getter()
                    if not _llama_ok(llama):
                        _err(h, 503, "VV 还没准备好，请稍后再试")
                        return True
                    spec = diagram_spec(llama, prompt, int(body.get("width", 1280)),
                                        int(body.get("height", 720)))
                    result = render_svg(spec)
            except PermissionError as e:
                _err(h, 400, str(e), hint="在「偏好」里配置在线生图 API，或改用离线示意图")
                return True
            except Exception as e:
                _err(h, 500, "生成图片失败：{}".format(e))
                return True
            _json(h, 200, dict({"ok": True}, **result))
            return True
        if path == "/api/tools/video" and method == "POST":
            body = h._read_json()
            llama = h.server.llama_getter()
            if not _llama_ok(llama):
                _err(h, 503, "VV 还没准备好，请稍后再试")
                return True
            topic = str(body.get("topic", "")).strip()
            if not topic:
                _err(h, 400, "请填写视频主题")
                return True
            content = video_script(llama, topic, int(body.get("duration", 30) or 30),
                                   str(body.get("style", "") or ""))
            if not content.strip():
                _err(h, 500, "模型没有产出脚本，请重试")
                return True
            result = save_video_script(topic, content)
            _json(h, 200, dict({"ok": True}, **result))
            return True
        return False
    except Exception as e:
        try:
            h._send_json(500, {"ok": False, "error": "工作台内部错误：{}".format(e)})
        except Exception:
            pass
        return True


def _serve_outbox(h, rel: str) -> bool:
    p = outbox_path(rel)
    if p is None:
        h._send_json(404, {"ok": False, "error": "文件不存在"})
        return True
    import mimetypes
    ctype = mimetypes.guess_type(str(p))[0] or "application/octet-stream"
    if ctype.startswith("text/") or ctype in ("application/json",):
        ctype += "; charset=utf-8"
    data = p.read_bytes()
    try:
        h.send_response(200)
        h.send_header("Content-Type", ctype)
        h.send_header("Content-Length", str(len(data)))
        h.send_header("Content-Disposition",
                      'inline; filename="{}"'.format(urllib.parse.quote(p.name)))
        h.send_header("Cache-Control", "no-cache")
        h.end_headers()
        h.wfile.write(data)
    except (BrokenPipeError, ConnectionResetError):
        pass
    return True
