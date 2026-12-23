#!/usr/bin/env python3
"""Tokenize multi-language tool-calling trajectories + old non-tool data for Qwen3.5-2B.

Assistant-only loss: labels are set for assistant tool-call XML blocks, final JSON
replies, and their <|im_end|> tokens. Tool outputs, user/system messages, tool
definitions and the prefilled empty think block are context (-100).
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

from transformers import AutoTokenizer

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from prompts import SYSTEM_PROMPT, learner_context_note  # noqa: E402
from server.packs import PackRegistry  # noqa: E402
from server.tools import tools_for_mode  # noqa: E402

HDR = "<|im_start|>assistant\n"
END = "<|im_end|>"


PREFERRED_TOOLS = {
    "chat": ["lookup_word", "add_vocab", "record_vocab_review", "get_due_vocab", "start_drill", "get_learner_profile"],
    "pronunciation": ["repeat_drill_item", "advance_drill_item", "end_drill", "log_error", "get_learner_profile"],
    "reading": ["generate_reading_passage", "highlight_reading_segment", "end_drill", "record_vocab_review"],
    "translation": ["grade_translation", "next_translation_prompt", "end_drill", "record_vocab_review"],
    "vocab_review": ["record_vocab_review", "next_vocab_card", "add_vocab", "end_drill"],
}


def compact_tools(rec: dict, max_tools: int = 4) -> list[dict]:
    """Small-model training uses a compact tool catalog (used tools + a few distractors)
    so sequences fit the 16 GB VRAM budget. The XML/tool_calls format and tool schemas
    are identical to the runtime tools; inference still receives the full catalog."""
    full = list(rec.get("tools") or [])
    by_name = {t.get("function", {}).get("name"): t for t in full}
    used: list[str] = []
    for m in rec.get("messages", []):
        for tc in (m.get("tool_calls") or []):
            name = str((tc.get("function") or {}).get("name") or "")
            if name and name not in used:
                used.append(name)
    pref = PREFERRED_TOOLS.get(rec.get("mode", "chat"), [])
    want = list(used)
    for name in pref:
        if name in by_name and name not in want and len(want) < max_tools:
            want.append(name)
    for t in full:
        name = t.get("function", {}).get("name")
        if name not in want and len(want) < max_tools:
            want.append(name)
    # Preserve the runtime order of whichever subset is included.
    return [t for t in full if t.get("function", {}).get("name") in want]


def _fixed_messages(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages:
        mm = dict(m)
        if mm.get("tool_calls"):
            tcs = []
            for tc in mm["tool_calls"]:
                tc2 = copy.deepcopy(tc)
                fn = tc2.setdefault("function", {})
                a = fn.get("arguments")
                if isinstance(a, str):
                    try:
                        fn["arguments"] = json.loads(a)
                    except Exception:
                        fn["arguments"] = {}
                tcs.append(tc2)
            mm["tool_calls"] = tcs
        out.append(mm)
    return out


def assistant_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    pos = 0
    while True:
        h = text.find(HDR, pos)
        if h < 0:
            break
        cs = h + len(HDR)
        if text.startswith("<think>", cs):
            e = text.find("</think>\n\n", cs)
            if e >= 0:
                cs = e + len("</think>\n\n")
        e = text.find(END, cs)
        se = (e + len(END)) if e >= 0 else len(text)
        spans.append((cs, se))
        pos = se
    return spans


def encode_record(tok, rec: dict, max_len: int, max_tools: int = 4):
    msgs = _fixed_messages(rec["messages"])
    tools = compact_tools(rec, max_tools=max_tools) if max_tools else (rec.get("tools") or [])
    text = tok.apply_chat_template(msgs, tools=tools, tokenize=False, add_generation_prompt=False,
                                   enable_thinking=False)
    spans = assistant_spans(text)
    enc = tok(text, return_offsets_mapping=True, add_special_tokens=False, truncation=False)
    ids = enc["input_ids"]
    if len(ids) > max_len:
        return None, {"reason": "too_long", "len": len(ids)}
    offs = enc["offset_mapping"]
    labels = []
    for tid, (a, b) in zip(ids, offs):
        inside = any(a >= s and b <= e for s, e in spans) and b > a
        labels.append(tid if inside else -100)
    if not any(x != -100 for x in labels):
        return None, {"reason": "no_labels", "len": len(ids)}
    return (ids, labels, len(spans), len(ids)), None


def split_trajectories(records: list[dict], eval_every: int = 6, seed: int = 42) -> tuple[list[dict], list[dict]]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in records:
        groups[f"{r.get('pack', 'ja')}|{r.get('mode', 'chat')}"].append(r)
    train, ev = [], []
    for key in sorted(groups):
        rows = sorted(groups[key], key=lambda r: r.get("id", ""))
        rng = random.Random(seed * 999 + sum(ord(c) for c in key))
        rng.shuffle(rows)
        for i, r in enumerate(rows):
            (ev if i % eval_every == 0 else train).append(r)
    return train, ev


def old_record_to_tool_record(row: dict, idx: int, reg: PackRegistry) -> dict | None:
    msgs = row.get("messages") or []
    if len(msgs) < 2:
        return None
    user = None
    asst = None
    for m in msgs:
        if m.get("role") == "user" and user is None:
            user = str(m.get("content") or "").strip()
        elif m.get("role") == "assistant" and asst is None:
            asst = str(m.get("content") or "").strip()
    if not user or not asst:
        return None
    cat = row.get("category", "chat")
    mode = "pronunciation" if cat == "pron" else "chat"
    levels = ["N5", "N4", "N3"]
    level = levels[idx % len(levels)]
    frag = reg.prompt_fragment_for("en", "ja")
    sysp = SYSTEM_PROMPT + ("\n\n" + frag if frag else "") + learner_context_note(
        level=level, weak_spots=[], due_vocab=[], active_mode=mode,
        source_lang="en", target_lang="ja",
    )
    return {
        "id": f"old_{cat}_{row.get('id', idx)}",
        "pack": "ja",
        "language": "Japanese",
        "source_lang": "en",
        "mode": mode,
        "level": level,
        "has_tool_calls": False,
        "tools": tools_for_mode(mode),
        "messages": [
            {"role": "system", "content": sysp},
            {"role": "user", "content": user},
            {"role": "assistant", "content": asst},
        ],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=str(ROOT / "models" / "qwen35-2b-abliterated-bf16"))
    ap.add_argument("--traj", default=str(ROOT / "data" / "gen" / "multilang_tool_trajectories.jsonl"))
    ap.add_argument("--old-train", default=str(ROOT / "data" / "train.jsonl"))
    ap.add_argument("--old-eval", default=str(ROOT / "data" / "eval.jsonl"))
    ap.add_argument("--out-train", default=str(ROOT / "data" / "tools_train_tok.jsonl"))
    ap.add_argument("--out-eval", default=str(ROOT / "data" / "tools_eval_tok.jsonl"))
    ap.add_argument("--out-raw-eval", default=str(ROOT / "data" / "tools_eval_raw.jsonl"))
    ap.add_argument("--out-raw-train", default=str(ROOT / "data" / "tools_train_raw.jsonl"))
    ap.add_argument("--max-len", type=int, default=3072)
    ap.add_argument("--max-tools", type=int, default=4, help="compact tool catalog size for training (0 = full runtime catalog)")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--old-counts", default="correction_gold:400,dialogue:100,meta:54,pron:26,general_ja:80")
    ap.add_argument("--old-eval-counts", default="correction_gold:60,dialogue:20,meta:4,pron:4,general_ja:8")
    ap.add_argument("--eval-every", type=int, default=6)
    args = ap.parse_args()

    tok = AutoTokenizer.from_pretrained(args.model)
    reg = PackRegistry()
    stats = {"input": Counter(), "skipped": Counter(), "by_pack": Counter(), "by_mode": Counter(),
             "lens": [], "assistant_tokens": 0, "examples": 0}

    traj = []
    if Path(args.traj).exists():
        for line in open(args.traj, encoding="utf-8"):
            if line.strip():
                traj.append(json.loads(line))
    else:
        print("WARNING: no trajectory file at", args.traj)
    traj_train, traj_eval = split_trajectories(traj, args.eval_every, args.seed)
    stats["input"]["traj_total"] = len(traj)
    stats["input"]["traj_train"] = len(traj_train)
    stats["input"]["traj_eval"] = len(traj_eval)

    def sample_old(path: str, counts_s: str) -> list[dict]:
        counts = {p.split(":")[0]: int(p.split(":")[1]) for p in counts_s.split(",") if ":" in p}
        rows_by_cat: dict[str, list[dict]] = defaultdict(list)
        if Path(path).exists():
            for line in open(path, encoding="utf-8"):
                if line.strip():
                    r = json.loads(line)
                    rows_by_cat[r.get("category", "")].append(r)
        out = []
        rng = random.Random(args.seed + len(path))
        for cat, n in counts.items():
            rows = rows_by_cat.get(cat, [])
            rng.shuffle(rows)
            chosen = rows[:n]
            stats["input"][f"old_{cat}_{Path(path).stem}"] = len(chosen)
            for i, r in enumerate(chosen):
                rec = old_record_to_tool_record(r, i, reg)
                if rec:
                    out.append(rec)
        return out

    old_train = sample_old(args.old_train, args.old_counts)
    old_eval = sample_old(args.old_eval, args.old_eval_counts)

    all_specs = [(r, "train") for r in traj_train + old_train] + [(r, "eval") for r in traj_eval + old_eval]
    rng = random.Random(args.seed)
    rng.shuffle(all_specs)
    # Keep eval separate; write both files
    outputs = {"train": [], "eval": []}
    raw_outputs = {"train": [], "eval": []}
    for rec, split in all_specs:
        res, err = encode_record(tok, rec, args.max_len, args.max_tools)
        if res is None:
            stats["skipped"][err["reason"]] += 1
            if err["reason"] == "too_long":
                stats["skipped"].setdefault(f"too_long_{split}", 0)
                stats["skipped"][f"too_long_{split}"] += 1
            continue
        ids, labels, n_spans, length = res
        stats["by_pack"][rec.get("pack", "ja")] += 1
        stats["by_mode"][rec["mode"]] += 1
        stats["lens"].append(length)
        stats["assistant_tokens"] += sum(1 for x in labels if x != -100)
        stats["examples"] += 1
        outputs[split].append({
            "id": rec.get("id", ""),
            "pack": rec.get("pack", "ja"),
            "language": rec.get("language", ""),
            "mode": rec["mode"],
            "level": rec.get("level", ""),
            "has_tool_calls": rec.get("has_tool_calls", False),
            "input_ids": ids,
            "labels": labels,
        })
        raw_outputs[split].append(rec)
    for split, path in (("train", args.out_train), ("eval", args.out_eval)):
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as f:
            for r in outputs[split]:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        stats[f"{split}_written"] = len(outputs[split])
    for split, path in (("train", args.out_raw_train), ("eval", args.out_raw_eval)):
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as f:
            for r in raw_outputs[split]:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    lens = sorted(stats.pop("lens"))
    if lens:
        stats["mean_len"] = round(sum(lens) / len(lens), 1)
        stats["p50"] = lens[len(lens) // 2]
        stats["p95"] = lens[int(len(lens) * 0.95)]
        stats["max"] = lens[-1]
    stats = {k: (dict(v) if isinstance(v, Counter) else v) for k, v in stats.items()}
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    (ROOT / "data" / "tools_token_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
