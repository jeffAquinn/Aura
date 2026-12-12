"""On-screen names (display-names.md): one editable table, `names.json` at the project root, read here and
by the app. Code refers only to stable keys (today's internal ids: `neo`, `agent_smith`, `the_one`, …), so
editing a name changes what is shown and nothing else. No decision, permission, path, log event, stored
value or wire marker may read a display name.

A missing or broken table, or a bad entry in it, falls back to the defaults below (logged, never fatal).
The defaults are the fallback only: the user edits `names.json`, and a test checks that the file and the
defaults hold the same keys (not the same names), so an edit never fails the build. The app keeps the same
defaults. The agents' role titles also appear as `NeoRole.personality` in neo_agents.py, which the models
read; ticket N2 shows them on screen through this table.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aura.config import PROJECT_DIR

log = logging.getLogger(__name__)

# The folder the app launches the server from: AURA_PROJECT_DIR when set, as config.Settings reads it.
TABLE = Path(os.environ.get("AURA_PROJECT_DIR", str(PROJECT_DIR))).expanduser() / "names.json"

DEFAULTS: dict[str, Any] = {
    "agents": {
        "neo": {"name": "Create", "image": "Neo"},
        "trinity": {"name": "Trinity", "image": "Trinity"},
        "morpheus": {"name": "Guide", "symbol": "signpost.right"},
        "tank": {"name": "Guardian", "symbol": "lock.shield"},
        "apoc": {"name": "Filter", "symbol": "line.3.horizontal.decrease.circle"},
        "mouse": {"name": "Analyst", "symbol": "point.3.connected.trianglepath.dotted"},
        "switch": {"name": "Dispatcher", "symbol": "arrow.triangle.branch"},
        "dozer": {"name": "Chronicler", "symbol": "book.closed"},
        "agent_smith": {"name": "Adversary", "symbol": "scope"},
        "agent_jones": {"name": "Auditor", "symbol": "checkmark.seal"},
        "agent_brown": {"name": "Boundary Keeper", "symbol": "hand.raised"},
    },
    "belief": {"low": "Low", "medium": "Medium", "high": "High", "the_one": "Full Approval"},
    "terms": {"oracle": "architect", "workflow": "Create"},
}


def key(label: str) -> str:
    """An agent's code label ("Agent Smith") as its table key ("agent_smith")."""
    return label.strip().lower().replace(" ", "_")


@dataclass(frozen=True)
class Names:
    table: dict[str, Any]

    def agent(self, label: str) -> str:
        """The on-screen name for an agent's key or code label; an unknown one is shown as given."""
        return self.table["agents"].get(key(label), {}).get("name", label)

    def belief(self, level: str) -> str:
        return self.table["belief"].get(level, level)

    def term(self, name: str) -> str:
        return self.table["terms"].get(name, name)


def _merged(raw: Any) -> dict[str, Any]:
    """The defaults with every well-formed entry of `raw` laid over them; anything else is ignored."""
    table = copy.deepcopy(DEFAULTS)
    if not isinstance(raw, dict):
        log.warning("names.json isn't a JSON object: the default names are used")
        return table
    for section in ("belief", "terms"):
        part = raw.get(section)
        if not isinstance(part, dict):
            continue
        for name, shown in part.items():
            if name in table[section] and isinstance(shown, str) and shown.strip():
                table[section][name] = shown.strip()
            else:
                log.warning("names.json: %s.%s ignored (an unknown key or not a name)", section, name)
    agents = raw.get("agents")
    for name, entry in agents.items() if isinstance(agents, dict) else ():
        if name not in table["agents"] or not isinstance(entry, dict):
            log.warning("names.json: agents.%s ignored (an unknown agent or not an object)", name)
            continue
        for field in ("name", "symbol", "image"):
            value = entry.get(field)
            if isinstance(value, str) and value.strip():
                table["agents"][name][field] = value.strip()
            elif field in entry:
                log.warning("names.json: agents.%s.%s ignored (not a name)", name, field)
    return table


def load(path: Path = TABLE) -> Names:
    """The table at `path`, over the defaults. Never raises."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))  # an editor may add a byte-order mark
    except FileNotFoundError:
        log.info("no names.json at %s: the default names are used", path)
        raw = {}
    except Exception as error:  # noqa: BLE001 — never raises: OSError, bad JSON, RecursionError on deep nesting
        log.warning("names.json at %s can't be read (%s): the default names are used", path, error)
        raw = {}
    return Names(_merged(raw))


_lock = threading.Lock()
_names: Names | None = None


def names() -> Names:
    """The shared table, loaded once (at the server's start, or on first use)."""
    global _names
    with _lock:
        if _names is None:
            _names = load()
        return _names


def reload(path: Path = TABLE) -> Names:
    """Read the table again (tests, and after the user edits it)."""
    global _names
    with _lock:
        _names = load(path)
        return _names
