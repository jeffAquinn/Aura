#!/bin/zsh
# What Aura reads from the Vault, brought level with the commit just made (tickets F1, F3 and F4 of
# sop-md-audit.md): the source mirror, the code packets, then the index of specs. Run it after a commit;
# `scripts/verify.sh` fails while the mirror or a packet is behind HEAD. To have git run it by itself:
#   ln -s ../../scripts/after-commit.sh .git/hooks/post-commit
# It writes only inside ~/Documents/Aura_Vault, and does nothing where there is no Vault.
set -eu
cd "${0:A:h}/.."
[[ -d "$HOME/Documents/Aura_Vault/Aura/docs/specs" ]] || exit 0
uv run python scripts/source-mirror.py
uv run python scripts/spec-packets.py
uv run python scripts/spec-index.py
