#!/bin/sh
# Build Aura's UI assets from the source artwork and dedicated theme backgrounds.
#   scripts/build-assets.sh <output-dir>   ->  Avatar.png, Welcome.png, Header.png, AppIcon.icns, onion.html
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$1"
mkdir -p "$OUT"
cp "$ROOT/assets/GitHub.svg" "$ROOT/assets/Octicons-LICENSE.txt" "$OUT/"
cp "$ROOT/assets/onion.html" "$OUT/"  # the Onion of Understanding window
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# The tightly framed portrait has a transparent background. Preserve its alpha for
# both the chat avatar and app icon; JPEG would reintroduce an opaque background.
cp "$ROOT/assets/Aura.png" "$TMP/square.png"

# Avatar: 256 px is 2x+ for the 22-30 pt circles used by ChatView.
sips -Z 256 "$TMP/square.png" --out "$OUT/Avatar.png" >/dev/null

# Welcome: shared static background, shown while Aura starts and behind the ChatView.
cp "$ROOT/assets/Welcome.png" "$OUT/Welcome.png"

# Starfield: the ChatView loads this resource by its bundle name.
cp "$ROOT/assets/Aura-Starfield.png" "$OUT/Starfield.png"

# Header: the supplied transparent Aura starfield wordmark, centered at the top of the panel.
# The source PNG is derived from the supplied Header_Image artwork with its preview checkerboard
# removed; 480 px wide keeps the bundled asset compact while the view renders it slightly larger.
sips -s format png -Z 480 "$ROOT/assets/Header.png" --out "$OUT/Header.png" >/dev/null

# Neo Protocol role portraits. Keep the user-provided source images intact; the HOL Terminal
# clips them into compact circles at runtime. Missing roles intentionally fall back to a glyph.
# Neo and Trinity are transparent, pre-centered PNG icons; the app prefers a PNG over a JPEG.
if [ -d "$ROOT/assets/agents" ]; then
  for f in "$ROOT/assets/agents"/*.jpeg "$ROOT/assets/agents"/*.png; do
    [ -e "$f" ] && cp "$f" "$OUT/"
  done
fi

# App icon (Finder, permission prompts, Activity Monitor).
ICONSET="$TMP/AppIcon.iconset"
mkdir "$ICONSET"
for s in 16 32 128 256 512; do
  sips -Z "$s" "$TMP/square.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  sips -Z "$((s * 2))" "$TMP/square.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$OUT/AppIcon.icns"
