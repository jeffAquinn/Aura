"""Refresh the marked state section of the Vault's Map of the Ascent now (ticket F5).

    uv run python scripts/refresh-map.py

The server does the same shortly after launch and once a day. Only the section between the
`aura:map-state` markers is rewritten: file counts and last-changed dates per part.
"""

from __future__ import annotations

from aura.audit import AuditLog
from aura.config import Settings
from aura.tools import vault_map
from aura.tools.vault import Vault

if __name__ == "__main__":
    settings = Settings.from_env()
    print(f"{vault_map.MAP}: {vault_map.refresh(Vault(settings.vault_dir, AuditLog(settings.audit_log)))}")
