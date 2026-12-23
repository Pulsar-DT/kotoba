# Kotoba — Multi-Language AI Tutor

Part of the **Pulsar-DT** organization: <https://github.com/Pulsar-DT/kotoba>.

Kotoba is an AI language tutor with a FastAPI speech/tool-calling backend and native Rust clients for Linux desktop/phone (GPUI) and Android (Dioxus Mobile). Japanese is the flagship language with mora-level acoustic analysis and offline JMdict lookup, alongside **12 validated Tier-1 language packs** (`ja`, `en`, `es`, `fr`, `it`, `pt`, `zh`, `ko`, `de`, `hi`, `ru`, `ar`) and **12 pair overlays** under `packs/pairs/` with **multi-pair isolation** so you can study multiple source/target language pairs at once without mixing vocab, weak spots, or notes.

| Welcome | Roleplay corrections | Pronunciation coaching |
| --- | --- | --- |
| ![](docs/screens/desktop-welcome.png) | ![](docs/screens/desktop-roleplay-chat.png) | ![](docs/screens/desktop-pron-result.png) |

| Phone: welcome | Phone: roleplay picker | Phone: live roleplay |
| --- | --- | --- |
| ![](docs/screens/phone-welcome.png) | ![](docs/screens/phone-scenarios.png) | ![](docs/screens/phone-roleplay.png) |

## Core Features

- **Native OpenAI tool calling + BYO-LLM**: Runs an agent loop (up to 5 rounds) using native OpenAI `tools` / `tool_calls` scoped to the active mode (no JSON-in-content fallback). Point it at local `llama.cpp`, Ollama, OpenRouter, or OpenAI via env vars or `PUT /api/config/llm`. See [Tool-Calling Spec](docs/tool-calling-spec.md).
- **Living per-pair tutor notes**: The tutor and learner maintain persistent, pair-isolated notes (`save_pair_note` / `delete_pair_note`) in SQLite alongside tracked error patterns and proficiency tiers.
- **Practice modes**:
  - **Chat & Roleplays**: 90 structured roleplay scenarios or free talk, returning in-character replies, translations, structured corrections, and tips.
  - **Pronunciation**: Pluggable analyzer selected by `KOTOBA_PRON_BACKEND=wav2vec2|prosodic_ipa` (`wav2vec2` for Japanese mora/CTC forced alignment + acoustic checks, with automatic word-level transcript fallback via `server/pronunciation_transcript.py` for non-Japanese languages; `prosodic_ipa` for multi-language phoneme/prosody feedback).
  - **Reading Aloud (120s)**: Tutor-generated level-appropriate passages with up to 120-second audio capture (`MAX_AUDIO_SECONDS = 120`), segment highlighting, and fluency feedback.
  - **Bidirectional Live Translator (Sight & Listening Interpreter)**: `en_to_ja` / `ja_to_en` (and pair-adapted) prompts in sight or listening-only mode, graded on accuracy and naturalness (`0–100`) with missing-nuance feedback.
  - **Vocab SM-2 SRS + offline JMdict**: Spaced-repetition deck with implicit review grading during chat/drills and offline JMdict + `pykakasi` enrichment for Japanese.
- **Pluggable TTS with language enforcement**: Supports `kokoro`, `qwen3_tts`, `cosyvoice`, `chatterbox`, `piper`, and `openai_compat`, enforcing compatibility between the active backend and target language (`GET/PUT /api/config/tts`). Includes the standalone/sidecar `kotoba-voice` server (`server/voice_server.py`, `Dockerfile.voice`) for **NVIDIA CUDA**, **AMD ROCm**, **Apple Silicon Metal** (`scripts/run-voice-native.sh`), or **CPU**. See [TTS Backends Guide](docs/tts-backends.md).

## Architecture & Clients

```
┌───────────────────────────────┐        HTTP/JSON        ┌───────────────────────────────────────────────┐
│ Rust Clients                  │  ───────────────────▶   │ server/ (FastAPI :8765 + SQLite data/kotoba.db)│
│  • app/ (GPUI desktop/Denial) │  ◀───────────────────   │  • LLM: llama.cpp / Ollama / OpenRouter / OpenAI│
│  • android/ (Dioxus Mobile)   │   JSON + WAV (base64)   │  • ASR: whisper.cpp (:8178)                   │
│  shared crate: kotoba-client/ │                         │  • Pron: wav2vec2 | prosodic_ipa              │
└───────────────────────────────┘                         │  • TTS: in-process Kokoro or kotoba-voice     │
                                                          └───────────────────────────────────────────────┘
```

- **`server/`**: FastAPI backend (`server/main.py`) backed by SQLite (`data/kotoba.db`, overridable via `KOTOBA_DB_PATH`), declarative language packs (`server/packs.py`), tool executor (`server/tools.py`), SM-2 SRS (`server/srs.py`), offline dictionary (`server/dictionary.py`), ASR (`server/asr.py`), pronunciation backends (`server/pron_backend.py`, `server/pronunciation.py`), TTS (`server/tts.py`), and `server/voice_server.py`.
- **`kotoba-client/`**: Shared, renderer-agnostic Rust HTTP/API client and state/model definitions consumed by both UI shells.
- **`app/`**: GPUI desktop and Denial Linux/Wayland phone shell (`kotoba-gpui`) using vendored `denial-look` and `denial-look-gpui`. Expects a sibling checkout of Denial's patched GPUI fork at `../gpui-ashare` (see [Cargo.toml](Cargo.toml)).
- **`android/`**: Pure-Rust Dioxus Mobile Android client (`kotoba-android`) built via `scripts/build-android.sh`.

## Quickstarts

### 1. Local Server

```sh
scripts/run_server.sh          # FastAPI on :8765; auto-starts local llama-server (:8088) & whisper-server if needed
```

Override defaults for BYO-LLM or pronunciation backend as needed:

```sh
KOTOBA_SPAWN_LLM=0 \
KOTOBA_LLM_URL=https://api.openai.com/v1 \
KOTOBA_LLM_MODEL_NAME=gpt-4o-mini \
KOTOBA_LLM_API_KEY=sk-... \
KOTOBA_PRON_BACKEND=prosodic_ipa \
scripts/run_server.sh
```

A systemd user unit is available in `packaging/kotoba.service`.

### 2. Docker Compose (`docker-compose.yml` & `docker-compose.voice.yml`)

Run the main server (CPU, `--profile gpu` for NVIDIA, `--profile gpu-amd` for ROCm), optionally with local `llama-server` (`--profile local-llm`) and a `kotoba-voice` sidecar (`--profile voice`, `--profile voice-gpu`, or `--profile voice-amd`):

```sh
# Main server + NVIDIA GPU voice sidecar:
KOTOBA_LLM_API_KEY=sk-... \
KOTOBA_TTS_BACKEND=openai_compat \
KOTOBA_TTS_URL=http://kotoba-voice-gpu:8880/v1 \
  docker compose --profile voice-gpu up -d --build
```

Or run `kotoba-voice` standalone on another machine via `docker-compose.voice.yml` (or natively on macOS Apple Silicon for Metal/MPS):

```sh
# NVIDIA CUDA / AMD ROCm / CPU standalone voice container:
VOICE_BACKEND=qwen3_tts VOICE_EXTRA=qwen3_tts VOICE_API_KEY=my-secret \
  docker compose -f docker-compose.voice.yml --profile gpu up -d --build
# (use --profile gpu-amd for AMD ROCm, or omit --profile for CPU Kokoro/Piper)

# Apple Silicon (Metal / MPS):
VOICE_BACKEND=qwen3_tts VOICE_DEVICE=mps VOICE_API_KEY=my-secret \
  ./scripts/run-voice-native.sh
```

### 3. GPUI Desktop / Denial Phone App

```sh
cargo run --release -p kotoba-gpui
```

To build/install on a Denial phone (aarch64 Linux/Wayland) or push a binary over SSH:

```sh
# On the phone (with ../gpui-ashare present):
cargo build --release -p kotoba-gpui
sudo install -Dm755 target/release/kotoba-gpui /usr/lib/kotoba-gpui/kotoba-gpui
sudo install -Dm644 app/packaging/io.github.coffeecode3d.Kotoba.desktop /usr/share/applications/
sudo install -Dm644 app/packaging/io.github.coffeecode3d.Kotoba.png /usr/share/icons/hicolor/512x512/apps/

# Or from desktop:
scripts/install_phone.sh /path/to/kotoba-gpui-aarch64 root@<phone>
```

Settings live in `~/.config/kotoba/settings.json` (set `"server_url": "http://<host-ip>:8765"`, or forward `127.0.0.1:8765` over SSH).

### 4. Android Client

Requires `dx` (`cargo install dioxus-cli`), `ANDROID_HOME`, and `ANDROID_NDK_HOME`:

```sh
ANDROID_HOME="$HOME/Android/Sdk" \
ANDROID_NDK_HOME="$HOME/Android/Sdk/ndk/<version>" \
./scripts/build-android.sh
```

### 5. Language Pack Corpus Builder & Validation

Rebuild real-corpus frequency-ranked `frequency_vocab.json` across all 12 packs (using `wordfreq`, offline JMdict + `pykakasi` for Japanese, and `pypinyin` for Mandarin while preserving curated starter cards) and validate all 24 pack/overlay targets:

```sh
python scripts/build_pack_vocab.py --limit 300
python scripts/validate_pack.py
```

### 6. Synthetic Tool-Calling Dataset Generation

Generate OpenAI chat-template JSONL trajectories across all 5 modes (`chat`, `pronunciation`, `reading`, `translation`, `vocab_review`) executed against a real temporary `KotobaDB`, `JapaneseDictionary`, and `ToolExecutor`:

```sh
# Offline smoke test (deterministic mock teacher, zero API calls):
python train/gen_tool_data.py --dry-run --count 10 --out /tmp/kotoba_tool_dryrun.jsonl

# Live teacher generation against an OpenAI-compatible endpoint:
OPENAI_API_KEY=... python train/gen_tool_data.py \
  --base-url https://api.openai.com/v1 \
  --model gpt-4o-mini \
  --count 200 --concurrency 8 --out data/gen/tool_trajectories.jsonl
```

## Documentation & Key Endpoints

- **Specs & Guides**:
  - [Tool-Calling Specification](docs/tool-calling-spec.md) — native OpenAI `tools`/`tool_calls` contract, mode-scoped tool catalog, error taxonomy, and `[Learner Context]` injection.
  - [TTS Backends Guide](docs/tts-backends.md) — `kotoba-voice` sidecar/standalone setup and backend configuration (`kokoro`, `qwen3_tts`, `cosyvoice`, `chatterbox`, `piper`, `openai_compat`).
- **Core API Routes** (`server/main.py`):
  - Health & Config: `GET /health`, `GET /api/config`, `GET /api/packs`, `GET /api/packs/{code}/minimal-pairs`, `GET /api/packs/{code}/vocab`, `GET/PUT /api/config/llm`, `GET/PUT /api/config/tts`
  - Sessions & Chat: `GET/POST /api/sessions`, `POST /api/chat`, `POST /api/correct`, `POST /api/speech/chat`
  - Pronunciation & Reading: `POST /api/pronounce`, `POST /api/reading/generate`, `POST /api/reading/evaluate`, `POST /api/transcribe`
  - Live Translator: `POST /api/translate/generate`, `POST /api/translate/evaluate`
  - Vocab, Dictionary & Progress: `GET/POST /api/vocab`, `GET /api/vocab/due`, `POST /api/vocab/review`, `POST /api/vocab/drill`, `GET /api/dictionary/lookup`, `GET /api/progress`, `POST /api/progress/pair`, `GET/POST /api/progress/notes`, `DELETE /api/progress/notes/{note_id}`, `POST /api/tts`

## Speech & Pronunciation Details

- **ASR**: Whisper (`large-v3-turbo` q5_0 by default) via local `whisper.cpp` server (`:8178`), supporting language-specific transcription configured per pack.
- **Japanese `wav2vec2` backend (`server/pronunciation.py`)**:
  1. Runs `vumichien/wav2vec2-large-xlsr-japanese-hiragana` (CTC, 86-token hiragana vocabulary) on the audio.
  2. Derives target reading via `pykakasi` and splits into mora (`きょ`, `っ`, `ん`, `ー`, …).
  3. Combines Levenshtein transcript alignment, CTC Viterbi forced alignment, and 10 ms RMS acoustic checks (small `っ` silent closure, long-vowel duration, rhythm CV, speech rate) into a structured analyzer report passed to the coach LLM.
- **Multilingual `prosodic_ipa` backend (`server/pron_backend.py`)**: Provides cross-language phoneme/prosody alignment for non-Japanese packs when `KOTOBA_PRON_BACKEND=prosodic_ipa`.

## Local 2B Model Training & Evaluation

Kotoba also includes training scripts for a compact local Japanese tutor GGUF (`kotoba-2b-q4_k_m.gguf`) fine-tuned from `huihui-ai/Huihui-Qwen3.5-2B-abliterated`:

| | |
| --- | --- |
| Base | `huihui-ai/Huihui-Qwen3.5-2B-abliterated` (Apache-2.0) |
| Adapter | LoRA r=16, α=32, dropout 0.05, attention + MLP + gated-delta-net projections (16.8M trainable, 0.89%) |
| Precision | bf16 base, AdamW, cosine LR 1.5e-4, grad checkpointing, batch 1 × grad accumulation 16, max len 864 |
| Merged export | `models/kotoba-merged` → f16 GGUF → `Q4_K_M` (1.3 GB) / `Q8_0` |

### Training data (`train/build_dataset.py`)

2,744 raw examples (2,588 train / 156 grouped eval in `data/eval.jsonl`; 2,497 train / 155 eval kept at max length 864):

- `dialogue` (320 / 40): 90 synthetic roleplays × 4 turns with rule-injected learner errors
- `correction_gold` (1,936 / 100): `huytd189/japanese-grammar-correction` (BSD-3-Clause-Clear)
- `meta` (54 / 4): 58 hand-written explanations from `data/curated_meta.json`
- `pron` (26 / 4): 30 analyzer-report → coaching examples (`KOTOBA_PRON_TEMPLATES=1` adds deterministic templates via `train/gen_pron_templates.py`)
- `general_ja` (252 / 8): `CausalLM/GPT-4-Self-Instruct-Japanese` (CC-BY-4.0)

```sh
source .venv/bin/activate
python train/build_dataset.py
python train/tokenize_data.py --max-len 864
python train/train_lora.py --epochs 1 --lr 1.5e-4 --grad-accum 16 --save-every 100 --eval-every 50 --merged models/kotoba-merged
scripts/export_gguf.sh models/kotoba-merged
```

### Evaluation (`train/eval_model.py --max-eval 40`)

| Model | JSON valid | Schema complete | Correction accuracy | False positives on correct | Avg chars (10 open probes) |
| --- | --- | --- | --- | --- | --- |
| Base Qwen3.5-2B | 0.990 | 0.865 | 0.028 | 1 | 94 |
| Step 50 (early) | 0.969 | 0.938 | 0.389 | 2 | 390 |
| Final (156 steps, Q4_K_M) | 1.000 | 0.990 | 0.500 | 2 | 522 |

Training completed 156/156 steps in 60.1 min on an RX 6900 XT (7.2 GB peak VRAM; eval loss 0.5258 → 0.4784 → 0.4629). The 2B model is fast for guided dialogue and formatting analyzer reports, though explanation-heavy tutoring and multi-language tool calling benefit from larger local models (e.g. Gemma 4 26B A4B GGUF with `KOTOBA_LLM_ARGS="--reasoning-budget 0"`) or cloud OpenAI-compatible models.

## Repository Layout

```
kotoba/
  app/                       GPUI desktop & Denial Linux phone client (`kotoba-gpui`)
  android/                   Dioxus Mobile Android client (`kotoba-android`)
  kotoba-client/             Shared renderer-agnostic Rust client crate
  vendor/                    Vendored `denial-look` and `denial-look-gpui` crates
  Cargo.toml                 Workspace for `kotoba-client` and `app` (GPUI from ../gpui-ashare)
  prompts.py                 Shared system prompt + mode prompt builders
  server/                    FastAPI backend, tool executor, SQLite DB, SRS, JMdict, ASR, TTS, pron, voice_server
  packs/                     12 Tier-1 language packs + `pairs/` overlays
  scripts/                   run_server.sh, run-voice-native.sh, build-android.sh, validate_pack.py, export_gguf.sh, install_phone.sh
  docker-compose.yml         Main server + local-llm + voice sidecar profiles
  docker-compose.voice.yml   Standalone `kotoba-voice` hoster (CPU / CUDA / ROCm)
  train/                     Dataset builders, tool-calling trajectory generator (`gen_tool_data.py`), LoRA trainer, eval
  data/                      SQLite DB (`kotoba.db`), scenarios, curated/generated datasets
  docs/                      `tool-calling-spec.md`, `tts-backends.md`, screenshots
  packaging/                 systemd unit and phone settings template
  tests/                     Backend and pack test suite
```

## Licenses & Credits

- **Kotoba app & backend**: GPL-3.0-or-later
- **Base & datasets**: `Qwen/Qwen3.5-2B` (Apache-2.0, `huihui-ai` base), `huytd189/japanese-grammar-correction` (BSD-3-Clause-Clear), `CausalLM/GPT-4-Self-Instruct-Japanese` (CC-BY-4.0)
- **Speech & UI**: `whisper.cpp` & Whisper large-v3-turbo (MIT), Kokoro-82M (Apache-2.0), `vumichien/wav2vec2-large-xlsr-japanese-hiragana` (Apache-2.0), `denialwm/gpui` & Denial look libraries (GPL-3.0-or-later), Dioxus (MIT/Apache-2.0)
