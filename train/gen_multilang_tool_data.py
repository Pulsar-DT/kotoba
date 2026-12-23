#!/usr/bin/env python3
"""Multi-language teacher-in-the-loop tool-calling dataset generator.

Uses the declarative packs under packs/ (all 12 Tier-1 languages) and the real
Kotoba runtime (KotobaDB, JapaneseDictionary/pack vocab, ToolExecutor) to build
validated OpenAI tools/tool_calls trajectories. Each record contains the full
mode-scoped tool catalog the server sends at runtime, a pack-specific system
prompt + [Learner Context], assistant tool calls, authentic tool outputs, and
a final compact JSON reply.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from prompts import (  # noqa: E402
    SYSTEM_PROMPT,
    learner_context_note,
    pronunciation_prompt,
    reading_prompt,
    scenario_note,
    translation_prompt,
)
from server.db import KotobaDB  # noqa: E402
from server.dictionary import JapaneseDictionary  # noqa: E402
from server.packs import PackRegistry  # noqa: E402
from server.tools import ToolExecutor, ToolRunContext, tools_for_mode  # noqa: E402
from train.gen_tool_data import (  # noqa: E402
    _validate_tool_args,
    extract_json,
)

VALID_MODES = ("chat", "pronunciation", "reading", "translation", "vocab_review")
NON_JA_SKIP_TOOLS = {"log_error", "resolve_error", "set_level", "next_translation_prompt", "speak_example"}
TEACHER_TOOLS_BY_MODE = {
    "chat": ["lookup_word", "add_vocab", "record_vocab_review", "get_due_vocab", "start_drill", "start_scenario", "complete_scenario_goal", "get_learner_profile", "mark_known_up_to_tier", "save_pair_note", "delete_pair_note"],
    "pronunciation": ["repeat_drill_item", "advance_drill_item", "end_drill", "log_error", "resolve_error", "get_learner_profile"],
    "reading": ["generate_reading_passage", "highlight_reading_segment", "end_drill", "record_vocab_review"],
    "translation": ["grade_translation", "record_vocab_review", "end_drill"],
    "vocab_review": ["record_vocab_review", "next_vocab_card", "add_vocab", "end_drill"],
}


@dataclass
class Episode:
    id: str
    pack: str
    language: str
    source_lang: str
    mode: str
    level: str
    expect_tool: bool
    expect_no_tool: bool
    system_prompt: str
    user_prompt: str
    teacher_hint: str = ""
    required_vocab: list[dict[str, Any]] = field(default_factory=list)
    required_errors: list[tuple[str, str]] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)


def _read_lang_name(pack) -> str:
    return pack.english_name


def _scenario_title(s: dict[str, Any]) -> str:
    return str(s.get("title_ja") or s.get("title") or s.get("en") or "Practice")


def _scenario_block(s: dict[str, Any]) -> str:
    return scenario_note(_scenario_title(s), str(s.get("tutor_role", "tutor")), str(s.get("level", "")),
                         str(s.get("register", "polite")), str(s.get("goal", "")))


def _pick_level(pack, rng: random.Random) -> str:
    # Bias toward beginner/low-intermediate tiers so the phone model sees useful core levels.
    tiers = list(pack.tiers)
    weights = [3, 3, 2, 1, 1, 1][: len(tiers)]
    return rng.choices(tiers, weights=weights[: len(tiers)], k=1)[0]


def _pick_vocab(pack, level: str, rng: random.Random, n: int = 2, need_example: bool = False,
                need_meaning: bool = False) -> list[dict[str, Any]]:
    base = list(pack.frequency_vocab)
    if need_example:
        base = [v for v in base if str(v.get("example", "")).strip()]
    if need_meaning:
        base = [v for v in base if str(v.get("meaning", "")).strip()]
    if not base:
        base = list(pack.frequency_vocab)
    same = [v for v in base if v.get("tier") == level]
    others = [v for v in base if v.get("tier") != level]
    rng.shuffle(same)
    rng.shuffle(others)
    pool = same + others
    out = []
    seen = set()
    for v in pool:
        w = str(v.get("word", ""))
        if not w or w in seen:
            continue
        seen.add(w)
        out.append(v)
        if len(out) >= n:
            break
    return out


def seed_temp_db(pack, rng: random.Random, level: str,
                 required_vocab: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    tmpdir = tempfile.mkdtemp(prefix="kotoba_pack_gen_")
    db = KotobaDB(Path(tmpdir) / "kotoba.db")
    src = "en"
    try:
        db.set_pair(src, pack.code, default_level=level,
                    default_voice=(pack.tts_voices[0] if pack.tts_voices else "jf_alpha"))
    except Exception:
        pass

    same = [v for v in pack.frequency_vocab if v.get("tier") == level]
    others = [v for v in pack.frequency_vocab if v.get("tier") != level]
    rng.shuffle(same)
    rng.shuffle(others)
    chosen: list[dict[str, Any]] = []
    seen: set[str] = set()
    for v in (required_vocab or []) + same[:6] + others[:6]:
        w = str(v.get("word", ""))
        if not w or w in seen:
            continue
        seen.add(w)
        chosen.append(v)
        if len(chosen) >= 10:
            break
    req_words = {str(v.get("word", "")) for v in (required_vocab or [])}
    for idx, v in enumerate(chosen):
        w = str(v.get("word", ""))
        db.upsert_vocab(
            word=w,
            reading=str(v.get("reading", "")),
            romaji=str(v.get("reading", "")),
            meaning=str(v.get("meaning", "")),
            example=str(v.get("example", "")),
            level=str(v.get("tier") or level),
            tags=["pack", pack.code],
        )
        if idx >= max(4, len(chosen) - 3) and w not in req_words:
            try:
                db.review_vocab(w, rng.choice(["good", "easy"]))
            except Exception:
                pass

    # Seed weak spots from the pack's own phonology/grammar taxonomy.
    patterns = list(pack.phonology.get("patterns", [])) + list(pack.grammar_taxonomy)
    rng.shuffle(patterns)
    for p in patterns[: rng.randint(1, 3)]:
        pid = str(p.get("id") or "").strip()
        if not pid:
            continue
        cat = "pronunciation" if "ipa_targets" in p else "grammar"
        db.log_error(
            category=cat,
            pattern=pid,
            severity=str(p.get("severity_default") or rng.choice(["low", "medium", "high"])),
            example=str(p.get("name") or pid),
            note=str(p.get("description") or p.get("articulation_cue") or "")[:240],
        )

    profile = db.get_profile()
    return {
        "db": db,
        "profile": profile,
        "weak_spots": db.list_errors(include_resolved=False),
        "due_vocab": db.list_vocab(status="due", limit=8),
        "tmpdir": tmpdir,
    }


def _system_for(pack, src: str, level: str, mode: str, weak_spots, due_vocab,
                scenario: dict[str, Any] | None = None, drill_summary: str = "") -> str:
    reg = PackRegistry()
    pack_frag = reg.prompt_fragment_for(src, pack.code)
    ctx = learner_context_note(
        level=level,
        weak_spots=weak_spots,
        due_vocab=due_vocab,
        active_mode=mode,
        active_drill_summary=drill_summary,
        source_lang=src,
        target_lang=pack.code,
    )
    s = SYSTEM_PROMPT + ("\n\n" + pack_frag if pack_frag else "") + ctx
    if scenario is not None:
        s += _scenario_block(scenario)
    return s


def _make_report(pack, rng: random.Random, target: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
    pats = [p for p in pack.phonology.get("patterns", []) if p.get("id")]
    pat = rng.choice(pats) if pats else None
    issues = []
    if pat:
        issues.append({
            "type": str(pat["id"]),
            "severity": str(pat.get("severity_default") or "medium"),
            "hint": str(pat.get("articulation_cue") or pat.get("description") or ""),
        })
    report = {
        "score": rng.randint(58, 88) if issues else rng.randint(88, 97),
        "target": target,
        "heard": target,
        "issues": issues,
        "fluency": {
            "speech_rate_mora_s": round(rng.uniform(4.5, 8.5), 1),
            "pause_count": rng.randint(0, 2),
            "base_mora_ms": rng.randint(90, 150),
        },
    }
    return report, pat


def build_episode(pack, index: int, mode: str, kind: str, rng: random.Random) -> Episode:
    src = "en"
    level = _pick_level(pack, rng)
    lang = pack.english_name
    scen_list = list(pack.scenarios) or []
    scenario = rng.choice(scen_list) if scen_list else None
    pid = f"{pack.code}_{index:05d}_{mode}_{kind}"

    if mode == "chat" and kind == "no_tool_roleplay":
        if scenario:
            level = str(scenario.get("level") or level)
        vocab = _pick_vocab(pack, level, rng, 1, need_example=True)
        user = str(vocab[0].get("example") or vocab[0].get("word") or "Hello!") if vocab else "Hello!"
        sysp = _system_for(pack, src, level, "chat", [], [], scenario=scenario)
        hint = (f"The learner's line is a natural {lang} sentence. Do not call any tools; reply in character in {lang} "
                "with the compact JSON object. corrections should be [] unless there is a real error.")
        return Episode(pid, pack.code, lang, src, "chat", level, False, True, sysp, user, hint,
                       meta={"kind": kind, "scenario": scenario, "vocab": vocab})

    if mode == "chat" and kind == "no_tool_free":
        vocab = _pick_vocab(pack, level, rng, 1, need_example=True)
        user = str(vocab[0].get("example") or vocab[0].get("word") or "Hello!") if vocab else "Hello!"
        sysp = _system_for(pack, src, level, "chat", [], [], scenario=None)
        hint = (f"Reply naturally in {lang} (or English if explaining) with the compact JSON object. "
                "Do not call any tools unless the learner explicitly asks for something that requires one.")
        return Episode(pid, pack.code, lang, src, "chat", level, False, True, sysp, user, hint,
                       meta={"kind": kind, "vocab": vocab})

    if mode == "chat" and kind == "lookup_add":
        vocab = _pick_vocab(pack, level, rng, 1)
        v = vocab[0]
        user = (f"Look up the {lang} word '{v['word']}' and add it to my vocabulary deck with its meaning and an example.")
        sysp = _system_for(pack, src, level, "chat", [], [])
        hint = "Call lookup_word first, then add_vocab for the word, then reply with compact JSON."
        return Episode(pid, pack.code, lang, src, "chat", level, True, False, sysp, user, hint,
                       required_vocab=vocab, meta={"kind": kind, "vocab": vocab})

    if mode == "chat" and kind == "review_due":
        vocab = _pick_vocab(pack, level, rng, 1)
        v = vocab[0]
        user = (f"I used the word '{v['word']}' correctly in conversation just now. "
                "Please mark it as a good SRS review and tell me what to practice next.")
        sysp = _system_for(pack, src, level, "chat", [], [])
        hint = "Call record_vocab_review for the word with grade 'good', then give your compact JSON reply."
        return Episode(pid, pack.code, lang, src, "chat", level, True, False, sysp, user, hint,
                       required_vocab=vocab, meta={"kind": kind, "vocab": vocab})

    if mode == "chat" and kind == "start_drill":
        vocab = _pick_vocab(pack, level, rng, 1, need_example=True)
        v = vocab[0]
        target = str(v.get("example") or v.get("word") or "Hola")
        user = f"Start a pronunciation drill for this {lang} sentence: {target}"
        sysp = _system_for(pack, src, level, "chat", [], [])
        hint = ("Call start_drill with type 'pronunciation' and the supplied target sentence, then reply "
                "with compact JSON.")
        return Episode(pid, pack.code, lang, src, "chat", level, True, False, sysp, user, hint,
                       required_vocab=vocab, meta={"kind": kind, "vocab": vocab, "target": target})

    if mode == "chat" and kind == "start_scenario":
        user = f"Let's do a roleplay for {lang}: {scenario['en'] if scenario else 'ordering at a cafe'}."
        sysp = _system_for(pack, src, level, "chat", [], [])
        hint = ("Call start_scenario (or search_scenarios first if needed) for the matching scenario, then "
                f"reply in character in {lang} with compact JSON.")
        return Episode(pid, pack.code, lang, src, "chat", level, True, False, sysp, user, hint,
                       meta={"kind": kind, "scenario": scenario})

    if mode == "chat" and kind == "complete_goal":
        vocab = _pick_vocab(pack, level, rng, 1, need_example=True)
        user = str(vocab[0].get("example") or vocab[0].get("word") or "Listo.") if vocab else "Listo."
        if scenario:
            level = str(scenario.get("level") or level)
        sysp = _system_for(pack, src, level, "chat", [], [], scenario=scenario)
        goal = str((scenario or {}).get("goal") or "complete the scenario goal")
        hint = (f"The learner has just achieved the roleplay goal ('{goal}'). Call complete_scenario_goal with "
                "the goal, then reply in character in the target language with compact JSON.")
        return Episode(pid, pack.code, lang, src, "chat", level, True, False, sysp, user, hint,
                       required_vocab=vocab, meta={"kind": kind, "scenario": scenario, "vocab": vocab})

    if mode == "pronunciation":
        vocab = _pick_vocab(pack, level, rng, 1, need_example=True)
        v = vocab[0]
        target = str(v.get("example") or v.get("word") or "Hola")
        report, pat = _make_report(pack, rng, target)
        report["target"] = target
        report["kana"] = str(v.get("reading") or "")
        user = pronunciation_prompt(target, target, report)
        sysp = _system_for(pack, src, level, "pronunciation", [], [])
        action = "repeat_drill_item" if kind == "repeat" else "advance_drill_item"
        hint = (f"Coach grounded only in the analyzer report. Call {action} "
                + ("(with a slow_speed and physical cue)" if action == "repeat_drill_item"
                   else "(with a next target sentence and focus_hint for this language)")
                + "; for non-ja packs do not call log_error. Then reply with compact JSON.")
        return Episode(pid, pack.code, lang, src, "pronunciation", level, True, False, sysp, user, hint,
                       required_vocab=vocab, meta={"kind": kind, "pattern": pat, "target": target})

    if mode == "reading":
        vocab = _pick_vocab(pack, level, rng, 2, need_example=(kind == "evaluate"))
        words = [str(v["word"]) for v in vocab]
        if kind == "generate":
            user = (f"Generate a short {level} {lang} reading passage using the vocabulary words "
                    f"'{words[0]}' and '{words[1] if len(words) > 1 else words[0]}'. "
                    "Include a title, the target-language passage, its reading/transliteration, an English translation, "
                    "and the target vocab list.")
            hint = ("Call generate_reading_passage with target-language passage content, then reply with compact JSON "
                    f"in English coaching. This is a {lang} passage, not Japanese.")
        else:
            passage = " ".join(str(v.get("example") or v.get("word") or "") for v in vocab)
            report, pat = _make_report(pack, rng, passage)
            user = reading_prompt("Reading practice", passage, passage, report, target_vocab=words)
            hint = ("Call highlight_reading_segment for a tricky segment (and record_vocab_review for a target word "
                    "if appropriate), then reply with concise compact JSON coaching in English.")
        sysp = _system_for(pack, src, level, "reading", [], [])
        return Episode(pid, pack.code, lang, src, "reading", level, True, False, sysp, user, hint,
                       required_vocab=vocab, meta={"kind": kind, "vocab": vocab})

    if mode == "translation":
        vocab = _pick_vocab(pack, level, rng, 2, need_example=True, need_meaning=True)
        src_text = " ".join(str(v.get("example") or v.get("word") or "") for v in vocab[:1])
        ref = "; ".join(str(v.get("meaning") or "") for v in vocab)
        user = translation_prompt(
            direction="ja_to_en",
            source_text=src_text,
            reference_translation=f"(approx.) {ref}",
            learner_spoken=src_text,
            report=None,
            target_vocab=[str(v["word"]) for v in vocab],
        )
        hint = ("Call grade_translation with accuracy (0-100), naturalness (0-100), missing_nuances, and "
                f"better_translation for this {lang} sentence; then reply with concise English coaching in compact JSON. "
                "Do not call next_translation_prompt in this trajectory.")
        sysp = _system_for(pack, src, level, "translation", [], [])
        return Episode(pid, pack.code, lang, src, "translation", level, True, False, sysp, user, hint,
                       required_vocab=vocab, meta={"kind": kind, "vocab": vocab})

    if mode == "vocab_review":
        vocab = _pick_vocab(pack, level, rng, 2)
        v = vocab[0]
        got = rng.choice(["right", "wrong"])
        meaning_bit = f" ({v['meaning']})" if str(v.get("meaning", "")).strip() else ""
        user = (f"Quiz me on the {lang} word '{v['word']}'{meaning_bit} at {level}. "
                f"I got it {got}. Record my review and give me the next card.")
        hint = ("Call record_vocab_review for the word with an appropriate grade and next_vocab_card for a next "
                f"word at {level}, then reply with compact JSON coaching.")
        sysp = _system_for(pack, src, level, "vocab_review", [], [])
        return Episode(pid, pack.code, lang, src, "vocab_review", level, True, False, sysp, user, hint,
                       required_vocab=vocab, meta={"kind": kind, "vocab": vocab})

    raise ValueError(f"unsupported episode {mode}/{kind}")


def _normalize_final(raw: str) -> str:
    obj = extract_json(raw)
    if isinstance(obj, dict) and all(k in obj for k in ("reply", "translation", "corrections", "tip")):
        return json.dumps(obj, ensure_ascii=False)
    return (raw or "").strip()


class TeacherClient:
    def __init__(self, base_url: str, model: str, api_key: str = "", temperature: float = 0.45,
                 max_tokens: int = 700, timeout: float = 120.0):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10.0))

    async def aclose(self):
        await self.client.aclose()

    def _headers(self):
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    async def complete(self, messages: list[dict], tools: list[dict], episode: Episode, round_idx: int) -> dict:
        req_messages = list(messages)
        if episode.teacher_hint and round_idx == 0:
            req_messages = [dict(req_messages[0])]
            req_messages[0]["content"] = req_messages[0]["content"] + f"\n\n[Generation instruction: {episode.teacher_hint}]"
            req_messages += messages[1:]
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": req_messages,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "stream": False,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        if tools and not episode.expect_no_tool:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        last = None
        for attempt in range(3):
            try:
                r = await self.client.post(f"{self.base_url}/chat/completions", json=payload, headers=self._headers())
                if r.status_code in (429, 500, 502, 503, 504):
                    await asyncio.sleep(1.5 * (attempt + 1))
                    continue
                r.raise_for_status()
                return r.json()["choices"][0]["message"]
            except Exception as e:  # noqa: BLE001
                last = e
                await asyncio.sleep(1.0 * (attempt + 1))
        raise RuntimeError(f"teacher failed after retries: {last}")


def validate_record(rec: dict, pack) -> tuple[bool, list[str]]:
    errs: list[str] = []
    if rec.get("mode") not in VALID_MODES:
        errs.append("bad mode")
    if rec.get("level") not in pack.tiers:
        errs.append(f"level {rec.get('level')!r} not in pack tiers {pack.tiers}")
    expected_tools = tools_for_mode(rec["mode"])
    if [t["function"]["name"] for t in rec.get("tools", [])] != [t["function"]["name"] for t in expected_tools]:
        errs.append("tools do not match tools_for_mode")
    tools_by_name = {t["function"]["name"]: t for t in expected_tools}
    msgs = rec.get("messages", [])
    if len(msgs) < 3 or msgs[0].get("role") != "system":
        return False, ["bad messages"]
    if msgs[-1].get("role") != "assistant" or msgs[-1].get("tool_calls"):
        errs.append("final message must be assistant reply without tool_calls")
    pending: list[str] = []
    seen_tool = False
    for i, m in enumerate(msgs):
        role = m.get("role")
        if role == "assistant" and m.get("tool_calls"):
            if pending:
                errs.append(f"messages[{i}]: unanswered previous tool calls")
            seen_tool = True
            for tc in m["tool_calls"]:
                tid = tc.get("id")
                if not isinstance(tid, str) or not tid.strip():
                    errs.append("tool_call bad id")
                    continue
                fn = tc.get("function") or {}
                name = fn.get("name")
                if name not in tools_by_name:
                    errs.append(f"tool {name!r} not allowed in mode {rec['mode']}")
                else:
                    raw = fn.get("arguments")
                    try:
                        args = json.loads(raw) if isinstance(raw, str) else raw
                    except Exception as e:  # noqa: BLE001
                        args = None
                        errs.append(f"tool {name}: bad json args {e}")
                    if not isinstance(args, dict):
                        errs.append(f"tool {name}: args must decode to object")
                    else:
                        errs.extend(_validate_tool_args(name, args, tools_by_name[name]))
                pending.append(tid)
        elif role == "tool":
            tid = m.get("tool_call_id")
            if tid not in pending:
                errs.append(f"messages[{i}]: unexpected tool result {tid!r}")
            else:
                pending.remove(tid)
            try:
                out = json.loads(m.get("content", ""))
                if not isinstance(out, dict) or "ok" not in out or not isinstance(out["ok"], bool):
                    errs.append("tool output must be dict with boolean ok")
            except Exception:
                errs.append("tool output not JSON")
        elif pending:
            errs.append(f"messages[{i}]: role {role} while tool calls pending")
    if pending:
        errs.append(f"unanswered tool calls at end: {pending}")
    if bool(rec.get("has_tool_calls")) != seen_tool:
        errs.append("has_tool_calls mismatch")
    try:
        obj = json.loads(msgs[-1].get("content", ""))
    except Exception as e:  # noqa: BLE001
        return False, errs + [f"final content not JSON: {e}"]
    for k in ("reply", "translation", "corrections", "tip"):
        if k not in obj:
            errs.append(f"final JSON missing {k}")
    if not isinstance(obj.get("reply"), str) or not obj["reply"].strip():
        errs.append("final reply empty")
    if not isinstance(obj.get("translation"), str) or not isinstance(obj.get("tip"), str):
        errs.append("translation/tip must be strings")
    corr = obj.get("corrections")
    if not isinstance(corr, list):
        errs.append("corrections must be list")
    else:
        for c in corr:
            if not isinstance(c, dict) or any(k not in c for k in ("you_said", "better", "why")):
                errs.append("bad correction shape")
            elif str(c.get("you_said", "")).strip() == str(c.get("better", "")).strip():
                errs.append("correction you_said equals better")
    return len(errs) == 0, errs


async def run_episode(ep: Episode, teacher: TeacherClient, pack, rng: random.Random,
                      max_tool_rounds: int = 4) -> tuple[dict | None, list[str]]:
    seeded = seed_temp_db(pack, rng, ep.level, required_vocab=ep.required_vocab)
    db = seeded["db"]
    try:
        executor = ToolExecutor(
            db=db,
            dictionary=JapaneseDictionary(db),
            scenarios_fn=lambda: list(pack.scenarios),
        )
        tools_full = tools_for_mode(ep.mode)
        allowed_t = set(TEACHER_TOOLS_BY_MODE.get(ep.mode, []))
        tools_teacher = [t for t in tools_full if t["function"]["name"] in allowed_t
                         and not (pack.code != "ja" and t["function"]["name"] in NON_JA_SKIP_TOOLS)]
        ctx = ToolRunContext(mode=ep.mode)
        # Rebuild system prompt with real seeded profile weak spots / due vocab.
        scenario = ep.meta.get("scenario")
        sysp = ep.system_prompt
        # Episode system was built without seeded profile in most kinds; replace context block.
        base = SYSTEM_PROMPT
        reg = PackRegistry()
        frag = reg.prompt_fragment_for(ep.source_lang, pack.code)
        ctx_note = learner_context_note(
            level=ep.level,
            weak_spots=seeded["weak_spots"],
            due_vocab=seeded["due_vocab"],
            active_mode=ep.mode,
            source_lang=ep.source_lang,
            target_lang=pack.code,
        )
        sysp = base + ("\n\n" + frag if frag else "") + ctx_note
        if scenario is not None:
            sysp += _scenario_block(scenario)

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": sysp},
            {"role": "user", "content": ep.user_prompt},
        ]
        has_tool = False
        call_counter = 0
        for round_idx in range(max_tool_rounds):
            msg = await teacher.complete(messages, tools_teacher, ep, round_idx)
            raw_calls = msg.get("tool_calls") or []
            if not raw_calls:
                final = _normalize_final(msg.get("content") or "")
                messages.append({"role": "assistant", "content": final})
                break
            has_tool = True
            normalized = []
            tool_msgs = []
            for tc in raw_calls:
                call_counter += 1
                tc_id = str(tc.get("id") or f"call_{call_counter}")
                fn = tc.get("function") or {}
                name = str(fn.get("name") or "")
                args = fn.get("arguments")
                if isinstance(args, dict):
                    args_str = json.dumps(args, ensure_ascii=False)
                else:
                    args_str = str(args if args is not None else "{}")
                normalized.append({"id": tc_id, "type": "function", "function": {"name": name, "arguments": args_str}})
                result = executor.execute(name, args_str, ctx)
                tool_msgs.append({
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "name": name,
                    "content": json.dumps(result, ensure_ascii=False),
                })
            messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": normalized})
            messages.extend(tool_msgs)
        else:
            msg = await teacher.complete(messages, [], ep, max_tool_rounds)
            messages.append({"role": "assistant", "content": _normalize_final(msg.get("content") or "")})

        rec = {
            "id": ep.id,
            "pack": pack.code,
            "language": pack.english_name,
            "source_lang": ep.source_lang,
            "mode": ep.mode,
            "level": ep.level,
            "has_tool_calls": has_tool,
            "tools": tools_full,
            "messages": messages,
        }
        ok, errs = validate_record(rec, pack)
        if ep.expect_tool and not has_tool:
            errs.append("expected a tool call but teacher returned none")
        if ep.expect_no_tool and has_tool:
            errs.append("expected no tool call but teacher called a tool")
        return rec, ([] if ok and not errs else errs)
    finally:
        try:
            db.close()
        except Exception:
            pass
        try:
            import shutil
            shutil.rmtree(seeded.get("tmpdir", ""), ignore_errors=True)
        except Exception:
            pass


def build_plan(packs: list, per_pack: int, seed: int) -> list[Episode]:
    rng = random.Random(seed)
    episodes: list[Episode] = []
    for pack in packs:
        idx = 0
        chat_tool = ["lookup_add", "review_due", "start_drill", "start_scenario", "complete_goal"]
        chat_no = ["no_tool_roleplay", "no_tool_free"]
        n_chat = max(4, int(per_pack * 0.40))
        n_tool = max(2, int(n_chat * 0.62))
        n_no = max(0, n_chat - n_tool)
        n_pron = max(2, int(per_pack * 0.20))
        n_read = max(2, int(per_pack * 0.15))
        n_trans = max(1, int(per_pack * 0.125))
        n_vocab = max(1, per_pack - n_chat - n_pron - n_read - n_trans)
        kinds: list[tuple[str, str]] = []
        for i in range(n_chat):
            if i < n_tool:
                kinds.append(("chat", chat_tool[i % len(chat_tool)]))
            else:
                kinds.append(("chat", chat_no[(i - n_tool) % len(chat_no)]))
        for i in range(n_pron):
            kinds.append(("pronunciation", "repeat" if i % 2 == 0 else "advance"))
        for i in range(n_read):
            kinds.append(("reading", "generate" if i % 2 == 0 else "evaluate"))
        for i in range(n_trans):
            kinds.append(("translation", "grade"))
        for i in range(n_vocab):
            kinds.append(("vocab_review", "review"))
        rng.shuffle(kinds)
        for mode, kind in kinds:
            ep = build_episode(pack, idx, mode, kind, rng)
            episodes.append(ep)
            idx += 1
    return episodes


async def generate(args) -> dict:
    reg = PackRegistry()
    pack_codes = [c.strip().lower() for c in args.packs.split(",") if c.strip()] if args.packs else [p.code for p in reg.list_packs()]
    packs = []
    for code in pack_codes:
        p = reg.get_pack(code)
        if p is None:
            raise SystemExit(f"unknown pack {code!r}")
        packs.append(p)
    episodes = build_plan(packs, args.per_pack, args.seed)
    teacher = TeacherClient(args.base_url, args.model, args.api_key, args.temperature, args.max_tokens)
    sem = asyncio.Semaphore(max(1, args.concurrency))
    results: list[tuple[int, dict | None, list[str]]] = []

    async def worker(i: int, ep: Episode):
        pack = reg.get_pack(ep.pack)
        last_errs: list[str] = []
        async with sem:
            for attempt in range(args.max_retries + 1):
                rng = random.Random(args.seed * 100003 + i * 997 + attempt * 31)
                try:
                    rec, errs = await run_episode(ep, teacher, pack, rng, args.max_tool_rounds)
                except Exception as e:  # noqa: BLE001
                    rec, errs = None, [str(e)]
                if rec is not None and not errs:
                    return i, rec, []
                last_errs = errs
        return i, None, last_errs

    try:
        results = await asyncio.gather(*[worker(i, ep) for i, ep in enumerate(episodes)])
    finally:
        await teacher.aclose()

    results.sort(key=lambda x: x[0])
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    rejected: list[tuple[str, list[str]]] = []
    by_pack: dict[str, int] = {}
    by_mode: dict[str, int] = {}
    with_tools = 0
    without_tools = 0
    with out_path.open("w", encoding="utf-8") as f:
        for (i, rec, errs), ep in zip(results, episodes):
            if rec is not None:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                written += 1
                by_pack[rec["pack"]] = by_pack.get(rec["pack"], 0) + 1
                by_mode[rec["mode"]] = by_mode.get(rec["mode"], 0) + 1
                if rec["has_tool_calls"]:
                    with_tools += 1
                else:
                    without_tools += 1
            else:
                rejected.append((ep.id, errs))
    return {
        "requested": len(episodes),
        "written": written,
        "rejected": len(rejected),
        "with_tool_calls": with_tools,
        "without_tool_calls": without_tools,
        "by_pack": by_pack,
        "by_mode": by_mode,
        "out": str(out_path),
        "rejection_samples": rejected[:8],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default=os.environ.get("OPENAI_BASE_URL", "http://127.0.0.1:8092/v1"))
    ap.add_argument("--model", default=os.environ.get("OPENAI_MODEL", "teacher"))
    ap.add_argument("--api-key", default=os.environ.get("OPENAI_API_KEY", ""))
    ap.add_argument("--packs", default="", help="Comma-separated pack codes; default all 12")
    ap.add_argument("--per-pack", type=int, default=40)
    ap.add_argument("--out", default=str(ROOT / "data" / "gen" / "multilang_tool_trajectories.jsonl"))
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--concurrency", type=int, default=3)
    ap.add_argument("--temperature", type=float, default=0.45)
    ap.add_argument("--max-tokens", type=int, default=700)
    ap.add_argument("--max-tool-rounds", type=int, default=4)
    ap.add_argument("--max-retries", type=int, default=2)
    args = ap.parse_args()
    t0 = time.time()
    summary = asyncio.run(generate(args))
    summary["minutes"] = round((time.time() - t0) / 60, 1)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
