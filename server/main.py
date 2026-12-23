"""Kotoba backend: local language tutor LLM + speech stack + language packs.

The core model is a single trained tutor LLM.  An active language pack selected
per request supplies the target language, prompt instructions, levels, voices,
ASR language, pronunciation engine and UI strings.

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
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import numpy as np
import soundfile as sf
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from scipy.signal import resample_poly

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from packs import DEFAULT_PACK_ID, get_pack, list_packs, pack_summary  # noqa: E402
from prompts import build_system_prompt, pronunciation_prompt, scenario_addendum, scenario_note  # noqa: E402
from server.asr import WhisperASR  # noqa: E402
from server.llm import LLMUnavailable, TutorLLM  # noqa: E402
from server.pronunciation_transcript import TranscriptAnalyzer  # noqa: E402
from server.tts import KokoroTTS  # noqa: E402

VERSION = "0.2.0"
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
_kks = None
_kks_lock = threading.Lock()
_pron: dict[tuple[str, str], Any] = {}
_pron_lock = threading.Lock()
_pron_error: str | None = None
_llm_proc: subprocess.Popen | None = None


def get_pack_or_404(pack_id: str | None = None) -> dict[str, Any]:
    try:
        return get_pack(pack_id)
    except (FileNotFoundError, ValueError) as e:
        raise HTTPException(404, f"Unknown language pack: {pack_id or DEFAULT_PACK_ID}") from e


def _kakasi():
    global _kks
    if _kks is None:
        with _kks_lock:
            if _kks is None:
                import pykakasi
                _kks = pykakasi.kakasi()
    return _kks


def _pron_model_dir(pack: dict[str, Any]) -> str:
    if os.environ.get("KOTOBA_PRON_MODEL"):
        return PRON_DIR
    model = pack["speech"]["pronunciation"].get("model") or "models/wav2vec2-hiragana"
    path = Path(model)
    if not path.is_absolute():
        path = ROOT / path
    return str(path)


def get_pron(pack: dict[str, Any] | None = None):
    """Return the pronunciation analyzer for the active pack's engine."""
    global _pron_error
    pack = pack or get_pack()
    pron_cfg = pack["speech"]["pronunciation"]
    engine = pron_cfg.get("engine", "transcript")
    if engine == "transcript":
        return TranscriptAnalyzer()
    if engine in ("ja-mora", "ja-acoustic"):
        model_dir = _pron_model_dir(pack)
        key = (engine, model_dir)
        if key in _pron:
            return _pron[key]
        with _pron_lock:
            if key not in _pron:
                try:
                    from server.pronunciation import PronunciationAnalyzer
                    device = None if PRON_DEVICE == "auto" else PRON_DEVICE
                    _pron[key] = PronunciationAnalyzer(model_dir, device=device)
                    _pron_error = None
                except Exception as e:  # noqa: BLE001
                    _pron_error = str(e)
                    raise
        return _pron[key]
    raise RuntimeError(f"Pronunciation engine '{engine}' is not available for pack '{pack['id']}'")


def _preload():
    try:
        asr.ensure_started()
    except Exception as e:  # noqa: BLE001
        print("ASR preload:", e, flush=True)
    try:
        default_pack = get_pack()
        if default_pack["speech"]["pronunciation"].get("engine", "transcript").startswith("ja-"):
            analyzer = get_pron(default_pack)
            device = getattr(analyzer, "device", None)
            print(f"Pronunciation model loaded for {default_pack['id']} on {device}", flush=True)
    except Exception as e:  # noqa: BLE001
        print("Pronunciation preload failed:", e, flush=True)
    try:
        default_pack = get_pack()
        tts_cfg = default_pack["speech"]["tts"]
        voices = tts_cfg.get("voices") or []
        if voices and tts_cfg.get("engine") == "kokoro":
            tts.warmup(voices[0]["id"], lang_code=tts_cfg.get("lang_code"))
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


def scenarios_list(pack: dict[str, Any] | None = None) -> list[dict]:
    pack = pack or get_pack()
    return list(pack.get("scenarios") or [])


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
    title: str = ""
    title_native: str = ""
    title_ja: str = ""
    en: str = ""
    level: str = ""
    register_: str = Field(default="polite", alias="register")
    tutor_role: str = "tutor"
    learner_role: str = "learner"
    goal: str = ""
    pack: str = ""

    def display_title(self) -> str:
        return self.title or self.title_native or self.title_ja or self.en


class MessageModel(BaseModel):
    role: str
    content: Any = ""


class ChatRequest(BaseModel):
    messages: list[MessageModel] = Field(default_factory=list)
    scenario: ScenarioModel | None = None
    speak: bool = True
    voice: str | None = None
    pack: str | None = None
    temperature: float = 0.55


class CorrectRequest(BaseModel):
    text: str
    level: str | None = None
    speak: bool = False
    voice: str | None = None
    pack: str | None = None


class SpeechChatRequest(BaseModel):
    audio_b64: str
    messages: list[MessageModel] = Field(default_factory=list)
    scenario: ScenarioModel | None = None
    speak: bool = True
    voice: str | None = None
    pack: str | None = None
    target: str | None = None
    level: str | None = None
    temperature: float = 0.55


class PronounceRequest(BaseModel):
    audio_b64: str
    target: str
    voice: str | None = None
    pack: str | None = None


class TTSRequest(BaseModel):
    text: str
    voice: str | None = None
    speed: float = 0.92
    pack: str | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def resolve_voice(pack: dict[str, Any], voice: str | None) -> str:
    tts_cfg = pack["speech"]["tts"]
    voices = [v["id"] for v in tts_cfg.get("voices") or []]
    if voice and voice in voices:
        return voice
    default = tts_cfg.get("default_voice") or (voices[0] if voices else "")
    return default


def reading_for(text: str, pack: dict[str, Any] | None = None) -> tuple[str, str]:
    """Reading and romanization for display, when the pack supports it.

    Only Japanese currently has a reading engine (pykakasi).  English
    explanations that merely quote target-language examples do not get one.
    """
    pack = pack or get_pack()
    if pack["reading"].get("engine") != "pykakasi":
        return "", ""
    if not text or not KANA_RE.search(text):
        return "", ""
    jp = len(KANA_RE.findall(text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if jp < 2 or latin > jp * 0.8:
        return "", ""
    try:
        parts = _kakasi().convert(text)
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


def build_system(pack: dict[str, Any], scenario: ScenarioModel | None) -> str:
    prompt = build_system_prompt(pack)
    if scenario is None:
        return prompt
    title = scenario.display_title()
    note = scenario_note(title, scenario.tutor_role, scenario.level or pack["tutor"]["default_level"],
                         scenario.register_, scenario.goal)
    return prompt + note + scenario_addendum(pack)


def enrich_teacher(teacher: dict, speak: bool, voice: str, pack: dict[str, Any]) -> dict:
    reply = teacher.get("reply", "")
    reading, romanization = reading_for(reply, pack)
    out = dict(teacher)
    out["reading"] = reading
    out["romaji"] = romanization
    out["assistant_json"] = json.dumps(teacher, ensure_ascii=False, separators=(",", ":"))
    out["audio_wav_b64"] = ""
    out["audio_ms"] = 0
    tts_cfg = pack["speech"]["tts"]
    voices = [v["id"] for v in tts_cfg.get("voices") or []]
    # Speak only target-language conversation replies (they carry an English
    # translation); English explanations/coaching have translation "" and
    # should not be read in the target-language voice.
    should_speak = bool(speak and voices and tts_cfg.get("engine") != "none" and teacher.get("translation"))
    if should_speak:
        try:
            wav, ms = tts.synth(reply, voice=resolve_voice(pack, voice),
                                lang_code=tts_cfg.get("lang_code") or None)
            out["audio_wav_b64"] = base64.b64encode(wav).decode()
            out["audio_ms"] = ms
        except Exception as e:  # noqa: BLE001
            out["tts_error"] = str(e)
    return out


def do_chat(messages: list[MessageModel], scenario: ScenarioModel | None, speak: bool, voice: str | None,
            temperature: float, pack: dict[str, Any]) -> dict:
    history = format_history(messages)
    if not history or history[-1]["role"] != "user":
        raise HTTPException(400, "The last message must be from the user.")
    convo = [{"role": "system", "content": build_system(pack, scenario)}] + history
    try:
        teacher = llm.chat_json(convo, max_tokens=768, temperature=temperature)
    except LLMUnavailable as e:
        raise HTTPException(503, f"The local tutor model is not running yet: {e}")
    if not teacher.get("reply"):
        raise HTTPException(502, "The tutor model returned an empty reply.")
    return enrich_teacher(teacher, speak, resolve_voice(pack, voice), pack)


def compact_report(report: dict) -> dict:
    return {
        "score": report.get("score"),
        "target": report.get("target"),
        "kana": report.get("kana"),
        "heard": report.get("heard"),
        "engine": report.get("engine", "ja-mora"),
        "issues": [{k: v for k, v in it.items() if k in ("type", "severity", "kana", "romaji", "hint", "observed_ms", "expected_ms", "observed")}
                   for it in report.get("issues", [])],
        "fluency": report.get("fluency"),
    }


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/health")
def health():
    default_pack = get_pack()
    pron_cfg = default_pack["speech"]["pronunciation"]
    engine = pron_cfg.get("engine", "transcript")
    if engine == "transcript":
        pron_ready = True
    elif engine.startswith("ja-"):
        key = (engine, _pron_model_dir(default_pack))
        pron_ready = key in _pron
    else:
        pron_ready = False
    return {
        "status": "ok",
        "version": VERSION,
        "default_pack": default_pack["id"],
        "packs": [p["id"] for p in list_packs()],
        "llm": {"up": llm.is_up(), "url": LLM_URL, "model": LLM_MODEL_NAME},
        "asr": {"up": asr.is_up(), "url": WHISPER_URL},
        "tts": {"voices": [v["id"] for v in default_pack["speech"]["tts"].get("voices") or []],
                "device": tts.device},
        "pronunciation": {"engine": engine, "ready": pron_ready,
                          "device": getattr(_pron.get((engine, _pron_model_dir(default_pack))), "device", None)
                          if engine.startswith("ja-") else None,
                          "error": _pron_error if engine.startswith("ja-") else None},
    }


@app.get("/api/packs")
def api_packs():
    return {"packs": list_packs(), "default_pack": DEFAULT_PACK_ID}


@app.get("/api/config")
def api_config(pack: str | None = None):
    p = get_pack_or_404(pack)
    tts_cfg = p["speech"]["tts"]
    pron_cfg = p["speech"]["pronunciation"]
    return {
        "version": VERSION,
        "default_pack": DEFAULT_PACK_ID,
        "pack": pack_summary(p),
        "voices": [v["id"] for v in tts_cfg.get("voices") or []],
        "voice_options": tts_cfg.get("voices") or [],
        "default_voice": tts_cfg.get("default_voice", ""),
        "levels": p["tutor"]["levels"],
        "default_level": p["tutor"]["default_level"],
        "level_prefix": p["tutor"]["level_prefix"],
        "scenario_count": len(scenarios_list(p)),
        "llm_url": LLM_URL,
        "model": LLM_MODEL_NAME,
        "ui": p["ui"],
        "reading": p["reading"],
        "pronunciation": {
            "engine": pron_cfg.get("engine", "transcript"),
            "unit": pron_cfg.get("unit", "sound"),
            "unit_plural": pron_cfg.get("unit_plural", "sounds"),
            "supported": pron_cfg.get("engine", "transcript") != "none",
        },
    }


@app.get("/api/phrases")
def api_phrases(pack: str | None = None):
    p = get_pack_or_404(pack)
    return {"pack": p["id"], "phrases": p.get("phrases") or []}


@app.get("/api/scenarios")
def api_scenarios(pack: str | None = None):
    p = get_pack_or_404(pack)
    return {"pack": p["id"], "scenarios": scenarios_list(p)}


@app.post("/api/chat")
def api_chat(req: ChatRequest):
    p = get_pack_or_404(req.pack)
    return do_chat(req.messages, req.scenario, req.speak, req.voice, req.temperature, p)


@app.post("/api/correct")
def api_correct(req: CorrectRequest):
    p = get_pack_or_404(req.pack)
    text = req.text.strip()
    if not text:
        raise HTTPException(400, "Nothing to correct.")
    language = p["tutor"]["language"]
    level = req.level or p["tutor"]["default_level"]
    msg = (f"Please correct my {language} (learner level {level}). Explain anything that is wrong or unnatural, "
           f"and tell me how a native speaker would say it.\n\n{text}")
    msgs = [MessageModel(role="user", content=msg)]
    return do_chat(msgs, None, req.speak, req.voice, 0.45, p)


def _transcribe_and_analyze(audio: np.ndarray, target: str | None, pack: dict[str, Any]) -> tuple[dict, dict]:
    lang = pack["speech"]["asr"].get("language", pack["id"])
    if is_silent(audio):
        return {"text": "", "confidence": 0.0, "duration": len(audio) / 16000.0}, {}
    try:
        tr = asr.transcribe(audio, language=lang)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, f"Speech recognition is not available: {e}")
    try:
        analyzer = get_pron(pack)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, f"Pronunciation analyzer is not available for {pack['name']}: {e}")
    try:
        report = analyzer.analyze(audio, target, tr["text"], asr_confidence=tr["confidence"],
                                  free_mode=not bool(target))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, f"Pronunciation analyzer failed: {e}")
    return tr, report


def speech_chat(req: SpeechChatRequest) -> dict:
    p = get_pack_or_404(req.pack)
    audio = decode_audio_b64(req.audio_b64)
    tr, report = _transcribe_and_analyze(audio, req.target, p)
    transcript = tr.get("text", "").strip()
    language = p["tutor"]["language"]
    if not transcript and not req.target:
        return {"ok": False, "error": "no_speech",
                "message": f"I didn't catch any {language}. Tap the mic and try again.",
                "transcript": tr.get("text", ""), "asr_confidence": tr.get("confidence", 0.0),
                "pronunciation": report}
    if req.target:
        return speech_pronounce_inner(audio, req.target, req.voice, tr, report, transcript, p)
    msgs = list(req.messages) + [MessageModel(role="user", content=transcript)]
    teacher = do_chat(msgs, req.scenario, req.speak, req.voice, req.temperature, p)
    return {"ok": True, "transcript": transcript, "asr_confidence": tr.get("confidence", 0.0),
            "pronunciation": report, "teacher": teacher}


def speech_pronounce_inner(audio: np.ndarray, target: str, voice: str | None, tr: dict, report: dict,
                           transcript: str, pack: dict[str, Any]) -> dict:
    language = pack["tutor"]["language"]
    prompt = pronunciation_prompt(target, transcript or "(nothing recognized)", compact_report(report), language)
    convo = [{"role": "system", "content": build_system_prompt(pack)},
             {"role": "user", "content": prompt + f"\n\n(Put the coaching in reply as English text with {language} examples. "
                                                  "translation is \"\". corrections is []. tip is one short retry instruction.)"}]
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
    p = get_pack_or_404(req.pack)
    target = req.target.strip()
    if not target:
        raise HTTPException(400, "No target sentence supplied.")
    audio = decode_audio_b64(req.audio_b64)
    tr, report = _transcribe_and_analyze(audio, target, p)
    reading, romanization = reading_for(target, p)
    res = speech_pronounce_inner(audio, target, req.voice, tr, report, tr.get("text", "").strip(), p)
    res["target_reading"] = reading
    res["target_romaji"] = romanization
    return res


@app.post("/api/tts")
def api_tts(req: TTSRequest):
    p = get_pack_or_404(req.pack)
    tts_cfg = p["speech"]["tts"]
    voices = [v["id"] for v in tts_cfg.get("voices") or []]
    if not voices or tts_cfg.get("engine") == "none":
        raise HTTPException(501, f"No TTS voices are configured for {p['name']}.")
    try:
        wav, ms = tts.synth(req.text, voice=resolve_voice(p, req.voice), speed=req.speed,
                            lang_code=tts_cfg.get("lang_code") or None)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"TTS failed: {e}")
    return Response(content=wav, media_type="audio/wav", headers={"X-Duration-Ms": str(ms)})


@app.post("/api/transcribe")
async def api_transcribe(request: Request, pack: str | None = None):
    """Debug/multipart helper: accepts raw audio body or multipart `file`, returns ASR only."""
    data = await request.body()
    if request.headers.get("content-type", "").startswith("multipart/"):
        try:
            form = await request.form()
            f = form.get("file")
            data = await f.read() if f is not None else data
            if form.get("pack"):
                pack = str(form.get("pack"))
        except Exception:
            pass
    p = get_pack_or_404(pack)
    audio = decode_audio_b64(base64.b64encode(data).decode())
    tr, report = _transcribe_and_analyze(audio, None, p)
    return {"pack": p["id"], "transcript": tr.get("text", ""), "asr_confidence": tr.get("confidence", 0.0),
            "pronunciation": report}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server.main:app", host="0.0.0.0", port=int(os.environ.get("KOTOBA_PORT", "8765")), log_level="info")
