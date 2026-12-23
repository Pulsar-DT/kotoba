"""Local multilingual TTS with Kokoro (Kokoro-82M).

The active language pack selects the Kokoro lang code and voice.  Pipelines
are created lazily per lang code and cached in memory, so Japanese, Spanish,
French and other Kokoro languages can all be served by one process.
"""
from __future__ import annotations

import io
import re
import threading

import numpy as np

KANA_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")

# Kokoro voice ids start with a language prefix (jf_alpha, em_alex, ff_siwis,
# af_heart, ...).  Map the first character to Kokoro's lang_code when a pack
# does not provide one explicitly.
VOICE_PREFIX_LANG = {
    "a": "a",  # American English
    "b": "b",  # British English
    "e": "e",  # Spanish
    "f": "f",  # French
    "h": "h",  # Hindi
    "i": "i",  # Italian
    "j": "j",  # Japanese
    "p": "p",  # Brazilian Portuguese
    "z": "z",  # Mandarin Chinese
}


class KokoroTTS:
    def __init__(self, voices: tuple[str, ...] = ("jf_alpha", "jm_kumo", "jf_nezumi", "jf_tebukuro", "jf_gongitsune"),
                 device: str = "cpu"):
        self.voices = voices
        self.device = device
        self._pipes: dict[str, object] = {}
        self._lock = threading.Lock()
        self._cache: dict[tuple[str, str, str, float], tuple[bytes, int]] = {}

    def _pipeline(self, lang_code: str = "j"):
        lang_code = lang_code or "j"
        if lang_code not in self._pipes:
            from kokoro import KPipeline
            self._pipes[lang_code] = KPipeline(lang_code=lang_code, repo_id="hexgrad/Kokoro-82M", device=self.device)
        return self._pipes[lang_code]

    @staticmethod
    def lang_code_for_voice(voice: str, explicit: str | None = None) -> str:
        if explicit:
            return explicit
        return VOICE_PREFIX_LANG.get((voice or "j")[:1], "j")

    def warmup(self, voice: str = "jf_alpha", lang_code: str | None = None):
        try:
            self.synth("こんにちは。", voice, lang_code=lang_code)
        except Exception:
            pass

    @staticmethod
    def is_japanese(text: str) -> bool:
        return len(KANA_RE.findall(text)) >= 2

    def synth(self, text: str, voice: str = "jf_alpha", speed: float = 0.92,
              lang_code: str | None = None) -> tuple[bytes, int]:
        lang_code = self.lang_code_for_voice(voice, lang_code)
        speed = float(min(1.25, max(0.7, speed)))
        text = re.sub(r"\s+", " ", text or "").strip()
        # Strip markdown / stray JSON punctuation the model might leak into reply.
        text = text.strip("`*_#> \n")
        if not text:
            raise ValueError("empty text")
        text = text[:420]
        key = (text, voice, lang_code, round(speed, 2))
        if key in self._cache:
            return self._cache[key]
        import soundfile as sf
        with self._lock:
            pipe = self._pipeline(lang_code)
            chunks = []
            for _, _, audio in pipe(text, voice=voice, speed=speed):
                a = np.asarray(audio, dtype=np.float32)
                if a.size:
                    chunks.append(a)
            if not chunks:
                raise RuntimeError("TTS produced no audio")
            full = np.concatenate(chunks)
            peak = float(np.max(np.abs(full))) if full.size else 0.0
            if peak > 0.98:
                full = full * (0.98 / peak)
            buf = io.BytesIO()
            # Kokoro pipelines output 24 kHz audio for every language.
            sf.write(buf, full, 24000, format="WAV", subtype="PCM_16")
            wav = buf.getvalue()
            dur = int(len(full) / 24000 * 1000)
        if len(self._cache) > 64:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = (wav, dur)
        return wav, dur
