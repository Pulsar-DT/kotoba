"""SQLite persistence for Kotoba learner state, sessions, SRS vocab, errors, and LLM config."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from server.srs import card_status, iso_utc, lemma_candidates, schedule_review, utc_now

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = Path(os.environ.get("KOTOBA_DB_PATH", str(ROOT / "data" / "kotoba.db")))

VALID_LEVELS = ("N5", "N4", "N3", "N2", "N1")

LLM_PRESETS: dict[str, dict[str, str]] = {
    "local_llama": {
        "label": "Local llama.cpp",
        "base_url": "http://127.0.0.1:8088/v1",
        "model": "kotoba",
    },
    "ollama": {
        "label": "Ollama (local)",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:14b",
    },
    "openrouter": {
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "anthropic/claude-3.5-sonnet",
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
    },
    "custom": {
        "label": "Custom OpenAI-compatible",
        "base_url": "",
        "model": "",
    },
}


def mask_api_key(key: str) -> str:
    k = (key or "").strip()
    if not k:
        return ""
    if len(k) <= 8:
        return "*" * len(k)
    return f"{k[:4]}...{k[-4:]}"


class KotobaDB:
    def __init__(self, path: Path | str = DEFAULT_DB_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA foreign_keys=ON;")
        self._init_schema()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS learner_profile (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    level TEXT NOT NULL DEFAULT 'N5',
                    default_voice TEXT NOT NULL DEFAULT 'jf_alpha',
                    source_lang TEXT NOT NULL DEFAULT 'en',
                    target_lang TEXT NOT NULL DEFAULT 'ja',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS llm_config (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    preset TEXT NOT NULL DEFAULT 'local_llama',
                    base_url TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    api_key TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tts_config (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    backend TEXT NOT NULL DEFAULT 'kokoro',
                    base_url TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    voice TEXT NOT NULL DEFAULT 'jf_alpha',
                    api_key TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS lang_tts_config (
                    lang TEXT PRIMARY KEY,
                    backend TEXT NOT NULL,
                    base_url TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    voice TEXT NOT NULL DEFAULT '',
                    api_key TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS pair_states (
                    pair_key TEXT PRIMARY KEY,
                    source_lang TEXT NOT NULL,
                    target_lang TEXT NOT NULL,
                    level TEXT NOT NULL,
                    default_voice TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    pair_key TEXT NOT NULL DEFAULT 'en->ja',
                    title TEXT NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'chat',
                    scenario_id INTEGER,
                    scenario_json TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    role TEXT NOT NULL,
                    content_json TEXT NOT NULL,
                    tool_badges_json TEXT NOT NULL DEFAULT '[]',
                    pronunciation_json TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);

                CREATE TABLE IF NOT EXISTS vocab_cards (
                    id TEXT PRIMARY KEY,
                    pair_key TEXT NOT NULL DEFAULT 'en->ja',
                    word TEXT NOT NULL,
                    reading TEXT NOT NULL DEFAULT '',
                    romaji TEXT NOT NULL DEFAULT '',
                    meaning TEXT NOT NULL DEFAULT '',
                    example TEXT NOT NULL DEFAULT '',
                    example_reading TEXT NOT NULL DEFAULT '',
                    level TEXT NOT NULL DEFAULT 'N5',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    notes TEXT NOT NULL DEFAULT '',
                    ease REAL NOT NULL DEFAULT 2.5,
                    interval_days REAL NOT NULL DEFAULT 0.0,
                    reps INTEGER NOT NULL DEFAULT 0,
                    lapses INTEGER NOT NULL DEFAULT 0,
                    due_at TEXT NOT NULL,
                    last_reviewed_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    UNIQUE(pair_key, word)
                );
                CREATE INDEX IF NOT EXISTS idx_vocab_due ON vocab_cards(pair_key, due_at);

                CREATE TABLE IF NOT EXISTS error_patterns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pair_key TEXT NOT NULL DEFAULT 'en->ja',
                    category TEXT NOT NULL,
                    pattern TEXT NOT NULL,
                    severity TEXT NOT NULL DEFAULT 'medium',
                    count INTEGER NOT NULL DEFAULT 1,
                    last_example TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    resolved INTEGER NOT NULL DEFAULT 0,
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    UNIQUE(pair_key, pattern)
                );

                CREATE TABLE IF NOT EXISTS pair_notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pair_key TEXT NOT NULL DEFAULT 'en->ja',
                    category TEXT NOT NULL DEFAULT 'interference',
                    note TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'tutor',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_pair_notes_pair ON pair_notes(pair_key, updated_at);

                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS study_activity (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pair TEXT NOT NULL,
                    day TEXT NOT NULL,
                    seconds INTEGER NOT NULL DEFAULT 0,
                    reviews INTEGER NOT NULL DEFAULT 0,
                    turns INTEGER NOT NULL DEFAULT 0,
                    drills INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(pair, day)
                );
                CREATE INDEX IF NOT EXISTS idx_study_activity_pair_day ON study_activity(pair, day);

                CREATE TABLE IF NOT EXISTS grammar_progress (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pair TEXT NOT NULL,
                    pattern_id TEXT NOT NULL,
                    tier TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'unseen',
                    practice_count INTEGER NOT NULL DEFAULT 0,
                    last_practiced_at TEXT,
                    UNIQUE(pair, pattern_id)
                );
                CREATE INDEX IF NOT EXISTS idx_grammar_progress_pair ON grammar_progress(pair, pattern_id);

                CREATE TABLE IF NOT EXISTS phoneme_stats (
                    lang TEXT NOT NULL,
                    phoneme TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    errors INTEGER NOT NULL DEFAULT 0,
                    confidence_sum REAL NOT NULL DEFAULT 0.0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (lang, phoneme)
                );

                CREATE TABLE IF NOT EXISTS immersion_library (
                    id TEXT PRIMARY KEY,
                    lang TEXT NOT NULL,
                    title TEXT NOT NULL,
                    source_type TEXT NOT NULL DEFAULT 'article',
                    text TEXT NOT NULL,
                    known_pct REAL NOT NULL DEFAULT 0.0,
                    word_count INTEGER NOT NULL DEFAULT 0,
                    read_progress REAL NOT NULL DEFAULT 0.0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_immersion_library_lang ON immersion_library(lang, updated_at);

                CREATE TABLE IF NOT EXISTS mistake_notebook (
                    id TEXT PRIMARY KEY,
                    lang TEXT NOT NULL,
                    session_id TEXT NOT NULL DEFAULT '',
                    user_said TEXT NOT NULL,
                    natural_phrasing TEXT NOT NULL,
                    explanation TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL DEFAULT 'phrasing',
                    mastered INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_mistake_notebook_lang ON mistake_notebook(lang, created_at);

                CREATE TABLE IF NOT EXISTS journal_entries (
                    id TEXT PRIMARY KEY,
                    lang TEXT NOT NULL,
                    prompt TEXT NOT NULL DEFAULT '',
                    user_text TEXT NOT NULL,
                    corrected_text TEXT NOT NULL DEFAULT '',
                    feedback_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_journal_entries_lang ON journal_entries(lang, created_at);

                CREATE TABLE IF NOT EXISTS script_progress (
                    lang TEXT NOT NULL,
                    char TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    correct INTEGER NOT NULL DEFAULT 0,
                    mastered INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (lang, char)
                );
                """
            )
            now = iso_utc(utc_now())
            # Safe migration for existing DBs without source_lang / target_lang
            cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(learner_profile)").fetchall()}
            if "source_lang" not in cols:
                self._conn.execute("ALTER TABLE learner_profile ADD COLUMN source_lang TEXT NOT NULL DEFAULT 'en'")
            if "target_lang" not in cols:
                self._conn.execute("ALTER TABLE learner_profile ADD COLUMN target_lang TEXT NOT NULL DEFAULT 'ja'")
            for tbl in ("sessions", "vocab_cards", "error_patterns"):
                tcols = {r["name"] for r in self._conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
                if "pair_key" not in tcols:
                    self._conn.execute(f"ALTER TABLE {tbl} ADD COLUMN pair_key TEXT NOT NULL DEFAULT 'en->ja'")
            vcols = {r["name"] for r in self._conn.execute("PRAGMA table_info(vocab_cards)").fetchall()}
            if "stability" not in vcols:
                self._conn.execute("ALTER TABLE vocab_cards ADD COLUMN stability REAL NOT NULL DEFAULT 0.0")
            if "difficulty" not in vcols:
                self._conn.execute("ALTER TABLE vocab_cards ADD COLUMN difficulty REAL NOT NULL DEFAULT 5.0")
            if "context_sentence" not in vcols:
                self._conn.execute("ALTER TABLE vocab_cards ADD COLUMN context_sentence TEXT NOT NULL DEFAULT ''")
            if "context_source" not in vcols:
                self._conn.execute("ALTER TABLE vocab_cards ADD COLUMN context_source TEXT NOT NULL DEFAULT ''")
            if "audio_b64" not in vcols:
                self._conn.execute("ALTER TABLE vocab_cards ADD COLUMN audio_b64 TEXT NOT NULL DEFAULT ''")
            self._conn.execute(
                "INSERT OR IGNORE INTO learner_profile (id, level, default_voice, source_lang, target_lang, updated_at) VALUES (1, 'N5', 'jf_alpha', 'en', 'ja', ?)",
                (now,),
            )
            self._conn.execute(
                "INSERT OR IGNORE INTO pair_states (pair_key, source_lang, target_lang, level, default_voice, updated_at) VALUES ('en->ja', 'en', 'ja', 'N5', 'jf_alpha', ?)",
                (now,),
            )
            self._conn.execute(
                "INSERT OR IGNORE INTO llm_config (id, preset, base_url, model, api_key, updated_at) VALUES (1, 'local_llama', '', '', '', ?)",
                (now,),
            )
            self._conn.execute(
                "INSERT OR IGNORE INTO tts_config (id, backend, base_url, model, voice, api_key, updated_at) VALUES (1, 'kokoro', '', '', 'jf_alpha', '', ?)",
                (now,),
            )
            self._conn.commit()

    def seed_vocab_from_file(self, path: Path | None = None) -> int:
        """Seed vocab_cards from data/vocab.json if the table is empty."""
        src = path or (ROOT / "data" / "vocab.json")
        if not src.exists():
            return 0
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS c FROM vocab_cards").fetchone()
            if row and row["c"] > 0:
                return 0
            try:
                items = json.loads(src.read_text(encoding="utf-8"))
            except Exception:
                return 0
            if not isinstance(items, list):
                return 0
            added = 0
            now = iso_utc(utc_now())
            for it in items:
                if not isinstance(it, dict):
                    continue
                word = str(it.get("word", "")).strip()
                if not word:
                    continue
                cid = str(it.get("id") or f"v-{uuid.uuid4().hex[:8]}")
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO vocab_cards
                        (id, word, reading, romaji, meaning, example, example_reading, level, tags_json, notes,
                         ease, interval_days, reps, lapses, due_at, last_reviewed_at, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, '[]', '', 2.5, 0.0, 0, 0, ?, '', ?)
                    """,
                    (
                        cid,
                        word,
                        str(it.get("reading", "")).strip(),
                        str(it.get("romaji", "")).strip(),
                        str(it.get("meaning", "")).strip(),
                        str(it.get("example", "")).strip(),
                        str(it.get("example_reading", "")).strip(),
                        str(it.get("level", "N5")).strip() or "N5",
                        now,
                        now,
                    ),
                )
                added += 1
            self._conn.commit()
            return added

    # ------------------------------------------------------------------
    # Learner profile
    # ------------------------------------------------------------------
    def get_profile(self) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT level, default_voice, source_lang, target_lang, updated_at FROM learner_profile WHERE id = 1"
            ).fetchone()
            vocab_counts = self.vocab_counts()
            active_errors = self.list_errors(include_resolved=False)
            resolved_errors = [e for e in self.list_errors(include_resolved=True) if e["resolved"]]
            return {
                "level": row["level"] if row else "N5",
                "default_voice": row["default_voice"] if row else "jf_alpha",
                "source_lang": row["source_lang"] if row else "en",
                "target_lang": row["target_lang"] if row else "ja",
                "updated_at": row["updated_at"] if row else "",
                "vocab": vocab_counts,
                "active_errors": active_errors,
                "resolved_error_count": len(resolved_errors),
                "pair_notes": self.list_pair_notes(),
            }

    def active_pair_key(self) -> str:
        with self._lock:
            row = self._conn.execute("SELECT source_lang, target_lang FROM learner_profile WHERE id = 1").fetchone()
        if not row:
            return "en->ja"
        return f"{row['source_lang']}->{row['target_lang']}"

    def set_level(self, level: str, valid_levels: tuple[str, ...] | list[str] | None = None) -> dict[str, Any]:
        lvl = (level or "").strip().upper()
        allowed = tuple(valid_levels) if valid_levels else VALID_LEVELS
        if lvl not in allowed:
            raise ValueError(f"Invalid level {level!r}; expected one of {allowed}")
        now = iso_utc(utc_now())
        pk = self.active_pair_key()
        with self._lock:
            self._conn.execute("UPDATE learner_profile SET level = ?, updated_at = ? WHERE id = 1", (lvl, now))
            self._conn.execute("UPDATE pair_states SET level = ?, updated_at = ? WHERE pair_key = ?", (lvl, now, pk))
            self._conn.commit()
        return self.get_profile()

    def set_pair(
        self,
        source_lang: str,
        target_lang: str,
        default_level: str | None = None,
        default_voice: str | None = None,
    ) -> dict[str, Any]:
        src = (source_lang or "en").strip().lower()
        tgt = (target_lang or "ja").strip().lower()
        pk = f"{src}->{tgt}"
        now = iso_utc(utc_now())
        with self._lock:
            saved = self._conn.execute("SELECT level, default_voice FROM pair_states WHERE pair_key = ?", (pk,)).fetchone()
            if saved:
                lvl = saved["level"]
                voice = saved["default_voice"]
            else:
                lvl = (default_level or "N5").upper()
                voice = default_voice or "jf_alpha"
                self._conn.execute(
                    "INSERT INTO pair_states (pair_key, source_lang, target_lang, level, default_voice, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (pk, src, tgt, lvl, voice, now),
                )
            self._conn.execute(
                "UPDATE learner_profile SET source_lang = ?, target_lang = ?, level = ?, default_voice = ?, updated_at = ? WHERE id = 1",
                (src, tgt, lvl, voice, now),
            )
            self._conn.commit()
        return self.get_profile()

    def set_default_voice(self, voice: str) -> None:
        now = iso_utc(utc_now())
        with self._lock:
            self._conn.execute("UPDATE learner_profile SET default_voice = ?, updated_at = ? WHERE id = 1", (voice, now))
            self._conn.commit()

    # ------------------------------------------------------------------
    # BYO-LLM configuration
    # ------------------------------------------------------------------
    def get_llm_config(self, env_base_url: str, env_model: str, env_api_key: str, mask_key: bool = True) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT preset, base_url, model, api_key, updated_at FROM llm_config WHERE id = 1").fetchone()
        preset = row["preset"] if row else "local_llama"
        base_url = (row["base_url"] if row and row["base_url"] else env_base_url).strip()
        model = (row["model"] if row and row["model"] else env_model).strip()
        raw_key = row["api_key"] if row and row["api_key"] else env_api_key
        return {
            "preset": preset,
            "base_url": base_url,
            "model": model,
            "api_key": mask_api_key(raw_key) if mask_key else raw_key,
            "has_api_key": bool(raw_key),
            "updated_at": row["updated_at"] if row else "",
            "presets": LLM_PRESETS,
        }

    def update_llm_config(
        self,
        preset: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
    ) -> None:
        now = iso_utc(utc_now())
        with self._lock:
            row = self._conn.execute("SELECT preset, base_url, model, api_key FROM llm_config WHERE id = 1").fetchone()
            cur_preset = row["preset"] if row else "local_llama"
            cur_url = row["base_url"] if row else ""
            cur_model = row["model"] if row else ""
            cur_key = row["api_key"] if row else ""

            new_preset = preset.strip() if preset is not None else cur_preset
            new_url = base_url.strip() if base_url is not None else cur_url
            new_model = model.strip() if model is not None else cur_model
            # Only overwrite api_key when explicitly provided and not a masked placeholder
            if api_key is not None and "..." not in api_key and not set(api_key).issubset({"*"}):
                new_key = api_key.strip()
            elif api_key == "":
                new_key = ""
            else:
                new_key = cur_key

            self._conn.execute(
                "UPDATE llm_config SET preset = ?, base_url = ?, model = ?, api_key = ?, updated_at = ? WHERE id = 1",
                (new_preset, new_url, new_model, new_key, now),
            )
            self._conn.commit()

    # ------------------------------------------------------------------
    # Pluggable TTS configuration
    # ------------------------------------------------------------------
    def get_tts_config(
        self,
        env_backend: str = "kokoro",
        env_base_url: str = "",
        env_model: str = "",
        env_voice: str = "jf_alpha",
        env_api_key: str = "",
        mask_key: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT backend, base_url, model, voice, api_key, updated_at FROM tts_config WHERE id = 1"
            ).fetchone()
        backend = (row["backend"] if row and row["backend"] else env_backend).strip()
        base_url = (row["base_url"] if row and row["base_url"] else env_base_url).strip()
        model = (row["model"] if row and row["model"] else env_model).strip()
        voice = (row["voice"] if row and row["voice"] else env_voice).strip()
        raw_key = row["api_key"] if row and row["api_key"] else env_api_key
        return {
            "backend": backend,
            "base_url": base_url,
            "model": model,
            "voice": voice,
            "api_key": mask_api_key(raw_key) if mask_key else raw_key,
            "has_api_key": bool(raw_key),
            "updated_at": row["updated_at"] if row else "",
        }

    def update_tts_config(
        self,
        backend: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        voice: str | None = None,
        api_key: str | None = None,
    ) -> None:
        now = iso_utc(utc_now())
        with self._lock:
            row = self._conn.execute("SELECT backend, base_url, model, voice, api_key FROM tts_config WHERE id = 1").fetchone()
            cur_backend = row["backend"] if row else "kokoro"
            cur_url = row["base_url"] if row else ""
            cur_model = row["model"] if row else ""
            cur_voice = row["voice"] if row else "jf_alpha"
            cur_key = row["api_key"] if row else ""

            new_backend = backend.strip().lower() if backend is not None else cur_backend
            new_url = base_url.strip() if base_url is not None else cur_url
            new_model = model.strip() if model is not None else cur_model
            new_voice = voice.strip() if voice is not None else cur_voice
            if api_key is not None and "..." not in api_key and not set(api_key).issubset({"*"}):
                new_key = api_key.strip()
            elif api_key == "":
                new_key = ""
            else:
                new_key = cur_key

            self._conn.execute(
                "UPDATE tts_config SET backend = ?, base_url = ?, model = ?, voice = ?, api_key = ?, updated_at = ? WHERE id = 1",
                (new_backend, new_url, new_model, new_voice, new_key, now),
            )
            self._conn.commit()

    def save_lang_tts_config(
        self,
        lang: str,
        backend: str,
        base_url: str = "",
        model: str = "",
        voice: str = "",
        api_key: str = "",
    ) -> None:
        code = (lang or "ja").strip().lower()
        now = iso_utc(utc_now())
        with self._lock:
            existing = self._conn.execute("SELECT api_key FROM lang_tts_config WHERE lang = ?", (code,)).fetchone()
            cur_key = existing["api_key"] if existing else ""
            if api_key is not None and "..." not in api_key and not set(api_key).issubset({"*"}):
                new_key = api_key.strip()
            elif api_key == "":
                new_key = ""
            else:
                new_key = cur_key
            self._conn.execute(
                """
                INSERT INTO lang_tts_config (lang, backend, base_url, model, voice, api_key, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(lang) DO UPDATE SET
                    backend = excluded.backend,
                    base_url = excluded.base_url,
                    model = excluded.model,
                    voice = excluded.voice,
                    api_key = excluded.api_key,
                    updated_at = excluded.updated_at
                """,
                (code, backend.strip().lower(), base_url.strip(), model.strip(), voice.strip(), new_key, now),
            )
            self._conn.commit()

    def get_lang_tts_config(self, lang: str) -> dict[str, Any] | None:
        code = (lang or "ja").strip().lower()
        with self._lock:
            row = self._conn.execute(
                "SELECT lang, backend, base_url, model, voice, api_key, updated_at FROM lang_tts_config WHERE lang = ?",
                (code,),
            ).fetchone()
        if not row:
            return None
        return {
            "lang": row["lang"],
            "backend": row["backend"],
            "base_url": row["base_url"],
            "model": row["model"],
            "voice": row["voice"],
            "api_key": row["api_key"],
            "updated_at": row["updated_at"],
        }

    def seed_vocab_items_for_pair(self, items: list[dict], pair_key: str | None = None) -> int:
        """Seed starter vocab items into `vocab_cards` for `pair_key` if that pair has 0 cards."""
        if not items:
            return 0
        pk = pair_key or self.active_pair_key()
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS c FROM vocab_cards WHERE pair_key = ?", (pk,)).fetchone()
            if row and row["c"] > 0:
                return 0
            now = iso_utc(utc_now())
            added = 0
            for it in items:
                if not isinstance(it, dict):
                    continue
                word = str(it.get("word", "")).strip()
                if not word:
                    continue
                cid = f"{pk.replace('->', '_')}-{it.get('id') or uuid.uuid4().hex[:8]}"
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO vocab_cards
                        (id, pair_key, word, reading, romaji, meaning, example, example_reading, level, tags_json, notes,
                         ease, interval_days, reps, lapses, due_at, last_reviewed_at, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', '', 2.5, 0.0, 0, 0, ?, '', ?)
                    """,
                    (
                        cid,
                        pk,
                        word,
                        str(it.get("reading", "")).strip(),
                        str(it.get("ipa", it.get("romaji", ""))).strip(),
                        str(it.get("meaning", "")).strip(),
                        str(it.get("example", "")).strip(),
                        str(it.get("example_reading", "")).strip(),
                        str(it.get("level", "A1")).strip() or "A1",
                        now,
                        now,
                    ),
                )
                added += 1
            self._conn.commit()
            return added

    # ------------------------------------------------------------------
    # Sessions & Messages
    # ------------------------------------------------------------------
    def create_session(self, title: str = "Free chat", mode: str = "chat", scenario: dict | None = None, pair_key: str | None = None) -> dict[str, Any]:
        sid = f"s-{uuid.uuid4().hex[:10]}"
        now = iso_utc(utc_now())
        pk = pair_key or self.active_pair_key()
        scenario_id = scenario.get("id") if isinstance(scenario, dict) else None
        scenario_json = json.dumps(scenario, ensure_ascii=False) if scenario else ""
        with self._lock:
            self._conn.execute(
                "INSERT INTO sessions (id, pair_key, title, mode, scenario_id, scenario_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (sid, pk, title.strip() or "Free chat", mode, scenario_id, scenario_json, now, now),
            )
            self._conn.commit()
        return self.get_session(sid)  # type: ignore[return-value]

    def list_sessions(self, limit: int = 50, pair_key: str | None = None) -> list[dict[str, Any]]:
        pk = pair_key or self.active_pair_key()
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT s.*, (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS message_count
                FROM sessions s
                WHERE s.pair_key = ?
                ORDER BY s.updated_at DESC
                LIMIT ?
                """,
                (pk, limit),
            ).fetchall()
        out = []
        for r in rows:
            out.append({
                "id": r["id"],
                "title": r["title"],
                "mode": r["mode"],
                "scenario_id": r["scenario_id"],
                "scenario": json.loads(r["scenario_json"]) if r["scenario_json"] else None,
                "message_count": r["message_count"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            })
        return out

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if not r:
                return None
            msgs = self._conn.execute(
                "SELECT id, role, content_json, tool_badges_json, pronunciation_json, created_at FROM messages WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            ).fetchall()
        parsed_msgs = []
        for m in msgs:
            try:
                content = json.loads(m["content_json"])
            except Exception:
                content = m["content_json"]
            try:
                badges = json.loads(m["tool_badges_json"]) if m["tool_badges_json"] else []
            except Exception:
                badges = []
            try:
                pron = json.loads(m["pronunciation_json"]) if m["pronunciation_json"] else None
            except Exception:
                pron = None
            parsed_msgs.append({
                "id": m["id"],
                "role": m["role"],
                "content": content,
                "tool_badges": badges,
                "pronunciation": pron,
                "created_at": m["created_at"],
            })
        return {
            "id": r["id"],
            "title": r["title"],
            "mode": r["mode"],
            "scenario_id": r["scenario_id"],
            "scenario": json.loads(r["scenario_json"]) if r["scenario_json"] else None,
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
            "messages": parsed_msgs,
        }

    def delete_session(self, session_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def append_message(
        self,
        session_id: str,
        role: str,
        content: Any,
        tool_badges: list[dict] | None = None,
        pronunciation: dict | None = None,
    ) -> int:
        """Append a message (stripping audio_wav_b64 so DB stays lean)."""
        now = iso_utc(utc_now())
        if isinstance(content, dict) and "audio_wav_b64" in content:
            content = {k: v for k, v in content.items() if k != "audio_wav_b64"}
        c_json = json.dumps(content, ensure_ascii=False)
        b_json = json.dumps(tool_badges or [], ensure_ascii=False)
        p_json = json.dumps(pronunciation, ensure_ascii=False) if pronunciation else ""
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO messages (session_id, role, content_json, tool_badges_json, pronunciation_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (session_id, role, c_json, b_json, p_json, now),
            )
            self._conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (now, session_id))
            self._conn.commit()
            return int(cur.lastrowid)

    # ------------------------------------------------------------------
    # Vocab & SRS
    # ------------------------------------------------------------------
    def _row_to_vocab(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "word": r["word"],
            "reading": r["reading"],
            "romaji": r["romaji"],
            "meaning": r["meaning"],
            "example": r["example"],
            "example_reading": r["example_reading"],
            "level": r["level"],
            "tags": json.loads(r["tags_json"]) if r["tags_json"] else [],
            "notes": r["notes"],
            "context_sentence": r["context_sentence"] if "context_sentence" in r.keys() else "",
            "context_source": r["context_source"] if "context_source" in r.keys() else "",
            "audio_b64": r["audio_b64"] if "audio_b64" in r.keys() else "",
            "ease": r["ease"],
            "stability": r["stability"] if "stability" in r.keys() else 0.0,
            "difficulty": r["difficulty"] if "difficulty" in r.keys() else 5.0,
            "interval_days": r["interval_days"],
            "reps": r["reps"],
            "lapses": r["lapses"],
            "due_at": r["due_at"],
            "last_reviewed_at": r["last_reviewed_at"],
            "status": card_status(r["reps"], r["interval_days"], r["due_at"]),
            "created_at": r["created_at"],
        }

    def vocab_counts(self, pair_key: str | None = None) -> dict[str, int]:
        pk = pair_key or self.active_pair_key()
        with self._lock:
            rows = self._conn.execute("SELECT reps, interval_days, due_at FROM vocab_cards WHERE pair_key = ?", (pk,)).fetchall()
        counts = {"total": len(rows), "new": 0, "due": 0, "learning": 0, "mastered": 0}
        now = utc_now()
        for r in rows:
            st = card_status(r["reps"], r["interval_days"], r["due_at"], now)
            counts[st] = counts.get(st, 0) + 1
        return counts

    def list_vocab(
        self,
        level: str | None = None,
        status: str | None = None,
        query: str | None = None,
        limit: int = 100,
        pair_key: str | None = None,
    ) -> list[dict[str, Any]]:
        pk = pair_key or self.active_pair_key()
        sql = "SELECT * FROM vocab_cards WHERE pair_key = ?"
        params: list[Any] = [pk]
        if level:
            sql += " AND level = ?"
            params.append(level.upper())
        if query:
            like = f"%{query.strip()}%"
            sql += " AND (word LIKE ? OR reading LIKE ? OR meaning LIKE ? OR romaji LIKE ?)"
            params.extend([like, like, like, like])
        sql += " ORDER BY due_at ASC, created_at DESC"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        items = [self._row_to_vocab(r) for r in rows]
        if status and status != "all":
            if status == "due":
                items = [it for it in items if it["status"] in ("due", "new")]
            else:
                items = [it for it in items if it["status"] == status]
        return items[:limit]

    def get_vocab_by_word(self, word: str, pair_key: str | None = None) -> dict[str, Any] | None:
        w = (word or "").strip()
        if not w:
            return None
        pk = pair_key or self.active_pair_key()
        with self._lock:
            r = self._conn.execute(
                "SELECT * FROM vocab_cards WHERE pair_key = ? AND (word = ? OR reading = ? OR id = ?) LIMIT 1",
                (pk, w, w, w),
            ).fetchone()
            if r is not None:
                return self._row_to_vocab(r)
            # Lemmatized / inflection-tolerant fallback for implicit SRS credit
            tgt_lang = pk.split("->", 1)[1] if "->" in pk else "ja"
            cands = lemma_candidates(w, lang=tgt_lang)
            if len(cands) > 1:
                placeholders = ",".join("?" for _ in cands)
                r2 = self._conn.execute(
                    f"SELECT * FROM vocab_cards WHERE pair_key = ? AND (LOWER(word) IN ({placeholders}) OR LOWER(reading) IN ({placeholders})) LIMIT 1",
                    [pk, *[c.lower() for c in cands], *[c.lower() for c in cands]],
                ).fetchone()
                if r2 is not None:
                    return self._row_to_vocab(r2)
        return None

    def upsert_vocab(
        self,
        word: str,
        reading: str = "",
        romaji: str = "",
        meaning: str = "",
        example: str = "",
        example_reading: str = "",
        level: str = "N5",
        tags: list[str] | None = None,
        notes: str = "",
        context_sentence: str = "",
        context_source: str = "",
        audio_b64: str = "",
    ) -> tuple[dict[str, Any], bool]:
        """Insert or update a vocab card. Returns (card_dict, created)."""
        w = (word or "").strip()
        if not w:
            raise ValueError("Vocab word cannot be empty.")
        now = iso_utc(utc_now())
        existing = self.get_vocab_by_word(w)
        if existing:
            merged_tags = sorted(set(existing["tags"]) | set(tags or []))
            with self._lock:
                self._conn.execute(
                    """
                    UPDATE vocab_cards
                    SET reading = ?, romaji = ?, meaning = ?, example = ?, example_reading = ?,
                        level = ?, tags_json = ?, notes = ?,
                        context_sentence = ?, context_source = ?, audio_b64 = ?
                    WHERE id = ?
                    """,
                    (
                        reading or existing["reading"],
                        romaji or existing["romaji"],
                        meaning or existing["meaning"],
                        example or existing["example"],
                        example_reading or existing["example_reading"],
                        (level or existing["level"]).upper(),
                        json.dumps(merged_tags, ensure_ascii=False),
                        notes or existing["notes"],
                        context_sentence or existing.get("context_sentence", ""),
                        context_source or existing.get("context_source", ""),
                        audio_b64 or existing.get("audio_b64", ""),
                        existing["id"],
                    ),
                )
                self._conn.commit()
            return self.get_vocab_by_word(existing["id"]) or existing, False

        cid = f"v-{uuid.uuid4().hex[:8]}"
        pk = self.active_pair_key()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO vocab_cards
                    (id, pair_key, word, reading, romaji, meaning, example, example_reading, level, tags_json, notes,
                     context_sentence, context_source, audio_b64,
                     ease, interval_days, reps, lapses, due_at, last_reviewed_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 2.5, 0.0, 0, 0, ?, '', ?)
                """,
                (
                    cid,
                    pk,
                    w,
                    reading,
                    romaji,
                    meaning,
                    example,
                    example_reading,
                    (level or "N5").upper(),
                    json.dumps(tags or [], ensure_ascii=False),
                    notes,
                    context_sentence,
                    context_source,
                    audio_b64,
                    now,
                    now,
                ),
            )
            self._conn.commit()
        return self.get_vocab_by_word(cid, pair_key=pk), True  # type: ignore[return-value]

    def get_srs_study_queue(
        self,
        lang: str | None = None,
        mode: str = "recognition",
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Fetch due (or upcoming) vocab cards for multi-mode SRS study."""
        study_mode = (mode or "recognition").strip().lower()
        if study_mode not in ("recognition", "cloze", "listening", "speaking"):
            study_mode = "recognition"
        lim = max(1, int(limit))
        lang_val = (lang or "").strip()
        if not lang_val:
            sql = "SELECT * FROM vocab_cards WHERE pair_key = ? ORDER BY due_at ASC, created_at DESC"
            params: list[Any] = [self.active_pair_key()]
        elif "->" in lang_val:
            sql = "SELECT * FROM vocab_cards WHERE pair_key = ? ORDER BY due_at ASC, created_at DESC"
            params = [lang_val]
        else:
            sql = "SELECT * FROM vocab_cards WHERE pair_key LIKE ? ORDER BY due_at ASC, created_at DESC"
            params = [f"%->{lang_val.lower()}"]

        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()

        cards = [self._row_to_vocab(r) for r in rows]
        due_cards = [c for c in cards if c["status"] in ("due", "new")]
        upcoming_cards = [c for c in cards if c["status"] not in ("due", "new")]
        selected = (due_cards + upcoming_cards)[:lim]

        for card in selected:
            card["mode"] = study_mode
            ctx = (card.get("context_sentence") or "").strip()
            word = (card.get("word") or "").strip()
            if ctx:
                if word and word in ctx:
                    cloze = ctx.replace(word, "_____")
                elif word:
                    cloze = re.sub(re.escape(word), "_____", ctx, flags=re.IGNORECASE)
                else:
                    cloze = ctx
            else:
                cloze = ""
            card["cloze_sentence"] = cloze
        return selected

    def review_vocab(self, word_or_id: str, grade: str) -> dict[str, Any]:
        card = self.get_vocab_by_word(word_or_id)
        if not card:
            raise KeyError(f"Vocab card not found: {word_or_id!r}")
        nxt = schedule_review(
            grade=grade,
            ease=card["ease"],
            interval_days=card["interval_days"],
            reps=card["reps"],
            lapses=card["lapses"],
            stability=card.get("stability", 0.0),
            difficulty=card.get("difficulty", 5.0),
            last_reviewed_at=card.get("last_reviewed_at", ""),
        )
        with self._lock:
            self._conn.execute(
                """
                UPDATE vocab_cards
                SET ease = ?, stability = ?, difficulty = ?, interval_days = ?, reps = ?, lapses = ?, due_at = ?, last_reviewed_at = ?
                WHERE id = ?
                """,
                (
                    nxt.ease,
                    nxt.stability,
                    nxt.difficulty,
                    nxt.interval_days,
                    nxt.reps,
                    nxt.lapses,
                    nxt.due_at,
                    nxt.last_reviewed_at,
                    card["id"],
                ),
            )
            self._conn.commit()
        return self.get_vocab_by_word(card["id"])  # type: ignore[return-value]

    def mark_vocab_mastered_bulk(self, items: list[dict[str, Any]], pair_key: str | None = None) -> int:
        """Bulk-mark pack frequency vocabulary entries as mastered for learner catch-up."""
        if not items:
            return 0
        pk = pair_key or self.active_pair_key()
        now_dt = utc_now()
        now = iso_utc(now_dt)
        from datetime import timedelta
        due_future = iso_utc(now_dt + timedelta(days=45))
        count = 0
        with self._lock:
            for item in items:
                w = str(item.get("word") or "").strip()
                if not w:
                    continue
                existing = self._conn.execute(
                    "SELECT id FROM vocab_cards WHERE pair_key = ? AND word = ? LIMIT 1",
                    (pk, w),
                ).fetchone()
                if existing:
                    self._conn.execute(
                        """
                        UPDATE vocab_cards
                        SET reps = MAX(reps, 4), interval_days = MAX(interval_days, 45.0),
                            stability = MAX(stability, 45.0), difficulty = MIN(difficulty, 3.5),
                            due_at = ?, last_reviewed_at = ?
                        WHERE id = ?
                        """,
                        (due_future, now, existing["id"]),
                    )
                else:
                    cid = f"v-{uuid.uuid4().hex[:8]}"
                    self._conn.execute(
                        """
                        INSERT INTO vocab_cards
                            (id, pair_key, word, reading, romaji, meaning, example, example_reading, level, tags_json, notes,
                             ease, stability, difficulty, interval_days, reps, lapses, due_at, last_reviewed_at, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 2.6, 45.0, 3.5, 45.0, 4, 0, ?, ?, ?)
                        """,
                        (
                            cid,
                            pk,
                            w,
                            str(item.get("reading") or ""),
                            str(item.get("romaji") or ""),
                            str(item.get("meaning") or ""),
                            str(item.get("example") or ""),
                            str(item.get("example_reading") or ""),
                            str(item.get("tier") or item.get("level") or "A1").upper(),
                            json.dumps(["catchup_known"], ensure_ascii=False),
                            "Marked known during progress catch-up",
                            due_future,
                            now,
                            now,
                        ),
                    )
                count += 1
            self._conn.commit()
        return count

    # ------------------------------------------------------------------
    # Error Patterns (Weak Spots)
    # ------------------------------------------------------------------
    def log_error(
        self,
        category: str,
        pattern: str,
        severity: str = "medium",
        example: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        cat = (category or "pronunciation").strip().lower()
        if cat not in ("pronunciation", "grammar"):
            cat = "grammar"
        pat = (pattern or "").strip().lower()
        if not pat:
            raise ValueError("Error pattern cannot be empty.")
        sev = (severity or "medium").strip().lower()
        if sev not in ("low", "medium", "high"):
            sev = "medium"
        now = iso_utc(utc_now())
        pk = self.active_pair_key()
        with self._lock:
            row = self._conn.execute("SELECT * FROM error_patterns WHERE pair_key = ? AND pattern = ?", (pk, pat)).fetchone()
            if row:
                self._conn.execute(
                    """
                    UPDATE error_patterns
                    SET category = ?, severity = ?, count = count + 1,
                        last_example = COALESCE(NULLIF(?, ''), last_example),
                        note = COALESCE(NULLIF(?, ''), note),
                        resolved = 0, last_seen_at = ?
                    WHERE pair_key = ? AND pattern = ?
                    """,
                    (cat, sev, example.strip(), note.strip(), now, pk, pat),
                )
            else:
                self._conn.execute(
                    """
                    INSERT INTO error_patterns (pair_key, category, pattern, severity, count, last_example, note, resolved, first_seen_at, last_seen_at)
                    VALUES (?, ?, ?, ?, 1, ?, ?, 0, ?, ?)
                    """,
                    (pk, cat, pat, sev, example.strip(), note.strip(), now, now),
                )
            self._conn.commit()
            r = self._conn.execute("SELECT * FROM error_patterns WHERE pair_key = ? AND pattern = ?", (pk, pat)).fetchone()
        return self._row_to_error(r)

    def resolve_error(self, pattern: str, note: str = "") -> dict[str, Any] | None:
        pat = (pattern or "").strip().lower()
        now = iso_utc(utc_now())
        pk = self.active_pair_key()
        with self._lock:
            row = self._conn.execute("SELECT * FROM error_patterns WHERE pair_key = ? AND pattern = ?", (pk, pat)).fetchone()
            if not row:
                return None
            self._conn.execute(
                """
                UPDATE error_patterns
                SET resolved = 1,
                    note = COALESCE(NULLIF(?, ''), note),
                    last_seen_at = ?
                WHERE pair_key = ? AND pattern = ?
                """,
                (note.strip(), now, pk, pat),
            )
            self._conn.commit()
            r = self._conn.execute("SELECT * FROM error_patterns WHERE pair_key = ? AND pattern = ?", (pk, pat)).fetchone()
        return self._row_to_error(r)

    def list_errors(self, include_resolved: bool = True, pair_key: str | None = None) -> list[dict[str, Any]]:
        pk = pair_key or self.active_pair_key()
        sql = "SELECT * FROM error_patterns WHERE pair_key = ?"
        if not include_resolved:
            sql += " AND resolved = 0"
        sql += " ORDER BY resolved ASC, count DESC, last_seen_at DESC"
        with self._lock:
            rows = self._conn.execute(sql, (pk,)).fetchall()
        return [self._row_to_error(r) for r in rows]

    @staticmethod
    def _row_to_error(r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "category": r["category"],
            "pattern": r["pattern"],
            "severity": r["severity"],
            "count": r["count"],
            "last_example": r["last_example"],
            "note": r["note"],
            "resolved": bool(r["resolved"]),
            "first_seen_at": r["first_seen_at"],
            "last_seen_at": r["last_seen_at"],
        }

    # ------------------------------------------------------------------
    # Living Per-Pair Tutor Notes
    # ------------------------------------------------------------------
    def list_pair_notes(self, pair_key: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        pk = pair_key or self.active_pair_key()
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, pair_key, category, note, source, created_at, updated_at FROM pair_notes WHERE pair_key = ? ORDER BY updated_at DESC, id DESC LIMIT ?",
                (pk, limit),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "pair_key": r["pair_key"],
                "category": r["category"],
                "note": r["note"],
                "source": r["source"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def save_pair_note(
        self,
        category: str,
        note: str,
        source: str = "tutor",
        note_id: int | None = None,
        pair_key: str | None = None,
    ) -> dict[str, Any]:
        text = (note or "").strip()
        if not text:
            raise ValueError("Note text cannot be empty.")
        cat = (category or "interference").strip().lower()
        if cat not in ("interference", "pronunciation_cue", "grammar_tip", "preference", "custom"):
            cat = "custom"
        src = "user" if source == "user" else "tutor"
        pk = pair_key or self.active_pair_key()
        now = iso_utc(utc_now())
        with self._lock:
            if note_id is not None:
                cur = self._conn.execute(
                    "UPDATE pair_notes SET category = ?, note = ?, source = ?, updated_at = ? WHERE id = ? AND pair_key = ?",
                    (cat, text, src, now, int(note_id), pk),
                )
                if cur.rowcount == 0:
                    raise KeyError(f"Pair note #{note_id} not found for {pk}")
                nid = int(note_id)
            else:
                cur = self._conn.execute(
                    "INSERT INTO pair_notes (pair_key, category, note, source, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (pk, cat, text, src, now, now),
                )
                nid = int(cur.lastrowid)
            self._conn.commit()
            r = self._conn.execute(
                "SELECT id, pair_key, category, note, source, created_at, updated_at FROM pair_notes WHERE id = ?",
                (nid,),
            ).fetchone()
        return {
            "id": r["id"],
            "pair_key": r["pair_key"],
            "category": r["category"],
            "note": r["note"],
            "source": r["source"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    def delete_pair_note(self, note_id: int, pair_key: str | None = None) -> bool:
        pk = pair_key or self.active_pair_key()
        with self._lock:
            cur = self._conn.execute("DELETE FROM pair_notes WHERE id = ? AND pair_key = ?", (int(note_id), pk))
            self._conn.commit()
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Meta key/value store (e.g., onboarding_completed)
    # ------------------------------------------------------------------
    def get_meta(self, key: str, default: str | None = None) -> str | None:
        k = (key or "").strip()
        if not k:
            return default
        with self._lock:
            row = self._conn.execute("SELECT value FROM meta WHERE key = ?", (k,)).fetchone()
        return row["value"] if row is not None else default

    def set_meta(self, key: str, value: str) -> None:
        k = (key or "").strip()
        if not k:
            raise ValueError("Meta key cannot be empty.")
        now = iso_utc(utc_now())
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO meta (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (k, str(value), now),
            )
            self._conn.commit()

    # ------------------------------------------------------------------
    # Study Activity & Streaks
    # ------------------------------------------------------------------
    def record_activity(
        self,
        pair: str | None = None,
        seconds: int = 0,
        reviews: int = 0,
        turns: int = 0,
        drills: int = 0,
        day: str | None = None,
    ) -> dict[str, Any]:
        pk = (pair or "").strip() or self.active_pair_key()
        day_str = (day or "").strip() or utc_now().strftime("%Y-%m-%d")
        sec = max(0, int(seconds))
        rev = max(0, int(reviews))
        trn = max(0, int(turns))
        drl = max(0, int(drills))
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO study_activity (pair, day, seconds, reviews, turns, drills)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(pair, day) DO UPDATE SET
                    seconds = study_activity.seconds + excluded.seconds,
                    reviews = study_activity.reviews + excluded.reviews,
                    turns = study_activity.turns + excluded.turns,
                    drills = study_activity.drills + excluded.drills
                """,
                (pk, day_str, sec, rev, trn, drl),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT id, pair, day, seconds, reviews, turns, drills FROM study_activity WHERE pair = ? AND day = ?",
                (pk, day_str),
            ).fetchone()
        return {
            "id": row["id"],
            "pair": row["pair"],
            "day": row["day"],
            "seconds": row["seconds"],
            "reviews": row["reviews"],
            "turns": row["turns"],
            "drills": row["drills"],
        }

    def get_streak_stats(self, pair: str | None = None) -> dict[str, int]:
        pk = (pair or "").strip() or self.active_pair_key()
        today = utc_now().date()
        today_str = today.isoformat()
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT day, seconds, reviews, turns, drills
                FROM study_activity
                WHERE pair = ?
                """,
                (pk,),
            ).fetchall()

        today_seconds = 0
        today_reviews = 0
        today_turns = 0
        today_drills = 0
        active_dates: set[date] = set()

        for r in rows:
            is_active = (
                int(r["seconds"]) > 0
                or int(r["reviews"]) > 0
                or int(r["turns"]) > 0
                or int(r["drills"]) > 0
            )
            if r["day"] == today_str:
                today_seconds = int(r["seconds"])
                today_reviews = int(r["reviews"])
                today_turns = int(r["turns"])
                today_drills = int(r["drills"])
            if is_active:
                try:
                    active_dates.add(date.fromisoformat(str(r["day"])))
                except ValueError:
                    pass

        streak_days = 0
        if today in active_dates:
            cursor = today
        elif (today - timedelta(days=1)) in active_dates:
            cursor = today - timedelta(days=1)
        else:
            cursor = None
        while cursor is not None and cursor in active_dates:
            streak_days += 1
            cursor = cursor - timedelta(days=1)

        active_days_30d = sum(1 for d in active_dates if 0 <= (today - d).days < 30)
        today_minutes = int(round(today_seconds / 60.0)) if today_seconds > 0 else 0

        return {
            "streak_days": streak_days,
            "today_minutes": today_minutes,
            "today_reviews": today_reviews,
            "today_turns": today_turns,
            "today_drills": today_drills,
            "active_days_30d": active_days_30d,
        }

    # ------------------------------------------------------------------
    # Grammar Progress Milestones
    # ------------------------------------------------------------------
    def get_grammar_progress(self, pair: str | None = None) -> dict[str, dict[str, Any]]:
        pk = (pair or "").strip() or self.active_pair_key()
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, pair, pattern_id, tier, status, practice_count, last_practiced_at
                FROM grammar_progress
                WHERE pair = ?
                """,
                (pk,),
            ).fetchall()
        return {
            r["pattern_id"]: {
                "id": r["id"],
                "pair": r["pair"],
                "pattern_id": r["pattern_id"],
                "tier": r["tier"],
                "status": r["status"],
                "practice_count": r["practice_count"],
                "last_practiced_at": r["last_practiced_at"],
            }
            for r in rows
        }

    def upsert_grammar_progress(
        self,
        pair: str,
        pattern_id: str,
        tier: str = "",
        status: str = "practicing",
        increment: int = 1,
    ) -> dict[str, Any]:
        pk = (pair or "").strip() or self.active_pair_key()
        pid = (pattern_id or "").strip()
        if not pid:
            raise ValueError("Grammar pattern_id cannot be empty.")
        t = (tier or "").strip().upper()
        st = (status or "practicing").strip().lower()
        inc = max(0, int(increment))
        now = iso_utc(utc_now())
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO grammar_progress (pair, pattern_id, tier, status, practice_count, last_practiced_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(pair, pattern_id) DO UPDATE SET
                    tier = COALESCE(NULLIF(excluded.tier, ''), grammar_progress.tier),
                    status = excluded.status,
                    practice_count = grammar_progress.practice_count + excluded.practice_count,
                    last_practiced_at = excluded.last_practiced_at
                """,
                (pk, pid, t, st, inc, now),
            )
            self._conn.commit()
            r = self._conn.execute(
                """
                SELECT id, pair, pattern_id, tier, status, practice_count, last_practiced_at
                FROM grammar_progress
                WHERE pair = ? AND pattern_id = ?
                """,
                (pk, pid),
            ).fetchone()
        return {
            "id": r["id"],
            "pair": r["pair"],
            "pattern_id": r["pattern_id"],
            "tier": r["tier"],
            "status": r["status"],
            "practice_count": r["practice_count"],
            "last_practiced_at": r["last_practiced_at"],
        }

    # ------------------------------------------------------------------
    # Immersion & Bulk Import Helpers
    # ------------------------------------------------------------------
    def list_known_and_deck_words(self, pair: str | None = None) -> tuple[set[str], set[str]]:
        """Return (mastered_words, all_deck_words) for fast immersion/tokenization checks."""
        pk = (pair or "").strip() or self.active_pair_key()
        with self._lock:
            rows = self._conn.execute(
                "SELECT word, reps, interval_days, due_at FROM vocab_cards WHERE pair_key = ?",
                (pk,),
            ).fetchall()
        now = utc_now()
        mastered: set[str] = set()
        all_deck: set[str] = set()
        for r in rows:
            w = str(r["word"] or "").strip()
            if not w:
                continue
            all_deck.add(w)
            if card_status(r["reps"], r["interval_days"], r["due_at"], now) == "mastered":
                mastered.add(w)
        return mastered, all_deck

    def bulk_import_vocab(
        self,
        cards: list[dict[str, Any]],
        pair: str | None = None,
        default_level: str = "N5",
    ) -> dict[str, int]:
        """Bulk-insert vocabulary cards for a pair, skipping empty or duplicate words."""
        pk = (pair or "").strip() or self.active_pair_key()
        fallback_level = (default_level or "N5").strip().upper() or "N5"
        total = len(cards)
        imported = 0
        skipped = 0
        if not cards:
            return {"imported": 0, "skipped": 0, "total": 0}
        now = iso_utc(utc_now())
        with self._lock:
            for item in cards:
                if not isinstance(item, dict):
                    skipped += 1
                    continue
                word = str(item.get("word") or "").strip()
                if not word:
                    skipped += 1
                    continue
                raw_tags = item.get("tags")
                if isinstance(raw_tags, list):
                    tags = [str(t).strip() for t in raw_tags if str(t).strip()]
                elif isinstance(raw_tags, str):
                    tags = [t.strip() for t in raw_tags.split(",") if t.strip()]
                else:
                    tags = []
                level = str(item.get("level") or item.get("tier") or fallback_level).strip().upper() or fallback_level
                cid = f"v-{uuid.uuid4().hex[:8]}"
                cur = self._conn.execute(
                    """
                    INSERT OR IGNORE INTO vocab_cards
                        (id, pair_key, word, reading, romaji, meaning, example, example_reading, level, tags_json, notes,
                         ease, interval_days, reps, lapses, due_at, last_reviewed_at, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 2.5, 0.0, 0, 0, ?, '', ?)
                    """,
                    (
                        cid,
                        pk,
                        word,
                        str(item.get("reading") or "").strip(),
                        str(item.get("romaji") or item.get("ipa") or "").strip(),
                        str(item.get("meaning") or "").strip(),
                        str(item.get("example") or "").strip(),
                        str(item.get("example_reading") or "").strip(),
                        level,
                        json.dumps(tags, ensure_ascii=False),
                        str(item.get("notes") or "").strip(),
                        now,
                        now,
                    ),
                )
                if cur.rowcount > 0:
                    imported += 1
                else:
                    skipped += 1
            self._conn.commit()
        return {"imported": imported, "skipped": skipped, "total": total}

    # ------------------------------------------------------------------
    # Weak-Phoneme Mastery Tracking
    # ------------------------------------------------------------------
    def record_phoneme_stats(self, lang: str, observations: list[dict[str, Any]]) -> None:
        """Record per-phoneme pronunciation observations (phoneme, is_error, confidence)."""
        if not observations:
            return
        lang_code = (lang or "").strip().lower()
        if not lang_code:
            pk = self.active_pair_key()
            lang_code = pk.split("->", 1)[1] if "->" in pk else "ja"
        now = iso_utc(utc_now())
        with self._lock:
            for obs in observations:
                if not isinstance(obs, dict):
                    continue
                ph = str(obs.get("phoneme") or "").strip()
                if not ph:
                    continue
                err = 1 if bool(obs.get("is_error", False)) else 0
                try:
                    conf = float(obs.get("confidence", 1.0))
                except (TypeError, ValueError):
                    conf = 1.0
                self._conn.execute(
                    """
                    INSERT INTO phoneme_stats (lang, phoneme, attempts, errors, confidence_sum, updated_at)
                    VALUES (?, ?, 1, ?, ?, ?)
                    ON CONFLICT(lang, phoneme) DO UPDATE SET
                        attempts = phoneme_stats.attempts + 1,
                        errors = phoneme_stats.errors + excluded.errors,
                        confidence_sum = phoneme_stats.confidence_sum + excluded.confidence_sum,
                        updated_at = excluded.updated_at
                    """,
                    (lang_code, ph, err, conf, now),
                )
            self._conn.commit()

    def get_weak_phonemes(self, lang: str, limit: int = 8) -> list[dict[str, Any]]:
        """Return weakest phonemes sorted by highest error_rate and lowest avg_confidence."""
        lang_code = (lang or "").strip().lower()
        lim = max(1, int(limit))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT phoneme, attempts, errors, confidence_sum
                FROM phoneme_stats
                WHERE lang = ? AND attempts > 0
                """,
                (lang_code,),
            ).fetchall()
        results: list[dict[str, Any]] = []
        for r in rows:
            attempts = int(r["attempts"])
            errors = int(r["errors"])
            conf_sum = float(r["confidence_sum"])
            error_rate = errors / attempts if attempts > 0 else 0.0
            avg_conf = conf_sum / attempts if attempts > 0 else 0.0
            results.append({
                "phoneme": r["phoneme"],
                "attempts": attempts,
                "errors": errors,
                "error_rate": round(error_rate, 4),
                "avg_confidence": round(avg_conf, 4),
            })
        results.sort(key=lambda x: (-x["error_rate"], x["avg_confidence"], -x["attempts"], x["phoneme"]))
        return results[:lim]

    # ------------------------------------------------------------------
    # Persistent Immersion Library
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_library_item(r: sqlite3.Row, include_text: bool = True) -> dict[str, Any]:
        item: dict[str, Any] = {
            "id": r["id"],
            "lang": r["lang"],
            "title": r["title"],
            "source_type": r["source_type"],
            "known_pct": float(r["known_pct"]),
            "word_count": int(r["word_count"]),
            "read_progress": float(r["read_progress"]),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }
        if include_text:
            item["text"] = r["text"]
        else:
            item["preview"] = (r["text"] or "")[:160]
        return item

    def save_library_item(
        self,
        lang: str,
        title: str,
        text: str,
        source_type: str = "article",
        known_pct: float = 0.0,
        word_count: int = 0,
    ) -> dict[str, Any]:
        """Save a new reading/immersion text into the persistent library."""
        item_id = f"lib-{uuid.uuid4().hex[:10]}"
        lang_code = (lang or "ja").strip().lower()
        t = (title or "").strip() or "Untitled"
        src_type = (source_type or "article").strip().lower()
        body = text or ""
        kp = float(known_pct)
        wc = max(0, int(word_count))
        now = iso_utc(utc_now())
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO immersion_library
                    (id, lang, title, source_type, text, known_pct, word_count, read_progress, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0.0, ?, ?)
                """,
                (item_id, lang_code, t, src_type, body, kp, wc, now, now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM immersion_library WHERE id = ?", (item_id,)).fetchone()
        return self._row_to_library_item(row, include_text=True)

    def list_library_items(self, lang: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        """List saved library items with a 160-char preview instead of full text."""
        lim = max(1, int(limit))
        sql = "SELECT * FROM immersion_library"
        params: list[Any] = []
        if lang and lang.strip():
            sql += " WHERE lang = ?"
            params.append(lang.strip().lower())
        sql += " ORDER BY updated_at DESC, created_at DESC LIMIT ?"
        params.append(lim)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_library_item(r, include_text=False) for r in rows]

    def get_library_item(self, item_id: str) -> dict[str, Any] | None:
        """Fetch a single immersion library item including full text."""
        with self._lock:
            row = self._conn.execute("SELECT * FROM immersion_library WHERE id = ?", (item_id,)).fetchone()
        if not row:
            return None
        return self._row_to_library_item(row, include_text=True)

    def update_library_progress(
        self,
        item_id: str,
        read_progress: float,
        known_pct: float | None = None,
    ) -> dict[str, Any] | None:
        """Update reading progress (and optionally known_pct) on a library item."""
        now = iso_utc(utc_now())
        rp = max(0.0, float(read_progress))
        with self._lock:
            if known_pct is not None:
                cur = self._conn.execute(
                    "UPDATE immersion_library SET read_progress = ?, known_pct = ?, updated_at = ? WHERE id = ?",
                    (rp, float(known_pct), now, item_id),
                )
            else:
                cur = self._conn.execute(
                    "UPDATE immersion_library SET read_progress = ?, updated_at = ? WHERE id = ?",
                    (rp, now, item_id),
                )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            row = self._conn.execute("SELECT * FROM immersion_library WHERE id = ?", (item_id,)).fetchone()
        return self._row_to_library_item(row, include_text=True) if row else None

    def delete_library_item(self, item_id: str) -> bool:
        """Delete a library item by ID."""
        with self._lock:
            cur = self._conn.execute("DELETE FROM immersion_library WHERE id = ?", (item_id,))
            self._conn.commit()
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Conversation Debriefs & Mistake Notebook
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_mistake(r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "lang": r["lang"],
            "session_id": r["session_id"],
            "user_said": r["user_said"],
            "natural_phrasing": r["natural_phrasing"],
            "explanation": r["explanation"],
            "category": r["category"],
            "mastered": bool(r["mastered"]),
            "created_at": r["created_at"],
        }

    def add_mistake(
        self,
        lang: str,
        user_said: str,
        natural_phrasing: str,
        explanation: str = "",
        category: str = "phrasing",
        session_id: str = "",
    ) -> dict[str, Any]:
        """Record a conversation mistake / more-natural phrasing entry."""
        mid = f"mk-{uuid.uuid4().hex[:10]}"
        lang_code = (lang or "ja").strip().lower()
        cat = (category or "phrasing").strip().lower()
        now = iso_utc(utc_now())
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO mistake_notebook
                    (id, lang, session_id, user_said, natural_phrasing, explanation, category, mastered, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    mid,
                    lang_code,
                    (session_id or "").strip(),
                    (user_said or "").strip(),
                    (natural_phrasing or "").strip(),
                    (explanation or "").strip(),
                    cat,
                    now,
                ),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM mistake_notebook WHERE id = ?", (mid,)).fetchone()
        return self._row_to_mistake(row)

    def list_mistakes(
        self,
        lang: str | None = None,
        include_mastered: bool = True,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List mistake notebook entries filtered by language and mastery status."""
        lim = max(1, int(limit))
        sql = "SELECT * FROM mistake_notebook WHERE 1=1"
        params: list[Any] = []
        if lang and lang.strip():
            sql += " AND lang = ?"
            params.append(lang.strip().lower())
        if not include_mastered:
            sql += " AND mastered = 0"
        sql += " ORDER BY mastered ASC, created_at DESC LIMIT ?"
        params.append(lim)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_mistake(r) for r in rows]

    def toggle_mistake_mastered(
        self,
        mistake_id: str,
        mastered: bool | None = None,
    ) -> dict[str, Any] | None:
        """Toggle or explicitly set the mastered flag on a mistake notebook entry."""
        with self._lock:
            row = self._conn.execute("SELECT * FROM mistake_notebook WHERE id = ?", (mistake_id,)).fetchone()
            if not row:
                return None
            new_val = (0 if row["mastered"] else 1) if mastered is None else (1 if mastered else 0)
            self._conn.execute("UPDATE mistake_notebook SET mastered = ? WHERE id = ?", (new_val, mistake_id))
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM mistake_notebook WHERE id = ?", (mistake_id,)).fetchone()
        return self._row_to_mistake(updated) if updated else None

    def delete_mistake(self, mistake_id: str) -> bool:
        """Delete a mistake notebook entry by ID."""
        with self._lock:
            cur = self._conn.execute("DELETE FROM mistake_notebook WHERE id = ?", (mistake_id,))
            self._conn.commit()
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Writing / Journal Coach Entries
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_journal_entry(r: sqlite3.Row) -> dict[str, Any]:
        try:
            feedback = json.loads(r["feedback_json"]) if r["feedback_json"] else {}
        except Exception:
            feedback = {}
        return {
            "id": r["id"],
            "lang": r["lang"],
            "prompt": r["prompt"],
            "user_text": r["user_text"],
            "corrected_text": r["corrected_text"],
            "feedback": feedback,
            "created_at": r["created_at"],
        }

    def save_journal_entry(
        self,
        lang: str,
        user_text: str,
        prompt: str = "",
        corrected_text: str = "",
        feedback: dict | None = None,
    ) -> dict[str, Any]:
        """Save a writing / journal entry along with tutor corrections and feedback."""
        jid = f"jn-{uuid.uuid4().hex[:10]}"
        lang_code = (lang or "ja").strip().lower()
        fb_json = json.dumps(feedback or {}, ensure_ascii=False)
        now = iso_utc(utc_now())
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO journal_entries (id, lang, prompt, user_text, corrected_text, feedback_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (jid, lang_code, prompt or "", user_text or "", corrected_text or "", fb_json, now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM journal_entries WHERE id = ?", (jid,)).fetchone()
        return self._row_to_journal_entry(row)

    def list_journal_entries(self, lang: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        """List recent journal entries, optionally filtered by language."""
        lim = max(1, int(limit))
        sql = "SELECT * FROM journal_entries"
        params: list[Any] = []
        if lang and lang.strip():
            sql += " WHERE lang = ?"
            params.append(lang.strip().lower())
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(lim)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_journal_entry(r) for r in rows]

    # ------------------------------------------------------------------
    # Script / Alphabet Mastery Progress
    # ------------------------------------------------------------------
    def record_script_attempt(self, lang: str, char: str, is_correct: bool) -> dict[str, Any]:
        """Record a script/character recognition attempt; marks mastered when correct>=3 and accuracy>=0.75."""
        lang_code = (lang or "ja").strip().lower()
        ch = (char or "").strip()
        if not ch:
            raise ValueError("Script character cannot be empty.")
        now = iso_utc(utc_now())
        with self._lock:
            existing = self._conn.execute(
                "SELECT attempts, correct FROM script_progress WHERE lang = ? AND char = ?",
                (lang_code, ch),
            ).fetchone()
            attempts = (int(existing["attempts"]) if existing else 0) + 1
            correct = (int(existing["correct"]) if existing else 0) + (1 if is_correct else 0)
            accuracy = correct / attempts if attempts > 0 else 0.0
            mastered = 1 if (correct >= 3 and accuracy >= 0.75) else 0
            self._conn.execute(
                """
                INSERT INTO script_progress (lang, char, attempts, correct, mastered, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(lang, char) DO UPDATE SET
                    attempts = excluded.attempts,
                    correct = excluded.correct,
                    mastered = excluded.mastered,
                    updated_at = excluded.updated_at
                """,
                (lang_code, ch, attempts, correct, mastered, now),
            )
            self._conn.commit()
        return {
            "lang": lang_code,
            "char": ch,
            "attempts": attempts,
            "correct": correct,
            "accuracy": round(accuracy, 4),
            "mastered": bool(mastered),
            "updated_at": now,
        }

    def get_script_progress(self, lang: str) -> dict[str, dict[str, Any]]:
        """Return per-character script mastery progress for a language."""
        lang_code = (lang or "ja").strip().lower()
        with self._lock:
            rows = self._conn.execute(
                "SELECT lang, char, attempts, correct, mastered, updated_at FROM script_progress WHERE lang = ?",
                (lang_code,),
            ).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            attempts = int(r["attempts"])
            correct = int(r["correct"])
            out[r["char"]] = {
                "lang": r["lang"],
                "char": r["char"],
                "attempts": attempts,
                "correct": correct,
                "accuracy": round(correct / attempts, 4) if attempts > 0 else 0.0,
                "mastered": bool(r["mastered"]),
                "updated_at": r["updated_at"],
            }
        return out
