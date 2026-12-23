"""Kotoba backend: local Japanese tutor LLM + speech recognition + pronunciation + TTS.

Run:  uvicorn server.main:app --host 0.0.0.0 --port 8765
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import numpy as np
import pykakasi
import soundfile as sf
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from scipy.signal import resample_poly

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from prompts import SYSTEM_PROMPT, pronunciation_prompt, scenario_note  # noqa: E402
from server.asr import WhisperASR  # noqa: E402
from server.llm import DEFAULT_SYSTEM_ADDENDUM, LLMUnavailable, TutorLLM  # noqa: E402
from server.tts import KokoroTTS  # noqa: E402

VERSION = "0.1.0"
KANA_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")

LLM_URL = os.environ.get("KOTOBA_LLM_URL", os.environ.get("LLM_URL", "http://127.0.0.1:8088/v1"))
LLM_MODEL_NAME = os.environ.get("KOTOBA_LLM_MODEL_NAME", "kotoba")
LLM_GGUF = os.environ.get("KOTOBA_LLM_GGUF", str(ROOT / "models" / "gguf" / "kotoba-2b-q4_k_m.gguf"))
LLAMA_BIN = os.environ.get("KOTOBA_LLAMA_BIN", str(Path.home() / "llm" / "llamacpp" / "llama-b12810" / "llama-server"))
WHISPER_URL = os.environ.get("KOTOBA_WHISPER_URL", "http://127.0.0.1:8178")
PRON_DIR = os.environ.get("KOTOBA_PRON_MODEL", str(ROOT / "models" / "wav2vec2-hiragana"))
PRON_DEVICE = os.environ.get("KOTOBA_PRON_DEVICE", "auto")
TTS_DEVICE = os.environ.get("KOTOBA_TTS_DEVICE", "cpu")
SPAWN_LLM = os.environ.get("KOTOBA_SPAWN_LLM", "1") not in ("0", "false", "no")

llm = TutorLLM(base_url=LLM_URL, model=LLM_MODEL_NAME)
asr = WhisperASR(base_url=WHISPER_URL)
tts = KokoroTTS(device=TTS_DEVICE)
kks = pykakasi.kakasi()
_pron = None
_pron_lock = threading.Lock()
_pron_error: str | None = None
_llm_proc: subprocess.Popen | None = None


def get_pron():
    global _pron, _pron_error
    if _pron is not None:
        return _pron
    with _pron_lock:
        if _pron is None:
            try:
                from server.pronunciation import PronunciationAnalyzer
                device = None if PRON_DEVICE == "auto" else PRON_DEVICE
                _pron = PronunciationAnalyzer(PRON_DIR, device=device)
                _pron_error = None
            except Exception as e:  # noqa: BLE001
                _pron_error = str(e)
                raise
    return _pron


def _preload():
    try:
        asr.ensure_started()
    except Exception as e:  # noqa: BLE001
        print("ASR preload:", e, flush=True)
    try:
        get_pron()
        print("Pronunciation model loaded on", _pron.device, flush=True)
    except Exception as e:  # noqa: BLE001
        print("Pronunciation preload failed:", e, flush=True)
    try:
        tts.warmup()
        print("TTS warm", flush=True)
    except Exception as e:  # noqa: BLE001
        print("TTS preload failed:", e, flush=True)


def _port_open(url: str) -> bool:
    try:
        u = urlparse(url)
        with socket.create_connection((u.hostname or "127.0.0.1", u.port or 80), timeout=0.8):
            return True
    except Exception:
        return False


def ensure_llm_server() -> bool:
    """Start the local llama.cpp server for the Kotoba GGUF if it is not already up."""
    global _llm_proc
    if llm.is_up():
        return True
    if not SPAWN_LLM:
        return False
    if _llm_proc is not None and _llm_proc.poll() is None:
        return True
    m = re.match(r"^http://([^:/]+)(?::(\d+))?", LLM_URL)
    host = m.group(1) if m else "127.0.0.1"
    port = m.group(2) if m and m.group(2) else "8088"
    if host not in ("127.0.0.1", "localhost", "0.0.0.0"):
        return False
    if not (Path(LLM_GGUF).exists() and Path(LLAMA_BIN).exists()):
        return False
    logpath = ROOT / "logs" / "llm-server.log"
    log = open(logpath, "ab")
    cmd = [LLAMA_BIN, "-m", LLM_GGUF, "--host", "127.0.0.1", "--port", port, "-ngl", "99",
           "-c", "4096", "-t", "8", "--jinja", "--alias", LLM_MODEL_NAME]
    cmd += shlex.split(os.environ.get("KOTOBA_LLM_ARGS", ""))
    _llm_proc = subprocess.Popen(cmd, stdout=log, stderr=log)
    llm.model = LLM_MODEL_NAME
    for _ in range(120):
        if llm.is_up():
            return True
        if _llm_proc.poll() is not None:
            return False
        time.sleep(0.5)
    return False


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except Exception:
        return None


def scenarios_list() -> list[dict]:
    data = _read_json(ROOT / "data" / "scenarios.json")
    if isinstance(data, list):
        return data
    try:
        from train.scenarios import SCENARIOS
        return [dict(s, id=i) for i, s in enumerate(SCENARIOS)]
    except Exception:
        return []


@asynccontextmanager
async def lifespan(app: FastAPI):
    threading.Thread(target=_preload, daemon=True).start()
    try:
        ensure_llm_server()
    except Exception as e:  # noqa: BLE001
        print("LLM auto-start failed:", e, flush=True)
    yield


app = FastAPI(title="Kotoba", version=VERSION, lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------

class ScenarioModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    id: int | None = None
    title_ja: str = ""
    en: str = ""
    level: str = "N5"
    register_: str = Field(default="polite", alias="register")
    tutor_role: str = "tutor"
    learner_role: str = "learner"
    goal: str = ""


class MessageModel(BaseModel):
    role: str
    content: Any = ""


class ChatRequest(BaseModel):
    messages: list[MessageModel] = Field(default_factory=list)
    scenario: ScenarioModel | None = None
    speak: bool = True
    voice: str = "jf_alpha"
    temperature: float = 0.55


class CorrectRequest(BaseModel):
    text: str
    level: str = "N5"
    speak: bool = False
    voice: str = "jf_alpha"


class SpeechChatRequest(BaseModel):
    audio_b64: str
    messages: list[MessageModel] = Field(default_factory=list)
    scenario: ScenarioModel | None = None
    speak: bool = True
    voice: str = "jf_alpha"
    target: str | None = None
    level: str = "N5"
    temperature: float = 0.55


class PronounceRequest(BaseModel):
    audio_b64: str
    target: str
    voice: str = "jf_alpha"


class TTSRequest(BaseModel):
    text: str
    voice: str = "jf_alpha"
    speed: float = 0.92


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def reading_for(text: str) -> tuple[str, str]:
    """Hiragana reading and Hepburn romaji for display (punctuation preserved).

    Only Japanese replies get a reading; English explanations that merely quote
    Japanese examples do not.
    """
    if not text or not KANA_RE.search(text):
        return "", ""
    jp = len(KANA_RE.findall(text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if jp < 2 or latin > jp * 0.8:
        return "", ""
    try:
        parts = kks.convert(text)
    except Exception:
        return "", ""
    hira = "".join(p.get("hira", p.get("orig", "")) for p in parts)
    romaji = " ".join(p.get("hepburn", "") for p in parts if p.get("hepburn", ""))
    return hira, romaji


def decode_audio_b64(b64: str) -> np.ndarray:
    if not b64:
        raise HTTPException(400, "No audio supplied.")
    raw = b64.strip()
    if raw.startswith("data:"):
        raw = raw.split(",", 1)[-1]
    try:
        data = base64.b64decode(raw, validate=False)
    except Exception:
        raise HTTPException(400, "Audio is not valid base64.")
    if len(data) < 44 or len(data) > 30_000_000:
        raise HTTPException(400, "Audio is empty or too large.")
    audio = None
    sr = None
    try:
        a, s = sf.read(io.BytesIO(data), dtype="float32", always_2d=False)
        audio, sr = a, s
    except Exception:
        pass
    if audio is None:
        tmp_in = ROOT / "logs" / f"upload-{os.getpid()}-{int(time.time() * 1000) % 100000}.bin"
        tmp_out = tmp_in.with_suffix(".wav")
        tmp_in.write_bytes(data)
        try:
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(tmp_in), "-ar", "16000", "-ac", "1",
                            "-c:a", "pcm_s16le", str(tmp_out)], check=True, timeout=30)
            audio, sr = sf.read(tmp_out, dtype="float32")
        except Exception:
            raise HTTPException(400, "Could not decode audio. Send a WAV, OGG, WebM or M4A recording.")
        finally:
            for p in (tmp_in, tmp_out):
                try:
                    p.unlink()
                except Exception:
                    pass
    audio = np.asarray(audio, dtype=np.float32)
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if sr != 16000:
        from math import gcd
        g = gcd(int(sr), 16000)
        audio = resample_poly(audio, 16000 // g, int(sr) // g).astype(np.float32)
    if len(audio) > 16000 * 30:
        audio = audio[: 16000 * 30]
    return audio


def is_silent(audio: np.ndarray) -> bool:
    if len(audio) < 16000 * 0.2:
        return True
    rms = float(np.sqrt(np.mean(audio * audio) + 1e-12))
    return rms < 0.0025


def format_history(messages: list[MessageModel]) -> list[dict]:
    out: list[dict] = []
    for m in messages[-20:]:
        role = m.role if m.role in ("user", "assistant") else "user"
        c = m.content
        if isinstance(c, (dict, list)):
            content = json.dumps(c, ensure_ascii=False, separators=(",", ":"))
        else:
            content = str(c or "").strip()
        if not content:
            continue
        out.append({"role": role, "content": content})
    # keep the most recent 16 messages; a leading assistant greeting is valid
    # (roleplay openings have no synthetic user turn in the client history).
    return out[-16:]


def build_system(scenario: ScenarioModel | None) -> str:
    if scenario is None:
        return SYSTEM_PROMPT
    note = scenario_note(scenario.title_ja or scenario.en, scenario.tutor_role, scenario.level, scenario.register_, scenario.goal)
    return SYSTEM_PROMPT + note + DEFAULT_SYSTEM_ADDENDUM


def enrich_teacher(teacher: dict, speak: bool, voice: str) -> dict:
    reply = teacher.get("reply", "")
    hira, romaji = reading_for(reply)
    out = dict(teacher)
    out["reading"] = hira
    out["romaji"] = romaji
    out["assistant_json"] = json.dumps(teacher, ensure_ascii=False, separators=(",", ":"))
    out["audio_wav_b64"] = ""
    out["audio_ms"] = 0
    # Only synthesize replies that are predominantly Japanese; English
    # explanations that quote a few Japanese words would sound wrong in Kokoro.
    if speak and hira:
        try:
            wav, ms = tts.synth(reply, voice=voice)
            out["audio_wav_b64"] = base64.b64encode(wav).decode()
            out["audio_ms"] = ms
        except Exception as e:  # noqa: BLE001
            out["tts_error"] = str(e)
    return out


def do_chat(messages: list[MessageModel], scenario: ScenarioModel | None, speak: bool, voice: str,
            temperature: float = 0.55) -> dict:
    history = format_history(messages)
    if not history or history[-1]["role"] != "user":
        raise HTTPException(400, "The last message must be from the user.")
    convo = [{"role": "system", "content": build_system(scenario)}] + history
    try:
        teacher = llm.chat_json(convo, max_tokens=768, temperature=temperature)
    except LLMUnavailable as e:
        raise HTTPException(503, f"The local tutor model is not running yet: {e}")
    if not teacher.get("reply"):
        raise HTTPException(502, "The tutor model returned an empty reply.")
    return enrich_teacher(teacher, speak, voice)


def compact_report(report: dict) -> dict:
    return {
        "score": report.get("score"),
        "target": report.get("target"),
        "kana": report.get("kana"),
        "heard": report.get("heard"),
        "issues": [{k: v for k, v in it.items() if k in ("type", "severity", "kana", "romaji", "hint", "observed_ms", "expected_ms", "observed")}
                   for it in report.get("issues", [])],
        "fluency": report.get("fluency"),
    }


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/health")
def health():
    pron_ready = _pron is not None
    return {
        "status": "ok",
        "version": VERSION,
        "llm": {"up": llm.is_up(), "url": LLM_URL, "model": LLM_MODEL_NAME},
        "asr": {"up": asr.is_up(), "url": WHISPER_URL},
        "tts": {"voices": list(tts.voices), "device": tts.device},
        "pronunciation": {"ready": pron_ready, "device": getattr(_pron, "device", None), "error": _pron_error},
    }


@app.get("/api/config")
def api_config():
    return {
        "version": VERSION,
        "voices": list(tts.voices),
        "default_voice": "jf_alpha",
        "levels": ["N5", "N4", "N3"],
        "scenario_count": len(scenarios_list()),
        "llm_url": LLM_URL,
        "model": LLM_MODEL_NAME,
    }


@app.get("/api/scenarios")
def api_scenarios():
    return {"scenarios": scenarios_list()}


@app.post("/api/chat")
def api_chat(req: ChatRequest):
    teacher = do_chat(req.messages, req.scenario, req.speak, req.voice, req.temperature)
    return teacher


@app.post("/api/correct")
def api_correct(req: CorrectRequest):
    text = req.text.strip()
    if not text:
        raise HTTPException(400, "Nothing to correct.")
    msg = (f"Please correct my Japanese (learner level {req.level}). Explain anything that is wrong or unnatural, "
           f"and tell me how a native speaker would say it.\n\n{text}")
    msgs = [MessageModel(role="user", content=msg)]
    return do_chat(msgs, None, req.speak, req.voice, 0.45)


def _transcribe_and_analyze(audio: np.ndarray, target: str | None) -> tuple[dict, dict]:
    if is_silent(audio):
        return {"text": "", "confidence": 0.0, "duration": len(audio) / 16000.0}, {}
    try:
        tr = asr.transcribe(audio)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, f"Speech recognition is not available: {e}")
    if target:
        try:
            report = get_pron().analyze(audio, target, tr["text"], asr_confidence=tr["confidence"], free_mode=False)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(503, f"Pronunciation analyzer failed: {e}")
    else:
        try:
            report = get_pron().analyze(audio, None, tr["text"], asr_confidence=tr["confidence"], free_mode=True)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(503, f"Pronunciation analyzer failed: {e}")
    return tr, report


def speech_chat(req: SpeechChatRequest) -> dict:
    audio = decode_audio_b64(req.audio_b64)
    tr, report = _transcribe_and_analyze(audio, req.target)
    transcript = tr.get("text", "").strip()
    if not transcript and not req.target:
        return {"ok": False, "error": "no_speech", "message": "I didn't catch any Japanese. Tap the mic and try again.",
                "transcript": tr.get("text", ""), "asr_confidence": tr.get("confidence", 0.0), "pronunciation": report}
    if req.target:
        return speech_pronounce_inner(audio, req.target, req.voice, tr, report, transcript)
    msgs = list(req.messages) + [MessageModel(role="user", content=transcript)]
    teacher = do_chat(msgs, req.scenario, req.speak, req.voice, req.temperature)
    return {"ok": True, "transcript": transcript, "asr_confidence": tr.get("confidence", 0.0),
            "pronunciation": report, "teacher": teacher}


def speech_pronounce_inner(audio: np.ndarray, target: str, voice: str, tr: dict, report: dict, transcript: str) -> dict:
    prompt = pronunciation_prompt(target, transcript or "(nothing recognized)", compact_report(report))
    convo = [{"role": "system", "content": SYSTEM_PROMPT},
             {"role": "user", "content": prompt + "\n\n(Put the coaching in reply as English text with Japanese/romaji examples. translation is \"\". corrections is []. tip is one short retry instruction.)"}]
    teacher = None
    try:
        teacher = llm.chat_json(convo, max_tokens=450, temperature=0.45)
        teacher["translation"] = ""
        teacher["corrections"] = []
        teacher["assistant_json"] = json.dumps(teacher, ensure_ascii=False, separators=(",", ":"))
        teacher["audio_wav_b64"] = ""
        teacher["audio_ms"] = 0
    except LLMUnavailable as e:
        teacher = {"reply": "", "translation": "", "corrections": [], "tip": "", "assistant_json": "",
                   "audio_wav_b64": "", "audio_ms": 0, "error": str(e)}
    return {"ok": True, "target": target, "transcript": transcript, "asr_confidence": tr.get("confidence", 0.0),
            "pronunciation": report, "teacher": teacher}


@app.post("/api/speech/chat")
def api_speech_chat(req: SpeechChatRequest):
    return speech_chat(req)


@app.post("/api/pronounce")
def api_pronounce(req: PronounceRequest):
    target = req.target.strip()
    if not target:
        raise HTTPException(400, "No target sentence supplied.")
    audio = decode_audio_b64(req.audio_b64)
    tr, report = _transcribe_and_analyze(audio, target)
    hira, romaji = reading_for(target)
    res = speech_pronounce_inner(audio, target, req.voice, tr, report, tr.get("text", "").strip())
    res["target_reading"] = hira
    res["target_romaji"] = romaji
    return res


@app.post("/api/tts")
def api_tts(req: TTSRequest):
    try:
        wav, ms = tts.synth(req.text, voice=req.voice, speed=req.speed)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"TTS failed: {e}")
    return Response(content=wav, media_type="audio/wav", headers={"X-Duration-Ms": str(ms)})


@app.post("/api/transcribe")
async def api_transcribe(request: Request):
    """Debug/multipart helper: accepts raw audio body or multipart `file`, returns ASR only."""
    data = await request.body()
    if request.headers.get("content-type", "").startswith("multipart/"):
        try:
            form = await request.form()
            f = form.get("file")
            data = await f.read() if f is not None else data
        except Exception:
            pass
        if request.headers.get("x-audio-b64") == "1":
            pass
    audio = decode_audio_b64(base64.b64encode(data).decode())
    tr, report = _transcribe_and_analyze(audio, None)
    return {"transcript": tr.get("text", ""), "asr_confidence": tr.get("confidence", 0.0), "pronunciation": report}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server.main:app", host="0.0.0.0", port=int(os.environ.get("KOTOBA_PORT", "8765")), log_level="info")
