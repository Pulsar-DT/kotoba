"""Spaced repetition (SM-2) scheduler for Kotoba vocabulary cards."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

VALID_GRADES = ("again", "hard", "good", "easy")
GRADE_QUALITY = {
    "again": 1,
    "hard": 3,
    "good": 4,
    "easy": 5,
}


@dataclass
class SRSState:
    ease: float = 2.5
    interval_days: float = 0.0
    reps: int = 0
    lapses: int = 0
    due_at: str = ""
    last_reviewed_at: str = ""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def schedule_review(
    grade: str,
    ease: float = 2.5,
    interval_days: float = 0.0,
    reps: int = 0,
    lapses: int = 0,
    now: datetime | None = None,
) -> SRSState:
    """Compute the next SM-2 SRS state for a card given grade in VALID_GRADES."""
    g = (grade or "").strip().lower()
    if g not in GRADE_QUALITY:
        raise ValueError(f"Invalid SRS grade {grade!r}; expected one of {VALID_GRADES}")
    q = GRADE_QUALITY[g]
    ts = now or utc_now()
    ease = max(1.3, float(ease))
    interval_days = max(0.0, float(interval_days))
    reps = max(0, int(reps))
    lapses = max(0, int(lapses))

    if g == "again":
        reps = 0
        lapses += 1
        interval_days = 0.0
        ease = max(1.3, ease - 0.20)
        due = ts + timedelta(minutes=10)
    else:
        if reps == 0:
            interval_days = 1.0 if g != "easy" else 3.0
        elif reps == 1:
            interval_days = 3.0 if g == "hard" else (6.0 if g == "good" else 8.0)
        else:
            mult = ease
            if g == "hard":
                mult = max(1.2, ease * 0.8)
            elif g == "easy":
                mult = ease * 1.3
            interval_days = max(1.0, round(interval_days * mult, 2))
        reps += 1
        # Standard SM-2 ease update
        ease = ease + (0.1 - (5 - q) * (0.08 + (5 - q) * 0.02))
        ease = round(max(1.3, min(3.2, ease)), 3)
        due = ts + timedelta(days=interval_days)

    return SRSState(
        ease=ease,
        interval_days=round(interval_days, 2),
        reps=reps,
        lapses=lapses,
        due_at=iso_utc(due),
        last_reviewed_at=iso_utc(ts),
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
