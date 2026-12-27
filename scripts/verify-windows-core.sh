#!/bin/zsh
# Runs the tests of the Windows app's library (windows/Aura.Core.Tests) in a container on this
# machine (the Windows design, section 4; phase W2). The library is C# and uses nothing that only
# Windows has, so its tests run here, on Linux and on the PC. They hold it to contract/v1/, as the
# Mac app's tests hold the Mac app. The Mac gate is scripts/verify.sh and is unchanged; this is a
# check beside it, as scripts/verify-linux.sh is.
#
#   scripts/verify-windows-core.sh                         every test
#   scripts/verify-windows-core.sh --filter "*CardTests*"  any arguments of the test program
#
# How it works:
# - There is no .NET on this Mac and none is installed. The image is Microsoft's .NET SDK, pinned by
#   digest, with the test packages restored into it once for each state of the project files and
#   their lock files. The packages are MSTest, Microsoft's own, and what it needs: each is named in
#   packages.lock.json with the hash of its file, and tests/test_windows_core.py fails when one is
#   there that hasn't been read through (the scan of 2026-12-25). A restore that would change the
#   lock fails. Old images are left behind: `docker image ls aura-windows-core` lists them.
# - The tests run with no network. The files as they are now under windows/ and contract/ (tracked
#   and new ones, not ignored ones) are copied in through a pipe: nothing on this Mac is mounted,
#   so no test can write here.
# - Microsoft's telemetry is off, for the tools and for the test program, and with no network
#   nothing could be sent in any case.
# - The test run has a time limit (15 minutes; AURA_WINDOWS_CORE_SECONDS). Building the image,
#   the restore and the compile have none of their own: stopping this script stops them (Aura's
#   review, 2026-12-25: this line used to say the whole run was limited).
# - NuGet's check of packages against published advisories is off here, since it needs the
#   network; on GitHub it is on, and a warning there fails the restore. So a new advisory can turn
#   GitHub red while this check stays green. That is meant: the advisory is then read, and the
#   package is scanned again before its line in tests/test_windows_core.py moves.
set -eu
set -o pipefail
repo="${0:A:h:h}"
base="mcr.microsoft.com/dotnet/sdk:10.0.405@sha256:20ea3ff66cb468380b277c332b64cf816a385e44179a11f43fbd9385de4b0f60"

# The same places src/aura/tools/sandbox.py looks (DOCKER_CANDIDATES), as in scripts/verify-linux.sh.
docker=""
context=""
name="aura-windows-core-$$"
# Stopping this script stops the run and leaves nothing behind: the build folder is removed and the
# container is stopped, whichever way this ends.
trap '[[ -z "$context" ]] || rm -rf "$context"; [[ -z "$docker" ]] || "$docker" kill "$name" >/dev/null 2>&1; true' EXIT
trap 'exit 130' INT TERM
for candidate in "$(command -v docker 2>/dev/null || true)" ~/.docker/bin/docker /usr/local/bin/docker /opt/homebrew/bin/docker; do
  if [[ -n "$candidate" && -x "$candidate" ]]; then docker="$candidate"; break; fi
done
if [[ -z "$docker" ]] || ! "$docker" info >/dev/null 2>&1; then
  echo "verify-windows-core: Docker isn't running, so the Windows library's tests can't run" >&2
  exit 2
fi

cd "$repo"
# What decides which packages are restored: the project files and their locks.
projects=(windows/global.json windows/nuget.config windows/Directory.Build.props windows/Aura.slnx windows/*/*.csproj windows/*/packages.lock.json)
# A project with no lock file would be restored with nothing held to a hash: locked mode checks a
# lock that is there, and writes one that isn't.
for project in windows/*/*.csproj; do
  if [[ ! -f "${project:h}/packages.lock.json" ]]; then
    echo "verify-windows-core: ${project:h} has no packages.lock.json, so its packages would not be held to their hashes" >&2
    exit 2
  fi
done
recipe=1  # raise it when the Dockerfile below changes
key="$({ cat "${projects[@]}"; echo "$base $recipe"; } | shasum -a 256 | cut -c1-16)"
image="aura-windows-core:$key"
if ! "$docker" image inspect "$image" >/dev/null 2>&1; then
  context="$(mktemp -d)"
  for file in "${projects[@]}"; do
    mkdir -p "$context/${file:h}"
    cp "$file" "$context/$file"
  done
  cat > "$context/Dockerfile" <<DOCKERFILE
FROM $base
ENV DOTNET_CLI_TELEMETRY_OPTOUT=1 TESTINGPLATFORM_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 NUGET_XMLDOC_MODE=skip
USER app
WORKDIR /deps/windows
COPY --chown=app windows/ /deps/windows/
RUN dotnet restore Aura.Core.Tests --locked-mode
DOCKERFILE
  echo "verify-windows-core: building $image (once for these project files)" >&2
  "$docker" build -q -t "$image" "$context" >/dev/null
fi
# Asked for the image alone (scripts/verify-windows-real-server.sh runs the one real-server test in it):
# its name is the whole answer.
if [[ -n "${AURA_WINDOWS_CORE_IMAGE_ONLY:-}" ]]; then print -r -- "$image"; exit 0; fi

# The files as they are now: tracked and new ones, without those deleted here and not yet in git.
files=()
while IFS= read -r -d '' file; do
  if [[ -e "$file" || -L "$file" ]]; then files+=("$file"); fi
done < <(git ls-files -co --exclude-standard -z -- windows contract)
print -rN -- "${files[@]}" | tar --null -T - -cf - \
  | "$docker" run --rm -i --init --network none --name "$name" -e AURA_WINDOWS_CORE_SECONDS="${AURA_WINDOWS_CORE_SECONDS:-900}" "$image" sh -c '
      mkdir -p /tmp/Aura && tar -xf - -C /tmp/Aura && cd /tmp/Aura/windows \
      && dotnet restore Aura.Core.Tests --locked-mode -p:NuGetAudit=false >/tmp/restore.log 2>&1 || { cat /tmp/restore.log; exit 1; } \
      && dotnet build Aura.Core.Tests --no-restore -c Release -clp:NoSummary -v quiet \
      && timeout -k 30 "$AURA_WINDOWS_CORE_SECONDS" dotnet run --project Aura.Core.Tests --no-build -c Release -- "$@"' sh "$@" &
# Waited for, so that a signal sent to this script alone is acted on at once.
wait $!
