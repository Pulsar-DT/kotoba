<p align="center">
  <img src="docs/hero-banner.jpg" alt="Kotoba — Open-Source Multi-Language AI Speech Tutor" width="100%" />
</p>

<p align="center">
  <a href="https://github.com/Pulsar-DT/kotoba/actions/workflows/ci.yml"><img src="https://github.com/Pulsar-DT/kotoba/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="https://github.com/Pulsar-DT/kotoba/releases"><img src="https://img.shields.io/github/v/release/Pulsar-DT/kotoba?include_prereleases&label=release" alt="Release" /></a>
  <a href="https://github.com/Pulsar-DT/kotoba/pkgs/container/kotoba-server"><img src="https://img.shields.io/badge/ghcr.io-kotoba--server%20%7C%20kotoba--voice-2ea44f?logo=docker&logoColor=white" alt="GHCR" /></a>
  <img src="https://img.shields.io/badge/languages-12%20Tier--1%20Packs-blueviolet" alt="12 Tier-1 Language Packs" />
  <img src="https://img.shields.io/badge/clients-GPUI%20Linux%20%7C%20Android%20Dioxus-orange?logo=rust&logoColor=white" alt="Rust Clients" />
  <img src="https://img.shields.io/badge/license-GPL--3.0--or--later-blue" alt="License" />
</p>

<p align="center">
  <strong>Kotoba (言葉)</strong> is an open-source, self-hostable AI language & pronunciation tutor with native Rust clients for <strong>Linux desktop / Denial phones (GPUI)</strong> and <strong>Android (Dioxus Mobile)</strong>.<br/>
  Part of the <a href="https://github.com/Pulsar-DT"><strong>Pulsar-DT</strong></a> organization.
</p>

---

## Why Kotoba?

Most language apps lock you into cloud subscriptions, isolated flashcards, or generic chatbots that can't actually hear how you pronounce sounds. Kotoba pairs a **native OpenAI tool-calling tutor** (local `llama.cpp`, Ollama, OpenRouter, or OpenAI) with **acoustic pronunciation & pitch-contour analysis**, **4-mode FSRS-4.5 spaced repetition**, **two-tier offline dictionaries (common + full SQLite FTS5)**, **declarative multi-language packs**, and **multi-user internet auth with per-user SQLite isolation**—so you can self-host one server for yourself, friends, or a classroom and sync seamlessly across Linux Desktop, Denial Phone, and Android.

---

## Screenshots

| Desktop — Today's Plan & Chat | Desktop — Pronunciation & Pitch Contour | Desktop — 4-Mode SRS & Dual Dictionaries |
| :---: | :---: | :---: |
| ![](docs/screens/desktop-welcome.png) | ![](docs/screens/desktop-practice.png) | ![](docs/screens/desktop-vocab.png) |

| Denial Phone — Today's Plan | Denial Phone — Scenarios | Denial Phone — Progress, Units & Script |
| :---: | :---: | :---: |
| ![](docs/screens/phone-welcome.png) | ![](docs/screens/phone-scenarios.png) | ![](docs/screens/phone-progress.png) |

| Android — Chat & Tap-to-Lookup | Android — Practice & Pitch Shadowing | Android — 4-Mode SRS & Dual Dicts | Android — Progress, Units & Script |
| :---: | :---: | :---: | :---: |
| ![](docs/screens/android-chat.png) | ![](docs/screens/android-practice.png) | ![](docs/screens/android-vocab.png) | ![](docs/screens/android-progress.png) |

---

## Core Capabilities & Practice Modes

| Area | What You Do | Built-In SLA, Acoustic & AI Capabilities |
| :--- | :--- | :--- |
| **Daily Plan & Onboarding** | 10-minute guided daily loop + streak tracking | First-run onboarding wizard, **Today's 10-Min Session** card (due reviews, weak-sound drill, tutor session), daily XP/streaks, and **Guided Unit Path** (6 sequential units per pack) |
| **Chat & Roleplay** | Free talk or structured roleplays (90+ scenarios) with SSE streaming | **Coach \| Flow** toggle, auto-play + `0.75×` slow replay, hands-free mic auto-send, **Tap-Any-Word Inline Lookup** (IPA, gloss, **Hear**, **+ Deck** with source sentence), **Post-Roleplay Debrief** & searchable **Mistake Notebook** |
| **Pronunciation & Pitch Shadowing** | Drill sentences, minimal pairs, and shadow native cadence | Pluggable `wav2vec2` or `prosodic_ipa` phoneme-confidence backend; **Phoneme Confidence Heatmap** + **Mora/Duration Timing Bars**; **Top Weak Sounds** tracker; **F0 Pitch-Contour Shadowing** overlay (`ref` vs. `user` semitone curve); **HVPT Listen-and-Pick Quiz** |
| **Immersion Reading & Subtitles** | Paste articles, mine `.srt`/`.vtt` subtitles, or read generated stories | **Persistent Immersion Library** with `% Known` coverage analysis, **`.srt`/`.vtt` `i+1` Subtitle Miner** (surfaces 1-unknown-word lines for 1-click sentence mining), **`i+1` Graded Story Generator**, and 120s Reading Aloud fluency check |
| **Vocab (4-Mode FSRS-4.5 & Anki)** | Context-rich sentence cards + offline review queue | **4 Study Modes** (**Recognition**, **Cloze**, **Listening**, **Speaking**), **Anki `.apkg` / CSV Import & Export**, **Offline SRS Cache & Queued Sync**, and **Two-Tier Dictionaries** (fast bundled 3.5k common-word pack + optional on-demand full SQLite FTS5 JMdict/CC-CEDICT/Kaikki dictionaries with deconjugation & `Both \| Common \| Full` scope toggle) |
| **Script, Grammar & Writing** | Master non-Latin scripts, grammar checkpoints, and output | **Script / Alphabet Trainer & Quiz** (Hiragana/Katakana, Hangul, Cyrillic, Arabic connected forms, Devanagari, Pinyin tones), **Grammar Milestones** tracker, **Writing / Journal Coach** with native rewrites, and **Live Interpreter** (`L1↔L2`) |
| **Multi-User Auth & Sync** | Self-host publicly over the internet | Salted `scrypt` username/password accounts, **Signup Control** (`open \| invite \| closed`) + admin invite codes, admin-gated LLM/TTS/dictionary controls, **per-user SQLite DB isolation**, and 1-click `.zip` Backup/Restore |

---

## 12 Tier-1 Language Packs

Every language is a declarative, $O(N)$ pack under `packs/<lang>/` (with optional L1→L2 interference overlays under `packs/pairs/`). All 12 packs ship with **1,000 real-corpus `wordfreq` Zipf-ranked vocabulary entries** (12,000 total) and a **3,500-entry offline common-word dictionary** (`dictionary.json.gz`, 42,000 total entries across 12 packs in 1.38 MB gzipped)—plus optional **on-demand full SQLite FTS5 dictionaries** (`data/dictionaries/<lang>.sqlite`: full JMdict ~210k, CC-CEDICT ~124k, Kaikki/Wiktionary 50k–200k+ with inflected forms):

| Code | Language | Script | Proficiency Tiers | Common Freq / Dict | Full SQLite Source | Pair Overlays |
| :---: | :--- | :--- | :--- | :---: | :--- | :--- |
| `ja` | 日本語 (Japanese) | Kanji / Kana | `N5`–`N1` | 1,000 / 3,500 | JMdict (~210k) | `en-ja`, `ja-en` |
| `en` | English | Latin | `A1`–`C2` | 1,000 / 3,500 | Webster / Kaikki | `ja-en` |
| `es` | Español (Spanish) | Latin | `A1`–`C2` | 1,000 / 3,500 | Kaikki + forms | `en-es` |
| `fr` | Français (French) | Latin | `A1`–`C2` | 1,000 / 3,500 | Kaikki + forms | `en-fr` |
| `it` | Italiano (Italian) | Latin | `A1`–`C2` | 1,000 / 3,500 | Kaikki + forms | `en-it` |
| `pt` | Português (Portuguese) | Latin | `A1`–`C2` | 1,000 / 3,500 | Kaikki + forms | `en-pt` |
| `zh` | 中文 (Mandarin) | Hanzi + Pinyin | `HSK1`–`HSK6` | 1,000 / 3,500 | CC-CEDICT (~124k) | `en-zh` |
| `ko` | 한국어 (Korean) | Hangul | `TOPIK1`–`TOPIK6` | 1,000 / 3,500 | Kaikki + forms | `en-ko` |
| `de` | Deutsch (German) | Latin | `A1`–`C2` | 1,000 / 3,500 | Kaikki + forms | `en-de` |
| `hi` | हिन्दी (Hindi) | Devanagari | `A1`–`C2` | 1,000 / 3,500 | Kaikki + forms | `en-hi` |
| `ru` | Русский (Russian) | Cyrillic | `A1`–`C2` | 1,000 / 3,500 | Kaikki + forms | `en-ru` |
| `ar` | العربية (Arabic) | Arabic (RTL) | `A1`–`C2` | 1,000 / 3,500 | Kaikki + forms | `en-ar` |

---

## Architecture

```mermaid
flowchart LR
    subgraph Clients["Rust Monorepo Clients"]
        Core["kotoba-client\nShared HTTP API · Models · Actions"]
        GPUI["app/ (kotoba-gpui)\nLinux Desktop & Denial Phone"]
        Android["android/ (kotoba-android)\nDioxus Mobile · WebView · cpal"]
        GPUI --> Core
        Android --> Core
    end

    subgraph Server["server/ (FastAPI :18472)"]
        API["REST + SSE API · Multi-User Auth (scrypt + Invites)"]
        Tools["Native OpenAI Multi-Turn Tool Loop"]
        DB["Per-User SQLite (data/users/*.db)\nFSRS · Library · Mistakes · Phoneme Stats · Streaks"]
        Packs["12 Packs + Dual Dictionaries\nBundled 42k Common + On-Demand Full SQLite FTS5"]
        Speech["Whisper ASR · wav2vec2 / prosodic_ipa · F0 Prosody · TTS"]
        API --> Tools --> DB
        Tools --> Packs
        API --> Speech
    end

    LLM["BYO-LLM (OpenAI-compatible)\nllama.cpp · Ollama · OpenRouter · OpenAI"]
    Voice["kotoba-voice (:18473)\nStandalone/Sidecar TTS\nCUDA · ROCm · Metal · CPU"]

    Core -- "HTTP/JSON (LAN / Tailscale)" --> API
    Tools -- "Native tools / tool_calls" --> LLM
    Speech -. "Optional remote TTS" .-> Voice
```

---

## Pluggable TTS & Hardware Support

Kotoba enforces TTS-to-language compatibility, remembers your preferred TTS engine per language, and ships a standalone/sidecar **`kotoba-voice`** OpenAI-compatible server (`server/voice_server.py`, `Dockerfile.voice`) so heavy neural TTS models can run on a separate GPU host:

| Backend | Languages | Hardware Acceleration | Notes |
| :--- | :--- | :--- | :--- |
| `kokoro` | `ja`, `en`, `es`, `fr`, `it`, `pt`, `zh`, `hi` | CPU / CUDA / ROCm / Metal | Fast, lightweight default (in-process or `kotoba-voice`) |
| `qwen3_tts` | `ja`, `en`, `es`, `fr`, `it`, `pt`, `zh`, `ko`, `de`, `ru` | CUDA / ROCm / Metal | High-expressiveness multilingual neural TTS |
| `cosyvoice` | `ja`, `en`, `zh`, `ko` | CUDA / ROCm / Metal | Strong East Asian prosody & cloning |
| `chatterbox` | 12 Tier-1 languages (incl. `ar`, `hi`, `de`, `ru`) | CUDA / ROCm / Metal | Broad multilingual coverage |
| `piper` | All 12 Tier-1 languages | CPU | Ultra-fast offline ONNX fallback |
| `openai_compat` | Any | Remote (`kotoba-voice` / OpenAI / Speaches) | Connects main server to any OpenAI `/v1/audio/speech` host |

See [docs/tts-backends.md](docs/tts-backends.md) for full setup instructions.

---

## Quickstarts

### 1. Docker Compose (Recommended)

Run the main server with BYO-LLM (OpenRouter, OpenAI, Ollama, or `--profile local-llm`) and an optional `kotoba-voice` sidecar (`--profile voice`, `--profile voice-gpu`, or `--profile voice-amd`):

```sh
KOTOBA_LLM_API_KEY=sk-... \
KOTOBA_TTS_BACKEND=openai_compat \
KOTOBA_TTS_URL=http://kotoba-voice-gpu:18473/v1 \
  docker compose --profile voice-gpu up -d --build
```

Or run `kotoba-voice` standalone on a GPU box (NVIDIA CUDA, AMD ROCm, CPU) or natively on Apple Silicon (Metal/MPS):

```sh
# NVIDIA CUDA / AMD ROCm / CPU standalone container:
VOICE_BACKEND=qwen3_tts VOICE_EXTRA=qwen3_tts VOICE_API_KEY=my-secret \
  docker compose -f docker-compose.voice.yml --profile gpu up -d --build
# (use --profile gpu-amd for AMD ROCm, or omit --profile for CPU)

# macOS Apple Silicon (Metal / MPS):
VOICE_BACKEND=qwen3_tts VOICE_DEVICE=mps VOICE_API_KEY=my-secret \
  ./scripts/run-voice-native.sh
```

### 2. Local Server

```sh
scripts/run_server.sh          # FastAPI on :18472; auto-starts local llama-server & whisper-server if needed
```

Override defaults for BYO-LLM, multi-user internet hosting, or the `prosodic_ipa` pronunciation backend:

```sh
KOTOBA_SPAWN_LLM=0 \
KOTOBA_LLM_URL=https://api.openai.com/v1 \
KOTOBA_LLM_MODEL_NAME=gpt-4o-mini \
KOTOBA_LLM_API_KEY=sk-... \
KOTOBA_PRON_BACKEND=prosodic_ipa \
KOTOBA_SIGNUP_MODE=invite \
KOTOBA_ADMIN_USER=admin \
KOTOBA_ADMIN_PASSWORD=choose-a-strong-password \
scripts/run_server.sh
```

> **Multi-User Mode:** When no users are registered, Kotoba runs in single-user local mode (`data/kotoba.db`). Once the first user registers (automatically granted **Admin**) or `KOTOBA_ADMIN_USER` is set, Kotoba switches to multi-user mode with per-user SQLite DBs (`data/users/<id>.db`), signup control (`open`, `invite`, or `closed`), and admin-only server LLM/TTS/dictionary configuration.

A systemd user service is included at [packaging/kotoba.service](packaging/kotoba.service).

### 3. GPUI Desktop / Denial Phone Client

Requires a sibling checkout of Denial's patched GPUI fork at `../gpui-ashare` (`git clone https://github.com/denialwm/gpui ../gpui-ashare`):

```sh
cargo run --release -p kotoba-gpui
```

Settings live in `~/.config/kotoba/settings.json` (or override `server_url` directly in the Settings modal).

### 4. Android Client (Dioxus Mobile)

Download the pre-built APK from [GitHub Releases](https://github.com/Pulsar-DT/kotoba/releases), or build locally with `dx` (`cargo install dioxus-cli`), `ANDROID_HOME`, and `ANDROID_NDK_HOME`:

```sh
ANDROID_HOME="$HOME/Android/Sdk" \
ANDROID_NDK_HOME="$HOME/Android/Sdk/ndk/<version>" \
./scripts/build-android.sh
```

### 5. Language Pack Corpus & Full SQLite Dictionary Builders

Rebuild real-corpus `frequency_vocab.json` (1,000/pack) + common-word `dictionary.json.gz` (3,500/pack), install optional full SQLite FTS5 dictionaries (`data/dictionaries/<lang>.sqlite`), and validate all 24 pack/overlay targets:

```sh
python scripts/build_rich_dictionaries.py
python scripts/build_full_dictionary.py ja es fr   # or --all / --status (also 1-click in UI)
python scripts/validate_pack.py
```

### 6. Synthetic Tool-Calling Dataset Generation

Generate OpenAI chat-template JSONL trajectories across all 5 modes (`chat`, `pronunciation`, `reading`, `translation`, `vocab_review`) executed against a real temporary `KotobaDB`, `JapaneseDictionary`, and `ToolExecutor`:

```sh
# Offline dry-run smoke test (zero API calls):
python train/gen_tool_data.py --dry-run --count 10 --out /tmp/kotoba_tool_dryrun.jsonl

# Live teacher generation against an OpenAI-compatible endpoint:
OPENAI_API_KEY=... python train/gen_tool_data.py \
  --base-url https://api.openai.com/v1 \
  --model gpt-4o-mini \
  --count 200 --concurrency 8 --out data/gen/tool_trajectories.jsonl
```

---

## Documentation & Key API Routes

- **[Tool-Calling Specification](docs/tool-calling-spec.md)** — native OpenAI `tools`/`tool_calls` contract, mode-scoped tool catalog, error taxonomy, and `[Learner Context]` injection.
- **[TTS Backends Guide](docs/tts-backends.md)** — `kotoba-voice` sidecar/standalone setup across CUDA, ROCm, Metal, and CPU.
- **[SLA Research & OSS Roadmap](docs/sla-research-roadmap.md)** — research basis behind FSRS-4.5, HVPT, Flow/Debrief, TBLT, Cloze, and Shadowing.

**Core Endpoints (`server/main.py`):**
- **Auth & Admin:** `GET /api/auth/status`, `POST /api/auth/{register,login,logout,change-password}`, `GET/PUT /api/auth/admin/signup-mode`, `GET/POST/DELETE /api/auth/invites`, `GET/PUT /api/auth/users`
- **Config, Packs & Dual Dictionaries:** `GET /health`, `GET /api/config`, `GET /api/packs`, `GET /api/dictionaries`, `POST/DELETE /api/dictionaries/{lang}/install`, `GET /api/dictionary/lookup?scope=both|common|full`, `GET/PUT /api/config/{llm,tts}`
- **Daily Plan, Chat & Streaming:** `GET /api/daily-plan`, `POST /api/onboarding/complete`, `GET/POST /api/sessions`, `POST /api/sessions/{id}/debrief`, `POST /api/chat`, `POST /api/chat/stream` (SSE), `POST /api/speech/chat`, `POST /api/tokenize`
- **Practice, Prosody & Immersion:** `POST /api/pronounce`, `GET /api/phonemes/weak`, `POST /api/shadowing/compare`, `POST /api/practice/{hvpt/quiz,cloze,shadow}`, `GET/POST /api/library`, `POST /api/library/generate-story`, `POST /api/immersion/analyze`, `POST /api/subtitles/mine`
- **Vocab, Anki, Curriculum & Backup:** `GET/POST /api/vocab`, `GET /api/srs/queue?mode=recognition|cloze|listening|speaking`, `POST /api/vocab/import{,/anki}`, `GET /api/vocab/export`, `GET /api/curriculum/units`, `GET /api/script/{deck,quiz}`, `POST /api/script/answer`, `GET/POST /api/mistakes`, `GET/POST /api/journal`, `GET /api/backup/export`, `POST /api/backup/restore`

---

<details>
<summary><strong>Local 2B Model Fine-Tuning & Evaluation Notes</strong></summary>

Kotoba includes training scripts for a compact local Japanese tutor GGUF (`kotoba-2b-q4_k_m.gguf`) fine-tuned from `huihui-ai/Huihui-Qwen3.5-2B-abliterated` (LoRA r=16, α=32, 16.8M trainable params, 2,744 raw examples across roleplays, grammar corrections, curated explanations, pronunciation reports, and self-instruct Japanese).

```sh
source .venv/bin/activate
python train/build_dataset.py
python train/tokenize_data.py --max-len 864
python train/train_lora.py --epochs 1 --lr 1.5e-4 --grad-accum 16 --save-every 100 --eval-every 50 --merged models/kotoba-merged
scripts/export_gguf.sh models/kotoba-merged
```

| Model | JSON valid | Schema complete | Correction accuracy | False positives on correct | Avg chars (10 open probes) |
| --- | :---: | :---: | :---: | :---: | :---: |
| Base Qwen3.5-2B | 0.990 | 0.865 | 0.028 | 1 | 94 |
| Step 50 (early) | 0.969 | 0.938 | 0.389 | 2 | 390 |
| Final (156 steps, Q4_K_M) | 1.000 | 0.990 | 0.500 | 2 | 522 |

Training completed 156/156 steps in 60.1 min on an RX 6900 XT (7.2 GB peak VRAM; eval loss 0.5258 → 0.4629). For multi-language native tool calling, larger local models (e.g., Gemma 4 26B A4B GGUF) or cloud OpenAI-compatible models are recommended.

</details>

<details>
<summary><strong>Repository Layout</strong></summary>

```text
kotoba/
  .github/workflows/         CI (`ci.yml`) and tag-triggered release (`release.yml`)
  app/                       GPUI desktop & Denial Linux phone client (`kotoba-gpui`)
  android/                   Dioxus Mobile Android client (`kotoba-android`)
  kotoba-client/             Shared renderer-agnostic Rust client crate
  vendor/                    Vendored `denial-look` and `denial-look-gpui` crates
  server/                    FastAPI backend, tools, SQLite DB, FSRS-4.5, dict, ASR, TTS, pron, voice_server
  packs/                     12 Tier-1 language packs + `pairs/` L1→L2 overlays
  scripts/                   run_server.sh, run-voice-native.sh, build-android.sh, build_pack_vocab.py, validate_pack.py
  docker-compose.yml         Main server + local-llm + voice sidecar profiles
  docker-compose.voice.yml   Standalone `kotoba-voice` hoster (CPU / CUDA / ROCm)
  train/                     Dataset builders, tool-calling trajectory generator (`gen_tool_data.py`), LoRA trainer, eval
  docs/                      Tool-calling spec, TTS guide, SLA research roadmap, hero banner & screenshots
  tests/                     Backend, FSRS, SLA, pack, and dataset generator test suite
```

</details>

## Licenses & Credits

- **Kotoba app & backend**: GPL-3.0-or-later
- **Base & datasets**: `Qwen/Qwen3.5-2B` (Apache-2.0), `wordfreq` (Apache-2.0 / CC-BY-SA-4.0), JMdict (CC-BY-SA-4.0), `huytd189/japanese-grammar-correction` (BSD-3-Clause-Clear), `CausalLM/GPT-4-Self-Instruct-Japanese` (CC-BY-4.0)
- **Speech & UI**: `whisper.cpp` & Whisper large-v3-turbo (MIT), Kokoro-82M (Apache-2.0), `vumichien/wav2vec2-large-xlsr-japanese-hiragana` (Apache-2.0), `denialwm/gpui` & Denial look libraries (GPL-3.0-or-later), Dioxus (MIT/Apache-2.0)
