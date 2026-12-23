#!/usr/bin/env python3
"""LoRA SFT for Kotoba (Qwen3.5-2B abliterated) on RX 6900 XT (ROCm).

Why a custom loop: the model has a 248k vocabulary and hybrid linear attention,
so a plain batch-1 loop with gradient checkpointing is the memory-safe option on
16 GB VRAM. Everything is logged to JSONL so runs are easy to compare.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import time
from pathlib import Path

os.environ.setdefault("USE_HUB_KERNELS", "NO")
os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

import torch  # noqa: E402
from peft import LoraConfig, PeftModel, get_peft_model  # noqa: E402
from transformers import AutoModelForCausalLM, AutoTokenizer  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TARGET_MODULES = [
    "q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj",
    "in_proj_qkv", "in_proj_z", "in_proj_b", "in_proj_a", "out_proj",
]


def load_jsonl(path: str) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                r = json.loads(line)
                if r.get("input_ids") and r.get("labels"):
                    rows.append(r)
    return rows


def log(path: Path, obj: dict):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj) + "\n")
    print(json.dumps(obj), flush=True)


def lr_at(step: int, total: int, warmup: int, peak: float, floor_ratio: float = 0.08) -> float:
    if step < warmup:
        return peak * (step + 1) / max(warmup, 1)
    prog = min(1.0, (step - warmup) / max(1, total - warmup))
    return peak * (floor_ratio + (1 - floor_ratio) * 0.5 * (1 + math.cos(math.pi * prog)))


@torch.no_grad()
def eval_loss(model, examples: list[dict], max_examples: int = 24) -> float:
    model.eval()
    losses = []
    for ex in examples[:max_examples]:
        ids = torch.tensor([ex["input_ids"]], dtype=torch.long, device="cuda")
        labels = torch.tensor([ex["labels"]], dtype=torch.long, device="cuda")
        out = model(input_ids=ids, labels=labels, use_cache=False)
        losses.append(float(out.loss.detach().cpu()))
        del out, ids, labels
    model.train()
    return sum(losses) / max(len(losses), 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=str(ROOT / "models" / "qwen35-2b-abliterated-bf16"))
    ap.add_argument("--data-dir", default=str(ROOT / "data"))
    ap.add_argument("--train-file", default="train_tok.jsonl")
    ap.add_argument("--eval-file", default="eval_tok.jsonl")
    ap.add_argument("--log-name", default="train_log.jsonl")
    ap.add_argument("--output", default=str(ROOT / "models" / "kotoba-lora"))
    ap.add_argument("--merged", default=str(ROOT / "models" / "kotoba-merged"))
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--max-steps", type=int, default=0, help="stop after this many optimizer steps (0 = full epochs)")
    ap.add_argument("--lr", type=float, default=1.5e-4)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--alpha", type=float, default=32.0)
    ap.add_argument("--dropout", type=float, default=0.05)
    ap.add_argument("--micro-batch", type=int, default=1)
    ap.add_argument("--grad-accum", type=int, default=16)
    ap.add_argument("--warmup-steps", type=int, default=20)
    ap.add_argument("--eval-every", type=int, default=50)
    ap.add_argument("--save-every", type=int, default=100)
    ap.add_argument("--log-every", type=int, default=10)
    ap.add_argument("--max-train", type=int, default=0, help="limit training examples (for quick smoke runs)")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--resume-from", default="")
    ap.add_argument("--no-merge", action="store_true")
    args = ap.parse_args()

    torch.manual_seed(args.seed)
    random.seed(args.seed)
    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)
    (ROOT / "logs").mkdir(exist_ok=True)
    log_path = ROOT / "logs" / args.log_name

    train = load_jsonl(str(Path(args.data_dir) / args.train_file))
    ev = load_jsonl(str(Path(args.data_dir) / args.eval_file))
    random.Random(args.seed).shuffle(train)
    if args.max_train:
        train = train[: args.max_train]
    print(f"train={len(train)} eval={len(ev)} max_len={max(len(x['input_ids']) for x in train)}", flush=True)

    tok = AutoTokenizer.from_pretrained(args.model)
    model = AutoModelForCausalLM.from_pretrained(args.model, dtype=torch.bfloat16, device_map="cuda")
    model.config.use_cache = False
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})

    if args.resume_from:
        model = PeftModel.from_pretrained(model, args.resume_from, is_trainable=True)
    else:
        cfg = LoraConfig(
            r=args.rank, lora_alpha=args.alpha, lora_dropout=args.dropout, bias="none",
            task_type="CAUSAL_LM", target_modules=TARGET_MODULES,
        )
        model = get_peft_model(model, cfg)
    trainable = [p for p in model.parameters() if p.requires_grad]
    n_trainable = sum(p.numel() for p in trainable)
    n_total = sum(p.numel() for p in model.parameters())
    print(f"trainable={n_trainable:,} ({100 * n_trainable / n_total:.2f}%) total={n_total:,}", flush=True)

    optimizer = torch.optim.AdamW(trainable, lr=args.lr, betas=(0.9, 0.95), weight_decay=0.01, eps=1e-8)
    steps_per_epoch = max(1, len(train) // (args.micro_batch * args.grad_accum))
    total_steps = steps_per_epoch * args.epochs
    if args.max_steps:
        total_steps = min(total_steps, args.max_steps)
    if log_path.exists():
        log_path = ROOT / "logs" / f"{Path(args.log_name).stem}_{int(time.time())}.jsonl"

    log(log_path, {"event": "start", "train": len(train), "eval": len(ev), "epochs": args.epochs,
                   "steps_per_epoch": steps_per_epoch, "total_steps": total_steps, "lr": args.lr,
                   "grad_accum": args.grad_accum, "micro_batch": args.micro_batch, "rank": args.rank,
                   "trainable": n_trainable, "trainable_pct": round(100 * n_trainable / n_total, 3),
                   "args": vars(args)})

    model.train()
    step = 0
    micro = 0
    acc = 0.0
    best_eval = 1e9
    epoch = 0
    t_start = time.time()
    t_log = time.time()
    tokens_seen = 0
    while epoch < args.epochs and step < total_steps:
        random.Random(args.seed + epoch).shuffle(train)
        for ex in train:
            if step >= total_steps:
                break
            ids = torch.tensor([ex["input_ids"]], dtype=torch.long, device="cuda")
            labels = torch.tensor([ex["labels"]], dtype=torch.long, device="cuda")
            out = model(input_ids=ids, labels=labels, use_cache=False)
            loss = out.loss
            (loss / args.grad_accum).backward()
            acc += float(loss.detach().cpu())
            micro += 1
            tokens_seen += len(ex["input_ids"])
            del out, loss, ids, labels
            if micro % args.grad_accum != 0:
                continue
            # optimizer step
            lr = lr_at(step, total_steps, args.warmup_steps, args.lr)
            for g in optimizer.param_groups:
                g["lr"] = lr
            torch.nn.utils.clip_grad_norm_(trainable, 1.0)
            optimizer.step()
            optimizer.zero_grad(set_to_none=True)
            step += 1
            if step % args.log_every == 0 or step == 1:
                dt = max(time.time() - t_log, 1e-6)
                log(log_path, {"event": "step", "step": step, "epoch": epoch + 1, "loss": round(acc / args.grad_accum, 4),
                               "lr": lr, "sec_per_step": round(dt / max(1, args.log_every if step > 1 else 1), 2),
                               "tok_per_s": int(tokens_seen / max(time.time() - t_start, 1e-6)),
                               "elapsed_min": round((time.time() - t_start) / 60, 1),
                               "vram_gb": round(torch.cuda.max_memory_allocated() / 1e9, 2)})
                t_log = time.time()
                tokens_seen = 0
            acc = 0.0
            if ev and step % args.eval_every == 0:
                el = eval_loss(model, ev)
                log(log_path, {"event": "eval", "step": step, "eval_loss": round(el, 4), "best": round(min(best_eval, el), 4),
                               "elapsed_min": round((time.time() - t_start) / 60, 1)})
                if el < best_eval:
                    best_eval = el
                    best_dir = out_dir / "best"
                    model.save_pretrained(str(best_dir))
            if step % args.save_every == 0 and not args.max_steps:
                model.save_pretrained(str(out_dir / f"checkpoint-{step}"))
        epoch += 1

    # final save
    model.save_pretrained(str(out_dir / "final"))
    (out_dir / "final" / "training_summary.json").write_text(json.dumps({
        "steps": step, "epochs_requested": args.epochs, "best_eval": best_eval,
        "minutes": round((time.time() - t_start) / 60, 1), "args": vars(args),
    }, indent=1))
    log(log_path, {"event": "done", "steps": step, "minutes": round((time.time() - t_start) / 60, 1),
                   "best_eval": best_eval})
    if args.no_merge:
        return

    # merge adapter into the base and save a standalone HF checkpoint for GGUF conversion
    merged_dir = Path(args.merged)
    merged_dir.mkdir(parents=True, exist_ok=True)
    model = model.merge_and_unload()
    model.config.use_cache = True
    model.save_pretrained(str(merged_dir), safe_serialization=True)
    tok.save_pretrained(str(merged_dir))
    log(log_path, {"event": "merged", "path": str(merged_dir)})


if __name__ == "__main__":
    main()
