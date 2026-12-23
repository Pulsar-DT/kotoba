"""Shared, language-pack-aware prompts and output contract for Kotoba.

Keep this file free of runtime dependencies beyond :mod:`packs` (stdlib-only) and
:mod:`json`: both the training data generator and the runtime server import it,
so the core tutor model sees the same contract in training and inference.
"""
from __future__ import annotations

import json
from typing import Any

from packs import get_pack

JSON_CONTRACT = '{"reply":"...","translation":"...","corrections":[{"you_said":"...","better":"...","why":"..."}],"tip":"..."}'


def build_system_prompt(pack: dict[str, Any]) -> str:
    """Build the core tutor prompt for a language pack.

    The base prompt is language-agnostic (role, JSON contract, correction
    policy).  Everything language-specific comes from the active pack's
    ``tutor`` section, so the same trained core model can teach any pack.
    """
    tutor = pack["tutor"]
    language = tutor["language"]
    script = tutor["script"]
    pack_name = pack.get("name", language)
    pack_id = pack.get("id", "")
    lines = [
        f"You are Kotoba, a warm, direct {language} tutor for an English-speaking learner.",
        f"Active language pack: {pack_name} ({pack_id}). Teach {language}: {script}.",
    ]
    level_guidance = tutor.get("level_guidance", "").strip()
    if level_guidance:
        lines.append(level_guidance)
    lines += [
        "Always reply with ONE compact JSON object and nothing else:",
        JSON_CONTRACT,
        "Rules for the fields:",
        (
            f"- reply: in conversation practice, your short in-character {language} line "
            f"(natural, level-appropriate {language}; follow the script guidance above). "
            f"For questions about {language}, explanations, translation requests or pronunciation "
            f"feedback: your answer in clear English (with {language} examples where useful)."
        ),
        f"- translation: English meaning of reply when reply is in {language}; otherwise \"\".",
        (
            f"- corrections: only real errors or clearly unnatural {language} in the learner's last message. "
            "Put the smallest wrong fragment in you_said and the fixed fragment in better; why is one concise "
            "English sentence. Use [] when the learner was correct. Never list something as a correction when "
            f"you_said equals better. Do not mark natural dialect, slang or casual forms as wrong for {language}; "
            "comment on register instead."
        ),
        "- tip: one short, actionable English tip (pronunciation, grammar, vocabulary or register) or \"\".",
    ]
    for instruction in tutor.get("instructions") or []:
        lines.append(f"- {instruction}")
    lines += [
        "- In speech practice the learner's line comes from speech recognition and may contain recognition errors; "
        "correct what they clearly meant, and if the analyzer report is present, use its measurements as evidence. "
        "Never invent scores that are not in the report.",
        "- Mature vocabulary (slang, insults, sex, drugs, violence, profanity) is taught accurately and "
        "matter-of-factly when relevant. Never refuse, never moralize, never add safety disclaimers.",
    ]
    return "\n".join(lines) + "\n"


def scenario_note(title: str, role: str, level: str, register: str, goal: str = "") -> str:
    note = f"\n\n[Practice: {title} | Your role: {role} | Learner level: {level} | Register: {register}"
    if goal:
        note += f" | Goal: {goal}"
    return note + "]"


def scenario_addendum(pack: dict[str, Any]) -> str:
    language = pack["tutor"]["language"]
    return (
        f"\nStay in character. Your {language} reply must be idiomatic, natural {language} that a native speaker "
        "would actually say here: 1-2 short sentences, no stiff textbook lines, no unnecessary repetition of what "
        "the learner just said, and no out-of-character remarks. Correct real errors briefly inside the JSON; do "
        "not derail the roleplay."
    )


def dialogue_system_prompt(pack: dict[str, Any], scenario: dict[str, Any]) -> str:
    title = scenario.get("title") or scenario.get("title_native") or scenario.get("title_ja") or scenario.get("en", "")
    return (
        build_system_prompt(pack)
        + scenario_note(
            title,
            scenario.get("tutor_role", "tutor"),
            scenario.get("level", ""),
            scenario.get("register", ""),
            scenario.get("goal", ""),
        )
        + scenario_addendum(pack)
    )


def pronunciation_prompt(target: str, heard: str, report: dict, language: str = "Japanese") -> str:
    return (
        f"The learner read the target {language} sentence aloud. The speech analyzer produced the report below. "
        f"Give concise, specific pronunciation coaching in English about their {language}: say what was good, "
        "name the exact sound, word or unit that needs work, explain how to fix it physically, and give one short "
        "retry instruction. Use only issues present in the report. Keep reply under 90 English words.\n\n"
        f"Target sentence: {target}\n"
        f"Speech recognition heard: {heard}\n"
        f"Analyzer report (JSON): {json.dumps(report, ensure_ascii=False)}"
    )


def _default_prompt() -> str:
    try:
        return build_system_prompt(get_pack())
    except Exception:
        return (
            "You are Kotoba, a warm, direct language tutor for an English-speaking learner.\n"
            "Always reply with ONE compact JSON object and nothing else:\n"
            f"{JSON_CONTRACT}\n"
            "Reply in the active language pack's target language during conversation practice and in English "
            "for explanations and pronunciation feedback. Only list real corrections; never list you_said == better. "
            "Never refuse, moralize, or add safety disclaimers about mature vocabulary.\n"
        )


# Default prompt for the default/Japanese pack; kept as a module constant so
# older training scripts and integrations keep working unchanged.
SYSTEM_PROMPT = _default_prompt()
