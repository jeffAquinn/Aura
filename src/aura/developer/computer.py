"""Neo's computer use: HOL Phase 5, the Security boundary (Aura/docs/specs/phase5-neo-computer-use-design.md).

The user's decisions (2026-12-02): approval is per session, scope is the apps the user names, and
browser use stays in ChatView. Neo's container still has no route to this Mac. A request travels as
a file:

    Neo's MCP tool (computer_mcp.py, in the container)
      -> /aura-computer/requests/<id>.json          (a per-run folder, mounted only while approved)
      -> ComputerBridge (here, on the server): grant, scope and rate checks; every action audited
      -> ActionQueue -> Aura.app, which long-polls, re-checks the scope, and acts
      -> /aura-computer/responses/<id>.json

Each HOL session's grant lives here, on the server. Revoke refuses at once, including requests
already waiting for the app. Since 2026-12-04 (the user's choice) an approval stands for later
sessions until the user revokes it: StandingGrant keeps the approved apps in Aura's data folder, and
each new session starts approved for them.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import stat
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any

from aura.display_names import names

STATES = ("unavailable", "requested", "approved", "revoked")
MOVES = {("unavailable", "requested"), ("requested", "approved"), ("requested", "unavailable"),
         ("approved", "revoked"), ("revoked", "unavailable")}
TOOLS = ("list_windows", "screenshot", "click", "type_text", "key", "scroll")
MAX_REFUSALS_SHOWN = 5  # refusals of one turn that are recorded one by one (as skill_tool's): then their count
PER_SECOND = 2  # rate cap (design Q3): actions in any one second
PER_SESSION = 600  # and in a whole session
MAX_TEXT = 2_000
ACTION_TIMEOUT = 30.0  # seconds the bridge waits for Aura.app to act
MAILBOX = "computer"  # the per-run folder, mounted at /aura-computer
INSIDE = "/aura-computer"

# Browser use stays in ChatView (the user's decision); Aura itself, settings, shells and password
# managers are never Neo's to drive (design §4, Q2).
EXCLUDED = {
    "com.apple.Safari": "a browser (browser use stays in ChatView)",
    "com.apple.SafariTechnologyPreview": "a browser (browser use stays in ChatView)",
    "com.google.Chrome": "a browser (browser use stays in ChatView)",
    "com.google.Chrome.canary": "a browser (browser use stays in ChatView)",
    "org.mozilla.firefox": "a browser (browser use stays in ChatView)",
    "com.microsoft.edgemac": "a browser (browser use stays in ChatView)",
    "company.thebrowser.Browser": "a browser (browser use stays in ChatView)",
    "com.brave.Browser": "a browser (browser use stays in ChatView)",
    "com.operasoftware.Opera": "a browser (browser use stays in ChatView)",
    "local.aura.Aura": "Aura itself",
    "com.apple.systempreferences": "System Settings",
    "com.apple.Terminal": "a terminal",
    "com.googlecode.iterm2": "a terminal",
    "com.apple.keychainaccess": "Keychain Access",
    "com.apple.Passwords": "a password manager",
    "com.1password.1password": "a password manager",
    "com.agilebits.onepassword7": "a password manager",
    "com.bitwarden.desktop": "a password manager",
}
# System-wide shortcuts that act outside the named app (Spotlight, the app switcher, Mission Control,
# screenshots, Force Quit, input sources): refused, since they would escape the grant (security review).
SYSTEM_SHORTCUTS = {"cmd+space", "ctrl+space", "cmd+alt+space", "cmd+option+space", "cmd+tab", "cmd+shift+tab",
                    "cmd+`", "cmd+shift+`", "cmd+alt+escape", "cmd+option+escape", "cmd+alt+esc", "cmd+option+esc",
                    "cmd+shift+3", "cmd+shift+4", "cmd+shift+5", "cmd+shift+6", "ctrl+up", "ctrl+down", "ctrl+left",
                    "ctrl+right", "cmd+ctrl+q", "cmd+ctrl+f", "cmd+h", "cmd+alt+h", "cmd+option+h", "cmd+m",
                    "cmd+alt+d", "cmd+option+d"}
REQUEST_ID = re.compile(r"^[a-f0-9]{8,64}\Z")  # \Z here and below: `$` would also let a final newline through
BUNDLE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]{0,199}\Z")  # \Z: `$` would also let a final newline through
KEY = re.compile(r"^(?:(?:cmd|ctrl|alt|option|shift)\+){0,4}"  # no fn, and no F-keys (Mission Control)
                 r"(?:[a-z0-9]|return|enter|tab|space|escape|esc|delete|backspace|"
                 r"up|down|left|right|home|end|pageup|pagedown|[\-=\[\];',./`\\])\Z")


class ComputerError(Exception):
    """`said`: where the message quotes what the agent sent, the sentence with a place for it, what was sent,
    and what it should have been ("tool", "app" or "key"). The record is built from these, so it can name what
    was sent only where that is a name (packet 22); the message itself goes back to the agent as it is."""

    def __init__(self, message: str, said: tuple[str, str, str] | None = None, kind: str = "bad request"):
        super().__init__(message)
        self.said = said
        self.kind = kind  # a fixed word for what kind of refusal this is: a turn's count is kept by kind


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def read_json_nofollow(path: Path, limit: int) -> dict[str, Any] | None:
    """A JSON object from a regular file, read without following links and at most `limit` bytes.
    None when there's no such file; {} when it isn't a JSON object."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(fd, "rb", closefd=False) as handle:
            raw = handle.read(limit)
    finally:
        os.close(fd)
    try:
        value = json.loads(raw.decode("utf-8"))
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def write_json_atomic(path: Path, value: dict[str, Any], mode: int) -> None:
    """A fresh file (O_EXCL, never through a link) renamed over `path`: a crash leaves the old one."""
    tmp = path.parent / f".{secrets.token_hex(8)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(value))
    os.replace(tmp, path)


@dataclass
class GrantedApp:
    bundle_id: str
    name: str

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> GrantedApp:
        return cls(str(row.get("bundle_id") or "").strip(), str(row.get("name") or "").strip()[:100])


def parse_apps(rows: Any) -> list[GrantedApp]:
    """At most 20 apps from the app's (or the stored file's) rows; anything not a row is skipped."""
    return [GrantedApp.from_row(row) for row in (rows if isinstance(rows, list) else [])[:20] if isinstance(row, dict)]


# The ONE (2026-12-04, approved by Aura): the excluded apps Neo may use at that level, and only then.
THE_ONE_APPS = frozenset({"local.aura.Aura"})


def excluded(belief: str = "low") -> list[str]:
    return sorted(set(EXCLUDED) - (THE_ONE_APPS if belief == "the_one" else set()))


def refusal(app: GrantedApp, belief: str = "low") -> str | None:
    """Why the app can't be granted, or None when it can: the one rule for live and stored grants."""
    if not BUNDLE.match(app.bundle_id):
        return f"'{app.bundle_id}' isn't an app identifier."
    if app.bundle_id in THE_ONE_APPS and belief == "the_one":
        return None
    if app.bundle_id in THE_ONE_APPS:
        return f"{app.name or app.bundle_id} is {EXCLUDED[app.bundle_id]}, which Neo can't use below The ONE."
    if app.bundle_id in EXCLUDED:
        return f"{app.name or app.bundle_id} is {EXCLUDED[app.bundle_id]}, which Neo can't use."
    from aura.personal_data import personal_app  # here: corrections imports this module

    if personal_app(app.bundle_id, app.name or ""):  # personal data stays the user's (2026-12-04)
        return (f"{app.name or app.bundle_id} holds personal data (money, passwords or keys), which Neo can't use "
                "at any Belief level, The ONE included.")
    return None


@dataclass
class ComputerGrant:
    """Phase 5's state for one HOL session. Only explicit user actions move it."""

    state: str = "unavailable"
    apps: list[GrantedApp] = field(default_factory=list)
    requested_at: str = ""
    approved_at: str = ""
    revoked_at: str = ""
    actions: int = 0
    refused: int = 0
    standing: bool = False  # approved from the user's standing approval, not in this session

    def move(self, to: str, apps: list[GrantedApp] | None = None, belief: str = "low") -> None:
        if (self.state, to) not in MOVES:
            raise ComputerError(f"Computer use can't go from {self.state} to {to}.")
        now = _now()
        if to == "approved":
            chosen = list(apps or [])
            if not chosen:
                raise ComputerError(f"Name at least one app {names().agent('neo')} may use.")
            for app in chosen:
                if why := refusal(app, belief):
                    raise ComputerError(why)
            self.apps, self.approved_at = chosen, now
        elif to == "requested":
            self.requested_at, self.apps = now, []
        elif to == "revoked":
            self.revoked_at = now
        else:  # unavailable: denied, or reset after a revoke
            self.apps, self.requested_at, self.approved_at, self.revoked_at = [], "", "", ""
        self.state, self.standing = to, False  # any move by the user is this session's own

    @classmethod
    def standing_approval(cls, apps: list[GrantedApp]) -> ComputerGrant:
        """A new session's grant from the user's standing approval."""
        return cls(state="approved", apps=list(apps), approved_at=_now(), standing=True)

    def allows(self, bundle_id: str) -> bool:
        return self.state == "approved" and any(app.bundle_id == bundle_id for app in self.apps)

    def view(self, belief: str = "low") -> dict[str, Any]:
        return {**asdict(self), "excluded": excluded(belief)}

    def narrow(self, belief: str) -> bool:
        """Drop the apps the level no longer allows (Aura, when leaving The ONE). True if any went."""
        kept = [app for app in self.apps if refusal(app, belief) is None]
        dropped, self.apps = len(kept) != len(self.apps), kept
        return dropped


class ActionQueue:
    """The hand-over between the bridge and Aura.app, which long-polls for the next action."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._waiting: list[dict[str, Any]] = []
        self._results: dict[str, dict[str, Any]] = {}
        self._open: set[str] = set()

    def submit(self, action: dict[str, Any], timeout: float, cancelled: Callable[[], bool]) -> dict[str, Any]:
        """`action["session"]` names the HOL session, so revoking one session drops only its actions."""
        action = {**action, "action_id": uuid.uuid4().hex}
        with self._cond:
            self._waiting.append(action)
            self._open.add(action["action_id"])
            self._cond.notify_all()
            deadline = time.monotonic() + timeout
            while action["action_id"] not in self._results:
                left = deadline - time.monotonic()
                if left <= 0 or cancelled():
                    self._drop(action["action_id"])
                    return {"ok": False, "error": ("Computer use was revoked." if cancelled() else
                                                   "Aura.app didn't act in time. Is the app open, with its "
                                                   "mouse-and-keyboard and Screen Recording permissions "
                                                   "allowed (Choice 6 shows both)?")}
                self._cond.wait(min(left, 0.2))
            self._open.discard(action["action_id"])
            return self._results.pop(action["action_id"])

    def _drop(self, action_id: str) -> None:
        self._waiting = [a for a in self._waiting if a["action_id"] != action_id]
        self._open.discard(action_id)

    def next(self, timeout: float) -> dict[str, Any] | None:
        """The next action for Aura.app, or None after `timeout` seconds."""
        with self._cond:
            deadline = time.monotonic() + timeout
            while not self._waiting:
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self._cond.wait(left)
            return self._waiting.pop(0)

    def complete(self, action_id: str, result: dict[str, Any]) -> bool:
        with self._cond:
            if action_id not in self._open:
                return False  # unknown, timed out, or revoked: the result is dropped
            self._results[action_id] = result
            self._cond.notify_all()
            return True

    def cancel_all(self, session: str | None = None) -> None:
        """Drop waiting actions: one session's, or every session's when `session` is None."""
        with self._cond:
            self._waiting = [a for a in self._waiting if session is not None and a.get("session") != session]
            self._cond.notify_all()


class ComputerBridge:
    """Serves one Neo run's mailbox: checks each request against the session's grant, then hands it
    to Aura.app. Every request is reported (`on_action`) and audited, allowed or not."""

    def __init__(self, grant: ComputerGrant, queue: ActionQueue, mailbox: Path,
                 on_action: Callable[[dict[str, Any]], None], clock: Callable[[], float] = time.monotonic,
                 session: str = ""):
        self.grant, self.queue, self.mailbox, self.on_action, self.clock = grant, queue, mailbox, on_action, clock
        self.session = session
        self._recent: list[float] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def prepare(self) -> None:
        """Fresh, real folders for this run. Whatever was there (a link the container planted in an
        earlier run included) is removed without being followed."""
        self.mailbox.mkdir(parents=True, exist_ok=True)
        for name in ("requests", "responses"):
            folder = self.mailbox / name
            if folder.is_symlink() or folder.is_file():
                folder.unlink()
            elif folder.exists():
                shutil.rmtree(folder)  # rmtree never follows links inside the tree
            folder.mkdir()

    def start(self) -> None:
        self.prepare()
        from aura import (
            lineage,  # here: this module loads while aura.holds is still loading
        )

        self._thread = threading.Thread(target=lineage.in_background("job:computer-bridge", self._serve), name="aura-computer-bridge", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._settle()  # a request still in hand is refused a moment after the stop: counted with the rest
        with self._refusal_guard():
            owed = self._refusals > MAX_REFUSALS_SHOWN and not self._refusals_said
            self._refusals_said = True
        if owed:  # once: what the first few rows left out, as a count
            self._say_refusals()

    def _settle(self) -> None:
        """Wait, briefly, for requests in hand to end. Nothing to wait for here: this bridge answers on one thread."""

    def _say_refusals(self) -> None:
        """Tell `on_refusals` the count, if it is higher than the last one told. One at a time, the reading and
        the telling together: two threads (the stop, and a refusal that lands late) could otherwise tell the
        same number twice, or the older one last (the fix round's code review, packet 23)."""
        with self.__dict__.setdefault("_say_lock", threading.Lock()):
            with self._refusal_guard():
                refused, kinds = self._refusals, dict(self._refusal_kinds)
            if refused <= self._last_said:
                return
            self._last_said = refused
            if self.on_refusals is not None:
                self.on_refusals(refused, MAX_REFUSALS_SHOWN, kinds)

    # A turn's refusals (a bridge serves one turn or one run). Only the first few are recorded one by one, so a
    # container that floods its mailbox can't fill the audit log, the agents' log and the terminal, and a run
    # of refusals can't spell text out in the lengths their rows hold; the rest are counted, and `on_refusals`
    # is told the whole count when the bridge stops (Aura's ruling on packet 22). Every request is still
    # answered. The count is also kept by kind, a fixed word for each: with every reason counted alike, five
    # refusals of no weight would hide an app the user didn't name or a system shortcut that came after (code
    # review, packet 23). The counts start here, not in __init__: the web, consult and sandbox bridges are built
    # on this class with constructors of their own.
    on_refusals: Callable[[int, int, dict[str, int]], None] | None = None
    _refusals = 0
    _refusals_said = False  # the bridge has stopped and said its count, if one was owed
    _late_said = 0  # counts said again for refusals that landed after that: at most MAX_REFUSALS_SHOWN
    _last_said = 0  # the last count told to `on_refusals`
    _refusal_kinds: Mapping[str, int] = MappingProxyType({})  # every bridge's start: replaced, never changed

    def _refusal_guard(self) -> threading.Lock:
        """This bridge's own lock, made when first asked for: one shared by every bridge made them wait on
        each other (Aura on packet 23), and one made in __init__ is missing from a subclass with its own."""
        return self.__dict__.setdefault("_refusal_lock", threading.Lock())  # setdefault: one lock, whoever asks first

    def _refused(self, row: dict[str, Any], kind: str = "bad request") -> None:
        with self._refusal_guard():
            self._refusals += 1
            self._refusal_kinds = {**self._refusal_kinds, kind: self._refusal_kinds.get(kind, 0) + 1}
            shown = self._refusals <= MAX_REFUSALS_SHOWN
            # After the count was said, one more refusal makes it wrong: it is said again, a few times at most.
            late = not shown and self._refusals_said and self._late_said < MAX_REFUSALS_SHOWN
            self._late_said += late
        if shown:
            self.on_action(row)
        elif late:
            self._say_refusals()

    def _serve(self) -> None:
        while not self._stop.is_set():
            if not self.poll_once():
                self._stop.wait(0.05)

    def poll_once(self) -> bool:
        """Answer every waiting request. Returns whether there were any."""
        folder = self.mailbox / "requests"
        if folder.is_symlink() or not folder.is_dir():
            return False  # never follow a link out of the mailbox
        names = sorted(name for name in os.listdir(folder) if name.endswith(".json"))
        for name in names:
            if self._stop.is_set():  # stopped part-way through a batch: the rest is not taken up
                break
            request_id = name[:-5]
            if not REQUEST_ID.match(request_id):
                continue  # not ours: left alone, never read or deleted
            request = self._read_request(folder / name)
            if request is None:
                continue
            self._write_response(request_id, self.handle(request))
        return bool(names)

    @staticmethod
    def _read_request(path: Path) -> dict[str, Any] | None:
        """A request file, read without following links: only a regular file counts."""
        request = read_json_nofollow(path, 64_000)
        if request is None:
            if path.is_symlink():
                path.unlink(missing_ok=True)  # removes the link itself, never its target
            return None
        path.unlink(missing_ok=True)
        return request

    def _write_response(self, request_id: str, response: dict[str, Any]) -> None:
        """Into responses, which the container can only read: a fresh file (O_EXCL, no links), then renamed."""
        folder = self.mailbox / "responses"
        if folder.is_symlink() or not folder.is_dir():
            return
        write_json_atomic(folder / f"{request_id}.json", response, 0o644)

    def handle(self, request: dict[str, Any]) -> dict[str, Any]:
        tool = str(request.get("tool") or "")
        args = request.get("args") if isinstance(request.get("args"), dict) else {}
        app = str(args.get("app") or "")
        try:
            action = self._check(tool, args, app)
        except ComputerError as error:
            self.grant.refused += 1
            # The record keeps a tool, an app or a key as sent only where it is one. The request is the agent's
            # own words, and it is refused here before any of them is checked: text sent as a tool's name went
            # into the row, and into the reason that quotes it (packet 22). The agent's answer still quotes it.
            reason = str(error)
            if error.said is not None:  # built from the sentence and what was sent, never by finding text in it
                sentence, value, kind = error.said
                reason = sentence.format(f"'{value}'" if self._named(kind, value) else _unnamed(value))
            self._refused({"tool": tool if not tool or self._named("tool", tool) else _unnamed(tool),
                           "app": app if not app or self._named("app", app) else _unnamed(app),
                           "allowed": False, "reason": reason}, error.kind)
            return {"ok": False, "error": str(error)}
        self.grant.actions += 1
        self._recent.append(self.clock())
        if tool == "list_windows":  # it names no app, and none is checked for it: what was sent as one isn't kept
            app = ""
        self.on_action({"tool": tool, "app": app, "allowed": True, "detail": _detail(tool, args)})
        from aura import lineage  # here: lineage's imports reach back to this package

        # T4j: an action in another app carries the session's words there: on record before it is done.
        try:
            with lineage.sending(getattr(self, "records", None), getattr(self, "holder", None), "computer") as sent:
                result = self.queue.submit({**action, "session": self.session}, ACTION_TIMEOUT,
                                           lambda: self.grant.state != "approved")
                if not result.get("ok"):
                    sent.outcome = "failed"
        except OSError:
            return {"ok": False, "error": "The action couldn't be recorded, so it wasn't done."}
        if not result.get("ok"):
            self.on_action({"tool": tool, "app": app, "allowed": True, "failed": str(result.get("error") or "")})
        return result

    def _named(self, kind: str, value: str) -> bool:
        """Whether `value` is a name of its kind, which a record may hold as sent: one of the tools; an app the
        user named, or anything with an app identifier's shape and no longer than 80 characters (the user needs
        to see which app was asked for); a key Aura knows."""
        if kind == "tool":
            return value in TOOLS
        if kind == "app":
            return self.grant.allows(value) or (bool(BUNDLE.match(value)) and len(value) <= 80)
        return bool(KEY.match(value))

    def _check(self, tool: str, args: dict[str, Any], app: str) -> dict[str, Any]:
        if self.grant.state != "approved":
            raise ComputerError("Computer use isn't approved for this session, so Neo has none.", kind="not approved")
        if tool not in TOOLS:
            raise ComputerError(f"Unknown computer tool '{tool}'.", ("Unknown computer tool {}.", tool, "tool"), "unknown tool")
        now = self.clock()
        self._recent = [t for t in self._recent if now - t < 1.0]
        if len(self._recent) >= PER_SECOND:
            raise ComputerError(f"Too fast: at most {PER_SECOND} actions a second.", kind="too fast")
        if self.grant.actions >= PER_SESSION:
            raise ComputerError(f"This session has used its {PER_SESSION} actions.", kind="out of actions")
        apps = [a.bundle_id for a in self.grant.apps]
        if tool == "list_windows":
            return {"tool": tool, "apps": apps}
        if not self.grant.allows(app):
            raise ComputerError(f"'{app}' isn't one of the apps the user named for computer use ({', '.join(apps)}).",
                                ("{} isn't one of the apps the user named for computer use (" + ", ".join(apps).replace("{", "{{").replace("}", "}}") + ").", app, "app"), "app not named")
        action: dict[str, Any] = {"tool": tool, "app": app, "apps": apps}
        if tool in ("click", "scroll"):
            action["x"], action["y"] = _coordinate(args.get("x")), _coordinate(args.get("y"))
        if tool == "click":
            button = str(args.get("button") or "left")
            if button not in ("left", "right", "double"):
                raise ComputerError("A click's button is left, right or double.")
            action["button"] = button
        if tool == "scroll":
            dy = args.get("dy")
            if not isinstance(dy, int) or isinstance(dy, bool) or not -50 <= dy <= 50:
                raise ComputerError("Scroll by a whole number of lines from -50 to 50.")
            action["dy"] = dy
        if tool == "type_text":
            text = args.get("text")
            if not isinstance(text, str) or not text or len(text) > MAX_TEXT:
                raise ComputerError(f"Type 1 to {MAX_TEXT} characters.")
            action["text"] = text
        if tool == "key":
            combo = str(args.get("combo") or "").lower().replace(" ", "")
            if not KEY.match(combo):
                raise ComputerError(f"'{combo}' isn't a key Aura can press (for example cmd+s, return, tab).",
                                    ("{} isn't a key Aura can press (for example cmd+s, return, tab).", combo, "key"), "not a key")
            if combo in SYSTEM_SHORTCUTS or combo.replace("option", "alt") in SYSTEM_SHORTCUTS:
                raise ComputerError(f"'{combo}' is a system shortcut that acts outside the named apps.",
                                    ("{} is a system shortcut that acts outside the named apps.", combo, "key"), "system shortcut")
            action["combo"] = combo
        return action


def _coordinate(value: Any) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 10_000:
        raise ComputerError("Coordinates are whole points from 0 to 10000, inside the app's window.")
    return value


def _unnamed(value: str) -> str:
    """What an action's record keeps of text sent where a tool, an app or a key belongs."""
    return f"({len(value):,} characters, not recorded)"


def _detail(tool: str, args: dict[str, Any]) -> str:
    """What the terminal and log show. Typed text is never logged, only its length."""
    if tool in ("click", "scroll"):
        return f"at {args.get('x')},{args.get('y')}" + (f" {args.get('button', 'left')}" if tool == "click" else
                                                        f" by {args.get('dy')}")
    if tool == "type_text":
        return f"{len(str(args.get('text') or ''))} characters"
    if tool == "key":
        return str(args.get("combo") or "")
    return ""


class StandingGrant:
    """The apps the user approved, kept until they revoke (the user's choice, 2026-12-04). One file in
    Aura's data folder, readable only by the user, never in the Vault. Read defensively: a link, a
    damaged file or an app that is excluded (or no longer an app identifier) grants nothing."""

    def __init__(self, path: Path):
        self.path = path

    def load(self, belief: str = "low") -> list[GrantedApp]:
        stored = read_json_nofollow(self.path, 16_000) or {}
        apps: list[GrantedApp] = []
        for app in parse_apps(stored.get("apps")):
            if refusal(app, belief) is None and app not in apps:
                apps.append(app)
        return apps

    def save(self, apps: list[GrantedApp]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(self.path, {"apps": [asdict(app) for app in apps]}, 0o600)

    def clear(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
