#!/usr/bin/env python3
"""Teacher-in-the-loop synthetic tool-calling dataset generator for Kotoba.

Generates OpenAI chat-template JSONL trajectories across all 5 Kotoba modes
(`chat`, `pronunciation`, `reading`, `translation`, `vocab_review`) by executing
every teacher tool call against a real temporary `KotobaDB`, `JapaneseDictionary`,
and `ToolExecutor`, then strictly validating the resulting trajectory.

Usage:
  # Offline smoke test with deterministic mock teacher (zero API calls):
  python train/gen_tool_data.py --dry-run --count 10 --out /tmp/kotoba_tool_dryrun.jsonl

  # Live teacher generation against any OpenAI-compatible endpoint:
  OPENAI_API_KEY=... python train/gen_tool_data.py \
      --base-url https://api.openai.com/v1 \
      --model gpt-4o-mini \
      --count 200 --concurrency 8 --out data/gen/tool_trajectories.jsonl
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import sys
import tempfile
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
from server.db import VALID_LEVELS, KotobaDB  # noqa: E402
from server.dictionary import JapaneseDictionary  # noqa: E402
from server.llm import extract_json  # noqa: E402
from server.tools import (  # noqa: E402
    ALL_ERROR_PATTERNS,
    GRAMMAR_PATTERNS,
    PRONUNCIATION_PATTERNS,
    ToolExecutor,
    ToolRunContext,
    tools_for_mode,
)
from train.scenarios import SCENARIOS  # noqa: E402

VALID_MODES: tuple[str, ...] = (
    "chat",
    "pronunciation",
    "reading",
    "translation",
    "vocab_review",
)

MODE_ACTION_TOOLS: set[str] = {
    "start_drill",
    "start_scenario",
    "start_free_talk",
    "advance_drill_item",
    "repeat_drill_item",
    "generate_reading_passage",
    "highlight_reading_segment",
    "next_translation_prompt",
    "grade_translation",
    "next_vocab_card",
    "end_drill",
}

# ---------------------------------------------------------------------------
# Curated data pools for realistic temp DB seeding & synthetic episodes
# ---------------------------------------------------------------------------

VOCAB_POOL: list[dict[str, Any]] = [
    # N5
    {"word": "水", "reading": "みず", "romaji": "mizu", "meaning": "water", "example": "水をください。", "level": "N5", "tags": ["food"]},
    {"word": "駅", "reading": "えき", "romaji": "eki", "meaning": "station", "example": "駅はここから近いです。", "level": "N5", "tags": ["travel"]},
    {"word": "時間", "reading": "じかん", "romaji": "jikan", "meaning": "time", "example": "時間がありません。", "level": "N5", "tags": ["daily"]},
    {"word": "切符", "reading": "きっぷ", "romaji": "kippu", "meaning": "ticket", "example": "切符を一枚買いました。", "level": "N5", "tags": ["travel"]},
    {"word": "図書館", "reading": "としょかん", "romaji": "toshokan", "meaning": "library", "example": "図書館で勉強します。", "level": "N5", "tags": ["place"]},
    {"word": "薬局", "reading": "やっきょく", "romaji": "yakkyoku", "meaning": "pharmacy", "example": "薬局で薬を買います。", "level": "N5", "tags": ["health"]},
    {"word": "天気", "reading": "てんき", "romaji": "tenki", "meaning": "weather", "example": "今日はいい天気ですね。", "level": "N5", "tags": ["daily"]},
    {"word": "食べ物", "reading": "たべもの", "romaji": "tabemono", "meaning": "food", "example": "日本の食べ物が好きです。", "level": "N5", "tags": ["food"]},
    # N4
    {"word": "予約", "reading": "よやく", "romaji": "yoyaku", "meaning": "reservation", "example": "七時に予約しました。", "level": "N4", "tags": ["travel"]},
    {"word": "乗り換え", "reading": "のりかえ", "romaji": "norikae", "meaning": "transfer (trains)", "example": "新宿で乗り換えが必要です。", "level": "N4", "tags": ["travel"]},
    {"word": "割り勘", "reading": "わりかん", "romaji": "warikan", "meaning": "splitting the bill", "example": "今日は割り勘にしよう。", "level": "N4", "tags": ["social"]},
    {"word": "届く", "reading": "とどく", "romaji": "todoku", "meaning": "to arrive / be delivered", "example": "荷物がやっと届きました。", "level": "N4", "tags": ["daily"]},
    {"word": "習慣", "reading": "しゅうかん", "romaji": "shuukan", "meaning": "habit / custom", "example": "毎朝走る習慣があります。", "level": "N4", "tags": ["daily"]},
    {"word": "相談", "reading": "そうだん", "romaji": "soudan", "meaning": "consultation / discussion", "example": "ちょっと相談があるんだけど。", "level": "N4", "tags": ["social"]},
    {"word": "準備", "reading": "じゅんび", "romaji": "junbi", "meaning": "preparation", "example": "旅行の準備が終わりました。", "level": "N4", "tags": ["daily"]},
    {"word": "経験", "reading": "けいけん", "romaji": "keiken", "meaning": "experience", "example": "いい経験になりました。", "level": "N4", "tags": ["work"]},
    # N3
    {"word": "手続き", "reading": "てつづき", "romaji": "tetsuzuki", "meaning": "procedure / paperwork", "example": "区役所で手続きをしました。", "level": "N3", "tags": ["life"]},
    {"word": "締め切り", "reading": "しめきり", "romaji": "shimekiri", "meaning": "deadline", "example": "レポートの締め切りは金曜日です。", "level": "N3", "tags": ["work"]},
    {"word": "確認", "reading": "かくにん", "romaji": "kakunin", "meaning": "confirmation", "example": "メールを確認してください。", "level": "N3", "tags": ["work"]},
    {"word": "影響", "reading": "えいきょう", "romaji": "eikyou", "meaning": "influence / effect", "example": "台風の影響で電車が遅れています。", "level": "N3", "tags": ["news"]},
    {"word": "解決", "reading": "かいけつ", "romaji": "kaiketsu", "meaning": "solution / resolution", "example": "問題が無事に解決しました。", "level": "N3", "tags": ["work"]},
    {"word": "状況", "reading": "じょうきょう", "romaji": "joukyou", "meaning": "situation / circumstances", "example": "今の状況を説明してください。", "level": "N3", "tags": ["work"]},
    {"word": "節約", "reading": "せつやく", "romaji": "setsuyaku", "meaning": "saving / economizing", "example": "電気代を節約しています。", "level": "N3", "tags": ["life"]},
    {"word": "感想", "reading": "かんそう", "romaji": "kansou", "meaning": "impression / thoughts", "example": "映画の感想を聞かせてください。", "level": "N3", "tags": ["social"]},
    # N2
    {"word": "検討", "reading": "けんとう", "romaji": "kentou", "meaning": "consideration / examination", "example": "その案を前向きに検討します。", "level": "N2", "tags": ["business"]},
    {"word": "把握", "reading": "はあく", "romaji": "haaku", "meaning": "grasp / understanding", "example": "全体の進捗を把握しています。", "level": "N2", "tags": ["business"]},
    {"word": "対応", "reading": "たいおう", "romaji": "taiou", "meaning": "handling / response", "example": "迅速に対応してくれて助かりました。", "level": "N2", "tags": ["business"]},
    {"word": "普及", "reading": "ふきゅう", "romaji": "fukyuu", "meaning": "spread / popularization", "example": "キャッシュレス決済が普及しました。", "level": "N2", "tags": ["news"]},
    {"word": "負担", "reading": "ふたん", "romaji": "futan", "meaning": "burden / load", "example": "チームの負担を減らしたいです。", "level": "N2", "tags": ["work"]},
    {"word": "傾向", "reading": "けいこう", "romaji": "keikou", "meaning": "tendency / trend", "example": "最近は在宅勤務が増える傾向にある。", "level": "N2", "tags": ["news"]},
    # N1
    {"word": "妥協", "reading": "だきょう", "romaji": "dakyou", "meaning": "compromise", "example": "品質に関しては妥協できません。", "level": "N1", "tags": ["business"]},
    {"word": "懸念", "reading": "けねん", "romaji": "kenen", "meaning": "concern / apprehension", "example": "納期遅延の懸念が高まっています。", "level": "N1", "tags": ["business"]},
    {"word": "曖昧", "reading": "あいまい", "romaji": "aimai", "meaning": "vague / ambiguous", "example": "曖昧な返事は避けてください。", "level": "N1", "tags": ["formal"]},
    {"word": "網羅", "reading": "もうら", "romaji": "moura", "meaning": "covering exhaustively", "example": "この資料は要点を網羅しています。", "level": "N1", "tags": ["formal"]},
    {"word": "打開", "reading": "だかい", "romaji": "dakai", "meaning": "breakthrough", "example": "現状を打開する策が必要です。", "level": "N1", "tags": ["news"]},
]

ERROR_SEED_EXAMPLES: dict[str, tuple[str, str]] = {
    "long_vowel_short": ("おばあさん → おばさん", "Shortens two-mora long vowels to a single mora."),
    "long_vowel_long": ("ここ → こうこう", "Stretches short vowels into long vowels."),
    "sokuon_short": ("待って", "Closure before consonant in small っ is too brief."),
    "sokuon_dropped": ("がっこう → がこう", "Drops geminate stop っ completely."),
    "mora_timing": ("ここは静かです", "Uneven mora rhythm; rushes unstressed syllables."),
    "ra_row": ("らーめん → だーめん", "Produces English r/l or hard d instead of light alveolar tap."),
    "tsu_sound": ("つくえ → すくえ", "Softens initial t-stop in つ so it sounds like す."),
    "fu_sound": ("ふじさん", "Uses labiodental English f instead of bilabial Japanese ふ."),
    "devoiced_vowel": ("です / しました", "Over-voices high vowels i/u between voiceless consonants."),
    "pitch_accent": ("はし (bridge vs chopsticks)", "Flattens pitch drop on accented words."),
    "hatsuon_n": ("おんがく", "Cuts moraic ん short instead of giving it a full beat."),
    "katakana_english": ("コーヒー", "Pronounces loanwords with English stress timing."),
    "particle_wa_ga": ("私は猫が好き → 私を猫が好き", "Confuses topic particle は and subject particle が."),
    "particle_ni_de": ("図書館に勉強します", "Uses に instead of で for location of an action."),
    "particle_o": ("水を飲みます", "Omits or misuses direct object particle を."),
    "particle_other": ("駅へ行く / 友達と", "Mixes directional or companion particles."),
    "verb_conjugation": ("食べない → 食べらない", "Applies godan conjugation rules to ichidan verbs."),
    "te_form": ("飲んで → 飲みて", "Incorrect て-form sound change."),
    "keigo_register": ("上司に「わかった」", "Uses casual register in a polite/business context."),
    "word_order": ("食べます毎日りんごを", "Places verb before object/time adverbials."),
    "counter_usage": ("コーヒーを二つ", "Uses generic or wrong counter for objects/people."),
    "vocab_choice": ("熱い水 → お湯", "Direct English translation instead of idiomatic Japanese."),
    "custom": ("〜と思います", "Recurring phrasing issue."),
}

PRONUNCIATION_CASES: list[dict[str, Any]] = [
    {
        "level": "N5",
        "target": "おばあさんはコーヒーを飲みます。",
        "heard": "おばさんはコーヒーをのみます。",
        "next_target": "おじいさんはおちゃを飲みます。",
        "pattern": "long_vowel_short",
        "severity": "medium",
        "report": {
            "score": 74,
            "kana_target": "おばあさんはこーひーをのみます",
            "heard": "おばさんはコーヒーをのみます。",
            "fluency": {"speech_rate_mora_s": 7.6, "pause_count": 0, "base_mora_ms": 120},
            "issues": [
                {
                    "type": "long_vowel",
                    "kana": "あ",
                    "romaji": "a",
                    "observed_ms": 85,
                    "expected_ms": 220,
                    "hint": "The long vowel in おばあさん (ばあ) was shortened to a single mora.",
                }
            ],
        },
        "action": "repeat",
        "cue": "Hold the ばあ vowel for two full beats: o-ba-a-sa-n.",
    },
    {
        "level": "N5",
        "target": "ちょっと待ってください。",
        "heard": "ちょと待てください。",
        "next_target": "ゆっくり話してください。",
        "pattern": "sokuon_dropped",
        "severity": "high",
        "report": {
            "score": 59,
            "kana_target": "ちょっとまってください",
            "heard": "ちょと待てください。",
            "fluency": {"speech_rate_mora_s": 8.2, "pause_count": 0, "base_mora_ms": 135},
            "issues": [
                {
                    "type": "sokuon",
                    "kana": "っ",
                    "romaji": "q",
                    "observed_ms": 45,
                    "expected_ms": 135,
                    "hint": "The small っ in ちょっと and 待って was dropped; hold the stop for one full mora.",
                }
            ],
        },
        "action": "repeat",
        "cue": "Freeze the tongue for one full beat before と and て.",
    },
    {
        "level": "N5",
        "target": "らーめんを食べたいです。",
        "heard": "だーめんをたべたいです。",
        "next_target": "りょこうに行きたいです。",
        "pattern": "ra_row",
        "severity": "medium",
        "report": {
            "score": 66,
            "kana_target": "らーめんをたべたいです",
            "heard": "だーめんをたべたいです。",
            "fluency": {"speech_rate_mora_s": 7.1, "pause_count": 0, "base_mora_ms": 128},
            "issues": [
                {
                    "type": "r_sound",
                    "kana": "ら",
                    "romaji": "ra",
                    "hint": "ら in らーめん was heard as だ. Use a light single tongue tap behind the upper teeth.",
                }
            ],
        },
        "action": "repeat",
        "cue": "Tap the tip of your tongue lightly once behind the upper teeth for ら.",
    },
    {
        "level": "N4",
        "target": "つくえの上にあります。",
        "heard": "すくえのうえにあります。",
        "next_target": "つぎの駅で降ります。",
        "pattern": "tsu_sound",
        "severity": "medium",
        "report": {
            "score": 68,
            "kana_target": "つくえのうえにあります",
            "heard": "すくえのうえにあります。",
            "fluency": {"speech_rate_mora_s": 7.3, "pause_count": 0, "base_mora_ms": 124},
            "issues": [
                {
                    "type": "tsu",
                    "kana": "つ",
                    "romaji": "tsu",
                    "hint": "つ was heard as す. Touch the tongue to the ridge for a brief 't' before releasing into 'su'.",
                }
            ],
        },
        "action": "repeat",
        "cue": "Start with a crisp 't' stop before releasing into 'su' on つ.",
    },
    {
        "level": "N4",
        "target": "富士山は高いです。",
        "heard": "ほじさんはたかいです。",
        "next_target": "冬は雪が降ります。",
        "pattern": "fu_sound",
        "severity": "low",
        "report": {
            "score": 76,
            "kana_target": "ふじさんはたかいです",
            "heard": "ほじさんはたかいです。",
            "fluency": {"speech_rate_mora_s": 7.4, "pause_count": 0, "base_mora_ms": 118},
            "issues": [
                {
                    "type": "fu",
                    "kana": "ふ",
                    "romaji": "fu",
                    "hint": "ふ sounded too open; blow air gently through both lips without touching teeth to lip.",
                }
            ],
        },
        "action": "repeat",
        "cue": "Blow gently through both lips for ふ, as if cooling soup.",
    },
    {
        "level": "N3",
        "target": "ここは静かです。",
        "heard": "ここはしずかです。",
        "next_target": "明日の会議は十時からです。",
        "pattern": "mora_timing",
        "severity": "medium",
        "report": {
            "score": 72,
            "kana_target": "ここはしずかです",
            "heard": "ここはしずかです。",
            "fluency": {"speech_rate_mora_s": 8.7, "pause_count": 0, "base_mora_ms": 96},
            "issues": [
                {
                    "type": "mora_timing",
                    "kana": "",
                    "romaji": "",
                    "hint": "Mora rhythm was uneven (variation 0.52). Keep each mora around 96 ms.",
                }
            ],
        },
        "action": "repeat",
        "cue": "Clap one steady beat per mora: ko-ko-wa-shi-zu-ka-de-su.",
    },
    {
        "level": "N3",
        "target": "先生に質問しました。",
        "heard": "せんせいにしつもんしました。",
        "next_target": "確認してから返信します。",
        "pattern": None,
        "severity": "low",
        "report": {
            "score": 95,
            "kana_target": "せんせいにしつもんしました",
            "heard": "せんせいにしつもんしました。",
            "fluency": {"speech_rate_mora_s": 7.2, "pause_count": 0, "base_mora_ms": 115},
            "issues": [],
        },
        "action": "advance",
        "cue": "Keep the same steady mora timing on the next phrase.",
    },
    {
        "level": "N2",
        "target": "迅速に対応してくれて助かりました。",
        "heard": "じんそくにたいおうしてくれてたすかりました。",
        "next_target": "",
        "pattern": None,
        "severity": "low",
        "report": {
            "score": 96,
            "kana_target": "じんそくにたいおうしてくれてたすかりました",
            "heard": "じんそくにたいおうしてくれてたすかりました。",
            "fluency": {"speech_rate_mora_s": 7.0, "pause_count": 0, "base_mora_ms": 118},
            "issues": [],
        },
        "action": "end",
        "cue": "",
    },
]

READING_CASES: list[dict[str, Any]] = [
    {
        "kind": "evaluate",
        "level": "N5",
        "title": "朝の散歩",
        "passage": "毎朝七時に起きて、駅の近くの公園を散歩します。天気のいい日はとても気持ちがいいです。",
        "heard": "まいあさしちじにおきて、えきのちかくのこえんをさんぽします。てんきのいいひはとてもきもちがいいです。",
        "target_vocab": ["駅", "天気"],
        "vocab_grades": [("駅", "good"), ("天気", "good")],
        "highlight_segment": "公園を散歩します",
        "issue": "Shortened the long vowel in 公園 (こうえん → こえん).",
        "cue": "Give こう two full morae before えん: ko-u-e-n.",
        "pattern": "long_vowel_short",
        "report": {
            "score": 81,
            "fluency": {"speech_rate_mora_s": 6.8, "pause_count": 1, "base_mora_ms": 130},
            "issues": [
                {
                    "type": "long_vowel",
                    "kana": "う",
                    "romaji": "u",
                    "observed_ms": 90,
                    "expected_ms": 230,
                    "hint": "The long vowel in 公園 (こう) was shortened to こえん.",
                }
            ],
        },
    },
    {
        "kind": "evaluate",
        "level": "N4",
        "title": "週末の予約",
        "passage": "土曜日に友達と居酒屋を予約しました。新宿で乗り換えをして、七時に集まる予定です。",
        "heard": "どようびにともだちといざかやをよやくしました。しんじゅくでのりかえをして、しちじにあつまるよていです。",
        "target_vocab": ["予約", "乗り換え"],
        "vocab_grades": [("予約", "good"), ("乗り換え", "good")],
        "highlight_segment": "新宿で乗り換えをして",
        "issue": "Slightly rushed the mora rhythm through 乗り換え.",
        "cue": "Keep no-ri-ka-e even, with a light tap on り.",
        "pattern": "mora_timing",
        "report": {
            "score": 85,
            "fluency": {"speech_rate_mora_s": 8.4, "pause_count": 1, "base_mora_ms": 102},
            "issues": [
                {
                    "type": "mora_timing",
                    "kana": "",
                    "romaji": "",
                    "hint": "Rhythm sped up during 乗り換え (variation 0.44).",
                }
            ],
        },
    },
    {
        "kind": "evaluate",
        "level": "N3",
        "title": "台風の影響",
        "passage": "今朝は台風の影響で電車が遅れています。会社に状況を確認してから出発するつもりです。",
        "heard": "けさはたいふのえいきょうででんしゃがおくれています。かいしゃにじょうきょうをかくにんしてからしゅっぱつするつもりです。",
        "target_vocab": ["影響", "状況", "確認"],
        "vocab_grades": [("影響", "good"), ("状況", "good"), ("確認", "good")],
        "highlight_segment": "台風の影響で",
        "issue": "Long vowel in 台風 (たいふう) was clipped to たいふ.",
        "cue": "Hold ふう for two morae: ta-i-fu-u.",
        "pattern": "long_vowel_short",
        "report": {
            "score": 79,
            "fluency": {"speech_rate_mora_s": 7.1, "pause_count": 1, "base_mora_ms": 122},
            "issues": [
                {
                    "type": "long_vowel",
                    "kana": "う",
                    "romaji": "u",
                    "observed_ms": 80,
                    "expected_ms": 225,
                    "hint": "台風 lost its final long う.",
                }
            ],
        },
    },
    {
        "kind": "generate",
        "level": "N4",
        "user_request": "Can you generate a short N4 reading passage using my due vocab words 予約 and 準備?",
        "new_passage": {
            "title": "旅行の準備",
            "passage": "来週の旅行に向けて、ホテルの予約と荷物の準備を終えました。あとは天気が良くなるのを待つだけです。",
            "reading": "らいしゅうのりょこうにむけて、ほてるのよやくとにもつのじゅんびをおえました。あとはてんきがよくなるのをまつだけです。",
            "translation": "I finished the hotel reservation and packing preparations for next week's trip. Now all that's left is waiting for good weather.",
            "target_vocab": ["予約", "準備"],
            "focus": "Keep long vowels in 来週 and 予約 clear.",
        },
    },
    {
        "kind": "generate",
        "level": "N2",
        "user_request": "Give me a short N2 business reading passage to practice 検討 and 対応.",
        "new_passage": {
            "title": "新しい提案の検討",
            "passage": "お客様からの要望に対し、チーム全体で迅速な対応を検討しています。負担を減らしつつ品質を保つことが課題です。",
            "reading": "おきゃくさまからのようぼうにたいし、ちーむぜんたいでじんそくなたいおうをけんとうしています。ふたんをへらしつつひんしつをたもつことがかだいです。",
            "translation": "The whole team is considering a swift response to the customer's request. Maintaining quality while reducing the workload is our challenge.",
            "target_vocab": ["検討", "対応", "負担"],
            "focus": "Maintain crisp pitch and even morae across Sino-Japanese compounds.",
        },
    },
]

TRANSLATION_CASES: list[dict[str, Any]] = [
    {
        "level": "N5",
        "direction": "en_to_ja",
        "source_text": "I study at the library every day.",
        "reference_translation": "毎日図書館で勉強します。",
        "learner_spoken": "毎日図書館に勉強します。",
        "target_vocab": ["図書館"],
        "vocab_grades": [("図書館", "good")],
        "accuracy": 80,
        "naturalness": 68,
        "missing_nuances": ["Use で (not に) for the location where an action happens."],
        "better_translation": "毎日図書館で勉強します。",
        "error_category": "grammar",
        "error_pattern": "particle_ni_de",
        "report": {
            "score": 88,
            "fluency": {"speech_rate_mora_s": 7.0, "pause_count": 0, "base_mora_ms": 122},
            "issues": [],
        },
        "next_prompt": {
            "direction": "en_to_ja",
            "source_text": "Please give me some water.",
            "reference_translation": "水をください。",
            "target_vocab": ["水"],
        },
    },
    {
        "level": "N4",
        "direction": "en_to_ja",
        "source_text": "I made a reservation for seven o'clock.",
        "reference_translation": "七時に予約しました。",
        "learner_spoken": "七時に予約しました。",
        "target_vocab": ["予約"],
        "vocab_grades": [("予約", "good")],
        "accuracy": 96,
        "naturalness": 95,
        "missing_nuances": [],
        "better_translation": "七時に予約しました。",
        "error_category": None,
        "error_pattern": None,
        "report": {
            "score": 93,
            "fluency": {"speech_rate_mora_s": 7.3, "pause_count": 0, "base_mora_ms": 116},
            "issues": [],
        },
        "next_prompt": {
            "direction": "ja_to_en",
            "source_text": "新宿で乗り換えが必要です。",
            "reference_translation": "You need to transfer at Shinjuku.",
            "target_vocab": ["乗り換え"],
        },
    },
    {
        "level": "N3",
        "direction": "ja_to_en",
        "source_text": "台風の影響で電車が遅れています。",
        "reference_translation": "The trains are delayed due to the typhoon.",
        "learner_spoken": "Because of the typhoon, the train is late.",
        "target_vocab": ["影響"],
        "vocab_grades": [("影響", "good")],
        "accuracy": 92,
        "naturalness": 90,
        "missing_nuances": ["影響 specifically means 'effect / impact'."],
        "better_translation": "Trains are delayed due to the impact of the typhoon.",
        "error_category": None,
        "error_pattern": None,
        "report": None,
        "next_prompt": {
            "direction": "en_to_ja",
            "source_text": "Please confirm the deadline by email.",
            "reference_translation": "メールで締め切りを確認してください。",
            "target_vocab": ["締め切り", "確認"],
        },
    },
    {
        "level": "N2",
        "direction": "ja_to_en",
        "source_text": "その案を前向きに検討します。",
        "reference_translation": "We will consider that proposal positively.",
        "learner_spoken": "I will think about that plan.",
        "target_vocab": ["検討"],
        "vocab_grades": [("検討", "hard")],
        "accuracy": 74,
        "naturalness": 78,
        "missing_nuances": ["前向きに (positively / constructively) was omitted; 検討 implies formal consideration."],
        "better_translation": "We will give that proposal positive consideration.",
        "error_category": None,
        "error_pattern": None,
        "report": None,
        "next_prompt": {
            "direction": "en_to_ja",
            "source_text": "I want to reduce the team's workload.",
            "reference_translation": "チームの負担を減らしたいです。",
            "target_vocab": ["負担"],
        },
    },
    {
        "level": "N1",
        "direction": "en_to_ja",
        "source_text": "Please avoid vague replies.",
        "reference_translation": "曖昧な返事は避けてください。",
        "learner_spoken": "曖昧の返事は避けてください。",
        "target_vocab": ["曖昧"],
        "vocab_grades": [("曖昧", "good")],
        "accuracy": 86,
        "naturalness": 76,
        "missing_nuances": ["曖昧 is a na-adjective, so use 曖昧な before a noun."],
        "better_translation": "曖昧な返事は避けてください。",
        "error_category": "grammar",
        "error_pattern": "particle_other",
        "report": {
            "score": 89,
            "fluency": {"speech_rate_mora_s": 7.1, "pause_count": 0, "base_mora_ms": 120},
            "issues": [],
        },
        "next_prompt": {
            "direction": "ja_to_en",
            "source_text": "品質に関しては妥協できません。",
            "reference_translation": "We cannot compromise on quality.",
            "target_vocab": ["妥協"],
        },
    },
]

VOCAB_REVIEW_SCENARIOS: list[dict[str, Any]] = [
    {
        "kind": "correct",
        "prompt_style": "meaning",
        "user_template": "Card shown: {word} ({reading}). Learner answers: \"{meaning}\"",
        "grade": "good",
        "next_style": "produce_ja",
    },
    {
        "kind": "missed",
        "prompt_style": "meaning",
        "user_template": "Card shown: {word}. Learner answers: \"Hmm, I forgot this one. Does it mean something about food?\"",
        "grade": "again",
        "next_style": "meaning",
    },
    {
        "kind": "sentence_good",
        "prompt_style": "use_in_sentence",
        "user_template": "Card shown: {word} ({meaning}). Prompt: use it in a sentence. Learner says: \"{example}\"",
        "grade": "easy",
        "next_style": "use_in_sentence",
    },
    {
        "kind": "hard_and_add_related",
        "prompt_style": "produce_ja",
        "user_template": "Prompt: how do you say '{meaning}' in Japanese? Learner says: \"Um... is it {reading}? Also what's the word for 'cancel'? Can you add that to my deck too?\"",
        "grade": "hard",
        "add_word": {"word": "キャンセル", "reading": "きゃんせる", "meaning": "cancellation", "example": "予約をキャンセルしました。"},
        "next_style": "meaning",
    },
]

CHAT_NO_TOOL_TURNS: list[dict[str, Any]] = [
    {
        "level": "N5",
        "user": "こんにちは！今日はいい天気ですね。",
        "reply": "こんにちは！本当にいい天気ですね。どこか出かけますか？",
        "translation": "Hello! It really is nice weather today. Are you going out somewhere?",
        "corrections": [],
        "tip": "",
    },
    {
        "level": "N5",
        "user": "ホットコーヒーを一つください。",
        "reply": "かしこまりました。ホットコーヒーお一つですね。店内でお召し上がりですか？",
        "translation": "Certainly. One hot coffee. Will you be having it here?",
        "corrections": [],
        "tip": "店内でお召し上がりですか is the standard cafe phrase for 'for here?'.",
    },
    {
        "level": "N4",
        "user": "週末に友達と映画を見に行くつもりです。",
        "reply": "いいですね！何の映画を見るんですか？",
        "translation": "That sounds great! What movie are you going to see?",
        "corrections": [],
        "tip": "",
    },
    {
        "level": "N4",
        "user": "昨日、おいしいラーメンを食べたよ。",
        "reply": "いいなあ！どこのラーメン屋さん？味噌と醤油、どっちにしたの？",
        "translation": "Nice! Which ramen shop? Did you get miso or soy sauce?",
        "corrections": [],
        "tip": "",
    },
    {
        "level": "N3",
        "user": "最近仕事が忙しくて、なかなか休めないんです。",
        "reply": "それは大変ですね。少しでも息抜きできる時間はありますか？",
        "translation": "That sounds rough. Do you have any time at all to take a breather?",
        "corrections": [],
        "tip": "息抜き (いきぬき) is a natural word for taking a breather.",
    },
    {
        "level": "N2",
        "user": "在宅勤務は便利だけど、運動不足になりがちですね。",
        "reply": "本当にそうですよね。意識して散歩でもしないと全然歩かなくなりますよね。",
        "translation": "It really is. If you don't make a point of going for a walk, you end up barely walking at all.",
        "corrections": [],
        "tip": "",
    },
    {
        "level": "N1",
        "user": "今回の企画は少しリスクが高い気がしますが、どう思いますか。",
        "reply": "確かにリスクはありますが、初期段階を小さく試せば十分に抑えられると思います。",
        "translation": "There is certainly some risk, but I think we can keep it well contained if we test the initial phase small.",
        "corrections": [],
        "tip": "",
    },
]

CHAT_TOOL_SCENARIOS: list[dict[str, Any]] = [
    {
        "kind": "lookup_and_add",
        "level": "N4",
        "user": "What does 懐かしい mean, and can you add it to my vocab deck and say an example?",
        "query": "懐かしい",
        "add": {
            "word": "懐かしい",
            "reading": "なつかしい",
            "meaning": "nostalgic; dearly missed",
            "example": "この曲を聞くと懐かしい気持ちになります。",
            "level": "N4",
        },
        "speak": "この曲を聞くと懐かしい気持ちになります。",
        "reply": "懐かしい (なつかしい) means 'nostalgic' or 'bringing back fond memories'. I looked it up, added it to your SRS deck, and queued an audio example: この曲を聞くと懐かしい気持ちになります。",
        "translation": "",
        "tip": "You can use 懐かしい on its own as an exclamation when you see something from your past.",
    },
    {
        "kind": "review_due_word",
        "level": "N5",
        "user": "すみません、駅はどこですか？",
        "vocab_word": "駅",
        "grade": "good",
        "reply": "この道をまっすぐ行くと、左に駅がありますよ。",
        "translation": "If you go straight down this road, the station is on your left.",
        "tip": "Nice job naturally using 駅 from your due vocabulary!",
    },
    {
        "kind": "log_grammar_error",
        "level": "N5",
        "user": "毎日図書館に日本語を勉強します。",
        "pattern": "particle_ni_de",
        "example": "図書館に勉強します",
        "note": "Used に instead of で to mark the location of an action.",
        "reply": "すごいですね！毎日どのくらい勉強しますか？",
        "translation": "That's great! How long do you study every day?",
        "corrections": [
            {
                "you_said": "図書館に",
                "better": "図書館で",
                "why": "Use で (not に) to mark the place where an action takes place.",
            }
        ],
        "tip": "Remember: で marks the stage where an action happens; に marks existence or destination.",
    },
    {
        "kind": "start_pron_drill",
        "level": "N5",
        "user": "Can we do a quick pronunciation drill on small っ?",
        "drill_args": {
            "type": "pronunciation",
            "targets": ["ちょっと待ってください。", "がっこうへ行きます。", "ゆっくり話してください。"],
            "reps": 3,
            "focus": "Hold the silent stop for one full mora on small っ.",
        },
        "reply": "Let's do it! I've started a 3-phrase pronunciation drill focused on small っ (sokuon). Listen to the first phrase and hold the stop for one full beat.",
        "translation": "",
        "tip": "Think of small っ as a silent musical rest taking one full beat.",
    },
    {
        "kind": "start_scenario",
        "level": "N5",
        "user": "Let's roleplay ordering at a cafe!",
        "scenario_query": "cafe",
        "reply": "いらっしゃいませ！ご注文はお決まりですか？",
        "translation": "Welcome! Have you decided on your order?",
        "tip": "You can order with 「〜を一つください」.",
    },
    {
        "kind": "resolve_weak_spot",
        "level": "N4",
        "user": "昨日は図書館で本を読んで、カフェでコーヒーを飲みました。",
        "pattern": "particle_ni_de",
        "reply": "素敵な一日でしたね！どんな本を読んだんですか？",
        "translation": "That sounds like a lovely day! What kind of book did you read?",
        "tip": "You nailed で for both action locations — marking particle_ni_de as resolved!",
    },
    {
        "kind": "set_level",
        "level": "N4",
        "user": "I just passed JLPT N4! Can you bump my level up to N3?",
        "new_level": "N3",
        "reply": "Congratulations on passing N4! I've updated your level to N3 and will weave more N3 grammar and vocabulary into our practice.",
        "translation": "",
        "tip": "At N3, focus on natural connectors like ので, ことにする, and 〜てしまう.",
    },
]


# ---------------------------------------------------------------------------
# Helpers: scenarios & temporary DB seeding
# ---------------------------------------------------------------------------

def load_scenarios() -> list[dict[str, Any]]:
    """Return scenarios from train/scenarios.py with sequential integer IDs."""
    return [{"id": i + 1, **s} for i, s in enumerate(SCENARIOS)]


def seed_temp_db(
    db: KotobaDB,
    rng: random.Random,
    level: str,
    required_vocab: list[dict[str, Any]] | None = None,
    required_errors: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Seed a fresh temporary KotobaDB with realistic level, SRS vocab, and 1-4 weak spots."""
    db.set_level(level)

    # Pick 8-12 vocab items biased toward the learner's level
    same_level = [v for v in VOCAB_POOL if v["level"] == level]
    other_level = [v for v in VOCAB_POOL if v["level"] != level]
    rng.shuffle(same_level)
    rng.shuffle(other_level)
    chosen: list[dict[str, Any]] = []
    seen_words: set[str] = set()

    for v in (required_vocab or []):
        if v["word"] not in seen_words:
            chosen.append(v)
            seen_words.add(v["word"])
    for v in same_level[:5] + other_level[:6]:
        if v["word"] not in seen_words and len(chosen) < 10:
            chosen.append(v)
            seen_words.add(v["word"])

    for idx, v in enumerate(chosen):
        db.upsert_vocab(
            word=v["word"],
            reading=v.get("reading", ""),
            romaji=v.get("romaji", ""),
            meaning=v.get("meaning", ""),
            example=v.get("example", ""),
            level=v.get("level", level),
            tags=list(v.get("tags") or []),
        )
        # Leave most cards due/new, review a couple so SRS states are varied
        if idx >= max(4, len(chosen) - 3) and v not in (required_vocab or []):
            db.review_vocab(v["word"], rng.choice(["good", "easy"]))

    # Seed 1-4 active weak spots from ALL_ERROR_PATTERNS
    n_errors = rng.randint(1, 4)
    seeded_patterns: set[str] = set()
    if required_errors:
        for cat, pat in required_errors:
            if pat in ALL_ERROR_PATTERNS and pat not in seeded_patterns:
                ex, note = ERROR_SEED_EXAMPLES.get(pat, ("", "Recurring error."))
                db.log_error(category=cat, pattern=pat, severity=rng.choice(["low", "medium", "high"]), example=ex, note=note)
                seeded_patterns.add(pat)

    candidates = [p for p in ALL_ERROR_PATTERNS if p not in seeded_patterns]
    rng.shuffle(candidates)
    for pat in candidates:
        if len(seeded_patterns) >= n_errors:
            break
        cat = "pronunciation" if pat in PRONUNCIATION_PATTERNS else "grammar"
        ex, note = ERROR_SEED_EXAMPLES.get(pat, ("", "Recurring error."))
        sev = rng.choice(["low", "medium", "high"])
        reps = rng.randint(1, 3)
        for _ in range(reps):
            db.log_error(category=cat, pattern=pat, severity=sev, example=ex, note=note)
        seeded_patterns.add(pat)

    return {
        "level": level,
        "weak_spots": db.list_errors(include_resolved=False),
        "due_vocab": db.list_vocab(status="due", limit=8),
    }


# ---------------------------------------------------------------------------
# Episode specification & builder
# ---------------------------------------------------------------------------

@dataclass
class EpisodeSpec:
    id: str
    mode: str
    level: str
    expect_no_tool: bool
    system_prompt: str
    user_prompt: str
    teacher_hint: str = ""
    required_vocab: list[dict[str, Any]] = field(default_factory=list)
    required_errors: list[tuple[str, str]] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)


def _find_vocab_entry(word: str) -> dict[str, Any]:
    for v in VOCAB_POOL:
        if v["word"] == word:
            return v
    return {"word": word, "reading": "", "romaji": "", "meaning": "", "example": "", "level": "N5"}


def build_episode(
    index: int,
    mode: str,
    rng: random.Random,
    no_tool_ratio: float = 0.35,
    scenarios: list[dict[str, Any]] | None = None,
) -> EpisodeSpec:
    """Create a deterministic episode specification for any of the 5 modes."""
    scenarios = scenarios or load_scenarios()

    if mode == "chat":
        is_no_tool = rng.random() < no_tool_ratio
        if is_no_tool:
            turn = rng.choice(CHAT_NO_TOOL_TURNS)
            level = turn["level"]
            use_roleplay = rng.random() < 0.6
            scen = None
            if use_roleplay:
                matching = [s for s in scenarios if s["level"] == level] or scenarios
                scen = rng.choice(matching)
            sys_prompt = SYSTEM_PROMPT
            if scen:
                sys_prompt += scenario_note(scen["title_ja"], scen["tutor_role"], level, scen["register"], scen["goal"])
            return EpisodeSpec(
                id=f"tool_{index:05d}_chat_notool_{level.lower()}",
                mode="chat",
                level=level,
                expect_no_tool=True,
                system_prompt=sys_prompt,
                user_prompt=turn["user"],
                teacher_hint=(
                    "The learner's message is natural and needs no tool calls. "
                    "Do NOT call any tools; reply directly with the compact JSON object."
                ),
                meta={"kind": "no_tool", "turn": turn, "scenario": scen},
            )

        spec = rng.choice(CHAT_TOOL_SCENARIOS)
        level = spec["level"]
        req_vocab: list[dict[str, Any]] = []
        req_errors: list[tuple[str, str]] = []
        if spec["kind"] == "review_due_word":
            req_vocab.append(_find_vocab_entry(spec["vocab_word"]))
        elif spec["kind"] == "resolve_weak_spot":
            req_errors.append(("grammar", spec["pattern"]))

        sys_prompt = SYSTEM_PROMPT
        if spec["kind"] in ("review_due_word", "log_grammar_error"):
            matching = [s for s in scenarios if s["level"] == level] or scenarios
            scen = rng.choice(matching)
            sys_prompt += scenario_note(scen["title_ja"], scen["tutor_role"], level, scen["register"], scen["goal"])

        return EpisodeSpec(
            id=f"tool_{index:05d}_chat_{spec['kind']}_{level.lower()}",
            mode="chat",
            level=level,
            expect_no_tool=False,
            system_prompt=sys_prompt,
            user_prompt=spec["user"],
            teacher_hint="Use the appropriate Kotoba tools before giving your final compact JSON reply.",
            required_vocab=req_vocab,
            required_errors=req_errors,
            meta=spec,
        )

    if mode == "pronunciation":
        case = rng.choice(PRONUNCIATION_CASES)
        level = case["level"]
        req_errors = [("pronunciation", case["pattern"])] if case["pattern"] else []
        user_msg = pronunciation_prompt(case["target"], case["heard"], case["report"])
        return EpisodeSpec(
            id=f"tool_{index:05d}_pron_{case['action']}_{level.lower()}",
            mode="pronunciation",
            level=level,
            expect_no_tool=False,
            system_prompt=SYSTEM_PROMPT,
            user_prompt=user_msg,
            teacher_hint=(
                "Use pronunciation drill tools (`log_error`, `repeat_drill_item`, `advance_drill_item`, or `end_drill`) "
                "grounded strictly in the analyzer report, then reply with compact JSON."
            ),
            required_errors=req_errors,
            meta=case,
        )

    if mode == "reading":
        case = rng.choice(READING_CASES)
        level = case["level"]
        if case["kind"] == "evaluate":
            req_vocab = [_find_vocab_entry(w) for w in case["target_vocab"]]
            user_msg = reading_prompt(
                case["title"],
                case["passage"],
                case["heard"],
                case["report"],
                target_vocab=case["target_vocab"],
            )
            hint = (
                "Call `highlight_reading_segment`, `log_error`, and `record_vocab_review` as appropriate "
                "based on the report, then give concise coaching in compact JSON."
            )
        else:
            req_vocab = [_find_vocab_entry(w) for w in case["new_passage"]["target_vocab"]]
            user_msg = case["user_request"]
            hint = "Call `generate_reading_passage` with a tailored passage, then reply in compact JSON."
        return EpisodeSpec(
            id=f"tool_{index:05d}_reading_{case['kind']}_{level.lower()}",
            mode="reading",
            level=level,
            expect_no_tool=False,
            system_prompt=SYSTEM_PROMPT,
            user_prompt=user_msg,
            teacher_hint=hint,
            required_vocab=req_vocab,
            meta=case,
        )

    if mode == "translation":
        case = rng.choice(TRANSLATION_CASES)
        level = case["level"]
        req_vocab = [_find_vocab_entry(w) for w in case["target_vocab"]]
        user_msg = translation_prompt(
            direction=case["direction"],
            source_text=case["source_text"],
            reference_translation=case["reference_translation"],
            learner_spoken=case["learner_spoken"],
            report=case["report"],
            target_vocab=case["target_vocab"],
        )
        return EpisodeSpec(
            id=f"tool_{index:05d}_trans_{case['direction']}_{level.lower()}",
            mode="translation",
            level=level,
            expect_no_tool=False,
            system_prompt=SYSTEM_PROMPT,
            user_prompt=user_msg,
            teacher_hint=(
                "Call `grade_translation`, `record_vocab_review`, `log_error` (if there is a concrete error), "
                "and `next_translation_prompt`, then give concise English coaching in compact JSON."
            ),
            required_vocab=req_vocab,
            meta=case,
        )

    if mode == "vocab_review":
        level = rng.choice(VALID_LEVELS)
        level_pool = [v for v in VOCAB_POOL if v["level"] == level] or VOCAB_POOL
        primary = rng.choice(level_pool)
        others = [v for v in level_pool if v["word"] != primary["word"]] or [v for v in VOCAB_POOL if v["word"] != primary["word"]]
        nxt = rng.choice(others)
        scen = rng.choice(VOCAB_REVIEW_SCENARIOS)
        user_msg = scen["user_template"].format(
            word=primary["word"],
            reading=primary["reading"],
            meaning=primary["meaning"],
            example=primary["example"],
        )
        return EpisodeSpec(
            id=f"tool_{index:05d}_vocab_{scen['kind']}_{level.lower()}",
            mode="vocab_review",
            level=level,
            expect_no_tool=False,
            system_prompt=SYSTEM_PROMPT,
            user_prompt=user_msg,
            teacher_hint=(
                "Call `record_vocab_review` for the reviewed word, `add_vocab` if the learner requested a new word, "
                "and `next_vocab_card` for the next due card, then reply in compact JSON."
            ),
            required_vocab=[primary, nxt],
            meta={"scenario": scen, "primary": primary, "next_card": nxt},
        )

    raise ValueError(f"Unsupported mode: {mode!r}")


# ---------------------------------------------------------------------------
# Teacher clients (OpenAI-compatible async + deterministic offline mock)
# ---------------------------------------------------------------------------

class OpenAITeacherClient:
    """Async OpenAI-compatible chat completions client with retries."""

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "",
        temperature: float = 0.6,
        max_tokens: int = 900,
        timeout: float = 120.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10.0))

    async def aclose(self) -> None:
        await self._client.aclose()

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        episode: EpisodeSpec,
        round_idx: int,
    ) -> dict[str, Any]:
        # Inject teacher-only guidance into the transient request without polluting saved messages
        req_messages = list(messages)
        if episode.teacher_hint and round_idx == 0:
            req_messages[0] = {
                "role": "system",
                "content": req_messages[0]["content"] + f"\n\n[Generation instruction: {episode.teacher_hint}]",
            }

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": req_messages,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "none" if episode.expect_no_tool else "auto"

        last_err: Exception | None = None
        for attempt in range(3):
            try:
                r = await self._client.post(
                    f"{self.base_url}/chat/completions",
                    json=payload,
                    headers=self._headers(),
                )
                if r.status_code in (429, 500, 502, 503, 504):
                    await asyncio.sleep(1.5 * (attempt + 1))
                    continue
                r.raise_for_status()
                data = r.json()
                return data["choices"][0]["message"]
            except Exception as e:  # noqa: BLE001
                last_err = e
                await asyncio.sleep(1.0 * (attempt + 1))
        raise RuntimeError(f"Teacher API failed after retries: {last_err}")


class MockTeacherClient:
    """Deterministic offline teacher for --dry-run testing of the full harness."""

    async def aclose(self) -> None:
        return None

    @staticmethod
    def _tc(call_id: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": call_id,
            "type": "function",
            "function": {
                "name": name,
                "arguments": json.dumps(args, ensure_ascii=False),
            },
        }

    @staticmethod
    def _reply(reply: str, translation: str = "", corrections: list[dict] | None = None, tip: str = "") -> dict[str, Any]:
        return {
            "role": "assistant",
            "content": json.dumps(
                {
                    "reply": reply,
                    "translation": translation,
                    "corrections": corrections or [],
                    "tip": tip,
                },
                ensure_ascii=False,
            ),
        }

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        episode: EpisodeSpec,
        round_idx: int,
    ) -> dict[str, Any]:
        mode = episode.mode
        meta = episode.meta

        # ---- CHAT ----
        if mode == "chat":
            if episode.expect_no_tool:
                t = meta["turn"]
                return self._reply(t["reply"], t["translation"], t["corrections"], t["tip"])

            kind = meta["kind"]
            if kind == "lookup_and_add":
                if round_idx == 0:
                    return {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [self._tc("call_1", "lookup_word", {"query": meta["query"]})],
                    }
                if round_idx == 1:
                    return {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            self._tc("call_2", "add_vocab", meta["add"]),
                            self._tc("call_3", "speak_example", {"text": meta["speak"], "speed": 0.9}),
                        ],
                    }
                return self._reply(meta["reply"], meta["translation"], [], meta["tip"])

            if kind == "review_due_word":
                if round_idx == 0:
                    return {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            self._tc(
                                "call_1",
                                "record_vocab_review",
                                {"word": meta["vocab_word"], "grade": meta["grade"], "context": "Used naturally in chat."},
                            )
                        ],
                    }
                return self._reply(meta["reply"], meta["translation"], [], meta["tip"])

            if kind == "log_grammar_error":
                if round_idx == 0:
                    return {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            self._tc(
                                "call_1",
                                "log_error",
                                {
                                    "category": "grammar",
                                    "pattern": meta["pattern"],
                                    "severity": "medium",
                                    "example": meta["example"],
                                    "note": meta["note"],
                                },
                            )
                        ],
                    }
                return self._reply(meta["reply"], meta["translation"], meta["corrections"], meta["tip"])

            if kind == "start_pron_drill":
                if round_idx == 0:
                    return {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [self._tc("call_1", "start_drill", meta["drill_args"])],
                    }
                return self._reply(meta["reply"], meta["translation"], [], meta["tip"])

            if kind == "start_scenario":
                if round_idx == 0:
                    return {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [self._tc("call_1", "search_scenarios", {"query": meta["scenario_query"]})],
                    }
                if round_idx == 1:
                    return {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [self._tc("call_2", "start_scenario", {"title": meta["scenario_query"]})],
                    }
                return self._reply(meta["reply"], meta["translation"], [], meta["tip"])

            if kind == "resolve_weak_spot":
                if round_idx == 0:
                    return {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            self._tc(
                                "call_1",
                                "resolve_error",
                                {"pattern": meta["pattern"], "note": "Used で accurately twice in one sentence."},
                            )
                        ],
                    }
                return self._reply(meta["reply"], meta["translation"], [], meta["tip"])

            if kind == "set_level":
                if round_idx == 0:
                    return {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [self._tc("call_1", "set_level", {"level": meta["new_level"]})],
                    }
                return self._reply(meta["reply"], meta["translation"], [], meta["tip"])

        # ---- PRONUNCIATION ----
        if mode == "pronunciation":
            if round_idx == 0:
                calls: list[dict[str, Any]] = []
                if meta["pattern"]:
                    calls.append(
                        self._tc(
                            "call_1",
                            "log_error",
                            {
                                "category": "pronunciation",
                                "pattern": meta["pattern"],
                                "severity": meta["severity"],
                                "example": meta["target"],
                                "note": meta["report"]["issues"][0]["hint"],
                            },
                        )
                    )
                act = meta["action"]
                cid = f"call_{len(calls) + 1}"
                if act == "repeat":
                    calls.append(self._tc(cid, "repeat_drill_item", {"slow_speed": 0.8, "cue": meta["cue"]}))
                elif act == "advance":
                    calls.append(
                        self._tc(
                            cid,
                            "advance_drill_item",
                            {"next_target": meta["next_target"], "focus_hint": meta["cue"]},
                        )
                    )
                else:
                    calls.append(
                        self._tc(cid, "end_drill", {"summary": "Great accuracy and steady mora timing — drill complete."})
                    )
                return {"role": "assistant", "content": "", "tool_calls": calls}

            if meta["action"] == "repeat":
                issue_hint = meta["report"]["issues"][0]["hint"]
                return self._reply(
                    f"Good effort (score {meta['report']['score']}). {issue_hint} {meta['cue']} Try it once more slowly.",
                    tip=meta["cue"],
                )
            if meta["action"] == "advance":
                return self._reply(
                    f"Excellent clarity (score {meta['report']['score']})! Your mora timing was steady at "
                    f"{meta['report']['fluency']['speech_rate_mora_s']} morae/sec. Moving on to 「{meta['next_target']}」.",
                    tip="Keep the same relaxed, even mora pace.",
                )
            return self._reply(
                f"Superb work (score {meta['report']['score']})! Your pacing and articulation were spot-on, so we're wrapping up this drill.",
                tip="Carry this steady rhythm into free conversation.",
            )

        # ---- READING ----
        if mode == "reading":
            if meta["kind"] == "generate":
                if round_idx == 0:
                    return {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [self._tc("call_1", "generate_reading_passage", meta["new_passage"])],
                    }
                return self._reply(
                    f"I've loaded a new passage titled 「{meta['new_passage']['title']}」 featuring your target vocab. Read it aloud at a comfortable pace!",
                    tip=meta["new_passage"]["focus"],
                )

            if round_idx == 0:
                calls = [
                    self._tc(
                        "call_1",
                        "highlight_reading_segment",
                        {"segment": meta["highlight_segment"], "issue": meta["issue"], "cue": meta["cue"]},
                    ),
                    self._tc(
                        "call_2",
                        "log_error",
                        {
                            "category": "pronunciation",
                            "pattern": meta["pattern"],
                            "severity": "medium",
                            "example": meta["highlight_segment"],
                            "note": meta["issue"],
                        },
                    ),
                ]
                for i, (w, g) in enumerate(meta["vocab_grades"], start=3):
                    calls.append(
                        self._tc(f"call_{i}", "record_vocab_review", {"word": w, "grade": g, "context": "Read accurately in passage."})
                    )
                return {"role": "assistant", "content": "", "tool_calls": calls}

            return self._reply(
                f"Nice fluency overall (score {meta['report']['score']}) and solid reading of your target vocab. "
                f"Let's re-read 「{meta['highlight_segment']}」: {meta['issue']} {meta['cue']}",
                tip=meta["cue"],
            )

        # ---- TRANSLATION ----
        if mode == "translation":
            if round_idx == 0:
                calls = [
                    self._tc(
                        "call_1",
                        "grade_translation",
                        {
                            "accuracy": meta["accuracy"],
                            "naturalness": meta["naturalness"],
                            "missing_nuances": meta["missing_nuances"],
                            "better_translation": meta["better_translation"],
                        },
                    )
                ]
                for w, g in meta["vocab_grades"]:
                    calls.append(
                        self._tc(
                            f"call_{len(calls) + 1}",
                            "record_vocab_review",
                            {"word": w, "grade": g, "context": f"Live translator ({meta['direction']})."},
                        )
                    )
                if meta["error_pattern"]:
                    calls.append(
                        self._tc(
                            f"call_{len(calls) + 1}",
                            "log_error",
                            {
                                "category": meta["error_category"],
                                "pattern": meta["error_pattern"],
                                "severity": "medium",
                                "example": meta["learner_spoken"],
                                "note": meta["missing_nuances"][0] if meta["missing_nuances"] else "Translation grammar error.",
                            },
                        )
                    )
                calls.append(self._tc(f"call_{len(calls) + 1}", "next_translation_prompt", meta["next_prompt"]))
                return {"role": "assistant", "content": "", "tool_calls": calls}

            nuance = f" Note: {meta['missing_nuances'][0]}" if meta["missing_nuances"] else ""
            return self._reply(
                f"Accuracy {meta['accuracy']}/100, naturalness {meta['naturalness']}/100.{nuance} "
                f"A natural phrasing is: {meta['better_translation']}. Ready for the next prompt!",
                tip=meta["missing_nuances"][0] if meta["missing_nuances"] else "Great natural phrasing — keep it up!",
            )

        # ---- VOCAB_REVIEW ----
        if mode == "vocab_review":
            scen = meta["scenario"]
            primary = meta["primary"]
            nxt = meta["next_card"]
            if round_idx == 0:
                calls = [
                    self._tc(
                        "call_1",
                        "record_vocab_review",
                        {
                            "word": primary["word"],
                            "grade": scen["grade"],
                            "context": f"Vocab review ({scen['prompt_style']}).",
                        },
                    )
                ]
                if scen["kind"] == "hard_and_add_related":
                    calls.append(self._tc("call_2", "add_vocab", {**scen["add_word"], "level": episode.level}))
                calls.append(
                    self._tc(
                        f"call_{len(calls) + 1}",
                        "next_vocab_card",
                        {"word": nxt["word"], "prompt_style": scen["next_style"]},
                    )
                )
                return {"role": "assistant", "content": "", "tool_calls": calls}

            if scen["grade"] == "again":
                return self._reply(
                    f"No worries! {primary['word']} ({primary['reading']}) means '{primary['meaning']}'. "
                    f"Example: {primary['example']}. Let's try the next card: {nxt['word']}.",
                    tip=f"Link {primary['word']} to its example sentence to make it stick.",
                )
            extra = " I also added キャンセル to your deck." if scen["kind"] == "hard_and_add_related" else ""
            return self._reply(
                f"Nice recall on {primary['word']} ({primary['meaning']})!{extra} Next up: {nxt['word']}.",
                tip="Say the word aloud once when you answer to reinforce pronunciation.",
            )

        return self._reply("Let's keep practicing!")


# ---------------------------------------------------------------------------
# Strict Auto-Validation
# ---------------------------------------------------------------------------

def _check_json_type(val: Any, schema_type: str) -> bool:
    if schema_type == "string":
        return isinstance(val, str)
    if schema_type == "integer":
        return isinstance(val, int) and not isinstance(val, bool)
    if schema_type == "number":
        return isinstance(val, (int, float)) and not isinstance(val, bool)
    if schema_type == "boolean":
        return isinstance(val, bool)
    if schema_type == "array":
        return isinstance(val, list)
    if schema_type == "object":
        return isinstance(val, dict)
    return True


def _validate_tool_args(fn_name: str, args: dict[str, Any], tool_schema: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    params = tool_schema.get("function", {}).get("parameters", {})
    props: dict[str, Any] = params.get("properties", {})
    required: list[str] = params.get("required", [])

    for req in required:
        if req not in args or args[req] is None:
            errors.append(f"{fn_name}: missing required field '{req}'")
        elif isinstance(args[req], str) and not args[req].strip():
            errors.append(f"{fn_name}: required string field '{req}' is empty")

    for k, v in args.items():
        if k not in props:
            continue
        p = props[k]
        ptype = p.get("type")
        if ptype and not _check_json_type(v, ptype):
            errors.append(f"{fn_name}.{k}: expected type {ptype}, got {type(v).__name__}")
            continue
        if "enum" in p and v not in p["enum"]:
            errors.append(f"{fn_name}.{k}: value {v!r} not in enum {p['enum']}")
        if ptype in ("integer", "number"):
            if "minimum" in p and v < p["minimum"]:
                errors.append(f"{fn_name}.{k}: value {v} < minimum {p['minimum']}")
            if "maximum" in p and v > p["maximum"]:
                errors.append(f"{fn_name}.{k}: value {v} > maximum {p['maximum']}")
        if ptype == "array" and isinstance(v, list) and "items" in p:
            item_type = p["items"].get("type")
            if item_type:
                for idx, item in enumerate(v):
                    if not _check_json_type(item, item_type):
                        errors.append(f"{fn_name}.{k}[{idx}]: expected {item_type}, got {type(item).__name__}")

    # Explicit guard on canonical error pattern IDs
    if fn_name in ("log_error", "resolve_error"):
        pat = args.get("pattern")
        if pat not in ALL_ERROR_PATTERNS:
            errors.append(f"{fn_name}.pattern: {pat!r} not in ALL_ERROR_PATTERNS")

    return errors


def validate_trajectory(
    record: dict[str, Any],
    expected_tool_outputs: dict[str, str] | None = None,
) -> tuple[bool, list[str]]:
    """Strictly validate a generated OpenAI chat-template tool trajectory.

    Returns (is_valid, list_of_error_messages).
    """
    errors: list[str] = []

    for key in ("id", "mode", "level", "has_tool_calls", "tools", "messages"):
        if key not in record:
            errors.append(f"Missing top-level key: {key}")
    if errors:
        return False, errors

    mode = record["mode"]
    level = record["level"]
    if mode not in VALID_MODES:
        errors.append(f"Invalid mode: {mode!r}")
    if level not in VALID_LEVELS:
        errors.append(f"Invalid level: {level!r}")

    expected_tools = tools_for_mode(mode) if mode in VALID_MODES else []
    tools_by_name = {t["function"]["name"]: t for t in expected_tools}

    if not isinstance(record["tools"], list) or len(record["tools"]) != len(expected_tools):
        errors.append("record['tools'] does not match tools_for_mode(mode)")
    else:
        rec_names = [t.get("function", {}).get("name") for t in record["tools"] if isinstance(t, dict)]
        exp_names = [t["function"]["name"] for t in expected_tools]
        if rec_names != exp_names:
            errors.append("record['tools'] names do not match tools_for_mode(mode)")

    messages = record["messages"]
    if not isinstance(messages, list) or len(messages) < 3:
        errors.append("messages must be a list with at least system, user, and assistant messages")
        return False, errors

    if messages[0].get("role") != "system":
        errors.append("messages[0] must have role 'system'")
    if not any(m.get("role") == "user" for m in messages):
        errors.append("messages must contain at least one 'user' message")
    if messages[-1].get("role") != "assistant" or messages[-1].get("tool_calls"):
        errors.append("Final message must be an assistant reply without tool_calls")

    # Walk messages and verify every tool call & authentic tool response
    found_tool_calls = False
    used_mode_action = False
    pending_tool_ids: list[str] = []
    seen_tool_ids: set[str] = set()

    for idx, msg in enumerate(messages):
        role = msg.get("role")
        if role == "assistant" and msg.get("tool_calls"):
            if pending_tool_ids:
                errors.append(f"messages[{idx}]: previous tool_calls {pending_tool_ids} were never answered")
            tcs = msg["tool_calls"]
            if not isinstance(tcs, list) or not tcs:
                errors.append(f"messages[{idx}]: tool_calls must be a non-empty list")
                continue
            found_tool_calls = True
            for tc in tcs:
                tc_id = tc.get("id")
                if not isinstance(tc_id, str) or not tc_id.strip():
                    errors.append(f"messages[{idx}]: tool_call missing valid id")
                    continue
                if tc.get("type") != "function":
                    errors.append(f"messages[{idx}]: tool_call {tc_id} type must be 'function'")
                fn = tc.get("function") or {}
                fn_name = fn.get("name")
                if fn_name not in tools_by_name:
                    errors.append(f"messages[{idx}]: tool '{fn_name}' is not allowed in mode '{mode}'")
                else:
                    if fn_name in MODE_ACTION_TOOLS:
                        used_mode_action = True
                    raw_args = fn.get("arguments")
                    if not isinstance(raw_args, str):
                        errors.append(f"messages[{idx}]: tool '{fn_name}' arguments must be a JSON string")
                    else:
                        try:
                            parsed_args = json.loads(raw_args)
                        except Exception as e:
                            errors.append(f"messages[{idx}]: tool '{fn_name}' invalid JSON arguments: {e}")
                            parsed_args = None
                        if not isinstance(parsed_args, dict):
                            errors.append(f"messages[{idx}]: tool '{fn_name}' arguments must decode to a JSON object")
                        else:
                            errors.extend(_validate_tool_args(fn_name, parsed_args, tools_by_name[fn_name]))
                pending_tool_ids.append(tc_id)
                seen_tool_ids.add(tc_id)

        elif role == "tool":
            tc_id = msg.get("tool_call_id")
            if not tc_id or tc_id not in pending_tool_ids:
                errors.append(f"messages[{idx}]: unexpected tool message for tool_call_id={tc_id!r}")
            else:
                pending_tool_ids.remove(tc_id)
            content = msg.get("content")
            if not isinstance(content, str):
                errors.append(f"messages[{idx}]: tool message content must be a JSON string")
            else:
                try:
                    parsed_out = json.loads(content)
                except Exception as e:
                    errors.append(f"messages[{idx}]: tool message content is not valid JSON: {e}")
                    parsed_out = None
                if not isinstance(parsed_out, dict) or "ok" not in parsed_out or not isinstance(parsed_out["ok"], bool):
                    errors.append(f"messages[{idx}]: tool message output must be a ToolExecutor JSON dict with boolean 'ok'")
                if expected_tool_outputs is not None and tc_id in expected_tool_outputs:
                    if content != expected_tool_outputs[tc_id]:
                        errors.append(f"messages[{idx}]: tool output for {tc_id} does not match authentic ToolExecutor output")

        elif pending_tool_ids:
            errors.append(f"messages[{idx}]: role '{role}' appeared while tool_calls {pending_tool_ids} were unanswered")

    if pending_tool_ids:
        errors.append(f"Unanswered tool_calls at end of trajectory: {pending_tool_ids}")

    if bool(record["has_tool_calls"]) != found_tool_calls:
        errors.append(f"has_tool_calls={record['has_tool_calls']} disagrees with observed tool_calls={found_tool_calls}")

    # Validate final assistant JSON contract
    final_content = messages[-1].get("content", "")
    if not isinstance(final_content, str):
        errors.append("Final assistant content must be a string")
        return False, errors

    try:
        final_obj = json.loads(final_content)
    except Exception as e:
        errors.append(f"Final assistant content is not valid JSON: {e}")
        return False, errors

    if not isinstance(final_obj, dict):
        errors.append("Final assistant JSON must be an object")
        return False, errors

    for req_key in ("reply", "translation", "corrections", "tip"):
        if req_key not in final_obj:
            errors.append(f"Final assistant JSON missing key '{req_key}'")

    reply = final_obj.get("reply")
    translation = final_obj.get("translation")
    corrections = final_obj.get("corrections")
    tip = final_obj.get("tip")

    if not isinstance(reply, str):
        errors.append("Final JSON 'reply' must be a string")
    elif not reply.strip() and not used_mode_action:
        errors.append("Final JSON 'reply' is empty and no explicit mode action tool was called")

    if not isinstance(translation, str):
        errors.append("Final JSON 'translation' must be a string")
    if not isinstance(tip, str):
        errors.append("Final JSON 'tip' must be a string")

    if not isinstance(corrections, list):
        errors.append("Final JSON 'corrections' must be a list")
    else:
        for ci, c in enumerate(corrections):
            if not isinstance(c, dict):
                errors.append(f"Final JSON corrections[{ci}] must be an object")
                continue
            for ck in ("you_said", "better", "why"):
                if ck not in c or not isinstance(c[ck], str):
                    errors.append(f"Final JSON corrections[{ci}].{ck} must be a string")
            if isinstance(c.get("you_said"), str) and isinstance(c.get("better"), str):
                if c["you_said"].strip() == c["better"].strip():
                    errors.append(f"Final JSON corrections[{ci}]: you_said equals better")
                if not c["better"].strip() or not str(c.get("why", "")).strip():
                    errors.append(f"Final JSON corrections[{ci}]: better and why must be non-empty")

    return len(errors) == 0, errors


# ---------------------------------------------------------------------------
# Single-trajectory execution against the real Kotoba runtime harness
# ---------------------------------------------------------------------------

def _normalize_final_json(raw: str) -> str:
    """If the teacher wrapped JSON in markdown fences, extract and re-serialize cleanly."""
    obj = extract_json(raw)
    if isinstance(obj, dict) and all(k in obj for k in ("reply", "translation", "corrections", "tip")):
        return json.dumps(obj, ensure_ascii=False)
    return (raw or "").strip()


async def generate_trajectory(
    episode: EpisodeSpec,
    teacher: OpenAITeacherClient | MockTeacherClient,
    rng: random.Random,
    scenarios: list[dict[str, Any]],
    max_tool_rounds: int = 5,
) -> tuple[dict[str, Any], list[str]]:
    """Run one episode against a real temporary KotobaDB + JapaneseDictionary + ToolExecutor."""
    with tempfile.TemporaryDirectory(prefix="kotoba_gen_") as tmpdir:
        db = KotobaDB(Path(tmpdir) / "kotoba.db")
        try:
            profile = seed_temp_db(
                db=db,
                rng=rng,
                level=episode.level,
                required_vocab=episode.required_vocab,
                required_errors=episode.required_errors,
            )
            dictionary = JapaneseDictionary(db)
            executor = ToolExecutor(
                db=db,
                dictionary=dictionary,
                scenarios_fn=lambda: scenarios,
            )
            tools = tools_for_mode(episode.mode)
            ctx = ToolRunContext(mode=episode.mode)

            system_full = episode.system_prompt + learner_context_note(
                level=profile["level"],
                weak_spots=profile["weak_spots"],
                due_vocab=profile["due_vocab"],
                active_mode=episode.mode,
            )

            messages: list[dict[str, Any]] = [
                {"role": "system", "content": system_full},
                {"role": "user", "content": episode.user_prompt},
            ]

            expected_tool_outputs: dict[str, str] = {}
            has_tool_calls = False
            call_counter = 0

            for round_idx in range(max_tool_rounds):
                msg = await teacher.complete(messages, tools, episode, round_idx)
                raw_tool_calls = msg.get("tool_calls") or []
                if not raw_tool_calls:
                    final_text = _normalize_final_json(msg.get("content") or "")
                    messages.append({"role": "assistant", "content": final_text})
                    break

                has_tool_calls = True
                normalized_calls: list[dict[str, Any]] = []
                tool_results_msgs: list[dict[str, Any]] = []

                for tc in raw_tool_calls:
                    call_counter += 1
                    tc_id = str(tc.get("id") or f"call_{call_counter}")
                    fn = tc.get("function") or {}
                    fn_name = str(fn.get("name") or "")
                    fn_args_raw = fn.get("arguments")
                    if isinstance(fn_args_raw, dict):
                        fn_args_str = json.dumps(fn_args_raw, ensure_ascii=False)
                    else:
                        fn_args_str = str(fn_args_raw if fn_args_raw is not None else "{}")

                    normalized_calls.append({
                        "id": tc_id,
                        "type": "function",
                        "function": {"name": fn_name, "arguments": fn_args_str},
                    })

                    # Execute on the real runtime ToolExecutor
                    result = executor.execute(fn_name, fn_args_str, ctx)
                    result_json = json.dumps(result, ensure_ascii=False)
                    expected_tool_outputs[tc_id] = result_json
                    tool_results_msgs.append({
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "name": fn_name,
                        "content": result_json,
                    })

                messages.append({
                    "role": "assistant",
                    "content": msg.get("content") or "",
                    "tool_calls": normalized_calls,
                })
                messages.extend(tool_results_msgs)
            else:
                # Reached max_tool_rounds without a final reply: request one last reply without tools
                msg = await teacher.complete(messages, [], episode, max_tool_rounds)
                final_text = _normalize_final_json(msg.get("content") or "")
                messages.append({"role": "assistant", "content": final_text})

            record = {
                "id": episode.id,
                "mode": episode.mode,
                "level": episode.level,
                "has_tool_calls": has_tool_calls,
                "tools": tools,
                "messages": messages,
            }
            ok, errs = validate_trajectory(record, expected_tool_outputs=expected_tool_outputs)
            return record, ([] if ok else errs)
        finally:
            db.close()


# ---------------------------------------------------------------------------
# Concurrent dataset generation & CLI
# ---------------------------------------------------------------------------

def parse_modes(raw: str | list[str] | None) -> list[str]:
    if not raw:
        return list(VALID_MODES)
    if isinstance(raw, list):
        parts = [p.strip().lower() for item in raw for p in item.split(",") if p.strip()]
    else:
        parts = [p.strip().lower() for p in raw.split(",") if p.strip()]
    invalid = [m for m in parts if m not in VALID_MODES]
    if invalid:
        raise ValueError(f"Unknown mode(s): {invalid}. Valid modes: {list(VALID_MODES)}")
    return parts or list(VALID_MODES)


async def generate_dataset(
    count: int,
    out_path: Path | str,
    modes: list[str] | None = None,
    seed: int = 42,
    no_tool_ratio: float = 0.35,
    concurrency: int = 8,
    dry_run: bool = False,
    base_url: str = "https://api.openai.com/v1",
    model: str = "gpt-4o-mini",
    api_key: str = "",
    temperature: float = 0.6,
    max_tool_rounds: int = 5,
    max_retries: int = 2,
) -> dict[str, Any]:
    """Generate `count` trajectories concurrently and write valid records to JSONL."""
    active_modes = parse_modes(modes)
    scenarios = load_scenarios()
    teacher: OpenAITeacherClient | MockTeacherClient
    if dry_run:
        teacher = MockTeacherClient()
    else:
        teacher = OpenAITeacherClient(
            base_url=base_url,
            model=model,
            api_key=api_key,
            temperature=temperature,
        )

    sem = asyncio.Semaphore(max(1, concurrency))
    results: list[tuple[int, dict[str, Any] | None, list[str]]] = []

    async def _worker(idx: int) -> tuple[int, dict[str, Any] | None, list[str]]:
        mode = active_modes[idx % len(active_modes)]
        last_errs: list[str] = []
        async with sem:
            for attempt in range(max_retries + 1):
                rng = random.Random(seed * 10007 + idx * 97 + attempt * 13)
                episode = build_episode(
                    index=idx,
                    mode=mode,
                    rng=rng,
                    no_tool_ratio=no_tool_ratio,
                    scenarios=scenarios,
                )
                try:
                    rec, errs = await generate_trajectory(
                        episode=episode,
                        teacher=teacher,
                        rng=rng,
                        scenarios=scenarios,
                        max_tool_rounds=max_tool_rounds,
                    )
                except Exception as e:  # noqa: BLE001
                    last_errs = [str(e)]
                    continue
                if not errs:
                    return idx, rec, []
                last_errs = errs
        return idx, None, last_errs

    try:
        tasks = [asyncio.create_task(_worker(i)) for i in range(count)]
        results = await asyncio.gather(*tasks)
    finally:
        await teacher.aclose()

    results.sort(key=lambda x: x[0])
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    valid_records: list[dict[str, Any]] = []
    rejected: list[tuple[int, list[str]]] = []
    by_mode: dict[str, int] = {m: 0 for m in active_modes}
    with_tools = 0
    without_tools = 0

    with out.open("w", encoding="utf-8") as f:
        for idx, rec, errs in results:
            if rec is not None:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                valid_records.append(rec)
                by_mode[rec["mode"]] = by_mode.get(rec["mode"], 0) + 1
                if rec["has_tool_calls"]:
                    with_tools += 1
                else:
                    without_tools += 1
            else:
                rejected.append((idx, errs))

    return {
        "requested": count,
        "written": len(valid_records),
        "rejected": len(rejected),
        "with_tool_calls": with_tools,
        "without_tool_calls": without_tools,
        "by_mode": by_mode,
        "out": str(out),
        "rejection_samples": rejected[:5],
    }


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Generate Kotoba synthetic tool-calling trajectories.")
    p.add_argument("--base-url", default=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    p.add_argument("--model", default=os.environ.get("OPENAI_MODEL", "gpt-4o-mini"))
    p.add_argument("--api-key", default=os.environ.get("OPENAI_API_KEY", ""))
    p.add_argument("--concurrency", type=int, default=8)
    p.add_argument("--count", type=int, default=50)
    p.add_argument("--out", default=str(ROOT / "data" / "gen" / "tool_trajectories.jsonl"))
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--no-tool-ratio", type=float, default=0.35)
    p.add_argument("--modes", default=",".join(VALID_MODES), help="Comma-separated modes to generate.")
    p.add_argument("--temperature", type=float, default=0.6)
    p.add_argument("--max-tool-rounds", type=int, default=5)
    p.add_argument("--dry-run", action="store_true", help="Use deterministic offline mock teacher (zero API calls).")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    modes = parse_modes(args.modes)
    summary = asyncio.run(
        generate_dataset(
            count=args.count,
            out_path=args.out,
            modes=modes,
            seed=args.seed,
            no_tool_ratio=args.no_tool_ratio,
            concurrency=args.concurrency,
            dry_run=args.dry_run,
            base_url=args.base_url,
            model=args.model,
            api_key=args.api_key,
            temperature=args.temperature,
            max_tool_rounds=args.max_tool_rounds,
        )
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["written"] > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
