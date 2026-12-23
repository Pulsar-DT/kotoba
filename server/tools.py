"""Mode-scoped OpenAI tool definitions and server-side tool executor for Kotoba."""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from typing import Any, Callable

from server.db import VALID_LEVELS, KotobaDB
from server.dictionary import JapaneseDictionary, kana_and_romaji

ALL_LEVELS = (
    "N5", "N4", "N3", "N2", "N1",
    "A1", "A2", "B1", "B2", "C1", "C2",
    "HSK1", "HSK2", "HSK3", "HSK4", "HSK5", "HSK6",
    "TOPIK1", "TOPIK2", "TOPIK3", "TOPIK4", "TOPIK5", "TOPIK6",
)


PRONUNCIATION_PATTERNS = [
    "long_vowel_short",
    "long_vowel_long",
    "sokuon_short",
    "sokuon_dropped",
    "mora_timing",
    "ra_row",
    "tsu_sound",
    "fu_sound",
    "devoiced_vowel",
    "pitch_accent",
    "hatsuon_n",
    "katakana_english",
]

GRAMMAR_PATTERNS = [
    "particle_wa_ga",
    "particle_ni_de",
    "particle_o",
    "particle_other",
    "verb_conjugation",
    "te_form",
    "keigo_register",
    "word_order",
    "counter_usage",
    "vocab_choice",
    "custom",
]

ALL_ERROR_PATTERNS = PRONUNCIATION_PATTERNS + GRAMMAR_PATTERNS


def _fn(name: str, description: str, properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required or [],
            },
        },
    }


CORE_TOOLS: list[dict[str, Any]] = [
    _fn(
        "lookup_word",
        "Look up a Japanese or English word in the offline JMdict dictionary and the learner's personal SRS vocab deck.",
        {"query": {"type": "string", "description": "Japanese kanji, kana, or English gloss to look up."}},
        ["query"],
    ),
    _fn(
        "get_learner_profile",
        "Get the learner's JLPT level, active pronunciation/grammar weak spots, and SRS vocab counts.",
        {},
    ),
    _fn(
        "get_due_vocab",
        "Fetch due or learning SRS vocab cards so you can quiz the learner or weave them into conversation/passages.",
        {
            "limit": {"type": "integer", "minimum": 1, "maximum": 30, "description": "Max words to return (default 8)."},
            "level": {"type": "string", "enum": list(ALL_LEVELS)},
            "status": {"type": "string", "enum": ["due", "learning", "all"], "description": "Filter by SRS status (default 'due')."},
        },
    ),
    _fn(
        "search_scenarios",
        "Search available roleplay scenarios by proficiency tier or keyword.",
        {
            "level": {"type": "string", "enum": list(ALL_LEVELS)},
            "query": {"type": "string", "description": "Keyword in Japanese or English."},
        },
    ),
    _fn(
        "add_vocab",
        "Add a target-language word to the learner's SRS vocab deck. Missing fields are auto-enriched from the active pack dictionary/deck.",
        {
            "word": {"type": "string", "description": "Target-language word or phrase."},
            "reading": {"type": "string", "description": "Reading/transliteration in the target language, if applicable."},
            "meaning": {"type": "string", "description": "Concise English meaning."},
            "example": {"type": "string", "description": "Natural target-language example sentence."},
            "level": {"type": "string", "enum": list(ALL_LEVELS)},
            "tags": {"type": "array", "items": {"type": "string"}},
            "notes": {"type": "string", "description": "Short usage or nuance note."},
        },
        ["word"],
    ),
    _fn(
        "record_vocab_review",
        "Record an implicit SRS review grade when the learner successfully uses/translates a vocab word or misses it.",
        {
            "word": {"type": "string", "description": "Japanese word in the learner's deck."},
            "grade": {"type": "string", "enum": ["again", "hard", "good", "easy"]},
            "context": {"type": "string", "description": "Short note on how the learner used or missed it."},
        },
        ["word", "grade"],
    ),
    _fn(
        "log_error",
        "Record a recurring pronunciation or grammar error pattern for personalized coaching.",
        {
            "category": {"type": "string", "enum": ["pronunciation", "grammar"]},
            "pattern": {"type": "string", "enum": ALL_ERROR_PATTERNS},
            "severity": {"type": "string", "enum": ["low", "medium", "high"]},
            "example": {"type": "string", "description": "The word or utterance where the error occurred."},
            "note": {"type": "string", "description": "One-sentence explanation of the error."},
        },
        ["category", "pattern", "severity"],
    ),
    _fn(
        "resolve_error",
        "Mark a previously logged error pattern as improved/resolved.",
        {
            "pattern": {"type": "string", "enum": ALL_ERROR_PATTERNS},
            "note": {"type": "string", "description": "Short confirmation note."},
        },
        ["pattern"],
    ),
    _fn(
        "set_level",
        "Update the learner's target proficiency level.",
        {"level": {"type": "string", "description": "Target proficiency tier (e.g. N5-N1, A1-C2, HSK1-HSK6, TOPIK1-TOPIK6)."}},
        ["level"],
    ),
    _fn(
        "mark_known_up_to_tier",
        "Bulk-mark vocabulary from the active language pack up to and including a proficiency tier as already mastered (use during learner catch-up / placement so experienced learners skip basic words).",
        {
            "tier": {"type": "string", "description": "Highest already-mastered tier (e.g. 'N5', 'N4', 'A1', 'A2', 'HSK1')."},
            "max_words": {"type": "integer", "minimum": 1, "maximum": 300, "description": "Maximum words to mark mastered (default 100)."},
        },
        ["tier"],
    ),
    _fn(
        "save_pair_note",
        "Add or refine a personalized coaching/interference note for the active language pair as you learn what helps this learner.",
        {
            "category": {"type": "string", "enum": ["interference", "pronunciation_cue", "grammar_tip", "preference", "custom"]},
            "note": {"type": "string", "description": "Concise, actionable note about this learner's L1->L2 habits or effective cues."},
            "note_id": {"type": "integer", "description": "Optional existing note ID to refine in place instead of creating a duplicate."},
        },
        ["category", "note"],
    ),
    _fn(
        "delete_pair_note",
        "Retire an outdated or superseded personalized language-pair note by ID.",
        {"note_id": {"type": "integer"}},
        ["note_id"],
    ),
    _fn(
        "complete_scenario_goal",
        "Mark a concrete Task-Based Language Teaching (TBLT) roleplay micro-goal as achieved by the learner.",
        {
            "goal": {"type": "string", "description": "Short description of the completed roleplay sub-goal."},
            "note": {"type": "string", "description": "Optional brief positive note on how the learner accomplished it."},
        },
        ["goal"],
    ),
    _fn(
        "start_drill",
        "Auto-switch the app into a practice drill (pronunciation, reading aloud, live translation, or vocab review).",
        {
            "type": {"type": "string", "enum": ["pronunciation", "reading", "translation", "vocab_review"]},
            "target": {"type": "string", "description": "Single target sentence for pronunciation drill."},
            "targets": {"type": "array", "items": {"type": "string"}, "description": "Queue of target sentences for pronunciation drill."},
            "reps": {"type": "integer", "minimum": 1, "maximum": 10},
            "title": {"type": "string", "description": "Title for reading passage."},
            "passage": {"type": "string", "description": "Japanese passage for reading aloud."},
            "reading": {"type": "string", "description": "Hiragana reading of the passage."},
            "translation": {"type": "string", "description": "English translation of the passage."},
            "direction": {"type": "string", "enum": ["en_to_ja", "ja_to_en"], "description": "Live translator direction."},
            "listening_only": {"type": "boolean", "description": "Hide source text and play audio only in Live Translator."},
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "source_text": {"type": "string"},
                        "reference_translation": {"type": "string"},
                        "direction": {"type": "string", "enum": ["en_to_ja", "ja_to_en"]},
                    },
                },
                "description": "Translation prompt items.",
            },
            "target_vocab": {"type": "array", "items": {"type": "string"}},
            "focus": {"type": "string", "description": "Coaching focus hint for the drill."},
        },
        ["type"],
    ),
    _fn(
        "start_scenario",
        "Auto-switch the app into roleplay Chat with a scenario by id or title.",
        {
            "scenario_id": {"type": "integer"},
            "title": {"type": "string"},
        },
    ),
    _fn(
        "start_free_talk",
        "Auto-switch the app into free-talk Chat mode.",
        {"topic": {"type": "string", "description": "Optional conversation topic."}},
    ),
    _fn(
        "speak_example",
        "Synthesize TTS audio of a Japanese example sentence or correction.",
        {
            "text": {"type": "string", "description": "Japanese text to speak."},
            "voice": {"type": "string", "description": "TTS voice id (default jf_alpha)."},
            "speed": {"type": "number", "minimum": 0.7, "maximum": 1.25},
        },
        ["text"],
    ),
]

MODE_TOOLS: dict[str, list[dict[str, Any]]] = {
    "pronunciation": [
        _fn(
            "advance_drill_item",
            "Advance the active pronunciation drill to the next target sentence.",
            {
                "next_target": {"type": "string", "description": "Next Japanese target sentence."},
                "focus_hint": {"type": "string", "description": "Focus point for this phrase."},
            },
            ["next_target"],
        ),
        _fn(
            "repeat_drill_item",
            "Have the learner retry the current pronunciation target with a physical cue and slower speed.",
            {
                "slow_speed": {"type": "number", "minimum": 0.7, "maximum": 1.0},
                "cue": {"type": "string", "description": "Concise physical articulation cue."},
            },
            ["cue"],
        ),
        _fn(
            "end_drill",
            "End the current pronunciation drill and return to Chat.",
            {"summary": {"type": "string"}},
            ["summary"],
        ),
    ],
    "reading": [
        _fn(
            "generate_reading_passage",
            "Load a new tailored Japanese reading passage into Reading Aloud mode.",
            {
                "title": {"type": "string"},
                "passage": {"type": "string"},
                "reading": {"type": "string"},
                "translation": {"type": "string"},
                "target_vocab": {"type": "array", "items": {"type": "string"}},
                "focus": {"type": "string"},
            },
            ["title", "passage", "translation"],
        ),
        _fn(
            "highlight_reading_segment",
            "Highlight a tricky segment of the current reading passage for the learner to re-read.",
            {
                "segment": {"type": "string"},
                "issue": {"type": "string"},
                "cue": {"type": "string"},
            },
            ["segment", "issue", "cue"],
        ),
        _fn(
            "end_drill",
            "End Reading Aloud practice and return to Chat.",
            {"summary": {"type": "string"}},
            ["summary"],
        ),
    ],
    "translation": [
        _fn(
            "next_translation_prompt",
            "Load the next prompt into Live Translator mode.",
            {
                "direction": {"type": "string", "enum": ["en_to_ja", "ja_to_en"]},
                "source_text": {"type": "string"},
                "reference_translation": {"type": "string"},
                "target_vocab": {"type": "array", "items": {"type": "string"}},
                "listening_only": {"type": "boolean"},
            },
            ["direction", "source_text", "reference_translation"],
        ),
        _fn(
            "grade_translation",
            "Emit a structured Live Translator scorecard for the learner's spoken translation.",
            {
                "accuracy": {"type": "integer", "minimum": 0, "maximum": 100},
                "naturalness": {"type": "integer", "minimum": 0, "maximum": 100},
                "missing_nuances": {"type": "array", "items": {"type": "string"}},
                "better_translation": {"type": "string"},
            },
            ["accuracy", "naturalness", "better_translation"],
        ),
        _fn(
            "end_drill",
            "End Live Translator practice and return to Chat.",
            {"summary": {"type": "string"}},
            ["summary"],
        ),
    ],
    "vocab_review": [
        _fn(
            "next_vocab_card",
            "Cue the next vocabulary card in Vocab Review mode.",
            {
                "word": {"type": "string"},
                "prompt_style": {"type": "string", "enum": ["meaning", "produce_ja", "use_in_sentence"]},
            },
            ["word", "prompt_style"],
        ),
        _fn(
            "end_drill",
            "End Vocab Review and return to Chat.",
            {"summary": {"type": "string"}},
            ["summary"],
        ),
    ],
}


def tools_for_mode(mode: str = "chat") -> list[dict[str, Any]]:
    """Return the dynamic OpenAI tools schema for the active mode."""
    m = (mode or "chat").strip().lower()
    return list(CORE_TOOLS) + list(MODE_TOOLS.get(m, []))


@dataclass
class ToolRunContext:
    mode: str = "chat"
    voice: str = "jf_alpha"
    tool_events: list[dict[str, Any]] = field(default_factory=list)
    actions: list[dict[str, Any]] = field(default_factory=list)
    translation_grade: dict[str, Any] | None = None


class ToolExecutor:
    def __init__(
        self,
        db: KotobaDB,
        dictionary: JapaneseDictionary,
        scenarios_fn: Callable[[], list[dict]],
        tts_fn: Callable[[str, str, float, str], tuple[bytes, int]] | None = None,
    ):
        self.db = db
        self.dictionary = dictionary
        self.scenarios_fn = scenarios_fn
        self.tts_fn = tts_fn

    def execute(self, name: str, raw_args: str | dict, ctx: ToolRunContext) -> dict[str, Any]:
        if isinstance(raw_args, str):
            try:
                args = json.loads(raw_args) if raw_args.strip() else {}
            except Exception as e:
                return {"ok": False, "error": f"Invalid JSON arguments: {e}"}
        elif isinstance(raw_args, dict):
            args = raw_args
        else:
            args = {}

        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            return {"ok": False, "error": f"Unknown tool: {name}"}
        try:
            return handler(args, ctx)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    # ---- Read tools ----
    def _tool_lookup_word(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        q = str(args.get("query", "")).strip()
        lang = self.db.get_profile().get("target_lang", "ja")
        res = self.dictionary.lookup(q, limit=5, lang=lang)
        ctx.tool_events.append({"tool": "lookup_word", "label": f"Looked up {q}"})
        return {"ok": True, **res}

    def _tool_get_learner_profile(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        return {"ok": True, "profile": self.db.get_profile()}

    def _tool_get_due_vocab(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        limit = int(args.get("limit", 8))
        level = args.get("level")
        status = str(args.get("status", "due"))
        words = self.db.list_vocab(level=level, status=status, limit=max(1, min(30, limit)))
        return {"ok": True, "words": words}

    def _tool_search_scenarios(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        level = (args.get("level") or "").strip().upper()
        query = (args.get("query") or "").strip().lower()
        out = []
        for s in self.scenarios_fn():
            if level and str(s.get("level", "")).upper() != level:
                continue
            if query:
                blob = f"{s.get('title_ja', '')} {s.get('en', '')} {s.get('goal', '')}".lower()
                if query not in blob:
                    continue
            out.append(s)
        return {"ok": True, "scenarios": out[:12]}

    # ---- Mutation tools ----
    def _tool_add_vocab(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        word = str(args.get("word", "")).strip()
        lang = self.db.get_profile().get("target_lang", "ja")
        reading, romaji, meaning = self.dictionary.enrich_vocab_fields(
            word,
            reading=str(args.get("reading", "")),
            meaning=str(args.get("meaning", "")),
            lang=lang,
        )
        example = str(args.get("example", "")).strip()
        ex_reading, _ = kana_and_romaji(example) if example else ("", "")
        level = str(args.get("level") or self.db.get_profile().get("level", "N5"))
        tags = args.get("tags") if isinstance(args.get("tags"), list) else []
        notes = str(args.get("notes", "")).strip()
        card, created = self.db.upsert_vocab(
            word=word,
            reading=reading,
            romaji=romaji,
            meaning=meaning,
            example=example,
            example_reading=ex_reading,
            level=level,
            tags=[str(t) for t in tags],
            notes=notes,
        )
        verb = "Added" if created else "Updated"
        ctx.tool_events.append({"tool": "add_vocab", "label": f"{verb} {card['word']} to vocab"})
        return {"ok": True, "created": created, "card": card}

    def _tool_record_vocab_review(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        word = str(args.get("word", "")).strip()
        grade = str(args.get("grade", "good")).strip().lower()
        existing = self.db.get_vocab_by_word(word)
        if not existing:
            reading, romaji, meaning = self.dictionary.enrich_vocab_fields(word)
            self.db.upsert_vocab(word=word, reading=reading, romaji=romaji, meaning=meaning)
        card = self.db.review_vocab(word, grade)
        ctx.tool_events.append({"tool": "record_vocab_review", "label": f"SRS {card['word']} → {grade}"})
        return {"ok": True, "card": card}

    def _tool_log_error(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        category = str(args.get("category", "pronunciation"))
        pattern = str(args.get("pattern", "")).strip()
        severity = str(args.get("severity", "medium"))
        example = str(args.get("example", ""))
        note = str(args.get("note", ""))
        err = self.db.log_error(category=category, pattern=pattern, severity=severity, example=example, note=note)
        ctx.tool_events.append({"tool": "log_error", "label": f"Tracked {err['pattern']} (x{err['count']})"})
        return {"ok": True, "error_pattern": err}

    def _tool_resolve_error(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        pattern = str(args.get("pattern", "")).strip()
        note = str(args.get("note", ""))
        err = self.db.resolve_error(pattern=pattern, note=note)
        if not err:
            return {"ok": False, "error": f"Pattern {pattern!r} not found"}
        ctx.tool_events.append({"tool": "resolve_error", "label": f"Resolved {err['pattern']}"})
        return {"ok": True, "error_pattern": err}

    def _tool_set_level(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        level = str(args.get("level", "N5")).upper()
        prof = self.db.set_level(level)
        ctx.tool_events.append({"tool": "set_level", "label": f"Level → {prof['level']}"})
        ctx.actions.append({"type": "set_level", "level": prof["level"]})
        return {"ok": True, "level": prof["level"]}

    def _tool_mark_known_up_to_tier(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        from server.packs import get_default_registry

        tier = str(args.get("tier", "")).strip().upper()
        max_words = max(1, min(300, int(args.get("max_words", 100))))
        prof = self.db.get_profile()
        tgt = prof.get("target_lang", "ja")
        pack = get_default_registry().get_pack(tgt)
        if not pack or not pack.frequency_vocab:
            return {"ok": False, "error": f"No frequency vocab available for pack {tgt!r}"}
        tiers_upper = [t.upper() for t in pack.tiers]
        if tier in tiers_upper:
            cutoff_idx = tiers_upper.index(tier)
            allowed_tiers = set(tiers_upper[: cutoff_idx + 1])
            selected = [it for it in pack.frequency_vocab if str(it.get("tier", "")).upper() in allowed_tiers][:max_words]
        else:
            selected = list(pack.frequency_vocab)[:max_words]
        marked = self.db.mark_vocab_mastered_bulk(selected)
        ctx.tool_events.append({"tool": "mark_known_up_to_tier", "label": f"Marked {marked} {tier or tgt} words mastered"})
        return {"ok": True, "tier": tier, "marked_count": marked}

    def _tool_save_pair_note(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        category = str(args.get("category", "interference"))
        note = str(args.get("note", "")).strip()
        note_id = args.get("note_id")
        saved = self.db.save_pair_note(category=category, note=note, source="tutor", note_id=int(note_id) if note_id is not None else None)
        verb = "Updated" if note_id is not None else "Saved"
        ctx.tool_events.append({"tool": "save_pair_note", "label": f"{verb} pair note #{saved['id']}"})
        return {"ok": True, "pair_note": saved}

    def _tool_delete_pair_note(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        note_id = int(args.get("note_id", 0))
        deleted = self.db.delete_pair_note(note_id)
        if not deleted:
            return {"ok": False, "error": f"Pair note #{note_id} not found"}
        ctx.tool_events.append({"tool": "delete_pair_note", "label": f"Retired pair note #{note_id}"})
        return {"ok": True, "deleted_id": note_id}

    # ---- Mode & Audio tools ----
    def _tool_start_drill(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        dtype = str(args.get("type", "")).strip().lower()
        if dtype not in ("pronunciation", "reading", "translation", "vocab_review"):
            return {"ok": False, "error": f"Unknown drill type: {dtype!r}"}
        payload: dict[str, Any] = {"drill_type": dtype, "focus": str(args.get("focus", ""))}
        if dtype == "pronunciation":
            targets = [str(t).strip() for t in (args.get("targets") or []) if str(t).strip()]
            single = str(args.get("target", "")).strip()
            if single and single not in targets:
                targets.insert(0, single)
            payload["targets"] = targets
            payload["reps"] = int(args.get("reps", 3))
            if targets:
                hira, romaji = kana_and_romaji(targets[0])
                payload["reading"] = hira
                payload["romaji"] = romaji
        elif dtype == "reading":
            passage = str(args.get("passage", "")).strip()
            reading = str(args.get("reading", "")).strip()
            if passage and not reading:
                reading, _ = kana_and_romaji(passage)
            payload["title"] = str(args.get("title", "Reading Practice")).strip()
            payload["passage"] = passage
            payload["reading"] = reading
            payload["translation"] = str(args.get("translation", "")).strip()
            payload["target_vocab"] = list(args.get("target_vocab") or [])
        elif dtype == "translation":
            payload["direction"] = str(args.get("direction", "en_to_ja"))
            payload["listening_only"] = bool(args.get("listening_only", False))
            payload["items"] = list(args.get("items") or [])
            payload["target_vocab"] = list(args.get("target_vocab") or [])
        elif dtype == "vocab_review":
            payload["target_vocab"] = list(args.get("target_vocab") or [])

        ctx.tool_events.append({"tool": "start_drill", "label": f"Started {dtype.replace('_', ' ')} drill"})
        ctx.actions.append({"type": "start_drill", **payload})
        return {"ok": True, "started": dtype, "payload": payload}

    def _tool_start_scenario(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        sid = args.get("scenario_id")
        title = str(args.get("title", "")).strip().lower()
        found = None
        for s in self.scenarios_fn():
            if sid is not None and s.get("id") == sid:
                found = s
                break
            if title and title in f"{s.get('title_ja', '')} {s.get('en', '')}".lower():
                found = s
                break
        if not found:
            return {"ok": False, "error": "Matching scenario not found."}
        ctx.tool_events.append({"tool": "start_scenario", "label": f"Roleplay: {found.get('title_ja') or found.get('en')}"})
        ctx.actions.append({"type": "start_scenario", "scenario": found})
        return {"ok": True, "scenario": found}

    def _tool_start_free_talk(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        topic = str(args.get("topic", "")).strip()
        ctx.tool_events.append({"tool": "start_free_talk", "label": f"Free talk{f': {topic}' if topic else ''}"})
        ctx.actions.append({"type": "start_free_talk", "topic": topic})
        return {"ok": True, "topic": topic}

    def _tool_speak_example(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        text = str(args.get("text", "")).strip()
        if not text:
            return {"ok": False, "error": "Empty text"}
        voice = str(args.get("voice") or ctx.voice or "jf_alpha")
        speed = float(args.get("speed", 0.90))
        audio_b64 = ""
        audio_ms = 0
        if self.tts_fn is not None:
            try:
                wav, ms = self.tts_fn(text, voice, speed, "ja")
                audio_b64 = base64.b64encode(wav).decode()
                audio_ms = ms
            except Exception:
                pass
        ctx.tool_events.append({"tool": "speak_example", "label": f"Audio: {text[:24]}"})
        ctx.actions.append({"type": "play_audio", "text": text, "voice": voice, "speed": speed, "audio_wav_b64": audio_b64, "audio_ms": audio_ms})
        return {"ok": True, "text": text, "audio_ms": audio_ms}

    # ---- Mode-scoped active drill tools ----
    def _tool_advance_drill_item(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        nxt = str(args.get("next_target", "")).strip()
        hint = str(args.get("focus_hint", "")).strip()
        hira, romaji = kana_and_romaji(nxt)
        ctx.tool_events.append({"tool": "advance_drill_item", "label": f"Next phrase: {nxt[:20]}"})
        ctx.actions.append({"type": "advance_drill_item", "target": nxt, "reading": hira, "romaji": romaji, "focus_hint": hint})
        return {"ok": True, "target": nxt, "reading": hira, "romaji": romaji}

    def _tool_repeat_drill_item(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        speed = float(args.get("slow_speed", 0.80))
        cue = str(args.get("cue", "")).strip()
        ctx.tool_events.append({"tool": "repeat_drill_item", "label": "Retry slowly"})
        ctx.actions.append({"type": "repeat_drill_item", "slow_speed": speed, "cue": cue})
        return {"ok": True, "slow_speed": speed, "cue": cue}

    def _tool_complete_scenario_goal(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        goal = str(args.get("goal", "")).strip()
        note = str(args.get("note", "")).strip()
        if not goal:
            return {"ok": False, "error": "goal is required"}
        ctx.tool_events.append({"tool": "complete_scenario_goal", "label": f"Goal achieved: {goal[:32]}"})
        ctx.actions.append({"type": "goal_completed", "goal": goal, "note": note})
        return {"ok": True, "goal": goal, "note": note}

    def _tool_generate_reading_passage(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        passage = str(args.get("passage", "")).strip()
        reading = str(args.get("reading", "")).strip()
        if passage and not reading:
            reading, _ = kana_and_romaji(passage)
        payload = {
            "type": "set_reading_passage",
            "title": str(args.get("title", "Reading Practice")).strip(),
            "passage": passage,
            "reading": reading,
            "translation": str(args.get("translation", "")).strip(),
            "target_vocab": list(args.get("target_vocab") or []),
            "focus": str(args.get("focus", "")).strip(),
        }
        ctx.tool_events.append({"tool": "generate_reading_passage", "label": f"Passage: {payload['title']}"})
        ctx.actions.append(payload)
        return {"ok": True, **payload}

    def _tool_highlight_reading_segment(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        payload = {
            "type": "highlight_reading_segment",
            "segment": str(args.get("segment", "")).strip(),
            "issue": str(args.get("issue", "")).strip(),
            "cue": str(args.get("cue", "")).strip(),
        }
        ctx.tool_events.append({"tool": "highlight_reading_segment", "label": f"Focus: {payload['segment'][:18]}"})
        ctx.actions.append(payload)
        return {"ok": True, **payload}

    def _tool_next_translation_prompt(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        payload = {
            "type": "next_translation_prompt",
            "direction": str(args.get("direction", "en_to_ja")),
            "source_text": str(args.get("source_text", "")).strip(),
            "reference_translation": str(args.get("reference_translation", "")).strip(),
            "target_vocab": list(args.get("target_vocab") or []),
            "listening_only": bool(args.get("listening_only", False)),
        }
        ctx.tool_events.append({"tool": "next_translation_prompt", "label": f"Next prompt ({payload['direction']})"})
        ctx.actions.append(payload)
        return {"ok": True, **payload}

    def _tool_grade_translation(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        grade = {
            "accuracy": int(args.get("accuracy", 0)),
            "naturalness": int(args.get("naturalness", 0)),
            "missing_nuances": [str(x) for x in (args.get("missing_nuances") or [])],
            "better_translation": str(args.get("better_translation", "")).strip(),
        }
        ctx.translation_grade = grade
        ctx.tool_events.append({"tool": "grade_translation", "label": f"Score {grade['accuracy']}/{grade['naturalness']}"})
        ctx.actions.append({"type": "grade_translation", **grade})
        return {"ok": True, **grade}

    def _tool_next_vocab_card(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        word = str(args.get("word", "")).strip()
        style = str(args.get("prompt_style", "meaning")).strip()
        card = self.db.get_vocab_by_word(word)
        ctx.tool_events.append({"tool": "next_vocab_card", "label": f"Review: {word}"})
        ctx.actions.append({"type": "next_vocab_card", "word": word, "prompt_style": style, "card": card})
        return {"ok": True, "word": word, "prompt_style": style, "card": card}

    def _tool_end_drill(self, args: dict, ctx: ToolRunContext) -> dict[str, Any]:
        summary = str(args.get("summary", "")).strip()
        ctx.tool_events.append({"tool": "end_drill", "label": "Drill complete"})
        ctx.actions.append({"type": "end_drill", "summary": summary})
        return {"ok": True, "summary": summary}
