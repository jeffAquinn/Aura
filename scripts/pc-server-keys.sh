#!/usr/bin/env bash
# Aura on Windows: start the server in the WSL2 distro as the app starts it, with scratch folders
# and the app's own store for keys (the Windows design, section 5). The keys are in Windows
# Credential Manager, held by the app, and the server asks for one over the pipe the app started it
# with. Never a real Vault: the folders are the scratch ones scripts/pc-server-scratch.sh uses.
#
# Only the app can start it this way: the store is reached over the app's pipe, so with a token
# in AURA_SERVER_TOKEN, or from a terminal, the server says there is no store and stops.
set -eu
cd "$(dirname "$0")/.."
scratch="$HOME/aura-scratch/server"
mkdir -p "$scratch"
export AURA_VAULT_DIR="$scratch/Vault" AURA_DATA_DIR="$scratch/data" AURA_AUDIT_LOG="$scratch/logs/actions.jsonl"
export AURA_DEV_DIR="$scratch/dev" AURA_SECRETS_BACKEND=app
exec uv run --locked aura-server
