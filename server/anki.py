"""Anki (.apkg) and CSV/TSV vocabulary import/export utilities (stdlib only)."""
from __future__ import annotations

import csv
import html
import io
import os
import re
import sqlite3
import tempfile
import zipfile
from typing import Any

_BLOCK_TAG_RE = re.compile(r"<\s*(?:br|div|p|li|tr)\b[^>]*>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_SOUND_TAG_RE = re.compile(r"\[sound:[^\]]+\]", re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"\s+")

_HEADER_ALIASES: dict[str, str] = {
    "word": "word",
    "front": "word",
    "term": "word",
    "expression": "word",
    "vocab": "word",
    "vocabulary": "word",
    "kanji": "word",
    "surface": "word",
    "reading": "reading",
    "kana": "reading",
    "furigana": "reading",
    "pinyin": "reading",
    "pronunciation": "reading",
    "romaji": "reading",
    "ipa": "reading",
    "meaning": "meaning",
    "back": "meaning",
    "definition": "meaning",
    "translation": "meaning",
    "gloss": "meaning",
    "english": "meaning",
    "example": "example",
    "sentence": "example",
    "context": "example",
    "example_sentence": "example",
    "level": "level",
    "tier": "level",
    "jlpt": "level",
    "cefr": "level",
    "hsk": "level",
    "tags": "tags",
    "tag": "tags",
}

EXPORT_FIELDS = ("word", "reading", "meaning", "example", "level", "status", "reps", "due_at")


def _clean_anki_field(raw: str) -> str:
    """Strip HTML tags, Anki [sound:...] markers, and collapse whitespace."""
    if not raw:
        return ""
    text = _SOUND_TAG_RE.sub(" ", raw)
    text = _BLOCK_TAG_RE.sub(" ", text)
    text = _HTML_TAG_RE.sub("", text)
    text = html.unescape(text)
    return _WHITESPACE_RE.sub(" ", text).strip()


def parse_anki_apkg(data: bytes) -> list[dict[str, str]]:
    """Parse an Anki .apkg archive into vocabulary note dicts.

    Extracts ``collection.anki21`` (preferred) or ``collection.anki2`` from the
    zip archive, reads the ``notes`` table (``flds`` split on ``\\x1f``), strips
    HTML tags, and maps the first 1-4 fields to
    ``{word, reading, meaning, example, tags}``.
    """
    if not data:
        return []

    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError(f"Invalid .apkg zip archive: {exc}") from exc

    with zf:
        names = set(zf.namelist())
        db_member = None
        for candidate in ("collection.anki21", "collection.anki2"):
            if candidate in names:
                db_member = candidate
                break
        if db_member is None:
            raise ValueError(
                "No collection.anki21 or collection.anki2 database found in .apkg archive"
            )
        db_bytes = zf.read(db_member)

    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(prefix="kotoba_anki_", suffix=".sqlite", delete=False) as tmp:
            tmp.write(db_bytes)
            tmp_path = tmp.name

        conn = sqlite3.connect(tmp_path)
        try:
            cur = conn.execute("SELECT flds, tags FROM notes")
            rows = cur.fetchall()
        finally:
            conn.close()
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    results: list[dict[str, str]] = []
    for flds_raw, tags_raw in rows:
        parts = [_clean_anki_field(p) for p in str(flds_raw or "").split("\x1f")]
        # Drop trailing empty fields while preserving positional meaning of first 4
        non_empty_len = len(parts)
        while non_empty_len > 0 and not parts[non_empty_len - 1]:
            non_empty_len -= 1
        fields = parts[:non_empty_len]
        if not fields or not fields[0]:
            continue

        word = fields[0]
        reading = ""
        meaning = ""
        example = ""

        if len(fields) == 2:
            # Standard 2-field Front/Back Anki deck
            meaning = fields[1]
        elif len(fields) == 3:
            reading = fields[1]
            meaning = fields[2]
        elif len(fields) >= 4:
            reading = fields[1]
            meaning = fields[2]
            example = fields[3]

        tags = _WHITESPACE_RE.sub(" ", str(tags_raw or "")).strip()
        results.append({
            "word": word,
            "reading": reading,
            "meaning": meaning,
            "example": example,
            "tags": tags,
        })

    return results


def _detect_delimiter(sample: str) -> str:
    lines = [ln for ln in sample.splitlines() if ln.strip()][:10]
    if not lines:
        return ","
    tab_counts = [ln.count("\t") for ln in lines]
    comma_counts = [ln.count(",") for ln in lines]
    if sum(tab_counts) > 0 and sum(tab_counts) >= sum(comma_counts):
        return "\t"
    try:
        dialect = csv.Sniffer().sniff("\n".join(lines), delimiters=",\t")
        return dialect.delimiter
    except csv.Error:
        return "\t" if sum(tab_counts) > sum(comma_counts) else ","


def parse_vocab_csv(text: str) -> list[dict[str, str]]:
    """Parse CSV or TSV vocabulary text into normalized card dicts.

    Auto-detects comma or tab delimiter and handles either an optional header
    row (``word,reading,meaning,example,level,tags`` or common aliases) or
    positional columns.
    """
    cleaned = (text or "").lstrip("\ufeff").strip()
    if not cleaned:
        return []

    delimiter = _detect_delimiter(cleaned)
    reader = csv.reader(io.StringIO(cleaned), delimiter=delimiter)
    raw_rows = [row for row in reader if any(cell.strip() for cell in row)]
    if not raw_rows:
        return []

    first_norm = [c.strip().lower().replace(" ", "_") for c in raw_rows[0]]
    mapped_header = [_HEADER_ALIASES.get(c, "") for c in first_norm]
    has_header = any(mapped_header) and ("word" in mapped_header or sum(bool(x) for x in mapped_header) >= 2)

    data_rows = raw_rows[1:] if has_header else raw_rows
    col_map: dict[str, int] = {}
    if has_header:
        for idx, canonical in enumerate(mapped_header):
            if canonical and canonical not in col_map:
                col_map[canonical] = idx

    results: list[dict[str, str]] = []
    for row in data_rows:
        cells = [c.strip() for c in row]
        if not any(cells) or cells[0].startswith("#"):
            continue

        if has_header:
            word = cells[col_map["word"]] if "word" in col_map and col_map["word"] < len(cells) else ""
            reading = cells[col_map["reading"]] if "reading" in col_map and col_map["reading"] < len(cells) else ""
            meaning = cells[col_map["meaning"]] if "meaning" in col_map and col_map["meaning"] < len(cells) else ""
            example = cells[col_map["example"]] if "example" in col_map and col_map["example"] < len(cells) else ""
            level = cells[col_map["level"]] if "level" in col_map and col_map["level"] < len(cells) else ""
            tags = cells[col_map["tags"]] if "tags" in col_map and col_map["tags"] < len(cells) else ""
        else:
            word = cells[0] if len(cells) >= 1 else ""
            reading = ""
            meaning = ""
            example = ""
            level = ""
            tags = ""
            if len(cells) == 2:
                meaning = cells[1]
            elif len(cells) >= 3:
                reading = cells[1]
                meaning = cells[2]
                if len(cells) >= 4:
                    example = cells[3]
                if len(cells) >= 5:
                    level = cells[4]
                if len(cells) >= 6:
                    tags = cells[5]

        if not word:
            continue

        results.append({
            "word": word,
            "reading": reading,
            "meaning": meaning,
            "example": example,
            "level": level,
            "tags": tags,
        })

    return results


def export_vocab_csv(cards: list[dict[str, Any]]) -> str:
    """Export vocabulary cards to clean UTF-8 CSV with header
    ``word,reading,meaning,example,level,status,reps,due_at``."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(EXPORT_FIELDS)
    for card in cards or []:
        if not isinstance(card, dict):
            continue
        row = []
        for field in EXPORT_FIELDS:
            val = card.get(field)
            if val is None:
                # Support tier fallback for level
                if field == "level":
                    val = card.get("tier") or ""
                else:
                    val = ""
            row.append(str(val))
        writer.writerow(row)
    return buf.getvalue()
