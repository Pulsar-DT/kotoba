"""Offline multi-language dictionary (packs/<lang>/dictionary.json.gz + JMdict)
merged with the learner's SRS deck, plus immersion tokenizer and i+1 analyzer."""
from __future__ import annotations

import gzip
import json
import re
import threading
import unicodedata
from pathlib import Path
from typing import Any

import pykakasi

from server.db import KotobaDB

_kks = pykakasi.kakasi()
_REPO_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_PACKS_DIR = _REPO_ROOT / "packs"

_DICT_CACHE_LOCK = threading.Lock()
# lang -> {"by_key": dict[str, dict], "entries": list[dict], "max_len": int}
_PACK_DICT_CACHE: dict[str, dict[str, Any]] = {}

_PYPINYIN_CACHE: Any = None
_TOKEN_SPLIT_RE = re.compile(r"(\s+|[\w'’\-]+|[^\w\s]+)", re.UNICODE)
_EDGE_PUNCT_RE = re.compile(r"^([^\w]*?)([\w]+(?:['’\-][\w]+)*)([^\w]*)$", re.UNICODE)
_PURE_PUNCT_RE = re.compile(r"^[\W_]+$", re.UNICODE)
_CJK_CHAR_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_JA_PARTICLES = {"は", "が", "を", "に", "で", "と", "も", "の", "へ", "や", "か", "ね", "よ", "わ", "さ"}


def kana_and_romaji(text: str) -> tuple[str, str]:
    t = (text or "").strip()
    if not t:
        return "", ""
    try:
        parts = _kks.convert(t)
        hira = "".join(p.get("hira", p.get("orig", "")) for p in parts)
        romaji = " ".join(p.get("hepburn", "") for p in parts if p.get("hepburn", ""))
        return hira, romaji
    except Exception:
        return "", ""


def _zh_pinyin(text: str) -> str:
    global _PYPINYIN_CACHE
    if _PYPINYIN_CACHE is None:
        try:
            from pypinyin import Style, pinyin
            _PYPINYIN_CACHE = (pinyin, Style)
        except Exception:
            _PYPINYIN_CACHE = False
    if not _PYPINYIN_CACHE:
        return text
    pinyin_fn, Style = _PYPINYIN_CACHE
    try:
        syls = pinyin_fn(text, style=Style.TONE)
        return " ".join(s[0] for s in syls if s) or text
    except Exception:
        return text


def _load_pack_dict_bundle(lang: str, packs_dir: Path | None = None) -> dict[str, Any]:
    lang_code = (lang or "ja").strip().lower()
    base = packs_dir or _DEFAULT_PACKS_DIR
    cache_key = f"{base}:{lang_code}"
    with _DICT_CACHE_LOCK:
        cached = _PACK_DICT_CACHE.get(cache_key)
        if cached is not None:
            return cached

    entries: list[dict[str, Any]] = []
    by_key: dict[str, dict[str, Any]] = {}
    max_len = 1

    gz_path = base / lang_code / "dictionary.json.gz"
    if gz_path.is_file():
        try:
            raw = json.loads(gzip.decompress(gz_path.read_bytes()).decode("utf-8"))
            if isinstance(raw, list):
                entries = raw
        except Exception:
            entries = []

    if not entries:
        # Fallback to frequency_vocab.json if dictionary.json.gz is absent
        fv_path = base / lang_code / "frequency_vocab.json"
        if fv_path.is_file():
            try:
                raw = json.loads(fv_path.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    entries = raw
            except Exception:
                entries = []

    for item in entries:
        if not isinstance(item, dict):
            continue
        w = str(item.get("word") or "").strip()
        if not w:
            continue
        norm = unicodedata.normalize("NFKC", w).lower()
        if norm not in by_key:
            by_key[norm] = item
            if len(norm) > max_len:
                max_len = len(norm)
        # Also index reading for Japanese kana lookup if distinct and not yet claimed
        if lang_code == "ja":
            r = str(item.get("reading") or "").strip()
            if r:
                rn = unicodedata.normalize("NFKC", r).lower()
                if rn not in by_key:
                    by_key[rn] = item

    bundle = {"by_key": by_key, "entries": entries, "max_len": min(max_len, 12)}
    with _DICT_CACHE_LOCK:
        _PACK_DICT_CACHE[cache_key] = bundle
    return bundle


def load_pack_dictionary(lang: str, packs_dir: Path | None = None) -> dict[str, dict[str, Any]]:
    """Lazily load ``packs/<lang>/dictionary.json.gz`` as a lowercased word -> entry map."""
    return _load_pack_dict_bundle(lang, packs_dir=packs_dir)["by_key"]


def _candidate_lemmas(word_lower: str, lang: str) -> list[str]:
    """Generate simple language-aware stem/lemma candidates for O(1) dictionary fallback."""
    cands: list[str] = []
    w = word_lower
    if not w:
        return cands

    if lang in ("fr", "it") and ("'" in w or "’" in w):
        tail = re.split(r"['’]", w, maxsplit=1)[-1]
        if tail:
            cands.append(tail)
            w = tail

    if lang == "en":
        if w.endswith("'s") or w.endswith("’s"):
            cands.append(w[:-2])
        if len(w) > 4 and w.endswith("ies"):
            cands.append(w[:-3] + "y")
        if len(w) > 4 and w.endswith("ing"):
            cands.extend([w[:-3], w[:-3] + "e"])
        if len(w) > 3 and w.endswith("ed"):
            cands.extend([w[:-2], w[:-1]])
        if len(w) > 3 and w.endswith("es"):
            cands.append(w[:-2])
        if len(w) > 2 and w.endswith("s"):
            cands.append(w[:-1])
        if len(w) > 4 and w.endswith("ly"):
            cands.append(w[:-2])
    elif lang in ("es", "pt"):
        if len(w) > 4 and w.endswith("es"):
            cands.append(w[:-2])
        if len(w) > 2 and w.endswith("s"):
            cands.append(w[:-1])
        if len(w) > 5 and w.endswith("ando"):
            cands.append(w[:-4] + "ar")
        if len(w) > 6 and w.endswith("iendo"):
            cands.extend([w[:-5] + "er", w[:-5] + "ir"])
        if len(w) > 4 and w.endswith("ado"):
            cands.append(w[:-3] + "ar")
        if len(w) > 4 and w.endswith("ido"):
            cands.extend([w[:-3] + "er", w[:-3] + "ir"])
    elif lang == "fr":
        for suf in ("ent", "es", "s", "x"):
            if len(w) > len(suf) + 2 and w.endswith(suf):
                cands.append(w[:-len(suf)])
        if len(w) > 3 and w.endswith("é"):
            cands.append(w[:-1] + "er")
    elif lang == "it":
        for suf, repl in (("i", "o"), ("i", "e"), ("e", "a"), ("e", "o")):
            if len(w) > 3 and w.endswith(suf):
                cands.append(w[:-1] + repl)
    elif lang == "de":
        for suf in ("en", "es", "er", "te", "st", "n", "e", "s", "t"):
            if len(w) > len(suf) + 2 and w.endswith(suf):
                cands.append(w[:-len(suf)])
                if suf in ("e", "t", "st", "te"):
                    cands.append(w[:-len(suf)] + "en")
    elif lang == "ru":
        for suf in ("ами", "ями", "ом", "ем", "ой", "ей", "ам", "ям", "ах", "ях", "ов", "ев", "а", "я", "у", "ю", "е", "ы", "и", "о"):
            if len(w) > len(suf) + 2 and w.endswith(suf):
                cands.append(w[:-len(suf)])
    elif lang == "ko":
        for part in ("에서", "으로", "부터", "까지", "하고", "은", "는", "이", "가", "을", "를", "에", "로", "와", "과", "도", "만", "의", "요"):
            if len(w) > len(part) and w.endswith(part):
                cands.append(w[:-len(part)])
    elif lang == "ar":
        for pref in ("ال", "و", "ف", "ب", "ل", "ك"):
            if len(w) > len(pref) + 2 and w.startswith(pref):
                cands.append(w[len(pref):])
        for suf in ("ها", "هم", "هن", "كم", "نا", "ون", "ين", "ات", "ة"):
            if len(w) > len(suf) + 2 and w.endswith(suf):
                cands.append(w[:-len(suf)])
    elif lang == "hi":
        for suf in ("ियों", "याँ", "ों", "ें"):
            if len(w) > len(suf) + 1 and w.endswith(suf):
                cands.append(w[:-len(suf)])

    return cands


def _lookup_with_stem(surface: str, lang: str, by_key: dict[str, dict[str, Any]]) -> tuple[str, dict[str, Any] | None]:
    norm = unicodedata.normalize("NFKC", surface).lower()
    entry = by_key.get(norm)
    if entry is not None:
        return str(entry.get("word") or surface), entry
    for cand in _candidate_lemmas(norm, lang):
        entry = by_key.get(cand)
        if entry is not None:
            return str(entry.get("word") or cand), entry
    return surface, None


def _normalize_word_set(words: set[str] | None) -> set[str]:
    if not words:
        return set()
    return {unicodedata.normalize("NFKC", str(w)).strip().lower() for w in words if str(w).strip()}


def _make_token(
    surface: str,
    lang: str,
    entry: dict[str, Any] | None,
    known_norm: set[str],
    deck_norm: set[str],
    is_punct: bool = False,
    fallback_reading: str = "",
) -> dict[str, Any]:
    if is_punct:
        return {
            "surface": surface,
            "lemma": surface,
            "reading": "",
            "ipa": "",
            "meaning": "",
            "pos": "punct",
            "tier": "",
            "in_deck": False,
            "known": False,
            "is_punct": True,
        }

    lemma = str(entry.get("word") or surface) if entry else surface
    reading = str(entry.get("reading") or "") if entry else ""
    if not reading:
        if fallback_reading:
            reading = fallback_reading
        elif lang == "ja":
            reading, _ = kana_and_romaji(surface)
        elif lang == "zh":
            reading = _zh_pinyin(surface)
        else:
            reading = surface

    surf_norm = unicodedata.normalize("NFKC", surface).lower()
    lemma_norm = unicodedata.normalize("NFKC", lemma).lower()
    in_deck = (surf_norm in deck_norm) or (lemma_norm in deck_norm)
    known = (surf_norm in known_norm) or (lemma_norm in known_norm)

    return {
        "surface": surface,
        "lemma": lemma,
        "reading": reading,
        "ipa": str(entry.get("ipa") or "") if entry else "",
        "meaning": str(entry.get("meaning") or "") if entry else "",
        "pos": str(entry.get("pos") or "word") if entry else "word",
        "tier": str(entry.get("tier") or "") if entry else "",
        "in_deck": in_deck,
        "known": known,
        "is_punct": False,
    }


def _tokenize_ja(
    text: str,
    by_key: dict[str, dict[str, Any]],
    max_len: int,
    known_norm: set[str],
    deck_norm: set[str],
) -> list[dict[str, Any]]:
    tokens: list[dict[str, Any]] = []
    n = len(text)
    i = 0
    max_window = min(max(max_len, 6), 8)

    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if _PURE_PUNCT_RE.match(ch):
            tokens.append(_make_token(ch, "ja", None, known_norm, deck_norm, is_punct=True))
            i += 1
            continue

        # Greedy longest-match in dictionary for multi-char words
        matched_str = ""
        matched_entry = None
        upper = min(n - i, max_window)
        for length in range(upper, 1, -1):
            sub = text[i : i + length]
            if any(c.isspace() or _PURE_PUNCT_RE.match(c) for c in sub):
                continue
            cand = by_key.get(unicodedata.normalize("NFKC", sub).lower())
            if cand is not None:
                matched_str = sub
                matched_entry = cand
                break

        if matched_entry is not None:
            tokens.append(_make_token(matched_str, "ja", matched_entry, known_norm, deck_norm))
            i += len(matched_str)
            continue

        # Single-char particle or kanji in dictionary
        single_entry = by_key.get(unicodedata.normalize("NFKC", ch).lower())
        is_kanji = "\u4e00" <= ch <= "\u9fff"
        if single_entry is not None and (ch in _JA_PARTICLES or is_kanji):
            tokens.append(_make_token(ch, "ja", single_entry, known_norm, deck_norm))
            i += 1
            continue

        # Collect unknown contiguous non-punct run until next dictionary multi-char hit or boundary
        j = i + 1
        while j < n and not text[j].isspace() and not _PURE_PUNCT_RE.match(text[j]):
            if text[j] in _JA_PARTICLES:
                break
            # Stop if a multi-char dictionary entry starts at j
            found_ahead = False
            for length in range(min(n - j, max_window), 1, -1):
                sub = text[j : j + length]
                if by_key.get(unicodedata.normalize("NFKC", sub).lower()) is not None:
                    found_ahead = True
                    break
            if found_ahead:
                break
            j += 1

        chunk = text[i:j]
        try:
            parts = _kks.convert(chunk)
            for p in parts:
                orig = p.get("orig", "")
                if not orig or orig.isspace():
                    continue
                hira = p.get("hira", orig)
                ent = by_key.get(unicodedata.normalize("NFKC", orig).lower())
                tokens.append(
                    _make_token(orig, "ja", ent, known_norm, deck_norm, fallback_reading=hira)
                )
        except Exception:
            tokens.append(_make_token(chunk, "ja", single_entry, known_norm, deck_norm))
        i = j

    return tokens


def _tokenize_zh(
    text: str,
    by_key: dict[str, dict[str, Any]],
    max_len: int,
    known_norm: set[str],
    deck_norm: set[str],
) -> list[dict[str, Any]]:
    tokens: list[dict[str, Any]] = []
    n = len(text)
    i = 0
    max_window = min(max(max_len, 4), 6)

    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if _PURE_PUNCT_RE.match(ch):
            tokens.append(_make_token(ch, "zh", None, known_norm, deck_norm, is_punct=True))
            i += 1
            continue

        matched_str = ""
        matched_entry = None
        for length in range(min(n - i, max_window), 0, -1):
            sub = text[i : i + length]
            if any(c.isspace() or _PURE_PUNCT_RE.match(c) for c in sub):
                continue
            cand = by_key.get(unicodedata.normalize("NFKC", sub).lower())
            if cand is not None:
                matched_str = sub
                matched_entry = cand
                break

        if matched_entry is not None:
            tokens.append(_make_token(matched_str, "zh", matched_entry, known_norm, deck_norm))
            i += len(matched_str)
        else:
            tokens.append(_make_token(ch, "zh", None, known_norm, deck_norm))
            i += 1

    return tokens


def _tokenize_whitespace(
    text: str,
    lang: str,
    by_key: dict[str, dict[str, Any]],
    known_norm: set[str],
    deck_norm: set[str],
) -> list[dict[str, Any]]:
    tokens: list[dict[str, Any]] = []
    for raw_part in _TOKEN_SPLIT_RE.findall(text):
        if not raw_part or raw_part.isspace():
            continue
        if _PURE_PUNCT_RE.match(raw_part):
            tokens.append(_make_token(raw_part, lang, None, known_norm, deck_norm, is_punct=True))
            continue

        m = _EDGE_PUNCT_RE.match(raw_part)
        if m:
            lead, core, trail = m.groups()
            if lead:
                tokens.append(_make_token(lead, lang, None, known_norm, deck_norm, is_punct=True))
            if core:
                _, entry = _lookup_with_stem(core, lang, by_key)
                tokens.append(_make_token(core, lang, entry, known_norm, deck_norm))
            if trail:
                tokens.append(_make_token(trail, lang, None, known_norm, deck_norm, is_punct=True))
        else:
            _, entry = _lookup_with_stem(raw_part, lang, by_key)
            tokens.append(_make_token(raw_part, lang, entry, known_norm, deck_norm))

    return tokens


def tokenize_text(
    text: str,
    target_lang: str,
    known_words: set[str] | None = None,
    deck_words: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Split text into tappable dictionary-enriched tokens for any of the 12 packs.

    Returns a list of dicts with keys:
    ``{surface, lemma, reading, ipa, meaning, pos, tier, in_deck, known, is_punct}``.
    """
    src = text or ""
    if not src.strip():
        return []

    lang = (target_lang or "ja").strip().lower()
    bundle = _load_pack_dict_bundle(lang)
    by_key = bundle["by_key"]
    max_len = bundle["max_len"]
    known_norm = _normalize_word_set(known_words)
    deck_norm = _normalize_word_set(deck_words)

    if lang == "ja":
        return _tokenize_ja(src, by_key, max_len, known_norm, deck_norm)
    if lang == "zh":
        return _tokenize_zh(src, by_key, max_len, known_norm, deck_norm)
    return _tokenize_whitespace(src, lang, by_key, known_norm, deck_norm)


def analyze_immersion_text(
    text: str,
    target_lang: str,
    known_words: set[str] | None = None,
    deck_words: set[str] | None = None,
) -> dict[str, Any]:
    """Tokenize immersion text and compute comprehension stats + up to 15 i+1
    recommended vocabulary items with glosses."""
    lang = (target_lang or "ja").strip().lower()
    tokens = tokenize_text(text, lang, known_words=known_words, deck_words=deck_words)
    by_key = _load_pack_dict_bundle(lang)["by_key"]

    word_tokens = [t for t in tokens if not t["is_punct"]]
    total_words = len(word_tokens)
    known_count = sum(1 for t in word_tokens if t["known"])
    in_deck_count = sum(1 for t in word_tokens if t["in_deck"])
    known_pct = round((known_count / total_words) * 100.0, 1) if total_words > 0 else 0.0

    # Collect unique unknown words with glosses, ranked by Zipf frequency (i+1 utility)
    seen_lemmas: set[str] = set()
    candidates: list[dict[str, Any]] = []
    for tok in word_tokens:
        if tok["known"] or tok["in_deck"]:
            continue
        if not tok["meaning"]:
            continue
        key = unicodedata.normalize("NFKC", tok["lemma"]).lower()
        if key in seen_lemmas:
            continue
        seen_lemmas.add(key)
        raw_entry = by_key.get(key) or {}
        candidates.append({
            "word": tok["lemma"],
            "surface": tok["surface"],
            "reading": tok["reading"],
            "ipa": tok["ipa"],
            "meaning": tok["meaning"],
            "pos": tok["pos"],
            "tier": tok["tier"],
            "zipf": float(raw_entry.get("zipf") or 0.0),
            "example": str(raw_entry.get("example") or ""),
        })

    candidates.sort(key=lambda x: x["zipf"], reverse=True)
    recommended_vocab = candidates[:15]

    return {
        "tokens": tokens,
        "total_words": total_words,
        "known_words": known_count,
        "in_deck_words": in_deck_count,
        "known_pct": known_pct,
        "recommended_vocab": recommended_vocab,
    }


class JapaneseDictionary:
    def __init__(self, db: KotobaDB, pack_registry: Any | None = None):
        self.db = db
        self._pack_registry = pack_registry
        self._jmd = None
        self._jmd_checked = False
        self._lock = threading.Lock()

    def _get_registry(self):
        if self._pack_registry is None:
            try:
                from server.packs import get_default_registry
                self._pack_registry = get_default_registry()
            except Exception:
                self._pack_registry = False
        return self._pack_registry if self._pack_registry else None

    def _get_jamdict(self):
        if self._jmd_checked:
            return self._jmd
        with self._lock:
            if not self._jmd_checked:
                self._jmd_checked = True
                try:
                    from jamdict import Jamdict
                    self._jmd = Jamdict()
                except Exception:
                    self._jmd = None
        return self._jmd

    @property
    def jmdict_available(self) -> bool:
        return self._get_jamdict() is not None

    def _format_pack_entry(self, item: dict[str, Any], lang: str, deck_by_word: dict[str, dict]) -> dict[str, Any]:
        w = str(item.get("word") or "")
        r = str(item.get("reading") or "")
        m = str(item.get("meaning") or "")
        ipa = str(item.get("ipa") or "")
        pos = str(item.get("pos") or "")
        deck_card = deck_by_word.get(w) or self.db.get_vocab_by_word(w)
        return {
            "word": w,
            "kanji_forms": [w],
            "reading": r,
            "ipa": ipa,
            "romaji": r if lang != "ja" else kana_and_romaji(r or w)[1],
            "senses": [{"glosses": [m], "pos": [pos] if pos else []}] if m else [],
            "meaning": m,
            "pos": pos,
            "tier": item.get("tier", ""),
            "rank": item.get("rank"),
            "zipf": item.get("zipf"),
            "example": str(item.get("example") or ""),
            "in_deck": deck_card is not None,
            "srs": {
                "status": deck_card["status"],
                "reps": deck_card["reps"],
                "interval_days": deck_card["interval_days"],
                "due_at": deck_card["due_at"],
            } if deck_card else None,
        }

    def _lookup_pack_dictionary(self, q: str, lang: str, limit: int, deck_by_word: dict[str, dict]) -> list[dict[str, Any]]:
        """Fast O(1) exact lookup + prefix/gloss fallback in packs/<lang>/dictionary.json.gz."""
        packs_dir = None
        reg = self._get_registry()
        if reg is not None and getattr(reg, "packs_dir", None):
            packs_dir = reg.packs_dir

        bundle = _load_pack_dict_bundle(lang, packs_dir=packs_dir)
        by_key = bundle["by_key"]
        entries = bundle["entries"]
        if not by_key:
            return []

        ql = unicodedata.normalize("NFKC", q).lower()
        hits: list[dict[str, Any]] = []
        seen: set[str] = set()

        # 1. O(1) exact or stem match
        exact = by_key.get(ql)
        if exact is not None:
            w = str(exact.get("word") or "")
            if w:
                seen.add(w)
                hits.append(exact)
        else:
            for cand in _candidate_lemmas(ql, lang):
                ent = by_key.get(cand)
                if ent is not None:
                    w = str(ent.get("word") or "")
                    if w and w not in seen:
                        seen.add(w)
                        hits.append(ent)
                        if len(hits) >= limit:
                            break

        # 2. Substring/gloss fallback if we still have room
        if len(hits) < limit:
            for item in entries:
                w = str(item.get("word") or "")
                if not w or w in seen:
                    continue
                r = str(item.get("reading") or "")
                m = str(item.get("meaning") or "")
                if ql in w.lower() or (r and ql in r.lower()) or (m and ql in m.lower()):
                    seen.add(w)
                    hits.append(item)
                    if len(hits) >= limit:
                        break

        return [self._format_pack_entry(item, lang, deck_by_word) for item in hits[:limit]]

    def _lookup_pack_vocab(self, q: str, lang: str, limit: int, deck_by_word: dict[str, dict]) -> list[dict[str, Any]]:
        reg = self._get_registry()
        if reg is None:
            return []
        pack = reg.get_pack(lang)
        if pack is None or not pack.frequency_vocab:
            return []
        ql = q.lower()
        exact: list[dict[str, Any]] = []
        partial: list[dict[str, Any]] = []
        for item in pack.frequency_vocab:
            w = str(item.get("word") or "")
            r = str(item.get("reading") or "")
            m = str(item.get("meaning") or "")
            if not w:
                continue
            wl, rl, ml = w.lower(), r.lower(), m.lower()
            if ql == wl or (rl and ql == rl):
                exact.append(item)
            elif ql in wl or (rl and ql in rl) or (ml and ql in ml):
                partial.append(item)
        hits = (exact + partial)[:limit]
        return [self._format_pack_entry(item, lang, deck_by_word) for item in hits]

    def lookup(self, query: str, limit: int = 5, lang: str = "ja") -> dict[str, Any]:
        q = (query or "").strip()
        lang_code = (lang or "ja").strip().lower()
        if not q:
            return {"query": "", "lang": lang_code, "entries": [], "deck_matches": [], "jmdict_available": self.jmdict_available}

        deck_matches = self.db.list_vocab(query=q, limit=limit)
        deck_by_word = {c["word"]: c for c in deck_matches}
        entries: list[dict[str, Any]] = []
        seen_words: set[str] = set()

        jmd = self._get_jamdict() if lang_code == "ja" else None
        if jmd is not None:
            try:
                res = jmd.lookup(q)
                for e in (res.entries or [])[:limit]:
                    kanji = [k.text for k in (e.kanji_forms or [])]
                    kana = [k.text for k in (e.kana_forms or [])]
                    senses = []
                    for s in (e.senses or [])[:4]:
                        glosses = [g.text for g in (s.gloss or [])]
                        pos = list(s.pos or [])
                        if glosses:
                            senses.append({"glosses": glosses, "pos": pos})
                    headword = kanji[0] if kanji else (kana[0] if kana else q)
                    reading = kana[0] if kana else ""
                    _, romaji = kana_and_romaji(reading or headword)
                    deck_card = deck_by_word.get(headword) or self.db.get_vocab_by_word(headword)
                    seen_words.add(headword)
                    entries.append({
                        "word": headword,
                        "kanji_forms": kanji,
                        "reading": reading,
                        "ipa": "",
                        "romaji": romaji,
                        "senses": senses,
                        "meaning": "; ".join(senses[0]["glosses"]) if senses else "",
                        "in_deck": deck_card is not None,
                        "srs": {
                            "status": deck_card["status"],
                            "reps": deck_card["reps"],
                            "interval_days": deck_card["interval_days"],
                            "due_at": deck_card["due_at"],
                        } if deck_card else None,
                    })
            except Exception:
                pass

        # Search lazily-loaded packs/<lang>/dictionary.json.gz (all 12 languages)
        if len(entries) < limit:
            for item in self._lookup_pack_dictionary(q, lang_code, limit - len(entries), deck_by_word):
                if item["word"] not in seen_words:
                    seen_words.add(item["word"])
                    entries.append(item)

        # Fallback to pack frequency_vocab if needed
        if len(entries) < limit:
            for item in self._lookup_pack_vocab(q, lang_code, limit - len(entries), deck_by_word):
                if item["word"] not in seen_words:
                    seen_words.add(item["word"])
                    entries.append(item)

        # If neither JMdict nor pack dictionary matched, return deck matches or reading
        if not entries and deck_matches:
            for c in deck_matches[:limit]:
                entries.append({
                    "word": c["word"],
                    "kanji_forms": [c["word"]],
                    "reading": c["reading"],
                    "ipa": "",
                    "romaji": c["romaji"],
                    "senses": [{"glosses": [c["meaning"]], "pos": []}] if c["meaning"] else [],
                    "meaning": c["meaning"],
                    "in_deck": True,
                    "srs": {
                        "status": c["status"],
                        "reps": c["reps"],
                        "interval_days": c["interval_days"],
                        "due_at": c["due_at"],
                    },
                })
        elif not entries and lang_code == "ja":
            hira, romaji = kana_and_romaji(q)
            if hira:
                entries.append({
                    "word": q,
                    "kanji_forms": [q],
                    "reading": hira,
                    "ipa": "",
                    "romaji": romaji,
                    "senses": [],
                    "meaning": "",
                    "in_deck": False,
                    "srs": None,
                })

        return {
            "query": q,
            "lang": lang_code,
            "jmdict_available": self.jmdict_available,
            "entries": entries,
            "deck_matches": deck_matches,
        }

    def enrich_vocab_fields(self, word: str, reading: str = "", meaning: str = "", lang: str = "ja") -> tuple[str, str, str]:
        """Fill missing (reading, romaji, meaning) from JMdict, pack dictionary, and pykakasi/pypinyin."""
        r = (reading or "").strip()
        m = (meaning or "").strip()
        lang_code = (lang or "ja").strip().lower()
        if not r or not m:
            res = self.lookup(word, limit=1, lang=lang_code)
            if res["entries"]:
                first = res["entries"][0]
                if not r and first.get("reading"):
                    r = first["reading"]
                if not m and first.get("meaning"):
                    m = first["meaning"]
        if lang_code == "ja":
            hira, romaji = kana_and_romaji(r or word)
            if not r:
                r = hira
            return r, romaji, m
        if lang_code == "zh":
            py = r or _zh_pinyin(word)
            return py, py, m
        return r or word, r or word, m
