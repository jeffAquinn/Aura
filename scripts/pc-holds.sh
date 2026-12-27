#!/usr/bin/env bash
# Aura on Windows: the owner command (python -m aura.holds) against the scratch folders the app's
# server uses (scripts/pc-server-keys.sh), so a hold placed here is the one that server reads.
# Run it yourself, in a terminal in the WSL2 distro; it has no other way in.
#
#   scripts/pc-holds.sh enrol            enrol the key the app's Owner check shows (once)
#   scripts/pc-holds.sh flag <file>      place a hold
#   scripts/pc-holds.sh list
#   scripts/pc-holds.sh release <case>
#
# Each prints a challenge. Paste it into the app's Owner check, answer with Windows Hello, and
# paste the answer back here. Never a real Vault: these are the scratch folders.
set -eu
cd "$(dirname "$0")/.."
scratch="$HOME/aura-scratch/server"
export AURA_VAULT_DIR="$scratch/Vault" AURA_DATA_DIR="$scratch/data" AURA_AUDIT_LOG="$scratch/logs/actions.jsonl"
export AURA_DEV_DIR="$scratch/dev"
exec uv run --locked python -m aura.holds "$@"
