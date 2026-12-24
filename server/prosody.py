"""Prosody (F0 pitch contour), shadowing comparison, and weak-phoneme drill helpers.

Pure-Python + optional NumPy implementation with zero heavy dependencies.
"""
from __future__ import annotations

import io
import json
import math
import struct
import wave
from pathlib import Path
from typing import Any, Sequence

try:
    import numpy as np
except Exception:  # pragma: no cover - graceful fallback when numpy is unavailable
    np = None  # type: ignore[assignment]


_PACKS_DIR = Path(__file__).resolve().parent.parent / "packs"

_NON_PHONEME_ISSUES = frozenset(
    {
        "no_speech",
        "quiet_or_unclear",
        "pace_fast",
        "pace_slow",
        "mora_timing",
        "extra_sound",
        "extra_word",
    }
)


def _decode_wav_to_mono_float(wav_bytes: bytes) -> tuple[list[float] | Any, int]:
    """Decode PCM WAV bytes into mono float samples in [-1.0, 1.0] and sample rate."""
    if not wav_bytes:
        return ([] if np is None else np.zeros(0, dtype=np.float32)), 16000

    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sample_rate = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)

    if n_frames == 0 or not raw or sample_rate <= 0:
        return ([] if np is None else np.zeros(0, dtype=np.float32)), max(sample_rate, 1)

    if np is not None:
        if sampwidth == 2:
            data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        elif sampwidth == 1:
            data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
        elif sampwidth == 4:
            data = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
        else:
            raise ValueError(f"Unsupported WAV sample width: {sampwidth} bytes")
        if n_channels > 1:
            data = data.reshape(-1, n_channels).mean(axis=1)
        return data, int(sample_rate)

    # Pure-Python fallback
    total_samples = len(raw) // sampwidth
    if sampwidth == 2:
        ints = struct.unpack(f"<{total_samples}h", raw)
        floats = [s / 32768.0 for s in ints]
    elif sampwidth == 1:
        floats = [(b - 128) / 128.0 for b in raw]
    elif sampwidth == 4:
        ints = struct.unpack(f"<{total_samples}i", raw)
        floats = [s / 2147483648.0 for s in ints]
    else:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth} bytes")

    if n_channels > 1:
        mono: list[float] = []
        for i in range(0, len(floats), n_channels):
            chunk = floats[i : i + n_channels]
            mono.append(sum(chunk) / len(chunk))
        floats = mono
    return floats, int(sample_rate)


def _median_list(values: list[float]) -> float:
    s = sorted(values)
    n = len(s)
    mid = n // 2
    if n % 2 == 1:
        return s[mid]
    return 0.5 * (s[mid - 1] + s[mid])


def _percentile_list(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = (q / 100.0) * (len(s) - 1)
    lo = int(math.floor(idx))
    hi = min(len(s) - 1, lo + 1)
    frac = idx - lo
    return s[lo] * (1.0 - frac) + s[hi] * frac


def _frame_f0_numpy(
    samples: Any,
    sample_rate: int,
    fmin: float,
    fmax: float,
) -> list[float | None]:
    """Compute frame-by-frame F0 (Hz or None) using normalized autocorrelation."""
    audio = np.asarray(samples, dtype=np.float32).reshape(-1)
    n = len(audio)
    if n == 0:
        return []

    win = max(64, int(round(0.040 * sample_rate)))
    hop = max(16, int(round(0.010 * sample_rate)))
    if n < win:
        audio = np.pad(audio, (0, win - n))
        n = len(audio)

    n_frames = 1 + (n - win) // hop
    lag_min = max(2, int(math.floor(sample_rate / max(fmax, 1.0))))
    lag_max = min(win - 2, int(math.ceil(sample_rate / max(fmin, 1.0))))
    if lag_max <= lag_min:
        return [None] * n_frames

    # Precompute frame RMS for adaptive voiced/unvoiced energy gating
    idx = np.arange(win)[None, :] + hop * np.arange(n_frames)[:, None]
    frames = audio[idx]
    rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
    p90 = float(np.percentile(rms, 90)) if len(rms) else 0.0
    energy_thr = max(0.005, 0.08 * p90)

    n_fft = 1 << (2 * win - 1).bit_length()
    periodicity_thr = 0.45
    f0_frames: list[float | None] = []

    for i in range(n_frames):
        if rms[i] < energy_thr:
            f0_frames.append(None)
            continue

        x = frames[i].astype(np.float64)
        x = x - np.mean(x)
        energy = float(np.dot(x, x))
        if energy < 1e-10:
            f0_frames.append(None)
            continue

        # Fast exact normalized autocorrelation via FFT + cumulative energy
        spec = np.fft.rfft(x, n=n_fft)
        acf = np.fft.irfft(spec * np.conj(spec), n=n_fft)[:win]
        cs = np.cumsum(x * x)
        lags = np.arange(lag_min, lag_max + 1)
        e1 = cs[win - 1 - lags]
        e2 = cs[win - 1] - cs[lags - 1]
        denom = np.sqrt(np.maximum(e1 * e2, 1e-18))
        nacf = acf[lags] / denom

        max_val = float(np.max(nacf))
        if max_val < periodicity_thr:
            f0_frames.append(None)
            continue

        # Pick first strong local maximum to avoid subharmonic (octave-down) errors
        peak_rel: int | None = None
        peak_cut = max(periodicity_thr, 0.90 * max_val)
        m = len(nacf)
        for k in range(1, m - 1):
            v = nacf[k]
            if v >= peak_cut and v >= nacf[k - 1] and v >= nacf[k + 1]:
                peak_rel = k
                break
        if peak_rel is None:
            peak_rel = int(np.argmax(nacf))

        # Parabolic interpolation for sub-sample lag accuracy
        tau = float(lag_min + peak_rel)
        if 0 < peak_rel < m - 1:
            y0, y1, y2 = float(nacf[peak_rel - 1]), float(nacf[peak_rel]), float(nacf[peak_rel + 1])
            d = y0 - 2.0 * y1 + y2
            if abs(d) > 1e-12:
                delta = max(-0.5, min(0.5, 0.5 * (y0 - y2) / d))
                tau += delta

        hz = sample_rate / tau if tau > 0 else 0.0
        if fmin <= hz <= fmax:
            f0_frames.append(float(hz))
        else:
            f0_frames.append(None)

    return f0_frames


def _frame_f0_python(
    samples: Sequence[float],
    sample_rate: int,
    fmin: float,
    fmax: float,
) -> list[float | None]:
    """Pure-Python fallback for frame-by-frame normalized autocorrelation F0."""
    audio = [float(s) for s in samples]
    n = len(audio)
    if n == 0:
        return []

    win = max(64, int(round(0.040 * sample_rate)))
    hop = max(16, int(round(0.010 * sample_rate)))
    if n < win:
        audio.extend([0.0] * (win - n))
        n = len(audio)

    n_frames = 1 + (n - win) // hop
    lag_min = max(2, int(math.floor(sample_rate / max(fmax, 1.0))))
    lag_max = min(win - 2, int(math.ceil(sample_rate / max(fmin, 1.0))))
    if lag_max <= lag_min:
        return [None] * n_frames

    rms_vals: list[float] = []
    for i in range(n_frames):
        start = i * hop
        frame = audio[start : start + win]
        rms_vals.append(math.sqrt(sum(v * v for v in frame) / win + 1e-12))

    p90 = _percentile_list(rms_vals, 90.0)
    energy_thr = max(0.005, 0.08 * p90)
    periodicity_thr = 0.45
    f0_frames: list[float | None] = []

    for i in range(n_frames):
        if rms_vals[i] < energy_thr:
            f0_frames.append(None)
            continue

        start = i * hop
        frame = audio[start : start + win]
        mean = sum(frame) / win
        x = [v - mean for v in frame]
        cs = [0.0] * win
        acc = 0.0
        for idx_j, val in enumerate(x):
            acc += val * val
            cs[idx_j] = acc
        if acc < 1e-10:
            f0_frames.append(None)
            continue

        nacf: list[float] = []
        for lag in range(lag_min, lag_max + 1):
            num = 0.0
            limit = win - lag
            for j in range(limit):
                num += x[j] * x[j + lag]
            e1 = cs[limit - 1]
            e2 = cs[win - 1] - cs[lag - 1]
            denom = math.sqrt(max(e1 * e2, 1e-18))
            nacf.append(num / denom)

        max_val = max(nacf)
        if max_val < periodicity_thr:
            f0_frames.append(None)
            continue

        peak_cut = max(periodicity_thr, 0.90 * max_val)
        peak_rel: int | None = None
        m = len(nacf)
        for k in range(1, m - 1):
            v = nacf[k]
            if v >= peak_cut and v >= nacf[k - 1] and v >= nacf[k + 1]:
                peak_rel = k
                break
        if peak_rel is None:
            peak_rel = nacf.index(max_val)

        tau = float(lag_min + peak_rel)
        if 0 < peak_rel < m - 1:
            y0, y1, y2 = nacf[peak_rel - 1], nacf[peak_rel], nacf[peak_rel + 1]
            d = y0 - 2.0 * y1 + y2
            if abs(d) > 1e-12:
                delta = max(-0.5, min(0.5, 0.5 * (y0 - y2) / d))
                tau += delta

        hz = sample_rate / tau if tau > 0 else 0.0
        f0_frames.append(hz if fmin <= hz <= fmax else None)

    return f0_frames


def _smooth_isolated_f0(frames: list[float | None]) -> list[float | None]:
    """3-point median filter over voiced triplets to suppress isolated octave spikes."""
    n = len(frames)
    if n < 3:
        return list(frames)
    out = list(frames)
    for i in range(1, n - 1):
        a, b, c = frames[i - 1], frames[i], frames[i + 1]
        if a is not None and b is not None and c is not None:
            out[i] = sorted((a, b, c))[1]
    return out


def _downsample_contour(values: list[float | None], points: int) -> list[float | None]:
    """Downsample/resample a sequence of optional floats into `points` bins."""
    pts = max(1, int(points))
    n = len(values)
    if n == 0:
        return [None] * pts

    out: list[float | None] = []
    if n >= pts:
        for b in range(pts):
            lo = int(math.floor(b * n / pts))
            hi = max(lo + 1, int(math.floor((b + 1) * n / pts)))
            voiced = [v for v in values[lo:hi] if v is not None]
            out.append(round(_median_list(voiced), 2) if voiced else None)
    else:
        for b in range(pts):
            pos = (b * (n - 1) / max(pts - 1, 1)) if pts > 1 else 0.0
            i0 = int(math.floor(pos))
            i1 = min(n - 1, i0 + 1)
            v0, v1 = values[i0], values[i1]
            if v0 is not None and v1 is not None:
                frac = pos - i0
                out.append(round(v0 * (1.0 - frac) + v1 * frac, 2))
            elif v0 is not None:
                out.append(round(v0, 2))
            elif v1 is not None:
                out.append(round(v1, 2))
            else:
                out.append(None)
    return out


def extract_pitch_contour_from_samples(
    samples: Any,
    sample_rate: int = 16000,
    points: int = 48,
    fmin: float = 70.0,
    fmax: float = 450.0,
) -> dict[str, Any]:
    """Extract a speaker-normalized relative-semitone F0 contour from mono float samples."""
    pts = max(1, int(points))
    sr = max(1, int(sample_rate))
    n_samples = len(samples) if samples is not None else 0
    duration_ms = int(round(1000.0 * n_samples / sr)) if n_samples > 0 else 0

    if n_samples == 0:
        return {
            "contour": [None] * pts,
            "median_hz": None,
            "min_hz": None,
            "max_hz": None,
            "duration_ms": 0,
            "voiced_ratio": 0.0,
        }

    if np is not None:
        raw_f0 = _frame_f0_numpy(samples, sr, fmin=fmin, fmax=fmax)
    else:
        raw_f0 = _frame_f0_python(samples, sr, fmin=fmin, fmax=fmax)

    f0_frames = _smooth_isolated_f0(raw_f0)
    voiced_hz = [v for v in f0_frames if v is not None]
    total_frames = len(f0_frames)
    voiced_ratio = round(len(voiced_hz) / total_frames, 3) if total_frames > 0 else 0.0

    if not voiced_hz:
        return {
            "contour": [None] * pts,
            "median_hz": None,
            "min_hz": None,
            "max_hz": None,
            "duration_ms": duration_ms,
            "voiced_ratio": 0.0,
        }

    median_hz = _median_list(voiced_hz)
    min_hz = min(voiced_hz)
    max_hz = max(voiced_hz)

    semitones: list[float | None] = [
        (12.0 * math.log2(v / median_hz)) if (v is not None and v > 0 and median_hz > 0) else None
        for v in f0_frames
    ]
    contour = _downsample_contour(semitones, pts)

    return {
        "contour": contour,
        "median_hz": round(median_hz, 1),
        "min_hz": round(min_hz, 1),
        "max_hz": round(max_hz, 1),
        "duration_ms": duration_ms,
        "voiced_ratio": voiced_ratio,
    }


def extract_pitch_contour(
    wav_bytes: bytes,
    points: int = 48,
    fmin: float = 70.0,
    fmax: float = 450.0,
) -> dict[str, Any]:
    """Extract a speaker-normalized relative-semitone F0 contour from 16-bit PCM WAV bytes."""
    pts = max(1, int(points))
    try:
        samples, sr = _decode_wav_to_mono_float(wav_bytes)
    except Exception:
        return {
            "contour": [None] * pts,
            "median_hz": None,
            "min_hz": None,
            "max_hz": None,
            "duration_ms": 0,
            "voiced_ratio": 0.0,
        }
    return extract_pitch_contour_from_samples(samples, sample_rate=sr, points=pts, fmin=fmin, fmax=fmax)


def _trim_unvoiced_edges(contour: list[float | None]) -> list[float | None]:
    first = next((i for i, v in enumerate(contour) if v is not None), None)
    if first is None:
        return []
    last = max(i for i, v in enumerate(contour) if v is not None)
    return contour[first : last + 1]


def compare_pitch_contours(
    ref_wav: bytes,
    user_wav: bytes,
    points: int = 48,
) -> dict[str, Any]:
    """Compare learner pitch contour against a reference audio clip for shadowing."""
    pts = max(4, int(points))
    ref = extract_pitch_contour(ref_wav, points=pts)
    user = extract_pitch_contour(user_wav, points=pts)

    ref_contour: list[float | None] = ref["contour"]
    user_contour: list[float | None] = user["contour"]
    ref_dur = int(ref["duration_ms"])
    user_dur = int(user["duration_ms"])
    pace_ratio = round(user_dur / ref_dur, 2) if ref_dur > 0 else 1.0

    # Linearly align active voiced spans so slight leading/trailing silence offsets do not penalize
    ref_active = _trim_unvoiced_edges(ref_contour)
    user_active = _trim_unvoiced_edges(user_contour)

    if not ref_active or not user_active:
        return {
            "score": 0.0,
            "ref_contour": ref_contour,
            "user_contour": user_contour,
            "ref_duration_ms": ref_dur,
            "user_duration_ms": user_dur,
            "pace_ratio": pace_ratio,
            "feedback": "Not enough voiced speech detected to compare pitch. Speak clearly and closer to the mic.",
        }

    ref_aligned = _downsample_contour(ref_active, pts)
    user_aligned = _downsample_contour(user_active, pts)

    paired = [
        (r, u)
        for r, u in zip(ref_aligned, user_aligned)
        if r is not None and u is not None
    ]

    if len(paired) < 3:
        return {
            "score": 0.0,
            "ref_contour": ref_contour,
            "user_contour": user_contour,
            "ref_duration_ms": ref_dur,
            "user_duration_ms": user_dur,
            "pace_ratio": pace_ratio,
            "feedback": "Too few overlapping voiced frames to compare intonation. Try matching the full phrase.",
        }

    rs = [p[0] for p in paired]
    us = [p[1] for p in paired]
    n = len(paired)
    mean_r = sum(rs) / n
    mean_u = sum(us) / n
    var_r = sum((v - mean_r) ** 2 for v in rs) / n
    var_u = sum((v - mean_u) ** 2 for v in us) / n
    std_r = math.sqrt(var_r)
    std_u = math.sqrt(var_u)

    mae = sum(abs(r - u) for r, u in paired) / n
    mae_score = max(0.0, 1.0 - mae / 6.0)

    if std_r < 0.25 and std_u < 0.25:
        # Both contours are flat/steady tones
        corr_score = 1.0
    elif std_r < 0.25 or std_u < 0.25:
        # One is flat while the other moves noticeably
        corr_score = 0.25
    else:
        cov = sum((r - mean_r) * (u - mean_u) for r, u in paired) / n
        pearson = max(-1.0, min(1.0, cov / (std_r * std_u)))
        corr_score = max(0.0, (pearson + 1.0) / 2.0)

    raw_score = 100.0 * (0.60 * corr_score + 0.40 * mae_score)
    score = round(max(0.0, min(100.0, raw_score)), 1)

    # Concise shadowing feedback
    if score >= 85.0:
        fb = "Great pitch match! Your intonation contour closely tracks the reference."
    elif score >= 65.0:
        fb = "Good overall contour. Listen once more for the main pitch rise/fall peaks."
    elif score >= 40.0:
        fb = "Partial pitch match. Focus on mirroring where the voice rises and drops."
    else:
        fb = "Pitch contour diverged from the reference. Slow down and exaggerate the rise/fall shape."

    if ref_dur > 0:
        if pace_ratio < 0.72:
            fb += f" You spoke noticeably faster than the reference ({pace_ratio:.2f}x duration)."
        elif pace_ratio > 1.38:
            fb += f" You spoke slower than the reference ({pace_ratio:.2f}x duration)."

    return {
        "score": score,
        "ref_contour": ref_contour,
        "user_contour": user_contour,
        "ref_duration_ms": ref_dur,
        "user_duration_ms": user_dur,
        "pace_ratio": pace_ratio,
        "feedback": fb,
    }


def _clamp01(val: float) -> float:
    return round(max(0.0, min(1.0, float(val))), 3)


def _score_to_conf(raw: Any, default: float = 0.7) -> float:
    if raw is None:
        return default
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return default
    if v > 1.0:
        v = v / 100.0
    return _clamp01(v)


def extract_phoneme_observations(pron_result: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract normalized per-phoneme observations from a pronunciation result dict.

    Returns a list of ``{"phoneme": str, "is_error": bool, "confidence": float}``
    records suitable for persistence via ``db.record_phoneme_stats(lang, observations)``.
    """
    if not isinstance(pron_result, dict):
        return []

    observations: list[dict[str, Any]] = []
    seen_index: dict[str, int] = {}

    def _add(phoneme: str, is_error: bool, confidence: float) -> None:
        p = (phoneme or "").strip()
        if not p:
            return
        conf = _clamp01(confidence)
        observations.append({"phoneme": p, "is_error": bool(is_error), "confidence": conf})
        seen_index[p] = len(observations) - 1

    # 1. Explicit phoneme_scores (e.g. IPA / acoustic phoneme backends)
    phoneme_scores = pron_result.get("phoneme_scores")
    if isinstance(phoneme_scores, list):
        for item in phoneme_scores:
            if not isinstance(item, dict):
                continue
            p = str(item.get("phoneme") or item.get("ipa") or item.get("kana") or "").strip()
            if not p:
                continue
            conf = _score_to_conf(item.get("confidence", item.get("score")), default=0.75)
            if "is_error" in item:
                is_err = bool(item["is_error"])
            elif item.get("issue"):
                is_err = True
            else:
                is_err = conf < 0.65
            _add(p, is_err, conf)

    # 2. Mora-level scores (Kotoba Wav2Vec2 & ProsodicIPABackend standard report)
    mora_list = pron_result.get("mora")
    if not observations and isinstance(mora_list, list):
        for m in mora_list:
            if not isinstance(m, dict):
                continue
            p = str(m.get("ipa") or m.get("kana") or m.get("romaji") or "").strip()
            if not p:
                continue
            raw_score = m.get("score") if m.get("score") is not None else m.get("kana_score")
            conf = _score_to_conf(raw_score, default=0.75)
            is_err = bool(m.get("issue")) or (raw_score is not None and conf < 0.65)
            _add(p, is_err, conf)

    # 3. Alignment diffs
    diffs = pron_result.get("diffs")
    if isinstance(diffs, list):
        for d in diffs:
            if not isinstance(d, dict):
                continue
            op = str(d.get("op") or d.get("type") or "").strip().lower()
            p = str(d.get("phoneme") or d.get("expected") or d.get("target") or "").strip()
            if not p:
                continue
            is_err = op not in ("eq", "match", "ok", "")
            conf = _score_to_conf(d.get("confidence", d.get("score")), default=(0.35 if is_err else 0.9))
            if p in seen_index:
                if is_err:
                    observations[seen_index[p]]["is_error"] = True
                    observations[seen_index[p]]["confidence"] = min(observations[seen_index[p]]["confidence"], conf)
            else:
                _add(p, is_err, conf)

    # 4. Mistakes / issues (upgrade existing observations or append new error records)
    for key in ("mistakes", "issues"):
        items = pron_result.get(key)
        if not isinstance(items, list):
            continue
        for it in items:
            if not isinstance(it, dict):
                continue
            typ = str(it.get("type") or "").strip().lower()
            if typ in _NON_PHONEME_ISSUES:
                continue
            p = str(it.get("phoneme") or it.get("ipa") or it.get("kana") or it.get("pattern") or typ).strip()
            if not p:
                continue
            sev = str(it.get("severity") or "medium").strip().lower()
            err_conf = 0.25 if sev == "high" else (0.45 if sev == "medium" else 0.6)
            if p in seen_index:
                observations[seen_index[p]]["is_error"] = True
                observations[seen_index[p]]["confidence"] = min(observations[seen_index[p]]["confidence"], err_conf)
            else:
                _add(p, True, err_conf)

    return observations


def _load_pack_phonetics_fallback(lang: str) -> dict[str, Any]:
    """Load minimal_pairs and phonology from packs/<lang> when pack_data is omitted."""
    code = (lang or "ja").strip().lower()
    pack_dir = _PACKS_DIR / code
    data: dict[str, Any] = {"minimal_pairs": [], "phonetic_drills": [], "phonology": {}}
    if not pack_dir.is_dir():
        return data
    mp_path = pack_dir / "minimal_pairs.json"
    if mp_path.is_file():
        try:
            loaded = json.loads(mp_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                data["minimal_pairs"] = loaded
        except Exception:
            pass
    ph_path = pack_dir / "phonology.json"
    if ph_path.is_file():
        try:
            loaded = json.loads(ph_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data["phonology"] = loaded
        except Exception:
            pass
    return data


def _extract_pack_collections(lang: str, pack_data: Any | None) -> tuple[list[dict], list[dict], list[dict]]:
    if pack_data is None:
        fb = _load_pack_phonetics_fallback(lang)
        return fb["minimal_pairs"], fb["phonetic_drills"], list(fb["phonology"].get("patterns", []))

    if isinstance(pack_data, dict):
        minimal_pairs = list(pack_data.get("minimal_pairs") or [])
        phonetic_drills = list(pack_data.get("phonetic_drills") or [])
        phonology = pack_data.get("phonology") or {}
        patterns = list(phonology.get("patterns") or []) if isinstance(phonology, dict) else []
        return minimal_pairs, phonetic_drills, patterns

    # Support LanguagePack objects directly
    minimal_pairs = list(getattr(pack_data, "minimal_pairs", None) or [])
    phonetic_drills = list(getattr(pack_data, "phonetic_drills", None) or [])
    phonology = getattr(pack_data, "phonology", None) or {}
    patterns = list(phonology.get("patterns") or []) if isinstance(phonology, dict) else []
    return minimal_pairs, phonetic_drills, patterns


def build_weak_phoneme_drill(
    lang: str,
    weak_phonemes: list[dict[str, Any]],
    pack_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a targeted 2-minute pronunciation drill for a learner's weakest phonemes."""
    code = (lang or "ja").strip().lower()
    minimal_pairs, phonetic_drills, patterns = _extract_pack_collections(code, pack_data)

    # Normalize weak phoneme entries (top 5)
    targets: list[dict[str, Any]] = []
    search_tokens: list[str] = []
    for item in (weak_phonemes or [])[:5]:
        if isinstance(item, str):
            p = item.strip()
            if p:
                targets.append({"phoneme": p, "error_rate": 1.0, "attempts": 1, "errors": 1})
                search_tokens.append(p.lower())
        elif isinstance(item, dict):
            p = str(item.get("phoneme") or item.get("pattern") or "").strip()
            if not p:
                continue
            attempts = int(item.get("attempts", item.get("total", 0)) or 0)
            errors = int(item.get("errors", 0) or 0)
            err_rate = item.get("error_rate")
            if err_rate is None:
                err_rate = round(errors / attempts, 3) if attempts > 0 else 0.0
            targets.append(
                {
                    "phoneme": p,
                    "error_rate": round(float(err_rate), 3),
                    "attempts": attempts,
                    "errors": errors,
                }
            )
            search_tokens.append(p.lower())

    def _matches_blob(blob: str) -> bool:
        low = blob.lower()
        return any(tok in low for tok in search_tokens if tok)

    # Match phonetic drills from pack
    matched_drills: list[dict[str, Any]] = []
    for d in phonetic_drills:
        if not isinstance(d, dict):
            continue
        blob = json.dumps(d, ensure_ascii=False)
        if not search_tokens or _matches_blob(blob):
            matched_drills.append(d)
        if len(matched_drills) >= 6:
            break

    # Match minimal pairs from pack
    matched_pairs: list[dict[str, Any]] = []
    for mp in minimal_pairs:
        if not isinstance(mp, dict):
            continue
        a = mp.get("a") or {}
        b = mp.get("b") or {}
        blob = " ".join(
            str(x)
            for x in (
                mp.get("id", ""),
                mp.get("pattern", ""),
                mp.get("contrast", ""),
                mp.get("note", ""),
                a.get("text", ""),
                a.get("reading", ""),
                a.get("ipa", ""),
                b.get("text", ""),
                b.get("reading", ""),
                b.get("ipa", ""),
            )
        )
        if not search_tokens or _matches_blob(blob):
            matched_pairs.append(mp)
        if len(matched_pairs) >= 6:
            break

    # Fall back to first 3 pack minimal pairs if none matched specifically
    if not matched_pairs and minimal_pairs:
        matched_pairs = [mp for mp in minimal_pairs[:3] if isinstance(mp, dict)]

    # Look up articulation cues from phonology patterns
    cues_by_token: dict[str, str] = {}
    for pat in patterns:
        if not isinstance(pat, dict):
            continue
        cue = str(pat.get("articulation_cue") or "").strip()
        if not cue:
            continue
        pat_blob = " ".join(
            [
                str(pat.get("id", "")),
                str(pat.get("contrast", "")),
                str(pat.get("name", "")),
                " ".join(str(t) for t in (pat.get("ipa_targets") or [])),
            ]
        ).lower()
        for tok in search_tokens:
            if tok and tok in pat_blob and tok not in cues_by_token:
                cues_by_token[tok] = cue

    # Build 2-minute practice prompts
    prompts: list[dict[str, Any]] = []
    for t in targets:
        p = t["phoneme"]
        cue = cues_by_token.get(p.lower(), f"Slow down and articulate '{p}' cleanly, then repeat at natural speed.")
        prompts.append(
            {
                "phoneme": p,
                "focus": f"Target sound: {p}",
                "cue": cue,
                "reps": 3,
                "instruction": f"Repeat a phrase containing '{p}' 3 times slowly, then shadow the reference audio.",
            }
        )

    for mp in matched_pairs[:3]:
        a_txt = (mp.get("a") or {}).get("text", "")
        b_txt = (mp.get("b") or {}).get("text", "")
        if a_txt and b_txt:
            prompts.append(
                {
                    "phoneme": mp.get("pattern") or mp.get("contrast") or "",
                    "focus": f"Contrast: {a_txt} vs {b_txt}",
                    "cue": mp.get("note") or f"Alternate cleanly between {a_txt} and {b_txt}.",
                    "reps": 4,
                    "instruction": f"Say '{a_txt}' then '{b_txt}' back-to-back 4 times, keeping the contrast crisp.",
                }
            )

    if not prompts:
        prompts.append(
            {
                "phoneme": "",
                "focus": "General shadowing warmup",
                "cue": "Listen closely to the reference rhythm and pitch contour, then echo immediately.",
                "reps": 3,
                "instruction": "Shadow 3 short phrases at natural pace.",
            }
        )

    target_labels = [t["phoneme"] for t in targets]
    summary = (
        f"2-minute targeted drill for {', '.join(target_labels)} ({len(matched_pairs)} minimal pairs, {len(prompts)} steps)."
        if target_labels
        else f"2-minute pronunciation warmup ({len(matched_pairs)} minimal pairs)."
    )

    return {
        "lang": code,
        "duration_seconds": 120,
        "target_phonemes": targets,
        "minimal_pairs": matched_pairs,
        "phonetic_drills": matched_drills,
        "practice_prompts": prompts,
        "summary": summary,
    }
