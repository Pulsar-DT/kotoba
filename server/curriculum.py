"""Guided Unit Path curriculum builder and Script / Alphabet Trainer for Kotoba."""
from __future__ import annotations

import json
import random
import unicodedata
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_PACKS_DIR = _REPO_ROOT / "packs"

_UNIT_BLUEPRINTS: list[tuple[str, str]] = [
    ("Foundations & Core Sounds", "Core greetings, high-frequency words, and foundational pronunciation"),
    ("Everyday Essentials", "Essential nouns, verbs, and everyday sentence patterns"),
    ("Daily Life & Routines", "Schedules, shopping, food, and practical daily expressions"),
    ("Social & Travel Interactions", "Directions, polite requests, and navigating real-world situations"),
    ("Expressing Opinions & Stories", "Past events, comparisons, reasons, and connected speech"),
    ("Fluency & Nuance", "Register control, subtle distinctions, and natural conversation flow"),
]


def _read_json_safe(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _norm_set(words: set[str] | None) -> set[str]:
    if not words:
        return set()
    return {unicodedata.normalize("NFKC", str(w)).strip().lower() for w in words if str(w).strip()}


def _is_word_in_set(word: str, reading: str, norm_set: set[str]) -> bool:
    if not norm_set:
        return False
    w = unicodedata.normalize("NFKC", word).strip().lower()
    if w and w in norm_set:
        return True
    r = unicodedata.normalize("NFKC", reading).strip().lower()
    if r and r in norm_set:
        return True
    return False


def _scenario_title(sc: dict[str, Any], lang: str) -> str:
    for key in (f"title_{lang}", "title", "title_ja", "en"):
        val = sc.get(key)
        if val:
            return str(val)
    return f"Scenario {sc.get('id', '')}".strip()


def _distribute_items(items: list[Any], num_units: int, min_per: int, max_per: int) -> list[list[Any]]:
    """Distribute items evenly across ``num_units`` buckets, wrapping if needed to meet ``min_per``."""
    if not items:
        return [[] for _ in range(num_units)]
    n = len(items)
    buckets: list[list[Any]] = []
    # Partition sequentially first
    if n >= num_units * min_per:
        # Take up to max_per per unit
        per_unit = min(max_per, max(min_per, n // num_units))
        for u in range(num_units):
            start = (u * n) // num_units
            end = min(start + per_unit, ((u + 1) * n) // num_units)
            chunk = items[start:end]
            if len(chunk) < min_per:
                chunk = items[start : start + min_per]
            buckets.append(chunk[:max_per])
    else:
        cursor = 0
        for _ in range(num_units):
            chunk: list[Any] = []
            seen_ids: set[int] = set()
            while len(chunk) < min_per and len(seen_ids) < n:
                idx = cursor % n
                cursor += 1
                if idx not in seen_ids:
                    seen_ids.add(idx)
                    chunk.append(items[idx])
            buckets.append(chunk)
    return buckets


def build_guided_units(
    lang: str,
    known_words: set[str],
    deck_words: set[str],
    grammar_progress: dict[str, str],
    completed_scenarios: set[str] | None = None,
    packs_dir: Path | None = None,
) -> dict[str, Any]:
    """Build 6 sequential guided curriculum units for ``lang`` from its language pack.

    Reads ``manifest.json`` (or ``pack.json``), ``frequency_vocab.json``,
    ``grammar_taxonomy.json`` (or ``grammar_notes.json``), ``phonology.json`` +
    ``minimal_pairs.json`` (or ``phonetic_drills.json``), and ``scenarios.json``.
    """
    lang_code = (lang or "ja").strip().lower()
    base = Path(packs_dir) if packs_dir is not None else _DEFAULT_PACKS_DIR
    pack_dir = base / lang_code

    manifest = _read_json_safe(pack_dir / "manifest.json", None)
    if manifest is None:
        manifest = _read_json_safe(pack_dir / "pack.json", {})
    if not isinstance(manifest, dict):
        manifest = {}

    freq_vocab = _read_json_safe(pack_dir / "frequency_vocab.json", [])
    if not isinstance(freq_vocab, list):
        freq_vocab = []

    grammar_raw = _read_json_safe(pack_dir / "grammar_taxonomy.json", None)
    if grammar_raw is None:
        grammar_raw = _read_json_safe(pack_dir / "grammar_notes.json", [])
    if not isinstance(grammar_raw, list):
        grammar_raw = []
    grammar_items = [
        g for g in grammar_raw
        if isinstance(g, dict) and g.get("id") and str(g.get("id")) != "custom"
    ]

    phonology = _read_json_safe(pack_dir / "phonology.json", {})
    minimal_pairs = _read_json_safe(pack_dir / "minimal_pairs.json", [])
    phonetic_drills_raw = _read_json_safe(pack_dir / "phonetic_drills.json", None)

    if isinstance(phonetic_drills_raw, list) and phonetic_drills_raw:
        phonetic_items = [p for p in phonetic_drills_raw if isinstance(p, dict)]
    else:
        patterns = phonology.get("patterns", []) if isinstance(phonology, dict) else []
        mp_by_pattern: dict[str, list[dict[str, Any]]] = {}
        if isinstance(minimal_pairs, list):
            for mp in minimal_pairs:
                if isinstance(mp, dict) and mp.get("pattern"):
                    mp_by_pattern.setdefault(str(mp["pattern"]), []).append(mp)
        phonetic_items = []
        for pat in patterns:
            if not isinstance(pat, dict) or not pat.get("id"):
                continue
            pid = str(pat["id"])
            phonetic_items.append(
                {
                    "id": pid,
                    "name": str(pat.get("name") or pid),
                    "description": str(pat.get("description") or ""),
                    "contrast": str(pat.get("contrast") or ""),
                    "articulation_cue": str(pat.get("articulation_cue") or ""),
                    "ipa_targets": list(pat.get("ipa_targets") or []),
                    "minimal_pairs": mp_by_pattern.get(pid, [])[:2],
                }
            )

    scenarios = _read_json_safe(pack_dir / "scenarios.json", [])
    if not isinstance(scenarios, list):
        scenarios = []
    # Prefer non-adult scenarios for the guided curriculum path
    safe_scenarios = [s for s in scenarios if isinstance(s, dict) and not s.get("adult")]
    if not safe_scenarios:
        safe_scenarios = [s for s in scenarios if isinstance(s, dict)]

    tiers = [str(t) for t in (manifest.get("tiers") or ["A1", "A2", "B1", "B2", "C1", "C2"])]
    num_units = len(_UNIT_BLUEPRINTS)  # 6 sequential units

    # Map each unit to a progressive tier from manifest["tiers"]
    unit_tiers: list[str] = []
    for u_idx in range(num_units):
        t_idx = min(len(tiers) - 1, int(u_idx * len(tiers) / num_units))
        unit_tiers.append(tiers[t_idx])

    known_norm = _norm_set(known_words)
    deck_norm = _norm_set(deck_words)
    gram_prog = grammar_progress or {}
    completed_sc_norm = {str(x).strip().lower() for x in (completed_scenarios or set()) if str(x).strip()}

    # Order vocabulary by rank (ascending) for smooth beginner-to-advanced progression
    sorted_vocab = sorted(
        [v for v in freq_vocab if isinstance(v, dict) and v.get("word")],
        key=lambda v: (int(v.get("rank") or 999999), -float(v.get("zipf") or 0.0)),
    )
    vocab_per_unit = 18  # within 15–20 words per unit

    grammar_buckets = _distribute_items(grammar_items, num_units, min_per=2, max_per=3)
    phonetic_buckets = _distribute_items(phonetic_items, num_units, min_per=1, max_per=2)

    # Pick one boss scenario per unit, matching tier when available
    scenario_by_tier: dict[str, list[dict[str, Any]]] = {}
    for sc in safe_scenarios:
        lvl = str(sc.get("level") or "").strip().upper()
        scenario_by_tier.setdefault(lvl, []).append(sc)
    used_scenario_ids: set[str] = set()

    def _pick_boss_scenario(u_idx: int, tier_label: str) -> dict[str, Any] | None:
        if not safe_scenarios:
            return None
        pool = scenario_by_tier.get(tier_label.upper(), [])
        chosen = None
        for sc in pool:
            sid = str(sc.get("id", ""))
            if sid not in used_scenario_ids:
                chosen = sc
                break
        if chosen is None:
            for sc in safe_scenarios:
                sid = str(sc.get("id", ""))
                if sid not in used_scenario_ids:
                    chosen = sc
                    break
        if chosen is None:
            chosen = safe_scenarios[u_idx % len(safe_scenarios)]
        sid = str(chosen.get("id", u_idx))
        used_scenario_ids.add(sid)
        title = _scenario_title(chosen, lang_code)
        en_title = str(chosen.get("en") or title)
        completed = (
            sid.lower() in completed_sc_norm
            or title.lower() in completed_sc_norm
            or en_title.lower() in completed_sc_norm
        )
        return {
            "id": sid,
            "title": title,
            "en": en_title,
            "level": str(chosen.get("level") or tier_label),
            "goal": str(chosen.get("goal") or ""),
            "completed": completed,
        }

    units: list[dict[str, Any]] = []
    prev_progress_pct = 100.0

    for u_idx, (title, subtitle) in enumerate(_UNIT_BLUEPRINTS):
        unit_number = u_idx + 1
        tier_label = unit_tiers[u_idx]

        # Slice 18 words sequentially from frequency_vocab
        v_start = u_idx * vocab_per_unit
        v_slice = sorted_vocab[v_start : v_start + vocab_per_unit]
        unit_vocab: list[dict[str, Any]] = []
        known_vocab_count = 0
        vocab_score_sum = 0.0

        for item in v_slice:
            word = str(item.get("word") or "")
            reading = str(item.get("reading") or "")
            is_known = _is_word_in_set(word, reading, known_norm)
            is_in_deck = _is_word_in_set(word, reading, deck_norm)
            if is_known:
                known_vocab_count += 1
                vocab_score_sum += 1.0
            elif is_in_deck:
                vocab_score_sum += 0.5
            unit_vocab.append(
                {
                    "word": word,
                    "reading": reading,
                    "ipa": str(item.get("ipa") or ""),
                    "meaning": str(item.get("meaning") or ""),
                    "pos": str(item.get("pos") or "word"),
                    "tier": str(item.get("tier") or tier_label),
                    "example": str(item.get("example") or ""),
                    "rank": item.get("rank"),
                    "known": is_known,
                    "in_deck": is_in_deck,
                }
            )

        # Grammar checkpoints
        unit_grammar: list[dict[str, Any]] = []
        gram_score_sum = 0.0
        for g in grammar_buckets[u_idx]:
            gid = str(g.get("id") or "")
            raw_status = str(gram_prog.get(gid) or "not_started").strip().lower()
            if raw_status in ("mastered", "completed", "done"):
                gram_score_sum += 1.0
            elif raw_status in ("in_progress", "learning", "practicing", "review"):
                gram_score_sum += 0.5
            unit_grammar.append(
                {
                    "id": gid,
                    "name": str(g.get("name") or gid),
                    "description": str(g.get("description") or ""),
                    "status": raw_status,
                }
            )

        # Phonetic focus
        unit_phonetics = [dict(p) for p in phonetic_buckets[u_idx]]

        # Boss scenario
        boss_scenario = _pick_boss_scenario(u_idx, tier_label)

        # Compute weighted unit progress (0–100)
        weights_total = 0.0
        weighted_score = 0.0
        if unit_vocab:
            weights_total += 0.60
            weighted_score += 0.60 * (vocab_score_sum / len(unit_vocab))
        if unit_grammar:
            weights_total += 0.25
            weighted_score += 0.25 * (gram_score_sum / len(unit_grammar))
        if boss_scenario is not None:
            weights_total += 0.15
            weighted_score += 0.15 * (1.0 if boss_scenario["completed"] else 0.0)

        progress_pct = round((weighted_score / weights_total) * 100.0, 1) if weights_total > 0 else 0.0
        known_vocab_ratio = (known_vocab_count / len(unit_vocab)) if unit_vocab else 0.0

        # Unlock logic: Unit 1 always unlocked; Unit N unlocked if Unit N-1 >= 60% OR user knows >= 50% of Unit N vocab
        if unit_number == 1:
            unlocked = True
        else:
            unlocked = (prev_progress_pct >= 60.0) or (known_vocab_ratio >= 0.5)

        units.append(
            {
                "id": f"{lang_code}_unit_{unit_number}",
                "unit_number": unit_number,
                "title": title,
                "subtitle": subtitle,
                "tier": tier_label,
                "vocab": unit_vocab,
                "grammar": unit_grammar,
                "phonetic_focus": unit_phonetics,
                "boss_scenario": boss_scenario,
                "progress_pct": progress_pct,
                "unlocked": unlocked,
            }
        )
        prev_progress_pct = progress_pct

    overall_pct = round(sum(u["progress_pct"] for u in units) / len(units), 1) if units else 0.0
    return {
        "lang": lang_code,
        "native_name": str(manifest.get("native_name") or lang_code),
        "english_name": str(manifest.get("english_name") or lang_code),
        "script": str(manifest.get("script") or "latin"),
        "rtl": bool(manifest.get("rtl", False)),
        "total_units": len(units),
        "unlocked_units": sum(1 for u in units if u["unlocked"]),
        "overall_progress_pct": overall_pct,
        "units": units,
    }


# ---------------------------------------------------------------------------
# Script / Alphabet Trainer Data
# ---------------------------------------------------------------------------

def _mk(
    char: str,
    romanization: str,
    ipa: str,
    example: str,
    example_meaning: str,
    group: str,
    name: str = "",
    forms: dict[str, str] | None = None,
    note: str = "",
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "char": char,
        "name": name or romanization,
        "romanization": romanization,
        "ipa": ipa,
        "example": example,
        "example_meaning": example_meaning,
        "group": group,
    }
    if forms is not None:
        item["forms"] = forms
    if note:
        item["note"] = note
    return item


_JA_HIRAGANA: list[dict[str, Any]] = [
    _mk("あ", "a", "a", "あめ", "rain", "hiragana"),
    _mk("い", "i", "i", "いぬ", "dog", "hiragana"),
    _mk("う", "u", "ɯ", "うみ", "sea", "hiragana"),
    _mk("え", "e", "e", "えき", "station", "hiragana"),
    _mk("お", "o", "o", "おちゃ", "tea", "hiragana"),
    _mk("か", "ka", "ka", "かさ", "umbrella", "hiragana"),
    _mk("き", "ki", "ki", "き", "tree", "hiragana"),
    _mk("く", "ku", "kɯ", "くも", "cloud", "hiragana"),
    _mk("け", "ke", "ke", "けさ", "this morning", "hiragana"),
    _mk("こ", "ko", "ko", "こえ", "voice", "hiragana"),
    _mk("さ", "sa", "sa", "さかな", "fish", "hiragana"),
    _mk("し", "shi", "ɕi", "しろ", "white / castle", "hiragana"),
    _mk("す", "su", "sɯ", "すし", "sushi", "hiragana"),
    _mk("せ", "se", "se", "せかい", "world", "hiragana"),
    _mk("そ", "so", "so", "そら", "sky", "hiragana"),
    _mk("た", "ta", "ta", "たべる", "to eat", "hiragana"),
    _mk("ち", "chi", "tɕi", "ちず", "map", "hiragana"),
    _mk("つ", "tsu", "tsɯ", "つき", "moon", "hiragana"),
    _mk("て", "te", "te", "てがみ", "letter", "hiragana"),
    _mk("と", "to", "to", "とり", "bird", "hiragana"),
    _mk("な", "na", "na", "なつ", "summer", "hiragana"),
    _mk("に", "ni", "ɲi", "にほん", "Japan", "hiragana"),
    _mk("ぬ", "nu", "nɯ", "ぬの", "cloth", "hiragana"),
    _mk("ね", "ne", "ne", "ねこ", "cat", "hiragana"),
    _mk("の", "no", "no", "のむ", "to drink", "hiragana"),
    _mk("は", "ha", "ha", "はな", "flower", "hiragana"),
    _mk("ひ", "hi", "çi", "ひと", "person", "hiragana"),
    _mk("ふ", "fu", "ɸɯ", "ふゆ", "winter", "hiragana"),
    _mk("へ", "he", "he", "へや", "room", "hiragana"),
    _mk("ほ", "ho", "ho", "ほん", "book", "hiragana"),
    _mk("ま", "ma", "ma", "まど", "window", "hiragana"),
    _mk("み", "mi", "mi", "みず", "water", "hiragana"),
    _mk("む", "mu", "mɯ", "むし", "insect", "hiragana"),
    _mk("め", "me", "me", "め", "eye", "hiragana"),
    _mk("も", "mo", "mo", "もり", "forest", "hiragana"),
    _mk("や", "ya", "ja", "やま", "mountain", "hiragana"),
    _mk("ゆ", "yu", "jɯ", "ゆき", "snow", "hiragana"),
    _mk("よ", "yo", "jo", "よる", "night", "hiragana"),
    _mk("ら", "ra", "ɾa", "らいねん", "next year", "hiragana"),
    _mk("り", "ri", "ɾi", "りんご", "apple", "hiragana"),
    _mk("る", "ru", "ɾɯ", "るす", "absence", "hiragana"),
    _mk("れ", "re", "ɾe", "れきし", "history", "hiragana"),
    _mk("ろ", "ro", "ɾo", "ろく", "six", "hiragana"),
    _mk("わ", "wa", "ɰa", "わたし", "I / me", "hiragana"),
    _mk("を", "wo", "o", "みずをのむ", "drink water (object marker)", "hiragana"),
    _mk("ん", "n", "ɴ", "ほん", "book (moraic nasal)", "hiragana"),
]

_JA_KATAKANA: list[dict[str, Any]] = [
    _mk("ア", "a", "a", "アイス", "ice cream", "katakana"),
    _mk("イ", "i", "i", "インク", "ink", "katakana"),
    _mk("ウ", "u", "ɯ", "ウイルス", "virus", "katakana"),
    _mk("エ", "e", "e", "エレベーター", "elevator", "katakana"),
    _mk("オ", "o", "o", "オレンジ", "orange", "katakana"),
    _mk("カ", "ka", "ka", "カメラ", "camera", "katakana"),
    _mk("キ", "ki", "ki", "キッチン", "kitchen", "katakana"),
    _mk("ク", "ku", "kɯ", "クラス", "class", "katakana"),
    _mk("ケ", "ke", "ke", "ケーキ", "cake", "katakana"),
    _mk("コ", "ko", "ko", "コーヒー", "coffee", "katakana"),
    _mk("サ", "sa", "sa", "サラダ", "salad", "katakana"),
    _mk("シ", "shi", "ɕi", "シャツ", "shirt", "katakana"),
    _mk("ス", "su", "sɯ", "スポーツ", "sports", "katakana"),
    _mk("セ", "se", "se", "セーター", "sweater", "katakana"),
    _mk("ソ", "so", "so", "ソファ", "sofa", "katakana"),
    _mk("タ", "ta", "ta", "タクシー", "taxi", "katakana"),
    _mk("チ", "chi", "tɕi", "チーズ", "cheese", "katakana"),
    _mk("ツ", "tsu", "tsɯ", "ツアー", "tour", "katakana"),
    _mk("テ", "te", "te", "テレビ", "television", "katakana"),
    _mk("ト", "to", "to", "トマト", "tomato", "katakana"),
    _mk("ナ", "na", "na", "ナイフ", "knife", "katakana"),
    _mk("ニ", "ni", "ɲi", "ニュース", "news", "katakana"),
    _mk("ヌ", "nu", "nɯ", "ヌードル", "noodle", "katakana"),
    _mk("ネ", "ne", "ne", "ネクタイ", "necktie", "katakana"),
    _mk("ノ", "no", "no", "ノート", "notebook", "katakana"),
    _mk("ハ", "ha", "ha", "ハンバーガー", "hamburger", "katakana"),
    _mk("ヒ", "hi", "çi", "ヒント", "hint", "katakana"),
    _mk("フ", "fu", "ɸɯ", "フルーツ", "fruit", "katakana"),
    _mk("ヘ", "he", "he", "ヘルメット", "helmet", "katakana"),
    _mk("ホ", "ho", "ho", "ホテル", "hotel", "katakana"),
    _mk("マ", "ma", "ma", "マップ", "map", "katakana"),
    _mk("ミ", "mi", "mi", "ミルク", "milk", "katakana"),
    _mk("ム", "mu", "mɯ", "ムード", "mood", "katakana"),
    _mk("メ", "me", "me", "メニュー", "menu", "katakana"),
    _mk("モ", "mo", "mo", "モデル", "model", "katakana"),
    _mk("ヤ", "ya", "ja", "ヤシ", "palm tree", "katakana"),
    _mk("ユ", "yu", "jɯ", "ユニーク", "unique", "katakana"),
    _mk("ヨ", "yo", "jo", "ヨガ", "yoga", "katakana"),
    _mk("ラ", "ra", "ɾa", "ラーメン", "ramen", "katakana"),
    _mk("リ", "ri", "ɾi", "リズム", "rhythm", "katakana"),
    _mk("ル", "ru", "ɾɯ", "ルール", "rule", "katakana"),
    _mk("レ", "re", "ɾe", "レストラン", "restaurant", "katakana"),
    _mk("ロ", "ro", "ɾo", "ロボット", "robot", "katakana"),
    _mk("ワ", "wa", "ɰa", "ワイン", "wine", "katakana"),
    _mk("ヲ", "wo", "o", "ヲタク", "otaku (stylized)", "katakana"),
    _mk("ン", "n", "ɴ", "パン", "bread", "katakana"),
]

_KO_CONSONANTS: list[dict[str, Any]] = [
    _mk("ㄱ", "g / k", "k ~ ɡ", "가방", "bag", "consonants", name="giyeok"),
    _mk("ㄴ", "n", "n", "나무", "tree", "consonants", name="nieun"),
    _mk("ㄷ", "d / t", "t ~ d", "다리", "bridge / leg", "consonants", name="digeut"),
    _mk("ㄹ", "r / l", "ɾ ~ l", "라면", "ramen", "consonants", name="rieul"),
    _mk("ㅁ", "m", "m", "물", "water", "consonants", name="mieum"),
    _mk("ㅂ", "b / p", "p ~ b", "바다", "sea", "consonants", name="bieup"),
    _mk("ㅅ", "s", "s ~ ɕ", "사람", "person", "consonants", name="siot"),
    _mk("ㅇ", "ng / silent", "∅ / ŋ", "아이", "child", "consonants", name="ieung"),
    _mk("ㅈ", "j", "tɕ ~ dʑ", "집", "house", "consonants", name="jieut"),
    _mk("ㅊ", "ch", "tɕʰ", "차", "tea / car", "consonants", name="chieut"),
    _mk("ㅋ", "k", "kʰ", "커피", "coffee", "consonants", name="kieuk"),
    _mk("ㅌ", "t", "tʰ", "토마토", "tomato", "consonants", name="tieut"),
    _mk("ㅍ", "p", "pʰ", "포도", "grape", "consonants", name="pieup"),
    _mk("ㅎ", "h", "h", "하늘", "sky", "consonants", name="hieut"),
]

_KO_VOWELS: list[dict[str, Any]] = [
    _mk("ㅏ", "a", "a", "아침", "morning", "vowels", name="a"),
    _mk("ㅑ", "ya", "ja", "야구", "baseball", "vowels", name="ya"),
    _mk("ㅓ", "eo", "ʌ", "어머니", "mother", "vowels", name="eo"),
    _mk("ㅕ", "yeo", "jʌ", "여름", "summer", "vowels", name="yeo"),
    _mk("ㅗ", "o", "o", "오늘", "today", "vowels", name="o"),
    _mk("ㅛ", "yo", "jo", "요리", "cooking", "vowels", name="yo"),
    _mk("ㅜ", "u", "u", "우유", "milk", "vowels", name="u"),
    _mk("ㅠ", "yu", "ju", "유리", "glass", "vowels", name="yu"),
    _mk("ㅡ", "eu", "ɯ", "으뜸", "the best", "vowels", name="eu"),
    _mk("ㅣ", "i", "i", "이름", "name", "vowels", name="i"),
]

_KO_DOUBLE_COMPOUND: list[dict[str, Any]] = [
    _mk("ㄲ", "kk", "k͈", "꽃", "flower", "double_compound", name="ssang-giyeok"),
    _mk("ㄸ", "tt", "t͈", "딸기", "strawberry", "double_compound", name="ssang-digeut"),
    _mk("ㅃ", "pp", "p͈", "빵", "bread", "double_compound", name="ssang-bieup"),
    _mk("ㅆ", "ss", "s͈", "쓰다", "to write", "double_compound", name="ssang-siot"),
    _mk("ㅉ", "jj", "tɕ͈", "짜다", "salty", "double_compound", name="ssang-jieut"),
    _mk("ㅐ", "ae", "ɛ", "개", "dog", "double_compound", name="ae"),
    _mk("ㅔ", "e", "e", "세상", "world", "double_compound", name="e"),
    _mk("ㅒ", "yae", "jɛ", "얘기", "story", "double_compound", name="yae"),
    _mk("ㅖ", "ye", "je", "예쁘다", "pretty", "double_compound", name="ye"),
    _mk("ㅘ", "wa", "wa", "과일", "fruit", "double_compound", name="wa"),
    _mk("ㅙ", "wae", "wɛ", "왜", "why", "double_compound", name="wae"),
    _mk("ㅚ", "oe", "we", "외국", "foreign country", "double_compound", name="oe"),
    _mk("ㅝ", "wo", "wʌ", "원", "won (currency)", "double_compound", name="wo"),
    _mk("ㅞ", "we", "we", "웨딩", "wedding", "double_compound", name="we"),
    _mk("ㅟ", "wi", "wi", "위", "above / top", "double_compound", name="wi"),
    _mk("ㅢ", "ui", "ɰi", "의사", "doctor", "double_compound", name="ui"),
]

_RU_CYRILLIC: list[dict[str, Any]] = [
    _mk("А а", "a", "a", "арбуз", "watermelon", "cyrillic"),
    _mk("Б б", "b", "b", "брат", "brother", "cyrillic"),
    _mk("В в", "v", "v", "вода", "water", "cyrillic"),
    _mk("Г г", "g", "ɡ", "город", "city", "cyrillic"),
    _mk("Д д", "d", "d", "дом", "house", "cyrillic"),
    _mk("Е е", "ye / e", "je", "есть", "to eat", "cyrillic"),
    _mk("Ё ё", "yo", "jo", "ёлка", "spruce tree", "cyrillic"),
    _mk("Ж ж", "zh", "ʐ", "жизнь", "life", "cyrillic"),
    _mk("З з", "z", "z", "зима", "winter", "cyrillic"),
    _mk("И и", "i", "i", "имя", "name", "cyrillic"),
    _mk("Й й", "y (short i)", "j", "май", "May", "cyrillic"),
    _mk("К к", "k", "k", "книга", "book", "cyrillic"),
    _mk("Л л", "l", "ɫ", "лес", "forest", "cyrillic"),
    _mk("М м", "m", "m", "мама", "mom", "cyrillic"),
    _mk("Н н", "n", "n", "ночь", "night", "cyrillic"),
    _mk("О о", "o", "o", "окно", "window", "cyrillic"),
    _mk("П п", "p", "p", "письмо", "letter", "cyrillic"),
    _mk("Р р", "r", "r", "река", "river", "cyrillic"),
    _mk("С с", "s", "s", "солнце", "sun", "cyrillic"),
    _mk("Т т", "t", "t", "театр", "theater", "cyrillic"),
    _mk("У у", "u", "u", "утро", "morning", "cyrillic"),
    _mk("Ф ф", "f", "f", "фото", "photo", "cyrillic"),
    _mk("Х х", "kh", "x", "хлеб", "bread", "cyrillic"),
    _mk("Ц ц", "ts", "ts", "цвет", "color", "cyrillic"),
    _mk("Ч ч", "ch", "tɕ", "чай", "tea", "cyrillic"),
    _mk("Ш ш", "sh", "ʂ", "школа", "school", "cyrillic"),
    _mk("Щ щ", "shch", "ɕː", "щи", "cabbage soup", "cyrillic"),
    _mk("Ъ ъ", "hard sign", "◌", "объект", "object", "cyrillic", name="tvyordy znak"),
    _mk("Ы ы", "y (back i)", "ɨ", "сыр", "cheese", "cyrillic"),
    _mk("Ь ь", "soft sign", "ʲ", "день", "day", "cyrillic", name="myagky znak"),
    _mk("Э э", "e", "e", "это", "this", "cyrillic"),
    _mk("Ю ю", "yu", "ju", "юг", "south", "cyrillic"),
    _mk("Я я", "ya", "ja", "яблоко", "apple", "cyrillic"),
]

_AR_ALPHABET: list[dict[str, Any]] = [
    _mk("ا", "ā / a", "aː", "أسد", "lion", "arabic", name="alif", forms={"isolated": "ا", "initial": "ا", "medial": "ـا", "final": "ـا"}),
    _mk("ب", "b", "b", "باب", "door", "arabic", name="ba", forms={"isolated": "ب", "initial": "بـ", "medial": "ـبـ", "final": "ـب"}),
    _mk("ت", "t", "t", "تفاح", "apple", "arabic", name="ta", forms={"isolated": "ت", "initial": "تـ", "medial": "ـتـ", "final": "ـت"}),
    _mk("ث", "th", "θ", "ثلج", "snow", "arabic", name="tha", forms={"isolated": "ث", "initial": "ثـ", "medial": "ـثـ", "final": "ـث"}),
    _mk("ج", "j", "dʒ", "جبل", "mountain", "arabic", name="jim", forms={"isolated": "ج", "initial": "جـ", "medial": "ـجـ", "final": "ـج"}),
    _mk("ح", "ḥ", "ħ", "حليب", "milk", "arabic", name="ha", forms={"isolated": "ح", "initial": "حـ", "medial": "ـحـ", "final": "ـح"}),
    _mk("خ", "kh", "x", "خبز", "bread", "arabic", name="kha", forms={"isolated": "خ", "initial": "خـ", "medial": "ـخـ", "final": "ـخ"}),
    _mk("د", "d", "d", "دار", "house", "arabic", name="dal", forms={"isolated": "د", "initial": "د", "medial": "ـد", "final": "ـد"}),
    _mk("ذ", "dh", "ð", "ذهب", "gold", "arabic", name="dhal", forms={"isolated": "ذ", "initial": "ذ", "medial": "ـذ", "final": "ـذ"}),
    _mk("ر", "r", "r", "رجل", "man", "arabic", name="ra", forms={"isolated": "ر", "initial": "ر", "medial": "ـر", "final": "ـر"}),
    _mk("ز", "z", "z", "زهرة", "flower", "arabic", name="zay", forms={"isolated": "ز", "initial": "ز", "medial": "ـز", "final": "ـز"}),
    _mk("س", "s", "s", "سمك", "fish", "arabic", name="sin", forms={"isolated": "س", "initial": "سـ", "medial": "ـسـ", "final": "ـس"}),
    _mk("ش", "sh", "ʃ", "شمس", "sun", "arabic", name="shin", forms={"isolated": "ش", "initial": "شـ", "medial": "ـشـ", "final": "ـش"}),
    _mk("ص", "ṣ", "sˤ", "صباح", "morning", "arabic", name="sad", forms={"isolated": "ص", "initial": "صـ", "medial": "ـصـ", "final": "ـص"}),
    _mk("ض", "ḍ", "dˤ", "ضوء", "light", "arabic", name="dad", forms={"isolated": "ض", "initial": "ضـ", "medial": "ـضـ", "final": "ـض"}),
    _mk("ط", "ṭ", "tˤ", "طريق", "road", "arabic", name="ta (emphatic)", forms={"isolated": "ط", "initial": "طـ", "medial": "ـطـ", "final": "ـط"}),
    _mk("ظ", "ẓ", "ðˤ", "ظل", "shadow", "arabic", name="za (emphatic)", forms={"isolated": "ظ", "initial": "ظـ", "medial": "ـظـ", "final": "ـظ"}),
    _mk("ع", "ʿ (ayn)", "ʕ", "عين", "eye", "arabic", name="ayn", forms={"isolated": "ع", "initial": "عـ", "medial": "ـعـ", "final": "ـع"}),
    _mk("غ", "gh", "ɣ", "غرفة", "room", "arabic", name="ghayn", forms={"isolated": "غ", "initial": "غـ", "medial": "ـغـ", "final": "ـغ"}),
    _mk("ف", "f", "f", "فنجان", "cup", "arabic", name="fa", forms={"isolated": "ف", "initial": "فـ", "medial": "ـفـ", "final": "ـف"}),
    _mk("ق", "q", "q", "قمر", "moon", "arabic", name="qaf", forms={"isolated": "ق", "initial": "قـ", "medial": "ـقـ", "final": "ـق"}),
    _mk("ك", "k", "k", "كتاب", "book", "arabic", name="kaf", forms={"isolated": "ك", "initial": "كـ", "medial": "ـكـ", "final": "ـك"}),
    _mk("ل", "l", "l", "ليل", "night", "arabic", name="lam", forms={"isolated": "ل", "initial": "لـ", "medial": "ـلـ", "final": "ـل"}),
    _mk("م", "m", "m", "ماء", "water", "arabic", name="mim", forms={"isolated": "م", "initial": "مـ", "medial": "ـمـ", "final": "ـم"}),
    _mk("ن", "n", "n", "نجم", "star", "arabic", name="nun", forms={"isolated": "ن", "initial": "نـ", "medial": "ـنـ", "final": "ـن"}),
    _mk("ه", "h", "h", "هواء", "air", "arabic", name="ha (soft)", forms={"isolated": "ه", "initial": "هـ", "medial": "ـهـ", "final": "ـه"}),
    _mk("و", "w / ū", "w ~ uː", "وردة", "rose", "arabic", name="waw", forms={"isolated": "و", "initial": "و", "medial": "ـو", "final": "ـو"}),
    _mk("ي", "y / ī", "j ~ iː", "يد", "hand", "arabic", name="ya", forms={"isolated": "ي", "initial": "يـ", "medial": "ـيـ", "final": "ـي"}),
]

_HI_VOWELS: list[dict[str, Any]] = [
    _mk("अ", "a", "ə", "अनार", "pomegranate", "vowels", note="inherent vowel"),
    _mk("आ", "ā", "ɑː", "आम", "mango", "vowels", note="matra: ा"),
    _mk("इ", "i", "ɪ", "इमली", "tamarind", "vowels", note="matra: ि"),
    _mk("ई", "ī", "iː", "ईख", "sugarcane", "vowels", note="matra: ी"),
    _mk("उ", "u", "ʊ", "उल्लू", "owl", "vowels", note="matra: ु"),
    _mk("ऊ", "ū", "uː", "ऊन", "wool", "vowels", note="matra: ू"),
    _mk("ऋ", "ṛ", "rɪ", "ऋषि", "sage", "vowels", note="matra: ृ"),
    _mk("ए", "e", "eː", "एक", "one", "vowels", note="matra: े"),
    _mk("ऐ", "ai", "ɛː", "ऐनक", "glasses", "vowels", note="matra: ै"),
    _mk("ओ", "o", "oː", "ओस", "dew", "vowels", note="matra: ो"),
    _mk("औ", "au", "ɔː", "औरत", "woman", "vowels", note="matra: ौ"),
]

_HI_CONSONANTS: list[dict[str, Any]] = [
    _mk("क", "ka", "kə", "कमल", "lotus", "consonants"),
    _mk("ख", "kha", "kʰə", "खाना", "food", "consonants"),
    _mk("ग", "ga", "ɡə", "गाय", "cow", "consonants"),
    _mk("घ", "gha", "ɡʱə", "घर", "house", "consonants"),
    _mk("ङ", "ṅa", "ŋə", "गंगा", "Ganges", "consonants"),
    _mk("च", "ca", "tʃə", "चाय", "tea", "consonants"),
    _mk("छ", "cha", "tʃʰə", "छाता", "umbrella", "consonants"),
    _mk("ज", "ja", "dʒə", "जल", "water", "consonants"),
    _mk("झ", "jha", "dʒʱə", "झील", "lake", "consonants"),
    _mk("ञ", "ña", "ɲə", "ज्ञान", "knowledge", "consonants"),
    _mk("ट", "ṭa", "ʈə", "टमाटर", "tomato", "consonants"),
    _mk("ठ", "ṭha", "ʈʰə", "ठंडा", "cold", "consonants"),
    _mk("ड", "ḍa", "ɖə", "डमरू", "drum", "consonants"),
    _mk("ढ", "ḍha", "ɖʱə", "ढोल", "dhol drum", "consonants"),
    _mk("ण", "ṇa", "ɳə", "बाण", "arrow", "consonants"),
    _mk("त", "ta", "t̪ə", "तारा", "star", "consonants"),
    _mk("थ", "tha", "t̪ʰə", "थाली", "plate", "consonants"),
    _mk("द", "da", "d̪ə", "दूध", "milk", "consonants"),
    _mk("ध", "dha", "d̪ʱə", "धूप", "sunlight", "consonants"),
    _mk("न", "na", "nə", "नदी", "river", "consonants"),
    _mk("प", "pa", "pə", "पानी", "water", "consonants"),
    _mk("फ", "pha", "pʰə", "फल", "fruit", "consonants"),
    _mk("ब", "ba", "bə", "बिल्ली", "cat", "consonants"),
    _mk("भ", "bha", "bʱə", "भारत", "India", "consonants"),
    _mk("म", "ma", "mə", "मछली", "fish", "consonants"),
]

_ZH_TONES: list[dict[str, Any]] = [
    _mk("mā (1st)", "1st tone (high level 55)", "ma˥˥", "妈 (mā)", "mother", "tones", name="Tone 1"),
    _mk("má (2nd)", "2nd tone (rising 35)", "ma˧˥", "麻 (má)", "hemp / numb", "tones", name="Tone 2"),
    _mk("mǎ (3rd)", "3rd tone (dipping 214)", "ma˨˩˦", "马 (mǎ)", "horse", "tones", name="Tone 3"),
    _mk("mà (4th)", "4th tone (falling 51)", "ma˥˩", "骂 (mà)", "to scold", "tones", name="Tone 4"),
    _mk("ma (neutral)", "neutral tone (light & short)", "ma", "吗 (ma)", "question particle", "tones", name="Neutral Tone"),
]

_ZH_INITIALS: list[dict[str, Any]] = [
    _mk("zh", "retroflex unaspirated 'j'", "ʈʂ", "中国 (zhōngguó)", "China", "tricky_initials"),
    _mk("ch", "retroflex aspirated 'ch'", "ʈʂʰ", "茶 (chá)", "tea", "tricky_initials"),
    _mk("sh", "retroflex 'sh'", "ʂ", "书 (shū)", "book", "tricky_initials"),
    _mk("r", "retroflex voiced 'r'", "ʐ", "人 (rén)", "person", "tricky_initials"),
    _mk("j", "palatal unaspirated 'j'", "tɕ", "家 (jiā)", "home / family", "tricky_initials"),
    _mk("q", "palatal aspirated 'ch'", "tɕʰ", "请 (qǐng)", "please", "tricky_initials"),
    _mk("x", "palatal 'sh'", "ɕ", "谢谢 (xièxie)", "thank you", "tricky_initials"),
    _mk("z", "alveolar unaspirated 'dz'", "ts", "早 (zǎo)", "early / morning", "tricky_initials"),
    _mk("c", "alveolar aspirated 'ts'", "tsʰ", "菜 (cài)", "dish / vegetable", "tricky_initials"),
    _mk("s", "alveolar 's'", "s", "三 (sān)", "three", "tricky_initials"),
]

_LATIN_DECKS: dict[str, tuple[str, list[dict[str, Any]]]] = {
    "es": (
        "Spanish Orthography & Diacritics",
        [
            _mk("ñ", "ny (palatal nasal)", "ɲ", "mañana", "tomorrow", "orthography"),
            _mk("rr", "rolled trill r", "r", "perro", "dog", "orthography"),
            _mk("r (single)", "alveolar tap", "ɾ", "pero", "but", "orthography"),
            _mk("ll", "y / palato-alveolar", "ʝ", "calle", "street", "orthography"),
            _mk("j", "voiceless velar fricative", "x", "jugo", "juice", "orthography"),
            _mk("h", "silent h", "∅", "hola", "hello", "orthography"),
            _mk("c (+e/i)", "s (LatAm) / th (Spain)", "s ~ θ", "ciudad", "city", "orthography"),
            _mk("á é í ó ú", "written stress accent", "ˈ", "café", "coffee", "orthography"),
            _mk("ü", "pronounced u in güe/güi", "w", "pingüino", "penguin", "orthography"),
        ],
    ),
    "fr": (
        "French Orthography & Diacritics",
        [
            _mk("é", "closed e (accent aigu)", "e", "café", "coffee", "orthography"),
            _mk("è / ê", "open e (grave / circonflexe)", "ɛ", "mère", "mother", "orthography"),
            _mk("ç", "soft s before a/o/u", "s", "français", "French", "orthography"),
            _mk("u", "front rounded vowel", "y", "lune", "moon", "orthography"),
            _mk("ou", "back rounded 'oo'", "u", "bonjour", "hello", "orthography"),
            _mk("on / an / in", "nasal vowels", "ɔ̃ / ɑ̃ / ɛ̃", "bon pain", "good bread", "orthography"),
            _mk("r", "uvular fricative", "ʁ", "rue", "street", "orthography"),
            _mk("gn", "palatal nasal 'ny'", "ɲ", "montagne", "mountain", "orthography"),
            _mk("ch", "soft 'sh'", "ʃ", "chat", "cat", "orthography"),
        ],
    ),
    "de": (
        "German Orthography & Umlauts",
        [
            _mk("ä", "umlaut a (open e)", "ɛ", "Mädchen", "girl", "orthography"),
            _mk("ö", "front rounded o", "ø / œ", "schön", "beautiful", "orthography"),
            _mk("ü", "front rounded u", "y / ʏ", "über", "over", "orthography"),
            _mk("ß", "sharp voiceless s (Eszett)", "s", "Straße", "street", "orthography"),
            _mk("ch (ich/ach)", "palatal / velar fricative", "ç / x", "ich / Buch", "I / book", "orthography"),
            _mk("sch", "voiceless 'sh'", "ʃ", "Schule", "school", "orthography"),
            _mk("ei", "diphthong 'eye'", "aɪ", "mein", "my", "orthography"),
            _mk("ie", "long 'ee'", "iː", "Liebe", "love", "orthography"),
            _mk("w", "voiced 'v'", "v", "Wasser", "water", "orthography"),
            _mk("v", "usually 'f'", "f", "Vater", "father", "orthography"),
        ],
    ),
    "it": (
        "Italian Orthography & Digraphs",
        [
            _mk("gn", "palatal nasal 'ny'", "ɲ", "gnocchi", "gnocchi", "orthography"),
            _mk("gl (+i)", "palatal lateral 'ly'", "ʎ", "famiglia", "family", "orthography"),
            _mk("c (+e/i)", "soft 'ch'", "tʃ", "ciao", "hello", "orthography"),
            _mk("ch (+e/i)", "hard 'k'", "k", "che", "that / what", "orthography"),
            _mk("g (+e/i)", "soft 'j'", "dʒ", "gelato", "ice cream", "orthography"),
            _mk("sc (+e/i)", "soft 'sh'", "ʃ", "pesce", "fish", "orthography"),
            _mk("z", "affricate 'ts / dz'", "ts / dz", "pizza", "pizza", "orthography"),
            _mk("à è é ò", "final stressed vowel", "ˈ", "città", "city", "orthography"),
        ],
    ),
    "pt": (
        "Portuguese Orthography & Diacritics",
        [
            _mk("ã / õ", "nasal vowels (til)", "ɐ̃ / õ", "pão", "bread", "orthography"),
            _mk("ç", "voiceless 's' before a/o/u", "s", "coração", "heart", "orthography"),
            _mk("lh", "palatal lateral 'ly'", "ʎ", "filho", "son", "orthography"),
            _mk("nh", "palatal nasal 'ny'", "ɲ", "manhã", "morning", "orthography"),
            _mk("rr / initial r", "guttural / uvular r", "ʁ", "carro", "car", "orthography"),
            _mk("á / é / ó", "open stressed vowel (agudo)", "a / ɛ / ɔ", "café", "coffee", "orthography"),
            _mk("â / ê / ô", "closed stressed vowel (circunflexo)", "ɐ / e / o", "você", "you", "orthography"),
            _mk("ch", "soft 'sh'", "ʃ", "chuva", "rain", "orthography"),
        ],
    ),
    "en": (
        "English Sound-to-Spelling Patterns",
        [
            _mk("th (voiceless)", "voiceless dental fricative", "θ", "think", "to think", "orthography"),
            _mk("th (voiced)", "voiced dental fricative", "ð", "this", "this", "orthography"),
            _mk("r", "alveolar approximant", "ɹ", "red", "red", "orthography"),
            _mk("ng", "velar nasal", "ŋ", "sing", "to sing", "orthography"),
            _mk("sh", "voiceless postalveolar", "ʃ", "ship", "ship", "orthography"),
            _mk("ch", "voiceless affricate", "tʃ", "chair", "chair", "orthography"),
            _mk("a / e (unstressed)", "schwa reduction", "ə", "about", "about", "orthography"),
            _mk("ph", "voiceless 'f'", "f", "phone", "phone", "orthography"),
        ],
    ),
}


def _script_registry(lang: str) -> tuple[str, bool, list[str], list[dict[str, Any]]]:
    code = (lang or "ja").strip().lower()
    if code == "ja":
        return "Japanese Kana (Hiragana & Katakana)", False, ["hiragana", "katakana"], _JA_HIRAGANA + _JA_KATAKANA
    if code == "ko":
        return "Korean Hangul", False, ["consonants", "vowels", "double_compound"], _KO_CONSONANTS + _KO_VOWELS + _KO_DOUBLE_COMPOUND
    if code == "ru":
        return "Russian Cyrillic", False, ["cyrillic"], list(_RU_CYRILLIC)
    if code == "ar":
        return "Arabic Alphabet", True, ["arabic"], list(_AR_ALPHABET)
    if code == "hi":
        return "Devanagari Script", False, ["vowels", "consonants"], _HI_VOWELS + _HI_CONSONANTS
    if code == "zh":
        return "Mandarin Pinyin Tones & Initials", False, ["tones", "tricky_initials"], _ZH_TONES + _ZH_INITIALS
    if code in _LATIN_DECKS:
        title, items = _LATIN_DECKS[code]
        return title, False, ["orthography"], list(items)
    # Graceful fallback for any other language code
    title, items = _LATIN_DECKS["en"]
    return f"{code.upper()} Orthography Guide", False, ["orthography"], list(items)


def get_script_deck(lang: str, group: str | None = None) -> dict[str, Any]:
    """Return a structured beginner character/script deck for ``lang``.

    Optionally filter to a specific ``group`` (e.g. ``"hiragana"``, ``"katakana"``,
    ``"consonants"``, ``"vowels"``, ``"tones"``, ``"tricky_initials"``).
    """
    lang_code = (lang or "ja").strip().lower()
    script_name, rtl, groups, all_items = _script_registry(lang_code)

    active_group = (group or "").strip().lower()
    if active_group and active_group != "all":
        filtered = [dict(it) for it in all_items if it.get("group") == active_group]
    else:
        active_group = "all"
        filtered = [dict(it) for it in all_items]

    return {
        "lang": lang_code,
        "script_name": script_name,
        "rtl": rtl,
        "groups": groups,
        "active_group": active_group,
        "total_count": len(filtered),
        "items": filtered,
    }


def _mastery_sort_key(char: str, progress_map: dict[str, dict[str, Any]]) -> tuple[int, float, float]:
    """Lower tuple = higher quiz priority (unseen & unmastered characters first)."""
    entry = progress_map.get(char)
    if not entry:
        return (0, 0.0, random.random())
    mastered = bool(entry.get("mastered"))
    attempts = float(entry.get("attempts") or entry.get("reps") or 0)
    correct = float(entry.get("correct") or 0)
    if "accuracy" in entry and entry["accuracy"] is not None:
        acc = float(entry["accuracy"])
    elif attempts > 0:
        acc = correct / attempts
    else:
        acc = 0.0
    if mastered or (attempts >= 3 and acc >= 0.85):
        return (2, acc, random.random())
    return (1, acc, random.random())


def generate_script_quiz(
    lang: str,
    group: str | None = None,
    progress_map: dict[str, dict[str, Any]] | None = None,
    count: int = 10,
) -> list[dict[str, Any]]:
    """Generate multiple-choice script recognition questions prioritizing unmastered characters."""
    deck = get_script_deck(lang, group=group)
    items = deck["items"]
    if not items:
        return []

    full_deck = get_script_deck(lang, group=None)["items"]
    prog = progress_map or {}
    q_count = max(0, min(int(count), len(items)))

    ordered = sorted(items, key=lambda it: _mastery_sort_key(it["char"], prog))
    selected = ordered[:q_count]

    questions: list[dict[str, Any]] = []
    for item in selected:
        answer = item["romanization"]
        # Collect distinct distractors from same group first, then full deck
        same_group_pool = [
            it["romanization"]
            for it in items
            if it["romanization"] != answer
        ]
        fallback_pool = [
            it["romanization"]
            for it in full_deck
            if it["romanization"] != answer and it["romanization"] not in same_group_pool
        ]
        # Deduplicate while shuffling
        unique_same = list(dict.fromkeys(same_group_pool))
        random.shuffle(unique_same)
        distractors = unique_same[:3]
        if len(distractors) < 3:
            unique_fb = list(dict.fromkeys(fallback_pool))
            random.shuffle(unique_fb)
            for d in unique_fb:
                if d not in distractors:
                    distractors.append(d)
                if len(distractors) >= 3:
                    break

        options = [answer] + distractors
        random.shuffle(options)

        questions.append(
            {
                "char": item["char"],
                "prompt": f"Select the reading/sound for '{item['char']}'",
                "answer": answer,
                "options": options,
                "ipa": item.get("ipa", ""),
                "example": item.get("example", ""),
                "example_meaning": item.get("example_meaning", ""),
                "forms": item.get("forms"),
                "group": item.get("group", ""),
            }
        )

    return questions
