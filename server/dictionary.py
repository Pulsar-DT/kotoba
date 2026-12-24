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
from server.full_dictionary import lookup_full_entry, search_full_dictionary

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

_JA_I_TO_U = {
    "い": "う", "き": "く", "ぎ": "ぐ", "し": "す", "ち": "つ",
    "に": "ぬ", "び": "ぶ", "み": "む", "り": "る",
}
_JA_A_TO_U = {
    "わ": "う", "か": "く", "が": "ぐ", "さ": "す", "た": "つ",
    "な": "ぬ", "ば": "ぶ", "ま": "む", "ら": "る",
}
_JA_E_TO_U = {
    "え": "う", "け": "く", "げ": "ぐ", "せ": "す", "て": "つ",
    "ね": "ぬ", "べ": "ぶ", "め": "む", "れ": "る",
}
_JA_O_TO_U = {
    "お": "う", "こ": "く", "ご": "ぐ", "そ": "す", "と": "つ",
    "の": "ぬ", "ぼ": "ぶ", "も": "む", "ろ": "る",
}

_JA_IRREGULAR_MAP: dict[str, list[tuple[str, str]]] = {
    "します": [("する", "polite")],
    "しました": [("する", "past polite")],
    "しません": [("する", "polite neg")],
    "しませんでした": [("する", "past polite neg")],
    "しない": [("する", "neg")],
    "しなかった": [("する", "past neg")],
    "して": [("する", "te-form")],
    "した": [("する", "past")],
    "している": [("する", "progressive")],
    "していた": [("する", "past progressive")],
    "してる": [("する", "progressive")],
    "してた": [("する", "past progressive")],
    "される": [("する", "passive")],
    "させる": [("する", "causative")],
    "できる": [("する", "potential")],
    "きます": [("くる", "polite"), ("来る", "polite")],
    "きました": [("くる", "past polite"), ("来る", "past polite")],
    "きません": [("くる", "polite neg"), ("来る", "polite neg")],
    "きませんでした": [("くる", "past polite neg"), ("来る", "past polite neg")],
    "こない": [("くる", "neg"), ("来る", "neg")],
    "こなかった": [("くる", "past neg"), ("来る", "past neg")],
    "きて": [("くる", "te-form"), ("来る", "te-form")],
    "きた": [("くる", "past"), ("来る", "past")],
    "こられる": [("くる", "passive/potential"), ("来る", "passive/potential")],
    "こさせる": [("くる", "causative"), ("来る", "causative")],
    "来ます": [("来る", "polite")],
    "来ました": [("来る", "past polite")],
    "来ません": [("来る", "polite neg")],
    "来ませんでした": [("来る", "past polite neg")],
    "来ない": [("来る", "neg")],
    "来なかった": [("来る", "past neg")],
    "来て": [("来る", "te-form")],
    "来た": [("来る", "past")],
    "来られる": [("来る", "passive/potential")],
    "来させる": [("来る", "causative")],
    "行って": [("行く", "te-form")],
    "行った": [("行く", "past")],
    "行っている": [("行く", "progressive")],
    "行っていた": [("行く", "past progressive")],
    "よかった": [("いい", "i-adj past"), ("良い", "i-adj past")],
    "よくない": [("いい", "i-adj neg"), ("良い", "i-adj neg")],
    "よくなかった": [("いい", "i-adj past neg"), ("良い", "i-adj past neg")],
    "よくて": [("いい", "i-adj te-form"), ("良い", "i-adj te-form")],
}


def _ja_expand_i_stem(stem: str) -> list[str]:
    out: list[str] = []
    if not stem:
        return out
    out.append(stem + "る")
    last = stem[-1]
    if last in _JA_I_TO_U:
        out.append(stem[:-1] + _JA_I_TO_U[last])
    if last == "し" and len(stem) >= 2:
        out.append(stem[:-1] + "する")
    if last == "き" and len(stem) >= 2:
        out.append(stem[:-1] + "くる")
    if last == "来":
        out.append(stem + "る")
    return out


def _ja_expand_a_stem(stem: str) -> list[str]:
    out: list[str] = []
    if not stem:
        return out
    out.append(stem + "る")
    last = stem[-1]
    if last in _JA_A_TO_U:
        out.append(stem[:-1] + _JA_A_TO_U[last])
    if last == "し" and len(stem) >= 2:
        out.append(stem[:-1] + "する")
    if last == "こ" and len(stem) >= 2:
        out.append(stem[:-1] + "くる")
    if last == "来":
        out.append(stem + "る")
    return out


def _ja_expand_te_ta(surface: str) -> list[tuple[str, str]]:
    """Expand te/ta/de/da endings into dictionary-form candidates."""
    out: list[tuple[str, str]] = []
    if len(surface) < 2:
        return out

    is_past = surface.endswith(("た", "だ"))
    tag = "past" if is_past else "te-form"

    if surface.endswith(("って", "った")) and len(surface) >= 3:
        stem = surface[:-2]
        out.extend([(stem + "う", tag), (stem + "つ", tag), (stem + "る", tag)])
    if surface.endswith(("いて", "いた")) and len(surface) >= 3:
        stem = surface[:-2]
        out.append((stem + "く", tag))
    if surface.endswith(("いで", "いだ")) and len(surface) >= 3:
        stem = surface[:-2]
        out.append((stem + "ぐ", tag))
    if surface.endswith(("して", "した")) and len(surface) >= 3:
        stem = surface[:-2]
        out.append((stem + "す", tag))
        out.append((stem + "する", tag))
    if surface.endswith(("んで", "んだ")) and len(surface) >= 3:
        stem = surface[:-2]
        out.extend([(stem + "む", tag), (stem + "ぶ", tag), (stem + "ぬ", tag)])
    if surface.endswith(("て", "た")) and len(surface) >= 2:
        stem = surface[:-1]
        out.append((stem + "る", tag))
    return out


def _ja_deconjugate(surface: str) -> list[tuple[str, str]]:
    """Rule-based Japanese verb and adjective deconjugator.

    Returns ordered ``(candidate_dictionary_form, grammar_tag)`` pairs.
    """
    s = unicodedata.normalize("NFKC", (surface or "").strip())
    if len(s) < 2:
        return []

    results: list[tuple[str, str]] = []
    seen: set[str] = set()

    def _add(cand: str, tag: str) -> None:
        if cand and cand != s and cand not in seen:
            seen.add(cand)
            results.append((cand, tag))

    # 0. Irregular exact forms
    for cand, tag in _JA_IRREGULAR_MAP.get(s, ()):
        _add(cand, tag)

    # 1. Polite forms (longest first)
    for suf, tag in (
        ("ませんでした", "past polite neg"),
        ("ました", "past polite"),
        ("ません", "polite neg"),
        ("ましょう", "polite volitional"),
        ("ます", "polite"),
    ):
        if s.endswith(suf) and len(s) > len(suf):
            stem = s[:-len(suf)]
            for cand in _ja_expand_i_stem(stem):
                _add(cand, tag)

    # 2. Progressive forms (ている/ていた/てる/てた/でいる/でいた/でる/でた + polite)
    for suf, te_ch, tag in (
        ("ていませんでした", "て", "past polite neg progressive"),
        ("ていました", "て", "past polite progressive"),
        ("ていません", "て", "polite neg progressive"),
        ("ています", "て", "polite progressive"),
        ("ていた", "て", "past progressive"),
        ("ている", "て", "progressive"),
        ("てた", "て", "past progressive"),
        ("てる", "て", "progressive"),
        ("でいませんでした", "で", "past polite neg progressive"),
        ("でいました", "で", "past polite progressive"),
        ("でいません", "で", "polite neg progressive"),
        ("でいます", "で", "polite progressive"),
        ("でいた", "で", "past progressive"),
        ("でいる", "で", "progressive"),
        ("でた", "で", "past progressive"),
        ("でる", "で", "progressive"),
    ):
        if s.endswith(suf) and len(s) > len(suf):
            te_form = s[:-len(suf)] + te_ch
            for cand, _ in _ja_expand_te_ta(te_form):
                _add(cand, tag)

    # 3. i-adjective inflections (longest first)
    for suf, tag in (
        ("くなかった", "i-adj past neg"),
        ("くない", "i-adj neg"),
        ("ければ", "i-adj conditional"),
        ("かった", "i-adj past"),
        ("くて", "i-adj te-form"),
    ):
        if s.endswith(suf) and len(s) > len(suf):
            _add(s[:-len(suf)] + "い", tag)

    # 4. Plain negative / past negative verb forms
    for suf, tag in (
        ("なかった", "past neg"),
        ("なければ", "neg conditional"),
        ("なくて", "neg te-form"),
        ("ない", "neg"),
    ):
        if s.endswith(suf) and len(s) > len(suf):
            stem = s[:-len(suf)]
            for cand in _ja_expand_a_stem(stem):
                _add(cand, tag)

    # 5. Desiderative (たい / たかった / たくない)
    for suf, tag in (
        ("たくなかった", "desiderative past neg"),
        ("たかった", "desiderative past"),
        ("たくない", "desiderative neg"),
        ("たい", "desiderative"),
    ):
        if s.endswith(suf) and len(s) > len(suf):
            stem = s[:-len(suf)]
            for cand in _ja_expand_i_stem(stem):
                _add(cand, tag)

    # 6. Causative / Passive / Potential
    if s.endswith("させられる") and len(s) > 5:
        for cand in _ja_expand_a_stem(s[:-5]):
            _add(cand, "causative-passive")
    if s.endswith("られる") and len(s) > 3:
        stem = s[:-3]
        _add(stem + "る", "passive/potential")
        if stem.endswith("こ"):
            _add(stem[:-1] + "くる", "passive/potential")
    if s.endswith("させる") and len(s) > 3:
        stem = s[:-3]
        _add(stem + "る", "causative")
        if stem.endswith("こ"):
            _add(stem[:-1] + "くる", "causative")
    if s.endswith("れる") and len(s) > 2:
        stem = s[:-2]
        last = stem[-1]
        if last in _JA_A_TO_U:
            _add(stem[:-1] + _JA_A_TO_U[last], "passive")
        if last == "さ" and len(stem) >= 2:
            _add(stem[:-1] + "する", "passive")
    if s.endswith("せる") and len(s) > 2:
        stem = s[:-2]
        last = stem[-1]
        if last in _JA_A_TO_U:
            _add(stem[:-1] + _JA_A_TO_U[last], "causative")

    # 7. Te / Ta forms
    for cand, tag in _ja_expand_te_ta(s):
        _add(cand, tag)

    # 8. Conditional (れば / ば)
    if s.endswith("れば") and len(s) > 2:
        _add(s[:-2] + "る", "conditional")
    elif s.endswith("ば") and len(s) > 2:
        stem = s[:-1]
        if stem[-1] in _JA_E_TO_U:
            _add(stem[:-1] + _JA_E_TO_U[stem[-1]], "conditional")

    # 9. Volitional (よう / o-row + う)
    if s.endswith("よう") and len(s) > 2:
        _add(s[:-2] + "る", "volitional")
    elif s.endswith("う") and len(s) > 2:
        stem = s[:-1]
        if stem[-1] in _JA_O_TO_U:
            _add(stem[:-1] + _JA_O_TO_U[stem[-1]], "volitional")

    # 10. Godan potential (e-row + る)
    if s.endswith("る") and len(s) >= 3 and s[-2] in _JA_E_TO_U:
        _add(s[:-2] + _JA_E_TO_U[s[-2]], "potential")

    return results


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


def _tag_entry(entry: dict[str, Any], source_tier: str, inflection: str = "") -> dict[str, Any]:
    out = dict(entry)
    out["source_tier"] = source_tier
    if inflection:
        out["inflection"] = inflection
    elif "inflection" not in out:
        out["inflection"] = ""
    return out


def _lookup_with_stem(
    surface: str,
    lang: str,
    by_key: dict[str, dict[str, Any]],
    full_dir: Path | str | None = None,
) -> tuple[str, dict[str, Any] | None]:
    """Layered lookup:
    1. Common pack dictionary (exact, then deconjugated/stemmed) -> ``source_tier="common"``
    2. Full SQLite dictionary (exact/forms, then deconjugated/stemmed) -> ``source_tier="full"``
    """
    norm = unicodedata.normalize("NFKC", surface).lower()
    if not norm:
        return surface, None

    # Tier 1: Common pack dictionary (in-RAM, O(1))
    entry = by_key.get(norm)
    if entry is not None:
        return str(entry.get("word") or surface), _tag_entry(entry, "common")

    if lang == "ja":
        for cand, tag in _ja_deconjugate(surface):
            cn = unicodedata.normalize("NFKC", cand).lower()
            entry = by_key.get(cn)
            if entry is not None:
                return str(entry.get("word") or cand), _tag_entry(entry, "common", inflection=tag)
    else:
        for cand in _candidate_lemmas(norm, lang):
            entry = by_key.get(cand)
            if entry is not None:
                return str(entry.get("word") or cand), _tag_entry(entry, "common")

    # Tier 2: Full SQLite dictionary (exact, reading, forms)
    full_entry, form_tag = lookup_full_entry(lang, surface, full_dir=full_dir)
    if full_entry is not None:
        return str(full_entry.get("word") or surface), _tag_entry(full_entry, "full", inflection=form_tag)

    if lang == "ja":
        for cand, tag in _ja_deconjugate(surface):
            full_entry, form_tag = lookup_full_entry(lang, cand, full_dir=full_dir)
            if full_entry is not None:
                return str(full_entry.get("word") or cand), _tag_entry(
                    full_entry, "full", inflection=tag or form_tag
                )
    else:
        for cand in _candidate_lemmas(norm, lang):
            full_entry, form_tag = lookup_full_entry(lang, cand, full_dir=full_dir)
            if full_entry is not None:
                return str(full_entry.get("word") or cand), _tag_entry(
                    full_entry, "full", inflection=form_tag
                )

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
            "source_tier": "",
            "inflection": "",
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
        "source_tier": str(entry.get("source_tier") or ("common" if entry else "")) if entry else "",
        "inflection": str(entry.get("inflection") or "") if entry else "",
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
    max_window = min(max(max_len, 6), 10)

    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if _PURE_PUNCT_RE.match(ch):
            tokens.append(_make_token(ch, "ja", None, known_norm, deck_norm, is_punct=True))
            i += 1
            continue

        # Greedy longest-match across common pack, deconjugation, and full dictionary
        matched_str = ""
        matched_entry = None
        upper = min(n - i, max_window)
        for length in range(upper, 1, -1):
            sub = text[i : i + length]
            if any(c.isspace() or _PURE_PUNCT_RE.match(c) for c in sub):
                continue
            sub_norm = unicodedata.normalize("NFKC", sub).lower()
            cand = by_key.get(sub_norm)
            if cand is not None:
                matched_str = sub
                matched_entry = _tag_entry(cand, "common")
                break
            if ch not in _JA_PARTICLES:
                for stem, tag in _ja_deconjugate(sub):
                    ent = by_key.get(unicodedata.normalize("NFKC", stem).lower())
                    if ent is not None:
                        matched_str = sub
                        matched_entry = _tag_entry(ent, "common", inflection=tag)
                        break
                if matched_entry is not None:
                    break
                full_ent, ftag = lookup_full_entry("ja", sub)
                if full_ent is not None:
                    matched_str = sub
                    matched_entry = _tag_entry(full_ent, "full", inflection=ftag)
                    break
                for stem, tag in _ja_deconjugate(sub):
                    full_ent, ftag = lookup_full_entry("ja", stem)
                    if full_ent is not None:
                        matched_str = sub
                        matched_entry = _tag_entry(full_ent, "full", inflection=tag or ftag)
                        break
                if matched_entry is not None:
                    break

        if matched_entry is not None:
            tokens.append(_make_token(matched_str, "ja", matched_entry, known_norm, deck_norm))
            i += len(matched_str)
            continue

        # Single-char particle or kanji in common/full dictionary
        single_entry = by_key.get(unicodedata.normalize("NFKC", ch).lower())
        if single_entry is not None:
            single_entry = _tag_entry(single_entry, "common")
        is_kanji = "\u4e00" <= ch <= "\u9fff"
        if single_entry is None and is_kanji:
            full_ent, ftag = lookup_full_entry("ja", ch)
            if full_ent is not None:
                single_entry = _tag_entry(full_ent, "full", inflection=ftag)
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
                _, ent = _lookup_with_stem(orig, "ja", by_key)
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
        upper = min(n - i, max_window)
        for length in range(upper, 0, -1):
            sub = text[i : i + length]
            if any(c.isspace() or _PURE_PUNCT_RE.match(c) for c in sub):
                continue
            cand = by_key.get(unicodedata.normalize("NFKC", sub).lower())
            if cand is not None:
                matched_str = sub
                matched_entry = _tag_entry(cand, "common")
                break

        if matched_entry is None:
            for length in range(upper, 0, -1):
                sub = text[i : i + length]
                if any(c.isspace() or _PURE_PUNCT_RE.match(c) for c in sub):
                    continue
                full_ent, ftag = lookup_full_entry("zh", sub)
                if full_ent is not None:
                    matched_str = sub
                    matched_entry = _tag_entry(full_ent, "full", inflection=ftag)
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


def search_dictionary(
    query: str,
    lang: str = "ja",
    limit: int = 30,
    scope: str = "both",
    packs_dir: Path | None = None,
    full_dir: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Stateless layered dictionary search supporting ``scope`` in ``{"common", "full", "both"}``."""
    q = (query or "").strip()
    lang_code = (lang or "ja").strip().lower()
    scope_norm = (scope or "both").strip().lower()
    if scope_norm not in ("common", "full", "both"):
        scope_norm = "both"
    if not q or limit <= 0:
        return []

    ql = unicodedata.normalize("NFKC", q).lower()
    results: list[dict[str, Any]] = []
    seen: set[str] = set()

    if scope_norm in ("common", "both"):
        bundle = _load_pack_dict_bundle(lang_code, packs_dir=packs_dir)
        by_key = bundle["by_key"]
        entries = bundle["entries"]

        exact = by_key.get(ql)
        if exact is not None:
            w = str(exact.get("word") or "")
            if w and w not in seen:
                seen.add(w)
                results.append(_tag_entry(exact, "common"))
        elif lang_code == "ja":
            for cand, tag in _ja_deconjugate(q):
                ent = by_key.get(unicodedata.normalize("NFKC", cand).lower())
                if ent is not None:
                    w = str(ent.get("word") or "")
                    if w and w not in seen:
                        seen.add(w)
                        results.append(_tag_entry(ent, "common", inflection=tag))
                        if len(results) >= limit:
                            break
        else:
            for cand in _candidate_lemmas(ql, lang_code):
                ent = by_key.get(cand)
                if ent is not None:
                    w = str(ent.get("word") or "")
                    if w and w not in seen:
                        seen.add(w)
                        results.append(_tag_entry(ent, "common"))
                        if len(results) >= limit:
                            break

        if len(results) < limit:
            for item in entries:
                w = str(item.get("word") or "")
                if not w or w in seen:
                    continue
                r = str(item.get("reading") or "")
                m = str(item.get("meaning") or "")
                if ql in w.lower() or (r and ql in r.lower()) or (m and ql in m.lower()):
                    seen.add(w)
                    results.append(_tag_entry(item, "common"))
                    if len(results) >= limit:
                        break

    if scope_norm in ("full", "both") and len(results) < limit:
        full_exact, ftag = lookup_full_entry(lang_code, q, full_dir=full_dir)
        if full_exact is not None:
            w = str(full_exact.get("word") or "")
            if w and w not in seen:
                seen.add(w)
                results.append(_tag_entry(full_exact, "full", inflection=ftag))
        elif lang_code == "ja":
            for cand, tag in _ja_deconjugate(q):
                fe, ft = lookup_full_entry(lang_code, cand, full_dir=full_dir)
                if fe is not None:
                    w = str(fe.get("word") or "")
                    if w and w not in seen:
                        seen.add(w)
                        results.append(_tag_entry(fe, "full", inflection=tag or ft))
                        if len(results) >= limit:
                            break
        else:
            for cand in _candidate_lemmas(ql, lang_code):
                fe, ft = lookup_full_entry(lang_code, cand, full_dir=full_dir)
                if fe is not None:
                    w = str(fe.get("word") or "")
                    if w and w not in seen:
                        seen.add(w)
                        results.append(_tag_entry(fe, "full", inflection=ft))
                        if len(results) >= limit:
                            break

        if len(results) < limit:
            for item in search_full_dictionary(lang_code, q, limit=limit - len(results), full_dir=full_dir):
                w = str(item.get("word") or "")
                if w and w not in seen:
                    seen.add(w)
                    results.append(_tag_entry(item, "full", inflection=str(item.get("inflection") or "")))
                    if len(results) >= limit:
                        break

    return results[:limit]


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

    def _format_pack_entry(
        self,
        item: dict[str, Any],
        lang: str,
        deck_by_word: dict[str, dict],
        source_tier: str | None = None,
        inflection: str | None = None,
    ) -> dict[str, Any]:
        w = str(item.get("word") or "")
        r = str(item.get("reading") or "")
        m = str(item.get("meaning") or "")
        ipa = str(item.get("ipa") or "")
        pos = str(item.get("pos") or "")
        tier_src = source_tier if source_tier is not None else str(item.get("source_tier") or "common")
        infl = inflection if inflection is not None else str(item.get("inflection") or "")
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
            "source_tier": tier_src,
            "inflection": infl,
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
        """Fast O(1) exact lookup + deconjugation/stem + prefix/gloss fallback in packs/<lang>/dictionary.json.gz."""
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

        # 1. O(1) exact or deconjugated/stem match
        exact = by_key.get(ql)
        if exact is not None:
            w = str(exact.get("word") or "")
            if w:
                seen.add(w)
                hits.append(_tag_entry(exact, "common"))
        elif lang == "ja":
            for cand, tag in _ja_deconjugate(q):
                ent = by_key.get(unicodedata.normalize("NFKC", cand).lower())
                if ent is not None:
                    w = str(ent.get("word") or "")
                    if w and w not in seen:
                        seen.add(w)
                        hits.append(_tag_entry(ent, "common", inflection=tag))
                        if len(hits) >= limit:
                            break
        else:
            for cand in _candidate_lemmas(ql, lang):
                ent = by_key.get(cand)
                if ent is not None:
                    w = str(ent.get("word") or "")
                    if w and w not in seen:
                        seen.add(w)
                        hits.append(_tag_entry(ent, "common"))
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
                    hits.append(_tag_entry(item, "common"))
                    if len(hits) >= limit:
                        break

        return [self._format_pack_entry(item, lang, deck_by_word, source_tier="common") for item in hits[:limit]]

    def _lookup_full_dictionary(
        self,
        q: str,
        lang: str,
        limit: int,
        deck_by_word: dict[str, dict],
        full_dir: Path | str | None = None,
    ) -> list[dict[str, Any]]:
        """Query the Tier-2 full SQLite FTS5 dictionary (exact, forms, deconjugated, FTS5)."""
        if limit <= 0:
            return []
        ql = unicodedata.normalize("NFKC", q).lower()
        hits: list[dict[str, Any]] = []
        seen: set[str] = set()

        exact, ftag = lookup_full_entry(lang, q, full_dir=full_dir)
        if exact is not None:
            w = str(exact.get("word") or "")
            if w:
                seen.add(w)
                hits.append(_tag_entry(exact, "full", inflection=ftag))
        elif lang == "ja":
            for cand, tag in _ja_deconjugate(q):
                ent, ft = lookup_full_entry(lang, cand, full_dir=full_dir)
                if ent is not None:
                    w = str(ent.get("word") or "")
                    if w and w not in seen:
                        seen.add(w)
                        hits.append(_tag_entry(ent, "full", inflection=tag or ft))
                        if len(hits) >= limit:
                            break
        else:
            for cand in _candidate_lemmas(ql, lang):
                ent, ft = lookup_full_entry(lang, cand, full_dir=full_dir)
                if ent is not None:
                    w = str(ent.get("word") or "")
                    if w and w not in seen:
                        seen.add(w)
                        hits.append(_tag_entry(ent, "full", inflection=ft))
                        if len(hits) >= limit:
                            break

        if len(hits) < limit:
            for item in search_full_dictionary(lang, q, limit=limit - len(hits), full_dir=full_dir):
                w = str(item.get("word") or "")
                if w and w not in seen:
                    seen.add(w)
                    hits.append(_tag_entry(item, "full", inflection=str(item.get("inflection") or "")))
                    if len(hits) >= limit:
                        break

        return [self._format_pack_entry(item, lang, deck_by_word, source_tier="full") for item in hits[:limit]]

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

    def lookup(
        self,
        query: str,
        limit: int = 5,
        lang: str = "ja",
        scope: str = "both",
        full_dir: Path | str | None = None,
    ) -> dict[str, Any]:
        q = (query or "").strip()
        lang_code = (lang or "ja").strip().lower()
        scope_norm = (scope or "both").strip().lower()
        if scope_norm not in ("common", "full", "both"):
            scope_norm = "both"

        if not q:
            return {
                "query": "",
                "lang": lang_code,
                "scope": scope_norm,
                "entries": [],
                "deck_matches": [],
                "jmdict_available": self.jmdict_available,
            }

        deck_matches = self.db.list_vocab(query=q, limit=limit)
        deck_by_word = {c["word"]: c for c in deck_matches}
        entries: list[dict[str, Any]] = []
        seen_words: set[str] = set()

        # 1. Common pack dictionary (fast in-RAM)
        if scope_norm in ("common", "both") and len(entries) < limit:
            for item in self._lookup_pack_dictionary(q, lang_code, limit - len(entries), deck_by_word):
                if item["word"] not in seen_words:
                    seen_words.add(item["word"])
                    entries.append(item)

        # 2. Full SQLite FTS5 dictionary (Tier 2)
        if scope_norm in ("full", "both") and len(entries) < limit:
            for item in self._lookup_full_dictionary(q, lang_code, limit - len(entries), deck_by_word, full_dir=full_dir):
                if item["word"] not in seen_words:
                    seen_words.add(item["word"])
                    entries.append(item)

        # 3. Live JMdict fallback for Japanese when full scope is enabled
        jmd = self._get_jamdict() if (lang_code == "ja" and scope_norm in ("full", "both") and len(entries) < limit) else None
        if jmd is not None:
            try:
                res = jmd.lookup(q)
                for e in (res.entries or [])[:limit]:
                    if len(entries) >= limit:
                        break
                    kanji = [k.text for k in (e.kanji_forms or [])]
                    kana = [k.text for k in (e.kana_forms or [])]
                    senses = []
                    for s in (e.senses or [])[:4]:
                        glosses = [g.text for g in (s.gloss or [])]
                        pos = list(s.pos or [])
                        if glosses:
                            senses.append({"glosses": glosses, "pos": pos})
                    headword = kanji[0] if kanji else (kana[0] if kana else q)
                    if headword in seen_words:
                        continue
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
                        "source_tier": "full",
                        "inflection": "",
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

        # 4. Fallback to pack frequency_vocab if needed
        if scope_norm in ("common", "both") and len(entries) < limit:
            for item in self._lookup_pack_vocab(q, lang_code, limit - len(entries), deck_by_word):
                if item["word"] not in seen_words:
                    seen_words.add(item["word"])
                    entries.append(item)

        # If neither JMdict nor pack/full dictionary matched, return deck matches or reading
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
                    "source_tier": "common",
                    "inflection": "",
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
                    "source_tier": "",
                    "inflection": "",
                    "in_deck": False,
                    "srs": None,
                })

        return {
            "query": q,
            "lang": lang_code,
            "scope": scope_norm,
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
