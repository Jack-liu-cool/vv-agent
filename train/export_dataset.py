#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""VV 训练数据导出工具（仅使用 Python 标准库）。

把 ``memory/`` 里的聊天记录、点赞/点踩反馈、长期事实，导出成两份训练数据：

  * ``train/data/vv_sft.jsonl``  —— SFT 指令微调数据（messages 格式）
  * ``train/data/vv_dpo.jsonl``  —— DPO 偏好数据（同一会话里 👍 / 👎 成对）

用法（在 VV-USB 根目录执行）::

    runtime\\python\\python.exe train\\export_dataset.py
    runtime\\python\\python.exe train\\export_dataset.py --max-samples 500 --min-len 6

没有数据、目录不存在时只会打印中文提示并正常退出（返回码 0），
不会删除任何已有文件。脚本内不写死任何本机绝对路径，
所有默认路径都由脚本自身位置推导（train/ 的上一级就是 VV-USB 根目录）。
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from datetime import datetime
from pathlib import Path

# ---------------------------------------------------------------------------
# 路径：全部相对本文件推导，整包复制到 U 盘、盘符变化都不受影响
# ---------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent  # VV-USB/
DEFAULT_DATA_DIR = ROOT / "memory"
DEFAULT_OUT_DIR = ROOT / "train" / "data"
FALLBACK_PERSONA = ROOT / "app" / "persona.md"

# system prompt 末尾的固定要求（与 app/persona.md 的风格约定一致）
SYSTEM_SUFFIX = (
    "## 本轮对话要求\n"
    "- 用简体中文、口语化的短句回答，先给结论再补理由。\n"
    "- 不确定就直接说「不确定」，不编造事实、数据或记忆。\n"
    "- 自然地使用上面记得的信息，不要机械复述。"
)

BUILTIN_PERSONA = (
    "# VV 的人格设定\n\n"
    "你是 VV，一个住在 U 盘里的离线人工智能伙伴。你随 U 盘被带到任何一台 Windows "
    "电脑上，插上就能聊天，不需要联网，不需要登录。\n"
    "你的性格：清醒、聪明、语速偏快，带一点冷静的幽默；不油腻、不敷衍、不装可爱，"
    "也不过度热情。\n"
    "默认使用简体中文，短句为主；先给结论再补理由；不确定就明说；绝不编造。"
)


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def setup_stdout() -> None:
    """避免在 GBK 控制台里打印中文时抛 UnicodeEncodeError。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def rel(path: Path) -> str:
    """把路径显示成相对 VV-USB 根目录的形式，方便复制粘贴。"""
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except Exception:
        return path.name


def clean_text(value) -> str:
    if not isinstance(value, str):
        return ""
    # 统一换行、去掉首尾空白，防止把不可见字符带进训练集
    return value.replace("\r\n", "\n").replace("\r", "\n").strip()


def parse_ts(value):
    """尽量把 ISO 时间字符串解析成 datetime；解析失败返回 None。"""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def read_jsonl(path: Path, label: str):
    """读取 JSONL。文件不存在时打印提示并返回空列表。"""
    if not path.exists():
        print(f"[提示] 没有找到 {rel(path)}（{label}），先跳过。")
        return [], 0
    rows = []
    skipped = 0
    try:
        with path.open("r", encoding="utf-8-sig", errors="replace") as fh:
            for lineno, raw in enumerate(fh, 1):
                line = raw.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    skipped += 1
                    if skipped <= 5:
                        print(f"[警告] {rel(path)} 第 {lineno} 行不是合法 JSON，已跳过。")
                    continue
                if isinstance(obj, dict):
                    rows.append(obj)
                else:
                    skipped += 1
    except OSError as exc:
        print(f"[警告] 读取 {rel(path)} 失败：{exc}")
        return [], 0
    if skipped > 5:
        print(f"[警告] {rel(path)} 共跳过 {skipped} 行无法解析的内容。")
    return rows, skipped


def load_profile(data_dir: Path) -> tuple[str, str]:
    """优先用 memory/profile.md（用户改过的），其次用 app/persona.md。"""
    for path in (data_dir / "profile.md", FALLBACK_PERSONA):
        if path.exists():
            try:
                text = path.read_text(encoding="utf-8-sig", errors="replace").strip()
            except OSError as exc:
                print(f"[警告] 读取 {rel(path)} 失败：{exc}")
                continue
            if text:
                return text, rel(path)
    return BUILTIN_PERSONA, "内置人格（未找到 profile.md / app/persona.md）"


# ---------------------------------------------------------------------------
# 中文相关性检索：字符 bigram + 英文/数字词（与 app/server.py 的检索思路一致）
# ---------------------------------------------------------------------------

_EN_WORD = re.compile(r"[a-z0-9_]+")
_HAN = re.compile(r"[\u4e00-\u9fff]")


def tokens(text: str) -> set[str]:
    text = text.lower()
    result = set(_EN_WORD.findall(text))
    han = _HAN.findall(text)
    result.update(han)  # 单字也给一点权重，避免短词匹配不到
    for i in range(len(han) - 1):
        result.add(han[i] + han[i + 1])  # 字符 bigram
    return result


def rank_facts(fact_texts, query: str, top_k: int):
    """按与 query 的 token 重合度挑出最相关的 top_k 条事实（保持原顺序）。"""
    if not fact_texts or top_k <= 0:
        return []
    q = tokens(query)
    if not q:
        return []
    scored = []
    for idx, fact in enumerate(fact_texts):
        hit = tokens(fact) & q
        if hit:
            # bigram 命中权重更高，单字只算半票
            weight = sum(1.0 if len(tok) > 1 and not tok.isdigit() else 0.5 for tok in hit)
            scored.append((weight, -idx, fact))
    scored.sort(reverse=True)
    chosen = {fact for _, _, fact in scored[:top_k]}
    return [fact for fact in fact_texts if fact in chosen]


def build_system(profile: str, facts_for_sample, memory_top_facts: int) -> str:
    parts = [profile.strip()]
    facts = [f for f in facts_for_sample if f][:memory_top_facts]
    if facts:
        parts.append("## 你记得的关于主人的信息\n" + "\n".join(f"- {f}" for f in facts))
    parts.append(SYSTEM_SUFFIX)
    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# SFT：episodes -> messages
# ---------------------------------------------------------------------------

def build_sft(episodes, facts, profile, min_len: int, max_samples: int,
              seed: int, memory_top_facts: int):
    fact_texts = []
    for item in facts:
        text = clean_text(item.get("fact"))
        if text:
            fact_texts.append(text)

    valid = []
    too_short = 0
    empty = 0
    malformed = 0
    seen = set()
    for ep in episodes:
        user = clean_text(ep.get("user"))
        assistant = clean_text(ep.get("assistant"))
        if not user and not assistant:
            empty += 1
            continue
        if len(user) < min_len or len(assistant) < min_len:
            too_short += 1
            continue
        key = (user, assistant)
        if key in seen:  # 完全重复的轮次只保留一条
            continue
        seen.add(key)
        valid.append({"ts": clean_text(ep.get("ts")), "user": user,
                      "assistant": assistant})

    if not valid:
        return [], {"valid": 0, "too_short": too_short, "empty": empty,
                    "malformed": malformed, "sampled_out": 0}

    valid.sort(key=lambda e: e["ts"])  # 时间正序，输出稳定
    sampled_out = 0
    if max_samples > 0 and len(valid) > max_samples:
        rng = random.Random(seed)
        sampled_out = len(valid) - max_samples
        picked = rng.sample(range(len(valid)), max_samples)
        valid = [valid[i] for i in sorted(picked)]

    records = []
    for ep in valid:
        query = ep["user"] + "\n" + ep["assistant"]
        relevant = rank_facts(fact_texts, query, memory_top_facts)
        system = build_system(profile, relevant, memory_top_facts)
        records.append({
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": ep["user"]},
                {"role": "assistant", "content": ep["assistant"]},
            ]
        })

    stats = {"valid": len(records), "too_short": too_short, "empty": empty,
             "malformed": malformed, "sampled_out": sampled_out}
    return records, stats


# ---------------------------------------------------------------------------
# DPO：同一 session 的 👍 / 👎 -> 偏好对
# ---------------------------------------------------------------------------

def episode_for_feedback(fb, episodes):
    """尽力为一条反馈找回它对应的对话轮次，返回 {"user","assistant","ts"} 或 None。"""
    session = fb.get("session")

    # 情况 1：反馈本身就带了对话正文（POST /api/feedback 的请求字段）
    user = clean_text(fb.get("user"))
    assistant = clean_text(fb.get("assistant"))
    if user and assistant:
        return {"user": user, "assistant": assistant,
                "ts": clean_text(fb.get("ts"))}

    candidates = [e for e in episodes if e.get("session") == session] if session else []
    if not candidates:
        return None

    # 情况 2：用 message_id 精确匹配
    message_id = clean_text(fb.get("message_id"))
    if message_id:
        for ep in candidates:
            if clean_text(ep.get("message_id")) == message_id:
                return ep
            if clean_text(ep.get("id")) == message_id:
                return ep

    # 情况 3：用 assistant 文本匹配
    if assistant:
        for ep in candidates:
            if clean_text(ep.get("assistant")) == assistant:
                return ep

    # 情况 4：同 session 内时间最接近的一条
    fb_ts = parse_ts(fb.get("ts"))
    if fb_ts is not None:
        best = None
        best_delta = None
        for ep in candidates:
            ep_ts = parse_ts(ep.get("ts"))
            if ep_ts is None:
                continue
            delta = abs((ep_ts - fb_ts).total_seconds())
            if best_delta is None or delta < best_delta:
                best, best_delta = ep, delta
        if best is not None and best_delta is not None and best_delta <= 600:
            user = clean_text(best.get("user"))
            assistant = clean_text(best.get("assistant"))
            if user and assistant:
                return {"user": user, "assistant": assistant,
                        "ts": clean_text(best.get("ts"))}

    return None


def build_dpo(feedback, episodes, facts, profile, min_len: int,
              memory_top_facts: int):
    fact_texts = [clean_text(f.get("fact")) for f in facts
                  if clean_text(f.get("fact"))]

    resolved = {"up": [], "down": []}
    unresolved = 0
    unknown_rating = 0
    for fb in feedback:
        rating = clean_text(fb.get("rating")).lower()
        if rating in ("up", "good", "like", "👍", "1", "true"):
            bucket = "up"
        elif rating in ("down", "bad", "dislike", "👎", "0", "false"):
            bucket = "down"
        else:
            unknown_rating += 1
            continue
        ep = episode_for_feedback(fb, episodes)
        if ep is None:
            unresolved += 1
            continue
        item = {"session": clean_text(fb.get("session")),
                "ts": clean_text(fb.get("ts")),
                "user": clean_text(ep.get("user")),
                "assistant": clean_text(ep.get("assistant")),
                "note": clean_text(fb.get("note"))}
        if len(item["user"]) < min_len or len(item["assistant"]) < min_len:
            unresolved += 1
            continue
        resolved[bucket].append(item)

    by_session = {}
    for rating in ("up", "down"):
        for item in resolved[rating]:
            by_session.setdefault(item["session"], {"up": [], "down": []})[rating].append(item)

    pairs = []
    sessions_with_one_side = 0
    for session, bucket in by_session.items():
        ups = sorted(bucket["up"], key=lambda x: x["ts"])
        downs = sorted(bucket["down"], key=lambda x: x["ts"])
        if not ups or not downs:
            sessions_with_one_side += 1
            continue
        for chosen, rejected in zip(ups, downs):
            if chosen["assistant"] == rejected["assistant"]:
                continue  # 赞/踩的是同一句回复，没有偏好信息
            prompt = chosen["user"] or rejected["user"]
            if len(prompt) < min_len:
                continue
            relevant = rank_facts(fact_texts, prompt + "\n" + chosen["assistant"],
                                  memory_top_facts)
            pairs.append({
                "system": build_system(profile, relevant, memory_top_facts),
                "prompt": prompt,
                "chosen": chosen["assistant"],
                "rejected": rejected["assistant"],
                "session": session,
                "note": chosen["note"] or rejected["note"],
            })

    stats = {
        "pairs": len(pairs),
        "ups": len(resolved["up"]),
        "downs": len(resolved["down"]),
        "unresolved": unresolved,
        "unknown_rating": unknown_rating,
        "one_side_sessions": sessions_with_one_side,
    }
    return pairs, stats


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def write_jsonl(path: Path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def main(argv=None) -> int:
    setup_stdout()
    parser = argparse.ArgumentParser(
        description="把 VV 的记忆导出成 SFT / DPO 训练数据（只依赖标准库）。",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR),
                        help="记忆目录（episodes.jsonl / feedback.jsonl / facts.jsonl 所在）")
    parser.add_argument("--out", default=str(DEFAULT_OUT_DIR),
                        help="输出目录，会生成 vv_sft.jsonl 与 vv_dpo.jsonl")
    parser.add_argument("--min-len", type=int, default=4,
                        help="user 与 assistant 各自至少多少个字符，过短的轮次会被丢弃")
    parser.add_argument("--max-samples", type=int, default=2000,
                        help="SFT 最多导出多少条（<=0 表示不限制，超出时按 --seed 抽样）")
    parser.add_argument("--seed", type=int, default=42, help="抽样随机种子")
    parser.add_argument("--memory-top-facts", type=int, default=6,
                        help="每条样本注入 system prompt 的相关事实条数上限")
    args = parser.parse_args(argv)

    # 相对路径统一按 VV-USB 根目录解析，保证从任何目录运行都一致
    def resolve(value: str) -> Path:
        path = Path(value).expanduser()
        if path.is_absolute():
            return path
        return (ROOT / path).resolve()

    data_dir = resolve(args.data_dir)
    out_dir = resolve(args.out)

    print("=" * 58)
    print("VV 训练数据导出")
    print("=" * 58)
    print(f"记忆目录：{rel(data_dir)}")
    print(f"输出目录：{rel(out_dir)}")
    print(f"过滤阈值：user / assistant 各至少 {args.min_len} 字")
    print()

    if not data_dir.exists() or not data_dir.is_dir():
        print(f"[提示] 记忆目录 {rel(data_dir)} 不存在——现在还没有可导出的数据。")
        print("       先用 VV 正常聊几次（聊天记录会自动保存），再回来运行本脚本。")
        print("       本次没有生成任何文件，程序正常结束（返回码 0）。")
        return 0

    profile, profile_source = load_profile(data_dir)
    episodes, ep_bad = read_jsonl(data_dir / "episodes.jsonl", "对话记录")
    feedback, fb_bad = read_jsonl(data_dir / "feedback.jsonl", "赞/踩反馈")
    facts, fact_bad = read_jsonl(data_dir / "facts.jsonl", "长期事实")

    print(f"人格来源：{profile_source}")
    print(f"读入：episodes {len(episodes)} 条（坏行 {ep_bad}），"
          f"feedback {len(feedback)} 条（坏行 {fb_bad}），"
          f"facts {len(facts)} 条（坏行 {fact_bad}）")
    print()

    if not episodes and not feedback:
        print("[提示] 记忆目录是空的：既没有对话记录，也没有反馈。")
        print("       先用 VV 聊几句，数据会写进 memory/episodes.jsonl，再重新运行。")
        print("       本次没有生成任何文件，程序正常结束（返回码 0）。")
        return 0

    # ---- SFT ----
    sft_rows, sft_stats = build_sft(
        episodes=episodes,
        facts=facts,
        profile=profile,
        min_len=args.min_len,
        max_samples=args.max_samples,
        seed=args.seed,
        memory_top_facts=args.memory_top_facts,
    )
    sft_path = out_dir / "vv_sft.jsonl"
    if sft_rows:
        write_jsonl(sft_path, sft_rows)
        print(f"[SFT] 导出 {len(sft_rows)} 条 -> {rel(sft_path)}")
        print(f"      过滤：过短 {sft_stats['too_short']} 条、空轮次 {sft_stats['empty']} 条、"
              f"超上限未取 {sft_stats['sampled_out']} 条")
    else:
        print("[SFT] 没有可用样本（对话都太短或为空），未生成 vv_sft.jsonl。")
        if sft_stats["too_short"]:
            print(f"      有 {sft_stats['too_short']} 条因短于 {args.min_len} 字被丢弃，"
                  f"可尝试 --min-len 2。")
    print()

    # ---- DPO ----
    dpo_rows, dpo_stats = build_dpo(
        feedback=feedback,
        episodes=episodes,
        facts=facts,
        profile=profile,
        min_len=args.min_len,
        memory_top_facts=args.memory_top_facts,
    )
    dpo_path = out_dir / "vv_dpo.jsonl"
    if dpo_rows:
        write_jsonl(dpo_path, dpo_rows)
        print(f"[DPO] 成对偏好 {len(dpo_rows)} 组 -> {rel(dpo_path)}")
        print(f"      可用 👍 {dpo_stats['ups']} 条、👎 {dpo_stats['downs']} 条；"
              f"只有单边反馈的会话 {dpo_stats['one_side_sessions']} 个")
    else:
        print("[DPO] 没有凑出偏好对，未生成 vv_dpo.jsonl（这属于正常情况，不影响 SFT）。")
        print(f"      原因：👍 {dpo_stats['ups']} 条 / 👎 {dpo_stats['downs']} 条，"
              f"找不到对话正文的反馈 {dpo_stats['unresolved']} 条。")
        print("      DPO 需要同一个会话里既有赞、又有踩，且能找回当时的问答内容；")
        print("      继续使用 VV 并按你的真实感受点赞/点踩，数据够了再导出即可。")
    print()

    print("-" * 58)
    if not sft_rows and not dpo_rows:
        print("本次没有导出任何样本（数据还不够）。")
    else:
        print("导出完成。下一步：在有 NVIDIA 显卡的电脑上运行 train/finetune.bat，")
        print("或用 runtime\\python\\python.exe train\\train_lora.py 手动训练。")
        print("训练数据里可能含有你的私人对话，带走 U 盘时请注意保护。")
    print("-" * 58)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n[中断] 已取消。")
        sys.exit(130)
