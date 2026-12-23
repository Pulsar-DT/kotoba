#!/usr/bin/env python3
"""Generate Kotoba's synthetic teacher corpus with a strong local teacher model.

The teacher is an OpenAI-compatible llama.cpp server (Qwen3.8-27B abliterated
on the RX 6900 XT). Everything is written incrementally, so the job can be
stopped and resumed at any time.

Usage:
    python train/gen_data.py dialogues [--limit N] [--start I]
    python train/gen_data.py meta
    python train/gen_data.py pron
    python train/gen_data.py all
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from prompts import SYSTEM_PROMPT, pronunciation_prompt, scenario_note  # noqa: E402
try:
    from scenarios import SCENARIOS  # noqa: E402
except ImportError:  # imported as train.gen_data
    from train.scenarios import SCENARIOS  # noqa: E402

BASE = os.environ.get("TEACHER_URL", "http://127.0.0.1:8092/v1").rstrip("/")
GEN = ROOT / "data" / "gen"
JP_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")
LATIN_RE = re.compile(r"[A-Za-z]")


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def extract_json(text: str):
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except Exception:
        a, b = text.find("{"), text.rfind("}")
        if a >= 0 and b > a:
            return json.loads(text[a : b + 1])
        raise


def teacher_chat(messages, max_tokens=700, temperature=0.55, json_mode=True, timeout=240):
    body = {
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "top_p": 0.9,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    data = json.dumps(body).encode()
    last = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(
                f"{BASE}/chat/completions",
                data=data,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=timeout) as r:
                out = json.load(r)
            return out["choices"][0]["message"]["content"]
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 + 2 * attempt)
    raise RuntimeError(f"teacher request failed: {last}")


def jp_count(s: str) -> int:
    return len(JP_RE.findall(s))


def looks_japanese(s: str) -> bool:
    return jp_count(s) >= 2 and len(LATIN_RE.findall(s)) <= max(2, jp_count(s) // 2)


def clean_assistant(obj) -> dict | None:
    if not isinstance(obj, dict):
        return None
    reply = obj.get("reply")
    if not isinstance(reply, str) or not reply.strip():
        return None
    translation = obj.get("translation") if isinstance(obj.get("translation"), str) else ""
    tip = obj.get("tip") if isinstance(obj.get("tip"), str) else ""
    corrections = []
    for c in obj.get("corrections") or []:
        if not isinstance(c, dict):
            continue
        a = str(c.get("you_said", "")).strip()
        b = str(c.get("better", "")).strip()
        why = str(c.get("why", "")).strip()
        if not a or not b or a == b or not why:
            continue
        low = why.lower()
        if any(
            k in low
            for k in (
                "no correction",
                "no error",
                "is correct",
                "already correct",
                "correct as is",
                "nothing to correct",
                "does not need correction",
            )
        ):
            continue
        corrections.append({"you_said": a, "better": b, "why": why})
    return {
        "reply": reply.strip(),
        "translation": translation.strip(),
        "corrections": corrections,
        "tip": tip.strip(),
    }


# ---------------------------------------------------------------------------
# Conversation practice dialogues
# ---------------------------------------------------------------------------

PLAN_PROMPT = """You write the LEARNER's lines for a Japanese roleplay exercise used to train a tutor model.

Scenario: {en} ({title_ja})
Learner level: {level}
Register: {register}
Tutor plays: {tutor_role}
Learner plays: {learner_role}
Goal: {goal}

Write exactly 4 short, CORRECT, natural lines spoken by the LEARNER, in order, that move the conversation toward the goal.
The LEARNER is the {learner_role}. Every line must be something the {learner_role} says to the {tutor_role}. Never write a line for the {tutor_role}.

EXAMPLE
Scenario: Ordering at a cafe. Tutor plays: cafe staff. Learner plays: customer. Goal: order a drink and a snack.
Good learner lines: ["すみません、ホットコーヒーを一つください。", "あと、チョコチップクッキーもください。", "はい、店内で飲みます。", "ありがとうございます。お会計をお願いします。"]
Bad learner lines (these are the staff speaking): ["ご注文はお決まりですか。", "かしこまりました。"]

HARD RULES:
- Use natural Japanese script only (hiragana, katakana, kanji). No romaji, no English sentences, no notes, no explanations.
- All four lines are grammatically correct and natural for the {register} register and the {level} level, and fit the learner's role.
- Lines 1-3 are the learner's speaking turns. Line 4 ends the exchange naturally.
- Each line is a complete, natural utterance of 7-26 Japanese characters (not just one word), and sounds like something said aloud.
- Vary the wording. Do not end every conversation with ありがとうございます; use a closing or request that fits the role and scenario.
- Output strict JSON only: {{"lines":["...","...","...","..."]}}
"""

ERROR_PROMPT = """You are creating a realistic learner mistake for a Japanese roleplay exercise.

Learner level: {level}
Register: {register}
Scenario: {en}
The learner originally wanted to say this correct line: {line}

Rewrite it so that it contains EXACTLY ONE realistic mistake a {level} learner would make, while keeping the same meaning and intent. Choose one of:
- a wrong particle
- a wrong verb or adjective conjugation
- a missing long vowel or small っ
- a wrong but plausible word
- a casual form where {register} is required (or the reverse)

HARD RULES:
- Japanese script only. No romaji, no English, no explanations inside the line.
- Do not make it gibberish. It should be clearly wrong but understandable.
- Keep it short, like something said aloud.
Output strict JSON only: {{"line":"<the line with exactly one mistake>","error":"<3-8 word English description>"}}
"""


def valid_plan(plan) -> bool:
    if not isinstance(plan, dict):
        return False
    lines = plan.get("lines")
    if not (isinstance(lines, list) and len(lines) == 4):
        return False
    for line in lines:
        if not isinstance(line, str):
            return False
        line = line.strip()
        if not (5 <= len(line) <= 44) or jp_count(line) < 4:
            return False
        if len(LATIN_RE.findall(line)) > 2:
            return False
    if len(set(l.strip() for l in lines)) < 4:
        return False
    return True


def make_plan(sc: dict) -> list[str]:
    prompt = PLAN_PROMPT.format(**sc)
    for attempt in range(5):
        try:
            raw = teacher_chat(
                [
                    {"role": "system", "content": "You write concise, natural Japanese roleplay lines. Output JSON only."},
                    {"role": "user", "content": prompt},
                ],
                max_tokens=350,
                temperature=0.6 + 0.05 * attempt,
            )
            plan = extract_json(raw)
            if valid_plan(plan):
                return [l.strip() for l in plan["lines"]]
            log(f"  invalid plan attempt {attempt + 1}: {str(plan)[:160]}")
        except Exception as e:  # noqa: BLE001
            log(f"  plan error attempt {attempt + 1}: {e}")
    raise RuntimeError("could not generate a valid plan")


VERB_PAIRS = [
    ("行きます", "行くます"), ("飲みます", "飲むます"), ("食べます", "食べるます"),
    ("見ます", "見るます"), ("します", "するます"), ("来ます", "来るます"),
    ("買います", "買うます"), ("読みます", "読むます"), ("書きます", "書くます"),
    ("待ちます", "待つます"), ("話します", "話すます"), ("聞きます", "聞くます"),
    ("取ります", "取るます"), ("会います", "会うます"), ("入ります", "入るます"),
    ("出ます", "出るます"), ("使います", "使うます"), ("作ります", "作るます"),
    ("思います", "思うます"), ("分かります", "分かるます"), ("あります", "あるます"),
    ("います", "いるます"), ("行きました", "行くました"), ("飲みました", "飲むました"),
    ("食べました", "食べるました"), ("見ました", "見るました"), ("しました", "するました"),
    ("買いました", "買うました"), ("読みました", "読むました"), ("書きました", "書くました"),
]
PARTICLE_VERBS = ("ください", "飲み", "食べ", "見", "買", "使", "読", "書", "聞", "撮", "待", "呼", "送", "借", "返", "し", "する")


def rule_mutate(line: str, register: str, rng, turn_no: int) -> tuple[str, str] | None:
    """Return (wrong_line, error_note) from a bank of realistic learner errors."""
    import random

    r = random.Random(rng + turn_no * 7919)
    cands: list[tuple[str, str]] = []

    def add(new: str, note: str):
        if new != line and jp_count(new) >= 3:
            cands.append((new, note))

    # small っ dropped (がっこう -> がこう, ちょっと -> ちょと)
    m = re.search(r"っ([かきくけこさしすせそたちつてとぱぴぷぺぽ])", line)
    if m:
        add(line[:m.start()] + m.group(1) + line[m.end():], "the small っ was dropped")
    # long vowel mark dropped or とう shortened
    if "ー" in line:
        i = line.index("ー")
        add(line[:i] + line[i + 1:], "a long vowel was shortened")
    if "とう" in line:
        i = line.index("とう")
        add(line[:i] + "と" + line[i + 2:], "the long vowel とう was shortened")
    # verb overgeneralisation
    for good, bad in VERB_PAIRS:
        if good == "います" and "ございます" in line:
            continue
        if good in line:
            add(line.replace(good, bad, 1), f"wrong verb form: {good} became {bad}")
            break
    # て-form / ない-form classic errors
    for good, bad in [("行って", "行きて"), ("飲んで", "飲みて"), ("食べて", "食べって"), ("見て", "見って"),
                      ("来て", "来って"), ("して", "するて"), ("行かない", "行くない"), ("飲まない", "飲むない"),
                      ("食べない", "食べるない"), ("見ない", "見るない"), ("しない", "するない"), ("来ない", "来るない")]:
        if good in line:
            add(line.replace(good, bad, 1), f"wrong conjugation: {good} became {bad}")
            break
    # が -> を with likes / skills
    m = re.search(r"が(好き|嫌い|上手|下手|欲しい|ほしい)", line)
    if m:
        add(line[:m.start()] + "を" + line[m.start() + 1:], "が became を before 好き/嫌い/上手/下手")
    # object particle を -> が (コーヒーがください)
    for v in PARTICLE_VERBS:
        marker = "を" + v
        if marker in line and "が" not in line:
            add(line.replace(marker, "が" + v, 1), f"を became が before {v}")
            break
    # に -> で with movement / existence
    if "に" in line and any(k in line for k in ("行", "来", "帰", "住", "あり", "いま", "会")):
        i = line.index("に")
        add(line[:i] + "で" + line[i + 1:], "に became で for destination/existence")
    # を spelled お (same sound)
    if "を" in line:
        i = line.index("を")
        add(line[:i] + "お" + line[i + 1:], "を was written as お")
    # topic は spelled わ, or へ spelled え
    if "は" in line and "こんにちは" not in line and "はじめまして" not in line and "ではありません" not in line:
        i = line.index("は")
        add(line[:i] + "わ" + line[i + 1:], "the topic particle は was written as わ")
    if "へ" in line:
        i = line.index("へ")
        add(line[:i] + "え" + line[i + 1:], "the particle へ was written as え")
    # register mismatch: polite scenario answered in casual/plain form
    if register == "polite":
        if "です" in line:
            i = line.rfind("です")
            add(line[:i] + "だ" + line[i + 2:], "plain だ was used where polite です is needed")
        for good, bad in [("行きます", "行く"), ("飲みます", "飲む"), ("食べます", "食べる"), ("見ます", "見る"),
                          ("します", "する"), ("来ます", "来る"), ("買います", "買う"), ("あります", "ある"), ("います", "いる")]:
            if good in line:
                add(line.replace(good, bad, 1), f"casual form {bad} was used in a polite scene")
                break
    if not cands:
        return None
    return cands[r.randrange(len(cands))]


def inject_error(sc: dict, line: str) -> tuple[str, str] | None:
    prompt = ERROR_PROMPT.format(line=line, **sc)
    for attempt in range(3):
        try:
            raw = teacher_chat(
                [
                    {"role": "system", "content": "You create realistic Japanese learner errors. Output JSON only."},
                    {"role": "user", "content": prompt},
                ],
                max_tokens=160,
                temperature=0.65 + 0.08 * attempt,
            )
            obj = extract_json(raw)
            bad = str(obj.get("line", "")).strip()
            note = str(obj.get("error", "")).strip()
            if not bad or bad == line or jp_count(bad) < 2 or len(LATIN_RE.findall(bad)) > 2:
                continue
            if len(bad) > 44:
                continue
            return bad, note
        except Exception as e:  # noqa: BLE001
            log(f"    inject error attempt {attempt + 1}: {e}")
    return None


def dialogue_system(sc: dict) -> str:
    return (
        SYSTEM_PROMPT
        + scenario_note(sc["title_ja"], sc["tutor_role"], sc["level"], sc["register"], sc["goal"])
        + "\nStay in character. Your Japanese reply must be idiomatic, natural Japanese that a native speaker would actually say here: "
        "1-2 short sentences, no stiff textbook lines, no unnecessary repetition of what the learner just said, and no out-of-character remarks. "
        "Correct real errors briefly inside the JSON; do not derail the roleplay."
    )


def generate_turn(sc: dict, history: list[dict], user_line: str, expect_error: bool) -> dict | None:
    messages = [{"role": "system", "content": dialogue_system(sc)}]
    messages.extend(history)
    messages.append({"role": "user", "content": user_line})
    for attempt in range(4):
        try:
            raw = teacher_chat(messages, max_tokens=420, temperature=0.3 + 0.08 * attempt)
            obj = clean_assistant(extract_json(raw))
            if obj is None:
                log(f"    bad object attempt {attempt + 1}")
                continue
            if not looks_japanese(obj["reply"]):
                log(f"    reply not Japanese attempt {attempt + 1}: {obj['reply'][:80]}")
                continue
            if not obj["translation"]:
                log(f"    missing translation attempt {attempt + 1}")
                continue
            if expect_error and not obj["corrections"]:
                log(f"    missed expected error attempt {attempt + 1}: {user_line}")
                continue
            if not expect_error:
                # Never train invented corrections on a planned-correct line.
                obj["corrections"] = []
            return obj
        except Exception as e:  # noqa: BLE001
            log(f"    turn error attempt {attempt + 1}: {e}")
    return None


def gen_dialogue(index: int, sc: dict) -> dict:
    outdir = GEN / "dialogues"
    outdir.mkdir(parents=True, exist_ok=True)
    outpath = outdir / f"{index:03d}.json"
    if outpath.exists():
        return json.loads(outpath.read_text())
    plan_lines = make_plan(sc)
    log(f"  plan: {plan_lines}")
    history: list[dict] = []
    turns = []
    for t, good_line in enumerate(plan_lines):
        expect_error = (t + 1) in sc["error_turns"]
        line = good_line
        error_note = ""
        if expect_error:
            injected = rule_mutate(good_line, sc["register"], index, t)
            if injected is not None:
                line, error_note = injected
                log(f"  injected: {good_line} -> {line} ({error_note})")
        obj = generate_turn(sc, history, line, expect_error) if expect_error else None
        if obj is None and expect_error:
            # If the teacher did not catch the injected error, fall back to the clean line.
            line, error_note, expect_error = good_line, "", False
        if obj is None:
            obj = generate_turn(sc, history, line, False)
        if obj is None:
            raise RuntimeError(f"turn {t + 1} failed")
        obj_str = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
        turns.append({"user": line, "assistant": obj, "intent_error": expect_error, "error_note": error_note})
        history.append({"role": "user", "content": line})
        history.append({"role": "assistant", "content": obj_str})
        log(f"  turn {t + 1}: {line} -> {obj['reply']} | corr={len(obj['corrections'])}")
    result = {"index": index, "scenario": sc, "plan": plan_lines, "turns": turns}
    tmp = outpath.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1))
    tmp.replace(outpath)
    return result


def run_dialogues(limit: int | None = None, start: int = 0, only: list[int] | None = None) -> None:
    indices = list(range(start, len(SCENARIOS)))
    if only is not None:
        indices = only
    done = 0
    for i in indices:
        if (GEN / "dialogues" / f"{i:03d}.json").exists():
            continue
        if limit is not None and done >= limit:
            break
        sc = SCENARIOS[i]
        log(f"DIALOGUE {i + 1}/{len(SCENARIOS)} [{sc['level']}] {sc['title_ja']} ({sc['en']})")
        try:
            gen_dialogue(i, sc)
            done += 1
        except Exception as e:  # noqa: BLE001
            log(f"  FAILED dialogue {i}: {e}")


# ---------------------------------------------------------------------------
# Meta / grammar / pronunciation / culture questions
# ---------------------------------------------------------------------------

META_QUESTIONS = [
    # grammar core
    "What's the difference between は and が? Give me a simple rule of thumb and three examples.",
    "When do I use に versus で for location?",
    "Explain も versus は in simple terms.",
    "How does の work as a possessive and as a nominalizer?",
    "How do I form the potential form of verbs, and when do I use ことができる instead?",
    "What is the difference between 〜たい and 〜たがる?",
    "Explain the three main uses of 〜ている: action in progress, resulting state, and habitual action.",
    "What is the difference between 〜てある and 〜ておく?",
    "What nuance does 〜てしまう add?",
    "When do I use 〜てみる?",
    "Explain 〜そう (looks like) versus 〜そう (I heard that).",
    "What is the difference between 〜ようだ, 〜らしい and 〜みたいだ?",
    "What is the difference between 〜はず and 〜べき?",
    "How do I use 〜わけではない?",
    "What's the difference between だけ and しか〜ない?",
    "Compare 〜ば, 〜たら, 〜なら and 〜と for conditionals. When is each natural?",
    "How do I form and use the causative (使役形)?",
    "How do I form and use the passive (受身形)?",
    "How do I form the causative-passive, and when is it actually used?",
    "Give me a quick map of 尊敬語, 謙譲語 and 丁寧語 with one example each.",
    "What are the most common keigo mistakes learners make?",
    "What is the difference between 〜ていただく and 〜てくださる?",
    "When is 〜させていただく natural, and when does it sound like overkill?",
    "How do Japanese counters work? Explain つ, 個, 人, 枚, 本, 匹 and 冊.",
    "Why is 一万 read いちまん, and what other number readings surprise learners?",
    "What are こそあど words? Give me the whole table briefly.",
    "Why do 好き, 嫌い and 上手 take が instead of を?",
    "Transitive and intransitive verbs are confusing. Give me a practical way to remember pairs like 開ける and 開く.",
    "Explain 自動詞 and 他動詞 with five common pairs.",
    "Why does 公園を歩く use を? What other movement verbs use を?",
    "What is the difference between に, へ, まで and から for direction and range?",
    "Explain より and ほど in comparisons, including 〜より〜のほうが.",
    "What's the difference between くらい and ほど?",
    "What is the difference between まで and までに?",
    "Explain 前に, 後で, てから and た後で.",
    "How do ながら and 間に differ?",
    "What is the difference between から, ので and ため for giving reasons?",
    "Explain のに and ても with examples.",
    "What's the difference between かもしれない, でしょう and に違いない?",
    "How do I use 〜すぎる, 〜やすい and 〜にくい?",
    "How does 〜方 work in 食べ方 and in あの方?",
    "How do I say 'go somewhere to do something' using the verb stem + に?",
    "What is the difference between 〜たことがある and plain past 〜た?",
    "Explain 〜ることがある and how it differs from 〜たことがある.",
    "Compare 〜つもり, 〜予定 and 〜ようと思う for plans.",
    "What is the difference between 〜ことにする and 〜ことになる?",
    "Explain 〜たばかり, 〜ところだ and 〜ばかりだ.",
    "How do I use 〜ところだった?",
    "What is the difference between 〜うちに and 〜あいだに?",
    "How do 〜たびに and 〜た時 differ?",
    "Explain 〜とおりに and 〜ように.",
    "Compare 〜ために and 〜ように for purpose.",
    "What is the difference between 〜ようにする and 〜ようになる?",
    "Explain 〜てほしい versus 〜てもらいたい.",
    "Explain the giving and receiving verbs: あげる, くれる, もらう with 〜て forms.",
    "What is the difference between 〜てあげる, 〜てやる and 〜てさしあげる?",
    "How do I use 〜ずに compared with 〜ないで?",
    "Explain 〜ないといけない, 〜なくてはいけない and the casual 〜なきゃ.",
    "How do I say 'you don't have to' and 'you must not'?",
    "When should I use 〜たほうがいい versus 〜ないほうがいい?",
    "How do I express regret with 〜ばよかった and 〜たらよかった?",
    "Explain 〜てよかった and when it's used.",
    # pronunciation
    "How do I pronounce らりるれろ? Is it an English r or l?",
    "How do I pronounce つ correctly, and how is it different from す?",
    "Explain Japanese pitch accent in simple terms. Do I have to learn it to be understood?",
    "What is mora timing, and why does Japanese sound 'flat' or 'machine-gun' when learners speak it?",
    "How do I pronounce ふ? Is it fu or hu?",
    "How does ん change before b, p, m and g?",
    "What is the small っ (sokuon), and how long should it last?",
    "Explain long vowels with おばさん vs おばあさん and ここ vs こうこう.",
    "Why are some い and う sounds dropped, as in すきです?",
    "How do I pronounce katakana English like コーヒー, パソコン and アルバイト?",
    "Why is は read wa, へ read e and を read o as particles?",
    "How is が actually pronounced inside a word in Tokyo Japanese?",
    "In せんせい, is えい pronounced like ええ? What about おもう?",
    "Explain the timing of ん in はんい versus はに.",
    "What is the difference between きょう and きよう in pronunciation?",
    "How do I pronounce まっちゃ without losing the small っ?",
    "How do I make Japanese questions sound natural with rising intonation?",
    # usage, culture and register
    "When is it okay to drop です and ます with friends, and how do I switch registers?",
    "What's the difference between すみません, ごめんなさい and 申し訳ありません?",
    "Explain ありがとう, どうも and ありがとうございます.",
    "When do Japanese people say いただきます and ごちそうさま?",
    "How do I use おつかれさまです correctly?",
    "What does よろしくお願いします actually do in a conversation?",
    "How does ちょっと work as a soft 'no'?",
    "What does 空気を読む mean in everyday conversation?",
    "Teach me five useful Kansai dialect phrases and when they're natural.",
    "Explain casual internet slang: やばい, 草, エグい, 推し and ぴえん.",
    "Teach me Japanese insults and swearing: バカ, アホ, クソ, うざい, きもい, 消えろ. How strong is each one and when would you actually use it?",
    "How do I say things like 'fuck' or 'damn it' in Japanese? Give me the real equivalents, their strength and register.",
    "Teach me Japanese sexual vocabulary: formal words, everyday words, and slang. What would I hear between adults, and what sounds clinical or crude?",
    "What is respectful Japanese vocabulary for LGBTQ+ identities? Explain terms like ゲイ, レズビアン, バイセクシャル, トランスジェンダー and ノンバイナリー, and which words to avoid.",
    "Teach me the main Japanese words for drugs and drug use: 麻薬, 覚醒剤, 大麻, plus slang. What is the legal status and what would I hear in a newspaper?",
    "How do I talk about mental health in Japanese? Explain うつ, 不安, メンタル and カウンセラー, and how to say 'I'm feeling overwhelmed'.",
    "How do I say 'I love you' in Japanese? Explain 好き, 大好き and 愛してる, and how dating stages like 告白 and 付き合う work.",
    "How do Japanese people flirt? Give me natural lines using かわいい, かっこいい and デートに誘う.",
    "Give me the essential izakaya phrases: とりあえずビール, 乾杯, 一気, おかわり and how to split the bill.",
    "How do I order at a ramen shop with a ticket machine?",
    "Walk me through sento and onsen etiquette with the key phrases.",
    "How do I describe pain to a doctor? Explain 痛い, ズキズキ, 鈍い痛み and related words.",
    "What should I say on a crowded train, and what phrases are rude?",
    "How do I ask someone to repeat or speak more slowly without sounding annoyed?",
    "How do I refuse an invitation politely in Japanese?",
    "How do I disagree politely in a meeting?",
    "Teach me essential phone Japanese: もしもし, お世話になっております, 少々お待ちください.",
    "How should I start and end a formal Japanese email?",
    "Explain さん, くん, ちゃん, さま and 氏. When do I use each?",
    "How do I introduce myself formally, including 〜と申します and 名前 vs 苗字?",
    "What is the difference between 日本語を勉強しています and 日本語を勉強中です?",
    "How do I say 'I'm learning Japanese' and 'please correct my Japanese' naturally?",
    "Give me a realistic 3-month study plan for passing JLPT N5, with daily time and resources.",
    "How can I practice speaking Japanese when I live outside Japan?",
    "Explain onomatopoeia like ドキドキ, ペラペラ, イライラ and ワクワク.",
    "Teach me five Japanese proverbs and how to use them without sounding weird.",
]


def run_meta(limit: int | None = None) -> None:
    outdir = GEN / "meta"
    outdir.mkdir(parents=True, exist_ok=True)
    done = 0
    for i, q in enumerate(META_QUESTIONS):
        path = outdir / f"{i:03d}.json"
        if path.exists():
            continue
        if limit is not None and done >= limit:
            break
        log(f"META {i + 1}/{len(META_QUESTIONS)}: {q[:70]}")
        ok = False
        for attempt in range(3):
            try:
                raw = teacher_chat(
                    [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": q + "\n\n(Answer as Kotoba. Put your full English explanation in reply, with Japanese examples inside it. translation is \"\". corrections is []. tip is one short actionable tip or \"\". Be concise: at most 110 words, no filler. JSON only.)"},
                    ],
                    max_tokens=520,
                    temperature=0.45 + 0.1 * attempt,
                )
                obj = clean_assistant(extract_json(raw))
                if obj is None or len(obj["reply"]) < 40:
                    log(f"  bad answer attempt {attempt + 1}")
                    continue
                obj["translation"] = ""
                obj["corrections"] = []
                res = {"index": i, "question": q, "assistant": obj}
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(res, ensure_ascii=False, indent=1))
                tmp.replace(path)
                ok = True
                break
            except Exception as e:  # noqa: BLE001
                log(f"  meta error attempt {attempt + 1}: {e}")
        if not ok:
            log(f"  FAILED meta {i}")
        else:
            done += 1


# ---------------------------------------------------------------------------
# Pronunciation feedback on analyzer reports
# ---------------------------------------------------------------------------

PRON_CASES = [
    ("おばあさんはコーヒーを飲みます。", "おばさんはこーひーをのみます。", [
        ("long_vowel", "あ", "aa", "The second mora of おばあさん was only 80 ms. Hold it as long as the first あ."),
        ("long_vowel", "ー", "oo", "コーヒー's long vowel was 90 ms; stretch it to about two mora.",
         ),
    ]),
    ("がっこうへ行きます。", "がこうへいきます。", [
        ("sokuon", "っ", "Q", "The small っ in がっこう disappeared; hold the closure before こ for one full mora."),
    ]),
    ("ちょっと待ってください。", "ちょとまてください。", [
        ("sokuon", "っ", "Q", "Both small っ sounds were too short. Pause cleanly before と and て."),
    ]),
    ("わたしは学生です。", "わたしわがくせいです。", [
        ("particle_reading", "は", "wa", "The topic particle は is read わ, not は."),
    ]),
    ("らーめんを食べたいです。", "だーめんをたべたいです。", [
        ("substitution", "ら", "ra", "The ら in らーめん was heard as だ. Tap the tongue once lightly on the ridge behind the teeth, like a soft English d."),
    ]),
    ("つくえの上にあります。", "すくえのうえにあります。", [
        ("substitution", "つ", "tsu", "つ was heard as す. Put the tongue tip on the ridge for the t, then release into a short u."),
    ]),
    ("せんせいに会います。", "せんせいにかいます。", [
        ("substitution", "あ", "a", "The あ in 会います was reduced. Open your mouth clearly for the a."),
    ]),
    ("ここは静かです。", "ここわしずかです。", [
        ("particle_reading", "は", "wa", "As a topic particle, は is pronounced わ."),
        ("substitution", "ず", "zu", "静か was heard with a clear zu instead of the softer zu; keep the tongue relaxed."),
    ]),
    ("お願いします。", "おねがいしまふ。", [
        ("substitution", "す", "su", "Final す was heard as ふ. Keep the lips neutral and let the s hiss before a short u."),
    ]),
    ("ありがとうございます。", "ありがとうございまふ。", [
        ("substitution", "す", "su", "Word-final す should be a light su, not fu."),
    ]),
    ("新幹線で大阪に行きます。", "しんかんせんでおおさかにいきます。", [
        ("pitch_accent", "おおさか", "oosaka", "おおさか was flat across all four mora; it should drop after おお."),
    ]),
    ("日本語を勉強しています。", "にほんごおべんきょうしています。", [
        ("particle_reading", "を", "o", "The object particle を is pronounced お."),
        ("mora_timing", "べんきょう", "benkyoo", "Your mora timing was uneven: べん was much longer than きょう. Keep each mora about the same length."),
    ]),
    ("すみません、水をください。", "すみません、みずおください。", [
        ("particle_reading", "を", "o", "を is pronounced お."),
    ]),
    ("日本へ行ったことがあります。", "にほんえいったことがあります。", [
        ("particle_reading", "へ", "e", "The direction particle へ is pronounced え."),
    ]),
    ("ゆっくり話してください。", "ゆくりはなしてください。", [
        ("sokuon", "っ", "Q", "ゆっくり lost its small っ. Hold the stop before く."),
        ("mora_timing", "ゆっくり", "yukkuri", "Aim for four even mora: yu - (pause) - ku - ri."),
    ]),
    ("コーヒーを二つください。", "こひーをふたつください。", [
        ("long_vowel", "ー", "oo", "コーヒー's second mora was short. Both コ and ヒ need a full long vowel."),
    ]),
    ("今日はいい天気ですね。", "きょうわいいでんきですね。", [
        ("particle_reading", "は", "wa", "The topic particle は here is わ."),
        ("substitution", "て", "te", "天気 was heard as でんき. Keep the t unvoiced at the start of てんき."),
    ]),
    ("ちょっとトイレに行ってきます。", "ちょっとといれにいってきます。", [
        ("mora_timing", "ちょっと", "chotto", "The first っ was clipped. Give both small っ in this sentence one mora each."),
    ]),
    ("富士山は高いです。", "ふじさんはたかいです。", [
        ("pitch_accent", "ふじさん", "fujisan", "The pitch should rise on じ and fall on さん; your version stayed level."),
        ("vowel", "ふ", "fu", "ふ was too much like English 'hoo'; blow softly through both lips."),
    ]),
    ("お腹が空きました。", "おなかがすきました。", [
        ("particle_reading", "は", "wa", "No error here; the sentence was clear."),
        ("vowel", "す", "su", "す was clear, but the き was clipped."),
    ]),
    ("ゆきが降っています。", "ゆきがふっています。", [
        ("substitution", "ふ", "fu", "降って was heard without its f; touch both lips lightly for ふ."),
    ]),
    ("夏休みに国へ帰ります。", "なつやすみにくにえかえります。", [
        ("particle_reading", "へ", "e", "へ as a direction particle is pronounced え."),
        ("mora_timing", "かえります", "kaerimasu", "かえ was rushed; say ka-e-ri-ma-su evenly."),
    ]),
    ("先生に質問しました。", "せんせいにしつもんしました。", [
        ("pitch_accent", "せんせい", "sensee", "せんせい should fall after the first せん; don't keep it flat."),
    ]),
    ("音楽を聞くのが好きです。", "おんがくおきくのがすきです。", [
        ("particle_reading", "を", "o", "を is pronounced お."),
        ("substitution", "ん", "N", "おんがく's ん was swallowed; hum it through the nose for a full mora before が."),
    ]),
    ("一緒に帰りましょう。", "いっしょにかえりましょ。", [
        ("mora_timing", "いっしょ", "issho", "いっしょ needs a clear pause after the small っ; you made it too short."),
        ("vowel", "う", "oo", "ましょう's long おう was clipped; hold it for two mora."),
    ]),
    ("大丈夫ですか。", "だいじょぶですか。", [
        ("vowel", "ぶ", "bu", "大丈夫 was heard as だいじょぶ; keep the long う: da-i-jo-o-bu."),
    ]),
    ("いただきます。", "いたたきます。", [
        ("substitution", "だ", "da", "いただきます needs a voiced だ; yours was too light."),
    ]),
    ("よろしくお願いします。", "よろしくおねがいします。", [
        ("pitch_accent", "よろしく", "yoroshiku", "The opening よ was too high and abrupt; start lower and rise on ろ."),
    ]),
    ("明日は雨が降るそうです。", "あしたわあめがふるそうです。", [
        ("particle_reading", "は", "wa", "The topic particle は is pronounced わ."),
    ]),
    ("駅の近くに住んでいます。", "えきのちかくにすんでいます。", [
        ("substitution", "ち", "chi", "近く was heard with a t instead of ch; touch the ridge and release softly."),
    ]),
]


def run_pron(limit: int | None = None) -> None:
    outdir = GEN / "pron"
    outdir.mkdir(parents=True, exist_ok=True)
    done = 0
    for i, (target, heard, raw_issues) in enumerate(PRON_CASES):
        path = outdir / f"{i:03d}.json"
        if path.exists():
            continue
        if limit is not None and done >= limit:
            break
        issues = []
        for item in raw_issues:
            typ, kana, romaji, hint = (item + ("",))[:4]
            if typ == "particle_reading" and "No error" in hint:
                continue
            issues.append({"type": typ, "kana": kana, "romaji": romaji, "hint": hint})
        report = {
            "score": 58 + (i * 7) % 34,
            "kana_target": target,
            "heard": heard,
            "issues": issues,
            "fluency": {"speech_rate_mora_s": 4.2 + (i % 5) * 0.6, "pause_count": i % 3},
        }
        prompt = pronunciation_prompt(target, heard, report)
        log(f"PRON {i + 1}/{len(PRON_CASES)}: {target}")
        ok = False
        for attempt in range(3):
            try:
                raw = teacher_chat(
                    [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": prompt + "\n\n(Put the coaching in reply, as English text with Japanese/romaji examples. translation is \"\". corrections is []. tip is one short retry instruction.)"},
                    ],
                    max_tokens=500,
                    temperature=0.45 + 0.1 * attempt,
                )
                obj = clean_assistant(extract_json(raw))
                if obj is None or len(obj["reply"]) < 40:
                    log(f"  bad answer attempt {attempt + 1}")
                    continue
                obj["translation"] = ""
                obj["corrections"] = []
                res = {"index": i, "target": target, "heard": heard, "report": report, "assistant": obj}
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(res, ensure_ascii=False, indent=1))
                tmp.replace(path)
                ok = True
                break
            except Exception as e:  # noqa: BLE001
                log(f"  pron error attempt {attempt + 1}: {e}")
        if not ok:
            log(f"  FAILED pron {i}")
        else:
            done += 1


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["dialogues", "meta", "pron", "all"])
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--only", type=str, default="")
    args = ap.parse_args()
    if args.what in ("dialogues", "all"):
        only = [int(x) for x in args.only.split(",") if x] or None
        run_dialogues(limit=args.limit, start=args.start, only=only)
    if args.what in ("meta", "all"):
        run_meta(limit=args.limit)
    if args.what in ("pron", "all"):
        run_pron(limit=args.limit)


if __name__ == "__main__":
    main()
