#!/usr/bin/env bash
# Convert the merged Hugging Face model to GGUF and quantize it for desktop + phone.
set -euo pipefail
cd "$(dirname "$0")/.."
MERGED="${1:-models/kotoba-merged}"
GGUF_DIR="models/gguf"
F16="$GGUF_DIR/kotoba-2b-f16.gguf"
Q8="$GGUF_DIR/kotoba-2b-q8_0.gguf"
Q4="$GGUF_DIR/kotoba-2b-q4_k_m.gguf"
QUANTIZE="${LLAMA_QUANTIZE:-$HOME/llm/llamacpp/llama-b12810/llama-quantize}"
mkdir -p "$GGUF_DIR"

if [ -f models/qwen35-2b-abliterated-bf16/chat_template.jinja ] && [ ! -f "$MERGED/chat_template.jinja" ]; then
  cp models/qwen35-2b-abliterated-bf16/chat_template.jinja "$MERGED/"
fi
echo "==> converting $MERGED to $F16"
.venv/bin/python tools/llama.cpp/convert_hf_to_gguf.py "$MERGED" --outfile "$F16" --outtype f16

echo "==> Q8_0 -> $Q8 (desktop / quality)"
"$QUANTIZE" "$F16" "$Q8" Q8_0

echo "==> Q4_K_M -> $Q4 (default / phone)"
"$QUANTIZE" "$F16" "$Q4" Q4_K_M

ls -lh "$GGUF_DIR"/kotoba-2b-*.gguf
