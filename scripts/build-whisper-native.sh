#!/bin/sh
# Build Aura's self-contained native Whisper.cpp bridge from the pinned vendored source.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SOURCE="$ROOT/app/Vendor/AuraWhisperBridge"
BUILD="$ROOT/app/.build/whisper-native"
JOBS="${AURA_WHISPER_BUILD_JOBS:-$(sysctl -n hw.ncpu 2>/dev/null || echo 4)}"

if [ ! -f "$SOURCE/../WhisperCpp/CMakeLists.txt" ]; then
    echo "Vendored Whisper.cpp source is missing: $SOURCE/../WhisperCpp" >&2
    exit 1
fi

cmake -S "$SOURCE" -B "$BUILD" \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_OSX_DEPLOYMENT_TARGET=26.0 \
    -DCMAKE_OSX_ARCHITECTURES="$(uname -m)" \
    -DWHISPER_BUILD_TESTS=OFF \
    -DWHISPER_BUILD_EXAMPLES=OFF \
    -DWHISPER_BUILD_SERVER=OFF \
    -DWHISPER_CURL=OFF \
    -DGGML_METAL=ON \
    -DGGML_METAL_EMBED_LIBRARY=ON >&2
cmake --build "$BUILD" --config Release --target aura_whisper_bridge --parallel "$JOBS" >&2

BRIDGE="$BUILD/libaura_whisper_bridge.dylib"
if [ ! -f "$BRIDGE" ]; then
    echo "Native Whisper bridge did not produce $BRIDGE" >&2
    exit 1
fi
printf '%s\n' "$BRIDGE"
