#!/bin/zsh
# The Windows client's link (windows/Aura.Client/ServerLink.cs) against Aura's own server, over
# real sockets. The link's other tests answer it from recorded examples through a stand-in for the
# network; two things a stand-in can't show (Aura's review of the client design, 2026-12-26): that
# the server's keep-alive reaches a client and keeps its stream alive, and that a stream closed
# early stops the turn on the server.
#
# Two containers, one network that is loopback and nothing else:
# - the server runs in the Linux suite's image (scripts/verify-linux.sh builds it from uv.lock), so
#   there is one Linux environment for Aura and not a second one to drift (Aura's review of
#   packet 11). It is tests/scripted_server.py: the real server with the Python tests' scripted
#   model, no key, no cloud model, keys in memory only, everything written inside its container;
# - the one test that talks to it (RealServerTests) runs in the Windows library's image
#   (scripts/verify-windows-core.sh builds it), inside the server's own network, where 127.0.0.1
#   is the server's.
# Neither container has any other network, nothing of this machine is mounted in either, and no
# port is published. It runs the same way on the Mac and on GitHub (the "real-server" job of
# .github/workflows/windows-core.yml).
set -eu
set -o pipefail
repo="${0:A:h:h}"

docker=""
name="aura-real-server-$$"
said=""
trap '[[ -z "$docker" ]] || "$docker" kill "$name" >/dev/null 2>&1; [[ -z "$said" ]] || rm -f "$said" "$said.err"; true' EXIT
trap 'exit 130' INT TERM
for candidate in "$(command -v docker 2>/dev/null || true)" ~/.docker/bin/docker /usr/local/bin/docker /opt/homebrew/bin/docker; do
  if [[ -n "$candidate" && -x "$candidate" ]]; then docker="$candidate"; break; fi
done
if [[ -z "$docker" ]] || ! "$docker" info >/dev/null 2>&1; then
  echo "verify-windows-real-server: Docker isn't running, so the link can't be run against a server" >&2
  exit 2
fi

# The two images, each built by its own script if it isn't there yet, and named by it.
linux="$(AURA_LINUX_IMAGE_ONLY=1 "$repo/scripts/verify-linux.sh")"
windows="$(AURA_WINDOWS_CORE_IMAGE_ONLY=1 "$repo/scripts/verify-windows-core.sh")"

# The token is made here, for this run alone. It reaches each container through its environment
# (`-e NAME` takes the value from this script's own), so it is in no command line and is never printed.
export AURA_SCRIPTED_TOKEN="$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')"
said="$(mktemp)"
cd "$repo"
files=()
while IFS= read -r -d '' file; do
  if [[ "$file" != app/* && ( -e "$file" || -L "$file" ) ]]; then files+=("$file"); fi
done < <(git ls-files -co --exclude-standard -z)
print -rN -- "${files[@]}" | tar --null -T - -cf - \
  | "$docker" run --rm -i --init --network none --name "$name" -e AURA_SCRIPTED_TOKEN -e PYTHONDONTWRITEBYTECODE=1 "$linux" sh -c '
      mkdir -p /tmp/Aura /tmp/data && tar -xf - -C /tmp/Aura && cd /tmp/Aura \
      && PYTHONPATH=/tmp/Aura/src exec /deps/.venv/bin/python tests/scripted_server.py /tmp/data' > "$said" 2> "$said.err" &
server=$!

port=""
for _ in {1..240}; do
  port="$(awk '/^ready /{print $2; exit}' "$said")"
  [[ -z "$port" ]] || break
  if ! kill -0 "$server" 2>/dev/null; then
    echo "verify-windows-real-server: the scripted server stopped before it was ready:" >&2
    cat "$said.err" >&2
    exit 1
  fi
  sleep 0.5
done
if [[ -z "$port" ]]; then
  echo "verify-windows-real-server: the scripted server wasn't ready in two minutes" >&2
  exit 1
fi

# The test's own result decides. Where no server was started the test is passed over; here one was, and
# AURA_REAL_SERVER_REQUIRED makes a test that can't find it fail and not pass over. A filter that matched
# no test fails too (the test program says that none ran).
export AURA_REAL_SERVER_REQUIRED=1 AURA_REAL_SERVER_PORT="$port" AURA_REAL_SERVER_TOKEN="$AURA_SCRIPTED_TOKEN"
files=()
while IFS= read -r -d '' file; do
  if [[ -e "$file" || -L "$file" ]]; then files+=("$file"); fi
done < <(git ls-files -co --exclude-standard -z -- windows contract)
print -rN -- "${files[@]}" | tar --null -T - -cf - \
  | "$docker" run --rm -i --init --network "container:$name" -e AURA_REAL_SERVER_REQUIRED -e AURA_REAL_SERVER_PORT -e AURA_REAL_SERVER_TOKEN "$windows" sh -c '
      mkdir -p /tmp/Aura && tar -xf - -C /tmp/Aura && cd /tmp/Aura/windows \
      && dotnet restore Aura.Core.Tests --locked-mode -p:NuGetAudit=false >/tmp/restore.log 2>&1 || { cat /tmp/restore.log; exit 1; } \
      && dotnet build Aura.Core.Tests --no-restore -c Release -clp:NoSummary -v quiet \
      && timeout -k 30 300 dotnet run --project Aura.Core.Tests --no-build -c Release -- --filter "FullyQualifiedName~RealServerTests"'
