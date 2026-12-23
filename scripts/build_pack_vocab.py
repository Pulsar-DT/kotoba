#!/usr/bin/env python3
"""Build real-corpus frequency_vocab.json files for Kotoba language packs.

Uses ``wordfreq`` (multi-corpus Zipf frequencies from OpenSubtitles, Wikipedia,
Reddit, Twitter, and books) for all 12 Tier-1 packs, preserving each pack's
hand-curated starter entries (those with example sentences) at the top of the
list and enriching Japanese entries with offline JMdict + pykakasi and Mandarin
Chinese entries with tone-marked pypinyin.

Usage:
    .venv/bin/python scripts/build_pack_vocab.py                 # all packs, 300 words each
    .venv/bin/python scripts/build_pack_vocab.py ja es --limit 500
    .venv/bin/python scripts/build_pack_vocab.py --dry-run
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
PACKS_DIR = ROOT / "packs"

LATIN_LANGS = {"en", "es", "fr", "it", "pt", "de"}
DIGITS_OR_PUNCT_RE = re.compile(r"^[\W\d_]+$", re.UNICODE)
LATIN_LETTER_RE = re.compile(r"[A-Za-z]")


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _assign_tier(rank: int, total: int, tiers: list[str]) -> str:
    """Map a 1-based corpus frequency rank to the pack's proficiency tiers."""
    if not tiers:
        return "A1"
    if len(tiers) == 1:
        return tiers[0]
    frac = (rank - 1) / max(total, 1)
    # Weight early high-frequency words into beginner tiers
    if frac < 0.30:
        idx = 0
    elif frac < 0.60:
        idx = min(1, len(tiers) - 1)
    elif frac < 0.85:
        idx = min(2, len(tiers) - 1)
    else:
        idx = min(3, len(tiers) - 1)
    return tiers[idx]


def _is_valid_corpus_word(word: str, lang: str) -> bool:
    w = (word or "").strip()
    if not w or DIGITS_OR_PUNCT_RE.match(w):
        return False
    # Skip digits mixed into tokens (e.g. "2020", "1st")
    if any(ch.isdigit() for ch in w):
        return False
    # For Latin-script languages, skip single-letter fragments other than real words
    if lang in LATIN_LANGS and len(w) == 1:
        allowed = {
            "en": {"i", "a"},
            "es": {"a", "y", "o", "e"},
            "fr": {"à", "y", "a"},
            "it": {"a", "e", "i", "o"},
            "pt": {"a", "e", "o", "é"},
            "de": set(),
        }
        if w.lower() not in allowed.get(lang, set()):
            return False
    # For non-Latin languages, skip pure ASCII/Latin loan fragments from web corpora
    if lang not in LATIN_LANGS and LATIN_LETTER_RE.search(w):
        return False
    # Skip apostrophe-only or hyphen-edge fragments
    if w[0] in "-'’" or w[-1] in "-'’":
        return False
    return True


class _Enrichers:
    def __init__(self) -> None:
        self._jmd = None
        self._jmd_checked = False
        self._kks = None
        self._pypinyin = None

    def _get_jamdict(self):
        if not self._jmd_checked:
            self._jmd_checked = True
            try:
                from jamdict import Jamdict
                self._jmd = Jamdict()
            except Exception:
                self._jmd = None
        return self._jmd

    def _get_kakasi(self):
        if self._kks is None:
            try:
                import pykakasi
                self._kks = pykakasi.kakasi()
            except Exception:
                self._kks = False
        return self._kks if self._kks else None

    def _get_pypinyin(self):
        if self._pypinyin is None:
            try:
                from pypinyin import pinyin, Style
                self._pypinyin = (pinyin, Style)
            except Exception:
                self._pypinyin = False
        return self._pypinyin if self._pypinyin else None

    def enrich(self, lang: str, word: str) -> tuple[str, str, str]:
        """Return (reading, meaning, pos) for a corpus word."""
        if lang == "ja":
            reading = ""
            meaning = ""
            pos = "word"
            jmd = self._get_jamdict()
            if jmd is not None:
                try:
                    res = jmd.lookup(word)
                    if res.entries:
                        e = res.entries[0]
                        if e.kana_forms:
                            reading = e.kana_forms[0].text
                        if e.senses:
                            glosses = [g.text for g in (e.senses[0].gloss or [])[:3]]
                            meaning = "; ".join(glosses)
                            if e.senses[0].pos:
                                pos = str(e.senses[0].pos[0]).split("(")[0].strip().lower()[:24] or "word"
                except Exception:
                    pass
            if not reading:
                kks = self._get_kakasi()
                if kks is not None:
                    try:
                        reading = "".join(p.get("hira", p.get("orig", "")) for p in kks.convert(word))
                    except Exception:
                        reading = word
            return reading or word, meaning, pos

        if lang == "zh":
            pp = self._get_pypinyin()
            if pp is not None:
                pinyin_fn, Style = pp
                try:
                    syls = pinyin_fn(word, style=Style.TONE)
                    reading = " ".join(s[0] for s in syls if s)
                    return reading or word, "", "word"
                except Exception:
                    pass
            return word, "", "word"

        # Latin-script languages use the word itself as reading
        return word, "", "word"


def build_pack_vocab(pack_dir: Path, limit: int = 300, enrichers: _Enrichers | None = None) -> tuple[list[dict[str, Any]], dict[str, int]]:
    import wordfreq

    manifest = _load_json(pack_dir / "manifest.json")
    lang = manifest["code"]
    tiers = list(manifest.get("tiers") or manifest.get("proficiency_tiers") or ["A1", "A2", "B1"])
    default_tier = str(manifest.get("default_tier") or tiers[0])
    enrichers = enrichers or _Enrichers()

    vocab_path = pack_dir / "frequency_vocab.json"
    existing: list[dict[str, Any]] = []
    if vocab_path.is_file():
        raw = _load_json(vocab_path)
        if isinstance(raw, list):
            existing = raw

    freq_dict = wordfreq.get_frequency_dict(lang)

    def _zipf(token: str) -> float:
        f = freq_dict.get(token) or freq_dict.get(token.lower()) or 0.0
        if f <= 0.0:
            return 0.0
        return round(math.log10(f) + 9.0, 2)

    # Keep hand-curated starter entries (those with non-empty examples or marked curated)
    curated: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in existing:
        if not isinstance(item, dict):
            continue
        w = str(item.get("word") or "").strip()
        if not w:
            continue
        is_curated = bool(item.get("curated")) or bool(str(item.get("example") or "").strip())
        if not is_curated:
            continue
        norm = unicodedata.normalize("NFKC", w).lower()
        if norm in seen:
            continue
        seen.add(norm)
        zipf = _zipf(w)
        entry = {
            "id": f"{lang}{len(curated) + 1:03d}",
            "rank": len(curated) + 1,
            "word": w,
            "reading": str(item.get("reading") or w),
            "meaning": str(item.get("meaning") or ""),
            "pos": str(item.get("pos") or "word"),
            "tier": str(item.get("tier") or default_tier),
            "example": str(item.get("example") or ""),
            "example_reading": str(item.get("example_reading") or ""),
            "zipf": zipf,
            "curated": True,
            "source": "curated+wordfreq",
        }
        curated.append(entry)

    # Pull real corpus top-N list from wordfreq
    target_total = max(limit, len(curated))
    corpus_candidates = wordfreq.top_n_list(lang, target_total * 3)
    result = list(curated)
    corpus_added = 0
    enriched_meanings = 0

    for cand in corpus_candidates:
        if len(result) >= target_total:
            break
        w = unicodedata.normalize("NFKC", str(cand)).strip()
        if not _is_valid_corpus_word(w, lang):
            continue
        norm = w.lower()
        if norm in seen:
            continue
        seen.add(norm)
        rank = len(result) + 1
        zipf = _zipf(w)
        if zipf <= 0.0:
            continue
        reading, meaning, pos = enrichers.enrich(lang, w)
        if meaning:
            enriched_meanings += 1
        result.append(
            {
                "id": f"{lang}{rank:03d}",
                "rank": rank,
                "word": w,
                "reading": reading,
                "meaning": meaning,
                "pos": pos,
                "tier": _assign_tier(rank, target_total, tiers),
                "example": "",
                "example_reading": "",
                "zipf": zipf,
                "curated": False,
                "source": "wordfreq+jmdict" if (lang == "ja" and meaning) else "wordfreq",
            }
        )
        corpus_added += 1

    stats = {
        "curated": len(curated),
        "corpus_added": corpus_added,
        "total": len(result),
        "enriched_meanings": enriched_meanings,
    }
    return result, stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build real-corpus frequency_vocab.json for Kotoba language packs.")
    ap.add_argument("packs", nargs="*", help="Pack codes to build (default: all packs under packs/).")
    ap.add_argument("--limit", type=int, default=300, help="Total entries per pack (default: 300).")
    ap.add_argument("--dry-run", action="store_true", help="Compute stats without writing files.")
    args = ap.parse_args(argv)

    if args.packs:
        pack_dirs = [PACKS_DIR / code for code in args.packs]
    else:
        pack_dirs = sorted(
            p for p in PACKS_DIR.iterdir()
            if p.is_dir() and p.name != "pairs" and (p / "manifest.json").is_file()
        )

    enrichers = _Enrichers()
    grand_total = 0
    for pdir in pack_dirs:
        if not (pdir / "manifest.json").is_file():
            print(f"SKIP {pdir.name}: missing manifest.json", file=sys.stderr)
            continue
        entries, stats = build_pack_vocab(pdir, limit=args.limit, enrichers=enrichers)
        grand_total += stats["total"]
        if not args.dry_run:
            out_path = pdir / "frequency_vocab.json"
            out_path.write_text(json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(
            f"OK   {pdir.name}: {stats['total']} words "
            f"(curated={stats['curated']}, wordfreq={stats['corpus_added']}, jmdict_glosses={stats['enriched_meanings']})"
        )
    print(f"\nBuilt {grand_total} total corpus-ranked vocabulary entries across {len(pack_dirs)} pack(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
