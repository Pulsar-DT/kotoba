"""Pack-agnostic transcript-based speaking feedback for Kotoba.

This is intentionally modest: for language packs without a dedicated acoustic
pronunciation model it compares Whisper's transcript with the target sentence
at the word level and reports concrete mismatches. It never claims acoustic
measurements, mora timing or phoneme scores.
"""
from __future__ import annotations

import re
import unicodedata

import numpy as np

WORD_RE = re.compile(r"[^\W_]+(?:['’\-][^\W_]+)*", re.UNICODE)


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").lower()


def _words(text: str) -> list[str]:
    return WORD_RE.findall(_normalize(text))


def _align(a: list[str], b: list[str]) -> list[tuple[str, str | None, str | None]]:
    n, m = len(a), len(b)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        dp[i][0] = i
    for j in range(m + 1):
        dp[0][j] = j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            dp[i][j] = min(dp[i - 1][j] + 1, dp[i][j - 1] + 1, dp[i - 1][j - 1] + cost)
    ops: list[tuple[str, str | None, str | None]] = []
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and dp[i][j] == dp[i - 1][j - 1] + (0 if a[i - 1] == b[j - 1] else 1):
            ops.append(("eq" if a[i - 1] == b[j - 1] else "sub", a[i - 1], b[j - 1]))
            i -= 1
            j -= 1
        elif i > 0 and dp[i][j] == dp[i - 1][j] + 1:
            ops.append(("del", a[i - 1], None))
            i -= 1
        else:
            ops.append(("ins", None, b[j - 1]))
            j -= 1
    return ops[::-1]


class TranscriptAnalyzer:
    """Word-level comparison of target text and ASR transcript."""

    engine = "transcript"

    def analyze(self, audio16: np.ndarray, target_text: str | None, heard: str,
                asr_confidence: float | None = None, free_mode: bool = False) -> dict:
        audio16 = np.asarray(audio16, dtype=np.float32)
        duration = len(audio16) / 16000.0
        heard_clean = (heard or "").strip()
        target_clean = (target_text or "").strip()
        heard_words = _words(heard_clean)
        duration_ms = int(duration * 1000)
        base = {
            "target": target_text,
            "kana": "",
            "heard": heard_clean,
            "mora": [],
            "fluency": {
                "duration_ms": duration_ms,
                "speech_ms": duration_ms if heard_words else 0,
                "mora_per_second": round(len(heard_words) / max(duration, 0.2), 1) if heard_words else 0.0,
                "pause_count": 0,
                "longest_pause_ms": 0,
                "base_mora_ms": 0,
            },
            "asr_confidence": asr_confidence,
            "greedy_kana": "",
            "engine": "transcript",
            "mode": "free" if free_mode else "target",
        }
        if free_mode:
            if not heard_words:
                return {
                    **base,
                    "score": None,
                    "issues": [{
                        "type": "no_speech", "severity": "high", "kana": "", "romaji": "",
                        "hint": "No speech was detected. Try again a little closer to the microphone.", "start_ms": 0,
                    }],
                }
            issues = []
            if asr_confidence is not None and asr_confidence < 0.45:
                issues.append({
                    "type": "quiet_or_unclear", "severity": "low", "kana": "", "romaji": "",
                    "hint": "The words were recognized, but the audio was quiet or unclear. Move closer to the microphone and speak a little louder.",
                    "start_ms": 0,
                })
            score = int(round(max(0.0, min(100.0, (asr_confidence if asr_confidence is not None else 0.8) * 100.0))))
            return {**base, "score": score, "issues": issues}

        target_words = _words(target_clean)
        if not heard_words:
            return {
                **base,
                "score": 0,
                "known_words": len(target_words),
                "matched_words": 0,
                "issues": [{
                    "type": "no_speech", "severity": "high", "kana": "", "romaji": "",
                    "hint": "Nothing was recognized. Tap the mic and read the target sentence aloud.", "start_ms": 0,
                }],
            }
        if not target_words:
            return {**base, "score": None, "issues": []}
        ops = _align(target_words, heard_words)
        issues: list[dict] = []
        matched = 0
        errors = 0
        for op, want, got in ops:
            if op == "eq":
                matched += 1
                continue
            errors += 1
            if len(issues) >= 4:
                continue
            if op == "sub":
                issues.append({
                    "type": "word_substitution", "severity": "medium", "kana": want or "", "romaji": "",
                    "hint": f"Expected “{want}”, but speech recognition heard “{got}”. Slow down and say “{want}” clearly.",
                    "start_ms": 0, "observed": got,
                })
            elif op == "del":
                issues.append({
                    "type": "dropped_word", "severity": "medium", "kana": want or "", "romaji": "",
                    "hint": f"“{want}” was not heard. Make sure you pronounce the whole word.",
                    "start_ms": 0,
                })
            else:
                issues.append({
                    "type": "extra_word", "severity": "low", "kana": got or "", "romaji": "",
                    "hint": f"An extra word (“{got}”) was heard. Keep the sentence rhythm steady and stick to the target.",
                    "start_ms": 0,
                })
        denom = max(len(target_words), len(heard_words), 1)
        accuracy = max(0.0, min(1.0, 1.0 - errors / denom))
        score = int(round(100.0 * accuracy))
        if asr_confidence is not None and asr_confidence < 0.45:
            score = min(score, 60)
            if not any(i["type"] == "quiet_or_unclear" for i in issues):
                issues.append({
                    "type": "quiet_or_unclear", "severity": "low", "kana": "", "romaji": "",
                    "hint": "The audio was quiet or unclear. Move closer to the microphone and speak a little louder.",
                    "start_ms": 0,
                })
        return {
            **base,
            "score": int(max(0, min(100, score))),
            "known_words": len(target_words),
            "matched_words": matched,
            "issues": issues,
        }
