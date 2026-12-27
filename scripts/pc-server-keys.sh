#!/usr/bin/env bash
# Aura on Windows: start the server in the WSL2 distro as the app starts it, with scratch folders
# and the app's own store for keys (the Windows design, section 5). The keys are in Windows
# Credential Manager, held by the app, and the server asks for one over the pipe the app started it
# with. Never a real Vault: the folders are the scratch ones scripts/pc-server-scratch.sh uses.
#
# Only the app can start it this way: the store is reached over the app's pipe, so with a token
# in AURA_SERVER_TOKEN, or from a terminal, the server says there is no store and stops.
#
# The server replaces this shell (exec), and uv is not left running above it: a process that stays
# there keeps the app's pipe open on its own descriptors 0 and 1, where a child of the server's
# could open it through /proc. The server closes its own to that (app_pipe.take_over).
set -eu
cd "$(dirname "$0")/.."
scratch="$HOME/aura-scratch/server"
mkdir -p "$scratch"
export AURA_VAULT_DIR="$scratch/Vault" AURA_DATA_DIR="$scratch/data" AURA_AUDIT_LOG="$scratch/logs/actions.jsonl"
export AURA_DEV_DIR="$scratch/dev" AURA_SECRETS_BACKEND=app
# uv reads nothing of the app's: the token is already waiting on descriptor 0, for the server alone.
uv sync --locked --quiet </dev/null 1>&2
exec .venv/bin/aura-server
