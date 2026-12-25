#!/usr/bin/env bash
# Aura on Windows: the proofs that can only be made on the PC, run inside the WSL2 distro.
#
#   scripts/pc-proofs.sh            run what can be run by itself and write the logs
#
# What it is for (docs/windows-pc-setup.md, docs/security-platforms.toml [prove_on_the_pc]): phase W0
# made the server run on Linux and proved it in a container on the Mac and in CI. A WSL2 distro is
# another kernel and another disk, so the same things are shown again here. Each run writes its logs
# to proofs/<commit>/ in this checkout: commit them to the `windows` branch and push, and they count
# once the user has looked at them. Nothing here is a ticket's check.
#
# It uses scratch folders under ~/aura-scratch and the memory store for keys. It never reads a real
# Vault or a real key, starts no server, and changes nothing outside this checkout and ~/aura-scratch.
set -u
cd "$(dirname "$0")/.."
commit="$(git rev-parse --short HEAD)"
out="proofs/$commit"
mkdir -p "$out"
scratch="$HOME/aura-scratch/proofs-$commit-$(date -u +%Y%m%dT%H%M%SZ)"  # a fresh one each run: nothing is left from the last
mkdir -p "$scratch"
export AURA_VAULT_DIR="$scratch/Vault" AURA_DATA_DIR="$scratch/data" AURA_AUDIT_LOG="$scratch/logs/actions.jsonl"
export AURA_DEV_DIR="$scratch/dev" AURA_SECRETS_BACKEND=memory
summary="$out/summary.txt"
: > "$summary"
say() { printf '%s\n' "$*" | tee -a "$summary"; }
check() {  # check <name> <command...>: run it, keep its output, say whether it passed
  local name="$1"; shift
  if "$@" > "$out/$name.log" 2>&1; then say "PASS  $name"; else say "FAIL  $name (see $out/$name.log)"; fi
}

say "Aura PC proofs, commit $commit, $(date -u +%Y-%m-%dT%H:%M:%SZ)"
say "kernel: $(uname -r)   machine: $(uname -m)   distro: $(. /etc/os-release 2>/dev/null; echo "${PRETTY_NAME:-unknown}")"
if ! grep -qi microsoft /proc/version 2>/dev/null; then say "NOTE  this doesn't look like WSL: the proofs are about a WSL2 distro"; fi

# 1. The disk: the home folder is on ext4, and a Windows drive is refused by name.
check disk-home-accepted uv run --locked python -c '
from pathlib import Path
from aura import platform_paths as p
home = p.disk_problem(Path.home() / "Aura_Vault", "The Vault")
print("home:", home); assert home is None, home'
check disk-windows-drive-refused uv run --locked python -c '
from pathlib import Path
from aura import platform_paths as p
said = p.disk_problem(Path("/mnt/c/Users/Public/Aura_Vault"), "The Vault")
print(said); assert said and "/mnt" in said'
check settings-may-start uv run --locked python -c '
from aura.config import Settings
said = Settings.from_env().start_problem()
print("start_problem:", said); assert said is None, said'

# 2. The creation time: statx gives one on this disk, and a save by replacing gets a new one.
check creation-time uv run --locked python -c '
import os, time
from pathlib import Path
from aura import first_seen
folder = Path(os.environ["AURA_DATA_DIR"]); folder.mkdir(parents=True, exist_ok=True)
a = folder / "born-probe"; a.write_text("x"); first = first_seen.born_ns(a)
time.sleep(0.05); b = folder / "born-probe.tmp"; b.write_text("y"); os.replace(b, a); second = first_seen.born_ns(a)
print("first", first, "after a save by replacing", second); assert first and second and second > first'

# 3. The device number, written down so that two runs across a `wsl --shutdown` can be compared.
check device-number sh -c 'stat -c "device=%d  inode=%i  %n" "$HOME" && findmnt -no SOURCE,FSTYPE,UUID -T "$HOME"'
{ date -u +%Y-%m-%dT%H:%M:%SZ; cat "$out/device-number.log"; } >> "$out/device-number-history.log"  # every run, to compare

# 4. The machine, as package files name it.
check machine uv run --locked python -c '
import platform
from aura.governor import provenance
print("platform.machine():", platform.machine(), " provenance.MACHINE:", provenance.MACHINE)
assert provenance.MACHINE in ("x86_64", "aarch64")'

# 5. The keys: refused with no store named, and the scratch store says that it is one.
check secrets-refused-without-a-store env -u AURA_SECRETS_BACKEND uv run --locked python -c '
from aura import secrets
said = secrets.backend_problem(); print(said); assert said and "AURA_SECRETS_BACKEND=memory" in said'
check secrets-scratch-store-says-so uv run --locked python -c '
from aura import secrets
said = secrets.backend_notice(); print(said); assert said and "in memory" in said'

# 6. Removed files: beside the scratch Vault, by a rename that refuses to replace.
check removed-files uv run --locked python -c '
import os
from pathlib import Path
from aura import platform_paths as p
vault = Path(os.environ["AURA_VAULT_DIR"]); (vault / "_scratch").mkdir(parents=True, exist_ok=True)
assert p.removed_problem(vault) is None, p.removed_problem(vault)
src = vault / "_scratch" / "probe.md"; src.write_text("x")
there = p.removed_dir(vault); p.remove_to(src, there / "probe.md", was=str(src))
print((there / "probe.md").read_text(), p.removed_record(there).read_text())
src.write_text("y")
try:
    p.remove_to(src, there / "probe.md", was=str(src)); raise SystemExit("replaced something already removed")
except FileExistsError:
    print("a taken name is refused")'

# 7. The whole non-live suite, in this distro. This is the long one (ten to twenty minutes).
# The suite fakes Docker's answers itself and only needs to find a `docker` command. Where the distro
# has none, it gets the one the Mac's Linux image has: a stand-in that answers as Docker does when it
# is installed and not running.
if ! command -v docker >/dev/null 2>&1; then
  mkdir -p "$scratch/bin"
  printf '%s\n' '#!/bin/sh' 'echo "Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?" >&2' 'exit 1' > "$scratch/bin/docker"
  chmod 755 "$scratch/bin/docker"
  PATH="$scratch/bin:$PATH"
  say "NOTE  no docker in this distro: the suite runs with a stand-in that says Docker isn't running"
fi
check suite uv run --locked pytest -q -m "not live" --basetemp "/tmp/aura-pytest-pc-$commit" -p no:cacheprovider -rs
tail -n 3 "$out/suite.log" | tee -a "$summary"

say ""
say "Still to do by hand (docs/windows-pc-setup.md, section 5): the device number after a wsl --shutdown, the"
say "loopback port from Windows and from another machine, the token on standard input with interop off, the"
say "server's lifetime, an edit through \\\\wsl\$, and the hardened containers."
say "Logs are in $out/. Commit them to the windows branch and push."
if grep -q "^FAIL" "$summary"; then exit 1; fi
