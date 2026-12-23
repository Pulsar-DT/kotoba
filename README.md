# Kotoba — a local language tutor

> Maintained under the **Pulsar-DT** organization: <https://github.com/Pulsar-DT/kotoba>

Kotoba keeps its name and branding while growing from a Japanese tutor into a local language-learning app: **one core fine-tuned tutor LLM + pluggable language packs**. The flagship **Japanese** pack is the fully polished experience; starter **Spanish** and **French** packs use the same app shell, backend and speech stack.

- **Practice conversations**: roleplay scenarios or free chat. The Japanese pack ships 90 scenarios (JLPT N5–N3); the starter Spanish and French packs ship 12 each (CEFR A1–B1). The tutor stays in character, replies in short natural target-language text, translates, and corrects you in a structured card.
- **Speak & correct**: Whisper transcribes what you said and the active pack picks the language and pronunciation engine. Japanese uses a wav2vec2 model that checks every mora plus acoustic small っ, long-vowel and rhythm checks; packs without an acoustic model compare the transcript against the target at word level and never invent acoustic scores. You get a score, concrete hints and an English coaching note.
- **Language packs**: each pack under `packs/<id>/` supplies the target language, proficiency levels, tutor prompt fragment, UI strings, speech/voice config, scenarios and phrases. Pick a pack in Settings; the core LLM and server stay language-agnostic.
- **Runs locally**: llama.cpp (Vulkan), whisper.cpp (Vulkan), Kokoro TTS and wav2vec2 all run on your own hardware. The phone talks to the desktop backend on the LAN or an SSH forward.

| Welcome | Roleplay corrections | Pronunciation coaching |
| --- | --- | --- |
| ![](docs/screens/desktop-welcome.png) | ![](docs/screens/desktop-roleplay-chat.png) | ![](docs/screens/desktop-pron-result.png) |

| Phone: welcome | Phone: roleplay picker | Phone: live roleplay |
| --- | --- | --- |
| ![](docs/screens/phone-welcome.png) | ![](docs/screens/phone-scenarios.png) | ![](docs/screens/phone-roleplay.png) |

## Architecture

```
┌────────────────────────────┐        HTTP/JSON        ┌──────────────────────────────────────────────┐
│ Kotoba GPUI app            │  ───────────────────▶   │ FastAPI backend  :8765                       │
│ (desktop + Denial phone)   │  ◀───────────────────   │  packs.py: selected language pack per request│
│ denial-look-gpui materials │   JSON + WAV(base64)    │  tutor    llama.cpp :8088  Kotoba-2B Q4_K_M  │
│ pw-record / pw-play        │                         │  ASR      whisper.cpp :8178 large-v3-turbo   │
└────────────────────────────┘                         │  pron     pack engine (ja mora / transcript) │
                                                       │  TTS      Kokoro-82M per-pack voices         │
                                                       └──────────────────────────────────────────────┘
```

Everything is local: no cloud APIs, no API keys. On the phone the app is a native Rust/GPUI binary using Denial's `denial-look` glass/island/chip toolkit. (GPUI here targets Linux/Wayland; "mobile" means Denial's Linux phones, not iOS/Android.)

## Quick start (desktop)

```sh
git clone https://github.com/Pulsar-DT/kotoba.git ~/kotoba
cd ~/kotoba
scripts/run_server.sh          # backend on :8765; starts llama-server + whisper-server if needed
```

Then run the app from this repository (a standalone Cargo workspace):

```sh
cd ~/kotoba
cargo run --release -p kotoba-gpui
```

The workspace expects a sibling checkout of Denial's patched GPUI fork at `../gpui-ashare` (see `Cargo.toml`); `denial-look` and `denial-look-gpui` are vendored under `vendor/`.

The backend spawns:

| Service | Default | Notes |
| --- | --- | --- |
| llama.cpp tutor | `127.0.0.1:8088` | `models/gguf/kotoba-2b-q4_k_m.gguf`, alias `kotoba`, 4k context, Vulkan |
| whisper.cpp ASR | `127.0.0.1:8178` | `models/whisper/ggml-large-v3-turbo-q5_0.bin`; language comes from the active pack per request |
| FastAPI | `0.0.0.0:8765` | serves the app and all endpoints; multilingual TTS via per-pack Kokoro voices |

A systemd user unit is in `packaging/kotoba.service`:

```sh
cp packaging/kotoba.service ~/.config/systemd/user/kotoba.service
systemctl --user daemon-reload
systemctl --user enable --now kotoba.service
```

## API

| Endpoint | Body | Returns |
| --- | --- | --- |
| `GET /health` | – | component status (LLM/ASR/TTS/pronunciation), `default_pack`, installed pack ids |
| `GET /api/packs` | – | installed language-pack summaries |
| `GET /api/config`, `GET /api/scenarios`, `GET /api/phrases` | `?pack=<id>` (optional, default `ja`) | pack UI/voices/levels, pack scenarios, speaking-drill phrases |
| `POST /api/chat` | `{messages, pack?, scenario?, speak, voice, temperature?}` | `{reply, translation, corrections[{you_said,better,why}], tip, reading, romaji, assistant_json, audio_wav_b64, audio_ms}` |
| `POST /api/correct` | `{text, pack?, level?, speak?, voice?}` | same teacher shape |
| `POST /api/tts` | `{text, pack?, voice?, speed?}` | `audio/wav` bytes |
| `POST /api/speech/chat` | `{audio_b64, messages, pack?, scenario?, speak, voice}` | transcript, ASR confidence, pronunciation report, teacher reply (with audio) |
| `POST /api/pronounce` | `{audio_b64, target, pack?, voice?}` | transcript, score, unit strip (Japanese mora or words), issues, fluency, coach reply |
| `POST /api/transcribe` | multipart `file` or raw audio, `pack?` | ASR + free-mode pronunciation report |

Every endpoint that takes a `pack` parameter falls back to `KOTOBA_DEFAULT_PACK` (default `ja`). Messages from the client are OpenAI-style roles. Assistant history should be the `assistant_json` string returned previously, so the model sees its own JSON format.

### The JSON contract

The model always replies with one compact object (enforced by a JSON response format at inference):

```json
{
  "reply": "はい、承りました。ホットコーヒーですね。サイズはどれにしますか？",
  "translation": "Yes, got it. Hot coffee, right? What size would you like?",
  "corrections": [],
  "tip": ""
}
```

- Conversation `reply` = in-character target language for the active pack; explanations/pronunciation coaching `reply` = English.
- `corrections` only contains real errors. `you_said == better` entries are rejected by both the data builder and server.
- `reading`/`romaji` are added by the server (pykakasi for the Japanese pack) for display and are not generated by the model; other packs return empty strings.

## Model

| | |
| --- | --- |
| Base | `huihui-ai/Huihui-Qwen3.5-2B-abliterated` (Apache-2.0, Qwen3.5-2B fine-tuning base) |
| Adapter | LoRA r=16, α=32, dropout 0.05, all attention + MLP + gated-delta-net projections (16.8M trainable, 0.89%) |
| Precision | bf16 base, AdamW, cosine LR 1.5e-4, grad checkpointing, batch 1 × grad accumulation 16, max len 864 |
| Merged export | `models/kotoba-merged` → f16 GGUF → `Q4_K_M` (phone/default, 1.3 GB) and `Q8_0` (desktop) |
| Context | 4096 in the server |

### Training data

The flagship Japanese pack's data is built by `train/build_dataset.py` from four sources:

| Category | Source | Train / eval | Purpose |
| --- | --- | --- | --- |
| `dialogue` | 90 synthetic roleplays × 4 turns, generated by a local Qwen3.8-27B teacher, with rule-injected learner errors | 320 / 40 | in-character conversation, translation, corrections, tips |
| `correction_gold` | `huytd189/japanese-grammar-correction` (2,036 rows, BSD-3-Clause-Clear) | 1,936 / 100 | broad grammar, particles, keigo, punctuation, register |
| `meta` | 58 hand-written explanations: 26 core grammar topics + 32 pronunciation, usage and culture entries | 54 / 4 | accurate tutoring voice and consistent coaching style |
| `pron` | 30 analyzer-report → coaching examples | 26 / 4 | grounded pronunciation feedback |
| `general_ja` | 260 samples from `CausalLM/GPT-4-Self-Instruct-Japanese` (CC-BY-4.0) | 252 / 8 | keeps general Japanese ability/format from collapsing |

Total: 2,744 examples (2,588 train / 156 eval). After tokenization with max length 864, 2,497 train and 155 eval sequences are kept (long general-Japanese answers are skipped, and the oldest turns of long dialogues are dropped first).

Bulk-generated grammar explanations from the 27B teacher were **not** used as training targets: spot-checking found too many subtle factual mistakes (particle rules, verb groups, pitch accent). They remain in `data/gen/meta/` for reference only; `train/build_dataset.py` reads the hand-written `packs/ja/meta.json` instead.

Held-out splits are grouped (whole dialogues, not turns) and stored in `data/eval.jsonl`.

### Reproduce training

```sh
cd ~/kotoba
source .venv/bin/activate
python train/build_dataset.py
python train/tokenize_data.py --max-len 864
python train/train_lora.py --epochs 1 --lr 1.5e-4 --grad-accum 16 --save-every 100 --eval-every 50 --merged models/kotoba-merged
scripts/export_gguf.sh models/kotoba-merged
```

The raw dialogue/meta/pron generator is `train/gen_data.py` (resumable; talks to a teacher model at `$TEACHER_URL`, default `http://127.0.0.1:8092/v1`). Training logs are written to `logs/train_log*.jsonl`.

`train/gen_pron_templates.py` can write deterministic analyzer-grounded coaching examples for an optional pron-heavy follow-up pass; set `KOTOBA_PRON_TEMPLATES=1` when running `build_dataset.py` to include them. They were not part of the v1 dataset above.

## Speech and pronunciation

### ASR
Whisper `large-v3-turbo` q5_0 through a local whisper.cpp server on Vulkan. The transcript is used for chat, for correction, and as one of two inputs to pronunciation scoring. Whisper runs with `-l auto` and the backend sends the active pack's language code on each request (for example `ja`, `es`, `fr`).

### Pronunciation analyzers
The active pack chooses the analyzer via `speech.pronunciation.engine`:

- **`ja-mora` (Japanese pack)** — wav2vec2 + acoustic checks:
  1. `vumichien/wav2vec2-large-xlsr-japanese-hiragana` (CTC, 86-token hiragana vocabulary) runs on the audio.
  2. The target reading comes from pykakasi (kanji → hiragana); mora are split into consonant+vowel units (きょ, っ, ん, ー, …).
  3. **Transcript evidence**: Whisper's kana reading is aligned to the target with Levenshtein alignment. Dropped/changed mora become issues via context-aware classification (ら行, つ, ふ, ん, long vowels, small っ, yōon, generic substitution).
  4. **CTC forced alignment**: Viterbi alignment of the target kana gives posterior-weighted mora centres and a per-mora clarity score. If Whisper heard the target correctly, a CTC blind spot (commonly っ or a long vowel) is not treated as a learner error.
  5. **Acoustic checks**: from 10 ms RMS frames, each small っ is checked for a real silent closure between its neighbours (clipping it below 0.82 base mora is flagged, high below 0.45); long vowels are measured across the neighbouring mora centres and flagged below 82% of two base mora. Rhythm variation (CV of normal mora intervals) and speech rate are reported separately.
  6. The report goes to the LLM as structured analyzer data, and the coach prompt forbids inventing scores not in the report. If the LLM is unavailable the UI falls back to the top analyzer hint.
- **`transcript` (starter Spanish/French packs)** — `server/pronunciation_transcript.py` aligns the Whisper transcript with the target at the word level and reports concrete substitutions, dropped and extra words, plus a speech-rate estimate. It never claims acoustic measurements, mora timing or phoneme scores.

This is a real signal-based coach for Japanese, not an exam-grade pronunciation certificate; pitch accent is shown in hints and taught in the meta answers, but automatic pitch-accent scoring is intentionally not claimed. Other packs can plug in a future G2P/acoustic analyzer in their manifest.

### TTS
Kokoro-82M voices are configured per pack and cached per Kokoro language code. The Japanese pack uses `jf_alpha` (default), `jm_kumo`, `jf_nezumi`, `jf_tebukuro`, `jf_gongitsune`; Spanish uses `ef_dora` (default), `em_alex`, `em_santa`; French uses `ff_siwis`. Audio is cached in memory on the server; the app saves WAVs under `$XDG_RUNTIME_DIR/kotoba/` for `pw-play`.

## Evaluation

Protocol: `train/eval_model.py --max-eval 40` against each GGUF on llama.cpp with the same 40 held-out examples per category plus 10 open-ended probes. `correction_accuracy` is the fraction of held-out gold correction items whose expected error span is contained in a predicted correction.

| Model | JSON valid | Schema complete | Correction accuracy | False positives on correct | Avg chars on 10 open-ended probes |
| --- | --- | --- | --- | --- | --- |
| Base Qwen3.5-2B | 0.990 | 0.865 | 0.028 | 1 | 94 |
| Step 50 (early) | 0.969 | 0.938 | 0.389 | 2 | 390 |
| Final (156 steps, Q4_K_M) | 1.000 | 0.990 | 0.500 | 2 | 522 |

Per-category (final, JSON valid / schema complete):

| Category | n | JSON valid | Schema | Notes |
| --- | --- | --- | --- | --- |
| `dialogue` | 40 | 1.000 | 0.975 | stays in character, 0.52 s/call |
| `correction_gold` | 40 | 1.000 | 1.000 | 50% error-span containment; 2 false positives on already-correct inputs |
| `pron` | 4 | 1.000 | 1.000 | grounded format learned, but sound advice can still be wrong |
| `meta` | 4 | 1.000 | 1.000 | format good, factual content unreliable (see limits) |
| `general_ja` | 8 | 1.000 | 1.000 | general Japanese not collapsed |

Training: 156/156 optimizer steps in 60.1 min on an RX 6900 XT (peak 7.2 GB VRAM, ~22–25 s/step). Eval loss fell 0.5258 (step 50) → 0.4784 (step 100) → 0.4629 (step 150, best). Logs: `logs/eval_base.json`, `logs/eval_early50.json`, `logs/eval_tuned.json`, `logs/train_summary.json`. Early/base runs used a 520-token cap, which truncated some long `general_ja`/`pron` answers; final eval and the server use 768 tokens.

### Honest limits of the 2B

The final 2B has learned the output contract, dialogue voice and correction shape very well — JSON validity is 100%, schema completeness 99%, and it is fast enough for a phone. It is also **at its practical limit** for factual tutoring at this scale:

- Only half of held-out gold error spans are caught, and it still invents 2 corrections on already-correct sentences.
- Open-ended facts are unreliable: in the probe set it mistranslated common phrases, gave wrong meanings for casual slang, and in pronunciation coaching said the particle を is "silent" (it is pronounced *o*). A 2B trained on ~2.5k examples does not have the capacity or breadth to be trusted as an encyclopedia; it is best used for guided conversation/roleplay and as a formatter over the pronunciation analyzer.
- A larger desktop model (below) is the right place for explanation-heavy work.

## Desktop model: Gemma 4 26B A4B

For the desktop/server brain the intended upgrade is **Gemma 4 26B A4B** (MoE, 30 layers, 128 experts top-8, 262k context), using the community fine-tune `huihui-ai/Huihui-gemma-4-26B-A4B-it-abliterated` (Apache-2.0).

**Training status: no Gemma fine-tune has been trained.** The 2B model above is the only model trained in this repo. What runs for the desktop 26B option is the pre-quantized community GGUF, used for inference only.

Why 26B was not trained here:

- The bf16 weights are ~52 GB and do not fit on the 16 GB RX 6900 XT for full fine-tuning. QLoRA is also not practical on this box: bitsandbytes 4-bit works on ROCm in this environment, but transformers' Gemma 4 MoE experts are raw parameters rather than `Linear` layers, and Unsloth's guidance is >40 GB for 26B-A4B LoRA (MoE QLoRA not recommended). Training a 26B adapter would need a bigger GPU (or a custom expert-quantized trainer, which this repo does not implement).
- A pre-quantized GGUF was downloaded separately for inference: `gemma-4-26B-A4B-it-UD-IQ4_XS.gguf` (~13.4 GB) from `groxaxo/Huihui-gemma-4-26B-A4B-it-abliterated-GGUF`. It fits the 16 GB desktop GPU and serves at ~1.5–2 s per reply (thinking disabled).
- On the same held-out eval: JSON valid 1.0, schema complete 1.0; open-ended answers are far more accurate than the 2B. On `correction_gold` it marked many error-containing sentences as already natural (0/36 expected corrections flagged), so it is much more permissive than the tuned 2B; prompt tuning or a future fine-tune would be needed to make it a strict corrector.
- The backend is model-agnostic. Stop the 2B service, put the GGUF path in `KOTOBA_LLM_GGUF`, and let the backend spawn it with `--reasoning-budget 0`:

```sh
systemctl --user stop kotoba.service
KOTOBA_LLM_GGUF=/path/to/gemma-4-26B-A4B-it-UD-IQ4_XS.gguf \
KOTOBA_LLM_MODEL_NAME=gemma26 \
KOTOBA_LLM_ARGS="--reasoning-budget 0" \
scripts/run_server.sh
```

Gemma 4's chat template enables a thinking mode by default; `--reasoning-budget 0` (or `chat_template_kwargs: {"enable_thinking": false}` in the request) disables it so replies don't spend the token budget in reasoning and return empty content.

## Phone (Denial, Pixel 7 Pro / Arch Linux ARM)

The app is built for aarch64 and installed like the other denial-look apps:

```sh
# on the phone, in the kotoba checkout (sibling gpui-ashare next to it)
cargo build --release -p kotoba-gpui
sudo install -Dm755 target/release/kotoba-gpui /usr/lib/kotoba-gpui/kotoba-gpui
sudo install -Dm644 app/packaging/io.github.coffeecode3d.Kotoba.desktop /usr/share/applications/
sudo install -Dm644 app/packaging/io.github.coffeecode3d.Kotoba.png /usr/share/icons/hicolor/512x512/apps/
```

Or from the desktop after copying the aarch64 binary:

```sh
scripts/install_phone.sh /path/to/kotoba-gpui-aarch64 root@<phone>
```

Settings live in `~/.config/kotoba/settings.json`. On the test network the phone could not reach the desktop's port 8765 directly (UFW allowed only 8000), so the app was pointed at `http://127.0.0.1:8765` and an SSH remote forward was used from the desktop:

```sh
ssh -f -N -R 127.0.0.1:8765:127.0.0.1:8765 root@<phone>
```

On a normal LAN where the desktop port is reachable, just set `"server_url": "http://<desktop-ip>:8765"`.

## Repository layout

```
~/kotoba
  app/                       GPUI client crate (`kotoba-gpui`) + app README/screenshots
  vendor/                    vendored denial-look and denial-look-gpui libraries
  Cargo.toml, Cargo.lock    standalone Cargo workspace (GPUI from ../gpui-ashare)
  packs.py                   stdlib-only language-pack loader shared by server, prompts and training
  packs/                     language packs: `ja` (flagship), `es`, `fr` (starter)
    ja/pack.json             manifest: tutor prompt, levels, reading, ASR/TTS/pronunciation, UI
    ja/scenarios.json        90 Japanese roleplays (JLPT N5–N3)
    ja/phrases.json          speaking-drill sentences
    ja/meta.json             curated Japanese teaching notes
  prompts.py                 pack-aware shared system prompt + output contract
  server/                    FastAPI backend, multilingual ASR/TTS, LLM client, pronunciation analyzers
  train/                     Japanese-pack data generation, dataset builder, tokenizer, LoRA trainer, eval
  data/                      curated + generated datasets, raw caches
  models/                    base HF weights, merged model, GGUF quants, whisper, wav2vec2 (gitignored)
  tools/                     whisper.cpp, llama.cpp conversion script (gitignored)
  scripts/                   run_server.sh, export_gguf.sh, install_phone.sh
  packaging/                 systemd unit, phone settings template
  docs/screens/              UI screenshots
  logs/                      training, generation and eval logs (eval JSON is tracked)
```

See `packs/README.md` for the language-pack layout and how to add a new language.

## Known limitations

- 2B models are fast and fit on a phone, but they are not a human teacher: trust the gold correction data and analyzer over an overconfident explanation.
- The app UI is English-first; explanations in `reply` are supported by the model but not localized in the UI yet.
- The Japanese pack is the only fully polished pack: it has the 90-scenario library, acoustic mora analyzer and reading display. Spanish and French are starter packs with 12 scenarios each, transcript-level pronunciation feedback, no reading annotation and no pack-specific fine-tune yet.
- Chat history and pronunciation history are in-memory in the client (scenarios are saved per pack in `packs/<id>/scenarios.json`).
- The phone build talks to the backend over HTTP on the LAN (or an SSH forward). If the desktop is off, the phone app has no offline brain yet.
- `scripts/run_server.sh` expects the existing llama.cpp binary at `~/llm/llamacpp/llama-b12810/llama-server`; override with `KOTOBA_LLAMA_BIN` if yours lives elsewhere.

## Licenses and credits

- Base model: `Qwen/Qwen3.5-2B`, Apache-2.0; fine-tune base by `huihui-ai`.
- Correction data: `huytd189/japanese-grammar-correction`; general Japanese instructions: `CausalLM/GPT-4-Self-Instruct-Japanese` (CC-BY-4.0).
- Starter Spanish/French packs are original scenario/prompt content for this repo; Kokoro provides the matching Spanish and French voices.
- Maintained under the **Pulsar-DT** organization: <https://github.com/Pulsar-DT/kotoba>.
- ASR: whisper.cpp (MIT), Whisper large-v3-turbo (MIT).
- TTS: Kokoro-82M (Apache-2.0) via `kokoro` and `misaki`.
- Pronunciation model: `vumichien/wav2vec2-large-xlsr-japanese-hiragana` (Apache-2.0).
- GPUI: `denialwm/gpui` fork; Denial look libraries: GPL-3.0-or-later.
- Kotoba app and backend: GPL-3.0-or-later (app links the GPL look libraries).
