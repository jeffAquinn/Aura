"""Aura's hands: the toolbox the agent loop is given, and how each tool presents itself."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from langchain_core.tools import BaseTool

from aura.audit import AuditLog
from aura.capabilities import (
    BY_NAME,
    CAPABILITIES,
    Capability,
    check_registered,
    may_arrive,
    skill_capability,
)
from aura.capabilities import (
    rows as capability_rows,
)
from aura.changes import CHANGES_FOLDER, ChangeStore
from aura.config import Settings
from aura.connections import Connections
from aura.connections.actions import PRIVATE_READS, connection_tools
from aura.connections.discord import DiscordConnection
from aura.connections.google import GoogleConnection
from aura.connections.live import DiscordGateway, Inbox, LiveMessages, SlackSocket
from aura.connections.slack import SlackConnection
from aura.corrections import FILE as CORRECTIONS_FILE
from aura.corrections import CorrectionStore
from aura.corrections import install as install_corrections
from aura.events import emit
from aura.identity import IdentityStore
from aura.masking import Masker
from aura.state import StateStore
from aura.tools.identity import identity_tools
from aura.tools.sandbox import Sandbox, sandbox_tools
from aura.tools.vault import Vault, VaultError, vault_tools
from aura.tools.voice import voice_tools
from aura.tools.web import WebReading, WebSearch, reading_tools, web_tools
from aura.wisdom import OmlxEmbedder, WisdomIndex
from aura.wisdom import install as install_wisdom

if TYPE_CHECKING:  # imported lazily in from_settings (they import this package themselves)
    from aura.developer.workflow import Developer
    from aura.governor.continuous import ContinuousAudit
    from aura.governor.workshop import Workshop
    from aura.secrets import Secrets
    from aura.skills import SkillManager
from aura import speech
from aura.voice import VoiceStore

log = logging.getLogger(__name__)

__all__ = ["NEEDS_APPROVAL", "PRIVATE_READS", "Toolbox", "emit", "status_line"]

# Derived from the Capability Registry (src/aura/capabilities.py), where each tool's floor is
# written once. NEEDS_APPROVAL: the tools whose every call shows an approval card (R1 floors: code
# runs, vault changes, persona changes, Developer work, sending and posting).
NEEDS_APPROVAL = tuple(c.name for c in CAPABILITIES if c.floor == "ask")
# Approvals that may be edited on the card before approving: tool -> the fields the user may change.
EDITABLE: dict[str, tuple[str, ...]] = {c.name: c.editable for c in CAPABILITIES if c.editable}
GROUP = {c.name: c.label for c in CAPABILITIES}


def status_line(tool_name: str, args: dict) -> str:
    """e.g. "[Tool: File_System_Tool] Reading 'budget.csv'..." (from the tool's Registry row; an
    installed skill's row is the one its manifest gives, as in skill_capability)."""
    row = BY_NAME.get(tool_name)
    if row is None and tool_name.startswith("skill_"):
        row = skill_capability(tool_name[len("skill_"):], {})
    if row is None:
        return f"[Tool: {tool_name}] Working..."
    doing = row.doing(args)
    return f"[Tool: {row.label}] {doing}" if doing else ""


def _open_chat_file(vault: Any, state: Any) -> set[str]:
    """The saved copy of the Mac conversation being held, as a vault path: a search leaves it out,
    because it holds the words of the request itself."""
    from aura.chats import ChatArchive

    chat = state.get_meta("chat:mac") or state.get_meta("conversation:mac")
    path = ChatArchive(vault.root)._find(chat) if chat else None
    return {vault.rel(path)} if path is not None else set()


@dataclass
class Toolbox:
    audit: AuditLog
    vault: Vault
    search: WebSearch
    sandbox: Sandbox
    identity: IdentityStore
    voice: VoiceStore
    skills: SkillManager
    workshop: Workshop
    continuous: ContinuousAudit
    secrets: Secrets
    developer: Developer
    connections: Connections  # tools via connection_tools (Gemma's floors, taint and framing)
    tools: list[BaseTool] = field(default_factory=list)
    live: LiveMessages = field(default_factory=LiveMessages)  # live messages: started by the server only
    state: StateStore = field(default_factory=lambda: StateStore(None))  # turns, approvals, builds, vault tasks
    masker: Masker = field(default_factory=Masker)  # secrets out of tool output, audit entries and replies
    skill_rows: list[Capability] = field(default_factory=list)  # the loaded skills' rows, as of all_tools()
    # Tools from outside that arrive at run time, each with a row of its own (a custom server's, from Sprint 7
    # phase 2): a source gives (tool, row) pairs at every rebuild, as the skills give theirs.
    sources: list[Callable[[], Iterable[tuple[BaseTool, Capability]]]] = field(default_factory=list)
    added_rows: list[Capability] = field(default_factory=list)  # their rows, as of all_tools()
    skill_state: tuple[tuple[str, str], ...] = ()  # the loaded skills' (name, digest), as of all_tools()
    local_server: Any = None  # Aura's llama-server (aura.llama_server), set by the server only
    plans: Any = None  # aura.plans.PlanStore: plans in state.sqlite, a copy in _scratch/Plans/
    registered: frozenset[str] = frozenset()  # the tool names the agent was last built with (set by Aura)
    tool_prints: dict[str, str] = field(default_factory=dict)  # each tool's fingerprint then, and the model
    answering: Callable[[], str] = str  # answering: what a limit was met with (resolution.py)
    resolution: Any = None  # aura.resolution.ResolutionStore: what finished plans taught, approved by the user
    creations: Any = None  # aura.creations.CreationStore: a record for each thing the user is making (stage J)
    journey_private: Any = None  # (messages) -> bool: has this turn, or this conversation, read private data?
    journey_cloud: Any = None  # () -> bool: does the answering model run somewhere other than this Mac?
    journey_wisdom_only: Any = None  # (messages) -> bool: are Wisdom's passages the only private data this conversation holds?
    # () -> str: the id of the chat the user has open, as it is saved. A saved chat that is opened again runs as a
    # new conversation under its old id (server.py chat_id), and its project must still be found. None: the
    # conversation's own id (a terminal chat, a test).
    journey_chat: Any = None
    scout: Any = None  # aura.scout.Scout: the read-only report of what to improve next
    librarian: Any = None  # aura.librarian.Librarian: each finished skill build's record as a Knowledge note
    permissions: Any = None  # aura.permissions.PermissionStore: the user's Off / Ask / Allowed for each capability
    concepts: Any = None  # aura.concepts.ConceptStore: the Concept Ledger, approved by the user
    shelf: Any = None  # aura.shelf_index.ShelfIndex: the Best Practices shelf's Guides and Notes
    lineage: Any = None  # aura.lineage.Lineage: who used which file version, and what came of it (T4)
    mcp: Any = None  # connections.mcp_host.McpHost: the custom servers' tools, one of `sources`
    pins: Any = None  # connections.mcp_pins.PinStore: the custom servers the user approved, and their pins
    containment: Any = None  # aura.containment.Containment: stops work by its name in those records (T5)
    reading: WebReading | None = None  # read_page, map_site, crawl_site: the Web Reader behind site grants
    _checkpointer: Any = field(default=None, repr=False)

    def checkpointer(self) -> Any:
        """The durable conversation memory (LangGraph's SQLite checkpointer), shared by every Aura
        on this toolbox; each keeps its own conversation (thread) in it."""
        if self._checkpointer is None:
            import sqlite3

            from langgraph.checkpoint.sqlite import SqliteSaver

            path = self.state.path.with_name("conversations.sqlite") if self.state.path else None
            conn = sqlite3.connect(str(path) if path else ":memory:", check_same_thread=False)
            if path:
                conn.execute("PRAGMA journal_mode = WAL")
            saver = SqliteSaver(conn)
            saver.setup()  # creates or migrates its own tables (idempotent)
            from aura.lineage import guard_checkpointer, holder

            def held(thread: str) -> bool:  # T4d: an affected conversation's stored state doesn't load
                policy = self.vault.policy()
                if self.lineage is None:  # no records is never "nothing is affected": any hold holds it
                    return policy.restricted
                return self.lineage.blocks(holder("thread", thread), policy)

            guard_checkpointer(saver, held)
            self._checkpointer = saver
        return self._checkpointer

    def fingerprint(self, about: str) -> str:
        """How the thing a limit was met with looks now: its tool, the tools there are (for a gap) or the model."""
        kind, _, name = about.partition(":")
        if kind == "tool":
            return self.tool_prints.get(name, "gone")
        if kind == "gap":
            return hashlib.sha256("\n".join(sorted(self.registered)).encode()).hexdigest()[:16]
        return self.answering()

    def all_tools(self, seen: Any = None) -> list[BaseTool]:
        """The built-in tools, every approved and enabled skill, and the tools of whatever is
        connected (all re-read on each rebuild). `seen`: the user's settings as the caller read them
        for this rebuild (PermissionStore.snapshot); with none they are read here."""
        return self.fresh(seen)[0]

    def fresh(self, seen: Any = None) -> tuple[list[BaseTool], Any]:
        """The tools, and the reading of the user's settings they were filtered by. The settings are read
        after the tools and their rows are gathered: a setting for a row that arrives at run time (a custom
        server's tool) can only be applied once that row is there (code review, 2026-12-24: taken first, a
        custom tool the user had turned off loaded again after a restart)."""
        loaded = self.skills.loaded()  # one scan of the skill folders for both
        tools = [*self.tools, *self.skills.tools(loaded=loaded), *connection_tools(self.connections, self.live.inbox)]
        self.skill_rows = self.skills.capabilities(loaded)
        self.skill_state = tuple((s.name, s.digest) for s in loaded)  # a re-approved skill changes its digest
        arrived, self.added_rows = self._arrived({t.name for t in tools})
        tools += arrived
        check_registered((t.name for t in tools), self.run_rows)  # no row: no known floor
        if self.permissions is not None:  # Sprint 7: a tool the user turned off isn't loaded, for any agent built from this
            seen = seen or self.permissions.snapshot()
            tools = [t for t in tools if t.name not in seen.off]
        return tools, seen

    @property
    def run_rows(self) -> list[Capability]:
        """The rows that aren't in the code's table: the loaded skills' and those that arrived, as of all_tools()."""
        return [*self.skill_rows, *self.added_rows]

    def _arrived(self, taken: set[str]) -> tuple[list[BaseTool], list[Capability]]:
        """The tools the sources give now, each with its row. One that may not arrive (capabilities.may_arrive)
        is left out and audited, and so is everything from a source that fails: nothing from outside can
        take a name, drop a floor or stop Aura's own tools loading."""
        tools: list[BaseTool] = []
        rows: list[Capability] = []
        taken = set(taken)
        for source in self.sources:
            try:
                pairs = list(source())
            except Exception as error:  # noqa: BLE001 - whatever a source does, the rest still loads
                self.audit.record("runtime_source_failed", error=type(error).__name__)
                continue
            for tool, row in pairs:
                why = may_arrive(getattr(tool, "name", ""), row, taken)
                if why:
                    self.audit.record("runtime_tool_refused", tool=str(getattr(tool, "name", ""))[:80], why=why)
                    continue
                taken.add(tool.name)
                tools.append(tool)
                rows.append(row)
        return tools, rows

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        search: WebSearch | None = None,
        sandbox: Sandbox | None = None,
        run_suite: bool = True,
        secrets: Secrets | None = None,
        container: Any = None,
    ) -> Toolbox:
        from aura.holds import HoldStore
        from aura.holds import install as install_first_seen
        from aura.lineage import Lineage
        from aura.secrets import Secrets

        audit = AuditLog(settings.audit_log)
        secrets = secrets or Secrets(audit_record=audit.record)
        masker = audit.masker = Masker.for_secrets(secrets)
        state = StateStore(settings.data_dir / "state.sqlite")
        holds = HoldStore(settings.data_dir, settings.vault_dir)
        install_first_seen(holds.seen)  # decision 6 off the Mac: the writers record where their files begin
        holds.lineage = lineage = Lineage(settings.data_dir, settings.vault_dir)  # T4: holds reach descendants
        vault = Vault(settings.vault_dir, audit, project=settings.project_sandbox_dir.name, holds=holds)
        vault.own_traces = lambda: _open_chat_file(vault, state)
        vault.dropped.private_dirs = (settings.data_dir,)  # a dropped file there is refused (T2)
        vault.changes = ChangeStore(settings.data_dir / CHANGES_FOLDER, audit)  # Trust Ledger B1
        vault.corrections = CorrectionStore(settings.data_dir / CORRECTIONS_FILE)  # B3: fences and prompts
        install_corrections(vault.corrections)
        # Wisdom applied by relevance (2026-12-13): every prompt builder retrieves from the fenced notes.
        install_wisdom(WisdomIndex(settings.vault_dir, settings.data_dir, vault.corrections,
                                   embedder=OmlxEmbedder(settings.omlx_url), audit=audit, holds=holds))
        # This is a one-time seed, never a sync.  From this point on all code edits target the
        # vault's copy; the running checkout and its Git repository remain read-only to Aura.
        try:
            vault.seed_project_copy(settings.project_dir)
        except (VaultError, OSError) as error:  # tried again at the next start: no copy is better than one with a gap
            if settings.project_dir.resolve().is_relative_to(settings.vault_dir.resolve()):
                raise  # a wrong setting, which no start mends: the source must be outside the Vault
            log.warning("the Vault's project copy couldn't be made: %s", error)
            with suppress(OSError):
                audit.record("project_sandbox_failed", error=str(error)[:200])
        # Tavily's key: the Keychain's (Settings → Keys) wins, so a key replaced there stays replaced
        # after a restart; .env's is only a fallback from before Sprint 6.
        search = search or WebSearch(secrets.get("tavily_api_key") or settings.tavily_api_key, audit)
        sandbox = sandbox or Sandbox(
            settings.sandbox_image, settings.vault_dir, settings.sandbox_timeout, audit
        )
        sandbox.holds = holds
        identity = IdentityStore(settings.data_dir, audit)
        voice = VoiceStore(settings.data_dir, audit, neural=speech.catalog())
        tools = [
            *vault_tools(vault),
            *web_tools(search),
            *sandbox_tools(sandbox, emit_status=lambda s: emit({"status": f"[Tool: Code_Interpreter_Tool] {s}"})),
            *voice_tools(voice),
            *identity_tools(identity),
        ]
        from aura.developer.container import DevContainer
        from aura.developer.workflow import Developer
        from aura.governor.continuous import ContinuousAudit, installed_packages
        from aura.governor.workshop import Workshop
        from aura.hol import BUILTIN_FILES, BUILTIN_NAME
        from aura.skills import SkillManager, migratable
        from aura.tools.chats import chat_tools
        from aura.tools.developer import developer_tools
        from aura.tools.workshop import workshop_tools

        skills = SkillManager(settings.skills_dir, settings.data_dir, sandbox, audit, vault_dir=settings.vault_dir)
        own = settings.project_dir / "skills"  # Aura's own sources, outside the Vault
        outside = not own.resolve().is_relative_to(settings.vault_dir.resolve())  # nothing in the Vault proves anything about the Vault
        sources: dict[str, Any] = {}
        with suppress(OSError):  # a folder that can't be listed proves nothing, and is no reason to stop the start
            if outside and own.is_dir() and not own.is_symlink():
                sources = {p.name: p for p in own.iterdir() if p.is_dir() and not p.is_symlink()}
        skills.vouch(sources | {BUILTIN_NAME: BUILTIN_FILES})
        # Older Aura versions kept the live registry beside the source checkout. Bring only
        # missing skills whose exact content was approved into the Vault; never overwrite a user's
        # Vault-local version or copy unaudited code out of the pending Inbox workflow.
        if settings.project_sandbox_dir.is_dir():  # else the copy failed above, and a folder made here would pass for it
            vault.migrate_skill_registry(settings.project_dir, migratable(skills.approvals()))
        workshop = Workshop(settings, skills, sandbox, audit, run_suite=run_suite)
        continuous = ContinuousAudit(skills, audit, settings.data_dir / "continuous_audit.json", agents=workshop.agents,
                                     own=installed_packages)  # Aura's own packages too: what this Python has
        dev_container = container or DevContainer(sandbox, secrets, audit)
        developer = Developer(settings, workshop, dev_container, secrets, audit, state=state, masker=masker)
        # Security T4i-4: builds and what the Workshop copies for them are on record, under the same holds.
        workshop.records = workshop.agents.records = lineage
        developer.policy = vault.policy
        from aura.developer.web_reader import WebReader
        from aura.tools.egress import SiteGrants

        # The Web Reader: one per Aura process, shared by Aura's tools, Neo, Trinity and the Workshop.
        # Approved hosts live in the data folder, never the Vault (ruling D6).
        reading = WebReading(WebReader(dev_container, audit) if isinstance(dev_container, DevContainer) else None,
                             SiteGrants(settings.data_dir / "approved_sites.json", record=audit.record), audit)
        if getattr(reading, "reader", None) is not None:
            reading.reader.records = lineage  # T4j: an address sent to a site is on the outbound ledger
        tools += reading_tools(reading)
        tools += workshop_tools(workshop, developer)
        tools += developer_tools(developer, vault)
        from aura.chats import UNLINKED, ChatGuard
        from aura.transcripts import TranscriptStore

        # T4e: one guard for saved chats. The Vault asks it about a chat's file; the search tool about a chat.
        vault.chats = ChatGuard(vault.policy, lineage, lambda chat: state.record(UNLINKED, chat) is not None)
        tools += chat_tools(vault.root, masker.mask, TranscriptStore(state, masker.mask), guard=vault.chats)
        slack, discord = SlackConnection(secrets, audit), DiscordConnection(secrets, audit)
        connections = Connections(GoogleConnection(secrets, audit), slack, discord)
        for connection in connections.all.values():
            connection.records = lineage  # Security T4j: what is sent to a connected service is on the outbound ledger
        search.records = lineage
        inbox = Inbox()
        live = LiveMessages(inbox, SlackSocket(slack, inbox), DiscordGateway(discord, inbox))
        box = cls(audit, vault, search, sandbox, identity, voice, skills, workshop, continuous, secrets, developer,
                  connections, tools, live, state, masker)  # fmt: skip
        box.reading = reading
        from aura.tools.models import model_tools

        # What llama-server has loaded: the server sets local_server after the toolbox is built.
        box.tools += model_tools(settings, lambda: getattr(box.local_server, "model", None), vault.root)
        from aura.intent_plans import IntentPolicy
        from aura.plans import PlanStore, copy_folder
        from aura.resolution import FILE as RESOLUTION_FILE
        from aura.resolution import ResolutionStore
        from aura.tools.plans import plan_tools

        box.plans = PlanStore(state, audit, copy_dir=copy_folder(vault.root), mask=masker.mask)
        box.plans.intent_policy = IntentPolicy(settings, skills, audit, state, box.vault)
        box.tools += plan_tools(box.plans, lambda: set(box.registered), box.vault, settings.success_agreement)
        # What finished plans taught (resolution-design.md): the user's approved entries only.
        box.resolution = ResolutionStore(settings.data_dir / RESOLUTION_FILE, audit, vault_root=vault.root,
                                         embedder=OmlxEmbedder(settings.omlx_url), plans=box.plans.finished,
                                         fingerprint=box.fingerprint, mask=masker.mask)
        box.plans.on_ended = box.resolution.finished
        # Security T4f: plans and what they taught follow the holds, through the lineage records.
        box.plans.records = box.resolution.records = lineage
        box.plans.policy = box.resolution.policy = vault.policy
        vault.derived = (box.plans.copy_held, box.resolution.files_held)  # their Vault copies, asked about by the Vault
        # Stage J: a record for each thing the user is making (creations.py). In state.sqlite only, and
        # under the holds as a plan is.
        from aura.creations import CreationStore

        box.creations = CreationStore(state, audit, mask=masker.mask)
        box.creations.records, box.creations.policy = lineage, vault.policy
        # Its one tool. Until Aura's brain says otherwise (brain.py sets both), a turn counts as having read
        # private data by the table's own private reads, and the model counts as a cloud one: the safe side.
        from aura.connections.actions import turn_is_tainted
        from aura.tools.journey import journey_tools

        box.journey_private = turn_is_tainted
        box.journey_cloud = lambda: True
        box.journey_wisdom_only = lambda messages: False  # until a brain says otherwise: every mark is the wide one
        box.tools += journey_tools(box.creations, vault.root, lineage, lambda messages: box.journey_private(messages),
                                   lambda: box.journey_cloud(), lambda: box.journey_chat() if box.journey_chat else None,
                                   lambda messages: box.journey_wisdom_only(messages))
        # The Librarian (Sprint 8, librarian.py): each finished skill build's record as a note in Knowledge/Builds,
        # with an index. A note is on the lineage records as its build's, and isn't written under a hold on it.
        from aura.librarian import Librarian

        box.librarian = developer.librarian = Librarian(vault.root, settings.data_dir / "builds", audit, mask=masker.mask)
        box.librarian.records, box.librarian.policy = lineage, vault.policy
        vault.derived = (*vault.derived, box.librarian.note_held)  # a note of a build whose history is unknown
        # Permissions (Sprint 7, phase 1; permissions.py): the user's own setting for each row of the Registry, in
        # the data folder. Only the app's routes change it; no tool reads or writes it.
        from aura.permissions import ALLOWED, NOT_CHECKED, PermissionStore

        box.permissions = PermissionStore(
            settings.data_dir, audit, lambda: capability_rows(box.run_rows), state=state,
            held=lambda: bool(vault.policy().restricted),
            connected=lambda: [*(t.name for t in connection_tools(box.connections, box.live.inbox)),
                               *(row.name for row in box.added_rows)])
        vault.checks_refused = lambda: "" if box.permissions.setting("read_file") == ALLOWED else NOT_CHECKED
        # The Improvement Scout (improvement-scout-design.md): a read-only, ranked report of what Aura's own code and
        # records suggest improving next. It is made after the daily deep pass, and after the first pass when there is
        # none yet. It is given plain data: ids, names and counts, never a session's or a plan's text.
        from aura.scout import Scout

        def _finding_uses() -> dict[str, int]:
            """By finding: on how many different tickets Neo was given it. One ticket's turns are one use, and
            the log is read a line at a time (a line that isn't an entry is skipped)."""
            tickets: dict[str, set[str]] = {}
            for row in audit.scan():
                if row.get("event") == "resolution_used" and row.get("where") == "neo" and isinstance(row.get("entries"), list):
                    for entry in row["entries"]:
                        tickets.setdefault(str(entry), set()).add(str(row.get("ticket") or ""))
            return {entry: len(on) for entry, on in tickets.items()}

        def _shown_uses() -> dict[str, int]:
            shown = set(box.resolution.scout_view()["findings"])  # only findings that can be used now
            return {entry: count for entry, count in _finding_uses().items() if entry in shown}

        # Resolution says which ids may be told: none that a hold reaches, none from a stopped session.
        box.scout = Scout(settings.project_dir, settings.data_dir, audit, vault_root=vault.root,
                          own=lambda: continuous.state()["own"], rounds=lambda: box.resolution.scout_view()["rounds"],
                          used=_shown_uses, resting=lambda: box.resolution.scout_view()["resting"])
        def _after_audit(kind: str) -> None:
            """The report follows a daily pass that finished, and the first pass when there is none yet. A pass
            that failed is tried again every ten minutes: the report is not remade each time."""
            if box.scout.made() is None or (kind == "deep" and continuous.state()["last_error"] is None):
                box.scout.run()

        continuous.after = _after_audit
        # Reflective Synthesis (reflective-synthesis.md): the user's approved concepts and the shelf, for complex turns.
        from aura.concepts import FILE as CONCEPTS_FILE
        from aura.concepts import ConceptStore, concept_tools
        from aura.shelf_index import ShelfIndex

        box.concepts = ConceptStore(settings.data_dir / CONCEPTS_FILE, audit, vault_root=vault.root, mask=masker.mask)
        box.concepts.records, box.concepts.policy = lineage, vault.policy  # Security T4h
        vault.derived = (*vault.derived, box.concepts.copy_held)
        box.shelf = ShelfIndex(vault.root, holds=holds)
        box.lineage = lineage
        # Custom servers (Sprint 7 phase 2a; connections/mcp_host.py): their approved tools arrive at each rebuild
        # with rows of their own. None is approved until the user adds a server in Settings, Connections.
        from aura.connections.mcp_host import McpHost
        from aura.connections.mcp_pins import PinStore

        box.pins = PinStore(settings.data_dir, audit)
        box.mcp = McpHost(audit, box.pins.servers, records=lineage)  # only what is approved and still matches its pins
        box.sources.append(box.mcp.source)
        box.mcp.on_changed = box.pins.pause  # a pinned definition changed: paused until the user approves it again
        # A server's token (R6): in the Keychain under the connection's id, read at each connect, masked like every key.
        from aura.secrets import connection_token

        box.mcp.token = lambda server_id: secrets.get(connection_token(server_id))
        secrets.connections = lambda: {*(r.id for r in box.pins.records()),
                                       *(t.skill for t in workshop.connection_reviews(open_only=False))}
        workshop.secrets, workshop.masker = secrets, masker
        continuous.recheck_connections = box.mcp.recheck
        workshop.mcp, workshop.pins = box.mcp, box.pins
        workshop.held = lambda: bool(vault.policy().restricted)
        from aura.containment import Containment

        box.containment = Containment(state, audit)  # Security T5-3: the server adds the turn and the sessions
        box.containment.developer, box.containment.plans = developer, box.plans
        box.containment.records, box.containment.policy = lineage, vault.policy  # the hold is asked at each last step too
        developer.containment = box.containment
        lineage.stopped = box.containment.stopped_now  # T5-4: every recorded step asks whether its work was stopped
        box.tools += concept_tools(box.concepts)
        return box
