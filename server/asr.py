"""Whisper.cpp server client + auto-start for Japanese & English ASR."""
from __future__ import annotations

import atexit
import math
import os
import socket
import subprocess
import time
from pathlib import Path

import httpx
import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent


class WhisperASR:
    def __init__(self, base_url: str = "http://127.0.0.1:8178", model_path: str | None = None,
                 server_bin: str | None = None, threads: int = 8):
        self.base_url = base_url.rstrip("/")
        self.model_path = str(model_path or ROOT / "models" / "whisper" / "ggml-large-v3-turbo-q5_0.bin")
        self.server_bin = str(server_bin or ROOT / "tools" / "whisper.cpp" / "build" / "bin" / "whisper-server")
        self.threads = threads
        self.client = httpx.Client(timeout=httpx.Timeout(120.0, connect=3.0))
        self._proc: subprocess.Popen | None = None

    def is_up(self) -> bool:
        host, port = "127.0.0.1", 8178
        try:
            from urllib.parse import urlparse
            u = urlparse(self.base_url)
            host, port = u.hostname or host, u.port or 80
            with socket.create_connection((host, port), timeout=1.0):
                return True
        except Exception:
            return False

    def ensure_started(self) -> bool:
        if self.is_up():
            return True
        if not (Path(self.server_bin).exists() and Path(self.model_path).exists()):
            return False
        if self._proc is not None and self._proc.poll() is None:
            return True
        from urllib.parse import urlparse
        u = urlparse(self.base_url)
        host, port = u.hostname or "127.0.0.1", u.port or 8178
        log = open(ROOT / "logs" / "whisper-server.log", "ab")
        # Omit hardcoded -l ja so per-request language="ja"|"en" works for bidirectional Live Translator.
        self._proc = subprocess.Popen(
            [self.server_bin, "-m", self.model_path, "--host", host, "--port", str(port),
             "-t", str(self.threads), "-l", "auto", "-nt"],
            stdout=log, stderr=log,
        )
        atexit.register(self.stop)
        for _ in range(80):
            if self.is_up():
                return True
            if self._proc.poll() is not None:
                return False
            time.sleep(0.25)
        return False

    def stop(self):
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=3)
            except Exception:
                self._proc.kill()
        self._proc = None

    def transcribe(self, audio16: np.ndarray, language: str = "ja") -> dict:
        """Transcribe float32 16 kHz mono audio in Japanese ('ja') or English ('en')."""
        if not self.ensure_started():
            raise RuntimeError("Whisper ASR is not available (server could not be started).")
        lang = "en" if (language or "").strip().lower().startswith("en") else "ja"
        pcm = np.clip(audio16, -1.0, 1.0)
        pcm16 = (pcm * 32767.0).astype(np.int16)
        tmp = ROOT / "logs" / f"asr-{os.getpid()}-{int(time.time() * 1000) % 100000}.wav"
        tmp.parent.mkdir(parents=True, exist_ok=True)
        sf.write(tmp, pcm16, 16000, subtype="PCM_16")
        try:
            with open(tmp, "rb") as f:
                r = self.client.post(
                    f"{self.base_url}/inference",
                    files={"file": ("audio.wav", f, "audio/wav")},
                    data={"response_format": "verbose_json", "language": lang, "temperature": "0.0"},
                )
            if r.status_code >= 400:
                raise RuntimeError(f"ASR HTTP {r.status_code}: {r.text[:200]}")
            data = r.json()
        finally:
            try:
                tmp.unlink()
            except Exception:
                pass
        text = (data.get("text") or "").strip()
        if lang == "ja":
            hallucinations = ("ご視聴ありがとうございました", "チャンネル登録", "字幕", "ありがとうございました")
            if text in hallucinations or (len(text) <= 6 and any(h in text for h in ("視聴", "チャンネル"))):
                text = ""
        else:
            if text.lower() in ("thank you.", "thank you for watching.", "thanks for watching."):
                text = ""
        segments = data.get("segments") or []
        avg_logprob = segments[0].get("avg_logprob", -0.5) if segments else -0.5
        no_speech = segments[0].get("no_speech_prob", 0.0) if segments else 0.0
        conf = float(max(0.0, min(1.0, math.exp(float(avg_logprob)))))
        return {
            "text": text,
            "language": lang,
            "confidence": round(conf, 3),
            "no_speech_prob": no_speech,
            "duration": data.get("duration"),
            "segments": segments,
        }
