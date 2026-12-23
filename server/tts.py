"""Local Japanese TTS with Kokoro (Kokoro-82M, Japanese voices)."""
from __future__ import annotations

import io
import re
import threading
import time

import numpy as np

KANA_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")


class KokoroTTS:
    def __init__(self, voices: tuple[str, ...] = ("jf_alpha", "jm_kumo", "jf_nezumi", "jf_tebukuro", "jf_gongitsune"),
                 device: str = "cpu"):
        self.voices = voices
        self.device = device
        self._pipe = None
        self._lock = threading.Lock()
        self._cache: dict[tuple[str, str, float], tuple[bytes, int]] = {}

    def _pipeline(self):
        if self._pipe is None:
            from kokoro import KPipeline
            self._pipe = KPipeline(lang_code="j", repo_id="hexgrad/Kokoro-82M", device=self.device)
        return self._pipe

    def warmup(self, voice: str = "jf_alpha"):
        try:
            self.synth("こんにちは。", voice)
        except Exception:
            pass

    @staticmethod
    def is_japanese(text: str) -> bool:
        return len(KANA_RE.findall(text)) >= 2

    def synth(self, text: str, voice: str = "jf_alpha", speed: float = 0.92) -> tuple[bytes, int]:
        voice = voice if voice in self.voices else "jf_alpha"
        speed = float(min(1.25, max(0.7, speed)))
        text = re.sub(r"\s+", " ", text or "").strip()
        # Strip markdown / stray JSON punctuation the model might leak into reply.
        text = text.strip("`*_#> \n")
        if not text:
            raise ValueError("empty text")
        text = text[:420]
        key = (text, voice, round(speed, 2))
        if key in self._cache:
            return self._cache[key]
        import soundfile as sf
        with self._lock:
            pipe = self._pipeline()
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
            sf.write(buf, full, 24000, format="WAV", subtype="PCM_16")
            wav = buf.getvalue()
            dur = int(len(full) / 24000 * 1000)
        if len(self._cache) > 64:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = (wav, dur)
        return wav, dur
