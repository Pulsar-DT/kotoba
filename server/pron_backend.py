"""Pluggable PronunciationBackend abstraction for Kotoba.

Backends:
- ``Wav2Vec2Backend``: wraps the existing hiragana CTC ``PronunciationAnalyzer``.
- ``ProsodicIPABackend``: production-ready adapter for a timestamped 123-token
  prosodic-IPA posterior model (pluggable callable, ``module:attr`` spec via
  ``KOTOBA_IPA_MODEL_SPEC``, or HTTP endpoint via ``KOTOBA_IPA_URL``). Consumes
  frame-level ``{timestamp_ms, top_k, f0_hz, energy}`` distributions and applies
  declarative ``pack.phonology`` rules to emit the exact Kotoba report contract.
"""
from __future__ import annotations

import base64
import importlib
import json
import math
import os
import re
import unicodedata
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np

from server.packs import LanguagePack, PackRegistry, get_default_registry

IPA_LENGTH_MARK = "ː"
CHAO_TONE_BARS = frozenset("˥˦˧˨˩")
PITCH_MARKERS = frozenset("˥˦˧˨˩ꜜˈ")
SILENCE_TOKENS = frozenset({"", "<blank>", "<pad>", "<sil>", "sil", "sp", "|", "_"})
IPA_VOWELS = frozenset("aeiouɯɑæɛɪɔʊəøœyɨʉɤʌɒ")
IPA_OBSTRUENTS = frozenset("ptkbdgfszvɕʑʃʒθðɸβxɣχʁhɦ")
PUNCT_RE = re.compile(r"[\s、。，．！？!?.,・「」『』（）()\[\]【】…—–\-~〜:;：；\"'“”‘’]")


class PronunciationBackend(ABC):
    """Abstract interface for all Kotoba pronunciation assessment backends."""

    @abstractmethod
    def analyze(
        self,
        audio: np.ndarray,
        target: str | None,
        heard: str,
        asr_confidence: float = 1.0,
        free_mode: bool = False,
        lang: str = "ja",
    ) -> dict[str, Any]:
        """Analyze learner audio and return a Kotoba pronunciation report dict."""


class Wav2Vec2Backend(PronunciationBackend):
    """Wraps the existing Japanese hiragana CTC ``PronunciationAnalyzer``."""

    def __init__(
        self,
        analyzer: Any | None = None,
        model_dir: str | None = None,
        device: str | None = None,
        prefer_gpu: bool = True,
    ) -> None:
        self._analyzer = analyzer
        self._model_dir = model_dir or os.environ.get("KOTOBA_PRON_MODEL_DIR", "")
        self._device = device
        self._prefer_gpu = prefer_gpu

    def _get_analyzer(self) -> Any:
        if self._analyzer is None:
            if not self._model_dir:
                raise RuntimeError(
                    "Wav2Vec2Backend requires either an `analyzer` instance or `model_dir` / KOTOBA_PRON_MODEL_DIR."
                )
            from server.pronunciation import PronunciationAnalyzer

            self._analyzer = PronunciationAnalyzer(
                self._model_dir,
                device=self._device,
                prefer_gpu=self._prefer_gpu,
            )
        return self._analyzer

    def analyze(
        self,
        audio: np.ndarray,
        target: str | None,
        heard: str,
        asr_confidence: float = 1.0,
        free_mode: bool = False,
        lang: str = "ja",
    ) -> dict[str, Any]:
        if lang.lower() != "ja":
            audio16 = np.asarray(audio, dtype=np.float32)
            dur_ms = int(round(len(audio16) / 16000.0 * 1000.0))
            return {
                "score": None,
                "target": target,
                "kana": target or heard or "",
                "heard": heard,
                "mora": [],
                "issues": [
                    {
                        "type": "unsupported_language",
                        "severity": "low",
                        "kana": "",
                        "romaji": "",
                        "hint": f"Wav2Vec2Backend only supports Japanese ('ja'); switch KOTOBA_PRON_BACKEND=prosodic_ipa for '{lang}'.",
                        "start_ms": 0,
                    }
                ],
                "fluency": {
                    "duration_ms": dur_ms,
                    "speech_ms": 0,
                    "mora_per_second": 0.0,
                    "pause_count": 0,
                    "longest_pause_ms": 0,
                    "base_mora_ms": 0,
                },
                "asr_confidence": asr_confidence,
                "mode": "free" if free_mode else "target",
                "backend": "wav2vec2",
                "lang": lang,
            }
        report = self._get_analyzer().analyze(
            audio,
            target,
            heard,
            asr_confidence=asr_confidence,
            free_mode=free_mode,
        )
        report.setdefault("backend", "wav2vec2")
        report.setdefault("lang", lang)
        return report


@dataclass
class _IPASegment:
    ipa: str
    base_ipa: str
    start_ms: int
    end_ms: int
    center_ms: int
    duration_ms: int
    peak_prob: float
    mean_prob: float
    alt_probs: dict[str, float] = field(default_factory=dict)
    f0_mean_hz: float | None = None
    energy_mean: float | None = None
    has_length_mark: bool = False
    is_geminate: bool = False
    tone_bars: list[str] = field(default_factory=list)
    score: float = 100.0
    issues: list[dict[str, Any]] = field(default_factory=list)


def _strip_prosody(token: str) -> str:
    return "".join(ch for ch in token if ch not in PITCH_MARKERS and ch != IPA_LENGTH_MARK)


def _is_vowel_ipa(token: str) -> bool:
    base = _strip_prosody(token)
    return bool(base) and any(ch in IPA_VOWELS for ch in base)


def _is_obstruent_ipa(token: str) -> bool:
    base = _strip_prosody(token)
    return bool(base) and base[0] in IPA_OBSTRUENTS


def _normalize_frame(raw: dict[str, Any], default_ts: int) -> dict[str, Any]:
    ts = int(round(float(raw.get("timestamp_ms", default_ts))))
    raw_top_k = raw.get("top_k") or []
    top_k: list[tuple[str, float]] = []
    for item in raw_top_k:
        if isinstance(item, dict):
            tok = str(item.get("token", ""))
            prob = float(item.get("prob", 0.0))
        else:
            tok = str(item[0])
            prob = float(item[1])
        top_k.append((tok, round(prob, 5)))
    top_k.sort(key=lambda x: x[1], reverse=True)
    f0 = raw.get("f0_hz")
    energy = raw.get("energy")
    return {
        "timestamp_ms": ts,
        "top_k": top_k,
        "f0_hz": float(f0) if f0 is not None else None,
        "energy": float(energy) if energy is not None else None,
    }


def _load_callable_from_spec(spec: str) -> Callable[..., Any]:
    if ":" not in spec:
        raise ValueError(f"KOTOBA_IPA_MODEL_SPEC must be 'module.path:callable', got {spec!r}")
    mod_name, attr_name = spec.split(":", 1)
    mod = importlib.import_module(mod_name)
    fn = getattr(mod, attr_name)
    if not callable(fn):
        raise TypeError(f"Resolved object {spec!r} is not callable")
    return fn


def _http_infer(url: str, audio: np.ndarray, sample_rate: int, lang: str, timeout: float = 15.0) -> list[dict[str, Any]]:
    pcm = np.asarray(audio, dtype=np.float32).tobytes()
    payload = json.dumps(
        {
            "audio_f32_b64": base64.b64encode(pcm).decode("ascii"),
            "sample_rate": sample_rate,
            "lang": lang,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    if isinstance(body, dict) and "frames" in body:
        return list(body["frames"])
    if isinstance(body, list):
        return body
    raise ValueError(f"Unexpected response from IPA endpoint {url}: {type(body).__name__}")


def _lookup_expected_ipa(target: str | None, pack: LanguagePack | None) -> str:
    """Look up canonical IPA from pack minimal pairs when available."""
    if not target or pack is None:
        return ""
    norm = PUNCT_RE.sub("", unicodedata.normalize("NFKC", target)).lower()
    for mp in pack.minimal_pairs:
        for side in ("a", "b"):
            entry = mp.get(side) or {}
            for key in ("text", "reading"):
                val = PUNCT_RE.sub("", unicodedata.normalize("NFKC", str(entry.get(key, "")))).lower()
                if val and val == norm and entry.get("ipa"):
                    return str(entry["ipa"])
    return ""


def _target_has_long_vowel_ja(text: str) -> bool:
    if not text:
        return False
    if "ー" in text:
        return True
    for pair in ("ああ", "いい", "うう", "ええ", "おお", "おう", "えい"):
        if pair in text:
            return True
    return False


def _target_has_sokuon_ja(text: str) -> bool:
    return "っ" in text or "ッ" in text


def _target_has_trill_es(text: str) -> bool:
    low = text.lower()
    return "rr" in low or bool(re.search(r"(?:^|\s)r", low))


class ProsodicIPABackend(PronunciationBackend):
    """Adapter for a timestamped 123-token prosodic-IPA posterior model.

    Consumes frame-level distributions of the form::

        {
            "timestamp_ms": 20,
            "top_k": [("ɾ", 0.72), ("l", 0.21), ...],
            "f0_hz": 185.0,
            "energy": 0.42,
        }

    and evaluates them deterministically against ``pack.phonology`` rules
    (length mark ``ː``, gemination, Chao tone bars ``˥˦˧˨˩``, and IPA
    confusion pairs) to emit the Kotoba pronunciation report contract.
    """

    def __init__(
        self,
        pack_registry: PackRegistry | None = None,
        infer_fn: Callable[[np.ndarray, int, str], list[dict[str, Any]]] | None = None,
        model_spec: str | None = None,
        endpoint_url: str | None = None,
        sample_rate: int = 16000,
    ) -> None:
        self.pack_registry = pack_registry or get_default_registry()
        self._infer_fn = infer_fn
        self._model_spec = model_spec or os.environ.get("KOTOBA_IPA_MODEL_SPEC", "").strip()
        self._endpoint_url = endpoint_url or os.environ.get("KOTOBA_IPA_URL", "").strip()
        self.sample_rate = sample_rate

    def _run_inference(self, audio: np.ndarray, lang: str) -> list[dict[str, Any]]:
        if self._infer_fn is not None:
            return list(self._infer_fn(audio, self.sample_rate, lang))
        if self._model_spec:
            self._infer_fn = _load_callable_from_spec(self._model_spec)
            return list(self._infer_fn(audio, self.sample_rate, lang))
        if self._endpoint_url:
            return _http_infer(self._endpoint_url, audio, self.sample_rate, lang)
        raise RuntimeError(
            "ProsodicIPABackend has no inference backend configured. Pass `infer_fn`, "
            "or set KOTOBA_IPA_MODEL_SPEC='module:fn' or KOTOBA_IPA_URL='http://...'."
        )

    def analyze(
        self,
        audio: np.ndarray,
        target: str | None,
        heard: str,
        asr_confidence: float = 1.0,
        free_mode: bool = False,
        lang: str = "ja",
    ) -> dict[str, Any]:
        audio16 = np.asarray(audio, dtype=np.float32)
        duration_ms = int(round(len(audio16) / float(self.sample_rate) * 1000.0))
        raw_frames = self._run_inference(audio16, lang)
        return self.analyze_frames(
            raw_frames,
            audio_duration_ms=duration_ms,
            target=target,
            heard=heard,
            asr_confidence=asr_confidence,
            free_mode=free_mode,
            lang=lang,
        )

    def analyze_frames(
        self,
        raw_frames: list[dict[str, Any]],
        audio_duration_ms: int | None = None,
        target: str | None = None,
        heard: str = "",
        asr_confidence: float = 1.0,
        free_mode: bool = False,
        lang: str = "ja",
        target_ipa: str | None = None,
    ) -> dict[str, Any]:
        """Deterministically score timestamped prosodic-IPA posterior frames."""
        pack = self.pack_registry.get_pack(lang)
        frames = [_normalize_frame(f, i * 20) for i, f in enumerate(raw_frames)]
        if audio_duration_ms is None:
            if len(frames) >= 2:
                step = max(10, frames[1]["timestamp_ms"] - frames[0]["timestamp_ms"])
                audio_duration_ms = frames[-1]["timestamp_ms"] + step
            elif len(frames) == 1:
                audio_duration_ms = frames[0]["timestamp_ms"] + 20
            else:
                audio_duration_ms = 0

        kana_text = (target or heard or "").strip()
        if not frames:
            return {
                "score": None,
                "target": target,
                "kana": kana_text,
                "heard": heard,
                "mora": [],
                "issues": [
                    {
                        "type": "no_speech",
                        "severity": "high",
                        "kana": "",
                        "romaji": "",
                        "hint": "No speech frames were detected. Try speaking closer to the microphone.",
                        "start_ms": 0,
                    }
                ],
                "fluency": {
                    "duration_ms": int(audio_duration_ms),
                    "speech_ms": 0,
                    "mora_per_second": 0.0,
                    "pause_count": 0,
                    "longest_pause_ms": 0,
                    "base_mora_ms": 0,
                },
                "ipa_frames": [],
                "asr_confidence": asr_confidence,
                "mode": "free" if free_mode else "target",
                "backend": "prosodic_ipa",
                "lang": lang,
            }

        frame_step_ms = (
            max(10, int(np.median([frames[i + 1]["timestamp_ms"] - frames[i]["timestamp_ms"] for i in range(len(frames) - 1)])))
            if len(frames) >= 2
            else 20
        )

        segments, pause_count, longest_pause_ms, speech_ms = self._segment_frames(frames, frame_step_ms)
        if not segments:
            return {
                "score": None,
                "target": target,
                "kana": kana_text,
                "heard": heard,
                "mora": [],
                "issues": [
                    {
                        "type": "no_speech",
                        "severity": "high",
                        "kana": "",
                        "romaji": "",
                        "hint": "No phonetic segments were detected in the audio.",
                        "start_ms": 0,
                    }
                ],
                "fluency": {
                    "duration_ms": int(audio_duration_ms),
                    "speech_ms": 0,
                    "mora_per_second": 0.0,
                    "pause_count": pause_count,
                    "longest_pause_ms": longest_pause_ms,
                    "base_mora_ms": 0,
                },
                "ipa_frames": frames,
                "asr_confidence": asr_confidence,
                "mode": "free" if free_mode else "target",
                "backend": "prosodic_ipa",
                "lang": lang,
            }

        normal_durs = [s.duration_ms for s in segments if not s.has_length_mark and not s.is_geminate]
        base_ms = float(np.median(normal_durs)) if normal_durs else float(np.median([s.duration_ms for s in segments]))
        base_ms = float(max(60.0, min(300.0, base_ms)))
        rate = len(segments) / max(speech_ms / 1000.0, 0.2)

        expected_ipa = target_ipa or _lookup_expected_ipa(target, pack)
        patterns = pack.phonology_pattern_map() if pack is not None else {}

        issues: list[dict[str, Any]] = []

        def add_issue(seg: _IPASegment | None, typ: str, sev: str, hint: str, **extra: Any) -> None:
            if seg is not None and any(x["type"] == typ for x in seg.issues):
                return
            item: dict[str, Any] = {
                "type": typ,
                "severity": sev,
                "kana": seg.ipa if seg else "",
                "romaji": seg.base_ipa if seg else "",
                "hint": hint,
                "start_ms": seg.start_ms if seg else 0,
                **extra,
            }
            if seg is not None:
                seg.issues.append(item)
                if sev == "high":
                    seg.score = min(seg.score, 45.0)
                elif sev == "medium":
                    seg.score = min(seg.score, 68.0)
            issues.append(item)

        # 1. IPA confusion rules from pack.phonology
        for pat_id, pat in patterns.items():
            confusions = pat.get("ipa_confusions") or []
            if not confusions:
                continue
            cue = str(pat.get("articulation_cue") or pat.get("description") or "")
            sev = str(pat.get("severity_default") or "medium")
            for seg in segments:
                for rule in confusions:
                    exp = str(rule.get("expected", ""))
                    obs = str(rule.get("observed", ""))
                    if not exp or not obs:
                        continue
                    # Trigger when observed token won the frame AND either:
                    # (a) expected IPA is present in target_ipa, OR
                    # (b) expected token is a strong runner-up in top_k posteriors (acoustic ambiguity/confusion).
                    obs_matches = seg.ipa == obs or seg.base_ipa == obs
                    if not obs_matches:
                        continue
                    exp_in_target = bool(expected_ipa) and (exp in expected_ipa)
                    exp_runner_up = seg.alt_probs.get(exp, 0.0) >= 0.12
                    if exp_in_target or (exp_runner_up and not (exp == obs)):
                        # Avoid firing vowel-length/gemination confusion rules here; handled below with duration checks.
                        if IPA_LENGTH_MARK in exp or IPA_LENGTH_MARK in obs:
                            continue
                        if any(ch in CHAO_TONE_BARS or ch == "ꜜ" for ch in exp + obs):
                            continue
                        add_issue(
                            seg,
                            pat_id,
                            sev,
                            f"Heard /{obs}/ instead of /{exp}/. {cue}".strip(),
                            expected=exp,
                            observed=obs,
                        )
                        break

        # 2. Vowel length (ː) checks
        expects_long_vowel = (
            (IPA_LENGTH_MARK in expected_ipa and any((v + IPA_LENGTH_MARK) in expected_ipa for v in IPA_VOWELS))
            or (lang.lower() == "ja" and bool(target) and _target_has_long_vowel_ja(target))
        )
        observed_long_vowels = [s for s in segments if _is_vowel_ipa(s.ipa) and s.has_length_mark]
        if expects_long_vowel and "long_vowel_short" in patterns:
            pat = patterns["long_vowel_short"]
            min_ratio = float((pat.get("rules") or {}).get("duration_ratio_min", 1.55))
            cue = str(pat.get("articulation_cue") or "Hold the long vowel for two full beats.")
            if not observed_long_vowels:
                longest_v = max((s for s in segments if _is_vowel_ipa(s.ipa)), key=lambda s: s.duration_ms, default=None)
                if longest_v is None or longest_v.duration_ms < min_ratio * base_ms:
                    add_issue(
                        longest_v,
                        "long_vowel_short",
                        str(pat.get("severity_default", "high")),
                        f"Expected a long vowel (ː), but the vowel lasted only {longest_v.duration_ms if longest_v else 0} ms. {cue}",
                        observed_ms=longest_v.duration_ms if longest_v else 0,
                        expected_ms=int(round(base_ms * min_ratio)),
                    )
            else:
                for seg in observed_long_vowels:
                    if seg.duration_ms < min_ratio * base_ms:
                        add_issue(
                            seg,
                            "long_vowel_short",
                            str(pat.get("severity_default", "high")),
                            f"Long vowel /{seg.ipa}/ was only {seg.duration_ms} ms (expected ~{int(round(base_ms * min_ratio))} ms). {cue}",
                            observed_ms=seg.duration_ms,
                            expected_ms=int(round(base_ms * min_ratio)),
                        )
        elif not free_mode and not expects_long_vowel and target and "long_vowel_long" in patterns:
            pat = patterns["long_vowel_long"]
            max_ratio = float((pat.get("rules") or {}).get("duration_ratio_max", 1.65))
            cue = str(pat.get("articulation_cue") or "Keep short vowels crisp to one beat.")
            for seg in observed_long_vowels:
                if seg.duration_ms > max_ratio * base_ms:
                    add_issue(
                        seg,
                        "long_vowel_long",
                        str(pat.get("severity_default", "medium")),
                        f"Short vowel was stretched to /{seg.ipa}/ ({seg.duration_ms} ms). {cue}",
                        observed_ms=seg.duration_ms,
                        expected_ms=int(round(base_ms)),
                    )

        # 3. Gemination / sokuon (っ) checks
        expects_geminate = (
            (IPA_LENGTH_MARK in expected_ipa and any((c + IPA_LENGTH_MARK) in expected_ipa for c in IPA_OBSTRUENTS))
            or (lang.lower() == "ja" and bool(target) and _target_has_sokuon_ja(target))
        )
        if expects_geminate and ("sokuon_dropped" in patterns or "sokuon_short" in patterns):
            gem_segs = [s for s in segments if s.is_geminate]
            closure_ms = self._max_pre_obstruent_closure_ms(frames, segments, frame_step_ms)
            if not gem_segs and closure_ms < 0.45 * base_ms:
                pat = patterns.get("sokuon_dropped") or patterns["sokuon_short"]
                cue = str(pat.get("articulation_cue") or "Hold the silent stop for one full mora.")
                add_issue(
                    None,
                    "sokuon_dropped",
                    str(pat.get("severity_default", "high")),
                    f"Geminate closure was dropped (measured {int(closure_ms)} ms; expected ~{int(base_ms)} ms). {cue}",
                    observed_ms=int(closure_ms),
                    expected_ms=int(base_ms),
                )
            elif not gem_segs and closure_ms < 0.82 * base_ms:
                pat = patterns.get("sokuon_short") or patterns["sokuon_dropped"]
                cue = str(pat.get("articulation_cue") or "Hold the silent stop slightly longer.")
                add_issue(
                    None,
                    "sokuon_short",
                    str(pat.get("severity_default", "medium")),
                    f"Geminate closure was short ({int(closure_ms)} ms; expected ~{int(base_ms)} ms). {cue}",
                    observed_ms=int(closure_ms),
                    expected_ms=int(base_ms),
                )

        # 4. Spanish trill check when target has 'rr' / initial 'r'
        if lang.lower() == "es" and target and _target_has_trill_es(target) and "trill_rr" in patterns:
            has_trill = any(s.base_ipa == "r" for s in segments)
            if not has_trill:
                tap_or_approx = next((s for s in segments if s.base_ipa in ("ɾ", "ɹ", "l")), None)
                if tap_or_approx is not None:
                    pat = patterns["trill_rr"]
                    cue = str(pat.get("articulation_cue") or "")
                    add_issue(
                        tap_or_approx,
                        "trill_rr",
                        str(pat.get("severity_default", "high")),
                        f"Expected trilled /r/, but heard /{tap_or_approx.base_ipa}/. {cue}".strip(),
                        expected="r",
                        observed=tap_or_approx.base_ipa,
                    )

        # 5. Chao tone bars / F0 pitch contour checks
        tone_pattern_id = "pitch_accent" if "pitch_accent" in patterns else ("lexical_stress" if "lexical_stress" in patterns else None)
        if tone_pattern_id and expected_ipa:
            expected_tones = [ch for ch in expected_ipa if ch in CHAO_TONE_BARS]
            observed_tones = [tb for seg in segments for tb in seg.tone_bars]
            if len(expected_tones) >= 2 and len(observed_tones) >= 2:
                exp_dir = self._tone_direction(expected_tones[0], expected_tones[-1])
                obs_dir = self._tone_direction(observed_tones[0], observed_tones[-1])
                if exp_dir != 0 and obs_dir != 0 and exp_dir != obs_dir:
                    pat = patterns[tone_pattern_id]
                    cue = str(pat.get("articulation_cue") or "")
                    add_issue(
                        segments[0],
                        tone_pattern_id,
                        str(pat.get("severity_default", "medium")),
                        f"Pitch contour went {''.join(observed_tones[:2])} instead of expected {''.join(expected_tones[:2])}. {cue}".strip(),
                        expected="".join(expected_tones),
                        observed="".join(observed_tones),
                    )

        # 6. Timing regularity (mora_timing)
        if "mora_timing" in patterns and len(normal_durs) >= 4:
            cv = float(np.std(normal_durs) / max(float(np.mean(normal_durs)), 1e-6))
            max_cv = float((patterns["mora_timing"].get("rules") or {}).get("duration_cv_max", 0.48))
            if cv > max_cv:
                pat = patterns["mora_timing"]
                add_issue(
                    None,
                    "mora_timing",
                    str(pat.get("severity_default", "medium")),
                    f"Segment rhythm was uneven (CV={cv:.2f}). {pat.get('articulation_cue', '')}".strip(),
                    observed=round(cv, 2),
                )

        # Scoring
        sev_pen = {"high": 22.0, "medium": 12.0, "low": 5.0}
        uniq_issues = self._dedupe_and_sort_issues(issues)
        issue_penalty = min(75.0, sum(sev_pen.get(it.get("severity", "medium"), 10.0) for it in uniq_issues))
        mean_seg_score = float(np.mean([s.score for s in segments]))
        clarity_penalty = 0.15 * max(0.0, 100.0 - mean_seg_score)
        score = int(round(max(0.0, min(100.0, 100.0 - issue_penalty - clarity_penalty))))

        mora_out = [
            {
                "kana": seg.ipa,
                "romaji": seg.base_ipa,
                "ipa": seg.ipa,
                "score": int(round(max(0.0, min(100.0, seg.score)))),
                "kana_score": int(round(max(0.0, min(100.0, seg.score)))),
                "center_ms": seg.center_ms,
                "start_ms": seg.start_ms,
                "end_ms": seg.end_ms,
                "flags": (["long"] if seg.has_length_mark else []) + (["sokuon"] if seg.is_geminate else []),
                "issue": seg.issues[0]["type"] if seg.issues else None,
            }
            for seg in segments
        ]

        return {
            "score": score,
            "target": target,
            "kana": kana_text,
            "heard": heard,
            "mora": mora_out,
            "issues": uniq_issues,
            "fluency": {
                "duration_ms": int(audio_duration_ms),
                "speech_ms": int(speech_ms),
                "mora_per_second": round(rate, 1),
                "pause_count": int(pause_count),
                "longest_pause_ms": int(longest_pause_ms),
                "base_mora_ms": int(round(base_ms)),
            },
            "ipa_frames": frames,
            "asr_confidence": asr_confidence,
            "mode": "free" if free_mode else "target",
            "backend": "prosodic_ipa",
            "lang": lang,
        }

    @staticmethod
    def _tone_direction(first_bar: str, last_bar: str) -> int:
        order = {"˩": 1, "˨": 2, "˧": 3, "˦": 4, "˥": 5}
        a = order.get(first_bar, 3)
        b = order.get(last_bar, 3)
        if b > a:
            return 1
        if b < a:
            return -1
        return 0

    @staticmethod
    def _segment_frames(
        frames: list[dict[str, Any]],
        frame_step_ms: int,
    ) -> tuple[list[_IPASegment], int, int, int]:
        segments: list[_IPASegment] = []
        active_tok: str | None = None
        buf: list[dict[str, Any]] = []
        sil_run = 0
        pauses: list[int] = []
        seen_speech = False

        def flush() -> None:
            nonlocal active_tok, buf
            if not active_tok or not buf:
                active_tok = None
                buf = []
                return
            # Attach standalone length mark or tone bar to previous segment if present
            if active_tok == IPA_LENGTH_MARK and segments:
                prev = segments[-1]
                prev.ipa = prev.ipa + IPA_LENGTH_MARK if not prev.ipa.endswith(IPA_LENGTH_MARK) else prev.ipa
                prev.end_ms = buf[-1]["timestamp_ms"] + frame_step_ms
                prev.duration_ms = max(frame_step_ms, prev.end_ms - prev.start_ms)
                prev.center_ms = (prev.start_ms + prev.end_ms) // 2
                prev.has_length_mark = True
                if _is_obstruent_ipa(prev.base_ipa):
                    prev.is_geminate = True
                active_tok = None
                buf = []
                return
            if all(ch in CHAO_TONE_BARS for ch in active_tok) and segments:
                segments[-1].tone_bars.extend(list(active_tok))
                active_tok = None
                buf = []
                return

            start_ms = buf[0]["timestamp_ms"]
            end_ms = buf[-1]["timestamp_ms"] + frame_step_ms
            dur_ms = max(frame_step_ms, end_ms - start_ms)
            probs = [f["top_k"][0][1] for f in buf if f["top_k"]]
            peak_p = max(probs) if probs else 0.0
            mean_p = float(np.mean(probs)) if probs else 0.0
            alt_probs: dict[str, float] = {}
            for f in buf:
                for tok, p in f["top_k"][1:]:
                    if tok not in SILENCE_TOKENS:
                        alt_probs[tok] = max(alt_probs.get(tok, 0.0), p)
            f0s = [f["f0_hz"] for f in buf if f["f0_hz"] is not None and f["f0_hz"] > 0]
            energies = [f["energy"] for f in buf if f["energy"] is not None]
            base = _strip_prosody(active_tok)
            has_len = IPA_LENGTH_MARK in active_tok
            tones = [ch for ch in active_tok if ch in CHAO_TONE_BARS]
            seg_score = round(100.0 * (max(peak_p, 1e-6) ** 0.35), 1)
            segments.append(
                _IPASegment(
                    ipa=active_tok,
                    base_ipa=base,
                    start_ms=start_ms,
                    end_ms=end_ms,
                    center_ms=(start_ms + end_ms) // 2,
                    duration_ms=dur_ms,
                    peak_prob=peak_p,
                    mean_prob=mean_p,
                    alt_probs=alt_probs,
                    f0_mean_hz=float(np.mean(f0s)) if f0s else None,
                    energy_mean=float(np.mean(energies)) if energies else None,
                    has_length_mark=has_len,
                    is_geminate=has_len and _is_obstruent_ipa(base),
                    tone_bars=tones,
                    score=seg_score,
                )
            )
            active_tok = None
            buf = []

        for f in frames:
            top_tok = f["top_k"][0][0] if f["top_k"] else ""
            if top_tok in SILENCE_TOKENS:
                flush()
                if seen_speech:
                    sil_run += 1
                continue
            if seen_speech and sil_run * frame_step_ms >= 260:
                pauses.append(sil_run * frame_step_ms)
            sil_run = 0
            seen_speech = True
            if top_tok == active_tok:
                buf.append(f)
            else:
                flush()
                active_tok = top_tok
                buf = [f]
        flush()

        speech_ms = (segments[-1].end_ms - segments[0].start_ms) if segments else 0
        return segments, len(pauses), (max(pauses) if pauses else 0), speech_ms

    @staticmethod
    def _max_pre_obstruent_closure_ms(
        frames: list[dict[str, Any]],
        segments: list[_IPASegment],
        frame_step_ms: int,
    ) -> float:
        best = 0.0
        for i in range(1, len(segments)):
            if _is_obstruent_ipa(segments[i].base_ipa):
                gap = max(0, segments[i].start_ms - segments[i - 1].end_ms)
                best = max(best, float(gap))
        # Also check low-energy dips inside frames between speech start and end
        energies = [f["energy"] for f in frames if f["energy"] is not None]
        if energies:
            peak_e = float(np.percentile(energies, 90)) + 1e-6
            low_thr = 0.22 * peak_e
            run = 0
            for f in frames:
                e = f["energy"]
                if e is not None and e < low_thr:
                    run += 1
                    best = max(best, float(run * frame_step_ms))
                else:
                    run = 0
        return best

    @staticmethod
    def _dedupe_and_sort_issues(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
        sev_rank = {"high": 0, "medium": 1, "low": 2}
        seen: set[tuple[str, str, int]] = set()
        out: list[dict[str, Any]] = []
        for it in sorted(issues, key=lambda x: (sev_rank.get(x.get("severity", "medium"), 3), x.get("start_ms", 0))):
            key = (str(it.get("type", "")), str(it.get("kana", "")), int(it.get("start_ms", 0)) // 150)
            if key in seen:
                continue
            seen.add(key)
            out.append(it)
        return out


def create_pronunciation_backend(
    backend_name: str | None = None,
    pack_registry: PackRegistry | None = None,
    **kwargs: Any,
) -> PronunciationBackend:
    """Factory respecting ``KOTOBA_PRON_BACKEND`` (``wav2vec2`` | ``prosodic_ipa``)."""
    name = (backend_name or os.environ.get("KOTOBA_PRON_BACKEND") or "wav2vec2").strip().lower()
    if name == "wav2vec2":
        return Wav2Vec2Backend(**kwargs)
    if name == "prosodic_ipa":
        return ProsodicIPABackend(pack_registry=pack_registry, **kwargs)
    raise ValueError(f"Unknown pronunciation backend {name!r}; expected 'wav2vec2' or 'prosodic_ipa'.")
