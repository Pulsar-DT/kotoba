"""Standalone Kotoba Voice Model Hoster (OpenAI-compatible /v1/audio/speech).

Run standalone on a GPU/CPU host or as a Docker sidecar:
  VOICE_BACKEND=qwen3_tts uvicorn server.voice_server:app --host 0.0.0.0 --port 18473
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server.tts import TTS_BACKEND_META, TTSManager  # noqa: E402

VOICE_BACKEND = os.environ.get("VOICE_BACKEND", os.environ.get("KOTOBA_TTS_BACKEND", "kokoro"))
VOICE_MODEL = os.environ.get("VOICE_MODEL", os.environ.get("KOTOBA_TTS_MODEL", ""))
VOICE_DEFAULT = os.environ.get("VOICE_DEFAULT", os.environ.get("KOTOBA_TTS_VOICE", ""))
VOICE_DEVICE = os.environ.get("VOICE_DEVICE", os.environ.get("KOTOBA_TTS_DEVICE", "auto"))
VOICE_UPSTREAM_URL = os.environ.get("VOICE_UPSTREAM_URL", "")
VOICE_API_KEY = os.environ.get("VOICE_API_KEY", "").strip()

tts = TTSManager(
    backend=VOICE_BACKEND,
    base_url=VOICE_UPSTREAM_URL,
    model=VOICE_MODEL,
    voice=VOICE_DEFAULT,
    device=VOICE_DEVICE,
)

app = FastAPI(title="Kotoba Voice Server", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def voice_auth_middleware(request: Request, call_next):
    token = os.environ.get("VOICE_API_KEY", VOICE_API_KEY).strip()
    if token and request.url.path.startswith("/v1/"):
        auth = request.headers.get("authorization", "")
        if not auth.lower().startswith("bearer ") or auth[7:].strip() != token:
            return JSONResponse(status_code=401, content={"detail": "Invalid or missing bearer token."})
    return await call_next(request)


class OpenAISpeechRequest(BaseModel):
    model: str = ""
    input: str
    voice: str = ""
    speed: float = 0.92
    response_format: str = "wav"
    language: str = "auto"


@app.get("/health")
def health():
    return {
        "status": "ok",
        "backend": tts.backend_name,
        "device": tts.device,
        "voices": list(tts.voices),
        "auth_required": bool(os.environ.get("VOICE_API_KEY", VOICE_API_KEY).strip()),
    }


@app.get("/v1/voices")
def list_voices():
    return {
        "backend": tts.backend_name,
        "voices": list(tts.voices),
        "en_voices": list(tts.en_voices),
        "backends": TTS_BACKEND_META,
    }


@app.post("/v1/audio/speech")
def audio_speech(req: OpenAISpeechRequest):
    if not (req.input or "").strip():
        raise HTTPException(400, "Empty input text.")
    try:
        wav, ms = tts.synth(
            req.input,
            voice=req.voice or (tts.voices[0] if tts.voices else ""),
            speed=req.speed,
            language=req.language,
        )
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"Voice synthesis failed: {e}")
    return Response(content=wav, media_type="audio/wav", headers={"X-Duration-Ms": str(ms)})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server.voice_server:app", host="0.0.0.0", port=int(os.environ.get("VOICE_PORT", "18473")), log_level="info")
