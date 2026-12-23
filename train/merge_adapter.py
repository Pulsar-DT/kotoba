#!/usr/bin/env python3
"""Merge a saved LoRA adapter/checkpoint into the base model for GGUF export."""
from __future__ import annotations

import argparse
import os
import shutil
from pathlib import Path

os.environ.setdefault("USE_HUB_KERNELS", "NO")
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")

import torch  # noqa: E402
from peft import PeftModel  # noqa: E402
from transformers import AutoModelForCausalLM, AutoTokenizer  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=str(ROOT / "models" / "qwen35-2b-abliterated-bf16"))
    ap.add_argument("--adapter", required=True)
    ap.add_argument("--out", default=str(ROOT / "models" / "kotoba-merged"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tok = AutoTokenizer.from_pretrained(args.base)
    base = AutoModelForCausalLM.from_pretrained(args.base, dtype=torch.bfloat16, device_map="cpu")
    model = PeftModel.from_pretrained(base, args.adapter)
    model = model.merge_and_unload()
    model.config.use_cache = True
    model.save_pretrained(str(out), safe_serialization=True)
    tok.save_pretrained(str(out))
    for extra in ("chat_template.jinja", "preprocessor_config.json", "video_preprocessor_config.json"):
        src = Path(args.base) / extra
        if src.exists() and not (out / extra).exists():
            shutil.copy2(src, out / extra)
    print("merged into", out)


if __name__ == "__main__":
    main()
