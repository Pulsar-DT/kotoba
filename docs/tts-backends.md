# Remote & Sidecar TTS Servers for Kotoba

Kotoba's main server can run lightweight **Kokoro-82M** in-process on CPU, or delegate TTS synthesis over HTTP to a heavier model running on a separate GPU machine (over LAN or Tailscale) or as a Docker sidecar.

## Option A: Official `kotoba-voice` Container (Standalone OR Sidecar)

Kotoba ships its own dedicated voice model hoster (`server/voice_server.py` + `Dockerfile.voice`) exposing `/health`, `/v1/voices`, and OpenAI-compatible `/v1/audio/speech` with optional `VOICE_API_KEY` bearer auth.

### Run standalone on a separate GPU or CPU machine
```bash
# NVIDIA CUDA GPU host (e.g. Qwen3-TTS or Chatterbox):
VOICE_BACKEND=qwen3_tts VOICE_EXTRA=qwen3_tts VOICE_API_KEY=my-secret \
  docker compose -f docker-compose.voice.yml --profile gpu up -d --build

# AMD ROCm GPU host (Linux; set HSA_OVERRIDE_GFX_VERSION if needed for consumer RDNA2/3):
VOICE_BACKEND=qwen3_tts VOICE_EXTRA=qwen3_tts VOICE_API_KEY=my-secret \
  docker compose -f docker-compose.voice.yml --profile gpu-amd up -d --build

# Apple Silicon (macOS Metal / MPS — run natively since Docker VMs cannot expose Metal):
VOICE_BACKEND=qwen3_tts VOICE_DEVICE=mps VOICE_API_KEY=my-secret \
  ./scripts/run-voice-native.sh

# CPU host (Kokoro or Piper):
VOICE_BACKEND=kokoro VOICE_EXTRA=kokoro \
  docker compose -f docker-compose.voice.yml up -d --build
```
Then on the main Kotoba server, set:
```bash
KOTOBA_TTS_BACKEND=openai_compat
KOTOBA_TTS_URL=http://<VOICE_HOST_IP>:18473/v1
KOTOBA_TTS_API_KEY=my-secret
```

### Run as a sidecar in the main `docker-compose.yml`
```bash
# Main server + NVIDIA GPU voice sidecar:
KOTOBA_TTS_BACKEND=openai_compat KOTOBA_TTS_URL=http://kotoba-voice-gpu:18473/v1 \
  docker compose --profile voice-gpu up -d --build

# Main server + AMD ROCm GPU voice sidecar:
KOTOBA_TTS_BACKEND=openai_compat KOTOBA_TTS_URL=http://kotoba-voice-amd:18473/v1 \
  docker compose --profile voice-amd up -d --build

# Main server + CPU voice sidecar:
KOTOBA_TTS_BACKEND=openai_compat KOTOBA_TTS_URL=http://kotoba-voice:18473/v1 \
  docker compose --profile voice up -d --build
```

---

## Quick Configuration

Point the main Kotoba server at any remote TTS host using either **environment variables** or the live **`PUT /api/config/tts`** API:

```bash
# Example: Qwen3-TTS running on a separate GPU machine (192.168.1.50 or Tailscale IP)
export KOTOBA_TTS_BACKEND=qwen3_tts
export KOTOBA_TTS_URL=http://192.168.1.50:18473/v1
export KOTOBA_TTS_MODEL=Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice
export KOTOBA_TTS_VOICE=Vivian
export KOTOBA_TTS_API_KEY=""   # optional bearer token
```

Or switch at runtime without restarting the main server:

```bash
curl -X PUT http://127.0.0.1:18472/api/config/tts \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $KOTOBA_API_TOKEN" \
  -d '{
    "backend": "qwen3_tts",
    "base_url": "http://192.168.1.50:18473/v1",
    "model": "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice",
    "voice": "Vivian"
  }'
```

Inspect active config and available backends with `GET /api/config/tts`.

---

## Running Each TTS Backend on a Separate Machine

### 1. Qwen3-TTS (`qwen3_tts`) — Recommended Multilingual GPU Upgrade
Covers 10 languages (`ja`, `en`, `zh`, `ko`, `es`, `fr`, `de`, `it`, `pt`, `ru`), Apache 2.0.

**On the GPU machine:**
Run an OpenAI-compatible `/v1/audio/speech` wrapper around `qwen-tts` (e.g. `vllm-omni`, `speaches`, or a minimal FastAPI server):

```bash
pip install qwen-tts fastapi uvicorn soundfile
```

Minimal standalone sidecar (`qwen3_tts_server.py`):
```python
import io, soundfile as sf
from fastapi import FastAPI
from fastapi.responses import Response
from pydantic import BaseModel
from qwen_tts import Qwen3TTSModel

app = FastAPI()
model = Qwen3TTSModel.from_pretrained("Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice", device_map="cuda:0")

class SpeechReq(BaseModel):
    input: str
    voice: str = "Vivian"
    language: str = "Auto"

@app.post("/v1/audio/speech")
def speech(req: SpeechReq):
    wavs, sr = model.generate_custom_voice(text=req.input, language=req.language, speaker=req.voice)
    buf = io.BytesIO()
    sf.write(buf, wavs[0], int(sr), format="WAV", subtype="PCM_16")
    return Response(content=buf.getvalue(), media_type="audio/wav")
```

```bash
uvicorn qwen3_tts_server:app --host 0.0.0.0 --port 18473
```

**On the main Kotoba server:**
- `backend`: `qwen3_tts`
- `base_url`: `http://<GPU_HOST>:8880/v1`

---

### 2. CosyVoice 2 / 3 (`cosyvoice`) — Instruction-Controlled Prosody
Covers `ja`, `en`, `zh`, `ko`, `yue`, Apache 2.0.

**On the GPU machine:**
Start CosyVoice's built-in FastAPI server (exposes `/inference_sft` on port `50000`):
```bash
git clone --recursive https://github.com/FunAudioLLM/CosyVoice.git
cd CosyVoice
python runtime/python/fastapi/server.py --port 50000 --model_dir pretrained_models/CosyVoice2-0.5B
```

**On the main Kotoba server:**
- `backend`: `cosyvoice`
- `base_url`: `http://<GPU_HOST>:50000` (Kotoba automatically detects native `/inference_sft` vs OpenAI-compatible `/v1/audio/speech`!)
- `voice`: your registered CosyVoice speaker ID (e.g. `japanese_female`)

---

### 3. Chatterbox Multilingual (`chatterbox`) — 23 Languages, MIT License
Covers 23 languages (`ja`, `en`, `es`, `fr`, `de`, `it`, `pt`, `zh`, `ko`, `hi`, `ar`, `fi`, `ru`, etc.).

**On the GPU machine:**
Run an OpenAI-compatible Chatterbox server (e.g. `chatterbox-tts-api` via Docker or Python):
```bash
docker run --gpus all -p 8004:4123 travisvn/chatterbox-tts-api:latest
```

**On the main Kotoba server:**
- `backend`: `chatterbox`
- `base_url`: `http://<GPU_HOST>:8004/v1`

---

### 4. Piper (`piper`) — 40+ Languages on CPU
Ideal for long-tail languages (Finnish, Vietnamese, German, Arabic, etc.) on a low-power host or Raspberry Pi.

**On the remote CPU machine:**
```bash
pip install piper-tts
python -m piper.http_server --model /path/to/voice.onnx --host 0.0.0.0 --port 5002
```

**On the main Kotoba server:**
- `backend`: `piper`
- `base_url`: `http://<CPU_HOST>:5002`

*(Or omit `base_url` and set `KOTOBA_PIPER_MODEL=/path/to/voice.onnx` with `piper` installed locally.)*

---

### 5. Generic OpenAI-Compatible TTS (`openai_compat`)
Works with **Kokoro-FastAPI**, **Speaches**, **OpenedAI Speech**, **AllTalk**, or cloud OpenAI `/v1/audio/speech`:

```bash
# Example: Kokoro-FastAPI on a separate GPU box
docker run --gpus all -p 8880:8880 ghcr.io/remsky/kokoro-fastapi-gpu:latest
```

**On the main Kotoba server:**
- `backend`: `openai_compat`
- `base_url`: `http://<GPU_HOST>:8880/v1`
- `model`: `kokoro` (or `tts-1`)
- `voice`: `jf_alpha` (or any voice exposed by the server)

---

## Networking Tips (Separate GPU Host)
- **Tailscale / WireGuard:** Recommended when the GPU box and main Kotoba server aren't on the same LAN. Bind the TTS sidecar to the Tailscale IP (`--host 100.x.y.z`) instead of `0.0.0.0` if the machine is internet-facing.
- **Docker Compose:** When running the main Kotoba server in Docker (`docker-compose.yml`), pass `KOTOBA_TTS_BACKEND` and `KOTOBA_TTS_URL` in `.env` or `environment:`—no GPU is required on the main Kotoba container.
