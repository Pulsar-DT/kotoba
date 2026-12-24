#!/usr/bin/env python3
"""Build rich offline dictionary.json.gz (3,500+ entries) and enriched
frequency_vocab.json (1,000 entries) for all 12 Kotoba language packs.

Data sources:
- wordfreq: multi-corpus Zipf frequency rankings for all 12 languages.
- ja: offline JMdict (jamdict_data) + pykakasi (works 100% offline).
- zh: CC-CEDICT (MDBG) + pypinyin (graceful offline fallback to pypinyin).
- en: Webster's English Dictionary compact JSON (graceful offline fallback).
- ar, de, es, fr, hi, it, ko, pt, ru: streamed Kaikki/Wiktionary JSONL
  extracting IPA, POS, romanization/reading, English glosses, and examples
  (with graceful offline fallback so the script never fails).

Usage:
    .venv/bin/python scripts/build_rich_dictionaries.py
    .venv/bin/python scripts/build_rich_dictionaries.py ja es --dict-limit 3500 --vocab-limit 1000
    .venv/bin/python scripts/build_rich_dictionaries.py --offline
"""
from __future__ import annotations

import argparse
import concurrent.futures
import gzip
import json
import math
import re
import sys
import tempfile
import time
import unicodedata
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
PACKS_DIR = ROOT / "packs"
CACHE_DIR = Path(tempfile.gettempdir()) / "kotoba_dict_cache"

ALL_LANGS = ["ar", "de", "en", "es", "fr", "hi", "it", "ja", "ko", "pt", "ru", "zh"]
LATIN_LANGS = {"en", "es", "fr", "it", "pt", "de"}
DIGITS_OR_PUNCT_RE = re.compile(r"^[\W\d_]+$", re.UNICODE)
LATIN_LETTER_RE = re.compile(r"[A-Za-z]")
WHITESPACE_RE = re.compile(r"\s+")

KAIKKI_LANG_NAMES = {
    "ar": "Arabic",
    "de": "German",
    "es": "Spanish",
    "fr": "French",
    "hi": "Hindi",
    "it": "Italian",
    "ko": "Korean",
    "pt": "Portuguese",
    "ru": "Russian",
}

CEDICT_URL = "https://www.mdbg.net/chinese/export/cedict/cedict_1_0_ts_utf-8_mdbg.txt.gz"
WEBSTER_URL = "https://raw.githubusercontent.com/matthewreagan/WebstersEnglishDictionary/master/dictionary_compact.json"
KENGDIC_URL = "https://raw.githubusercontent.com/garfieldnate/kengdic/master/kengdic.tsv"

CEDICT_LINE_RE = re.compile(r"^(\S+)\s+(\S+)\s+\[([^\]]+)\]\s+/(.+)/\s*$")


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _clean_text(text: str, max_len: int = 120) -> str:
    t = WHITESPACE_RE.sub(" ", (text or "").strip())
    if len(t) > max_len:
        cut = t[:max_len].rsplit(" ", 1)[0].rstrip(",;:")
        t = cut if len(cut) >= max_len // 2 else t[:max_len].rstrip(",;:")
    return t


def _assign_tier(rank: int, total: int, tiers: list[str]) -> str:
    """Map a 1-based corpus frequency rank to the pack's proficiency tiers."""
    if not tiers:
        return "A1"
    if len(tiers) == 1:
        return tiers[0]
    frac = (rank - 1) / max(total, 1)
    if frac < 0.25:
        idx = 0
    elif frac < 0.55:
        idx = min(1, len(tiers) - 1)
    elif frac < 0.80:
        idx = min(2, len(tiers) - 1)
    else:
        idx = min(3, len(tiers) - 1)
    return tiers[idx]


def _is_valid_corpus_word(word: str, lang: str) -> bool:
    w = (word or "").strip()
    if not w or DIGITS_OR_PUNCT_RE.match(w):
        return False
    if any(ch.isdigit() for ch in w):
        return False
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
    if lang not in LATIN_LANGS and LATIN_LETTER_RE.search(w):
        return False
    if w[0] in "-'’" or w[-1] in "-'’":
        return False
    return True


def _normalize_pos(pos: str) -> str:
    p = (pos or "").strip().lower()
    if not p:
        return "word"
    p = p.split("(")[0].strip()
    mapping = {
        "name": "proper noun",
        "prop": "proper noun",
        "adjective": "adj",
        "adverb": "adv",
        "pronoun": "pron",
        "preposition": "prep",
        "conjunction": "conj",
        "interjection": "intj",
        "determiner": "det",
        "article": "art",
        "numeral": "num",
        "particle": "part",
    }
    return mapping.get(p, p[:24]) or "word"


# ---------------------------------------------------------------------------
# External dictionary fetchers (cached + graceful offline fallback)
# ---------------------------------------------------------------------------

def _cache_path(lang: str) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CACHE_DIR / f"lexicon_{lang}_v1.json"


def _fetch_cedict(target_words: set[str]) -> dict[str, dict[str, str]]:
    import httpx

    lex: dict[str, dict[str, str]] = {}
    with httpx.Client(timeout=30.0, follow_redirects=True) as client:
        resp = client.get(CEDICT_URL)
        resp.raise_for_status()
        raw = gzip.decompress(resp.content).decode("utf-8", errors="ignore")

    for line in raw.splitlines():
        if not line or line.startswith("#"):
            continue
        m = CEDICT_LINE_RE.match(line)
        if not m:
            continue
        trad, simp, pinyin_num, defs = m.groups()
        # Filter out pure classifier/surname noise if we already have a better entry
        glosses = [g.strip() for g in defs.split("/") if g.strip() and not g.strip().startswith("CL:")]
        if not glosses:
            glosses = [g.strip() for g in defs.split("/") if g.strip()]
        meaning = _clean_text("; ".join(glosses[:2]), 110)
        for form in (simp, trad):
            key = form.lower()
            if key in target_words:
                prev = lex.get(key)
                if prev is None or (prev["meaning"].startswith("surname ") and not meaning.startswith("surname ")):
                    lex[key] = {
                        "reading": pinyin_num.lower(),
                        "ipa": "",
                        "meaning": meaning,
                        "pos": "word",
                        "example": "",
                    }
    return lex


def _clean_webster_def(raw_def: str) -> str:
    t = WHITESPACE_RE.sub(" ", (raw_def or "").strip())
    if not t:
        return ""
    # Strip leading "1. " numbering
    t = re.sub(r"^\d+\.\s*", "", t)
    # Take first sentence or semicolon-delimited clause
    parts = re.split(r"(?<=[.;])\s+", t)
    gloss = parts[0] if parts else t
    # Drop trailing archaic citations like "Chaucer." or "Shak."
    gloss = re.sub(r"\s*\[(?:Obs|Archaic|R)\.?\]\.?$", "", gloss).strip()
    return _clean_text(gloss.rstrip(";"), 110)


def _fetch_webster(target_words: set[str]) -> dict[str, dict[str, str]]:
    import httpx

    lex: dict[str, dict[str, str]] = {}
    with httpx.Client(timeout=30.0, follow_redirects=True) as client:
        resp = client.get(WEBSTER_URL)
        resp.raise_for_status()
        data = resp.json()

    for w, raw_def in data.items():
        key = w.strip().lower()
        if key in target_words and key not in lex:
            meaning = _clean_webster_def(str(raw_def))
            if meaning:
                lex[key] = {
                    "reading": "",
                    "ipa": "",
                    "meaning": meaning,
                    "pos": "word",
                    "example": "",
                }
    return lex


def _fetch_kaikki(lang: str, target_words: set[str]) -> dict[str, dict[str, str]]:
    import httpx

    lang_name = KAIKKI_LANG_NAMES[lang]
    url = f"https://kaikki.org/dictionary/{lang_name}/kaikki.org-dictionary-{lang_name}.jsonl"
    lex: dict[str, dict[str, str]] = {}

    with httpx.Client(timeout=httpx.Timeout(120.0, connect=15.0), follow_redirects=True) as client:
        with client.stream("GET", url, headers={"Accept-Encoding": "gzip"}) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line:
                    continue
                # Quick substring pre-check? JSON has "word": "..."
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                w = str(obj.get("word") or "").strip()
                if not w:
                    continue
                key = unicodedata.normalize("NFKC", w).lower()
                if key not in target_words:
                    continue

                # Extract glosses
                glosses: list[str] = []
                example = ""
                for s in (obj.get("senses") or [])[:3]:
                    for g in (s.get("glosses") or [])[:2]:
                        gs = str(g).strip()
                        if gs and gs not in glosses:
                            glosses.append(gs)
                    if not example:
                        for ex in (s.get("examples") or [])[:1]:
                            ex_txt = str(ex.get("text") or "").strip()
                            if ex_txt and len(ex_txt) <= 100:
                                example = ex_txt
                                break

                meaning = _clean_text("; ".join(glosses[:2]), 110)

                # Extract IPA
                ipa = ""
                for snd in obj.get("sounds") or []:
                    cand = snd.get("ipa")
                    if isinstance(cand, str) and cand.strip():
                        ipa = cand.strip()
                        break

                # Extract romanization/reading for non-Latin scripts
                reading = ""
                if lang not in LATIN_LANGS:
                    for frm in obj.get("forms") or []:
                        tags = frm.get("tags") or []
                        if "romanization" in tags and frm.get("form"):
                            reading = str(frm["form"]).strip()
                            break

                pos = _normalize_pos(str(obj.get("pos") or ""))

                prev = lex.get(key)
                if prev is None:
                    lex[key] = {
                        "reading": reading,
                        "ipa": ipa,
                        "meaning": meaning,
                        "pos": pos,
                        "example": example,
                    }
                else:
                    # Merge missing fields; prefer non-inflection primary definitions
                    if not prev["ipa"] and ipa:
                        prev["ipa"] = ipa
                    if not prev["reading"] and reading:
                        prev["reading"] = reading
                    if not prev["example"] and example:
                        prev["example"] = example
                    if prev["pos"] == "word" and pos != "word":
                        prev["pos"] = pos
                    if (not prev["meaning"] or prev["meaning"].startswith("inflection of ")) and meaning and not meaning.startswith("inflection of "):
                        prev["meaning"] = meaning
                        if pos != "word":
                            prev["pos"] = pos

    return lex


def _fetch_kengdic(target_words: set[str]) -> dict[str, dict[str, str]]:
    import httpx

    lex: dict[str, dict[str, str]] = {}
    with httpx.Client(timeout=20.0, follow_redirects=True) as client:
        resp = client.get(KENGDIC_URL)
        resp.raise_for_status()
        for line in resp.text.splitlines()[1:]:
            parts = line.split("\t")
            if len(parts) < 4:
                continue
            w = parts[1].strip()
            gloss = parts[3].strip()
            key = unicodedata.normalize("NFKC", w).lower()
            if key in target_words and gloss and key not in lex:
                lex[key] = {
                    "reading": "",
                    "ipa": "",
                    "meaning": _clean_text(gloss, 110),
                    "pos": "word",
                    "example": "",
                }
    return lex


def load_external_lexicon(
    lang: str,
    target_words: set[str],
    offline: bool = False,
    use_cache: bool = True,
) -> dict[str, dict[str, str]]:
    if lang == "ja":
        return {}

    cpath = _cache_path(lang)
    if use_cache and cpath.is_file():
        try:
            cached = _load_json(cpath)
            if isinstance(cached, dict) and len(cached) > 0:
                return cached
        except Exception:
            pass

    if offline:
        return {}

    lex: dict[str, dict[str, str]] = {}
    try:
        if lang == "zh":
            lex = _fetch_cedict(target_words)
        elif lang == "en":
            lex = _fetch_webster(target_words)
        elif lang in KAIKKI_LANG_NAMES:
            lex = _fetch_kaikki(lang, target_words)
            if lang == "ko" and len(lex) < 500:
                extra = _fetch_kengdic(target_words)
                for k, v in extra.items():
                    lex.setdefault(k, v)
    except Exception as exc:
        print(f"  [warn] {lang}: external fetch failed ({exc}); using offline fallback", file=sys.stderr)
        if lang == "ko":
            try:
                lex = _fetch_kengdic(target_words)
            except Exception:
                lex = {}

    if lex and use_cache:
        try:
            cpath.write_text(json.dumps(lex, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    return lex


# ---------------------------------------------------------------------------
# Offline local enrichers (JMdict + pykakasi for ja, pypinyin for zh)
# ---------------------------------------------------------------------------

class _LocalEnrichers:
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
                from pypinyin import Style, pinyin
                self._pypinyin = (pinyin, Style)
            except Exception:
                self._pypinyin = False
        return self._pypinyin if self._pypinyin else None

    def enrich_ja(self, word: str) -> tuple[str, str, str]:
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
                        meaning = _clean_text("; ".join(glosses), 110)
                        if e.senses[0].pos:
                            pos = _normalize_pos(str(e.senses[0].pos[0]))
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

    def enrich_zh_pinyin(self, word: str) -> str:
        pp = self._get_pypinyin()
        if pp is not None:
            pinyin_fn, Style = pp
            try:
                syls = pinyin_fn(word, style=Style.TONE)
                return " ".join(s[0] for s in syls if s) or word
            except Exception:
                pass
        return word


# ---------------------------------------------------------------------------
# Pack builder
# ---------------------------------------------------------------------------

def _collect_candidates(pack_dir: Path, dict_limit: int) -> tuple[dict[str, Any], list[dict[str, Any]], list[tuple[str, float]]]:
    import wordfreq

    manifest = _load_json(pack_dir / "manifest.json")
    lang = manifest["code"]
    freq_dict = wordfreq.get_frequency_dict(lang)

    def _zipf(token: str) -> float:
        f = freq_dict.get(token) or freq_dict.get(token.lower()) or 0.0
        if f <= 0.0:
            return 0.0
        return round(math.log10(f) + 9.0, 2)

    # Load existing curated entries from frequency_vocab.json and optional starter_vocab.json
    existing_items: list[dict[str, Any]] = []
    for fname in ("starter_vocab.json", "frequency_vocab.json"):
        p = pack_dir / fname
        if p.is_file():
            try:
                raw = _load_json(p)
                if isinstance(raw, list):
                    existing_items.extend(raw)
            except Exception:
                pass

    curated: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in existing_items:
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
        item_copy = dict(item)
        item_copy["zipf"] = _zipf(w) or float(item.get("zipf") or 0.0)
        curated.append(item_copy)

    # Pull top-N wordfreq candidates
    target_total = max(dict_limit, len(curated))
    raw_cands = wordfreq.top_n_list(lang, target_total * 3)
    corpus_words: list[tuple[str, float]] = []
    for cand in raw_cands:
        if len(curated) + len(corpus_words) >= target_total:
            break
        w = unicodedata.normalize("NFKC", str(cand)).strip()
        if not _is_valid_corpus_word(w, lang):
            continue
        norm = w.lower()
        if norm in seen:
            continue
        z = _zipf(w)
        if z <= 0.0:
            continue
        seen.add(norm)
        corpus_words.append((w, z))

    return manifest, curated, corpus_words


def build_pack_dictionary_and_vocab(
    pack_dir: Path,
    dict_limit: int = 3500,
    vocab_limit: int = 1000,
    offline: bool = False,
    use_cache: bool = True,
    external_lex: dict[str, dict[str, str]] | None = None,
    local: _LocalEnrichers | None = None,
) -> dict[str, Any]:
    manifest, curated, corpus_words = _collect_candidates(pack_dir, dict_limit)
    lang = manifest["code"]
    tiers = list(manifest.get("tiers") or ["A1", "A2", "B1", "B2"])
    default_tier = str(manifest.get("default_tier") or tiers[0])
    local = local or _LocalEnrichers()

    all_word_keys = {
        unicodedata.normalize("NFKC", str(item["word"])).lower() for item in curated
    } | {w.lower() for w, _ in corpus_words}

    if external_lex is None:
        external_lex = load_external_lexicon(lang, all_word_keys, offline=offline, use_cache=use_cache)

    total_entries = len(curated) + len(corpus_words)
    dict_entries: list[dict[str, Any]] = []
    freq_entries: list[dict[str, Any]] = []
    gloss_count = 0
    ipa_count = 0

    # 1. Process curated entries first
    for idx, item in enumerate(curated, start=1):
        w = str(item["word"]).strip()
        norm = unicodedata.normalize("NFKC", w).lower()
        ext = external_lex.get(norm, {})

        reading = str(item.get("reading") or "").strip()
        meaning = str(item.get("meaning") or "").strip()
        pos = _normalize_pos(str(item.get("pos") or ext.get("pos") or "word"))
        ipa = str(item.get("ipa") or ext.get("ipa") or "").strip()
        example = str(item.get("example") or ext.get("example") or "").strip()
        example_reading = str(item.get("example_reading") or "").strip()
        tier = str(item.get("tier") or default_tier)
        if tier not in tiers:
            tier = default_tier
        zipf = float(item.get("zipf") or 0.0)

        if lang == "ja" and (not reading or not meaning):
            jr, jm, jp = local.enrich_ja(w)
            reading = reading or jr
            meaning = meaning or jm
            if pos == "word" and jp != "word":
                pos = jp
        elif lang == "zh":
            if not reading or reading == w:
                reading = local.enrich_zh_pinyin(w)
            if not meaning and ext.get("meaning"):
                meaning = ext["meaning"]
        else:
            if not reading:
                reading = ext.get("reading") or w
            if not meaning and ext.get("meaning"):
                meaning = ext["meaning"]

        if meaning:
            gloss_count += 1
        if ipa:
            ipa_count += 1

        dict_entries.append({
            "word": w,
            "reading": reading or w,
            "ipa": ipa,
            "meaning": meaning,
            "pos": pos,
            "tier": tier,
            "zipf": zipf,
            "example": example,
        })

        if len(freq_entries) < vocab_limit:
            freq_entries.append({
                "id": f"{lang}{idx:03d}",
                "rank": idx,
                "word": w,
                "reading": reading or w,
                "ipa": ipa,
                "meaning": meaning,
                "pos": pos,
                "tier": tier,
                "example": example,
                "example_reading": example_reading,
                "zipf": zipf,
                "curated": True,
                "source": "curated+wordfreq",
            })

    # 2. Process wordfreq corpus entries
    for offset, (w, zipf) in enumerate(corpus_words, start=1):
        rank = len(curated) + offset
        norm = w.lower()
        ext = external_lex.get(norm, {})
        tier = _assign_tier(rank, total_entries, tiers)

        ipa = str(ext.get("ipa") or "").strip()
        example = str(ext.get("example") or "").strip()
        pos = _normalize_pos(str(ext.get("pos") or "word"))
        meaning = str(ext.get("meaning") or "").strip()
        reading = str(ext.get("reading") or "").strip()

        if lang == "ja":
            jr, jm, jp = local.enrich_ja(w)
            reading = reading or jr
            meaning = meaning or jm
            if pos == "word" and jp != "word":
                pos = jp
        elif lang == "zh":
            reading = local.enrich_zh_pinyin(w)
        else:
            reading = reading or w

        if meaning:
            gloss_count += 1
        if ipa:
            ipa_count += 1

        dict_entries.append({
            "word": w,
            "reading": reading or w,
            "ipa": ipa,
            "meaning": meaning,
            "pos": pos,
            "tier": tier,
            "zipf": zipf,
            "example": example,
        })

        if len(freq_entries) < vocab_limit:
            freq_tier = _assign_tier(rank, vocab_limit, tiers)
            source = "wordfreq+jmdict" if (lang == "ja" and meaning) else ("wordfreq+dict" if meaning else "wordfreq")
            freq_entries.append({
                "id": f"{lang}{rank:03d}",
                "rank": rank,
                "word": w,
                "reading": reading or w,
                "ipa": ipa,
                "meaning": meaning,
                "pos": pos,
                "tier": freq_tier,
                "example": example,
                "example_reading": "",
                "zipf": zipf,
                "curated": False,
                "source": source,
            })

    # Write packs/<lang>/dictionary.json.gz
    dict_path = pack_dir / "dictionary.json.gz"
    raw_bytes = json.dumps(dict_entries, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    gz_bytes = gzip.compress(raw_bytes, compresslevel=9)
    dict_path.write_bytes(gz_bytes)

    # Write packs/<lang>/frequency_vocab.json
    vocab_path = pack_dir / "frequency_vocab.json"
    vocab_path.write_text(json.dumps(freq_entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return {
        "lang": lang,
        "dict_entries": len(dict_entries),
        "vocab_entries": len(freq_entries),
        "glosses": gloss_count,
        "ipa": ipa_count,
        "gz_kb": round(len(gz_bytes) / 1024.0, 1),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build rich offline dictionaries and 1,000-word frequency vocab for Kotoba packs.")
    ap.add_argument("packs", nargs="*", help="Pack codes to build (default: all 12 packs).")
    ap.add_argument("--dict-limit", type=int, default=3500, help="Entries per dictionary.json.gz (default: 3500).")
    ap.add_argument("--vocab-limit", type=int, default=1000, help="Entries per frequency_vocab.json (default: 1000).")
    ap.add_argument("--offline", action="store_true", help="Skip external HTTP downloads; use offline fallbacks only.")
    ap.add_argument("--no-cache", action="store_true", help="Ignore cached downloaded lexicons.")
    ap.add_argument("--workers", type=int, default=4, help="Parallel download workers (default: 4).")
    args = ap.parse_args(argv)

    t0 = time.time()
    langs = args.packs if args.packs else ALL_LANGS
    pack_dirs = [PACKS_DIR / code for code in langs if (PACKS_DIR / code / "manifest.json").is_file()]

    # Step 1: Collect target word sets per language
    target_sets: dict[str, set[str]] = {}
    for pdir in pack_dirs:
        _, curated, corpus_words = _collect_candidates(pdir, args.dict_limit)
        target_sets[pdir.name] = {
            unicodedata.normalize("NFKC", str(item["word"])).lower() for item in curated
        } | {w.lower() for w, _ in corpus_words}

    # Step 2: Fetch external lexicons in parallel (fast!)
    external_by_lang: dict[str, dict[str, dict[str, str]]] = {}
    if not args.offline:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futs = {
                pool.submit(
                    load_external_lexicon,
                    lang,
                    target_sets[lang],
                    False,
                    not args.no_cache,
                ): lang
                for lang in target_sets
                if lang != "ja"
            }
            for fut in concurrent.futures.as_completed(futs):
                lang = futs[fut]
                try:
                    external_by_lang[lang] = fut.result()
                except Exception as exc:
                    print(f"  [warn] {lang}: worker error ({exc})", file=sys.stderr)
                    external_by_lang[lang] = {}

    # Step 3: Build and write dictionary.json.gz + frequency_vocab.json
    local = _LocalEnrichers()
    total_dict = 0
    total_kb = 0.0
    for pdir in pack_dirs:
        lang = pdir.name
        stats = build_pack_dictionary_and_vocab(
            pdir,
            dict_limit=args.dict_limit,
            vocab_limit=args.vocab_limit,
            offline=args.offline,
            use_cache=not args.no_cache,
            external_lex=external_by_lang.get(lang, {}),
            local=local,
        )
        total_dict += stats["dict_entries"]
        total_kb += stats["gz_kb"]
        print(
            f"OK   {lang}: dict={stats['dict_entries']} "
            f"(glosses={stats['glosses']}, ipa={stats['ipa']}, {stats['gz_kb']} KB gz) | "
            f"freq_vocab={stats['vocab_entries']}"
        )

    dt = time.time() - t0
    print(f"\nBuilt {total_dict} dictionary entries ({total_kb/1024:.2f} MB gz total) across {len(pack_dirs)} packs in {dt:.1f}s.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
