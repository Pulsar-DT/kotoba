"""Full offline SQLite FTS5 dictionaries (Tier 2) with inflected forms lookup.

Each language's full dictionary lives at ``data/dictionaries/<lang>.sqlite``
(configurable via ``KOTOBA_FULL_DICT_DIR`` or explicit ``full_dir`` argument).

Schema:
- ``entries``: headwords with normalized word/reading, IPA, meaning, POS, example, freq_rank
- ``forms``: inflected/conjugated forms mapped to ``entry_id`` + grammatical ``tag``
- ``entries_fts``: FTS5 virtual table over ``(word, reading, meaning)`` for fast search
- ``meta``: build metadata (``source``, ``built_at``, ``entry_count``, ``form_count``)
"""
from __future__ import annotations

import gzip
import json
import os
import re
import sqlite3
import tempfile
import threading
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

_REPO_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_PACKS_DIR = _REPO_ROOT / "packs"
_DEFAULT_FULL_DIR = _REPO_ROOT / "data" / "dictionaries"

ALL_PACK_LANGS: tuple[str, ...] = (
    "ar", "de", "es", "fr", "hi", "it", "ko", "pt", "ru", "ja", "zh", "en",
)

KAIKKI_LANG_NAMES: dict[str, str] = {
    "ar": "Arabic",
    "de": "German",
    "en": "English",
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
CEDICT_LINE_RE = re.compile(r"^(\S+)\s+(\S+)\s+\[([^\]]+)\]\s+/(.+)/\s*$")
_WHITESPACE_RE = re.compile(r"\s+")
_FTS_TOKEN_RE = re.compile(r"[\w]+", re.UNICODE)

# Cached read-only connections: str(path) -> (sqlite3.Connection, threading.Lock)
_CONN_CACHE_LOCK = threading.Lock()
_CONN_CACHE: dict[str, tuple[sqlite3.Connection, threading.Lock]] = {}

# Cached common pack counts: (str(packs_dir), lang) -> int
_COMMON_COUNT_CACHE: dict[tuple[str, str], int] = {}

# Background install state: lang -> status dict
_INSTALL_LOCK = threading.Lock()
_INSTALL_STATUS: dict[str, dict[str, Any]] = {}


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", (text or "").strip()).lower()


def _clean_text(text: str, max_len: int = 180) -> str:
    t = _WHITESPACE_RE.sub(" ", (text or "").strip())
    if len(t) > max_len:
        cut = t[:max_len].rsplit(" ", 1)[0].rstrip(",;:")
        t = cut if len(cut) >= max_len // 2 else t[:max_len].rstrip(",;:")
    return t


def _resolve_full_dir(base_dir: Path | str | None = None) -> Path:
    if base_dir is not None:
        return Path(base_dir)
    env_dir = os.environ.get("KOTOBA_FULL_DICT_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    return _DEFAULT_FULL_DIR


def get_full_dict_path(lang: str, base_dir: Path | str | None = None) -> Path:
    """Return the path to ``<full_dir>/<lang>.sqlite``."""
    lang_code = (lang or "ja").strip().lower()
    return _resolve_full_dir(base_dir) / f"{lang_code}.sqlite"


def _close_cached_conn(path: Path) -> None:
    key = str(path.resolve())
    with _CONN_CACHE_LOCK:
        item = _CONN_CACHE.pop(key, None)
    if item is not None:
        conn, lock = item
        with lock:
            try:
                conn.close()
            except Exception:
                pass


def _get_ro_conn(path: Path) -> tuple[sqlite3.Connection, threading.Lock] | None:
    if not path.is_file():
        _close_cached_conn(path)
        return None
    key = str(path.resolve())
    with _CONN_CACHE_LOCK:
        cached = _CONN_CACHE.get(key)
        if cached is not None:
            return cached
        try:
            conn = sqlite3.connect(
                f"file:{path.resolve()}?mode=ro",
                uri=True,
                check_same_thread=False,
            )
            conn.row_factory = sqlite3.Row
            pair = (conn, threading.Lock())
            _CONN_CACHE[key] = pair
            return pair
        except Exception:
            return None


def _row_to_entry(row: sqlite3.Row, inflection: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {
        "word": row["word"],
        "reading": row["reading"] or "",
        "ipa": row["ipa"] or "",
        "meaning": row["meaning"] or "",
        "pos": row["pos"] or "word",
        "example": row["example"] or "",
        "freq_rank": int(row["freq_rank"] or 0),
        "source_tier": "full",
    }
    if inflection:
        out["inflection"] = inflection
    return out


def _get_common_count(lang: str, packs_dir: Path) -> int:
    key = (str(packs_dir.resolve()), lang)
    if key in _COMMON_COUNT_CACHE:
        return _COMMON_COUNT_CACHE[key]
    count = 0
    gz_path = packs_dir / lang / "dictionary.json.gz"
    if gz_path.is_file():
        try:
            raw = json.loads(gzip.decompress(gz_path.read_bytes()).decode("utf-8"))
            if isinstance(raw, list):
                count = len(raw)
        except Exception:
            count = 0
    if count == 0:
        fv_path = packs_dir / lang / "frequency_vocab.json"
        if fv_path.is_file():
            try:
                raw = json.loads(fv_path.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    count = len(raw)
            except Exception:
                count = 0
    _COMMON_COUNT_CACHE[key] = count
    return count


def _read_db_meta(path: Path) -> dict[str, str]:
    pair = _get_ro_conn(path)
    if pair is None:
        return {}
    conn, lock = pair
    try:
        with lock:
            rows = conn.execute("SELECT key, value FROM meta").fetchall()
            return {str(r["key"]): str(r["value"]) for r in rows}
    except Exception:
        return {}


def get_install_status(lang: str) -> dict[str, Any]:
    """Return current background installation status for ``lang``."""
    lang_code = (lang or "ja").strip().lower()
    with _INSTALL_LOCK:
        st = _INSTALL_STATUS.get(lang_code)
        if st is None:
            return {
                "lang": lang_code,
                "installing": False,
                "status": "idle",
                "progress": "",
                "error": "",
            }
        return dict(st)


def list_dictionary_statuses(
    packs_dir: Path | str | None = None,
    full_dir: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Return status metadata for all 12 language packs (Common + Full tiers)."""
    p_dir = Path(packs_dir) if packs_dir is not None else _DEFAULT_PACKS_DIR
    statuses: list[dict[str, Any]] = []

    for lang in ALL_PACK_LANGS:
        common_count = _get_common_count(lang, p_dir)
        db_path = get_full_dict_path(lang, base_dir=full_dir)
        installed = db_path.is_file()
        full_count = 0
        full_forms_count = 0
        full_size_bytes = 0
        full_source = ""

        if installed:
            try:
                full_size_bytes = db_path.stat().st_size
            except OSError:
                full_size_bytes = 0
            meta = _read_db_meta(db_path)
            try:
                full_count = int(meta.get("entry_count") or 0)
            except ValueError:
                full_count = 0
            try:
                full_forms_count = int(meta.get("form_count") or 0)
            except ValueError:
                full_forms_count = 0
            full_source = meta.get("source", "")

        inst = get_install_status(lang)
        installing = bool(inst.get("installing"))
        install_status = str(inst.get("progress") or inst.get("status") or "idle")
        if inst.get("error"):
            install_status = f"error: {inst['error']}"
        elif not installing and installed and install_status == "idle":
            install_status = "installed"

        statuses.append({
            "lang": lang,
            "common_count": common_count,
            "full_installed": installed,
            "full_count": full_count,
            "full_forms_count": full_forms_count,
            "full_size_bytes": full_size_bytes,
            "full_source": full_source,
            "installing": installing,
            "install_status": install_status,
        })

    return statuses


def lookup_full_entry(
    lang: str,
    word: str,
    full_dir: Path | str | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Look up ``word`` in the full SQLite dictionary for ``lang``.

    Lookup order:
    1. Exact match on ``entries.word_norm``
    2. For ``ja``, exact match on ``entries.reading_norm``
    3. Exact match on ``forms.form_norm`` (returns ``(entry_dict, inflection_tag)``)
    """
    lang_code = (lang or "ja").strip().lower()
    w_norm = _norm(word)
    if not w_norm:
        return None, ""

    db_path = get_full_dict_path(lang_code, base_dir=full_dir)
    pair = _get_ro_conn(db_path)
    if pair is None:
        return None, ""

    conn, lock = pair
    order_clause = "ORDER BY CASE WHEN freq_rank > 0 THEN 0 ELSE 1 END, freq_rank ASC, id ASC LIMIT 1"

    try:
        with lock:
            row = conn.execute(
                f"SELECT * FROM entries WHERE word_norm = ? {order_clause}",
                (w_norm,),
            ).fetchone()
            if row is not None:
                return _row_to_entry(row), ""

            if lang_code == "ja":
                row = conn.execute(
                    f"SELECT * FROM entries WHERE reading_norm = ? {order_clause}",
                    (w_norm,),
                ).fetchone()
                if row is not None:
                    return _row_to_entry(row), ""

            row = conn.execute(
                """
                SELECT e.*, f.tag AS form_tag
                FROM forms f
                JOIN entries e ON e.id = f.entry_id
                WHERE f.form_norm = ?
                ORDER BY CASE WHEN e.freq_rank > 0 THEN 0 ELSE 1 END, e.freq_rank ASC, e.id ASC
                LIMIT 1
                """,
                (w_norm,),
            ).fetchone()
            if row is not None:
                tag = str(row["form_tag"] or "")
                return _row_to_entry(row, inflection=tag), tag
    except Exception:
        return None, ""

    return None, ""


def _build_fts_query(query: str) -> str:
    tokens = _FTS_TOKEN_RE.findall(query)
    if not tokens:
        return ""
    # Prefix-match each sanitized token
    parts = [f'"{tok}"*' for tok in tokens[:6]]
    return " AND ".join(parts)


def search_full_dictionary(
    lang: str,
    query: str,
    limit: int = 30,
    full_dir: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Search the full SQLite dictionary using exact, forms, FTS5, and prefix matching."""
    lang_code = (lang or "ja").strip().lower()
    q_raw = (query or "").strip()
    q_norm = _norm(q_raw)
    if not q_norm or limit <= 0:
        return []

    db_path = get_full_dict_path(lang_code, base_dir=full_dir)
    pair = _get_ro_conn(db_path)
    if pair is None:
        return []

    conn, lock = pair
    results: list[dict[str, Any]] = []
    seen_ids: set[int] = set()

    def _add_row(row: sqlite3.Row, inflection: str = "") -> None:
        eid = int(row["id"])
        if eid in seen_ids:
            return
        seen_ids.add(eid)
        results.append(_row_to_entry(row, inflection=inflection))

    try:
        with lock:
            # 1. Exact headword match
            for row in conn.execute(
                """
                SELECT * FROM entries
                WHERE word_norm = ?
                ORDER BY CASE WHEN freq_rank > 0 THEN 0 ELSE 1 END, freq_rank ASC, id ASC
                LIMIT ?
                """,
                (q_norm, limit),
            ):
                _add_row(row)

            # 2. Exact reading match (Japanese)
            if lang_code == "ja" and len(results) < limit:
                for row in conn.execute(
                    """
                    SELECT * FROM entries
                    WHERE reading_norm = ?
                    ORDER BY CASE WHEN freq_rank > 0 THEN 0 ELSE 1 END, freq_rank ASC, id ASC
                    LIMIT ?
                    """,
                    (q_norm, limit - len(results)),
                ):
                    _add_row(row)

            # 3. Exact inflected form match
            if len(results) < limit:
                for row in conn.execute(
                    """
                    SELECT e.*, f.tag AS form_tag
                    FROM forms f
                    JOIN entries e ON e.id = f.entry_id
                    WHERE f.form_norm = ?
                    ORDER BY CASE WHEN e.freq_rank > 0 THEN 0 ELSE 1 END, e.freq_rank ASC, e.id ASC
                    LIMIT ?
                    """,
                    (q_norm, limit - len(results)),
                ):
                    _add_row(row, inflection=str(row["form_tag"] or ""))

            # 4. Prefix match on word_norm (fast B-tree range scan)
            if len(results) < limit:
                like_pat = f"{q_norm}%"
                for row in conn.execute(
                    """
                    SELECT * FROM entries
                    WHERE word_norm LIKE ?
                    ORDER BY CASE WHEN freq_rank > 0 THEN 0 ELSE 1 END, freq_rank ASC, LENGTH(word_norm) ASC, id ASC
                    LIMIT ?
                    """,
                    (like_pat, limit - len(results)),
                ):
                    _add_row(row)

            # 5. FTS5 search over word, reading, meaning
            if len(results) < limit:
                fts_q = _build_fts_query(q_raw)
                if fts_q:
                    try:
                        for row in conn.execute(
                            """
                            SELECT e.*
                            FROM entries_fts f
                            JOIN entries e ON e.id = f.rowid
                            WHERE entries_fts MATCH ?
                            ORDER BY bm25(entries_fts), CASE WHEN e.freq_rank > 0 THEN 0 ELSE 1 END, e.freq_rank ASC
                            LIMIT ?
                            """,
                            (fts_q, limit - len(results)),
                        ):
                            _add_row(row)
                    except sqlite3.OperationalError:
                        pass

            # 6. Substring fallback on reading_norm for Japanese if still under limit
            if lang_code == "ja" and len(results) < limit:
                like_pat = f"{q_norm}%"
                for row in conn.execute(
                    """
                    SELECT * FROM entries
                    WHERE reading_norm LIKE ?
                    ORDER BY CASE WHEN freq_rank > 0 THEN 0 ELSE 1 END, freq_rank ASC, LENGTH(reading_norm) ASC, id ASC
                    LIMIT ?
                    """,
                    (like_pat, limit - len(results)),
                ):
                    _add_row(row)
    except Exception:
        return results

    return results[:limit]


def delete_full_dictionary(lang: str, full_dir: Path | str | None = None) -> bool:
    """Close any cached read-only connection and delete ``<lang>.sqlite``."""
    db_path = get_full_dict_path(lang, base_dir=full_dir)
    _close_cached_conn(db_path)
    existed = db_path.is_file()
    for suffix in ("", "-wal", "-shm"):
        p = Path(f"{db_path}{suffix}")
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass
    return existed


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        PRAGMA journal_mode = OFF;
        PRAGMA synchronous = OFF;
        PRAGMA temp_store = MEMORY;

        CREATE TABLE entries (
            id INTEGER PRIMARY KEY,
            word TEXT NOT NULL,
            word_norm TEXT NOT NULL,
            reading TEXT DEFAULT '',
            reading_norm TEXT DEFAULT '',
            ipa TEXT DEFAULT '',
            meaning TEXT NOT NULL,
            pos TEXT DEFAULT 'word',
            example TEXT DEFAULT '',
            freq_rank INTEGER DEFAULT 0
        );

        CREATE TABLE forms (
            form_norm TEXT NOT NULL,
            entry_id INTEGER NOT NULL,
            tag TEXT DEFAULT ''
        );

        CREATE VIRTUAL TABLE entries_fts USING fts5(
            word,
            reading,
            meaning,
            content='entries',
            content_rowid='id'
        );

        CREATE TABLE meta (
            key TEXT PRIMARY KEY,
            value TEXT
        );
        """
    )


def _finalize_schema(conn: sqlite3.Connection, source: str, entry_count: int, form_count: int) -> str:
    built_at = datetime.now(timezone.utc).isoformat()
    conn.executescript(
        """
        CREATE INDEX idx_entries_word_norm ON entries(word_norm);
        CREATE INDEX idx_entries_reading_norm ON entries(reading_norm);
        CREATE INDEX idx_forms_form_norm ON forms(form_norm);
        INSERT INTO entries_fts(entries_fts) VALUES('rebuild');
        """
    )
    conn.executemany(
        "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
        [
            ("source", source),
            ("built_at", built_at),
            ("entry_count", str(entry_count)),
            ("form_count", str(form_count)),
        ],
    )
    conn.commit()
    return built_at


def build_full_dictionary_from_entries(
    lang: str,
    entries: list[dict[str, Any]],
    forms: list[Any] | None = None,
    full_dir: Path | str | None = None,
    source: str = "custom",
) -> dict[str, Any]:
    """Build ``<lang>.sqlite`` directly from in-memory entries and optional forms.

    Each item in ``entries`` should contain ``word`` and ``meaning`` (plus optional
    ``reading``, ``ipa``, ``pos``, ``example``, ``freq_rank``, and inline ``forms``).

    ``forms`` may be a list of ``(form, target_word_or_entry_id, tag)`` tuples or
    ``{"form": ..., "word": ... | "entry_id": ..., "tag": ...}`` dicts.
    """
    lang_code = (lang or "ja").strip().lower()
    db_path = get_full_dict_path(lang_code, base_dir=full_dir)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    fd, tmp_name = tempfile.mkstemp(prefix=f".{lang_code}_", suffix=".sqlite.tmp", dir=str(db_path.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)

    entry_count = 0
    form_count = 0
    word_to_id: dict[str, int] = {}

    try:
        conn = sqlite3.connect(str(tmp_path))
        try:
            _init_schema(conn)

            inline_forms: list[tuple[str, int, str]] = []
            entry_rows: list[tuple[int, str, str, str, str, str, str, str, str, int]] = []

            for item in entries:
                if not isinstance(item, dict):
                    continue
                word = str(item.get("word") or "").strip()
                meaning = str(item.get("meaning") or "").strip()
                if not word or not meaning:
                    continue
                word_norm = _norm(word)
                reading = str(item.get("reading") or "").strip()
                reading_norm = _norm(reading)
                ipa = str(item.get("ipa") or "").strip()
                pos = str(item.get("pos") or "word").strip() or "word"
                example = str(item.get("example") or "").strip()
                try:
                    freq_rank = int(item.get("freq_rank") or 0)
                except (TypeError, ValueError):
                    freq_rank = 0

                entry_count += 1
                eid = entry_count
                entry_rows.append((eid, word, word_norm, reading, reading_norm, ipa, meaning, pos, example, freq_rank))
                if word_norm not in word_to_id:
                    word_to_id[word_norm] = eid

                for f_item in item.get("forms") or []:
                    if isinstance(f_item, (list, tuple)) and len(f_item) >= 1:
                        fn = _norm(str(f_item[0]))
                        ft = str(f_item[1]) if len(f_item) > 1 else ""
                        if fn and fn != word_norm:
                            inline_forms.append((fn, eid, ft))
                    elif isinstance(f_item, dict):
                        fn = _norm(str(f_item.get("form") or ""))
                        ft = str(f_item.get("tag") or "")
                        if fn and fn != word_norm:
                            inline_forms.append((fn, eid, ft))

            conn.executemany(
                """
                INSERT INTO entries(id, word, word_norm, reading, reading_norm, ipa, meaning, pos, example, freq_rank)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                entry_rows,
            )

            all_forms: list[tuple[str, int, str]] = list(inline_forms)
            for f_item in forms or []:
                fn = ""
                target: Any = None
                tag = ""
                if isinstance(f_item, (list, tuple)) and len(f_item) >= 2:
                    fn = _norm(str(f_item[0]))
                    target = f_item[1]
                    tag = str(f_item[2]) if len(f_item) > 2 else ""
                elif isinstance(f_item, dict):
                    fn = _norm(str(f_item.get("form") or ""))
                    target = f_item.get("entry_id") if f_item.get("entry_id") is not None else f_item.get("word")
                    tag = str(f_item.get("tag") or "")
                if not fn or target is None:
                    continue
                if isinstance(target, int):
                    eid = target
                else:
                    eid = word_to_id.get(_norm(str(target)), 0)
                if eid > 0:
                    all_forms.append((fn, eid, tag))

            # Deduplicate forms
            dedup_forms: list[tuple[str, int, str]] = []
            seen_forms: set[tuple[str, int]] = set()
            for fn, eid, tag in all_forms:
                key = (fn, eid)
                if key not in seen_forms:
                    seen_forms.add(key)
                    dedup_forms.append((fn, eid, tag))

            if dedup_forms:
                conn.executemany(
                    "INSERT INTO forms(form_norm, entry_id, tag) VALUES (?, ?, ?)",
                    dedup_forms,
                )
            form_count = len(dedup_forms)

            built_at = _finalize_schema(conn, source=source, entry_count=entry_count, form_count=form_count)
        finally:
            conn.close()

        _close_cached_conn(db_path)
        os.replace(tmp_path, db_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    return {
        "lang": lang_code,
        "path": str(db_path),
        "source": source,
        "entry_count": entry_count,
        "form_count": form_count,
        "size_bytes": db_path.stat().st_size,
        "built_at": built_at,
    }


# ---------------------------------------------------------------------------
# Upstream dictionary builders
# ---------------------------------------------------------------------------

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


def _build_ja_from_jamdict(
    max_entries: int | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> tuple[list[dict[str, Any]], list[tuple[str, int, str]], str]:
    """Extract full JMdict (~191k entries) directly from local jamdict_data SQLite."""
    try:
        import jamdict_data
        jmd_path = Path(jamdict_data.JAMDICT_DB_PATH)
        if not jmd_path.is_file():
            raise FileNotFoundError(str(jmd_path))
    except Exception:
        # Graceful fallback to common pack dictionary
        gz_path = _DEFAULT_PACKS_DIR / "ja" / "dictionary.json.gz"
        if gz_path.is_file():
            raw = json.loads(gzip.decompress(gz_path.read_bytes()).decode("utf-8"))
            if max_entries:
                raw = raw[:max_entries]
            return raw, [], "packs/ja/dictionary.json.gz (fallback)"
        raise RuntimeError("jamdict_data not available and packs/ja/dictionary.json.gz not found")

    if progress_cb:
        progress_cb("Reading local JMdict database...")

    src = sqlite3.connect(f"file:{jmd_path}?mode=ro", uri=True)
    try:
        # Collect kanji forms, kana readings, glosses, and POS grouped by Entry.idseq
        kanji_by_seq: dict[int, list[str]] = {}
        for idseq, txt in src.execute("SELECT idseq, text FROM Kanji ORDER BY ID"):
            kanji_by_seq.setdefault(idseq, []).append(txt)

        kana_by_seq: dict[int, list[str]] = {}
        for idseq, txt in src.execute("SELECT idseq, text FROM Kana ORDER BY ID"):
            kana_by_seq.setdefault(idseq, []).append(txt)

        # Map Sense.ID -> idseq
        sense_to_seq: dict[int, int] = {}
        for sid, idseq in src.execute("SELECT ID, idseq FROM Sense ORDER BY ID"):
            sense_to_seq[sid] = idseq

        gloss_by_seq: dict[int, list[str]] = {}
        for sid, lang_g, txt in src.execute("SELECT sid, lang, text FROM SenseGloss"):
            if lang_g and lang_g not in ("eng", "en", ""):
                continue
            idseq = sense_to_seq.get(sid)
            if idseq is None:
                continue
            lst = gloss_by_seq.setdefault(idseq, [])
            if len(lst) < 4 and txt not in lst:
                lst.append(txt)

        pos_by_seq: dict[int, str] = {}
        for sid, txt in src.execute("SELECT sid, text FROM pos"):
            idseq = sense_to_seq.get(sid)
            if idseq is not None and idseq not in pos_by_seq and txt:
                pos_by_seq[idseq] = _normalize_pos(txt)

        # Priority entries get lower freq_rank
        prio_seqs: set[int] = set()
        for table in ("KJP", "KNP"):
            try:
                for (ref_id,) in src.execute(f"SELECT DISTINCT idseq FROM {table}"):
                    prio_seqs.add(ref_id)
            except sqlite3.OperationalError:
                pass

        all_seqs = [r[0] for r in src.execute("SELECT idseq FROM Entry ORDER BY idseq")]
    finally:
        src.close()

    # Sort priority entries first so max_entries keeps common words first
    all_seqs.sort(key=lambda s: (0 if s in prio_seqs else 1, s))

    if progress_cb:
        progress_cb(f"Indexing {len(all_seqs):,} JMdict entries...")

    entries: list[dict[str, Any]] = []
    forms: list[tuple[str, int, str]] = []
    rank = 0

    for idseq in all_seqs:
        glosses = gloss_by_seq.get(idseq)
        if not glosses:
            continue
        kanjis = kanji_by_seq.get(idseq) or []
        kanas = kana_by_seq.get(idseq) or []
        word = kanjis[0] if kanjis else (kanas[0] if kanas else "")
        if not word:
            continue
        reading = kanas[0] if kanas else ""
        meaning = _clean_text("; ".join(glosses[:3]), 180)
        if not meaning:
            continue
        rank += 1
        eid = rank
        entries.append({
            "word": word,
            "reading": reading,
            "ipa": "",
            "meaning": meaning,
            "pos": pos_by_seq.get(idseq, "word"),
            "example": "",
            "freq_rank": rank if idseq in prio_seqs else 0,
        })
        # Record alternate kanji/kana forms
        w_norm = _norm(word)
        r_norm = _norm(reading)
        for alt_k in kanjis[1:]:
            an = _norm(alt_k)
            if an and an != w_norm:
                forms.append((an, eid, "alt kanji"))
        for alt_r in kanas[1:]:
            an = _norm(alt_r)
            if an and an != w_norm and an != r_norm:
                forms.append((an, eid, "alt reading"))

        if max_entries and len(entries) >= max_entries:
            break

    return entries, forms, "JMdict (jamdict_data)"


def _build_zh_from_cedict(
    max_entries: int | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> tuple[list[dict[str, Any]], list[tuple[str, int, str]], str]:
    import httpx

    if progress_cb:
        progress_cb("Downloading CC-CEDICT...")

    with httpx.Client(timeout=60.0, follow_redirects=True) as client:
        resp = client.get(CEDICT_URL)
        resp.raise_for_status()
        raw = gzip.decompress(resp.content).decode("utf-8", errors="ignore")

    if progress_cb:
        progress_cb("Parsing CC-CEDICT entries...")

    entries: list[dict[str, Any]] = []
    forms: list[tuple[str, int, str]] = []
    seen_simp: dict[str, int] = {}

    for line in raw.splitlines():
        if not line or line.startswith("#"):
            continue
        m = CEDICT_LINE_RE.match(line)
        if not m:
            continue
        trad, simp, pinyin_num, defs = m.groups()
        glosses = [g.strip() for g in defs.split("/") if g.strip() and not g.strip().startswith("CL:")]
        if not glosses:
            glosses = [g.strip() for g in defs.split("/") if g.strip()]
        meaning = _clean_text("; ".join(glosses[:3]), 180)
        if not meaning:
            continue

        s_norm = _norm(simp)
        if s_norm in seen_simp:
            continue
        eid = len(entries) + 1
        seen_simp[s_norm] = eid
        entries.append({
            "word": simp,
            "reading": pinyin_num.strip(),
            "ipa": "",
            "meaning": meaning,
            "pos": "word",
            "example": "",
            "freq_rank": 0,
        })
        t_norm = _norm(trad)
        if t_norm and t_norm != s_norm:
            forms.append((t_norm, eid, "traditional"))

        if max_entries and len(entries) >= max_entries:
            break

    return entries, forms, "CC-CEDICT"


def _clean_webster_def(raw_def: str) -> str:
    t = _WHITESPACE_RE.sub(" ", (raw_def or "").strip())
    if not t:
        return ""
    t = re.sub(r"^\d+\.\s*", "", t)
    parts = re.split(r"(?<=[.;])\s+", t)
    gloss = parts[0] if parts else t
    gloss = re.sub(r"\s*\[(?:Obs|Archaic|R)\.?\]\.?$", "", gloss).strip()
    return _clean_text(gloss.rstrip(";"), 180)


def _build_en_from_webster(
    max_entries: int | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> tuple[list[dict[str, Any]], list[tuple[str, int, str]], str]:
    import httpx

    if progress_cb:
        progress_cb("Downloading Webster's English Dictionary...")

    with httpx.Client(timeout=60.0, follow_redirects=True) as client:
        resp = client.get(WEBSTER_URL)
        resp.raise_for_status()
        data = resp.json()

    if progress_cb:
        progress_cb(f"Indexing {len(data):,} English entries...")

    entries: list[dict[str, Any]] = []
    for word, raw_def in data.items():
        w = str(word or "").strip()
        if not w:
            continue
        meaning = _clean_webster_def(str(raw_def))
        if not meaning:
            continue
        entries.append({
            "word": w,
            "reading": "",
            "ipa": "",
            "meaning": meaning,
            "pos": "word",
            "example": "",
            "freq_rank": 0,
        })
        if max_entries and len(entries) >= max_entries:
            break

    return entries, [], "Webster's Unabridged (compact)"


def _build_from_kaikki(
    lang: str,
    max_entries: int | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> tuple[list[dict[str, Any]], list[tuple[str, int, str]], str]:
    import httpx

    lang_name = KAIKKI_LANG_NAMES[lang]
    url = f"https://kaikki.org/dictionary/{lang_name}/kaikki.org-dictionary-{lang_name}.jsonl"
    non_latin = lang in ("ar", "hi", "ko", "ru")

    if progress_cb:
        progress_cb(f"Streaming Kaikki/Wiktionary ({lang_name})...")

    entries: list[dict[str, Any]] = []
    forms: list[tuple[str, int, str]] = []
    word_to_eid: dict[str, int] = {}

    with httpx.Client(timeout=httpx.Timeout(180.0, connect=20.0), follow_redirects=True) as client:
        with client.stream("GET", url, headers={"Accept-Encoding": "gzip"}) as resp:
            resp.raise_for_status()
            line_num = 0
            for line in resp.iter_lines():
                if not line:
                    continue
                line_num += 1
                try:
                    obj = json.loads(line)
                except Exception:
                    continue

                w = str(obj.get("word") or "").strip()
                if not w:
                    continue
                w_norm = _norm(w)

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
                            if ex_txt and len(ex_txt) <= 120:
                                example = ex_txt
                                break

                meaning = _clean_text("; ".join(glosses[:2]), 180)
                if not meaning:
                    continue

                ipa = ""
                for snd in obj.get("sounds") or []:
                    cand = snd.get("ipa")
                    if isinstance(cand, str) and cand.strip():
                        ipa = cand.strip()
                        break

                reading = ""
                obj_forms = obj.get("forms") or []
                if non_latin:
                    for frm in obj_forms:
                        tags = frm.get("tags") or []
                        if "romanization" in tags and frm.get("form"):
                            reading = str(frm["form"]).strip()
                            break

                pos = _normalize_pos(str(obj.get("pos") or ""))

                eid = word_to_eid.get(w_norm)
                if eid is None:
                    eid = len(entries) + 1
                    word_to_eid[w_norm] = eid
                    entries.append({
                        "word": w,
                        "reading": reading,
                        "ipa": ipa,
                        "meaning": meaning,
                        "pos": pos,
                        "example": example,
                        "freq_rank": 0,
                    })
                else:
                    # Enrich existing headword entry if missing fields or better primary gloss
                    prev = entries[eid - 1]
                    if not prev["ipa"] and ipa:
                        prev["ipa"] = ipa
                    if not prev["reading"] and reading:
                        prev["reading"] = reading
                    if not prev["example"] and example:
                        prev["example"] = example
                    if prev["pos"] == "word" and pos != "word":
                        prev["pos"] = pos
                    if prev["meaning"].startswith("inflection of ") and not meaning.startswith("inflection of "):
                        prev["meaning"] = meaning

                # Extract inflected/conjugated forms
                for frm in obj_forms:
                    f_val = str(frm.get("form") or "").strip()
                    if not f_val:
                        continue
                    tags = [str(t).strip() for t in (frm.get("tags") or []) if str(t).strip()]
                    if any(t in ("table-tags", "inflection-template", "class", "romanization") for t in tags):
                        continue
                    f_norm = _norm(f_val)
                    if not f_norm or f_norm == w_norm:
                        continue
                    tag_str = " ".join(tags[:4])
                    forms.append((f_norm, eid, tag_str))

                if progress_cb and len(entries) % 25000 == 0:
                    progress_cb(f"Indexed {len(entries):,} entries, {len(forms):,} forms...")

                if max_entries and len(entries) >= max_entries:
                    break

    return entries, forms, f"Kaikki/Wiktionary ({lang_name})"


def build_full_dictionary(
    lang: str,
    full_dir: Path | str | None = None,
    max_entries: int | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Build the full SQLite FTS5 dictionary for ``lang`` from upstream open sources."""
    lang_code = (lang or "ja").strip().lower()
    if lang_code not in ALL_PACK_LANGS:
        raise ValueError(f"Unsupported language: {lang_code!r}")

    if lang_code == "ja":
        entries, forms, source = _build_ja_from_jamdict(max_entries=max_entries, progress_cb=progress_cb)
    elif lang_code == "zh":
        entries, forms, source = _build_zh_from_cedict(max_entries=max_entries, progress_cb=progress_cb)
    elif lang_code == "en":
        try:
            entries, forms, source = _build_en_from_webster(max_entries=max_entries, progress_cb=progress_cb)
        except Exception:
            entries, forms, source = _build_from_kaikki("en", max_entries=max_entries, progress_cb=progress_cb)
    elif lang_code in KAIKKI_LANG_NAMES:
        entries, forms, source = _build_from_kaikki(lang_code, max_entries=max_entries, progress_cb=progress_cb)
    else:
        raise ValueError(f"No builder configured for language: {lang_code!r}")

    if progress_cb:
        progress_cb(f"Writing SQLite FTS5 index ({len(entries):,} entries)...")

    result = build_full_dictionary_from_entries(
        lang=lang_code,
        entries=entries,
        forms=forms,
        full_dir=full_dir,
        source=source,
    )

    if progress_cb:
        progress_cb(f"Done: {result['entry_count']:,} entries, {result['form_count']:,} forms")

    return result


def start_background_install(
    lang: str,
    full_dir: Path | str | None = None,
    max_entries: int | None = None,
) -> dict[str, Any]:
    """Start building ``<lang>.sqlite`` in a background thread and return status immediately."""
    lang_code = (lang or "ja").strip().lower()
    if lang_code not in ALL_PACK_LANGS:
        raise ValueError(f"Unsupported language: {lang_code!r}")

    with _INSTALL_LOCK:
        cur = _INSTALL_STATUS.get(lang_code)
        if cur and cur.get("installing"):
            return dict(cur)
        state = {
            "lang": lang_code,
            "installing": True,
            "status": "starting",
            "progress": "Starting download/build...",
            "error": "",
            "started_at": datetime.now(timezone.utc).isoformat(),
            "finished_at": "",
        }
        _INSTALL_STATUS[lang_code] = state

    def _progress(msg: str) -> None:
        with _INSTALL_LOCK:
            st = _INSTALL_STATUS.get(lang_code)
            if st is not None:
                st["status"] = "building"
                st["progress"] = msg

    def _worker() -> None:
        try:
            res = build_full_dictionary(
                lang=lang_code,
                full_dir=full_dir,
                max_entries=max_entries,
                progress_cb=_progress,
            )
            with _INSTALL_LOCK:
                _INSTALL_STATUS[lang_code] = {
                    "lang": lang_code,
                    "installing": False,
                    "status": "installed",
                    "progress": f"Installed {res['entry_count']:,} entries",
                    "error": "",
                    "started_at": state["started_at"],
                    "finished_at": datetime.now(timezone.utc).isoformat(),
                }
        except Exception as exc:
            with _INSTALL_LOCK:
                _INSTALL_STATUS[lang_code] = {
                    "lang": lang_code,
                    "installing": False,
                    "status": "error",
                    "progress": "",
                    "error": str(exc),
                    "started_at": state["started_at"],
                    "finished_at": datetime.now(timezone.utc).isoformat(),
                }

    t = threading.Thread(target=_worker, name=f"kotoba-dict-build-{lang_code}", daemon=True)
    t.start()
    return dict(state)
