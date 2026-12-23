#!/usr/bin/env python3
"""QLoRA SFT for Gemma 4 12B (dense, abliterated) on RX 6900 XT (ROCm, 16 GB).

Uses 4-bit NF4 base weights + LoRA adapters on attention/MLP projections and
gradient checkpointing. Data is tokenized separately with train/tokenize_gemma.py
so the assistant-only labels match Gemma's chat template.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import time
from pathlib import Path

os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

import torch  # noqa: E402
from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training  # noqa: E402
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TARGET_MODULES = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]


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
def eval_loss(model, examples: list[dict], max_examples: int = 16) -> float:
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
    ap.add_argument("--model", default="/run/media/infinitek/PenPen/gemma4-12b-base")
    ap.add_argument("--data-dir", default=str(ROOT / "data"))
    ap.add_argument("--train-file", default="gemma12_train_tok.jsonl")
    ap.add_argument("--eval-file", default="gemma12_eval_tok.jsonl")
    ap.add_argument("--output", default=str(ROOT / "models" / "gemma12-lora"))
    ap.add_argument("--epochs", type=int, default=1)
    ap.add_argument("--max-steps", type=int, default=0, help="stop after this many optimizer steps (0 = full epochs)")
    ap.add_argument("--lr", type=float, default=1.0e-4)
    ap.add_argument("--compute-dtype", choices=("bf16", "fp16"), default="bf16")
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--alpha", type=float, default=32.0)
    ap.add_argument("--dropout", type=float, default=0.05)
    ap.add_argument("--micro-batch", type=int, default=1)
    ap.add_argument("--grad-accum", type=int, default=16)
    ap.add_argument("--warmup-steps", type=int, default=15)
    ap.add_argument("--eval-every", type=int, default=50)
    ap.add_argument("--save-every", type=int, default=100)
    ap.add_argument("--log-every", type=int, default=10)
    ap.add_argument("--max-train", type=int, default=0, help="limit training examples (for quick smoke runs)")
    ap.add_argument("--max-eval-examples", type=int, default=16)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--resume-from", default="")
    ap.add_argument("--smoke", action="store_true", help="load + one forward/backward, then exit")
    ap.add_argument("--log-name", default="train_gemma12_log.jsonl")
    args = ap.parse_args()

    torch.manual_seed(args.seed)
    random.seed(args.seed)
    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)
    (ROOT / "logs").mkdir(exist_ok=True)
    log_path = ROOT / "logs" / args.log_name
    if log_path.exists() and not args.smoke:
        log_path = ROOT / "logs" / f"train_gemma12_{int(time.time())}.jsonl"

    train = load_jsonl(str(Path(args.data_dir) / args.train_file))
    ev = load_jsonl(str(Path(args.data_dir) / args.eval_file))
    random.Random(args.seed).shuffle(train)
    if args.max_train:
        train = train[: args.max_train]
    print(f"train={len(train)} eval={len(ev)} max_len={max(len(x['input_ids']) for x in train)}", flush=True)

    tok = AutoTokenizer.from_pretrained(args.model)
    compute_dtype = torch.float16 if args.compute_dtype == "fp16" else torch.bfloat16
    bnb = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=compute_dtype,
        bnb_4bit_use_double_quant=True,
    )
    t0 = time.time()
    model = AutoModelForCausalLM.from_pretrained(
        args.model,
        quantization_config=bnb,
        dtype=compute_dtype,
        device_map={"": 0},
        low_cpu_mem_usage=True,
        attn_implementation="sdpa",
    )
    print(f"loaded in {time.time() - t0:.1f}s class={model.__class__.__name__} "
          f"vram_alloc={torch.cuda.memory_allocated()/1e9:.2f}GB", flush=True)
    model.config.use_cache = False
    if hasattr(model.config, "text_config"):
        model.config.text_config.use_cache = False
    model = prepare_model_for_kbit_training(
        model, use_gradient_checkpointing=True,
        gradient_checkpointing_kwargs={"use_reentrant": False},
    )

    if args.resume_from:
        from peft import PeftModel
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
    print(f"trainable={n_trainable:,} ({100 * n_trainable / n_total:.3f}%) total={n_total:,} "
          f"vram_alloc={torch.cuda.memory_allocated()/1e9:.2f}GB", flush=True)

    if args.smoke:
        model.train()
        longest = max(train[: max(args.max_train, 1)], key=lambda x: len(x["input_ids"]))
        ids = torch.tensor([longest["input_ids"]], dtype=torch.long, device="cuda")
        labels = torch.tensor([longest["labels"]], dtype=torch.long, device="cuda")
        torch.cuda.reset_peak_memory_stats()
        scaler = torch.amp.GradScaler("cuda", enabled=args.compute_dtype == "fp16")
        t = time.time()
        out = model(input_ids=ids, labels=labels, use_cache=False)
        loss = out.loss
        scaler.scale(loss).backward()
        dt = time.time() - t
        grads_ok = all(torch.isfinite(p.grad).all().item() for p in trainable if p.grad is not None)
        print(json.dumps({
            "event": "smoke", "compute_dtype": args.compute_dtype,
            "seq_len": len(longest["input_ids"]), "loss": float(loss.detach().cpu()),
            "loss_finite": bool(torch.isfinite(loss).item()), "grads_finite": grads_ok,
            "sec_forward_backward": round(dt, 2),
            "vram_peak_alloc_gb": round(torch.cuda.max_memory_allocated() / 1e9, 2),
            "vram_peak_reserved_gb": round(torch.cuda.max_memory_reserved() / 1e9, 2),
        }), flush=True)
        return

    optimizer = torch.optim.AdamW(trainable, lr=args.lr, betas=(0.9, 0.95), weight_decay=0.01, eps=1e-8)
    scaler = torch.amp.GradScaler("cuda", enabled=args.compute_dtype == "fp16")
    steps_per_epoch = max(1, len(train) // (args.micro_batch * args.grad_accum))
    total_steps = steps_per_epoch * args.epochs
    if args.max_steps:
        total_steps = min(total_steps, args.max_steps)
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
            scaler.scale(loss / args.grad_accum).backward()
            acc += float(loss.detach().cpu())
            micro += 1
            tokens_seen += len(ex["input_ids"])
            del out, loss, ids, labels
            if micro % args.grad_accum != 0:
                continue
            lr = lr_at(step, total_steps, args.warmup_steps, args.lr)
            for g in optimizer.param_groups:
                g["lr"] = lr
            scaler.unscale_(optimizer)
            torch.nn.utils.clip_grad_norm_(trainable, 1.0)
            scaler.step(optimizer)
            scaler.update()
            optimizer.zero_grad(set_to_none=True)
            step += 1
            if step % args.log_every == 0 or step == 1:
                dt = max(time.time() - t_log, 1e-6)
                log(log_path, {"event": "step", "step": step, "epoch": epoch + 1,
                               "loss": round(acc / args.grad_accum, 4), "lr": lr,
                               "sec_per_step": round(dt / max(1, args.log_every if step > 1 else 1), 2),
                               "tok_per_s": int(tokens_seen / max(time.time() - t_start, 1e-6)),
                               "elapsed_min": round((time.time() - t_start) / 60, 1),
                               "vram_gb": round(torch.cuda.max_memory_allocated() / 1e9, 2)})
                t_log = time.time()
                tokens_seen = 0
            acc = 0.0
            if ev and step % args.eval_every == 0:
                el = eval_loss(model, ev, args.max_eval_examples)
                log(log_path, {"event": "eval", "step": step, "eval_loss": round(el, 4),
                               "best": round(min(best_eval, el), 4),
                               "elapsed_min": round((time.time() - t_start) / 60, 1)})
                if el < best_eval:
                    best_eval = el
                    model.save_pretrained(str(out_dir / "best"))
            if step % args.save_every == 0 and not args.max_steps:
                model.save_pretrained(str(out_dir / f"checkpoint-{step}"))
        epoch += 1

    model.save_pretrained(str(out_dir / "final"))
    (out_dir / "final" / "training_summary.json").write_text(json.dumps({
        "steps": step, "epochs_requested": args.epochs, "best_eval": best_eval,
        "minutes": round((time.time() - t_start) / 60, 1), "args": vars(args),
    }, indent=1))
    log(log_path, {"event": "done", "steps": step, "minutes": round((time.time() - t_start) / 60, 1),
                   "best_eval": best_eval})


if __name__ == "__main__":
    main()
