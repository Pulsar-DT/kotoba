#!/usr/bin/env bash
# Start the Kotoba backend. It auto-starts the local llama.cpp tutor server
# (models/gguf/kotoba-2b-q4_k_m.gguf on :8088) and multilingual Whisper ASR
# (:8178) if they are not already running. Select the language pack per request
# (default: KOTOBA_DEFAULT_PACK=ja).
set -euo pipefail
cd "$(dirname "$0")/.."
export KOTOBA_LLM_GGUF="${KOTOBA_LLM_GGUF:-$PWD/models/gguf/kotoba-2b-q4_k_m.gguf}"
export KOTOBA_LLM_MODEL_NAME="${KOTOBA_LLM_MODEL_NAME:-kotoba}"
export KOTOBA_SPAWN_LLM="${KOTOBA_SPAWN_LLM:-1}"
export KOTOBA_PRON_DEVICE="${KOTOBA_PRON_DEVICE:-auto}"
export KOTOBA_TTS_DEVICE="${KOTOBA_TTS_DEVICE:-cpu}"
exec .venv/bin/uvicorn server.main:app --host "${KOTOBA_HOST:-0.0.0.0}" --port "${KOTOBA_PORT:-18472}"
