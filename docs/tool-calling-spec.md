# Kotoba Tool-Calling Specification

This document defines the native OpenAI-compatible tool-calling contract, mode-scoped dynamic tool catalog, canonical error taxonomy, and system prompt structure for Kotoba.

## 1. Protocol Contract

- **Native OpenAI `tools` / `tool_calls` only.** No JSON-in-content fallback is used.
- **Multi-turn server agent loop** (capped at `max_tool_rounds = 5`):
  1. Server builds the `tools` array dynamically based on the active mode (`chat`, `pronunciation`, `reading`, `translation`, `vocab_review`).
  2. Server calls the configured OpenAI-compatible `/v1/chat/completions` endpoint with `tools` and `tool_choice: "auto"`.
  3. If the endpoint rejects `tools` or reports tools unsupported, the server fails fast with HTTP `422` (`tools_unsupported`) so the user can pick a tool-capable model in Settings.
  4. For each returned `tool_calls` entry, the server executes the tool immediately, appends a `{"role": "tool", "tool_call_id": ..., "content": ...}` message, records any UI badge/action, and loops.
  5. When the model returns a final assistant message without `tool_calls`, its `content` is parsed as one compact JSON object:
     ```json
     {"reply":"...","translation":"...","corrections":[{"you_said":"...","better":"...","why":"..."}],"tip":"..."}
     ```
  6. The server returns `{teacher, tool_events, actions}` to the client. Clients auto-execute `actions` (including mode/drill switches) and render `tool_events` as compact inline badges.

## 2. Mode-Scoped Tool Catalog

### Always-Available Tools (All Modes)

#### Read / Context Tools
1. **`lookup_word(query: string)`**
   Search offline JMdict + the learner's personal SRS vocab deck. Returns kanji, hiragana reading, romaji, meanings, JLPT tag (if known), and personal SRS status (`in_deck`, `due_at`, `reps`, `interval_days`).
2. **`get_learner_profile()`**
   Return the learner's JLPT level (`N5`–`N1`), active weak-spot error patterns (with occurrence counts), resolved patterns, and vocab counts (`total`, `due`, `learning`, `mastered`).
3. **`get_due_vocab(limit?: integer, level?: string, status?: "due"|"learning"|"all")`**
   Fetch due or learning SRS vocab cards so the tutor can weave old words into conversation, reading passages, or translation drills.
4. **`search_scenarios(level?: string, query?: string)`**
   Search available roleplay scenarios in `data/scenarios.json`.

#### Memory & Curriculum Mutation Tools
5. **`add_vocab(word: string, reading?: string, meaning?: string, example?: string, level?: string, tags?: string[], notes?: string)`**
   Add a word to the learner's personal SRS deck. Missing `reading` / `meaning` / `romaji` are auto-enriched from JMdict and `pykakasi`.
6. **`record_vocab_review(word: string, grade: "again"|"hard"|"good"|"easy", context?: string)`**
   Update a word's SM-2 SRS schedule implicitly when the learner recalls or misses it during chat, reading, or translation.
7. **`log_error(category: "pronunciation"|"grammar", pattern: string, severity: "low"|"medium"|"high", example?: string, note?: string)`**
   Log a recurring error using the canonical error taxonomy below and increment its occurrence counter.
8. **`resolve_error(pattern: string, note?: string)`**
   Mark an error pattern as resolved/improved when the learner consistently gets it right.
9. **`set_level(level: "N5"|"N4"|"N3"|"N2"|"N1")`**
   Update the learner's target JLPT level.

#### Mode Transition & Audio Tools
10. **`start_drill(type: "pronunciation"|"reading"|"translation"|"vocab_review", target?: string, targets?: string[], title?: string, passage?: string, reading?: string, translation?: string, direction?: "en_to_ja"|"ja_to_en", listening_only?: boolean, items?: object[], target_vocab?: string[], focus?: string, reps?: integer)`**
    Auto-switch the client into the requested practice mode with the supplied drill payload.
11. **`start_scenario(scenario_id?: integer, title?: string)`**
    Auto-switch the client into roleplay Chat with the matching scenario.
12. **`start_free_talk(topic?: string)`**
    Auto-switch the client back to free-talk Chat (optionally setting a conversation topic).
13. **`speak_example(text: string, voice?: string, speed?: number)`**
    Synthesize a Japanese TTS audio clip for an example sentence or correction (especially useful when `reply` is in English).

### Mode-Scoped Active Drill Tools

Exposed **only** while that specific drill mode is active:

- **Pronunciation mode (`mode == "pronunciation"`):**
  - `advance_drill_item(next_target: string, focus_hint?: string)` — advance to the next target phrase or a targeted follow-up.
  - `repeat_drill_item(slow_speed?: number, cue: string)` — request a slower retry with a physical articulation cue.
  - `end_drill(summary: string)` — wrap up the drill and return to Chat.
- **Reading Aloud mode (`mode == "reading"`):**
  - `generate_reading_passage(title: string, passage: string, reading?: string, translation: string, target_vocab?: string[], focus?: string)` — load a tailored reading passage.
  - `highlight_reading_segment(segment: string, issue: string, cue: string)` — highlight a specific segment for re-reading.
  - `end_drill(summary: string)` — conclude reading practice.
- **Live Translator mode (`mode == "translation"`):**
  - `next_translation_prompt(direction: "en_to_ja"|"ja_to_en", source_text: string, reference_translation: string, target_vocab?: string[], listening_only?: boolean)` — load the next interpreting prompt.
  - `grade_translation(accuracy: integer, naturalness: integer, missing_nuances?: string[], better_translation: string)` — emit a structured translation scorecard (0–100 scores).
  - `end_drill(summary: string)` — conclude live translation practice.
- **Vocab Review mode (`mode == "vocab_review"`):**
  - `next_vocab_card(word: string, prompt_style: "meaning"|"produce_ja"|"use_in_sentence")` — cue the next review prompt.
  - `end_drill(summary: string)` — conclude vocab review.

## 3. Canonical Error Taxonomy

- **Pronunciation (`category: "pronunciation"`):**
  `long_vowel_short`, `long_vowel_long`, `sokuon_short`, `sokuon_dropped`, `mora_timing`, `ra_row`, `tsu_sound`, `fu_sound`, `devoiced_vowel`, `pitch_accent`, `hatsuon_n`, `katakana_english`
- **Grammar / Usage (`category: "grammar"`):**
  `particle_wa_ga`, `particle_ni_de`, `particle_o`, `particle_other`, `verb_conjugation`, `te_form`, `keigo_register`, `word_order`, `counter_usage`, `vocab_choice`, `custom`

## 4. Learner-Context System Prompt Injection

On every turn, the server appends a compact `[Learner Context]` block to `SYSTEM_PROMPT` containing:
- Current JLPT level
- Top active weak spots (pattern, category, count)
- Due/learning SRS vocab words (word, reading, meaning)
- Active practice mode or scenario metadata

This lets the tutor proactively weave due vocabulary and weak-spot practice into every reply without wasting an extra tool round-trip on every turn, while still having `lookup_word`, `get_learner_profile`, and `get_due_vocab` available on demand.
