#!/usr/bin/env bash
# Run kotoba-voice natively on Apple Silicon (Metal / MPS), AMD ROCm, NVIDIA CUDA, or CPU.
# Recommended for macOS Apple Silicon since Docker Desktop Linux VMs cannot expose Metal directly.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON="${PYTHON:-$ROOT/.venv/bin/python}"
if [[ ! -x "$PYTHON" ]]; then
  PYTHON="python3"
fi

export VOICE_BACKEND="${VOICE_BACKEND:-kokoro}"
export VOICE_DEVICE="${VOICE_DEVICE:-auto}"
export VOICE_PORT="${VOICE_PORT:-8880}"
export PYTORCH_ENABLE_MPS_FALLBACK="${PYTORCH_ENABLE_MPS_FALLBACK:-1}"

echo "Starting kotoba-voice (backend=${VOICE_BACKEND}, device=${VOICE_DEVICE}, port=${VOICE_PORT})..."
exec "$PYTHON" -m uvicorn server.voice_server:app --host "${VOICE_HOST:-0.0.0.0}" --port "${VOICE_PORT}"
