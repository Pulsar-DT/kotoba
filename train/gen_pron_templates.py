#!/usr/bin/env python3
"""Deterministic, grounded pronunciation-coaching examples.

The 27B teacher's free-form coaching occasionally invented sounds that were not
in the analyzer report. These examples are composed directly from analyzer
fields so the 2B learns to stay anchored to the report.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "gen" / "pron_templates"
OUT.mkdir(parents=True, exist_ok=True)

# (target, heard, score, fluency, issues[(type,kana,romaji,hint,observed_ms,expected_ms)])
CASES = [
    ("おばあさんはコーヒーを飲みます。", "おばさんはコーヒーをのみます。", 76,
     {"speech_rate_mora_s": 7.8, "pause_count": 0, "base_mora_ms": 120},
     [("long_vowel", "あ", "a", "The long vowel in おばあさん (ばあ) was dropped. Hold the second あ for one more mora so it sounds like 'o-ba-a-sa-n'.", None, None)]),
    ("コーヒーを二つください。", "コーヒーをふたつください。", 84,
     {"speech_rate_mora_s": 7.2, "pause_count": 0, "base_mora_ms": 115},
     [("long_vowel", "ー", "ー", "One ー in コーヒー was only 70 ms across; both コー and ヒー need a full two-mora hold.", 70, 219)]),
    ("がっこうへ行きます。", "がこうへ行きます。", 78,
     {"speech_rate_mora_s": 7.6, "pause_count": 0, "base_mora_ms": 100},
     [("sokuon", "っ", "q", "The small っ in がっこう disappeared; hold the closure before こ for one full mora.", None, 100)]),
    ("ちょっと待ってください。", "ちょと待てください。", 58,
     {"speech_rate_mora_s": 8.3, "pause_count": 0, "base_mora_ms": 140},
     [("sokuon", "っ", "q", "The small っ in ちょっと disappeared. Stop the air for a full mora before と.", None, 140),
      ("sokuon", "っ", "q", "The second っ in 待って had only about 60 ms of closure; aim for about 140 ms before て.", 60, 140)]),
    ("学校へ行きます。", "がこうへいきます。", 80,
     {"speech_rate_mora_s": 7.4, "pause_count": 0, "base_mora_ms": 105},
     [("sokuon", "っ", "q", "The small っ had only about 80 ms of closure; hold the stop for about 105 ms before こ.", 80, 105)]),
    ("らーめんを食べたいです。", "だーめんをたべたいです。", 62,
     {"speech_rate_mora_s": 6.9, "pause_count": 0, "base_mora_ms": 130},
     [("r_sound", "ら", "ra", "The ら in らーめん was heard as だ. Tap the tongue once lightly behind the upper teeth, like a soft English 'd', not a hard r or l.", None, None)]),
    ("つくえの上にあります。", "すくえのうえにあります。", 66,
     {"speech_rate_mora_s": 7.1, "pause_count": 0, "base_mora_ms": 125},
     [("tsu", "つ", "tsu", "つ was heard as す. Close the tongue at the ridge behind the upper teeth for a short t, then release into a short u.", None, None)]),
    ("ゆきが降っています。", "ゆきがふっています。", 90,
     {"speech_rate_mora_s": 7.6, "pause_count": 0, "base_mora_ms": 118},
     [("fu", "ふ", "fu", "ふ in 降って was heard as は. Blow softly through both lips as if blowing out a candle; no teeth on the lip.", None, None)]),
    ("おんがくを聞くのが好きです。", "おんがくおきくのがすきです。", 74,
     {"speech_rate_mora_s": 7.3, "pause_count": 1, "base_mora_ms": 122},
     [("substitution", "を", "o", "The object particle を was heard with a different vowel. It is pronounced お (o), a clear short vowel.", None, None)]),
    ("日本語を勉強しています。", "にほんごおべんきょうしています。", 71,
     {"speech_rate_mora_s": 7.9, "pause_count": 0, "base_mora_ms": 116},
     [("substitution", "を", "o", "を is pronounced お (o), not with a w-sound.", None, None),
      ("mora_timing", "", "", "Your mora rhythm was uneven (variation 0.52). Keep each mora about the same length, around 116 ms.", None, None)]),
    ("ゆっくり話してください。", "ゆくりはなしてください。", 69,
     {"speech_rate_mora_s": 8.1, "pause_count": 0, "base_mora_ms": 128},
     [("sokuon", "っ", "q", "ゆっくり lost its small っ. Hold the stop before く for one full mora.", 50, 128),
      ("mora_timing", "", "", "Aim for four even mora: ゆっくり. Avoid rushing the middle of the word.", None, None)]),
    ("すみません、水をください。", "すみません、みずおください。", 73,
     {"speech_rate_mora_s": 7.0, "pause_count": 0, "base_mora_ms": 124},
     [("substitution", "を", "o", "を is pronounced お (o). Say mizu-o kudasai with a clear short o.", None, None)]),
    ("明日は雨が降るそうです。", "あしたわあめがふるそうです。", 79,
     {"speech_rate_mora_s": 7.7, "pause_count": 0, "base_mora_ms": 110},
     [("substitution", "は", "wa", "The topic particle は is pronounced わ (wa), not は (ha). Say ashita-wa.", None, None)]),
    ("ここは静かです。", "ここはしずかです。", 68,
     {"speech_rate_mora_s": 8.4, "pause_count": 0, "base_mora_ms": 98},
     [("mora_timing", "", "", "Your mora rhythm was uneven (variation 0.51). Keep ko, ko, wa, shi, zu, ka, de, su evenly spaced.", None, None)]),
    ("富士山は高いです。", "ふじさんはたかいです。", 64,
     {"speech_rate_mora_s": 8.6, "pause_count": 0, "base_mora_ms": 132},
     [("fu", "ふ", "fu", "ふ was too much like English 'hoo'. Blow softly through both lips for ふ.", None, None)]),
    ("先生に質問しました。", "せんせいにしつもんしました。", 95,
     {"speech_rate_mora_s": 7.4, "pause_count": 0, "base_mora_ms": 112},
     []),
]

GREETINGS = {
    0: ["Excellent — that was clear and well paced.", "Nice work! I did not hear any pronunciation problems."],
    70: ["Good effort. The rhythm is mostly there, with a couple of sounds to sharpen.", "Close! Let's polish the details below."],
    60: ["Thanks — let's fix the main sounds first.", "Good try. Slow down and work through the points below one at a time."],
}


def build_reply(case, i):
    target, heard, score, fluency, issues = case
    gset = GREETINGS[0 if score >= 88 else (70 if score >= 70 else 60)]
    greeting = gset[i % len(gset)]
    if not issues:
        reply = f"{greeting} I heard 「{heard}」, which matches the target. Your mora rate was about {fluency['speech_rate_mora_s']:.1f} per second. Try the next sentence at the same steady pace."
        tip = "Keep this rhythm and try the next sentence."
        return reply, tip
    parts = [greeting]
    for j, (typ, kana, romaji, hint, obs, exp) in enumerate(issues):
        lead = "First" if (len(issues) > 1 and j == 0) else ("Second" if len(issues) > 1 else "Main point")
        lab = kana if kana else typ.replace("_", " ")
        parts.append(f"{lead} ({lab}): {hint}")
        if obs is not None and exp is not None:
            parts.append(f"You measured {obs} ms; aim for about {exp} ms.")
    parts.append(f"Speech recognition heard 「{heard}」 instead of the target 「{target}」.")
    parts.append("Listen to the target once more, then tap Try again and keep the mora even.")
    tip = ("Slow down and give " + (issues[0][1] or "the highlighted part") + " one full mora.")
    return " ".join(parts), tip


def main():
    n = 0
    for ci, case in enumerate(CASES):
        for v in range(7):
            target, heard, score, fluency, issues = case
            s = max(35, min(98, score + (v - 3)))
            reply, tip = build_reply((target, heard, s, fluency, issues), v)
            report = {
                "score": s, "kana_target": target, "heard": heard,
                "issues": [dict(type=t, kana=k, romaji=r, hint=h, **({"observed_ms": o, "expected_ms": e} if o is not None else {}))
                           for (t, k, r, h, o, e) in issues],
                "fluency": {"speech_rate_mora_s": fluency["speech_rate_mora_s"], "pause_count": fluency["pause_count"],
                            "base_mora_ms": fluency["base_mora_ms"]},
            }
            obj = {"reply": reply, "translation": "", "corrections": [], "tip": tip}
            rec = {"index": ci * 100 + v, "target": target, "heard": heard, "report": report, "assistant": obj, "variant": v}
            p = OUT / f"{ci:03d}_{v}.json"
            p.write_text(json.dumps(rec, ensure_ascii=False, indent=1))
            n += 1
    print("wrote", n, "template pron examples to", OUT)


if __name__ == "__main__":
    main()
