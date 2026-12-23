"""Kotoba language packs.

A language pack is a directory under ``packs/<id>/`` containing a
``pack.json`` manifest plus content files (scenarios, phrases, optional
meta/curriculum data).  The core tutor model and server stay language-agnostic;
the active pack supplies the target language, prompt instructions, levels,
voices, ASR language, pronunciation engine and UI strings.

This module intentionally uses only the standard library so the training
pipeline and the runtime server can import the exact same loader.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
PACKS_DIR = Path(os.environ.get("KOTOBA_PACKS_DIR", ROOT / "packs"))
DEFAULT_PACK_ID = os.environ.get("KOTOBA_DEFAULT_PACK", "ja")

_cache: dict[str, dict[str, Any]] = {}


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def pack_dir(pack_id: str) -> Path:
    # Pack ids are directory names; reject path traversal.
    if not pack_id or "/" in pack_id or "\\" in pack_id or pack_id.startswith("."):
        raise ValueError(f"Invalid language pack id: {pack_id!r}")
    return PACKS_DIR / pack_id


def available_pack_ids() -> list[str]:
    if not PACKS_DIR.is_dir():
        return []
    ids = [
        p.name
        for p in PACKS_DIR.iterdir()
        if p.is_dir() and not p.name.startswith(".") and (p / "pack.json").is_file()
    ]
    ids.sort(key=lambda x: (x != DEFAULT_PACK_ID, x))
    return ids


def _normalize_scenario(raw: dict[str, Any], index: int, pack_id: str) -> dict[str, Any]:
    title = raw.get("title") or raw.get("title_native") or raw.get("title_ja") or raw.get("en") or ""
    return {
        **raw,
        "id": raw.get("id", index),
        "pack": pack_id,
        "title": title,
        "title_native": title,
        # Kept for older clients; for non-Japanese packs it holds the native title.
        "title_ja": raw.get("title_ja", title),
        "en": raw.get("en", ""),
        "level": raw.get("level", ""),
        "register": raw.get("register", ""),
        "tutor_role": raw.get("tutor_role", ""),
        "learner_role": raw.get("learner_role", ""),
        "goal": raw.get("goal", ""),
    }


def _normalize_phrase(raw: Any) -> dict[str, str]:
    if isinstance(raw, str):
        return {"text": raw, "reading": "", "romanization": ""}
    return {
        "text": str(raw.get("text", "")).strip(),
        "reading": str(raw.get("reading", "")).strip(),
        "romanization": str(raw.get("romanization", raw.get("romaji", ""))).strip(),
    }


def _normalize_manifest(pack_id: str, raw: dict[str, Any]) -> dict[str, Any]:
    tutor = dict(raw.get("tutor") or {})
    speech = dict(raw.get("speech") or {})
    asr = dict(speech.get("asr") or {})
    tts = dict(speech.get("tts") or {})
    pron = dict(speech.get("pronunciation") or {})
    reading = dict(raw.get("reading") or {})
    ui = dict(raw.get("ui") or {})

    voices = []
    for v in tts.get("voices") or []:
        if isinstance(v, str):
            voices.append({"id": v, "name": v})
        elif isinstance(v, dict) and v.get("id"):
            voices.append({"id": str(v["id"]), "name": str(v.get("name") or v["id"])})

    levels = [str(x) for x in (tutor.get("levels") or ["1", "2", "3"])]
    default_level = str(tutor.get("default_level") or levels[0])
    default_voice = str(
        tts.get("default_voice")
        or (voices[0]["id"] if voices else "")
    )
    language = str(tutor.get("language") or raw.get("name") or pack_id)
    glyph = str(ui.get("glyph") or raw.get("glyph") or (raw.get("native_name") or "K")[0])

    manifest = {
        **raw,
        "id": pack_id,
        "version": raw.get("version", 1),
        "name": str(raw.get("name") or language),
        "native_name": str(raw.get("native_name") or raw.get("name") or language),
        "description": str(raw.get("description") or ""),
        "locale": str(raw.get("locale") or ""),
        "direction": str(raw.get("direction") or "ltr"),
        "tutor": {
            **tutor,
            "language": language,
            "script": str(tutor.get("script") or language),
            "levels": levels,
            "default_level": default_level,
            "level_prefix": str(tutor.get("level_prefix") or ""),
            "level_guidance": str(tutor.get("level_guidance") or ""),
            "instructions": [str(x) for x in (tutor.get("instructions") or [])],
        },
        "reading": {
            **reading,
            "engine": str(reading.get("engine") or "none"),
            "label": str(reading.get("label") or ""),
        },
        "speech": {
            **speech,
            "asr": {"language": str(asr.get("language") or pack_id)},
            "tts": {
                **tts,
                "engine": str(tts.get("engine") or ("kokoro" if voices else "none")),
                "lang_code": str(tts.get("lang_code") or ""),
                "voices": voices,
                "default_voice": default_voice,
            },
            "pronunciation": {
                **pron,
                "engine": str(pron.get("engine") or "transcript"),
                "model": str(pron.get("model") or ""),
                "unit": str(pron.get("unit") or "sound"),
                "unit_plural": str(pron.get("unit_plural") or (str(pron.get("unit") or "sound") + "s")),
            },
        },
        "ui": {
            **ui,
            "glyph": glyph,
            "tagline": str(ui.get("tagline") or f"Your local {language} tutor."),
            "input_placeholder": str(ui.get("input_placeholder") or f"Type in {language} or English…"),
            "free_chat_hint": str(ui.get("free_chat_hint") or f"Ask anything or just talk in {language}"),
            "speak_note": str(ui.get("speak_note") or f"Kotoba listens with Whisper and coaches your {language} pronunciation."),
            "greeting": dict(ui.get("greeting") or {}),
            "welcome_prompts": [str(x) for x in (ui.get("welcome_prompts") or [])],
        },
    }
    return manifest


def load_pack(pack_id: str | None = None) -> dict[str, Any]:
    """Load a language pack with its scenarios and phrases.

    Raises FileNotFoundError if the pack does not exist and ValueError if its
    manifest is unusable. Results are cached in-process.
    """
    pid = str(pack_id or DEFAULT_PACK_ID)
    if pid in _cache:
        return _cache[pid]
    directory = pack_dir(pid)
    manifest_path = directory / "pack.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Unknown language pack: {pid}")
    raw = _read_json(manifest_path, None)
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid pack manifest: {manifest_path}")
    pack = _normalize_manifest(pid, raw)

    files = dict(raw.get("files") or {})
    scenarios_path = directory / str(files.get("scenarios", "scenarios.json"))
    raw_scenarios = _read_json(scenarios_path, [])
    if isinstance(raw_scenarios, dict):
        raw_scenarios = raw_scenarios.get("scenarios", [])
    scenarios = []
    for i, sc in enumerate(raw_scenarios if isinstance(raw_scenarios, list) else []):
        if isinstance(sc, dict):
            scenarios.append(_normalize_scenario(sc, i, pid))
    pack["scenarios"] = scenarios

    phrases_path = directory / str(files.get("phrases", "phrases.json"))
    raw_phrases = _read_json(phrases_path, [])
    if isinstance(raw_phrases, dict):
        raw_phrases = raw_phrases.get("phrases", [])
    phrases = [_normalize_phrase(p) for p in (raw_phrases if isinstance(raw_phrases, list) else [])]
    pack["phrases"] = [p for p in phrases if p["text"]]

    meta_path = directory / str(files.get("meta", "meta.json"))
    if files.get("meta") or meta_path.is_file():
        pack["meta"] = _read_json(meta_path, {})
    pack["_dir"] = str(directory)

    _cache[pid] = pack
    return pack


def get_pack(pack_id: str | None = None) -> dict[str, Any]:
    return load_pack(pack_id or DEFAULT_PACK_ID)


def pack_summary(pack: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": pack["id"],
        "version": pack.get("version", 1),
        "name": pack["name"],
        "native_name": pack["native_name"],
        "description": pack.get("description", ""),
        "locale": pack.get("locale", ""),
        "direction": pack.get("direction", "ltr"),
        "language": pack["tutor"]["language"],
        "levels": pack["tutor"]["levels"],
        "default_level": pack["tutor"]["default_level"],
        "glyph": pack["ui"]["glyph"],
        "tagline": pack["ui"]["tagline"],
        "tts_voices": pack["speech"]["tts"]["voices"],
        "pronunciation_engine": pack["speech"]["pronunciation"]["engine"],
        "pronunciation_unit": pack["speech"]["pronunciation"]["unit"],
        "pronunciation_unit_plural": pack["speech"]["pronunciation"]["unit_plural"],
        "reading_engine": pack["reading"]["engine"],
        "reading_label": pack["reading"]["label"],
        "scenario_count": len(pack.get("scenarios") or []),
        "phrase_count": len(pack.get("phrases") or []),
    }


def list_packs() -> list[dict[str, Any]]:
    out = []
    for pid in available_pack_ids():
        try:
            out.append(pack_summary(load_pack(pid)))
        except Exception:
            continue
    return out


def clear_cache() -> None:
    _cache.clear()
