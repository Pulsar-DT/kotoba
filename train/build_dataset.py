#!/usr/bin/env python3
"""Assemble Kotoba's supervised fine-tuning dataset from generated + public data.

Outputs:
    data/train.jsonl       list of {"id", "category", "messages"}
    data/eval.jsonl        held-out examples in the same shape
    data/stats.json
"""
from __future__ import annotations

import csv
import json
import os
import random
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from packs import get_pack  # noqa: E402
from prompts import build_system_prompt, pronunciation_prompt  # noqa: E402
from train.gen_data import dialogue_system  # noqa: E402

PACK = get_pack("ja")
SYSTEM_PROMPT = build_system_prompt(PACK)

DATA = ROOT / "data"
GEN = DATA / "gen"
JP_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")
LATIN_RE = re.compile(r"[A-Za-z]")
rng = random.Random(42)


def jdump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def is_jp(s: str) -> bool:
    return len(JP_RE.findall(s)) >= 2 and len(LATIN_RE.findall(s)) <= max(3, len(JP_RE.findall(s)) // 2)


def ex(category: str, user: str, assistant: dict, system: str = SYSTEM_PROMPT) -> dict:
    return {
        "category": category,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
            {"role": "assistant", "content": jdump(assistant)},
        ],
    }


def clean_correction(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def load_gold() -> list[dict]:
    path = DATA / "raw" / "grammar.csv"
    if not path.exists():
        path = Path("/tmp/dsprobe/grammar.csv")
    if not path.exists():
        print("grammar.csv missing; skipping gold corrections")
        return []
    variants = [
        "Please correct my Japanese: {t}",
        "Is this natural? {t}",
        "Can you check my Japanese sentence? {t}",
        "How would you say this more naturally? {t}",
        "Correct my Japanese: {t}",
    ]
    out = []
    with open(path, encoding="utf-8") as f:
        for i, row in enumerate(csv.DictReader(f)):
            bad = clean_correction(row.get("incorrect_text", ""))
            good = clean_correction(row.get("correct_text", ""))
            why = clean_correction(row.get("explanation", ""))
            etype = clean_correction(row.get("error_type", ""))
            if not bad or not good or good == bad or len(why) < 6:
                # already-correct / no-change rows make fine "no correction" examples when text is present
                if bad and bad == good and why:
                    obj = {"reply": "That's already correct! Nothing needs fixing.", "translation": "", "corrections": [], "tip": why}
                    out.append({**ex("correction_gold", f"Please correct my Japanese: {bad}", obj), "group": f"gold-{i}"})
                continue
            if len(bad) > 160 or len(good) > 160:
                continue
            obj = {
                "reply": "Almost! Here's the natural way to say it.",
                "translation": "",
                "corrections": [{"you_said": bad, "better": good, "why": why}],
                "tip": "",
            }
            prompt = variants[i % len(variants)].format(t=bad)
            out.append({**ex("correction_gold", prompt, obj), "group": f"gold-{i}"})
    return out


def load_dialogues() -> list[dict]:
    out = []
    for path in sorted((GEN / "dialogues").glob("*.json")):
        d = json.loads(path.read_text())
        sc = d["scenario"]
        system = dialogue_system(sc)
        history: list[dict] = []
        for ti, turn in enumerate(d.get("turns", [])):
            u = (turn.get("user") or "").strip()
            a = turn.get("assistant") or {}
            if not u or not isinstance(a, dict) or not a.get("reply"):
                continue
            if not is_jp(a["reply"]) or not (a.get("translation") or "").strip():
                continue
            msgs = [{"role": "system", "content": system}] + history + [{"role": "user", "content": u}]
            out.append({"category": "dialogue", "group": f"dlg-{path.stem}", "messages": msgs + [
                {"role": "assistant", "content": jdump({k: a.get(k) for k in ("reply", "translation", "corrections", "tip")})}]})
            history.append({"role": "user", "content": u})
            history.append({"role": "assistant", "content": jdump({k: a.get(k) for k in ("reply", "translation", "corrections", "tip")})})
    return out


GRAMMAR_END = 62  # META_QUESTIONS[0..62) are the grammar set


def load_meta() -> list[dict]:
    """Teacher explanations.

    The 27B teacher used for bulk generation made too many subtle factual
    mistakes in free-form explanations (grammar, pitch accent, articulation)
    for them to be safe training targets. The meta set is therefore hand-written
    in the pack's meta.json (packs/ja/meta.json). Generated answers are ignored
    unless their index is explicitly listed in data/meta_whitelist.json after
    review.
    """
    out = []
    curated = PACK.get("meta") or {}
    if not isinstance(curated, dict) or not curated:
        cpath = DATA / "curated_meta.json"
        if not cpath.exists():
            return out
        curated = json.loads(cpath.read_text(encoding="utf-8"))
    whitelist = set()
    wpath = DATA / "meta_whitelist.json"
    if wpath.exists():
        whitelist = set(json.loads(wpath.read_text(encoding="utf-8")))
    instr = ('\n\n(Answer as Kotoba. Put your full English explanation in reply, with Japanese examples inside it. '
             'translation is "". corrections is []. tip is one short actionable tip or "". Be concise: at most 110 words, no filler. JSON only.)')
    gen_dir = GEN / "meta"
    from train.gen_data import META_QUESTIONS
    for key in sorted(curated, key=lambda x: int(x)):
        i = int(key)
        q = ""
        gpath = gen_dir / f"{i:03d}.json"
        if gpath.exists():
            try:
                q = json.loads(gpath.read_text(encoding="utf-8")).get("question", "")
            except Exception:
                q = ""
        if not q and 0 <= i < len(META_QUESTIONS):
            q = META_QUESTIONS[i]
        if not q:
            continue
        a = curated[key]
        out.append({**ex("meta", q + instr, a), "group": f"meta-{i}"})
    # optional reviewed generated entries
    if whitelist:
        for i in sorted(whitelist):
            gpath = gen_dir / f"{i:03d}.json"
            if not gpath.exists():
                continue
            d = json.loads(gpath.read_text(encoding="utf-8"))
            q, a = d.get("question", "").strip(), d.get("assistant") or {}
            if q and a.get("reply") and len(a["reply"]) >= 30:
                out.append({**ex("meta", q + instr, a), "group": f"meta-gen-{i}"})
    return out


def load_pron() -> list[dict]:
    out = []
    paths = sorted((GEN / "pron").glob("*.json"))
    if os.environ.get("KOTOBA_PRON_TEMPLATES") == "1":
        paths += sorted((GEN / "pron_templates").glob("*.json"))
    for path in paths:
        d = json.loads(path.read_text())
        target, heard, report, a = d.get("target"), d.get("heard"), d.get("report"), d.get("assistant")
        if not target or not isinstance(a, dict) or not a.get("reply"):
            continue
        user = pronunciation_prompt(target, heard, report, PACK["tutor"]["language"]) + f'\n\n(Put the coaching in reply, as English text with {PACK["tutor"]["language"]}/romaji examples. translation is "". corrections is []. tip is one short retry instruction.)'
        out.append({**ex("pron", user, a), "group": f"pron-{path.parent.name}-{path.stem}"})
    return out


def load_general_ja(limit: int = 260) -> list[dict]:
    path = DATA / "raw" / "gpt4si.json"
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text())
    except Exception:
        return []
    rng2 = random.Random(7)
    rng2.shuffle(data)
    out = []
    for i, row in enumerate(data):
        ins, outp = (row.get("instruction") or "").strip(), (row.get("output") or "").strip()
        if not ins or not outp or len(outp) > 2400:
            continue
        obj = {"reply": outp, "translation": "", "corrections": [], "tip": ""}
        out.append({**ex("general_ja", ins, obj), "group": f"general-{i}"})
        if len(out) >= limit:
            break
    return out


def split(all_examples: list[dict]) -> tuple[list[dict], list[dict]]:
    by_group: dict[str, list[dict]] = {}
    for e in all_examples:
        by_group.setdefault(e["group"], []).append(e)
    groups = sorted(by_group)
    rng.shuffle(groups)
    eval_frac = {"dialogue": 0.10, "correction_gold": 0.05, "meta": 0.06, "pron": 0.10, "general_ja": 0.06}
    train, ev = [], []
    counters = Counter()
    for g in groups:
        items = by_group[g]
        cat = items[0]["category"]
        counters[cat] += 1
        # deterministic per-category holdout
        if rng.random() < eval_frac.get(cat, 0.05):
            ev.extend(items)
        else:
            train.extend(items)
    return train, ev


def main():
    gold = load_gold()
    dialogues = load_dialogues()
    meta = load_meta()
    pron = load_pron()
    general = load_general_ja()
    all_examples = gold + dialogues + meta + pron + general
    train, ev = split(all_examples)
    rng.shuffle(train)
    rng.shuffle(ev)
    for name, rows in (("train", train), ("eval", ev)):
        with open(DATA / f"{name}.jsonl", "w", encoding="utf-8") as f:
            for i, r in enumerate(rows):
                f.write(json.dumps({"id": f"{name}-{i}", "category": r["category"], "messages": r["messages"]}, ensure_ascii=False) + "\n")
    stats = {
        "total": len(all_examples), "train": len(train), "eval": len(ev),
        "train_by_category": dict(Counter(r["category"] for r in train)),
        "eval_by_category": dict(Counter(r["category"] for r in ev)),
    }
    (DATA / "stats.json").write_text(json.dumps(stats, indent=1))
    print(json.dumps(stats, indent=1))


if __name__ == "__main__":
    main()
