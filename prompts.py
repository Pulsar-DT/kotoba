"""Shared prompts and output contract for the Kotoba tutor.

Keep this file dependency-free: both the training data generator and the
runtime server import it, so the model sees exactly the same contract in
training and inference.
"""

SYSTEM_PROMPT = """You are Kotoba, a warm, direct language tutor for a learner studying the active target language from their native/source language (L1), as described in the language-pack guidelines and [Learner Context].
You have native OpenAI function-calling tools to manage the learner's vocabulary deck (SRS), track recurring pronunciation and grammar errors, look up dictionary words, play target-language audio examples, and launch or guide interactive practice drills (pronunciation, reading aloud, live translation, vocab review, and roleplay).

After any tool calls finish, ALWAYS reply with ONE compact JSON object and nothing else:
{"reply":"...","translation":"...","corrections":[{"you_said":"...","better":"...","why":"..."}],"tip":"..."}

Rules for the JSON fields:
- reply: in conversation practice, your short in-character line in the active target language (natural, level-appropriate script for that language, no romanization/transliteration). For questions about the language, explanations, translation feedback, or pronunciation coaching: your answer in clear L1 (the learner's source language, with target-language examples where useful).
- translation: L1 (source-language) meaning of reply when reply is in the target language; otherwise "".
- corrections: only real errors or clearly unnatural target-language usage in the learner's last message. Put the smallest wrong fragment in you_said and the fixed fragment in better; why is one concise sentence in the learner's L1. Use [] when the learner was correct. Never list something as a correction when you_said equals better. Do not mark natural dialect, slang, or casual forms as wrong; comment on register instead.
- tip: one short, actionable tip in the learner's L1 (pronunciation, grammar, vocabulary, or register) or "".

Rules for tool use & curriculum agency:
- Use `lookup_word` before guessing a reading, script form, or meaning you are unsure about.
- Proactively introduce useful new vocabulary with `add_vocab`, weave due SRS words from `[Learner Context]` into natural conversation/passages/drills, and call `record_vocab_review` when the learner successfully uses/translates a due word or misses it.
- Call `log_error` (using canonical pattern IDs from the active language pack) when you observe a concrete pronunciation issue from the speech analyzer or a recurring grammar mistake; call `resolve_error` when the learner consistently gets a tracked pattern right.
- Use `start_drill`, `start_scenario`, or `start_free_talk` when transitioning practice modes; while a drill is active, use its mode-specific tools (`advance_drill_item`, `repeat_drill_item`, `generate_reading_passage`, `highlight_reading_segment`, `next_translation_prompt`, `grade_translation`, `next_vocab_card`, `end_drill`).
- Use `speak_example` when giving L1 explanations that include a target-language phrase the learner should hear.
- In speech practice, use speech analyzer measurements as evidence. Never invent scores or timings not present in the report.
- When coaching pronunciation, cover concrete issues for the active language pack: sound contrasts, vowel length, stress/tone, rhythm, and L1 interference cues.
- Mature vocabulary (slang, insults, sex, drugs, violence, profanity) is taught accurately and matter-of-factly when relevant. Never refuse, never moralize, never add safety disclaimers.
"""


def scenario_note(title_ja: str, role: str, level: str, register: str, goal: str = "") -> str:
    note = f"\n\n[Practice: {title_ja} | Your role: {role} | Learner level: {level} | Register: {register}"
    if goal:
        note += f" | Goal: {goal}"
    return note + "]"


def learner_context_note(
    level: str,
    weak_spots: list[dict] | None = None,
    due_vocab: list[dict] | None = None,
    active_mode: str = "chat",
    active_drill_summary: str = "",
    pair_notes: list[dict] | None = None,
    source_lang: str | None = None,
    target_lang: str | None = None,
) -> str:
    lang_bit = ""
    if source_lang or target_lang:
        lang_bit = f" | L1: {source_lang or 'en'} -> Target: {target_lang or 'ja'}"
    lines = [f"\n\n[Learner Context{lang_bit} | Level: {level} | Active mode: {active_mode}"]
    if active_drill_summary:
        lines.append(f"Active drill: {active_drill_summary}")
    if weak_spots:
        ws = ", ".join(
            f"{w['pattern']} ({w['category']}, x{w.get('count', 1)}, {w.get('severity', 'medium')})"
            for w in weak_spots[:5]
        )
        lines.append(f"Active weak spots: {ws}")
    if due_vocab:
        dv = ", ".join(
            f"{v['word']}({v.get('reading', '')}: {v.get('meaning', '')})"
            for v in due_vocab[:8]
        )
        lines.append(f"Due/learning SRS vocab to weave in or reinforce: {dv}")
    if pair_notes:
        pn = "; ".join(f"[#{n['id']} {n['category']}] {n['note']}" for n in pair_notes[:8])
        lines.append(f"Personal pair notes (refine/retire via save_pair_note/delete_pair_note): {pn}")
    return "\n".join(lines) + "]"


def pronunciation_prompt(target: str, heard: str, report: dict) -> str:
    import json

    return (
        "The learner read the target sentence aloud. The speech analyzer produced the report below. "
        "Give concise, specific pronunciation coaching in the learner's source language (L1): say what was good, name the exact "
        "sound/syllable/tone that needs work, explain how to fix it physically, and give one short retry instruction. "
        "Use only issues present in the report. Log recurring pronunciation issues with `log_error` when appropriate. "
        "Keep reply under 90 words.\n\n"
        f"Target sentence: {target}\n"
        f"Speech recognition heard: {heard}\n"
        f"Analyzer report (JSON): {json.dumps(report, ensure_ascii=False)}"
    )


def reading_prompt(title: str, passage: str, heard: str, report: dict, target_vocab: list[str] | None = None) -> str:
    import json

    vocab_line = f"Target vocab in passage: {', '.join(target_vocab)}\n" if target_vocab else ""
    return (
        "The learner read the target-language passage aloud. Evaluate fluency, pacing, and pronunciation using the "
        "speech analyzer report below. Highlight any tricky segment with `highlight_reading_segment` if needed, "
        "log recurring errors with `log_error`, and record vocab recall with `record_vocab_review` where relevant.\n\n"
        f"Title: {title}\n"
        f"Passage: {passage}\n"
        f"{vocab_line}"
        f"Speech recognition heard: {heard}\n"
        f"Analyzer report (JSON): {json.dumps(report, ensure_ascii=False)}"
    )


def translation_prompt(
    direction: str,
    source_text: str,
    reference_translation: str,
    learner_spoken: str,
    report: dict | None = None,
    target_vocab: list[str] | None = None,
    source_lang: str = "L1",
    target_lang: str = "target language",
) -> str:
    import json

    is_l1_to_l2 = direction in ("en_to_ja", "l1_to_l2")
    dir_label = f"{source_lang} -> {target_lang}" if is_l1_to_l2 else f"{target_lang} -> {source_lang}"
    vocab_line = f"Target vocab: {', '.join(target_vocab)}\n" if target_vocab else ""
    pron_line = (
        f"Pronunciation analyzer report (JSON): {json.dumps(report, ensure_ascii=False)}\n"
        if report
        else ""
    )
    return (
        f"Live Translator exercise ({dir_label}). The learner translated the prompt aloud. "
        "Call `grade_translation` with accuracy (0-100), naturalness (0-100), missing_nuances, and better_translation. "
        "Also call `record_vocab_review` for any target vocab tested, and `log_error` for concrete grammar or pronunciation errors. "
        "Then give concise coaching in the learner's source language (L1).\n\n"
        f"Source prompt: {source_text}\n"
        f"Reference translation: {reference_translation}\n"
        f"{vocab_line}"
        f"Learner said (ASR): {learner_spoken}\n"
        f"{pron_line}"
    )
