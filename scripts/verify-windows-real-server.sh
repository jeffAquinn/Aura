#!/usr/bin/env bash
# The Windows client's link (windows/Aura.Client/ServerLink.cs) against Aura's own server, over
# real sockets on this machine. The link's other tests answer it from recorded examples through a
# stand-in for the network; two things a stand-in can't show (Aura's review of the client design,
# 2026-12-26): that the server's keep-alive reaches a client and keeps its stream alive, and that a
# stream closed early stops the turn on the server.
#
# It starts tests/scripted_server.py (the real server, with the Python tests' scripted model: no
# key, no cloud model, keys in memory only, everything written under a temporary folder), then runs
# the one test that talks to it (RealServerTests) and stops the server.
#
# It needs uv and the .NET SDK on this machine, so it runs on GitHub (the "real-server" job of
# .github/workflows/windows-core.yml). On the Mac the C# is built only in a container, which has
# no network to reach a server with: there scripts/verify-windows-core.sh runs every other test, and
# passes over this one.
set -euo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo"
for tool in uv dotnet; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "verify-windows-real-server: $tool isn't installed here, so the link can't be run against a server" >&2
    exit 2
  fi
done

# The server's own packages, as uv.lock names them, before anything is timed: on a fresh machine this
# is a long download, and the wait for the server below is only for the server (code review, 2026-12-26).
uv sync --locked

data="$(mktemp -d)"
said="$(mktemp)"
server=""
trap '[ -z "$server" ] || kill "$server" 2>/dev/null || true; [ -z "$server" ] || wait "$server" 2>/dev/null || true; rm -rf "$data" "$said" "$said.err"' EXIT
# The token is made here, for this run alone, and is never printed.
token="$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')"
AURA_SCRIPTED_TOKEN="$token" uv run --locked python tests/scripted_server.py "$data" > "$said" 2> "$said.err" &
server=$!

port=""
for _ in $(seq 1 240); do
  port="$(awk '/^ready /{print $2; exit}' "$said")"
  [ -z "$port" ] || break
  if ! kill -0 "$server" 2>/dev/null; then
    echo "verify-windows-real-server: the scripted server stopped before it was ready:" >&2
    cat "$said.err" >&2
    exit 1
  fi
  sleep 0.5
done
if [ -z "$port" ]; then
  echo "verify-windows-real-server: the scripted server wasn't ready in two minutes" >&2
  exit 1
fi

# The test's own result decides. Where no server was started the test is passed over; here one was, and
# AURA_REAL_SERVER_REQUIRED makes a test that can't find it fail and not pass over. A filter that matched
# no test fails too (the test program says that none ran).
cd windows
AURA_REAL_SERVER_REQUIRED=1 AURA_REAL_SERVER_PORT="$port" AURA_REAL_SERVER_TOKEN="$token" \
  dotnet run --project Aura.Core.Tests --no-restore -c Release -- --filter "FullyQualifiedName~RealServerTests"
