#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ANDROID_DIR="$ROOT_DIR/android"

if ! command -v dx >/dev/null 2>&1; then
    echo "Error: Dioxus CLI ('dx') not found in PATH." >&2
    echo "Install it with: cargo install dioxus-cli" >&2
    exit 1
fi

if [ -z "${ANDROID_HOME:-}" ]; then
    echo "Error: ANDROID_HOME is not set." >&2
    echo "Set ANDROID_HOME to your Android SDK path (e.g. \$HOME/Android/Sdk)." >&2
    exit 1
fi

if [ -z "${ANDROID_NDK_HOME:-}" ]; then
    echo "Error: ANDROID_NDK_HOME is not set." >&2
    echo "Set ANDROID_NDK_HOME to your Android NDK path (e.g. \$ANDROID_HOME/ndk/<version>)." >&2
    exit 1
fi

echo "Building Kotoba Android release bundle..."
echo "  ANDROID_HOME:     $ANDROID_HOME"
echo "  ANDROID_NDK_HOME: $ANDROID_NDK_HOME"

cd "$ANDROID_DIR"
exec dx bundle --platform android --release "$@"
