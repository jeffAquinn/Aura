#!/bin/sh
# Build app/build/Aura.app: compile, bundle with Info.plist and assets, and sign it: with the local
# identity from scripts/make-signing-identity.sh when it exists (macOS then keeps Accessibility and
# Screen Recording across rebuilds), otherwise ad hoc.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CONFIG="${CONFIG:-release}"

# Distinguish an uncommitted review build from a reproducible revision.
REVISION="$(git -C "$ROOT" rev-parse --verify HEAD 2>/dev/null || echo unknown)"
if [ -n "$(git -C "$ROOT" status --porcelain -- app/Sources app/Package.swift app/Vendor 'scripts/build*.sh' 2>/dev/null)" ]; then
    REVISION="$REVISION-dirty"
fi

NATIVE_WHISPER="$ROOT/scripts/build-whisper-native.sh"
WHISPER_BRIDGE="$($NATIVE_WHISPER)"

swift build -c "$CONFIG" --package-path "$ROOT/app" --product Aura
BIN="$(swift build -c "$CONFIG" --package-path "$ROOT/app" --show-bin-path)"

APP="$ROOT/app/build/Aura.app"
if [ "${AURA_DICTATION_REVIEW:-0}" = 1 ]; then
    APP="$ROOT/app/build/DictationReview/Aura.app"
fi
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN/Aura" "$APP/Contents/MacOS/Aura"
mkdir -p "$APP/Contents/Frameworks"
cp "$WHISPER_BRIDGE" "$APP/Contents/Frameworks/libaura_whisper_bridge.dylib"
"$ROOT/scripts/build-assets.sh" "$APP/Contents/Resources"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>Aura</string>
  <key>CFBundleDisplayName</key><string>Aura</string>
  <key>CFBundleIdentifier</key><string>local.aura.Aura</string>
  <key>CFBundleExecutable</key><string>Aura</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.7.2</string>
  <key>CFBundleVersion</key><string>10</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>LSMinimumSystemVersion</key><string>26.0</string>
  <key>LSUIElement</key><true/>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSAppTransportSecurity</key>
  <dict><key>NSAllowsLocalNetworking</key><true/></dict>
  <key>NSDocumentsFolderUsageDescription</key>
  <string>Aura keeps its vault, the only folder it can work in, inside your Documents folder.</string>
  <key>NSMicrophoneUsageDescription</key>
  <string>Aura uses the microphone only for local talk-to-text transcription when you press the microphone control.</string>
  <key>AuraSourceRevision</key><string>$REVISION</string>
  <key>AuraProjectDir</key><string>$ROOT</string>
</dict>
</plist>
PLIST

IDENTITY="${AURA_SIGN_IDENTITY:-Aura Local Code Signing}"
if security find-identity -v -p codesigning | grep -q "\"$IDENTITY\""; then
  codesign --force --sign "$IDENTITY" "$APP" >/dev/null
else
  codesign --force --sign - "$APP" >/dev/null
  echo "Signed ad hoc: macOS will ask for Accessibility and Screen Recording again after this build." >&2
  echo "Run scripts/make-signing-identity.sh once to keep them across rebuilds." >&2
fi
echo "$APP"
