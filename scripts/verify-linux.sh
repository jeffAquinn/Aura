#!/bin/zsh
# Runs Aura's non-live tests on Linux, in a container on this machine (the Windows design, phase W0:
# the server will run inside WSL2, which is Linux). The Mac gate is scripts/verify.sh and is unchanged;
# this is the check beside it for everything that must also hold off the Mac.
#
#   scripts/verify-linux.sh                    the whole non-live suite
#   scripts/verify-linux.sh tests/test_x.py    one file, or any pytest arguments
#
# How it works:
# - An image with Python 3.12, uv and the project's locked dependencies, built once for each state of
#   uv.lock (the base image is pinned by digest; the dependencies are the lock's own, by their hashes).
#   Old ones are left behind: `docker image ls aura-linux-suite` lists them.
# - The tests run with no network. The working tree as it is now (tracked and new files, not ignored
#   ones, without the vendored Whisper sources) is copied in through a pipe: nothing on this Mac is
#   mounted, so no test can write here.
# - It runs only tests/, as pytest is configured: skill code is never run.
# - The whole run has a time limit (50 minutes; AURA_LINUX_SUITE_SECONDS), so a test that hangs ends
#   the run with an error where it used to hold it for ever. The suite takes about ten.
# - A test that can only pass on some machines is named, with its reason, in tests/conftest.py
#   (MACHINE_TESTS) and is skipped here by name. `-rs` prints each skip with its reason.
# The image has a `docker` command that answers as Docker does when it is installed and not running:
# the suite fakes Docker's answers itself and only needs to find the command, and a test that needs
# the real thing sees that it isn't up and skips, as on a Mac with Docker Desktop closed.
set -eu
set -o pipefail
repo="${0:A:h:h}"
base="python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76"
uv_version="0.13.8"

# The same places src/aura/tools/sandbox.py looks (DOCKER_CANDIDATES). Kept here so that this script
# needs nothing installed on the Mac but Docker.
docker=""
context=""
name="aura-linux-suite-$$"
# Stopping this script stops the run and leaves nothing behind: the build folder is removed and the
# container is stopped, whichever way this ends (its first process passes signals on, --init).
trap '[[ -z "$context" ]] || rm -rf "$context"; [[ -z "$docker" ]] || "$docker" kill "$name" >/dev/null 2>&1; true' EXIT
trap 'exit 130' INT TERM
for candidate in "$(command -v docker 2>/dev/null || true)" ~/.docker/bin/docker /usr/local/bin/docker /opt/homebrew/bin/docker; do
  if [[ -n "$candidate" && -x "$candidate" ]]; then docker="$candidate"; break; fi
done
if [[ -z "$docker" ]] || ! "$docker" info >/dev/null 2>&1; then
  echo "verify-linux: Docker isn't running, so the Linux check can't run" >&2
  exit 2
fi

recipe=3  # raise it when the Dockerfile below changes
key="$({ cat "$repo/pyproject.toml" "$repo/uv.lock"; echo "$base $uv_version $recipe"; } | shasum -a 256 | cut -c1-16)"
image="aura-linux-suite:$key"
if ! "$docker" image inspect "$image" >/dev/null 2>&1; then
  context="$(mktemp -d)"
  cp "$repo/pyproject.toml" "$repo/uv.lock" "$context/"
  cat > "$context/Dockerfile" <<DOCKERFILE
FROM $base
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends git procps >/dev/null && rm -rf /var/lib/apt/lists/* \\
    && pip install --no-cache-dir -q uv==$uv_version && useradd -m -u 1000 aura \\
    && printf '%s\\n' '#!/bin/sh' 'echo "Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?" >&2' 'exit 1' > /usr/local/bin/docker \\
    && chmod 755 /usr/local/bin/docker
USER aura
WORKDIR /deps
COPY --chown=aura pyproject.toml uv.lock /deps/
RUN uv sync --locked --no-install-project -q
DOCKERFILE
  echo "verify-linux: building $image (once for this uv.lock)" >&2
  "$docker" build -q -t "$image" "$context" >/dev/null
fi
# Asked for the image alone (scripts/verify-windows-real-server.sh runs the scripted server in it, so that
# there is one Linux environment and not two): its name is the whole answer.
if [[ -n "${AURA_LINUX_IMAGE_ONLY:-}" ]]; then print -r -- "$image"; exit 0; fi

if (( $# == 0 )); then set -- tests; fi
cd "$repo"
# The files as they are now: tracked and new ones, without those deleted here and not yet in git.
files=()
while IFS= read -r -d '' file; do
  if [[ "$file" != app/Vendor/* && ( -e "$file" || -L "$file" ) ]]; then files+=("$file"); fi
done < <(git ls-files -co --exclude-standard -z)
print -rN -- "${files[@]}" | tar --null -T - -cf - \
  | "$docker" run --rm -i --init --network none --name "$name" -e AURA_LINUX_SUITE_SECONDS="${AURA_LINUX_SUITE_SECONDS:-3000}" "$image" sh -c '
      mkdir -p /tmp/Aura && tar -xf - -C /tmp/Aura && cd /tmp/Aura \
      && PYTHONPATH=/tmp/Aura/src timeout -k 30 "$AURA_LINUX_SUITE_SECONDS" /deps/.venv/bin/python -m pytest -q -m "not live" "$@" \
        --basetemp /tmp/aura-pytest-linux -p no:cacheprovider' sh "$@" &
# Waited for, so that a signal sent to this script alone is acted on at once (zsh holds a trap back
# while a command runs in the foreground).
wait $!
