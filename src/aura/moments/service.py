"""One local review session. Drafts disappear on dismissal, timeout or process exit."""

from pathlib import Path
from time import monotonic

from aura.moments.models import Kind, Moment
from aura.moments.store import Store


class Moments:
    def __init__(self, data: Path, vault: Path, clock=monotonic):
        self.store = Store(data, vault)
        self.clock = clock
        self._drafts: dict[str, tuple[float, Moment]] = {}

    def expire(self):
        now = self.clock()
        self._drafts = {key: pair for key, pair in self._drafts.items() if pair[0] > now}

    def pending(self):
        self.expire()
        return [item for _, item in self._drafts.values()]

    def clear_suggestions(self):
        self._drafts = {key: pair for key, pair in self._drafts.items() if pair[1].source == "local review"}

    def suggest(self, item, *, retaining=False):
        if (
            item.retention != "temporary"
            or (not retaining and len(self.pending()) >= 32)
            or item.id in self._drafts
        ):
            return
        self._drafts[item.id] = self.clock() + 900, item

    def create(self, kind: Kind, before: str, change: str) -> Moment:
        self.expire()
        item = Moment(
            kind=kind,
            previous_state=before,
            proposed_change=change,
            validation="inconclusive" if kind == "breakthrough" else "unconfirmed",
        )
        self._drafts[item.id] = self.clock() + 900, item
        return item

    def _draft(self, key, revision):
        self.expire()
        if key not in self._drafts or self._drafts[key][1].revision != revision:
            raise ValueError("Stale or expired review.")
        return self._drafts[key][1]

    def acknowledge(self, key: str, revision: int) -> Moment:
        item = self._draft(key, revision)
        if item.validation != "unconfirmed" or item.kind != "awe-ha":
            raise ValueError("Only an unconfirmed Awe-ha can be acknowledged.")
        item = item.advance(validation="acknowledged")
        self._drafts[key] = self._drafts[key][0], item
        return item

    def dismiss(self, key: str, revision: int):
        self._draft(key, revision)
        del self._drafts[key]

    def approve(self, key: str, revision: int) -> Moment:
        item = self._draft(key, revision).advance(retention="approved")
        with self.store.locked() as (fd, state):
            if key in state.removed or any(row.id == key for row in state.records):
                raise ValueError("Already decided.")
            state.records.append(item)
            self.store.commit(fd, state)
        del self._drafts[key]
        return item

    def records(self) -> list[Moment]:
        with self.store.locked() as (_, state):
            return state.records

    def delete(self, key: str, revision: int):
        with self.store.locked() as (fd, state):
            for row in state.records:
                if row.id == key and row.revision == revision:
                    state.records.remove(row)
                    state.removed.add(key)
                    self.store.commit(fd, state)
                    return
            raise ValueError("Missing or stale Moment.")
