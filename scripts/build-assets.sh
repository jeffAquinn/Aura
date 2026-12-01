#!/bin/sh
# Build Aura's UI assets from the source artwork and dedicated theme backgrounds.
#   scripts/build-assets.sh <output-dir>   ->  Avatar.png, Welcome.png, Header.png, AppIcon.icns
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$1"
mkdir -p "$OUT"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# Face-and-hair square crop of the 2752x1536 portrait (validated in the Sprint 3 design): app icon.
sips -s format png -c 1100 1100 --cropOffset 60 935 "$ROOT/assets/Aura.jpeg" --out "$TMP/square.png" >/dev/null

# Avatar: a tighter crop so the face stays recognisable in 22-30 pt circles; 256 px = 2x+.
sips -s format png -c 760 760 --cropOffset 215 1085 "$ROOT/assets/Aura.jpeg" --out "$TMP/face.png" >/dev/null
sips -Z 256 "$TMP/face.png" --out "$OUT/Avatar.png" >/dev/null

# Welcome: shared static background, shown while Aura starts and behind the ChatView.
cp "$ROOT/assets/Welcome.png" "$OUT/Welcome.png"

# Header: the supplied transparent Aura starfield wordmark, centered at the top of the panel.
# The source PNG is derived from the supplied Header_Image artwork with its preview checkerboard
# removed; 480 px wide keeps the bundled asset compact while the view renders it slightly larger.
sips -s format png -Z 480 "$ROOT/assets/Header.png" --out "$OUT/Header.png" >/dev/null

# Neo Protocol role portraits. Keep the user-provided source images intact; the HOL Terminal
# clips them into compact circles at runtime. Missing roles intentionally fall back to a glyph.
if [ -d "$ROOT/assets/agents" ]; then
  cp "$ROOT/assets/agents"/*.jpeg "$OUT/"
fi

# App icon (Finder, permission prompts, Activity Monitor).
ICONSET="$TMP/AppIcon.iconset"
mkdir "$ICONSET"
for s in 16 32 128 256 512; do
  sips -Z "$s" "$TMP/square.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  sips -Z "$((s * 2))" "$TMP/square.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$OUT/AppIcon.icns"
