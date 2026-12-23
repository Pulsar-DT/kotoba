#!/usr/bin/env python3
"""Tokenize train/eval JSONL for Gemma 4 with assistant-only loss.

Gemma's chat template has no `{% generation %}` block, so assistant spans are
located from the rendered `<|turn>model\\n ... <turn|>` markers. Long
multi-turn examples drop their oldest turns first.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from transformers import AutoTokenizer

ROOT = Path(__file__).resolve().parent.parent
ASSIST_HEADER = "<|turn>model\n"
END_TOKEN = "<turn|>"


def assistant_spans(text: str, messages: list[dict]) -> list[tuple[int, int]]:
    spans = []
    cursor = 0
    for m in messages:
        if m["role"] != "assistant":
            continue
        header = text.find(ASSIST_HEADER, cursor)
        if header < 0:
            raise ValueError("assistant header not found")
        after = header + len(ASSIST_HEADER)
        content = m["content"]
        cstart = text.find(content, after)
        if cstart < 0:
            raise ValueError("assistant content not found")
        cend = cstart + len(content)
        endtok = text.find(END_TOKEN, cend)
        span_end = (endtok + len(END_TOKEN)) if endtok >= 0 else cend
        spans.append((cstart, span_end))
        cursor = span_end
    return spans


def encode_full(tok, messages, max_len: int):
    msgs = list(messages)
    dropped = 0
    while True:
        text = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=False)
        spans = assistant_spans(text, msgs)
        enc = tok(text, return_offsets_mapping=True, add_special_tokens=False, truncation=False)
        ids = enc["input_ids"]
        offs = enc["offset_mapping"]
        if len(ids) <= max_len:
            labels = []
            for tid, (a, b) in zip(ids, offs):
                inside = any(a >= s and b <= e for s, e in spans) and b > a
                labels.append(tid if inside else -100)
            return ids, labels, dropped
        if len(msgs) > 3 and msgs[1]["role"] == "user":
            cut = 2
            while cut < len(msgs) - 1 and msgs[cut]["role"] != "user":
                cut += 1
            if cut < len(msgs) - 2:
                msgs = [msgs[0]] + msgs[cut:]
                dropped += 1
                continue
        return None


def process(src: Path, dst: Path, tok, max_len: int):
    stats = {"total": 0, "kept": 0, "too_long": 0, "dropped_turns": 0, "lens": [], "assistant_tokens": 0}
    cat_lens = {}
    with open(src, encoding="utf-8") as f, open(dst, "w", encoding="utf-8") as out:
        for line in f:
            r = json.loads(line)
            stats["total"] += 1
            res = encode_full(tok, r["messages"], max_len)
            if res is None:
                stats["too_long"] += 1
                continue
            ids, labels, dropped = res
            n_assist = sum(1 for x in labels if x != -100)
            if n_assist == 0:
                continue
            stats["kept"] += 1
            stats["dropped_turns"] += dropped
            stats["lens"].append(len(ids))
            stats["assistant_tokens"] += n_assist
            cat_lens.setdefault(r["category"], []).append(len(ids))
            out.write(json.dumps({"id": r["id"], "category": r["category"], "input_ids": ids, "labels": labels},
                                 ensure_ascii=False) + "\n")
    lens = sorted(stats["lens"])
    if lens:
        stats["mean_len"] = round(sum(lens) / len(lens), 1)
        stats["p50"] = lens[len(lens) // 2]
        stats["p95"] = lens[int(len(lens) * 0.95)]
        stats["max"] = lens[-1]
    stats["by_category_mean_len"] = {k: round(sum(v) / len(v), 1) for k, v in cat_lens.items()}
    del stats["lens"]
    return stats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--max-len", type=int, default=864)
    ap.add_argument("--data-dir", default=str(ROOT / "data"))
    ap.add_argument("--prefix", default="gemma12_")
    args = ap.parse_args()
    tok = AutoTokenizer.from_pretrained(args.model)
    data = Path(args.data_dir)
    all_stats = {}
    for split in ("train", "eval"):
        src = data / f"{split}.jsonl"
        if not src.exists():
            print("missing", src)
            continue
        st = process(src, data / f"{args.prefix}{split}_tok.jsonl", tok, args.max_len)
        all_stats[split] = st
        print(split, json.dumps(st, indent=1))
    (data / f"{args.prefix}token_stats.json").write_text(json.dumps(all_stats, indent=1))


if __name__ == "__main__":
    main()
