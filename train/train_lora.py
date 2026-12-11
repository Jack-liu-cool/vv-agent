#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""VV · Qwen2.5-1.5B-Instruct LoRA 微调脚本。

在另一台有 NVIDIA 显卡的电脑上运行（8 GB 显存即可）。本脚本不负责下载模型，
``--base-model`` 既可以给 Hugging Face / ModelScope 的模型名，也可以给本地目录。

用法（在 VV-USB 根目录执行）::

    python train\\train_lora.py                      # 全部用默认值
    python train\\train_lora.py --base-model Qwen/Qwen2.5-1.5B-Instruct --4bit
    python train\\train_lora.py --data train\\data\\vv_sft.jsonl --output train\\out\\vv-lora

训练结束后会把 LoRA adapter 与 tokenizer 保存在 ``train/out/vv-lora/``，
下一步可以用 llama.cpp 的 ``convert_lora_to_gguf.py`` 转成 GGUF（见
``train/convert_lora_to_gguf.md``），或直接合并进主模型。

依赖：torch、transformers>=4.45、peft、datasets、accelerate（4bit 需要 bitsandbytes）。
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # VV-USB/
DEFAULT_DATA = ROOT / "train" / "data" / "vv_sft.jsonl"
DEFAULT_OUTPUT = ROOT / "train" / "out" / "vv-lora"

SPECIAL_TOKENS = {
    "system": "",
    "user": "user",
    "assistant": "assistant",
}


def setup_stdout() -> None:
    """避免在 GBK 控制台里打印中文时抛 UnicodeEncodeError。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def rel(path: Path) -> str:
    try:
        return Path(path).resolve().relative_to(ROOT).as_posix()
    except Exception:
        return str(path)


def resolve(value: str) -> Path:
    path = Path(value).expanduser()
    if path.is_absolute():
        return path
    return (ROOT / path).resolve()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="VV LoRA 微调（Qwen2.5-1.5B-Instruct，transformers + peft）。",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--base-model", default="Qwen/Qwen2.5-1.5B-Instruct",
                        help="基础模型：HF/ModelScope 模型名，或本地目录（HF 格式）")
    parser.add_argument("--data", default=str(DEFAULT_DATA),
                        help="SFT 数据 jsonl（由 train/export_dataset.py 生成）")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT),
                        help="LoRA adapter 输出目录")
    parser.add_argument("--epochs", type=float, default=3.0, help="训练轮数")
    parser.add_argument("--lr", type=float, default=2e-4, help="学习率")
    parser.add_argument("--lora-r", type=int, default=16, help="LoRA rank")
    parser.add_argument("--lora-alpha", type=int, default=32, help="LoRA alpha")
    parser.add_argument("--lora-dropout", type=float, default=0.05, help="LoRA dropout")
    parser.add_argument("--max-seq-len", type=int, default=1024,
                        help="单条样本最大 token 数（超出会被截断）")
    parser.add_argument("--batch-size", type=int, default=1,
                        help="每张显卡的 batch size（显存不够就保持 1）")
    parser.add_argument("--grad-accum", type=int, default=8, help="梯度累积步数")
    parser.add_argument("--bf16", action="store_true",
                        help="强制使用 bfloat16（Ampere 及更新显卡推荐）")
    parser.add_argument("--fp16", action="store_true",
                        help="强制使用 float16（不支持 bf16 的旧显卡）")
    parser.add_argument("--4bit", dest="use_4bit", action="store_true",
                        help="用 bitsandbytes 做 4bit 量化训练（8GB 显存推荐）")
    parser.add_argument("--gradient-checkpointing", dest="gradient_checkpointing",
                        action="store_true", default=True,
                        help="开启梯度检查点省显存（默认开启）")
    parser.add_argument("--no-gradient-checkpointing", dest="gradient_checkpointing",
                        action="store_false", help="关闭梯度检查点（显存充足、想更快时）")
    parser.add_argument("--seed", type=int, default=42, help="随机种子")
    parser.add_argument("--logging-steps", type=int, default=10, help="每多少步打印一次 loss")
    return parser


def load_records(path: Path):
    """读取 SFT jsonl，返回 [{"messages": [...]}, ...]。"""
    records = []
    bad = 0
    with path.open("r", encoding="utf-8-sig", errors="replace") as fh:
        for lineno, raw in enumerate(fh, 1):
            line = raw.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                bad += 1
                if bad <= 5:
                    print(f"[警告] {rel(path)} 第 {lineno} 行不是合法 JSON，已跳过。")
                continue
            messages = obj.get("messages") if isinstance(obj, dict) else None
            if not isinstance(messages, list) or not messages:
                bad += 1
                continue
            cleaned = []
            for msg in messages:
                if not isinstance(msg, dict):
                    continue
                role = str(msg.get("role", "")).strip()
                content = msg.get("content")
                if role not in ("system", "user", "assistant"):
                    continue
                if not isinstance(content, str) or not content.strip():
                    continue
                cleaned.append({"role": role, "content": content.strip()})
            roles = {m["role"] for m in cleaned}
            if "user" not in roles or "assistant" not in roles:
                bad += 1
                continue
            records.append({"messages": cleaned})
    if bad:
        print(f"[警告] 共跳过 {bad} 条无法使用的样本（缺少 messages / 缺少 user / 缺少 assistant）。")
    return records


def render_fallback_chat(messages) -> str:
    """模型没有内置 chat template 时的简易 ChatML 回退模板。"""
    parts = []
    for msg in messages:
        parts.append(f"<|im_start|>{msg['role']}\n{msg['content']}<|im_end|>\n")
    parts.append("<|im_start|>assistant\n")
    return "".join(parts)


def main(argv=None) -> int:
    setup_stdout()
    args = build_arg_parser().parse_args(argv)

    try:
        import torch
        from datasets import Dataset
        from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
        from transformers import (
            AutoModelForCausalLM,
            AutoTokenizer,
            DataCollatorForSeq2Seq,
            Trainer,
            TrainingArguments,
        )
    except ImportError as exc:
        print("=" * 62)
        print("[错误] 缺少训练依赖，无法继续。")
        print(f"       具体缺少：{exc}")
        print("       请先安装（在 VV-USB 根目录）：")
        print("         python -m venv .venv")
        print("         .venv\\Scripts\\activate")
        print("         pip install torch --index-url https://download.pytorch.org/whl/cu121")
        print("         pip install -r train\\requirements.txt")
        print("      或者直接运行 train\\finetune.bat（会自动完成上面几步）。")
        print("=" * 62)
        return 1

    data_path = resolve(args.data)
    output_dir = resolve(args.output)

    # 本地目录（HF 格式）优先；否则当作模型名交给 transformers 处理
    base_model = args.base_model
    local_model = resolve(args.base_model) if not Path(args.base_model).is_absolute() else Path(args.base_model)
    if local_model.is_dir():
        base_model = str(local_model)
        print(f"基础模型：本地目录 {rel(local_model)}")
    else:
        print(f"基础模型：{base_model}（将从 ModelScope / Hugging Face 下载或缓存读取）")

    print(f"训练数据：{rel(data_path)}")
    print(f"输出目录：{rel(output_dir)}")
    print()

    if not data_path.exists():
        print(f"[错误] 训练数据不存在：{rel(data_path)}")
        print("       请先运行：python train\\export_dataset.py 导出数据；")
        print("       或者用 --data 指定你自己准备的 jsonl（messages 格式）。")
        return 1

    records = load_records(data_path)
    if not records:
        print(f"[错误] {rel(data_path)} 里没有可用的训练样本。")
        print("       先和 VV 多聊一些，再运行 python train\\export_dataset.py。")
        return 1
    print(f"读入 {len(records)} 条 SFT 样本。")

    cuda = torch.cuda.is_available()
    if cuda:
        device_name = torch.cuda.get_device_name(0)
        total_gb = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)
        print(f"显卡：{device_name}（{total_gb:.1f} GB 显存）")
    else:
        print("=" * 62)
        print("[警告] 没有检测到可用的 NVIDIA GPU（CUDA），将在 CPU 上训练。")
        print("       CPU 训练 1.5B 模型非常慢（可能几小时到几天），仅供调试流程。")
        print("       建议把 VV-USB 复制到一台有 NVIDIA 显卡的电脑上再训练。")
        print("=" * 62)

    if args.bf16 and args.fp16:
        print("[错误] --bf16 和 --fp16 不能同时指定。")
        return 1

    # ---------- 精度选择 ----------
    bf16 = bool(args.bf16)
    fp16 = bool(args.fp16)
    if not cuda:
        if bf16 or fp16:
            print("[提示] CPU 上不支持 fp16/bf16，已自动改用 float32。")
        bf16 = fp16 = False
    elif not bf16 and not fp16:
        if torch.cuda.is_bf16_supported():
            bf16 = True
            print("[精度] 自动选择 bfloat16。")
        else:
            fp16 = True
            print("[精度] 自动选择 float16（你的显卡不支持 bf16）。")
    print(f"[精度] bf16={bf16} fp16={fp16}")

    # ---------- 4bit 量化 ----------
    model_kwargs = {}
    if args.use_4bit:
        if not cuda:
            print("[错误] --4bit 需要 NVIDIA GPU（bitsandbytes 的 4bit 只能在 CUDA 上跑）。")
            print("       如果只有 CPU，请去掉 --4bit 再试（会很慢）。")
            return 1
        try:
            import bitsandbytes  # noqa: F401
        except ImportError:
            print("[错误] 指定了 --4bit，但没有安装 bitsandbytes。")
            print("       pip install bitsandbytes")
            return 1
        from transformers import BitsAndBytesConfig

        compute_dtype = torch.bfloat16 if bf16 else torch.float16
        model_kwargs["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=compute_dtype,
            bnb_4bit_use_double_quant=True,
        )
        model_kwargs["device_map"] = "auto"
        print("[模式] 4bit 量化训练（QLoRA，nf4）。")
    else:
        dtype = torch.bfloat16 if bf16 else (torch.float16 if fp16 else torch.float32)
        model_kwargs["torch_dtype"] = dtype
        if cuda:
            model_kwargs["device_map"] = "auto"
        print(f"[模式] 普通 LoRA（权重类型 {dtype}）。")

    # ---------- 加载 tokenizer / 模型 ----------
    try:
        tokenizer = AutoTokenizer.from_pretrained(base_model, use_fast=True)
    except Exception as exc:
        print(f"[错误] 加载 tokenizer 失败：{exc}")
        print("       检查 --base-model 是否正确；国内网络建议先从 ModelScope 下载到本地目录，")
        print("       再用 --base-model 指向该目录（见 train/convert_lora_to_gguf.md）。")
        return 1

    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    tokenizer.padding_side = "right"
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token_id = tokenizer.eos_token_id

    has_chat_template = bool(getattr(tokenizer, "chat_template", None))
    if not has_chat_template:
        print("[提示] 该模型没有内置 chat template，使用简易 ChatML 回退模板。")

    try:
        model = AutoModelForCausalLM.from_pretrained(base_model, **model_kwargs)
    except Exception as exc:
        print(f"[错误] 加载基础模型失败：{exc}")
        print("       显存不够时加 --4bit，或换更小的 --max-seq-len / --batch-size。")
        return 1

    model.config.use_cache = False
    if args.use_4bit:
        model = prepare_model_for_kbit_training(
            model, use_gradient_checkpointing=args.gradient_checkpointing
        )
    if args.gradient_checkpointing:
        if not args.use_4bit:
            model.gradient_checkpointing_enable()
        # PEFT + 梯度检查点必须让输入参与求导，否则 LoRA 梯度会是 None
        if hasattr(model, "enable_input_require_grads"):
            model.enable_input_require_grads()

    # ---------- 数据 tokenize ----------
    truncated = {"count": 0}

    def encode(example):
        messages = example["messages"]
        if has_chat_template:
            text = tokenizer.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=False
            )
        else:
            text = render_fallback_chat(messages)
        encoded = tokenizer(
            text,
            truncation=False,
            padding=False,
            add_special_tokens=False,
        )
        input_ids = encoded["input_ids"]
        attention_mask = encoded["attention_mask"]
        if len(input_ids) > args.max_seq_len:
            truncated["count"] += 1
            # 从左侧截断：保住结尾的 assistant 回答（训练信号主要来自回答）。
            # padding 部分由 collator 统一置为 -100。
            input_ids = input_ids[-args.max_seq_len:]
            attention_mask = attention_mask[-args.max_seq_len:]
        return {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
            "labels": list(input_ids),
        }

    dataset = Dataset.from_list(records)
    tokenized = dataset.map(
        encode,
        remove_columns=dataset.column_names,
        desc="tokenizing",
    )
    if truncated["count"]:
        print(f"[提示] {truncated['count']} 条样本超过 {args.max_seq_len} tokens，"
              f"已从左侧截断（保留回答结尾）。")
        print("       如果回答被截掉了一部分，把 --max-seq-len 调大（如 1536），")
        print("       或把 memory/profile.md 改短一点，给对话留出空间。")
    before = len(tokenized)
    tokenized = tokenized.filter(lambda row: len(row["input_ids"]) > 1)
    if len(tokenized) != before:
        print(f"[提示] 有 {before - len(tokenized)} 条样本 tokenize 后为空，已丢弃。")
    if len(tokenized) == 0:
        print("[错误] tokenize 后没有可用样本，请检查数据和 --max-seq-len。")
        return 1
    print(f"tokenize 完成：{len(tokenized)} 条样本。")
    print()

    # ---------- LoRA ----------
    lora_config = LoraConfig(
        r=args.lora_r,
        lora_alpha=args.lora_alpha,
        lora_dropout=args.lora_dropout,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=[
            "q_proj", "k_proj", "v_proj", "o_proj",
            "gate_proj", "up_proj", "down_proj",
        ],
    )
    model = get_peft_model(model, lora_config)
    model.print_trainable_parameters()

    collator = DataCollatorForSeq2Seq(
        tokenizer=tokenizer,
        padding=True,
        label_pad_token_id=-100,  # padding 的 label 一律 -100，不参与 loss
    )

    training_args = TrainingArguments(
        output_dir=str(output_dir),
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch_size,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.lr,
        lr_scheduler_type="cosine",
        warmup_ratio=0.03,
        logging_steps=max(1, args.logging_steps),
        save_strategy="epoch",
        save_total_limit=2,
        bf16=bf16,
        fp16=fp16,
        optim="paged_adamw_8bit" if args.use_4bit else "adamw_torch",
        report_to="none",
        remove_unused_columns=False,
        dataloader_pin_memory=False,
        seed=args.seed,
        data_seed=args.seed,
    )

    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=tokenized,
        data_collator=collator,
    )

    print("=" * 62)
    print(f"开始训练：{args.epochs} 轮，学习率 {args.lr}，"
          f"batch {args.batch_size} × 累积 {args.grad_accum}，"
          f"最大长度 {args.max_seq_len}。")
    print("=" * 62)
    try:
        trainer.train()
    except KeyboardInterrupt:
        print("\n[中断] 训练被手动取消。如果之前保存过 checkpoint，可在输出目录里找到。")
        return 130
    except Exception as exc:
        print(f"\n[错误] 训练失败：{exc}")
        print("       常见原因：显存不足（加 --4bit 或减小 --max-seq-len / --batch-size）、")
        print("       torch 与 CUDA 版本不匹配、磁盘空间不足。")
        traceback.print_exc()
        return 1

    # ---------- 保存 ----------
    output_dir.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(str(output_dir))
    tokenizer.save_pretrained(str(output_dir))

    info = {
        "base_model": base_model,
        "train_data": rel(data_path),
        "num_samples": len(tokenized),
        "epochs": args.epochs,
        "learning_rate": args.lr,
        "lora_r": args.lora_r,
        "lora_alpha": args.lora_alpha,
        "lora_dropout": args.lora_dropout,
        "max_seq_len": args.max_seq_len,
        "batch_size": args.batch_size,
        "grad_accum": args.grad_accum,
        "bf16": bf16,
        "fp16": fp16,
        "use_4bit": args.use_4bit,
        "target_modules": lora_config.target_modules,
        "seed": args.seed,
    }
    try:
        (output_dir / "training_info.json").write_text(
            json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except OSError as exc:
        print(f"[警告] 写入 training_info.json 失败：{exc}")

    print()
    print("=" * 62)
    print("训练结束，LoRA adapter 已保存：")
    print(f"  {rel(output_dir)}/adapter_model.safetensors")
    print(f"  {rel(output_dir)}/adapter_config.json")
    print(f"  {rel(output_dir)}/tokenizer.json 等")
    print()
    print("下一步：转 GGUF LoRA 或合并")
    print("  1) 转成 GGUF LoRA（推荐，体积小、可回滚）：")
    print("     参考 train/convert_lora_to_gguf.md，")
    print("     用 llama.cpp 的 convert_lora_to_gguf.py --outtype q8_0 生成 gguf，")
    print("     放进 models/ 并在 config.json 的 \"lora\" 字段填相对路径。")
    print("  2) 合并进主模型（生成一个新的完整 HF 模型，再转 GGUF）：")
    print("     python -m peft merge_and_unload 或参考 convert_lora_to_gguf.md 的合并路线。")
    print()
    print("回滚：训练前先备份旧的 adapter 目录（改名即可），出问题就换回来。")
    print("=" * 62)
    return 0


if __name__ == "__main__":
    sys.exit(main())
