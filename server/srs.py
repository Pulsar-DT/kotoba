"""Spaced repetition (FSRS-4.5) scheduler & lemma matching for Kotoba vocabulary cards."""
from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

VALID_GRADES = ("again", "hard", "good", "easy")
GRADE_RATING = {
    "again": 1,
    "hard": 2,
    "good": 3,
    "easy": 4,
}

# Standard FSRS-4.5 default weights (open-spaced-repetition)
FSRS_W = (
    0.4072, 1.1829, 3.1262, 15.4722,  # w0..w3: initial stability for ratings 1..4
    7.2102, 0.5316, 1.0651, 0.0234,   # w4..w7: difficulty params
    1.6160, 0.1544, 1.0824,           # w8..w10: recall stability params
    1.9813, 0.0953, 0.2975, 2.2042,   # w11..w14: lapse stability params
    0.2407, 2.9466,                   # w15..w16: hard penalty, easy bonus
)
FSRS_DECAY = -0.5
FSRS_FACTOR = 19.0 / 81.0


@dataclass
class SRSState:
    ease: float = 2.5
    interval_days: float = 0.0
    reps: int = 0
    lapses: int = 0
    due_at: str = ""
    last_reviewed_at: str = ""
    stability: float = 0.0
    difficulty: float = 5.0


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_iso(ts: str) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _fsrs_retrievability(elapsed_days: float, stability: float) -> float:
    if stability <= 0.0:
        return 0.0
    return (1.0 + FSRS_FACTOR * max(0.0, elapsed_days) / stability) ** FSRS_DECAY


def _fsrs_next_interval(stability: float, desired_retention: float = 0.9) -> float:
    raw = (stability / FSRS_FACTOR) * (desired_retention ** (1.0 / FSRS_DECAY) - 1.0)
    return max(1.0, round(raw, 2))


def schedule_review(
    grade: str,
    ease: float = 2.5,
    interval_days: float = 0.0,
    reps: int = 0,
    lapses: int = 0,
    now: datetime | None = None,
    stability: float = 0.0,
    difficulty: float = 5.0,
    last_reviewed_at: str = "",
    desired_retention: float = 0.9,
) -> SRSState:
    """Compute the next FSRS-4.5 SRS state for a card given grade in VALID_GRADES.

    Maintains ``ease`` in sync for backward compatibility with older clients.
    """
    g = (grade or "").strip().lower()
    if g not in GRADE_RATING:
        raise ValueError(f"Invalid SRS grade {grade!r}; expected one of {VALID_GRADES}")
    rating = GRADE_RATING[g]
    ts = now or utc_now()
    ease = max(1.3, float(ease))
    interval_days = max(0.0, float(interval_days))
    reps = max(0, int(reps))
    lapses = max(0, int(lapses))
    s = max(0.0, float(stability))
    d = _clamp(float(difficulty), 1.0, 10.0)

    # Seed stability from legacy SM-2 interval_days if migrating an existing card
    if s <= 0.0 and interval_days > 0.0:
        s = max(0.5, interval_days)

    if reps == 0 or s <= 0.0:
        # First review: initialize stability and difficulty from FSRS-4.5 w0..w5
        s = FSRS_W[rating - 1]
        d = _clamp(FSRS_W[4] - math.exp(FSRS_W[5] * (rating - 1)) + 1.0, 1.0, 10.0)
        if g == "again":
            reps = 0
            lapses += 1
            interval_days = 0.0
            ease = max(1.3, round(ease - 0.20, 3))
            due = ts + timedelta(minutes=10)
        else:
            reps = 1
            interval_days = _fsrs_next_interval(s, desired_retention)
            if g == "hard":
                interval_days = max(1.0, round(interval_days * 0.85, 2))
            elif g == "easy":
                interval_days = max(3.0, round(interval_days, 2))
            ease = round(_clamp(ease + (0.15 if g == "easy" else (0.0 if g == "good" else -0.1)), 1.3, 3.2), 3)
            due = ts + timedelta(days=interval_days)
    else:
        prev_dt = _parse_iso(last_reviewed_at)
        elapsed = max(0.0, (ts - prev_dt).total_seconds() / 86400.0) if prev_dt else max(1.0, interval_days)
        r = _fsrs_retrievability(elapsed, s)
        # Update difficulty with mean reversion toward initial easy difficulty
        d0_good = _clamp(FSRS_W[4] - math.exp(FSRS_W[5] * 2.0) + 1.0, 1.0, 10.0)
        d_next = d - FSRS_W[6] * (rating - 3)
        d = _clamp(FSRS_W[7] * d0_good + (1.0 - FSRS_W[7]) * d_next, 1.0, 10.0)

        if g == "again":
            reps = 0
            lapses += 1
            s = max(
                0.2,
                FSRS_W[11]
                * (d ** (-FSRS_W[12]))
                * (((s + 1.0) ** FSRS_W[13]) - 1.0)
                * math.exp(FSRS_W[14] * (1.0 - r)),
            )
            interval_days = 0.0
            ease = max(1.3, round(ease - 0.20, 3))
            due = ts + timedelta(minutes=10)
        else:
            hard_pen = FSRS_W[15] if g == "hard" else 1.0
            easy_bon = FSRS_W[16] if g == "easy" else 1.0
            gain = (
                math.exp(FSRS_W[8])
                * (11.0 - d)
                * (s ** (-FSRS_W[9]))
                * (math.exp(FSRS_W[10] * (1.0 - r)) - 1.0)
                * hard_pen
                * easy_bon
            )
            s = max(s + 0.1, s * (1.0 + gain))
            reps += 1
            interval_days = max(round(interval_days + 1.0, 2), _fsrs_next_interval(s, desired_retention))
            ease = round(_clamp(3.2 - (d - 1.0) * 0.2, 1.3, 3.2), 3)
            due = ts + timedelta(days=interval_days)

    return SRSState(
        ease=ease,
        interval_days=round(interval_days, 2),
        reps=reps,
        lapses=lapses,
        due_at=iso_utc(due),
        last_reviewed_at=iso_utc(ts),
        stability=round(s, 3),
        difficulty=round(d, 3),
    )


def card_status(reps: int, interval_days: float, due_at: str, now: datetime | None = None) -> str:
    """Return 'new', 'due', 'learning', or 'mastered'."""
    if reps == 0 and interval_days == 0:
        return "new"
    if interval_days >= 21.0:
        if due_at and due_at <= iso_utc(now or utc_now()):
            return "due"
        return "mastered"
    if not due_at or due_at <= iso_utc(now or utc_now()):
        return "due"
    return "learning"


def _strip_accents(text: str) -> str:
    nfd = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")


_JA_SUFFIXES = (
    "ませんでした", "ています", "ていた", "ている", "ました", "ません", "なかった",
    "かった", "ます", "ない", "たい", "です", "て", "た", "で", "だ",
)
_JA_BASE_ENDINGS = ("る", "う", "く", "す", "つ", "ぬ", "ぶ", "む", "い")
_EU_SUFFIXES = ("ciones", "ments", "iendo", "ando", "ing", "ed", "es", "en", "er", "ar", "ir", "s", "e", "n")


def lemma_candidates(word: str, lang: str = "ja") -> list[str]:
    """Return normalized candidate base forms for lightweight lemmatized SRS matching."""
    raw = unicodedata.normalize("NFKC", (word or "").strip())
    if not raw:
        return []
    cands: list[str] = [raw]
    low = raw.lower()
    if low not in cands:
        cands.append(low)

    code = (lang or "ja").strip().lower()
    if code == "ja":
        for suf in _JA_SUFFIXES:
            if raw.endswith(suf) and len(raw) > len(suf):
                stem = raw[: -len(suf)]
                if stem not in cands:
                    cands.append(stem)
                for end in _JA_BASE_ENDINGS:
                    cand = stem + end
                    if cand not in cands:
                        cands.append(cand)
                break
    else:
        ascii_low = _strip_accents(low)
        if ascii_low and ascii_low not in cands:
            cands.append(ascii_low)
        for base in (low, ascii_low):
            for suf in _EU_SUFFIXES:
                if base.endswith(suf) and len(base) - len(suf) >= 3:
                    stem = base[: -len(suf)]
                    if stem not in cands:
                        cands.append(stem)
                    for inf in ("ar", "er", "ir", "e"):
                        if stem + inf not in cands:
                            cands.append(stem + inf)
    return cands
