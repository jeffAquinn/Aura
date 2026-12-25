#!/usr/bin/env bash
# Aura on Windows: start the server in the WSL2 distro for a proof on the PC, with scratch folders
# and the memory store for keys (docs/windows-pc-setup.md, section 5). Never a real Vault or key.
#
# It starts as the app will start it: the token is the first line of standard input, the server
# answers `AURA_READY port=N`, and it stops when standard input closes. So keep the pipe open for as
# long as the server should run. With AURA_SERVER_TOKEN set it takes the token from there and runs
# until it is stopped.
set -eu
cd "$(dirname "$0")/.."
scratch="$HOME/aura-scratch/server"
mkdir -p "$scratch"
export AURA_VAULT_DIR="$scratch/Vault" AURA_DATA_DIR="$scratch/data" AURA_AUDIT_LOG="$scratch/logs/actions.jsonl"
export AURA_DEV_DIR="$scratch/dev" AURA_SECRETS_BACKEND=memory
exec uv run --locked aura-server
