"""Pluggable multilingual TTS backends for Kotoba.

Supported backends (selectable via KOTOBA_TTS_BACKEND or PUT /api/config/tts):
- kokoro:        Local Kokoro-82M (in-process, JA/EN/ES/FR/IT/PT/ZH/HI)
- qwen3_tts:     Qwen3-TTS 0.6B/1.7B (in-process `qwen_tts` or HTTP sidecar)
- cosyvoice:     CosyVoice 2/3 (HTTP sidecar or in-process `cosyvoice`)
- chatterbox:    Chatterbox Multilingual 23-lang (in-process `chatterbox` or HTTP sidecar)
- piper:         Piper ONNX/VITS 40+ langs (local `piper` CLI or HTTP sidecar)
- openai_compat: Any OpenAI-compatible `/v1/audio/speech` endpoint
"""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import soundfile as sf

KANA_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")

JA_VOICES = ("jf_alpha", "jm_kumo", "jf_nezumi", "jf_tebukuro", "jf_gongitsune")
EN_VOICES = ("af_heart", "af_bella", "am_michael", "am_adam")

KOKORO_LANG_MAP = {
    "ja": "j",
    "en": "a",
    "en-gb": "b",
    "es": "e",
    "fr": "f",
    "hi": "h",
    "it": "i",
    "pt": "p",
    "zh": "z",
}

KOKORO_DEFAULT_VOICES = {
    "j": ("jf_alpha", "jm_kumo", "jf_nezumi", "jf_tebukuro", "jf_gongitsune"),
    "a": ("af_heart", "af_bella", "am_michael", "am_adam"),
    "b": ("bf_emma", "bm_george"),
    "e": ("ef_dora", "em_alex"),
    "f": ("ff_siwis",),
    "h": ("hf_alpha", "hm_omega"),
    "i": ("if_sara", "im_nicola"),
    "p": ("pf_dora", "pm_alex"),
    "z": ("zf_xiaobei", "zm_yunxi"),
}

TTS_BACKEND_META: dict[str, dict[str, Any]] = {
    "kokoro": {
        "label": "Kokoro-82M (Local)",
        "languages": ["ja", "en", "es", "fr", "hi", "it", "pt", "zh"],
        "default_url": "",
        "default_model": "hexgrad/Kokoro-82M",
        "default_voice": "jf_alpha",
        "notes": "Fast local 82M TTS; runs on CPU or GPU.",
    },
    "qwen3_tts": {
        "label": "Qwen3-TTS (0.6B / 1.7B)",
        "languages": ["ja", "en", "zh", "ko", "es", "fr", "de", "it", "pt", "ru"],
        "default_url": "http://127.0.0.1:18473/v1",
        "default_model": "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice",
        "default_voice": "Vivian",
        "notes": "Apache 2.0; high-naturalness prosody via in-process `qwen_tts` or HTTP sidecar.",
    },
    "cosyvoice": {
        "label": "CosyVoice 2 / 3",
        "languages": ["ja", "en", "zh", "ko", "yue"],
        "default_url": "http://127.0.0.1:50000",
        "default_model": "CosyVoice2-0.5B",
        "default_voice": "japanese_female",
        "notes": "Apache 2.0; instruction-controlled speaking styles via HTTP sidecar or `cosyvoice`.",
    },
    "chatterbox": {
        "label": "Chatterbox Multilingual",
        "languages": ["ar", "da", "de", "el", "en", "es", "fi", "fr", "he", "hi", "it", "ja", "ko", "ms", "nl", "no", "pl", "pt", "ru", "sv", "sw", "tr", "zh"],
        "default_url": "http://127.0.0.1:8004/v1",
        "default_model": "chatterbox-multilingual",
        "default_voice": "default",
        "notes": "MIT; 23 languages via `chatterbox` package or OpenAI-compatible sidecar.",
    },
    "piper": {
        "label": "Piper (ONNX CPU)",
        "languages": ["en", "es", "fr", "de", "it", "pt", "ru", "zh", "vi", "fi", "ar", "nl", "pl", "sv", "uk"],
        "default_url": "http://127.0.0.1:5002",
        "default_model": "",
        "default_voice": "default",
        "notes": "40+ languages on CPU via local `piper` binary + ONNX voice or HTTP sidecar.",
    },
    "openai_compat": {
        "label": "OpenAI-Compatible TTS",
        "languages": ["*"],
        "default_url": "http://127.0.0.1:18473/v1",
        "default_model": "tts-1",
        "default_voice": "alloy",
        "notes": "Any `/v1/audio/speech` server (Speaches, Kokoro-FastAPI, OpenAI, etc.).",
    },
}


class TTSUnsupportedLanguageError(ValueError):
    """Raised when the active TTS backend does not support the requested language."""
    pass


def backend_supports_language(backend: str, lang: str) -> bool:
    """Return True if `backend` supports `lang` (ISO code like 'ja', 'ko', 'en')."""
    meta = TTS_BACKEND_META.get((backend or "").strip().lower())
    if not meta:
        return False
    langs = meta.get("languages") or []
    if "*" in langs:
        return True
    code = (lang or "").strip().lower().split("-")[0]
    if not code or code == "auto":
        return True
    return code in langs


def compatible_tts_backends(lang: str) -> list[str]:
    """Return all TTS backend names that support `lang`."""
    return [name for name in TTS_BACKEND_META if backend_supports_language(name, lang)]


def _clean_text(text: str, max_len: int = 600) -> str:
    t = re.sub(r"\s+", " ", text or "").strip()
    t = t.strip("`*_#> \n")
    if not t:
        raise ValueError("empty text")
    return t[:max_len]


def _wav_duration_ms(wav_bytes: bytes) -> int:
    try:
        data, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32", always_2d=False)
        return int(len(data) / float(sr) * 1000)
    except Exception:
        return 0


def _pcm_to_wav(audio: np.ndarray, sample_rate: int) -> tuple[bytes, int]:
    a = np.asarray(audio, dtype=np.float32)
    if a.ndim > 1:
        a = a.mean(axis=-1)
    peak = float(np.max(np.abs(a))) if a.size else 0.0
    if peak > 0.98:
        a = a * (0.98 / peak)
    buf = io.BytesIO()
    sf.write(buf, a, sample_rate, format="WAV", subtype="PCM_16")
    return buf.getvalue(), int(len(a) / float(sample_rate) * 1000)


def resolve_torch_device(device: str = "auto") -> str:
    """Resolve 'auto', 'cuda', 'rocm', 'mps', or 'cpu' to a PyTorch device string."""
    d = (device or "auto").strip().lower()
    if d == "rocm":
        # PyTorch ROCm builds expose AMD GPUs through the 'cuda' device namespace.
        return "cuda"
    if d in ("cpu", "cuda", "mps") or d.startswith("cuda:"):
        return d
    try:
        import torch
        if torch.cuda.is_available():
            return "cuda"
        if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
            return "mps"
    except Exception:
        pass
    return "cpu"


class KokoroTTS:
    backend_name = "kokoro"

    def __init__(self, voices: tuple[str, ...] = JA_VOICES, device: str = "cpu"):
        self.voices = voices
        self.en_voices = EN_VOICES
        self.device = resolve_torch_device(device)
        self._pipes: dict[str, object] = {}
        self._lock = threading.Lock()
        self._cache: dict[tuple[str, str, str, float], tuple[bytes, int]] = {}

    def _pipeline(self, lang_code: str):
        if lang_code not in self._pipes:
            from kokoro import KPipeline
            self._pipes[lang_code] = KPipeline(lang_code=lang_code, repo_id="hexgrad/Kokoro-82M", device=self.device)
        return self._pipes[lang_code]

    def warmup(self, voice: str = "jf_alpha"):
        try:
            self.synth("こんにちは。", voice, language="ja")
        except Exception:
            pass

    @staticmethod
    def is_japanese(text: str) -> bool:
        return len(KANA_RE.findall(text)) >= 2

    def synth(self, text: str, voice: str = "jf_alpha", speed: float = 0.92, language: str = "auto") -> tuple[bytes, int]:
        lang = (language or "auto").strip().lower()
        if lang == "auto":
            lang = "ja" if self.is_japanese(text or "") else "en"
        lang_code = KOKORO_LANG_MAP.get(lang, KOKORO_LANG_MAP.get(lang.split("-")[0], "j"))
        allowed = KOKORO_DEFAULT_VOICES.get(lang_code, JA_VOICES)
        voice = voice if voice in allowed else allowed[0]
        speed = float(min(1.25, max(0.7, speed)))
        cleaned = _clean_text(text)
        key = (cleaned, lang_code, voice, round(speed, 2))
        if key in self._cache:
            return self._cache[key]
        with self._lock:
            pipe = self._pipeline(lang_code)
            chunks = []
            for _, _, audio in pipe(cleaned, voice=voice, speed=speed):
                a = np.asarray(audio, dtype=np.float32)
                if a.size:
                    chunks.append(a)
            if not chunks:
                raise RuntimeError("TTS produced no audio")
            wav, dur = _pcm_to_wav(np.concatenate(chunks), 24000)
        if len(self._cache) > 96:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = (wav, dur)
        return wav, dur


class OpenAICompatTTS:
    backend_name = "openai_compat"

    def __init__(self, base_url: str, model: str = "tts-1", api_key: str = "", default_voice: str = "alloy"):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.default_voice = default_voice
        self.voices = (default_voice,)
        self.en_voices = (default_voice,)
        self.device = "remote"
        self.client = httpx.Client(timeout=httpx.Timeout(90.0, connect=5.0))

    def warmup(self, voice: str = ""):
        return None

    def synth(self, text: str, voice: str = "", speed: float = 0.92, language: str = "auto") -> tuple[bytes, int]:
        cleaned = _clean_text(text)
        if not self.base_url:
            raise RuntimeError(f"{self.backend_name} requires a base_url (configure in Settings or env).")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        url = self.base_url if self.base_url.endswith("/audio/speech") else f"{self.base_url}/audio/speech"
        payload = {
            "model": self.model or "tts-1",
            "input": cleaned,
            "voice": voice or self.default_voice,
            "speed": float(min(1.5, max(0.5, speed))),
            "response_format": "wav",
        }
        if language and language != "auto":
            payload["language"] = language
        r = self.client.post(url, json=payload, headers=headers)
        if r.status_code >= 400:
            raise RuntimeError(f"{self.backend_name} HTTP {r.status_code}: {r.text[:200]}")
        wav = r.content
        return wav, _wav_duration_ms(wav)


class Qwen3TTS(OpenAICompatTTS):
    backend_name = "qwen3_tts"

    def __init__(self, base_url: str = "", model: str = "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice", api_key: str = "",
                 default_voice: str = "Vivian", device: str = "auto"):
        url = base_url or os.environ.get("KOTOBA_QWEN3_TTS_URL", "")
        super().__init__(base_url=url, model=model, api_key=api_key, default_voice=default_voice)
        self.device = device
        self._local_model = None
        self._lock = threading.Lock()

    def _try_local(self, text: str, voice: str, language: str) -> tuple[bytes, int] | None:
        try:
            from qwen_tts import Qwen3TTSModel
        except ImportError:
            return None
        with self._lock:
            if self._local_model is None:
                dev = resolve_torch_device(self.device)
                dev_map = "cuda:0" if dev == "cuda" else dev
                self._local_model = Qwen3TTSModel.from_pretrained(self.model, device_map=dev_map)
            lang_name = {
                "ja": "Japanese", "en": "English", "zh": "Chinese", "ko": "Korean",
                "es": "Spanish", "fr": "French", "de": "German", "it": "Italian",
                "pt": "Portuguese", "ru": "Russian",
            }.get((language or "ja").split("-")[0].lower(), "Auto")
            wavs, sr = self._local_model.generate_custom_voice(
                text=text,
                language=lang_name,
                speaker=voice or self.default_voice,
            )
            return _pcm_to_wav(wavs[0], int(sr))

    def synth(self, text: str, voice: str = "", speed: float = 0.92, language: str = "auto") -> tuple[bytes, int]:
        cleaned = _clean_text(text)
        if not self.base_url:
            local = self._try_local(cleaned, voice or self.default_voice, language)
            if local is not None:
                return local
            raise RuntimeError("Qwen3-TTS is not installed locally (`pip install qwen-tts`) and no KOTOBA_QWEN3_TTS_URL sidecar is configured.")
        return super().synth(cleaned, voice=voice, speed=speed, language=language)


class CosyVoiceTTS(OpenAICompatTTS):
    backend_name = "cosyvoice"

    def __init__(self, base_url: str = "", model: str = "CosyVoice2-0.5B", api_key: str = "",
                 default_voice: str = "japanese_female", instruct: str = ""):
        url = base_url or os.environ.get("KOTOBA_COSYVOICE_URL", "")
        super().__init__(base_url=url, model=model, api_key=api_key, default_voice=default_voice)
        self.instruct = instruct

    def synth(self, text: str, voice: str = "", speed: float = 0.92, language: str = "auto") -> tuple[bytes, int]:
        cleaned = _clean_text(text)
        if not self.base_url:
            raise RuntimeError("CosyVoice requires a sidecar URL (set KOTOBA_COSYVOICE_URL or configure in Settings).")
        # Support OpenAI-compatible `/v1` sidecars OR native CosyVoice `/inference_sft`
        if "/v1" in self.base_url or self.base_url.endswith("/audio/speech"):
            return super().synth(cleaned, voice=voice, speed=speed, language=language)
        r = self.client.post(
            f"{self.base_url}/inference_sft",
            data={"tts_text": cleaned, "spk_id": voice or self.default_voice},
        )
        if r.status_code >= 400:
            raise RuntimeError(f"CosyVoice HTTP {r.status_code}: {r.text[:200]}")
        raw = r.content
        if raw[:4] == b"RIFF":
            return raw, _wav_duration_ms(raw)
        # Native CosyVoice streams raw int16 22050 Hz PCM
        pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        return _pcm_to_wav(pcm, 22050)


class ChatterboxTTS(OpenAICompatTTS):
    backend_name = "chatterbox"

    def __init__(self, base_url: str = "", model: str = "chatterbox-multilingual", api_key: str = "",
                 default_voice: str = "default", device: str = "auto"):
        url = base_url or os.environ.get("KOTOBA_CHATTERBOX_URL", "")
        super().__init__(base_url=url, model=model, api_key=api_key, default_voice=default_voice)
        self.device = device
        self._local_model = None
        self._lock = threading.Lock()

    def _try_local(self, text: str, language: str) -> tuple[bytes, int] | None:
        try:
            from chatterbox.mtl_tts import ChatterboxMultilingualTTS
        except ImportError:
            return None
        with self._lock:
            if self._local_model is None:
                dev = resolve_torch_device(self.device)
                self._local_model = ChatterboxMultilingualTTS.from_pretrained(device=dev)
            lang = (language or "ja").split("-")[0].lower()
            wav_tensor = self._local_model.generate(text, language_id=lang)
            return _pcm_to_wav(wav_tensor.squeeze().cpu().numpy(), int(self._local_model.sr))

    def synth(self, text: str, voice: str = "", speed: float = 0.92, language: str = "auto") -> tuple[bytes, int]:
        cleaned = _clean_text(text)
        if not self.base_url:
            local = self._try_local(cleaned, language)
            if local is not None:
                return local
            raise RuntimeError("Chatterbox is not installed locally (`pip install chatterbox-tts`) and no KOTOBA_CHATTERBOX_URL sidecar is configured.")
        return super().synth(cleaned, voice=voice, speed=speed, language=language)


class PiperTTS:
    backend_name = "piper"

    def __init__(self, base_url: str = "", model_path: str = "", default_voice: str = "default"):
        self.base_url = (base_url or os.environ.get("KOTOBA_PIPER_URL", "")).rstrip("/")
        self.model_path = model_path or os.environ.get("KOTOBA_PIPER_MODEL", "")
        self.default_voice = default_voice
        self.voices = (default_voice,)
        self.en_voices = (default_voice,)
        self.device = "cpu"
        self.client = httpx.Client(timeout=httpx.Timeout(60.0, connect=5.0))

    def warmup(self, voice: str = ""):
        return None

    def synth(self, text: str, voice: str = "", speed: float = 0.92, language: str = "auto") -> tuple[bytes, int]:
        cleaned = _clean_text(text)
        if self.base_url:
            if "/v1" in self.base_url or self.base_url.endswith("/audio/speech"):
                helper = OpenAICompatTTS(base_url=self.base_url, model="piper", default_voice=voice or self.default_voice)
                return helper.synth(cleaned, voice=voice, speed=speed, language=language)
            r = self.client.post(self.base_url, json={"text": cleaned, "length_scale": round(1.0 / max(0.5, speed), 2)})
            if r.status_code >= 400:
                raise RuntimeError(f"Piper HTTP {r.status_code}: {r.text[:200]}")
            return r.content, _wav_duration_ms(r.content)

        piper_bin = shutil.which("piper")
        if not piper_bin or not self.model_path or not Path(self.model_path).exists():
            raise RuntimeError("Piper requires either a KOTOBA_PIPER_URL sidecar or `piper` CLI + KOTOBA_PIPER_MODEL (.onnx).")
        length_scale = str(round(1.0 / max(0.5, min(1.5, speed)), 3))
        proc = subprocess.run(
            [piper_bin, "--model", self.model_path, "--length-scale", length_scale, "--output-raw"],
            input=cleaned.encode("utf-8"),
            capture_output=True,
            check=True,
            timeout=45,
        )
        pcm = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        return _pcm_to_wav(pcm, 22050)


class TTSManager:
    """Facade managing the active TTS backend with live switching."""

    def __init__(self, backend: str = "kokoro", base_url: str = "", model: str = "", voice: str = "jf_alpha",
                 api_key: str = "", device: str = "cpu"):
        self.device = device
        self.backend_name = "kokoro"
        self._impl: Any = None
        self.configure(backend=backend, base_url=base_url, model=model, voice=voice, api_key=api_key)

    def configure(self, backend: str = "kokoro", base_url: str = "", model: str = "", voice: str = "", api_key: str = "") -> None:
        name = (backend or "kokoro").strip().lower()
        if name not in TTS_BACKEND_META:
            raise ValueError(f"Unknown TTS backend {backend!r}; expected one of {list(TTS_BACKEND_META)}")
        self.backend_name = name
        meta = TTS_BACKEND_META[name]
        v = voice or meta["default_voice"]
        m = model or meta["default_model"]
        if name == "kokoro":
            self._impl = KokoroTTS(device=self.device)
        elif name == "qwen3_tts":
            self._impl = Qwen3TTS(base_url=base_url, model=m, api_key=api_key, default_voice=v, device=self.device)
        elif name == "cosyvoice":
            self._impl = CosyVoiceTTS(base_url=base_url, model=m, api_key=api_key, default_voice=v)
        elif name == "chatterbox":
            self._impl = ChatterboxTTS(base_url=base_url, model=m, api_key=api_key, default_voice=v, device=self.device)
        elif name == "piper":
            self._impl = PiperTTS(base_url=base_url, model_path=m, default_voice=v)
        else:
            self._impl = OpenAICompatTTS(base_url=base_url, model=m, api_key=api_key, default_voice=v)

    @property
    def voices(self) -> tuple[str, ...]:
        return getattr(self._impl, "voices", JA_VOICES)

    @property
    def en_voices(self) -> tuple[str, ...]:
        return getattr(self._impl, "en_voices", EN_VOICES)

    def warmup(self, voice: str = "jf_alpha"):
        if hasattr(self._impl, "warmup"):
            self._impl.warmup(voice)

    def synth(self, text: str, voice: str = "jf_alpha", speed: float = 0.92, language: str = "auto") -> tuple[bytes, int]:
        lang = (language or "auto").strip().lower()
        if lang != "auto" and not backend_supports_language(self.backend_name, lang):
            compat = ", ".join(compatible_tts_backends(lang))
            raise TTSUnsupportedLanguageError(
                f"TTS backend '{self.backend_name}' does not support language '{lang}'. "
                f"Compatible backends: {compat}."
            )
        return self._impl.synth(text, voice=voice, speed=speed, language=language)
