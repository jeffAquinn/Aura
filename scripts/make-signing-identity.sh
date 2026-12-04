#!/bin/sh
# Make a local code-signing identity for Aura.app, once per Mac (the user's choice, 2026-12-04).
#
# Why: build-app.sh signed Aura ad hoc, so macOS identified the app by a hash of its exact binary.
# Every rebuild looked like a new app, and macOS asked again for Accessibility (keyboard and mouse)
# and Screen Recording. Signed with this identity, the app keeps one identity across rebuilds, so
# those permissions are granted once.
#
# What it does: makes a self-signed certificate for code signing only (10 years), imports it with
# its private key into your login keychain (only codesign may use the key), and trusts it for code
# signing. macOS asks for your login password for the trust step. Nothing leaves this Mac.
# To undo: Keychain Access → login → My Certificates → delete "Aura Local Code Signing".
# Settings: AURA_SIGN_IDENTITY names the identity (build-app.sh reads it too). KEYCHAIN and
# AURA_SKIP_TRUST=1 are for trying the script on a throwaway keychain without the trust prompt.
set -eu
NAME="${AURA_SIGN_IDENTITY:-Aura Local Code Signing}"
KEYCHAIN="${KEYCHAIN:-$HOME/Library/Keychains/login.keychain-db}"
OPENSSL=/usr/bin/openssl  # macOS's own LibreSSL: its .p12 files import cleanly into the keychain

# -v lists only identities macOS trusts for signing: the same test build-app.sh makes.
if security find-identity -v -p codesigning "$KEYCHAIN" | grep -q "\"$NAME\""; then
  echo "The signing identity \"$NAME\" already exists. Run scripts/build-app.sh to sign with it."
  exit 0
fi
trust() {
  [ "${AURA_SKIP_TRUST:-}" = "1" ] && return 0
  echo "macOS will ask for your login password to trust \"$NAME\" for code signing."
  security add-trusted-cert -r trustRoot -p codeSign -k "$KEYCHAIN" "$1"
}
# Made before, but the trust step was cancelled: trust that certificate instead of making another.
if security find-certificate -c "$NAME" -p "$KEYCHAIN" > /dev/null 2>&1; then
  CERT="$(mktemp)"
  trap 'rm -f "$CERT"' EXIT
  security find-certificate -c "$NAME" -p "$KEYCHAIN" > "$CERT"
  trust "$CERT"
  echo "Trusted \"$NAME\". Next: scripts/build-app.sh (if macOS asks whether codesign may use the"
  echo "key, choose Always Allow), then grant Aura Accessibility and Screen Recording once more."
  exit 0
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
cat > "$WORK/cert.cnf" <<CNF
[req]
distinguished_name = dn
x509_extensions = ext
prompt = no
[dn]
CN = $NAME
[ext]
basicConstraints = critical, CA:false
keyUsage = critical, digitalSignature
extendedKeyUsage = critical, codeSigning
CNF
"$OPENSSL" req -x509 -newkey rsa:2048 -nodes -days 3650 -config "$WORK/cert.cnf" \
  -keyout "$WORK/key.pem" -out "$WORK/cert.pem" 2>/dev/null
PASS="$("$OPENSSL" rand -hex 16)"  # protects the .p12 only while it exists in the temporary folder
"$OPENSSL" pkcs12 -export -inkey "$WORK/key.pem" -in "$WORK/cert.pem" -name "$NAME" \
  -passout "pass:$PASS" -out "$WORK/identity.p12"

security import "$WORK/identity.p12" -k "$KEYCHAIN" -P "$PASS" -T /usr/bin/codesign >/dev/null
# Lets codesign use the key without a keychain prompt. It reads the password from a terminal, so it
# is skipped without one (Claude Code's `!`). macOS then asks once, at the first build, whether
# codesign may use the key: "Always Allow" covers every later build.
if [ "${AURA_SKIP_TRUST:-}" != "1" ] && [ -t 0 ]; then
  echo "Type your login password so codesign can use the key without asking:"
  security set-key-partition-list -S apple-tool:,apple:,codesign: -s -l "$NAME" "$KEYCHAIN" >/dev/null ||
    echo "Skipped: macOS will ask once at the first build instead. Choose Always Allow."
fi
trust "$WORK/cert.pem"
echo "Made \"$NAME\". Next: scripts/build-app.sh, then grant Aura Accessibility and Screen Recording"
echo "once more in System Settings → Privacy & Security. Later rebuilds keep them."
