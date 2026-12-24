"""SRT and WebVTT subtitle parser and i+1 sentence miner for Kotoba."""
from __future__ import annotations

import html
import re
import unicodedata
from typing import Any

from server.dictionary import tokenize_text

# Matches SRT (00:01:02,345) and VTT (00:01:02.345 or 01:02.345) cue timing lines
_TIMING_LINE_RE = re.compile(
    r"^\s*"
    r"(?:(?P<sh>\d{1,3}):)?(?P<sm>\d{2}):(?P<ss>\d{2})[.,](?P<sms>\d{1,3})"
    r"\s*-->\s*"
    r"(?:(?P<eh>\d{1,3}):)?(?P<em_>\d{2}):(?P<es>\d{2})[.,](?P<ems>\d{1,3})"
    r"(?:\s+.*)?$"
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_ASS_TAG_RE = re.compile(r"\{[^}]*\}")
_WHITESPACE_RE = re.compile(r"\s+")
_PURE_NUMBER_RE = re.compile(r"^[\d.,:+\-/%]+$")
_VTT_SKIP_PREFIXES = ("WEBVTT", "NOTE", "STYLE", "REGION")


def _to_ms(hours: str | None, minutes: str, seconds: str, millis: str) -> int:
    h = int(hours) if hours else 0
    m = int(minutes)
    s = int(seconds)
    # Normalize 1- or 2-digit fractional seconds (e.g. ".5" -> 500ms, ".25" -> 250ms)
    ms_str = millis.ljust(3, "0")[:3]
    ms = int(ms_str)
    return ((h * 3600 + m * 60 + s) * 1000) + ms


def _clean_cue_text(lines: list[str]) -> str:
    joined = " ".join(line.strip() for line in lines if line.strip())
    if not joined:
        return ""
    # Remove ASS/SSA override tags like {\an8} and HTML/VTT tags like <i>, <c.yellow>, <v Name>
    cleaned = _ASS_TAG_RE.sub("", joined)
    cleaned = _HTML_TAG_RE.sub("", cleaned)
    cleaned = html.unescape(cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    return cleaned


def parse_subtitles(raw_text: str) -> list[dict[str, Any]]:
    """Parse `.srt` or `.vtt` (WebVTT) subtitle content into structured cues.

    Strips HTML and ASS formatting tags, merges multi-line cues, skips cue numbers
    and WebVTT header/NOTE/STYLE/REGION blocks, and returns:
    ``[{ "index": int, "start_ms": int, "end_ms": int, "text": str }]``.
    """
    if not raw_text:
        return []

    # Strip UTF-8 BOM and normalize line endings
    normalized = raw_text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n{2,}", normalized)

    cues: list[dict[str, Any]] = []
    cue_index = 0

    for block in blocks:
        lines = [ln.rstrip() for ln in block.split("\n") if ln.strip() != ""]
        if not lines:
            continue

        first_upper = lines[0].strip().upper()
        if any(first_upper == p or first_upper.startswith(p + " ") or first_upper.startswith(p + "\t") for p in _VTT_SKIP_PREFIXES):
            continue

        # Locate the timing line (may be line 0 in VTT or line 1 after numeric/text cue id)
        timing_idx = -1
        timing_match: re.Match[str] | None = None
        for idx, line in enumerate(lines[:3]):
            m = _TIMING_LINE_RE.match(line)
            if m is not None:
                timing_idx = idx
                timing_match = m
                break

        if timing_match is None:
            continue

        text_lines = lines[timing_idx + 1 :]
        text = _clean_cue_text(text_lines)
        if not text:
            continue

        start_ms = _to_ms(
            timing_match.group("sh"),
            timing_match.group("sm"),
            timing_match.group("ss"),
            timing_match.group("sms"),
        )
        end_ms = _to_ms(
            timing_match.group("eh"),
            timing_match.group("em_"),
            timing_match.group("es"),
            timing_match.group("ems"),
        )
        if end_ms < start_ms:
            end_ms = start_ms

        cue_index += 1
        cues.append(
            {
                "index": cue_index,
                "start_ms": start_ms,
                "end_ms": end_ms,
                "text": text,
            }
        )

    return cues


def _is_content_word(tok: dict[str, Any]) -> bool:
    if tok.get("is_punct"):
        return False
    surface = str(tok.get("surface") or "").strip()
    if not surface:
        return False
    if _PURE_NUMBER_RE.match(surface):
        return False
    return True


def _lemma_key(tok: dict[str, Any]) -> str:
    raw = str(tok.get("lemma") or tok.get("surface") or "").strip()
    return unicodedata.normalize("NFKC", raw).lower()


def mine_i_plus_one_subtitles(
    raw_text: str,
    lang: str,
    known_words: set[str],
    deck_words: set[str],
    max_results: int = 40,
) -> dict[str, Any]:
    """Identify i+1 (and fallback i+2) mineable subtitle cues for a learner.

    Tokenizes each cue with ``server.dictionary.tokenize_text``, counts unique
    unknown non-punct content words per cue, deduplicates candidates by target
    lemma, and returns comprehension statistics alongside mineable candidates.
    """
    cues = parse_subtitles(raw_text)
    lang_code = (lang or "ja").strip().lower()
    known_set = known_words or set()
    deck_set = deck_words or set()
    limit = max(0, int(max_results))

    total_content_words = 0
    known_content_words = 0
    i_plus_one_count = 0

    i1_pool: list[dict[str, Any]] = []
    i2_pool: list[dict[str, Any]] = []

    for cue in cues:
        tokens = tokenize_text(
            cue["text"],
            lang_code,
            known_words=known_set,
            deck_words=deck_set,
        )
        content_tokens = [t for t in tokens if _is_content_word(t)]
        if not content_tokens:
            continue

        total_content_words += len(content_tokens)
        unknown_by_lemma: dict[str, dict[str, Any]] = {}

        for tok in content_tokens:
            if tok.get("known") or tok.get("in_deck"):
                known_content_words += 1
            else:
                key = _lemma_key(tok)
                if key and key not in unknown_by_lemma:
                    unknown_by_lemma[key] = tok

        unknown_count = len(unknown_by_lemma)
        if unknown_count == 1:
            i_plus_one_count += 1
            target = next(iter(unknown_by_lemma.values()))
            i1_pool.append(
                {
                    "start_ms": cue["start_ms"],
                    "end_ms": cue["end_ms"],
                    "sentence": cue["text"],
                    "target_word": str(target.get("surface") or ""),
                    "lemma": str(target.get("lemma") or target.get("surface") or ""),
                    "reading": str(target.get("reading") or ""),
                    "ipa": str(target.get("ipa") or ""),
                    "meaning": str(target.get("meaning") or ""),
                    "pos": str(target.get("pos") or "word"),
                    "unknown_count": 1,
                }
            )
        elif unknown_count == 2:
            # Prefer the target word with a dictionary gloss when picking a candidate from i+2
            targets = list(unknown_by_lemma.values())
            targets.sort(key=lambda t: (bool(t.get("meaning")), len(str(t.get("lemma") or ""))), reverse=True)
            for target in targets:
                i2_pool.append(
                    {
                        "start_ms": cue["start_ms"],
                        "end_ms": cue["end_ms"],
                        "sentence": cue["text"],
                        "target_word": str(target.get("surface") or ""),
                        "lemma": str(target.get("lemma") or target.get("surface") or ""),
                        "reading": str(target.get("reading") or ""),
                        "ipa": str(target.get("ipa") or ""),
                        "meaning": str(target.get("meaning") or ""),
                        "pos": str(target.get("pos") or "word"),
                        "unknown_count": 2,
                    }
                )

    # Prioritize candidates that have a dictionary meaning, preserving chronological order within each group
    i1_pool.sort(key=lambda c: (not bool(c["meaning"]), c["start_ms"]))
    i2_pool.sort(key=lambda c: (not bool(c["meaning"]), c["start_ms"]))

    candidates: list[dict[str, Any]] = []
    seen_lemmas: set[str] = set()

    for cand in i1_pool:
        if len(candidates) >= limit:
            break
        key = unicodedata.normalize("NFKC", cand["lemma"]).strip().lower()
        if not key or key in seen_lemmas:
            continue
        seen_lemmas.add(key)
        candidates.append(cand)

    # Fallback to i+2 when very few i+1 candidates exist
    fallback_threshold = min(limit, 8)
    if len(candidates) < fallback_threshold:
        for cand in i2_pool:
            if len(candidates) >= limit:
                break
            key = unicodedata.normalize("NFKC", cand["lemma"]).strip().lower()
            if not key or key in seen_lemmas:
                continue
            seen_lemmas.add(key)
            candidates.append(cand)

    known_pct = (
        round((known_content_words / total_content_words) * 100.0, 1)
        if total_content_words > 0
        else 0.0
    )

    return {
        "total_cues": len(cues),
        "i_plus_one_count": i_plus_one_count,
        "known_pct": known_pct,
        "candidates": candidates,
    }
