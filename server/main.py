"""Kotoba backend: local/BYO-LLM Japanese tutor + native OpenAI tool calling + SQLite SRS + ASR + Pronunciation + TTS.

Run:  uvicorn server.main:app --host 0.0.0.0 --port 18472
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import shlex
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import numpy as np
import pykakasi
import soundfile as sf
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from scipy.signal import resample_poly

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from prompts import (  # noqa: E402
    SYSTEM_PROMPT,
    learner_context_note,
    pronunciation_prompt,
    reading_prompt,
    scenario_note,
    translation_prompt,
)
from server.anki import export_vocab_csv, parse_anki_apkg, parse_vocab_csv  # noqa: E402
from server.asr import WhisperASR  # noqa: E402
from server.auth import AuthStore, UserDBPool  # noqa: E402
from server.backup import export_backup_zip, restore_backup_zip  # noqa: E402
from server.curriculum import (  # noqa: E402
    build_guided_units,
    generate_script_quiz,
    get_script_deck,
)
from server.db import VALID_LEVELS, KotobaDB  # noqa: E402
from server.dictionary import (  # noqa: E402
    JapaneseDictionary,
    analyze_immersion_text,
    tokenize_text,
)
from server.full_dictionary import (  # noqa: E402
    delete_full_dictionary,
    get_install_status,
    list_dictionary_statuses,
    start_background_install,
)
from server.llm import (  # noqa: E402
    DEFAULT_SYSTEM_ADDENDUM,
    LLMUnavailable,
    ToolsUnsupportedError,
    TutorLLM,
)
from server.packs import PackRegistry  # noqa: E402
from server.pron_backend import create_pronunciation_backend  # noqa: E402
from server.prosody import (  # noqa: E402
    build_weak_phoneme_drill,
    compare_pitch_contours,
    extract_phoneme_observations,
)
from server.subtitles import mine_i_plus_one_subtitles  # noqa: E402
from server.tools import ToolExecutor, ToolRunContext, tools_for_mode  # noqa: E402
from server.tts import (  # noqa: E402
    TTS_BACKEND_META,
    TTSManager,
    TTSUnsupportedLanguageError,
    backend_supports_language,
    compatible_tts_backends,
)

VERSION = "0.2.0"
KANA_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")
MAX_AUDIO_SECONDS = 120

ENV_LLM_URL = os.environ.get("KOTOBA_LLM_URL", os.environ.get("LLM_URL", "http://127.0.0.1:8088/v1"))
ENV_LLM_MODEL = os.environ.get("KOTOBA_LLM_MODEL_NAME", "kotoba")
ENV_LLM_API_KEY = os.environ.get("KOTOBA_LLM_API_KEY", os.environ.get("OPENAI_API_KEY", ""))
LLM_GGUF = os.environ.get("KOTOBA_LLM_GGUF", str(ROOT / "models" / "gguf" / "kotoba-2b-q4_k_m.gguf"))
LLAMA_BIN = os.environ.get("KOTOBA_LLAMA_BIN", str(Path.home() / "llm" / "llamacpp" / "llama-b12810" / "llama-server"))
WHISPER_URL = os.environ.get("KOTOBA_WHISPER_URL", "http://127.0.0.1:8178")
PRON_DIR = os.environ.get("KOTOBA_PRON_MODEL", str(ROOT / "models" / "wav2vec2-hiragana"))
PRON_DEVICE = os.environ.get("KOTOBA_PRON_DEVICE", "auto")
TTS_DEVICE = os.environ.get("KOTOBA_TTS_DEVICE", "cpu")
ENV_TTS_BACKEND = os.environ.get("KOTOBA_TTS_BACKEND", "kokoro")
ENV_TTS_URL = os.environ.get("KOTOBA_TTS_URL", "")
ENV_TTS_MODEL = os.environ.get("KOTOBA_TTS_MODEL", "")
ENV_TTS_VOICE = os.environ.get("KOTOBA_TTS_VOICE", "jf_alpha")
ENV_TTS_API_KEY = os.environ.get("KOTOBA_TTS_API_KEY", "")
SPAWN_LLM = os.environ.get("KOTOBA_SPAWN_LLM", "1") not in ("0", "false", "no")
API_TOKEN = os.environ.get("KOTOBA_API_TOKEN", "").strip()

db = KotobaDB()
db.seed_vocab_from_file()
auth_store = AuthStore()
auth_store.ensure_env_admin()
user_db_pool = UserDBPool(default_db=db)

_ACTIVE_USER_DB: ContextVar[KotobaDB | None] = ContextVar("_ACTIVE_USER_DB", default=None)


def _get_db() -> KotobaDB:
    return _ACTIVE_USER_DB.get() or db


class _ScopedDBProxy:
    """Transparent proxy delegating attribute access to the active request's user DB."""

    def __getattr__(self, name: str) -> Any:
        return getattr(_get_db(), name)


_scoped_db = _ScopedDBProxy()
packs = PackRegistry()
dictionary = JapaneseDictionary(_scoped_db)

_init_llm_cfg = db.get_llm_config(ENV_LLM_URL, ENV_LLM_MODEL, ENV_LLM_API_KEY, mask_key=False)
llm = TutorLLM(
    base_url=_init_llm_cfg["base_url"],
    model=_init_llm_cfg["model"],
    api_key=_init_llm_cfg["api_key"],
)
asr = WhisperASR(base_url=WHISPER_URL)
_init_tts_cfg = db.get_tts_config(ENV_TTS_BACKEND, ENV_TTS_URL, ENV_TTS_MODEL, ENV_TTS_VOICE, ENV_TTS_API_KEY, mask_key=False)
tts = TTSManager(
    backend=_init_tts_cfg["backend"],
    base_url=_init_tts_cfg["base_url"],
    model=_init_tts_cfg["model"],
    voice=_init_tts_cfg["voice"],
    api_key=_init_tts_cfg["api_key"],
    device=TTS_DEVICE,
)
kks = pykakasi.kakasi()
_pron = None
_pron_lock = threading.Lock()
_pron_error: str | None = None
_llm_proc: subprocess.Popen | None = None


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def scenarios_list(target_lang: str | None = None) -> list[dict]:
    tgt = target_lang or _get_db().get_profile().get("target_lang", "ja")
    pack_scens = packs.scenarios_for(tgt)
    if pack_scens:
        return pack_scens
    data = _read_json(ROOT / "data" / "scenarios.json")
    if isinstance(data, list):
        return data
    try:
        from train.scenarios import SCENARIOS
        return [dict(s, id=i) for i, s in enumerate(SCENARIOS)]
    except Exception:
        return []


tool_executor = ToolExecutor(
    db=_scoped_db,
    dictionary=dictionary,
    scenarios_fn=scenarios_list,
    tts_fn=lambda text, voice, speed, lang: tts.synth(text, voice=voice, speed=speed, language=lang),
)


def get_pron():
    global _pron, _pron_error
    if _pron is not None:
        return _pron
    with _pron_lock:
        if _pron is None:
            try:
                device = None if PRON_DEVICE == "auto" else PRON_DEVICE
                _pron = create_pronunciation_backend(
                    model_dir=PRON_DIR,
                    device=device,
                    pack_registry=packs,
                )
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
        pron = get_pron()
        print("Pronunciation model loaded on", getattr(pron, "device", "auto"), flush=True)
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
    """Start the local llama.cpp server for the Kotoba GGUF if configured for localhost and not up."""
    global _llm_proc
    if llm.is_up():
        return True
    if not SPAWN_LLM:
        return False
    if _llm_proc is not None and _llm_proc.poll() is None:
        return True
    m = re.match(r"^http://([^:/]+)(?::(\d+))?", llm.base_url)
    host = m.group(1) if m else "127.0.0.1"
    port = m.group(2) if m and m.group(2) else "8088"
    if host not in ("127.0.0.1", "localhost", "0.0.0.0"):
        return False
    if not (Path(LLM_GGUF).exists() and Path(LLAMA_BIN).exists()):
        return False
    logpath = ROOT / "logs" / "llm-server.log"
    logpath.parent.mkdir(parents=True, exist_ok=True)
    log = open(logpath, "ab")
    cmd = [
        LLAMA_BIN, "-m", LLM_GGUF, "--host", "127.0.0.1", "--port", port, "-ngl", "99",
        "-c", os.environ.get("KOTOBA_LLM_CTX", "8192"), "-t", "8", "--jinja", "--alias", llm.model,
    ]
    cmd += shlex.split(os.environ.get("KOTOBA_LLM_ARGS", ""))
    _llm_proc = subprocess.Popen(cmd, stdout=log, stderr=log)
    for _ in range(120):
        if llm.is_up():
            return True
        if _llm_proc.poll() is not None:
            return False
        time.sleep(0.5)
    return False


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


_PUBLIC_API_PATHS = frozenset({
    "/api/health",
    "/api/auth/status",
    "/api/auth/login",
    "/api/auth/register",
})


def _extract_request_token(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.query_params.get("token", "").strip()


def _require_admin(request: Request) -> dict[str, Any]:
    user = getattr(request.state, "user", None)
    if auth_store.has_any_users():
        if not user or not user.get("is_admin"):
            raise HTTPException(403, "Admin privileges required")
    return user or {"id": "local", "username": "local", "display_name": "Local", "is_admin": True}


@app.middleware("http")
async def bearer_auth_middleware(request: Request, call_next):
    path = request.url.path
    request.state.user = None
    request.state.token = ""
    ctx_token = None
    try:
        if not path.startswith("/api/"):
            return await call_next(request)

        raw_token = _extract_request_token(request)
        env_token = os.environ.get("KOTOBA_API_TOKEN", API_TOKEN).strip()
        auth_required_flag = os.environ.get("KOTOBA_AUTH_REQUIRED", "1").strip() != "0"

        if raw_token:
            user = auth_store.verify_session_token(raw_token)
            if user is not None:
                request.state.user = user
                request.state.token = raw_token
                user_db = user_db_pool.get_db_for_user(user["id"])
                ctx_token = _ACTIVE_USER_DB.set(user_db)
            elif env_token and raw_token == env_token:
                request.state.user = {
                    "id": "local",
                    "username": "local",
                    "display_name": "Local",
                    "is_admin": True,
                    "is_active": True,
                }
                request.state.token = raw_token

        if path in _PUBLIC_API_PATHS:
            return await call_next(request)

        if request.state.user is None:
            if env_token:
                return JSONResponse(status_code=401, content={"detail": "Invalid or missing bearer token."})
            if auth_store.has_any_users() and auth_required_flag:
                return JSONResponse(status_code=401, content={"detail": "Authentication required"})
            request.state.user = {
                "id": "local",
                "username": "local",
                "display_name": "Local",
                "is_admin": True,
                "is_active": True,
            }

        return await call_next(request)
    finally:
        if ctx_token is not None:
            _ACTIVE_USER_DB.reset(ctx_token)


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
    session_id: str | None = None
    mode: str = "chat"
    active_drill_summary: str = ""
    feedback_mode: str = "coach"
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
    session_id: str | None = None
    mode: str = "chat"
    active_drill_summary: str = ""
    feedback_mode: str = "coach"
    speak: bool = True
    voice: str = "jf_alpha"
    target: str | None = None
    level: str = "N5"
    temperature: float = 0.55


class HVPTQuizRequest(BaseModel):
    pack: str | None = None
    pattern: str | None = None
    speak: bool = True


class ClozeRequest(BaseModel):
    pack: str | None = None
    card_id: str | None = None


class ShadowRequest(BaseModel):
    text: str
    speed: float = 0.85
    voice: str | None = None
    language: str | None = None


class CatchUpRequest(BaseModel):
    background: str


class PronounceRequest(BaseModel):
    audio_b64: str
    target: str
    voice: str = "jf_alpha"
    active_drill_summary: str = ""


class ReadingGenerateRequest(BaseModel):
    level: str | None = None
    topic: str = ""
    custom_text: str = ""


class ReadingEvaluateRequest(BaseModel):
    audio_b64: str
    title: str = "Reading Practice"
    passage: str
    target_vocab: list[str] = Field(default_factory=list)
    voice: str = "jf_alpha"


class TranslateGenerateRequest(BaseModel):
    direction: str = "en_to_ja"
    level: str | None = None
    listening_only: bool = False
    voice: str = "jf_alpha"


class TranslateEvaluateRequest(BaseModel):
    audio_b64: str
    direction: str = "en_to_ja"
    source_text: str
    reference_translation: str = ""
    target_vocab: list[str] = Field(default_factory=list)
    voice: str = "jf_alpha"


class TTSRequest(BaseModel):
    text: str
    voice: str = "jf_alpha"
    speed: float = 0.92
    language: str = "auto"


class VocabCreateRequest(BaseModel):
    word: str
    reading: str = ""
    meaning: str = ""
    example: str = ""
    level: str | None = None
    tags: list[str] = Field(default_factory=list)
    notes: str = ""
    context_sentence: str = ""
    context_source: str = ""
    audio_b64: str = ""


class VocabReviewRequest(BaseModel):
    word: str
    grade: str


class VocabDrillRequest(BaseModel):
    level: str | None = None
    count: int = Field(default=3, ge=1, le=10)


class SessionCreateRequest(BaseModel):
    title: str = "Free chat"
    mode: str = "chat"
    scenario: ScenarioModel | None = None


class LLMConfigUpdateRequest(BaseModel):
    preset: str | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None


class TTSConfigUpdateRequest(BaseModel):
    backend: str | None = None
    base_url: str | None = None
    model: str | None = None
    voice: str | None = None
    api_key: str | None = None


class LevelUpdateRequest(BaseModel):
    level: str


class PairUpdateRequest(BaseModel):
    source_lang: str = "en"
    target_lang: str = "ja"


class ResolveErrorRequest(BaseModel):
    note: str = ""


class PairNoteRequest(BaseModel):
    category: str = "interference"
    note: str
    note_id: int | None = None


class OnboardingRequest(BaseModel):
    source_lang: str = "en"
    target_lang: str = "ja"
    level: str = ""
    catchup_text: str | None = None
    seed_starter: bool = True


class TokenizeRequest(BaseModel):
    text: str = ""
    lang: str | None = None


class ImmersionAnalyzeRequest(BaseModel):
    text: str = ""
    lang: str | None = None


class GrammarMilestoneUpdateRequest(BaseModel):
    pattern_id: str = ""
    tier: str = ""
    status: str = "practicing"


class VocabImportRequest(BaseModel):
    csv: str = ""
    level: str | None = None


class AuthRegisterRequest(BaseModel):
    username: str
    password: str
    display_name: str = ""
    invite_code: str = ""
    device_label: str = ""


class AuthLoginRequest(BaseModel):
    username: str
    password: str
    device_label: str = ""


class AuthChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str


class SignupModeUpdateRequest(BaseModel):
    signup_mode: str


class InviteCreateRequest(BaseModel):
    max_uses: int = 1
    expires_days: int = 7


class AdminUserUpdateRequest(BaseModel):
    is_active: bool | None = None
    is_admin: bool | None = None


class ShadowCompareRequest(BaseModel):
    ref_audio_b64: str = ""
    text: str = ""
    voice: str | None = None
    speed: float = 0.92
    language: str | None = None
    user_audio_b64: str


class LibraryCreateRequest(BaseModel):
    title: str
    text: str
    lang: str | None = None
    source_type: str = "article"


class LibraryProgressRequest(BaseModel):
    read_progress: float = 0.0
    known_pct: float | None = None


class SubtitlesMineRequest(BaseModel):
    raw_text: str
    lang: str | None = None
    max_results: int = 40


class StoryGenerateRequest(BaseModel):
    topic: str = ""
    level: str | None = None
    save: bool = True
    lang: str | None = None


class ScriptAnswerRequest(BaseModel):
    lang: str | None = None
    char: str
    is_correct: bool


class MistakeCreateRequest(BaseModel):
    lang: str | None = None
    user_said: str
    natural_phrasing: str
    explanation: str = ""
    category: str = "phrasing"
    session_id: str = ""


class MistakeUpdateRequest(BaseModel):
    mastered: bool | None = None


class JournalCheckRequest(BaseModel):
    prompt: str = ""
    user_text: str
    lang: str | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def reading_for(text: str) -> tuple[str, str]:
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


def decode_audio_b64(b64: str, max_seconds: int = MAX_AUDIO_SECONDS) -> np.ndarray:
    if not b64:
        raise HTTPException(400, "No audio supplied.")
    raw = b64.strip()
    if raw.startswith("data:"):
        raw = raw.split(",", 1)[-1]
    try:
        data = base64.b64decode(raw, validate=False)
    except Exception:
        raise HTTPException(400, "Audio is not valid base64.")
    if len(data) < 44 or len(data) > 60_000_000:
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
        tmp_in.parent.mkdir(parents=True, exist_ok=True)
        tmp_out = tmp_in.with_suffix(".wav")
        tmp_in.write_bytes(data)
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-i", str(tmp_in), "-ar", "16000", "-ac", "1",
                 "-c:a", "pcm_s16le", str(tmp_out)],
                check=True,
                timeout=30,
            )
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
    if len(audio) > 16000 * max_seconds:
        audio = audio[: 16000 * max_seconds]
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
    return out[-16:]


def build_system(
    scenario: ScenarioModel | None,
    mode: str = "chat",
    active_drill_summary: str = "",
    feedback_mode: str = "coach",
) -> str:
    udb = _get_db()
    prof = udb.get_profile()
    due = udb.list_vocab(status="due", limit=8)
    src = prof.get("source_lang", "en")
    tgt = prof.get("target_lang", "ja")
    pack_frag = packs.prompt_fragment_for(src, tgt)
    pack_block = f"\n\n{pack_frag}" if pack_frag else ""
    ctx_note = learner_context_note(
        level=prof["level"],
        weak_spots=prof["active_errors"],
        due_vocab=due,
        active_mode=mode,
        active_drill_summary=active_drill_summary,
        pair_notes=prof.get("pair_notes"),
        source_lang=src,
        target_lang=tgt,
    )
    flow_block = (
        "\n\n[Feedback Mode: FLOW — Stay 100% in character. Do NOT interrupt with grammar lectures or explicit corrections; "
        "use natural conversational recasts when helpful, keep corrections=[], and save detailed feedback for the end-of-session debrief. "
        "Call `complete_scenario_goal` when the learner accomplishes a concrete roleplay sub-goal.]"
        if (feedback_mode or "coach").strip().lower() == "flow"
        else ""
    )
    catchup_block = (
        "\n\n[Mode: PLACEMENT & PROGRESS CATCH-UP — You are calibrating Kotoba to the learner's existing proficiency in this language. "
        "Ask concise, adaptive diagnostic questions (or process their stated background) and proactively call `set_level`, "
        "`mark_known_up_to_tier`, `log_error`, and `save_pair_note` so their FSRS deck, weak spots, and tutor notes accurately match where they already are.]"
        if (mode or "chat").strip().lower() == "catchup"
        else ""
    )
    if scenario is None:
        return SYSTEM_PROMPT + pack_block + ctx_note + flow_block + catchup_block
    note = scenario_note(
        scenario.title_ja or scenario.en,
        scenario.tutor_role,
        scenario.level,
        scenario.register_,
        scenario.goal,
    )
    return SYSTEM_PROMPT + pack_block + ctx_note + flow_block + catchup_block + note + DEFAULT_SYSTEM_ADDENDUM


def enrich_teacher(teacher: dict, speak: bool, voice: str, tool_events: list[dict] | None = None, actions: list[dict] | None = None) -> dict:
    reply = teacher.get("reply", "")
    hira, romaji = reading_for(reply)
    out = dict(teacher)
    out["reading"] = hira
    out["romaji"] = romaji
    out["assistant_json"] = json.dumps(teacher, ensure_ascii=False, separators=(",", ":"))
    out["audio_wav_b64"] = ""
    out["audio_ms"] = 0
    out["tool_events"] = list(tool_events or [])
    out["actions"] = list(actions or [])
    if speak and hira:
        try:
            wav, ms = tts.synth(reply, voice=voice, language="ja")
            out["audio_wav_b64"] = base64.b64encode(wav).decode()
            out["audio_ms"] = ms
        except Exception as e:  # noqa: BLE001
            out["tts_error"] = str(e)
    return out


def run_tutor_turn(
    convo: list[dict],
    mode: str,
    voice: str,
    max_tokens: int = 768,
    temperature: float = 0.55,
) -> tuple[dict, ToolRunContext]:
    ctx = ToolRunContext(mode=mode, voice=voice)
    tools = tools_for_mode(mode)
    try:
        teacher = llm.chat_with_tools(
            convo,
            tools=tools,
            execute_tool=lambda name, args: tool_executor.execute(name, args, ctx),
            max_tokens=max_tokens,
            temperature=temperature,
        )
    except ToolsUnsupportedError as e:
        raise HTTPException(422, {"code": "tools_unsupported", "message": str(e)})
    except LLMUnavailable as e:
        raise HTTPException(503, f"The tutor model is not reachable: {e}")
    return teacher, ctx


def do_chat(
    messages: list[MessageModel],
    scenario: ScenarioModel | None,
    speak: bool,
    voice: str,
    temperature: float = 0.55,
    mode: str = "chat",
    active_drill_summary: str = "",
    session_id: str | None = None,
    feedback_mode: str = "coach",
) -> dict:
    history = format_history(messages)
    if not history or history[-1]["role"] != "user":
        raise HTTPException(400, "The last message must be from the user.")
    convo = [
        {
            "role": "system",
            "content": build_system(
                scenario,
                mode=mode,
                active_drill_summary=active_drill_summary,
                feedback_mode=feedback_mode,
            ),
        }
    ] + history
    teacher, ctx = run_tutor_turn(convo, mode=mode, voice=voice, max_tokens=768, temperature=temperature)
    if not teacher.get("reply") and not ctx.actions:
        raise HTTPException(502, "The tutor model returned an empty reply.")
    enriched = enrich_teacher(teacher, speak, voice, ctx.tool_events, ctx.actions)

    # Persist to SQLite session if session_id is supplied (or auto-create)
    udb = _get_db()
    sid = session_id
    if sid:
        if udb.get_session(sid) is None:
            title = (scenario.title_ja or scenario.en) if scenario else "Free chat"
            sid = udb.create_session(title=title, mode=mode, scenario=scenario.model_dump(by_alias=True) if scenario else None)["id"]
        udb.append_message(sid, "user", history[-1]["content"])
        udb.append_message(sid, "assistant", enriched, tool_badges=ctx.tool_events)
    enriched["session_id"] = sid or ""
    _safe_record_activity(turns=1)
    return enriched


def _safe_record_activity(
    seconds: int = 0,
    reviews: int = 0,
    turns: int = 0,
    drills: int = 0,
    pair: str | None = None,
) -> None:
    try:
        udb = _get_db()
        pk = pair or udb.active_pair_key()
        udb.record_activity(pk, seconds=seconds, reviews=reviews, turns=turns, drills=drills)
    except Exception:
        pass


def _build_grammar_milestones(pair: str, target_lang: str) -> list[dict[str, Any]]:
    pack = packs.get_pack(target_lang)
    taxonomy = list(pack.grammar_taxonomy) if pack else []
    default_tier = pack.default_tier if pack else ""
    progress_map = _get_db().get_grammar_progress(pair)

    milestones: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in taxonomy:
        if not isinstance(item, dict):
            continue
        pid = str(item.get("id") or "").strip()
        if not pid or pid in seen:
            continue
        seen.add(pid)
        prog = progress_map.get(pid) or {}
        milestones.append({
            "pattern_id": pid,
            "title": str(item.get("title") or item.get("name") or pid),
            "tier": str(prog.get("tier") or item.get("tier") or default_tier),
            "description": str(item.get("description") or ""),
            "example": str(item.get("example") or ""),
            "status": str(prog.get("status") or "unseen"),
            "practice_count": int(prog.get("practice_count") or 0),
        })

    for pid, prog in progress_map.items():
        if pid in seen:
            continue
        milestones.append({
            "pattern_id": pid,
            "title": pid.replace("_", " ").title(),
            "tier": str(prog.get("tier") or default_tier),
            "description": "",
            "example": "",
            "status": str(prog.get("status") or "unseen"),
            "practice_count": int(prog.get("practice_count") or 0),
        })
    return milestones


def _extract_multipart_file(content_type: str, raw_body: bytes) -> bytes:
    """Extract the uploaded file payload from a multipart/form-data body using stdlib only."""
    from email.parser import BytesParser
    from email.policy import default as email_default

    header = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
    msg = BytesParser(policy=email_default).parsebytes(header + raw_body)
    if msg.is_multipart():
        for part in msg.iter_parts():
            if part.get_filename() or part.get_param("name", header="content-disposition") == "file":
                payload = part.get_payload(decode=True)
                if payload is not None:
                    return payload
        for part in msg.iter_parts():
            payload = part.get_payload(decode=True)
            if payload:
                return payload
    return raw_body


def _sse_event(event: str, payload: Any) -> str:
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event}\ndata: {data}\n\n"


def compact_report(report: dict) -> dict:
    return {
        "score": report.get("score"),
        "target": report.get("target"),
        "kana": report.get("kana"),
        "heard": report.get("heard"),
        "issues": [
            {k: v for k, v in it.items() if k in ("type", "severity", "kana", "romaji", "hint", "observed_ms", "expected_ms", "observed")}
            for it in report.get("issues", [])
        ],
        "fluency": report.get("fluency"),
    }


def _transcribe_and_analyze(audio: np.ndarray, target: str | None, language: str = "ja") -> tuple[dict, dict]:
    if is_silent(audio):
        return {"text": "", "language": language, "confidence": 0.0, "duration": len(audio) / 16000.0}, {}
    try:
        tr = asr.transcribe(audio, language=language)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, f"Speech recognition is not available: {e}")
    if language != "ja":
        return tr, {}
    try:
        report = get_pron().analyze(
            audio,
            target if target else None,
            tr["text"],
            asr_confidence=tr["confidence"],
            free_mode=not bool(target),
            lang=language,
        )
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, f"Pronunciation analyzer failed: {e}")
    try:
        obs = extract_phoneme_observations(report)
        if obs:
            _get_db().record_phoneme_stats(language, obs)
    except Exception:
        pass
    return tr, report


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/health")
@app.get("/api/health")
def health():
    pron_ready = _pron is not None
    return {
        "status": "ok",
        "version": VERSION,
        "llm": {"up": llm.is_up(), "url": llm.base_url, "model": llm.model},
        "asr": {"up": asr.is_up(), "url": WHISPER_URL},
        "tts": {"backend": tts.backend_name, "voices": list(tts.voices), "en_voices": list(tts.en_voices), "device": tts.device},
        "pronunciation": {"ready": pron_ready, "device": getattr(_pron, "device", None), "error": _pron_error},
        "jmdict_available": dictionary.jmdict_available,
    }


@app.get("/api/config")
def api_config():
    prof = _get_db().get_profile()
    active_pack = packs.get_pack(prof.get("target_lang", "ja"))
    return {
        "version": VERSION,
        "voices": list(active_pack.tts_voices) if active_pack else list(tts.voices),
        "en_voices": list(tts.en_voices),
        "default_voice": prof["default_voice"],
        "level": prof["level"],
        "levels": list(active_pack.tiers) if active_pack else list(VALID_LEVELS),
        "source_lang": prof.get("source_lang", "en"),
        "target_lang": prof.get("target_lang", "ja"),
        "available_packs": [p.code for p in packs.list_packs()],
        "pron_backend": os.environ.get("KOTOBA_PRON_BACKEND", "wav2vec2"),
        "tts_backend": tts.backend_name,
        "tts_backends": list(TTS_BACKEND_META.keys()),
        "scenario_count": len(scenarios_list()),
        "llm_url": llm.base_url,
        "model": llm.model,
        "auth_required": bool(os.environ.get("KOTOBA_API_TOKEN", API_TOKEN).strip())
        or (auth_store.has_any_users() and os.environ.get("KOTOBA_AUTH_REQUIRED", "1").strip() != "0"),
    }


@app.get("/api/packs")
def api_packs():
    prof = _get_db().get_profile()
    return {
        "source_lang": prof.get("source_lang", "en"),
        "target_lang": prof.get("target_lang", "ja"),
        "packs": [
            {
                "code": p.code,
                "native_name": p.native_name,
                "english_name": p.english_name,
                "script": p.script,
                "rtl": p.rtl,
                "tiers": p.tiers,
                "default_tier": p.default_tier,
                "tts_voices": p.tts_voices,
                "whisper_lang": p.whisper_lang,
            }
            for p in packs.list_packs()
        ],
    }


@app.get("/api/packs/{code}/minimal-pairs")
def api_pack_minimal_pairs(code: str, pattern: str | None = None):
    pack = packs.get_pack(code)
    if not pack:
        raise HTTPException(404, f"Language pack {code!r} not found.")
    return {"pack": code, "minimal_pairs": packs.minimal_pairs_for(code, pattern=pattern)}


@app.get("/api/packs/{code}/vocab")
def api_pack_vocab(
    code: str,
    q: str = "",
    tier: str | None = None,
    curated_only: bool = False,
    limit: int = 50,
):
    pack = packs.get_pack(code)
    if not pack:
        raise HTTPException(404, f"Language pack {code!r} not found.")
    items = list(pack.frequency_vocab)
    if curated_only:
        items = [it for it in items if it.get("curated") or str(it.get("example") or "").strip()]
    if tier:
        t_up = tier.strip().upper()
        items = [it for it in items if str(it.get("tier") or "").upper() == t_up]
    if q.strip():
        ql = q.strip().lower()
        items = [
            it for it in items
            if ql in str(it.get("word") or "").lower()
            or ql in str(it.get("reading") or "").lower()
            or ql in str(it.get("meaning") or "").lower()
        ]
    capped = max(1, min(300, limit))
    return {"pack": code, "total": len(items), "items": items[:capped]}


@app.get("/api/config/llm")
@app.get("/api/llm/config")
def api_get_llm_config():
    return db.get_llm_config(ENV_LLM_URL, ENV_LLM_MODEL, ENV_LLM_API_KEY, mask_key=True)


@app.put("/api/config/llm")
@app.put("/api/llm/config")
def api_update_llm_config(req: LLMConfigUpdateRequest, request: Request):
    _require_admin(request)
    db.update_llm_config(preset=req.preset, base_url=req.base_url, model=req.model, api_key=req.api_key)
    cfg = db.get_llm_config(ENV_LLM_URL, ENV_LLM_MODEL, ENV_LLM_API_KEY, mask_key=False)
    llm.configure(base_url=cfg["base_url"], model=cfg["model"], api_key=cfg["api_key"])
    return db.get_llm_config(ENV_LLM_URL, ENV_LLM_MODEL, ENV_LLM_API_KEY, mask_key=True)


@app.get("/api/config/tts")
@app.get("/api/tts/config")
def api_get_tts_config():
    prof = _get_db().get_profile()
    tgt = prof.get("target_lang", "ja")
    cfg = db.get_tts_config(ENV_TTS_BACKEND, ENV_TTS_URL, ENV_TTS_MODEL, ENV_TTS_VOICE, ENV_TTS_API_KEY, mask_key=True)
    cfg["backends"] = TTS_BACKEND_META
    cfg["active_target_lang"] = tgt
    cfg["compatible_backends"] = compatible_tts_backends(tgt)
    cfg["compatible_with_target"] = backend_supports_language(cfg["backend"], tgt)
    return cfg


@app.put("/api/config/tts")
@app.put("/api/tts/config")
def api_update_tts_config(req: TTSConfigUpdateRequest, request: Request):
    _require_admin(request)
    prof = _get_db().get_profile()
    tgt = prof.get("target_lang", "ja")
    if req.backend is not None:
        bname = req.backend.strip().lower()
        if bname not in TTS_BACKEND_META:
            raise HTTPException(400, f"Unknown TTS backend: {req.backend!r}")
        if not backend_supports_language(bname, tgt):
            compat = ", ".join(compatible_tts_backends(tgt))
            raise HTTPException(
                400,
                f"TTS backend '{bname}' does not support target language '{tgt}'. Compatible backends: {compat}.",
            )
    db.update_tts_config(backend=req.backend, base_url=req.base_url, model=req.model, voice=req.voice, api_key=req.api_key)
    cfg = db.get_tts_config(ENV_TTS_BACKEND, ENV_TTS_URL, ENV_TTS_MODEL, ENV_TTS_VOICE, ENV_TTS_API_KEY, mask_key=False)
    db.save_lang_tts_config(
        lang=tgt,
        backend=cfg["backend"],
        base_url=cfg["base_url"],
        model=cfg["model"],
        voice=cfg["voice"],
        api_key=cfg["api_key"],
    )
    tts.configure(backend=cfg["backend"], base_url=cfg["base_url"], model=cfg["model"], voice=cfg["voice"], api_key=cfg["api_key"])
    out = db.get_tts_config(ENV_TTS_BACKEND, ENV_TTS_URL, ENV_TTS_MODEL, ENV_TTS_VOICE, ENV_TTS_API_KEY, mask_key=True)
    out["backends"] = TTS_BACKEND_META
    out["active_target_lang"] = tgt
    out["compatible_backends"] = compatible_tts_backends(tgt)
    out["compatible_with_target"] = backend_supports_language(out["backend"], tgt)
    return out


@app.get("/api/scenarios")
def api_scenarios():
    return {"scenarios": scenarios_list()}


# ---- Sessions ----

@app.get("/api/sessions")
def api_list_sessions(limit: int = 50):
    return {"sessions": _get_db().list_sessions(limit=limit)}


@app.post("/api/sessions")
def api_create_session(req: SessionCreateRequest):
    scen = req.scenario.model_dump(by_alias=True) if req.scenario else None
    return _get_db().create_session(title=req.title, mode=req.mode, scenario=scen)


@app.get("/api/sessions/{session_id}")
def api_get_session(session_id: str):
    sess = _get_db().get_session(session_id)
    if not sess:
        raise HTTPException(404, "Session not found.")
    return sess


@app.delete("/api/sessions/{session_id}")
def api_delete_session(session_id: str):
    if not _get_db().delete_session(session_id):
        raise HTTPException(404, "Session not found.")
    return {"ok": True}


@app.post("/api/sessions/{session_id}/debrief")
def api_session_debrief(session_id: str):
    """Generate a structured Post-Roleplay Debrief for a session (ideal after Flow mode)."""
    udb = _get_db()
    sess = udb.get_session(session_id)
    if not sess:
        raise HTTPException(404, "Session not found.")
    msgs = sess.get("messages") or []
    if not msgs:
        return {
            "ok": True,
            "session_id": session_id,
            "debrief": {
                "reply": "No conversation turns recorded yet. Complete a few exchanges and request a debrief!",
                "corrections": [],
                "tip": "",
            },
        }
    transcript_lines = []
    for m in msgs[-20:]:
        role = m.get("role", "user")
        content = m.get("content")
        if isinstance(content, dict):
            text = content.get("reply") or json.dumps(content, ensure_ascii=False)
        else:
            text = str(content or "")
        if text:
            transcript_lines.append(f"{role.upper()}: {text}")
    debrief_prompt = (
        "Provide a concise Post-Roleplay Debrief in English for the conversation below. "
        "Put your encouraging summary + strengths in `reply`, list the 2-4 most impactful learner mistakes in `corrections` "
        "(with you_said, better, why), and put one concrete next-drill recommendation in `tip`. "
        "Log any recurring weak spot with `log_error` if warranted.\n\n"
        + "\n".join(transcript_lines)
    )
    convo = [
        {"role": "system", "content": build_system(None, mode="chat", feedback_mode="coach")},
        {"role": "user", "content": debrief_prompt},
    ]
    prof = udb.get_profile()
    teacher, ctx = run_tutor_turn(convo, mode="chat", voice=prof.get("default_voice", "jf_alpha"), max_tokens=700, temperature=0.4)
    return {
        "ok": True,
        "session_id": session_id,
        "debrief": teacher,
        "tool_events": ctx.tool_events,
        "actions": ctx.actions,
    }


# ---- Chat & Speech ----

@app.post("/api/chat")
def api_chat(req: ChatRequest):
    return do_chat(
        req.messages,
        req.scenario,
        req.speak,
        req.voice,
        req.temperature,
        mode=req.mode,
        active_drill_summary=req.active_drill_summary,
        session_id=req.session_id,
        feedback_mode=req.feedback_mode,
    )


@app.post("/api/chat/stream")
def api_chat_stream(req: ChatRequest):
    history = format_history(req.messages)
    if not history or history[-1]["role"] != "user":
        raise HTTPException(400, "The last message must be from the user.")

    convo = [
        {
            "role": "system",
            "content": build_system(
                req.scenario,
                mode=req.mode,
                active_drill_summary=req.active_drill_summary,
                feedback_mode=req.feedback_mode,
            ),
        }
    ] + history

    udb = _get_db()

    def event_stream():
        yield _sse_event("status", {"status": "thinking"})
        ctx_tok = _ACTIVE_USER_DB.set(udb)
        try:
            teacher, ctx = run_tutor_turn(
                convo,
                mode=req.mode,
                voice=req.voice,
                max_tokens=768,
                temperature=req.temperature,
            )
        except HTTPException as exc:
            _ACTIVE_USER_DB.reset(ctx_tok)
            yield _sse_event("error", {"status_code": exc.status_code, "detail": exc.detail})
            return
        except Exception as exc:  # noqa: BLE001
            _ACTIVE_USER_DB.reset(ctx_tok)
            yield _sse_event("error", {"status_code": 500, "detail": str(exc)})
            return
        else:
            _ACTIVE_USER_DB.reset(ctx_tok)

        if not teacher.get("reply") and not ctx.actions:
            yield _sse_event("error", {"status_code": 502, "detail": "The tutor model returned an empty reply."})
            return

        # Emit reply text immediately before TTS synthesis
        enriched = enrich_teacher(teacher, speak=False, voice=req.voice, tool_events=ctx.tool_events, actions=ctx.actions)
        reply_text = enriched.get("reply", "")
        if reply_text:
            yield _sse_event("token", {"text": reply_text})
        yield _sse_event(
            "reply",
            {
                "reply": reply_text,
                "translation": enriched.get("translation", ""),
                "reading": enriched.get("reading", ""),
                "romaji": enriched.get("romaji", ""),
                "corrections": enriched.get("corrections", []),
                "tip": enriched.get("tip", ""),
                "tool_events": enriched.get("tool_events", []),
                "actions": enriched.get("actions", []),
            },
        )

        # Synthesize TTS if requested
        if req.speak and enriched.get("reading"):
            yield _sse_event("status", {"status": "synthesizing"})
            try:
                wav, ms = tts.synth(reply_text, voice=req.voice, language="ja")
                enriched["audio_wav_b64"] = base64.b64encode(wav).decode()
                enriched["audio_ms"] = ms
                yield _sse_event(
                    "audio",
                    {
                        "ready": True,
                        "audio_wav_b64": enriched["audio_wav_b64"],
                        "audio_ms": ms,
                    },
                )
            except Exception as exc:  # noqa: BLE001
                enriched["tts_error"] = str(exc)
                yield _sse_event("audio", {"ready": False, "error": str(exc)})

        # Persist to SQLite session if session_id is supplied
        sid = req.session_id
        if sid:
            if udb.get_session(sid) is None:
                title = (req.scenario.title_ja or req.scenario.en) if req.scenario else "Free chat"
                sid = udb.create_session(
                    title=title,
                    mode=req.mode,
                    scenario=req.scenario.model_dump(by_alias=True) if req.scenario else None,
                )["id"]
            udb.append_message(sid, "user", history[-1]["content"])
            udb.append_message(sid, "assistant", enriched, tool_badges=ctx.tool_events)
        enriched["session_id"] = sid or ""

        try:
            udb.record_activity(udb.active_pair_key(), turns=1)
        except Exception:
            pass
        yield _sse_event("done", enriched)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/correct")
def api_correct(req: CorrectRequest):
    text = req.text.strip()
    if not text:
        raise HTTPException(400, "Nothing to correct.")
    msg = (
        f"Please correct my Japanese (learner level {req.level}). Explain anything that is wrong or unnatural, "
        f"and tell me how a native speaker would say it.\n\n{text}"
    )
    msgs = [MessageModel(role="user", content=msg)]
    return do_chat(msgs, None, req.speak, req.voice, 0.45)


def speech_pronounce_inner(
    target: str,
    voice: str,
    tr: dict,
    report: dict,
    transcript: str,
    active_drill_summary: str = "",
) -> dict:
    prompt = pronunciation_prompt(target, transcript or "(nothing recognized)", compact_report(report))
    convo = [
        {"role": "system", "content": build_system(None, mode="pronunciation", active_drill_summary=active_drill_summary)},
        {"role": "user", "content": prompt + "\n\n(Put the coaching in reply as English text with Japanese/romaji examples. translation is \"\". corrections is []. tip is one short retry instruction.)"},
    ]
    teacher, ctx = run_tutor_turn(convo, mode="pronunciation", voice=voice, max_tokens=512, temperature=0.45)
    teacher["translation"] = ""
    teacher["corrections"] = []
    enriched = enrich_teacher(teacher, speak=False, voice=voice, tool_events=ctx.tool_events, actions=ctx.actions)
    _safe_record_activity(drills=1)
    return {
        "ok": True,
        "target": target,
        "transcript": transcript,
        "asr_confidence": tr.get("confidence", 0.0),
        "pronunciation": report,
        "teacher": enriched,
        "tool_events": ctx.tool_events,
        "actions": ctx.actions,
    }


@app.post("/api/speech/chat")
def api_speech_chat(req: SpeechChatRequest):
    audio = decode_audio_b64(req.audio_b64)
    tr, report = _transcribe_and_analyze(audio, req.target, language="ja")
    transcript = tr.get("text", "").strip()
    if not transcript and not req.target:
        return {
            "ok": False,
            "error": "no_speech",
            "message": "I didn't catch any Japanese. Tap the mic and try again.",
            "transcript": "",
            "asr_confidence": tr.get("confidence", 0.0),
            "pronunciation": report,
        }
    if req.target:
        return speech_pronounce_inner(req.target, req.voice, tr, report, transcript, req.active_drill_summary)
    msgs = list(req.messages) + [MessageModel(role="user", content=transcript)]
    teacher = do_chat(
        msgs,
        req.scenario,
        req.speak,
        req.voice,
        req.temperature,
        mode=req.mode,
        active_drill_summary=req.active_drill_summary,
        session_id=req.session_id,
        feedback_mode=req.feedback_mode,
    )
    return {
        "ok": True,
        "transcript": transcript,
        "asr_confidence": tr.get("confidence", 0.0),
        "pronunciation": report,
        "teacher": teacher,
        "session_id": teacher.get("session_id", ""),
        "tool_events": teacher.get("tool_events", []),
        "actions": teacher.get("actions", []),
    }


@app.post("/api/pronounce")
def api_pronounce(req: PronounceRequest):
    target = req.target.strip()
    if not target:
        raise HTTPException(400, "No target sentence supplied.")
    audio = decode_audio_b64(req.audio_b64)
    tr, report = _transcribe_and_analyze(audio, target, language="ja")
    hira, romaji = reading_for(target)
    res = speech_pronounce_inner(target, req.voice, tr, report, tr.get("text", "").strip(), req.active_drill_summary)
    res["target_reading"] = hira
    res["target_romaji"] = romaji
    return res


# ---- Reading Aloud ----

@app.post("/api/reading/generate")
def api_reading_generate(req: ReadingGenerateRequest):
    if req.custom_text.strip():
        passage = req.custom_text.strip()
        hira, _ = reading_for(passage)
        return {
            "ok": True,
            "title": "Custom Passage",
            "passage": passage,
            "reading": hira,
            "translation": "",
            "target_vocab": [],
            "focus": "Custom text reading practice",
        }
    prof = _get_db().get_profile()
    level = (req.level or prof["level"]).upper()
    topic_part = f" Topic: {req.topic.strip()}." if req.topic.strip() else ""
    convo = [
        {"role": "system", "content": build_system(None, mode="reading")},
        {
            "role": "user",
            "content": (
                f"Generate a short, natural Japanese reading-aloud passage (3-5 sentences) at JLPT {level} level "
                f"weaving in due SRS vocab and active weak spots from Learner Context.{topic_part} "
                "Call `generate_reading_passage` with title, passage, reading, translation, target_vocab, and focus."
            ),
        },
    ]
    teacher, ctx = run_tutor_turn(convo, mode="reading", voice=prof["default_voice"], max_tokens=768, temperature=0.7)
    for act in ctx.actions:
        if act.get("type") == "set_reading_passage":
            return {"ok": True, **{k: v for k, v in act.items() if k != "type"}, "coach_note": teacher.get("reply", "")}
    # Fallback if model replied directly with JSON
    passage = teacher.get("reply", "").strip()
    hira, _ = reading_for(passage)
    return {
        "ok": True,
        "title": req.topic.strip() or f"{level} Reading Practice",
        "passage": passage,
        "reading": hira,
        "translation": teacher.get("translation", ""),
        "target_vocab": [],
        "focus": teacher.get("tip", ""),
    }


@app.post("/api/reading/evaluate")
def api_reading_evaluate(req: ReadingEvaluateRequest):
    passage = req.passage.strip()
    if not passage:
        raise HTTPException(400, "No passage supplied.")
    audio = decode_audio_b64(req.audio_b64, max_seconds=MAX_AUDIO_SECONDS)
    tr, report = _transcribe_and_analyze(audio, passage, language="ja")
    transcript = tr.get("text", "").strip()
    prompt = reading_prompt(req.title, passage, transcript or "(nothing recognized)", compact_report(report), req.target_vocab)
    convo = [
        {"role": "system", "content": build_system(None, mode="reading", active_drill_summary=f"Reading: {req.title}")},
        {"role": "user", "content": prompt},
    ]
    teacher, ctx = run_tutor_turn(convo, mode="reading", voice=req.voice, max_tokens=600, temperature=0.45)
    enriched = enrich_teacher(teacher, speak=False, voice=req.voice, tool_events=ctx.tool_events, actions=ctx.actions)
    _safe_record_activity(drills=1)
    return {
        "ok": True,
        "title": req.title,
        "passage": passage,
        "transcript": transcript,
        "asr_confidence": tr.get("confidence", 0.0),
        "pronunciation": report,
        "teacher": enriched,
        "tool_events": ctx.tool_events,
        "actions": ctx.actions,
    }


# ---- Live Translator ----

@app.post("/api/translate/generate")
def api_translate_generate(req: TranslateGenerateRequest):
    direction = "ja_to_en" if req.direction == "ja_to_en" else "en_to_ja"
    prof = _get_db().get_profile()
    level = (req.level or prof["level"]).upper()
    convo = [
        {"role": "system", "content": build_system(None, mode="translation")},
        {
            "role": "user",
            "content": (
                f"Generate one Live Translator prompt ({direction}, JLPT {level}) weaving in due SRS vocab when natural. "
                "Call `next_translation_prompt` with direction, source_text, reference_translation, target_vocab, and listening_only."
            ),
        },
    ]
    teacher, ctx = run_tutor_turn(convo, mode="translation", voice=req.voice, max_tokens=512, temperature=0.7)
    prompt_data = None
    for act in ctx.actions:
        if act.get("type") == "next_translation_prompt":
            prompt_data = {k: v for k, v in act.items() if k != "type"}
            break
    if not prompt_data:
        prompt_data = {
            "direction": direction,
            "source_text": teacher.get("reply", "").strip(),
            "reference_translation": teacher.get("translation", "").strip(),
            "target_vocab": [],
            "listening_only": req.listening_only,
        }
    else:
        prompt_data["listening_only"] = req.listening_only

    audio_b64 = ""
    audio_ms = 0
    if prompt_data.get("source_text"):
        src_lang = "en" if direction == "en_to_ja" else "ja"
        try:
            wav, ms = tts.synth(prompt_data["source_text"], voice=req.voice, speed=0.92, language=src_lang)
            audio_b64 = base64.b64encode(wav).decode()
            audio_ms = ms
        except Exception:
            pass
    return {"ok": True, **prompt_data, "audio_wav_b64": audio_b64, "audio_ms": audio_ms}


@app.post("/api/translate/evaluate")
def api_translate_evaluate(req: TranslateEvaluateRequest):
    direction = "ja_to_en" if req.direction == "ja_to_en" else "en_to_ja"
    spoken_lang = "ja" if direction == "en_to_ja" else "en"
    audio = decode_audio_b64(req.audio_b64, max_seconds=MAX_AUDIO_SECONDS)
    target_for_pron = req.reference_translation if (direction == "en_to_ja" and req.reference_translation) else None
    tr, report = _transcribe_and_analyze(audio, target_for_pron, language=spoken_lang)
    transcript = tr.get("text", "").strip()
    if not transcript:
        return {"ok": False, "error": "no_speech", "message": "Didn't catch your translation. Tap the mic and try again.", "transcript": ""}

    prompt = translation_prompt(
        direction=direction,
        source_text=req.source_text,
        reference_translation=req.reference_translation,
        learner_spoken=transcript,
        report=compact_report(report) if report else None,
        target_vocab=req.target_vocab,
    )
    convo = [
        {"role": "system", "content": build_system(None, mode="translation", active_drill_summary=f"Live Translator ({direction})")},
        {"role": "user", "content": prompt},
    ]
    teacher, ctx = run_tutor_turn(convo, mode="translation", voice=req.voice, max_tokens=600, temperature=0.45)
    enriched = enrich_teacher(teacher, speak=False, voice=req.voice, tool_events=ctx.tool_events, actions=ctx.actions)
    _safe_record_activity(drills=1)
    return {
        "ok": True,
        "direction": direction,
        "transcript": transcript,
        "asr_confidence": tr.get("confidence", 0.0),
        "pronunciation": report if report else None,
        "grade": ctx.translation_grade,
        "teacher": enriched,
        "tool_events": ctx.tool_events,
        "actions": ctx.actions,
    }


# ---- Vocab, SRS & Dictionary ----

@app.get("/api/vocab")
def api_vocab(level: str | None = None, status: str | None = None, q: str | None = None, limit: int = 100):
    udb = _get_db()
    words = udb.list_vocab(level=level, status=status, query=q, limit=limit)
    return {"words": words, "counts": udb.vocab_counts()}


@app.get("/api/vocab/due")
def api_vocab_due(level: str | None = None, limit: int = 20):
    udb = _get_db()
    words = udb.list_vocab(level=level, status="due", limit=limit)
    return {"words": words, "counts": udb.vocab_counts()}


@app.post("/api/vocab")
def api_vocab_add(req: VocabCreateRequest):
    udb = _get_db()
    prof = udb.get_profile()
    reading, romaji, meaning = dictionary.enrich_vocab_fields(
        req.word, req.reading, req.meaning, lang=prof.get("target_lang", "ja")
    )
    ex_reading, _ = reading_for(req.example) if req.example else ("", "")
    level = (req.level or prof["level"]).upper()
    card, created = udb.upsert_vocab(
        word=req.word,
        reading=reading,
        romaji=romaji,
        meaning=meaning,
        example=req.example,
        example_reading=ex_reading,
        level=level,
        tags=req.tags,
        notes=req.notes,
        context_sentence=req.context_sentence,
        context_source=req.context_source,
        audio_b64=req.audio_b64,
    )
    return {"ok": True, "created": created, "card": card}


@app.post("/api/vocab/review")
def api_vocab_review(req: VocabReviewRequest):
    udb = _get_db()
    try:
        card = udb.review_vocab(req.word, req.grade)
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    _safe_record_activity(reviews=1)
    return {"ok": True, "card": card, "counts": udb.vocab_counts()}


@app.post("/api/vocab/import")
def api_vocab_import_csv(req: VocabImportRequest):
    udb = _get_db()
    prof = udb.get_profile()
    pair = udb.active_pair_key()
    tgt = prof.get("target_lang", "ja")
    parsed = parse_vocab_csv(req.csv)
    enriched_cards: list[dict[str, Any]] = []
    for item in parsed:
        word = item.get("word", "").strip()
        if not word:
            continue
        reading, romaji, meaning = dictionary.enrich_vocab_fields(
            word,
            item.get("reading", ""),
            item.get("meaning", ""),
            lang=tgt,
        )
        enriched_cards.append({
            **item,
            "word": word,
            "reading": reading,
            "romaji": romaji,
            "meaning": meaning,
        })
    default_level = (req.level or prof.get("level") or "N5").strip().upper()
    return udb.bulk_import_vocab(enriched_cards, pair=pair, default_level=default_level)


@app.post("/api/vocab/import/anki")
async def api_vocab_import_anki(request: Request):
    udb = _get_db()
    prof = udb.get_profile()
    pair = udb.active_pair_key()
    tgt = prof.get("target_lang", "ja")

    content_type = request.headers.get("content-type", "")
    raw_body = await request.body()
    data = raw_body
    if content_type.lower().startswith("multipart/"):
        extracted = None
        try:
            form = await request.form()
            f = form.get("file")
            if f is None:
                for val in form.values():
                    if hasattr(val, "read"):
                        f = val
                        break
            if f is not None and hasattr(f, "read"):
                extracted = await f.read()
        except Exception:
            extracted = None
        data = extracted if extracted is not None else _extract_multipart_file(content_type, raw_body)

    if not data:
        raise HTTPException(400, "No .apkg file data provided.")
    try:
        parsed = parse_anki_apkg(data)
    except ValueError as e:
        raise HTTPException(400, str(e))

    enriched_cards: list[dict[str, Any]] = []
    for item in parsed:
        word = item.get("word", "").strip()
        if not word:
            continue
        reading, romaji, meaning = dictionary.enrich_vocab_fields(
            word,
            item.get("reading", ""),
            item.get("meaning", ""),
            lang=tgt,
        )
        enriched_cards.append({
            **item,
            "word": word,
            "reading": reading,
            "romaji": romaji,
            "meaning": meaning,
        })
    return udb.bulk_import_vocab(enriched_cards, pair=pair, default_level=prof.get("level") or "N5")


@app.get("/api/vocab/export")
def api_vocab_export_csv():
    cards = _get_db().list_vocab(limit=100_000)
    csv_text = export_vocab_csv(cards)
    return PlainTextResponse(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="kotoba-vocab.csv"'},
    )


@app.post("/api/vocab/drill")
def api_vocab_drill(req: VocabDrillRequest):
    udb = _get_db()
    pool = udb.list_vocab(level=req.level, status="due", limit=50) or udb.list_vocab(level=req.level, limit=50)
    if not pool:
        raise HTTPException(404, "No vocab words available.")
    import random
    word = random.choice(pool)
    return {
        "ok": True,
        "word": word["word"],
        "reading": word["reading"],
        "romaji": word["romaji"],
        "meaning": word["meaning"],
        "example": word["example"],
        "example_reading": word["example_reading"],
        "count": req.count,
    }


@app.get("/api/dictionary")
@app.get("/api/dictionary/lookup")
def api_dictionary_lookup(q: str = "", limit: int = 5, lang: str | None = None, scope: str = "both"):
    active_lang = (lang or _get_db().get_profile().get("target_lang", "ja")).strip().lower()
    return dictionary.lookup(q, limit=limit, lang=active_lang, scope=scope)


# ---- Progress & Weak Spots ----

@app.get("/api/progress")
def api_progress():
    udb = _get_db()
    prof = udb.get_profile()
    prof["errors"] = udb.list_errors(include_resolved=True)
    return prof


@app.post("/api/progress/level")
def api_progress_set_level(req: LevelUpdateRequest):
    udb = _get_db()
    prof = udb.get_profile()
    active_pack = packs.get_pack(prof.get("target_lang", "ja"))
    allowed = active_pack.tiers if active_pack else list(VALID_LEVELS)
    try:
        prof = udb.set_level(req.level, valid_levels=allowed)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "level": prof["level"]}


@app.post("/api/progress/pair")
def api_progress_set_pair(req: PairUpdateRequest):
    udb = _get_db()
    pack = packs.get_pack(req.target_lang)
    if not pack:
        raise HTTPException(404, f"Language pack {req.target_lang!r} not found.")
    default_voice = pack.tts_voices[0] if pack.tts_voices else None
    prof = udb.set_pair(
        source_lang=req.source_lang,
        target_lang=pack.code,
        default_level=pack.default_tier,
        default_voice=default_voice,
    )
    # Auto-seed starter SRS vocab for this pair on first use
    seeded = udb.seed_vocab_items_for_pair(pack.frequency_vocab)
    # Auto-restore saved per-language TTS backend if configured
    saved_tts = db.get_lang_tts_config(pack.code)
    if saved_tts and backend_supports_language(saved_tts["backend"], pack.code):
        db.update_tts_config(
            backend=saved_tts["backend"],
            base_url=saved_tts["base_url"],
            model=saved_tts["model"],
            voice=saved_tts["voice"],
            api_key=saved_tts["api_key"],
        )
        tts.configure(
            backend=saved_tts["backend"],
            base_url=saved_tts["base_url"],
            model=saved_tts["model"],
            voice=saved_tts["voice"],
            api_key=saved_tts["api_key"],
        )
    compat = compatible_tts_backends(pack.code)
    tts_ok = backend_supports_language(tts.backend_name, pack.code)
    return {
        "ok": True,
        "source_lang": prof["source_lang"],
        "target_lang": prof["target_lang"],
        "level": prof["level"],
        "default_voice": prof["default_voice"],
        "tiers": pack.tiers,
        "seeded_vocab_count": seeded,
        "tts_backend": tts.backend_name,
        "tts_compatible": tts_ok,
        "compatible_tts_backends": compat,
        "tts_warning": "" if tts_ok else f"Active TTS '{tts.backend_name}' does not support '{pack.code}'. Switch to: {', '.join(compat)}.",
        "prosody_benchmarks": pack.prosody_benchmarks,
        "register_rules": pack.register_rules,
    }


@app.post("/api/progress/errors/{pattern}/resolve")
def api_progress_resolve_error(pattern: str, req: ResolveErrorRequest):
    err = _get_db().resolve_error(pattern, note=req.note)
    if not err:
        raise HTTPException(404, f"Error pattern {pattern!r} not found.")
    return {"ok": True, "error_pattern": err}


@app.get("/api/progress/notes")
def api_list_pair_notes():
    udb = _get_db()
    return {"pair_key": udb.active_pair_key(), "notes": udb.list_pair_notes()}


@app.post("/api/progress/notes")
def api_save_pair_note(req: PairNoteRequest):
    try:
        saved = _get_db().save_pair_note(category=req.category, note=req.note, source="user", note_id=req.note_id)
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "note": saved}


@app.delete("/api/progress/notes/{note_id}")
def api_delete_pair_note(note_id: int):
    if not _get_db().delete_pair_note(note_id):
        raise HTTPException(404, f"Pair note #{note_id} not found.")
    return {"ok": True}


@app.post("/api/progress/catchup")
def api_progress_catchup(req: CatchUpRequest):
    """Use the LLM + native tools to calibrate level, mastered vocab, weak spots, and notes from learner background."""
    bg = (req.background or "").strip()
    if not bg:
        raise HTTPException(400, "Please describe your current level or study background.")
    udb = _get_db()
    prof = udb.get_profile()
    tgt = prof.get("target_lang", "ja")
    pack = packs.get_pack(tgt)
    tiers_str = ", ".join(pack.tiers) if pack else "A1, A2, B1, B2"
    prompt = (
        f"The learner wants to catch Kotoba up with their existing progress in {pack.english_name if pack else tgt} "
        f"(available tiers: {tiers_str}). Based on their background below:\n"
        "1. Call `set_level` with the best matching proficiency tier.\n"
        "2. If they are past the beginner tier, call `mark_known_up_to_tier` for the highest tier they have already mastered "
        "so they skip basic beginner flashcards.\n"
        "3. Call `log_error` for any specific weak spots they mention (pronunciation or grammar).\n"
        "4. Call `save_pair_note` (category='preference' or 'custom') summarizing their study history and goals.\n"
        "Then reply in English summarizing what you calibrated and offer 1-2 quick follow-up calibration questions.\n\n"
        f"Learner background:\n{bg}"
    )
    convo = [
        {"role": "system", "content": build_system(None, mode="catchup")},
        {"role": "user", "content": prompt},
    ]
    teacher, ctx = run_tutor_turn(convo, mode="catchup", voice=prof.get("default_voice", "jf_alpha"), max_tokens=650, temperature=0.35)
    updated_prof = udb.get_profile()
    updated_prof["errors"] = udb.list_errors(include_resolved=True)
    return {
        "ok": True,
        "summary": teacher,
        "level": updated_prof["level"],
        "tool_events": ctx.tool_events,
        "actions": ctx.actions,
        "profile": updated_prof,
    }


# ---- HVPT, Cloze & Shadowing SLA Practice ----

@app.post("/api/practice/hvpt/quiz")
def api_practice_hvpt_quiz(req: HVPTQuizRequest):
    """High-Variability Phonetic Training (HVPT) minimal-pair perception quiz."""
    import random

    prof = _get_db().get_profile()
    code = (req.pack or prof.get("target_lang", "ja")).strip().lower()
    pack = packs.get_pack(code)
    if not pack:
        raise HTTPException(404, f"Language pack {code!r} not found.")
    pairs = packs.minimal_pairs_for(code, pattern=req.pattern)
    if not pairs:
        raise HTTPException(404, f"No minimal pairs found for pack {code!r}.")
    chosen = random.choice(pairs)
    correct_side = random.choice(["a", "b"])
    side_obj = chosen.get(correct_side) or {}
    target_text = str(side_obj.get("text") or "").strip()
    voices = list(pack.tts_voices or [prof.get("default_voice", "jf_alpha")])
    voice = random.choice(voices) if voices else prof.get("default_voice", "jf_alpha")
    speed = random.choice([0.85, 1.0, 1.1])
    audio_b64 = ""
    audio_ms = 0
    tts_error = ""
    if req.speak and target_text:
        try:
            wav, audio_ms = tts.synth(target_text, voice=voice, speed=speed, language=code)
            audio_b64 = base64.b64encode(wav).decode()
        except Exception as e:  # noqa: BLE001
            tts_error = str(e)
    _safe_record_activity(drills=1)
    return {
        "ok": True,
        "pack": code,
        "pattern": chosen.get("pattern", ""),
        "correct_side": correct_side,
        "voice": voice,
        "speed": speed,
        "audio_wav_b64": audio_b64,
        "audio_ms": audio_ms,
        "tts_error": tts_error,
        "a": chosen.get("a") or {},
        "b": chosen.get("b") or {},
        "contrast_note": chosen.get("contrast_note") or "",
    }


@app.post("/api/practice/cloze")
def api_practice_cloze(req: ClozeRequest):
    """Generate a Cloze-in-Context card from due SRS vocab or curated pack examples."""
    import random

    udb = _get_db()
    prof = udb.get_profile()
    code = (req.pack or prof.get("target_lang", "ja")).strip().lower()
    candidates: list[dict] = []
    if req.card_id:
        card = udb.get_vocab_by_word(req.card_id)
        if card and card.get("example"):
            candidates.append(card)
    if not candidates:
        for c in udb.list_vocab(status="due", limit=30):
            if c.get("example") and c.get("word"):
                candidates.append(c)
    if not candidates:
        pack = packs.get_pack(code)
        if pack:
            for item in pack.frequency_vocab:
                if item.get("example") and item.get("word"):
                    candidates.append({
                        "id": item.get("id", ""),
                        "word": item["word"],
                        "reading": item.get("reading", ""),
                        "meaning": item.get("meaning", ""),
                        "example": item["example"],
                        "level": item.get("tier", pack.default_tier),
                    })
    if not candidates:
        raise HTTPException(404, "No vocabulary items with example sentences available for cloze practice.")
    picked = random.choice(candidates)
    word = str(picked["word"])
    full = str(picked["example"])
    if word in full:
        blanked = full.replace(word, "____", 1)
    elif word.lower() in full.lower():
        idx = full.lower().index(word.lower())
        blanked = full[:idx] + "____" + full[idx + len(word):]
    else:
        blanked = f"{full} (____)"
    _safe_record_activity(drills=1)
    return {
        "ok": True,
        "card_id": picked.get("id", ""),
        "word": word,
        "reading": picked.get("reading", ""),
        "meaning": picked.get("meaning", ""),
        "level": picked.get("level", prof.get("level", "")),
        "prompt_sentence": blanked,
        "full_sentence": full,
        "answer": word,
    }


@app.post("/api/practice/shadow")
def api_practice_shadow(req: ShadowRequest):
    """Synthesize a target phrase at slow (0.85x) or native (1.0x) speed with prosody benchmarks."""
    text = (req.text or "").strip()
    if not text:
        raise HTTPException(400, "Shadowing text cannot be empty.")
    prof = _get_db().get_profile()
    lang = (req.language or prof.get("target_lang", "ja")).strip().lower()
    pack = packs.get_pack(lang)
    voice = req.voice or prof.get("default_voice", "jf_alpha")
    speed = max(0.65, min(1.25, float(req.speed)))
    audio_b64 = ""
    audio_ms = 0
    tts_error = ""
    try:
        wav, audio_ms = tts.synth(text, voice=voice, speed=speed, language=lang)
        audio_b64 = base64.b64encode(wav).decode()
    except Exception as e:  # noqa: BLE001
        tts_error = str(e)
    _safe_record_activity(drills=1)
    return {
        "ok": True,
        "text": text,
        "language": lang,
        "voice": voice,
        "speed": speed,
        "audio_wav_b64": audio_b64,
        "audio_ms": audio_ms,
        "tts_error": tts_error,
        "prosody_benchmarks": pack.prosody_benchmarks if pack else {},
    }


# ---- Daily Plan, Onboarding, Tokenization, Grammar Milestones & Immersion ----

@app.get("/api/daily-plan")
@app.get("/api/daily/plan")
def api_daily_plan():
    udb = _get_db()
    prof = udb.get_profile()
    pair = udb.active_pair_key()
    tgt = prof.get("target_lang", "ja")
    level = str(prof.get("level") or "").upper()

    onboarding_completed = str(udb.get_meta("onboarding_completed") or "").strip().lower() in ("1", "true", "yes")
    streak = udb.get_streak_stats(pair)
    counts = udb.vocab_counts(pair)
    due_vocab_count = int(counts.get("due", 0) + counts.get("new", 0))

    active_errors = udb.list_errors(include_resolved=False, pair_key=pair)
    top_weak_spot = active_errors[0] if active_errors else None

    scens = scenarios_list(tgt)
    suggested_scenario = None
    if scens:
        matched = [s for s in scens if str(s.get("level") or "").upper() == level]
        picked_scen = matched[0] if matched else scens[0]
        suggested_scenario = dict(picked_scen)
        if "id" not in suggested_scenario or suggested_scenario["id"] is None:
            suggested_scenario["id"] = 0

    milestones = _build_grammar_milestones(pair, tgt)
    suggested_grammar = None
    if milestones:
        unseen_or_practicing = [m for m in milestones if m["status"] in ("unseen", "practicing")]
        tier_matched = [m for m in unseen_or_practicing if str(m.get("tier") or "").upper() == level]
        if tier_matched:
            suggested_grammar = tier_matched[0]
        elif unseen_or_practicing:
            suggested_grammar = unseen_or_practicing[0]
        else:
            suggested_grammar = milestones[0]

    est_minutes = 0
    if due_vocab_count > 0:
        est_minutes += max(2, min(10, (due_vocab_count + 3) // 4))
    if suggested_scenario is not None:
        est_minutes += 5
    if suggested_grammar is not None:
        est_minutes += 3
    if top_weak_spot is not None:
        est_minutes += 2
    estimated_minutes = max(5, min(30, est_minutes))

    return {
        "onboarding_completed": onboarding_completed,
        "streak": streak,
        "due_vocab_count": due_vocab_count,
        "top_weak_spot": top_weak_spot,
        "suggested_scenario": suggested_scenario,
        "suggested_grammar": suggested_grammar,
        "estimated_minutes": estimated_minutes,
    }


@app.post("/api/onboarding/complete")
def api_onboarding_complete(req: OnboardingRequest):
    udb = _get_db()
    src = (req.source_lang or "en").strip().lower()
    tgt = (req.target_lang or "ja").strip().lower()
    pack = packs.get_pack(tgt)
    if not pack:
        raise HTTPException(404, f"Language pack {tgt!r} not found.")

    tiers_upper = [t.upper() for t in pack.tiers]
    req_level = (req.level or "").strip().upper()
    chosen_level = req_level if req_level in tiers_upper else pack.default_tier.upper()
    default_voice = pack.tts_voices[0] if pack.tts_voices else None

    udb.set_pair(
        source_lang=src,
        target_lang=pack.code,
        default_level=chosen_level,
        default_voice=default_voice,
    )
    prof = udb.set_level(chosen_level, valid_levels=pack.tiers)

    seeded = 0
    if req.seed_starter:
        seeded = udb.seed_vocab_items_for_pair(pack.frequency_vocab)
        if pack.code == "ja" and seeded == 0 and udb.vocab_counts()["total"] == 0:
            seeded = udb.seed_vocab_from_file()

    catchup_summary = ""
    catchup_text = (req.catchup_text or "").strip()
    if catchup_text:
        llm_ok = False
        try:
            if llm.is_up():
                res = api_progress_catchup(CatchUpRequest(background=catchup_text))
                catchup_summary = str((res.get("summary") or {}).get("reply") or "").strip()
                prof = udb.get_profile()
                llm_ok = True
        except Exception:
            llm_ok = False

        if not llm_ok:
            # Graceful offline fallback: mark lower-tier pack vocab as mastered
            marked = 0
            if chosen_level in tiers_upper:
                lvl_idx = tiers_upper.index(chosen_level)
                if lvl_idx > 0:
                    lower_tiers = set(tiers_upper[:lvl_idx])
                    lower_items = [
                        it for it in pack.frequency_vocab
                        if str(it.get("tier") or "").upper() in lower_tiers
                    ]
                    if lower_items:
                        marked = udb.mark_vocab_mastered_bulk(lower_items)
            if marked > 0:
                catchup_summary = (
                    f"Calibrated to {prof['level']} and marked {marked} lower-tier words as known."
                )
            else:
                catchup_summary = f"Calibrated to {prof['level']}."

    udb.set_meta("onboarding_completed", "1")
    return {
        "ok": True,
        "source_lang": prof["source_lang"],
        "target_lang": prof["target_lang"],
        "level": prof["level"],
        "seeded_vocab": int(seeded),
        "catchup_summary": catchup_summary,
    }


@app.post("/api/tokenize")
def api_tokenize(req: TokenizeRequest):
    udb = _get_db()
    prof = udb.get_profile()
    pair = udb.active_pair_key()
    target_lang = (req.lang or prof.get("target_lang", "ja")).strip().lower()
    known_words, deck_words = udb.list_known_and_deck_words(pair)
    tokens = tokenize_text(req.text, target_lang, known_words=known_words, deck_words=deck_words)
    return {"tokens": tokens}


@app.get("/api/grammar/milestones")
def api_get_grammar_milestones():
    udb = _get_db()
    prof = udb.get_profile()
    pair = udb.active_pair_key()
    tgt = prof.get("target_lang", "ja")
    milestones = _build_grammar_milestones(pair, tgt)
    return {"pair": pair, "milestones": milestones}


def _update_grammar_milestone_impl(pattern_id: str, tier: str, status: str) -> dict[str, Any]:
    pid = (pattern_id or "").strip()
    if not pid:
        raise HTTPException(400, "Grammar pattern_id is required.")
    st = (status or "practicing").strip().lower()
    if st not in ("unseen", "practicing", "mastered"):
        raise HTTPException(400, f"Invalid status {status!r}; expected unseen, practicing, or mastered.")

    udb = _get_db()
    prof = udb.get_profile()
    pair = udb.active_pair_key()
    tgt = prof.get("target_lang", "ja")
    eff_tier = (tier or prof.get("level") or "").strip().upper()
    udb.upsert_grammar_progress(pair, pid, tier=eff_tier, status=st, increment=1)
    _safe_record_activity(drills=1, pair=pair)

    for m in _build_grammar_milestones(pair, tgt):
        if m["pattern_id"] == pid:
            return m
    return {
        "pattern_id": pid,
        "title": pid.replace("_", " ").title(),
        "tier": eff_tier,
        "description": "",
        "example": "",
        "status": st,
        "practice_count": 1,
    }


@app.post("/api/grammar/milestones")
def api_update_grammar_milestone(req: GrammarMilestoneUpdateRequest):
    return _update_grammar_milestone_impl(req.pattern_id, req.tier, req.status)


@app.post("/api/grammar/milestones/{pattern_id}")
def api_update_grammar_milestone_by_id(pattern_id: str, req: GrammarMilestoneUpdateRequest):
    return _update_grammar_milestone_impl(pattern_id, req.tier, req.status)


@app.post("/api/immersion/analyze")
def api_immersion_analyze(req: ImmersionAnalyzeRequest):
    udb = _get_db()
    prof = udb.get_profile()
    pair = udb.active_pair_key()
    target_lang = (req.lang or prof.get("target_lang", "ja")).strip().lower()
    known_words, deck_words = udb.list_known_and_deck_words(pair)
    return analyze_immersion_text(req.text, target_lang, known_words=known_words, deck_words=deck_words)


# ---- TTS & Debug ASR ----

@app.post("/api/tts")
def api_tts(req: TTSRequest):
    try:
        wav, ms = tts.synth(req.text, voice=req.voice, speed=req.speed, language=req.language)
    except TTSUnsupportedLanguageError as e:
        raise HTTPException(422, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"TTS failed: {e}")
    return Response(content=wav, media_type="audio/wav", headers={"X-Duration-Ms": str(ms)})


@app.post("/api/transcribe")
async def api_transcribe(request: Request, language: str = "ja"):
    data = await request.body()
    if request.headers.get("content-type", "").startswith("multipart/"):
        try:
            form = await request.form()
            f = form.get("file")
            data = await f.read() if f is not None else data
        except Exception:
            pass
    audio = decode_audio_b64(base64.b64encode(data).decode())
    tr, report = _transcribe_and_analyze(audio, None, language=language)
    return {"transcript": tr.get("text", ""), "language": tr.get("language", language), "asr_confidence": tr.get("confidence", 0.0), "pronunciation": report}


# ---------------------------------------------------------------------------
# Multi-User Auth & Admin Endpoints
# ---------------------------------------------------------------------------

@app.get("/api/auth/status")
def api_auth_status(request: Request):
    user = getattr(request.state, "user", None)
    has_users = auth_store.has_any_users()
    return {
        "auth_enabled": has_users,
        "has_users": has_users,
        "signup_mode": auth_store.get_signup_mode(),
        "authenticated": bool(user),
        "user": user,
    }


@app.post("/api/auth/register")
def api_auth_register(req: AuthRegisterRequest):
    try:
        auth_store.register_user(
            username=req.username,
            password=req.password,
            display_name=req.display_name,
            invite_code=req.invite_code,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    except PermissionError as e:
        raise HTTPException(403, str(e))
    try:
        session = auth_store.authenticate(
            username=req.username,
            password=req.password,
            device_label=req.device_label,
        )
    except PermissionError as e:
        raise HTTPException(401, str(e))
    return {
        "user": session["user"],
        "token": session["token"],
        "expires_at": session["expires_at"],
    }


@app.post("/api/auth/login")
def api_auth_login(req: AuthLoginRequest):
    try:
        session = auth_store.authenticate(
            username=req.username,
            password=req.password,
            device_label=req.device_label,
        )
    except PermissionError as e:
        raise HTTPException(401, str(e))
    return {
        "user": session["user"],
        "token": session["token"],
        "expires_at": session["expires_at"],
    }


@app.post("/api/auth/logout")
def api_auth_logout(request: Request):
    tok = getattr(request.state, "token", "") or _extract_request_token(request)
    if tok:
        auth_store.revoke_session_token(tok)
    return {"ok": True}


@app.get("/api/auth/me")
def api_auth_me(request: Request):
    return {"user": getattr(request.state, "user", None)}


@app.post("/api/auth/change-password")
def api_auth_change_password(req: AuthChangePasswordRequest, request: Request):
    user = getattr(request.state, "user", None)
    if not user or not user.get("id") or user.get("id") == "local":
        raise HTTPException(400, "No authenticated user account.")
    try:
        ok = auth_store.change_password(user["id"], req.old_password, req.new_password)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not ok:
        raise HTTPException(400, "Current password is incorrect.")
    return {"ok": True}


@app.get("/api/auth/admin/signup-mode")
def api_auth_get_signup_mode(request: Request):
    _require_admin(request)
    return {"signup_mode": auth_store.get_signup_mode()}


@app.put("/api/auth/admin/signup-mode")
def api_auth_set_signup_mode(req: SignupModeUpdateRequest, request: Request):
    _require_admin(request)
    try:
        mode = auth_store.set_signup_mode(req.signup_mode)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"signup_mode": mode}


@app.get("/api/auth/invites")
def api_auth_list_invites(request: Request):
    _require_admin(request)
    return {"invites": auth_store.list_invite_codes()}


@app.post("/api/auth/invites")
def api_auth_create_invite(req: InviteCreateRequest, request: Request):
    admin = _require_admin(request)
    try:
        inv = auth_store.create_invite_code(
            created_by_user_id=admin["id"],
            max_uses=req.max_uses,
            expires_days=req.expires_days,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "invite": inv, **inv}


@app.delete("/api/auth/invites/{code}")
def api_auth_delete_invite(code: str, request: Request):
    _require_admin(request)
    return {"ok": auth_store.delete_invite_code(code)}


@app.get("/api/auth/users")
def api_auth_list_users(request: Request):
    _require_admin(request)
    return {"users": auth_store.list_users()}


@app.put("/api/auth/users/{user_id}")
def api_auth_update_user(user_id: str, req: AdminUserUpdateRequest, request: Request):
    _require_admin(request)
    updated: dict[str, Any] | None = None
    if req.is_active is not None:
        updated = auth_store.set_user_active(user_id, req.is_active)
        if updated is None:
            raise HTTPException(404, "User not found.")
    if req.is_admin is not None:
        updated = auth_store.set_user_admin(user_id, req.is_admin)
        if updated is None:
            raise HTTPException(404, "User not found.")
    if updated is None:
        users = [u for u in auth_store.list_users() if u["id"] == user_id]
        if not users:
            raise HTTPException(404, "User not found.")
        updated = users[0]
    return {"ok": True, "user": updated}


# ---------------------------------------------------------------------------
# Two-Tier Offline Dictionaries
# ---------------------------------------------------------------------------

@app.get("/api/dictionaries")
def api_list_dictionaries():
    return {"dictionaries": list_dictionary_statuses()}


@app.post("/api/dictionaries/{lang}/install")
def api_install_dictionary(lang: str, request: Request):
    _require_admin(request)
    try:
        return start_background_install(lang)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/dictionaries/{lang}/status")
def api_dictionary_install_status(lang: str):
    return get_install_status(lang)


@app.delete("/api/dictionaries/{lang}")
def api_delete_dictionary(lang: str, request: Request):
    _require_admin(request)
    return {"ok": delete_full_dictionary(lang)}


# ---------------------------------------------------------------------------
# Multi-Mode SRS Study Queue
# ---------------------------------------------------------------------------

@app.get("/api/srs/queue")
def api_srs_queue(mode: str = "recognition", limit: int = 20, lang: str | None = None):
    udb = _get_db()
    cards = udb.get_srs_study_queue(lang=lang, mode=mode, limit=limit)
    return {"mode": mode, "cards": cards}


# ---------------------------------------------------------------------------
# Weak Phonemes & Pitch-Contour Shadowing
# ---------------------------------------------------------------------------

@app.get("/api/phonemes/weak")
def api_weak_phonemes(lang: str | None = None, limit: int = 8):
    udb = _get_db()
    active_lang = (lang or udb.get_profile().get("target_lang", "ja")).strip().lower()
    weak = udb.get_weak_phonemes(active_lang, limit=limit)
    pack = packs.get_pack(active_lang)
    drill = build_weak_phoneme_drill(active_lang, weak, pack_data=pack)
    return {"lang": active_lang, "weak_phonemes": weak, "drill": drill}


def _decode_to_wav_bytes(b64: str) -> bytes:
    if not b64:
        raise HTTPException(400, "No audio supplied.")
    raw = b64.strip()
    if raw.startswith("data:"):
        raw = raw.split(",", 1)[-1]
    try:
        data = base64.b64decode(raw, validate=False)
    except Exception:
        raise HTTPException(400, "Audio is not valid base64.")
    if len(data) < 44:
        raise HTTPException(400, "Audio payload is too short.")
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return data
    audio = decode_audio_b64(b64)
    buf = io.BytesIO()
    sf.write(buf, audio, 16000, format="WAV", subtype="PCM_16")
    return buf.getvalue()


@app.post("/api/shadowing/compare")
def api_shadowing_compare(req: ShadowCompareRequest):
    udb = _get_db()
    prof = udb.get_profile()
    if req.ref_audio_b64:
        ref_wav = _decode_to_wav_bytes(req.ref_audio_b64)
    elif req.text.strip():
        lang = (req.language or prof.get("target_lang", "ja")).strip().lower()
        voice = req.voice or prof.get("default_voice", "jf_alpha")
        try:
            ref_wav, _ = tts.synth(req.text.strip(), voice=voice, speed=req.speed, language=lang)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(503, f"Could not synthesize reference audio: {e}")
    else:
        raise HTTPException(400, "Provide either ref_audio_b64 or text for shadowing comparison.")

    user_wav = _decode_to_wav_bytes(req.user_audio_b64)
    res = compare_pitch_contours(ref_wav, user_wav)
    _safe_record_activity(drills=1)
    return {"ok": True, **res}


# ---------------------------------------------------------------------------
# Immersion Library, Subtitles & i+1 Story Generator
# ---------------------------------------------------------------------------

@app.get("/api/library")
def api_list_library(lang: str | None = None, limit: int = 50):
    return {"items": _get_db().list_library_items(lang=lang, limit=limit)}


@app.post("/api/library")
def api_create_library_item(req: LibraryCreateRequest):
    if not (req.text or "").strip():
        raise HTTPException(400, "Library text cannot be empty.")
    udb = _get_db()
    prof = udb.get_profile()
    active_lang = (req.lang or prof.get("target_lang", "ja")).strip().lower()
    known_words, deck_words = udb.list_known_and_deck_words()
    analysis = analyze_immersion_text(req.text, active_lang, known_words=known_words, deck_words=deck_words)
    item = udb.save_library_item(
        lang=active_lang,
        title=req.title,
        text=req.text,
        source_type=req.source_type,
        known_pct=float(analysis.get("known_pct", 0.0)),
        word_count=int(analysis.get("total_words", 0)),
    )
    return {"ok": True, "item": item, **item}


@app.post("/api/library/generate-story")
def api_library_generate_story(req: StoryGenerateRequest):
    udb = _get_db()
    prof = udb.get_profile()
    active_lang = (req.lang or prof.get("target_lang", "ja")).strip().lower()
    level = (req.level or prof.get("level") or "N5").strip().upper()
    topic = (req.topic or "").strip() or "daily life"

    due_cards = udb.list_vocab(status="due", limit=6) or udb.list_vocab(limit=6)
    target_words = [str(c.get("word") or "").strip() for c in due_cards if c.get("word")]
    pack = packs.get_pack(active_lang)
    if not target_words and pack and pack.frequency_vocab:
        target_words = [str(it.get("word") or "") for it in pack.frequency_vocab[:5] if it.get("word")]

    title = f"{topic.title()} ({level})"
    story_text = ""
    source_kind = "offline_fallback"

    if llm.is_up():
        try:
            words_str = ", ".join(target_words) if target_words else "basic everyday vocabulary"
            lang_name = pack.english_name if pack else active_lang
            msg = llm.complete_message(
                [
                    {
                        "role": "system",
                        "content": (
                            f"You write short graded i+1 stories in {lang_name} at {level} level. "
                            "Reply with ONLY a JSON object: {\"title\": \"...\", \"text\": \"...\"}."
                        ),
                    },
                    {
                        "role": "user",
                        "content": (
                            f"Write a short 4-6 sentence story in {lang_name} (level {level}) about '{topic}'. "
                            f"Naturally weave in these target words: {words_str}."
                        ),
                    },
                ],
                max_tokens=600,
                temperature=0.7,
            )
            raw_content = str(msg.get("content") or "").strip()
            if raw_content:
                parsed = None
                try:
                    m_json = re.search(r"\{.*\}", raw_content, re.S)
                    parsed = json.loads(m_json.group(0) if m_json else raw_content)
                except Exception:
                    parsed = None
                if isinstance(parsed, dict) and parsed.get("text"):
                    title = str(parsed.get("title") or title).strip()
                    story_text = str(parsed["text"]).strip()
                    source_kind = "llm"
                else:
                    story_text = raw_content
                    source_kind = "llm"
        except Exception:
            story_text = ""

    if not story_text:
        if active_lang == "ja":
            w_list = target_words or ["水", "駅", "本"]
            joined = "、".join(w_list[:5])
            story_text = (
                f"今日は{topic}について少し話します。"
                f"まず、{w_list[0]}を見ました。"
                + (f"それから、{w_list[1]}も使いました。" if len(w_list) > 1 else "")
                + f"今日の大切な言葉は「{joined}」です。毎日少しずつ読むと、だんだん分かります。"
            )
        else:
            w_list = target_words or ["hello", "today"]
            joined = ", ".join(w_list[:5])
            story_text = (
                f"Short {level} reading on {topic}. "
                f"Key words in context: {joined}. "
                f"Practice reading '{w_list[0]}' aloud and notice how it fits into everyday sentences."
            )

    saved_item = None
    if req.save:
        known_words, deck_words = udb.list_known_and_deck_words()
        analysis = analyze_immersion_text(story_text, active_lang, known_words=known_words, deck_words=deck_words)
        saved_item = udb.save_library_item(
            lang=active_lang,
            title=title,
            text=story_text,
            source_type="story",
            known_pct=float(analysis.get("known_pct", 0.0)),
            word_count=int(analysis.get("total_words", 0)),
        )

    return {
        "ok": True,
        "title": title,
        "text": story_text,
        "lang": active_lang,
        "level": level,
        "target_words": target_words,
        "source": source_kind,
        "item": saved_item,
    }


@app.get("/api/library/{item_id}")
def api_get_library_item(item_id: str):
    udb = _get_db()
    item = udb.get_library_item(item_id)
    if not item:
        raise HTTPException(404, "Library item not found.")
    known_words, deck_words = udb.list_known_and_deck_words()
    analysis = analyze_immersion_text(item["text"], item["lang"], known_words=known_words, deck_words=deck_words)
    return {**item, "analysis": analysis}


@app.put("/api/library/{item_id}/progress")
def api_update_library_progress(item_id: str, req: LibraryProgressRequest):
    updated = _get_db().update_library_progress(
        item_id,
        read_progress=req.read_progress,
        known_pct=req.known_pct,
    )
    if not updated:
        raise HTTPException(404, "Library item not found.")
    return {"ok": True, "item": updated}


@app.delete("/api/library/{item_id}")
def api_delete_library_item(item_id: str):
    if not _get_db().delete_library_item(item_id):
        raise HTTPException(404, "Library item not found.")
    return {"ok": True}


@app.post("/api/subtitles/mine")
def api_subtitles_mine(req: SubtitlesMineRequest):
    udb = _get_db()
    active_lang = (req.lang or udb.get_profile().get("target_lang", "ja")).strip().lower()
    known_words, deck_words = udb.list_known_and_deck_words()
    return mine_i_plus_one_subtitles(
        req.raw_text,
        active_lang,
        known_words=known_words,
        deck_words=deck_words,
        max_results=req.max_results,
    )


# ---------------------------------------------------------------------------
# Guided Unit Path & Script Trainer
# ---------------------------------------------------------------------------

@app.get("/api/curriculum/units")
def api_curriculum_units(lang: str | None = None):
    udb = _get_db()
    prof = udb.get_profile()
    pair = udb.active_pair_key()
    active_lang = (lang or prof.get("target_lang", "ja")).strip().lower()
    known_words, deck_words = udb.list_known_and_deck_words(pair)
    gp_raw = udb.get_grammar_progress(pair)
    grammar_progress = {pid: str(info.get("status") or "unseen") for pid, info in gp_raw.items()}
    return build_guided_units(
        active_lang,
        known_words=known_words,
        deck_words=deck_words,
        grammar_progress=grammar_progress,
    )


@app.get("/api/script/deck")
def api_script_deck(lang: str | None = None, group: str | None = None):
    udb = _get_db()
    active_lang = (lang or udb.get_profile().get("target_lang", "ja")).strip().lower()
    deck = get_script_deck(active_lang, group=group)
    prog = udb.get_script_progress(active_lang)
    mastered_count = 0
    merged_items: list[dict[str, Any]] = []
    for item in deck["items"]:
        st = prog.get(item["char"]) or {}
        is_mastered = bool(st.get("mastered", False))
        if is_mastered:
            mastered_count += 1
        merged_items.append({
            **item,
            "attempts": int(st.get("attempts", 0)),
            "correct": int(st.get("correct", 0)),
            "accuracy": float(st.get("accuracy", 0.0)),
            "mastered": is_mastered,
        })
    return {
        **deck,
        "items": merged_items,
        "mastered_count": mastered_count,
        "progress": prog,
    }


@app.get("/api/script/quiz")
def api_script_quiz(lang: str | None = None, group: str | None = None, count: int = 10):
    udb = _get_db()
    active_lang = (lang or udb.get_profile().get("target_lang", "ja")).strip().lower()
    prog = udb.get_script_progress(active_lang)
    questions = generate_script_quiz(active_lang, group=group, progress_map=prog, count=count)
    return {"lang": active_lang, "questions": questions}


@app.post("/api/script/answer")
def api_script_answer(req: ScriptAnswerRequest):
    udb = _get_db()
    active_lang = (req.lang or udb.get_profile().get("target_lang", "ja")).strip().lower()
    try:
        res = udb.record_script_attempt(active_lang, req.char, req.is_correct)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _safe_record_activity(drills=1)
    return {"ok": True, **res}


# ---------------------------------------------------------------------------
# Mistake Notebook & Writing / Journal Coach
# ---------------------------------------------------------------------------

@app.get("/api/mistakes")
def api_list_mistakes(lang: str | None = None, include_mastered: bool = True, limit: int = 50):
    return {"mistakes": _get_db().list_mistakes(lang=lang, include_mastered=include_mastered, limit=limit)}


@app.post("/api/mistakes")
def api_create_mistake(req: MistakeCreateRequest):
    udb = _get_db()
    active_lang = (req.lang or udb.get_profile().get("target_lang", "ja")).strip().lower()
    entry = udb.add_mistake(
        lang=active_lang,
        user_said=req.user_said,
        natural_phrasing=req.natural_phrasing,
        explanation=req.explanation,
        category=req.category,
        session_id=req.session_id,
    )
    return {"ok": True, "mistake": entry, **entry}


@app.put("/api/mistakes/{mistake_id}")
def api_update_mistake(mistake_id: str, req: MistakeUpdateRequest):
    updated = _get_db().toggle_mistake_mastered(mistake_id, mastered=req.mastered)
    if not updated:
        raise HTTPException(404, "Mistake not found.")
    return {"ok": True, "mistake": updated}


@app.delete("/api/mistakes/{mistake_id}")
def api_delete_mistake(mistake_id: str):
    if not _get_db().delete_mistake(mistake_id):
        raise HTTPException(404, "Mistake not found.")
    return {"ok": True}


@app.get("/api/journal")
def api_list_journal(lang: str | None = None, limit: int = 30):
    return {"entries": _get_db().list_journal_entries(lang=lang, limit=limit)}


@app.post("/api/journal/check")
def api_journal_check(req: JournalCheckRequest):
    user_text = (req.user_text or "").strip()
    if not user_text:
        raise HTTPException(400, "Journal text cannot be empty.")
    udb = _get_db()
    prof = udb.get_profile()
    active_lang = (req.lang or prof.get("target_lang", "ja")).strip().lower()
    pack = packs.get_pack(active_lang)
    lang_name = pack.english_name if pack else active_lang

    corrected_text = user_text
    feedback: dict[str, Any] = {}
    used_llm = False

    if llm.is_up():
        try:
            prompt_ctx = f"Prompt: {req.prompt.strip()}\n" if req.prompt.strip() else ""
            msg = llm.complete_message(
                [
                    {
                        "role": "system",
                        "content": (
                            f"You are a gentle {lang_name} writing coach. Reply ONLY with a JSON object: "
                            "{\"corrected_text\": \"...\", \"summary\": \"...\", "
                            "\"corrections\": [{\"original\": \"...\", \"improved\": \"...\", \"reason\": \"...\"}], "
                            "\"praise\": \"...\"}."
                        ),
                    },
                    {
                        "role": "user",
                        "content": f"{prompt_ctx}Learner writing ({prof.get('level', 'N5')}):\n{user_text}",
                    },
                ],
                max_tokens=700,
                temperature=0.4,
            )
            raw_content = str(msg.get("content") or "").strip()
            if raw_content:
                m_json = re.search(r"\{.*\}", raw_content, re.S)
                parsed = json.loads(m_json.group(0) if m_json else raw_content)
                if isinstance(parsed, dict):
                    corrected_text = str(parsed.get("corrected_text") or user_text).strip()
                    feedback = {
                        "mode": "llm",
                        "summary": str(parsed.get("summary") or "").strip(),
                        "corrections": list(parsed.get("corrections") or []),
                        "praise": str(parsed.get("praise") or "").strip(),
                    }
                    used_llm = True
        except Exception:
            used_llm = False

    if not used_llm:
        known_words, deck_words = udb.list_known_and_deck_words()
        analysis = analyze_immersion_text(user_text, active_lang, known_words=known_words, deck_words=deck_words)
        word_count = int(analysis.get("total_words", 0))
        known_pct = float(analysis.get("known_pct", 0.0))
        feedback = {
            "mode": "offline",
            "summary": (
                f"Saved offline ({word_count} words, {known_pct:.1f}% vocabulary coverage). "
                "Connect an LLM for naturalness rewrites and inline grammar feedback."
            ),
            "corrections": [],
            "praise": "Great job practicing active output!",
            "word_count": word_count,
            "known_pct": known_pct,
        }

    entry = udb.save_journal_entry(
        lang=active_lang,
        user_text=user_text,
        prompt=req.prompt.strip(),
        corrected_text=corrected_text,
        feedback=feedback,
    )
    _safe_record_activity(turns=1)
    return {"ok": True, "entry": entry, **entry}


# ---------------------------------------------------------------------------
# One-Click Full Backup / Restore
# ---------------------------------------------------------------------------

@app.get("/api/backup/export")
def api_backup_export(request: Request):
    udb = _get_db()
    user = getattr(request.state, "user", None) or {}
    zip_bytes = export_backup_zip(
        udb.path,
        extra_meta={"username": user.get("username", "local"), "version": VERSION},
    )
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="kotoba-backup.zip"'},
    )


@app.post("/api/backup/restore")
async def api_backup_restore(request: Request):
    content_type = (request.headers.get("content-type") or "").lower()
    raw_body = await request.body()
    zip_bytes = b""

    if "application/json" in content_type:
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception:
            raise HTTPException(400, "Invalid JSON payload.")
        b64 = str((payload or {}).get("zip_b64") or "").strip()
        if not b64:
            raise HTTPException(400, "Missing zip_b64 in request body.")
        if b64.startswith("data:"):
            b64 = b64.split(",", 1)[-1]
        try:
            zip_bytes = base64.b64decode(b64, validate=False)
        except Exception:
            raise HTTPException(400, "Invalid base64 in zip_b64.")
    elif content_type.startswith("multipart/"):
        extracted = None
        try:
            form = await request.form()
            f = form.get("file")
            if f is None:
                for val in form.values():
                    if hasattr(val, "read"):
                        f = val
                        break
            if f is not None and hasattr(f, "read"):
                extracted = await f.read()
        except Exception:
            extracted = None
        zip_bytes = extracted if extracted is not None else _extract_multipart_file(content_type, raw_body)
    else:
        zip_bytes = raw_body

    if not zip_bytes:
        raise HTTPException(400, "No backup zip data provided.")

    udb = _get_db()
    with udb._lock:
        udb._conn.close()
        try:
            result = restore_backup_zip(zip_bytes, udb.path)
        except ValueError as e:
            raise HTTPException(400, str(e))
        finally:
            udb._conn = sqlite3.connect(str(udb.path), check_same_thread=False)
            udb._conn.row_factory = sqlite3.Row
            udb._conn.execute("PRAGMA journal_mode=WAL;")
            udb._conn.execute("PRAGMA foreign_keys=ON;")
            udb._init_schema()

    return result


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server.main:app", host="0.0.0.0", port=int(os.environ.get("KOTOBA_PORT", "18472")), log_level="info")
