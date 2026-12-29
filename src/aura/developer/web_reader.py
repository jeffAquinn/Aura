"""The Web Reader: Firecrawl Local in a container of its own (spec: firecrawl-web-reader-design.md).

The only code in Aura that runs Firecrawl. Each read is a fresh container:
- Image: Firecrawl Local built from one commit of github.com/firecrawl/firecrawl (AGPL-3.0, run
  unmodified as a separate program), checked against the SHA-256 of the archive that was analysed.
  No Chrome (Phase A), no Firecrawl Cloud, no credentials.
- Network: the internal Developer network. The URL's host resolves to this read's own egress proxy,
  which allows only the hosts the caller names (each approved by the user) and, in public-only mode,
  refuses any of them that resolves to the LAN, this Mac or a cloud-metadata address. Nothing else
  resolves, so a link or redirect to another host fails and is reported.
- Files: nothing of the Mac is mounted. Results come back on stdout as Firecrawl's JSON.
- Limits: no capabilities, a read-only root, memory, CPU, process and time caps, and bounded pages.

Callers approve hosts (SiteGrants) before they call; this module takes the host list as given.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from urllib.parse import urlsplit

from aura.audit import AuditLog
from aura.developer.computer import MAX_REFUSALS_SHOWN, REQUEST_ID, ComputerBridge
from aura.developer.container import (
    NETWORK_ID,
    DevContainer,
    EgressProxy,
    named_network,
)
from aura.tools.egress import hidden_characters
from aura.tools.sandbox import (
    SandboxUnavailable,
    _daemon_down,
    container_limits,
    find_docker,
    inspect_image,
    retire_old_images,
)

FIRECRAWL_VERSION = "0.1.1"
FIRECRAWL_COMMIT = "dcff96984f9784971f61b99c3e39064e890ed80a"
# GitHub's archive of that commit. Its files are identical to the main.zip analysed on 2026-12-03
# (SHA-256 b8135276…, which differs only in the folder name). If GitHub ever regenerates the
# archive differently, the build stops here rather than build something unchecked.
FIRECRAWL_ARCHIVE_SHA256 = "06c38abc310a76e56de90e30f7a8f0b4fc9c07b00f9301657e85e117b4698d37"
IMAGE = f"aura-web:firecrawl-local-{FIRECRAWL_VERSION}-{FIRECRAWL_COMMIT[:7]}"
DOCKERFILE = f"""\
FROM rust:1-bookworm AS build
RUN apt-get update && apt-get install -y --no-install-recommends unzip && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL -o /src.zip https://github.com/firecrawl/firecrawl/archive/{FIRECRAWL_COMMIT}.zip \\
 && echo "{FIRECRAWL_ARCHIVE_SHA256}  /src.zip" | sha256sum -c - \\
 && unzip -q /src.zip -d / && mv /firecrawl-{FIRECRAWL_COMMIT} /firecrawl
WORKDIR /firecrawl/apps/local
RUN cargo build --release --locked

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates \\
 && rm -rf /var/lib/apt/lists/*
COPY --from=build /firecrawl/apps/local/target/release/firecrawl-local /usr/local/bin/firecrawl-local
COPY --from=build /firecrawl/LICENSE /usr/share/doc/firecrawl/LICENSE
ENV FIRECRAWL_CLOUD=off FIRECRAWL_LOCAL_BROWSER=never FIRECRAWL_LOCAL_HOME=/tmp/firecrawl
USER 1000:1000
ENTRYPOINT ["firecrawl-local"]
"""
SOURCE_URL = f"https://github.com/firecrawl/firecrawl/tree/{FIRECRAWL_COMMIT}/apps/local"

CRAWL_LIMIT = 50  # pages, under the start path, on the start host
MAP_LIMIT = 500  # URLs
PAGE_TIMEOUT_MS = 30_000
READ_TIMEOUT = {"scrape": 90.0, "map": 120.0, "crawl": 600.0, "scrape_many": 600.0}  # seconds for the whole container
OUTPUT_LIMIT = 16 * 1024 * 1024  # bytes of Firecrawl's JSON read back
BUILD_TIMEOUT = 2400  # a first Rust build takes several minutes
LOCAL_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home", ".arpa")


class WebReaderError(ValueError):
    """A URL the Web Reader won't read, with the reason in plain words. `kind`: a fixed word for which reason, for
    a turn's count of refusals: a numeric address or one with a password isn't a page asked for over http."""

    def __init__(self, message: str, kind: str = "address"):
        super().__init__(message)
        self.kind = kind


# A site's name: dotted labels of letters, digits and hyphens, the last one starting with a letter, so a numeric
# address (10.0.0.1) and a name ending in a number aren't one (Aura on packet 23).
HOST_NAME = re.compile(r"(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")


def _host_named(url: str) -> str:
    """The host in an address the reader refused, where it reads as a site's name (letters, digits and hyphens
    in dotted labels); "" otherwise. For a refusal's record only: nothing is read from it."""
    text = url.strip()
    if any(c.isspace() or c == "\\" or not c.isprintable() for c in text):
        return ""  # a parser drops or reads past these, so the host it gives isn't the one written
    try:
        parts = urlsplit(text)
        host = (parts.hostname or "").rstrip(".").lower()
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or any(c in parts.netloc for c in "[]@") or len(host) > 80:
        return ""  # only from a web address, with no user part or bracketed literal, no longer than an app's name
    return host if HOST_NAME.match(host) else ""


MAX_SEARCH_ASKS = MAX_REFUSALS_SHOWN  # searches one turn may ask for and not be allowed, before no more are asked
MAX_SITE_ASKS = MAX_REFUSALS_SHOWN  # sites one turn may ask for and not be allowed, before no more are asked


def host_of(url: str) -> str:
    """The one host a URL reads from, or WebReaderError: https only, a DNS name (not an address),
    port 443, no credentials, nothing the approval card couldn't show."""
    if not isinstance(url, str) or hidden_characters(url):
        raise WebReaderError("The address has characters that can't be shown. Write it in plain text.", "hidden characters")
    parts = urlsplit(url.strip())
    if parts.scheme != "https":
        raise WebReaderError("Only https:// pages can be read.", "not https")
    if parts.username or parts.password:
        raise WebReaderError("Addresses with a user name or password can't be read.", "credentials")
    try:
        port = parts.port
    except ValueError as e:
        raise WebReaderError("The address has an invalid port.", "port") from e
    if port not in (None, 443):
        raise WebReaderError("Only the standard https port (443) can be read.", "port")
    host = (parts.hostname or "").rstrip(".").lower()
    try:
        ipaddress.ip_address(host)
        raise WebReaderError("Use the site's name, not a numeric address.", "numeric address")
    except ValueError as e:
        if isinstance(e, WebReaderError):
            raise
    if not host or "." not in host or host == "localhost" or host.endswith(LOCAL_SUFFIXES):
        raise WebReaderError("Only public websites can be read.", "not public")
    try:
        host.encode("ascii")
    except UnicodeEncodeError as e:
        raise WebReaderError("Write an international domain in its xn-- form.", "international name") from e
    return host


@dataclass(frozen=True)
class Page:
    url: str
    title: str
    markdown: str
    status: int | None = None  # what the site answered with, where Firecrawl says (packet 30); None: not known


def _status(value: object) -> int | None:
    """A status a site can answer with, or None. The answer is text written in a container that read an
    outside page, so only a whole number from 100 to 599 counts (never True, a string or a fraction)."""
    return value if type(value) is int and 100 <= value <= 599 else None


SITE_SAID = {401: "refused: it wants a sign-in", 403: "refused: often a bot check, or a page that isn't public",
             404: "not found", 410: "gone", 429: "too many requests: it is turning readers away for now"}


def site_said(status: int | None) -> str | None:
    """An error status in plain words, as "404 (not found)"; None for a page the site served, or a status
    not known. The site's page is still returned: this only says that it isn't the page asked for."""
    if status is None or status < 400:
        return None
    return f"{status} ({SITE_SAID.get(status) or ('the site\'s own error' if status >= 500 else 'an error')})"


log = logging.getLogger(__name__)


def _unwritten(address: object) -> str:
    """What a row keeps of an address that was refused: how long it was, as the bridge's refusal does."""
    return f"{len(address):,} characters, not recorded" if isinstance(address, str) else "not text, not recorded"

# Why a read failed, as its `web_read` row keeps it (packet 33). Fixed words: `error` is for the person and can
# hold the reader's own output, which can quote the page; the row never does.
WHY = ("address refused", "not started", "timed out", "the reader failed", "nothing came back", "the run broke",
       "the site could not be reached", "the page could not be read")
# The codes the pinned Firecrawl gives a failed read (read from its program, and one seen in a real answer,
# 2026-12-28), as fixed words. Its `error` text beside the code can quote the site and is never used.
FAILED_CODES = {"FETCH_FAILED": "the site could not be reached", "SCRAPE_TIMEOUT": "timed out",
                "RENDER_FAILED": "the page could not be read", "DOCUMENT_PARSE_FAILED": "the page could not be read"}
# What the person and the model read for those: Aura's own sentence, with the address asked for.
WHY_SAID = {"the site could not be reached": "The site could not be reached at {url}.",
            "timed out": "The page at {url} took too long and was not read.",
            "the page could not be read": "The page at {url} came back in a form the reader could not read."}
# What the reader tells a site it is. The pinned Firecrawl says it is Chrome on a Mac; a site that checks
# refuses a client that says so and isn't (doc.qt.io answered 403 to that name and 200 to this one, 2026-12-28).
# So the reader gives a name of its own: what it is and that a person asked, nothing about who. It does not
# pretend to be a browser, and a site that turns readers away is still not read.
USER_AGENT = "Aura-WebReader/1.0 (a personal reader; reads a page when its user asks)"


def failed_why(stdout: str) -> str | None:
    """Why a read that returned nothing failed, by Firecrawl's own code, or None when its answer has no code
    this program knows. Every answer must be a failed one, and all must give the same reason: several pages
    read at once come back in no fixed order, so one page's reason is never given for another (the code review)."""
    try:
        whole = json.loads(stdout)
        answers = whole if isinstance(whole, list) else [whole]
    except (ValueError, RecursionError):  # one answer a line, as a single scrape prints it
        answers = []
        for line in stdout.splitlines():
            try:
                answer = json.loads(line)
            except (ValueError, RecursionError):
                continue
            answers.extend(answer if isinstance(answer, list) else [answer])
    whys = {FAILED_CODES.get(a.get("code")) if isinstance(a, dict) and a.get("success") is False
            and isinstance(a.get("code"), str) else None for a in answers}  # fmt: skip
    return whys.pop() if len(whys) == 1 and None not in whys else None



@dataclass
class ReadOutcome:
    pages: list[Page] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    allowed: list[str] = field(default_factory=list)  # hosts the proxy passed
    denied: list[str] = field(default_factory=list)  # hosts it refused (not approved, or not public)
    warnings: str = ""
    error: str | None = None
    stopped: bool = False
    why: str = ""  # a failed read's cause, one of WHY: what the audit row keeps in place of `error`'s text
    ranked: tuple[int, int] | None = None  # a goal-directed read: (addresses on the map, pages chosen)
    unranked: str = ""  # why a read asked for with a goal wasn't chosen by it


@dataclass(frozen=True)
class Execution:
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool
    stopped: bool


def execute(argv: list[str], timeout: float, stop: threading.Event, kill: Callable[[], None]) -> Execution:
    """Run one reader container, killing it on Stop or at the deadline."""
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out: list[bytes] = []
    err: list[bytes] = []

    def drain(stream, into: list[bytes], limit: int) -> None:
        size = 0
        while chunk := stream.read(65536):
            if size < limit:
                into.append(chunk[: limit - size])
            size += len(chunk)

    readers = [threading.Thread(target=drain, args=(proc.stdout, out, OUTPUT_LIMIT), daemon=True),
               threading.Thread(target=drain, args=(proc.stderr, err, 64 * 1024), daemon=True)]  # fmt: skip
    for t in readers:
        t.start()
    deadline = time.monotonic() + timeout
    timed_out = stopped = False
    while proc.poll() is None:
        if stop.is_set() or time.monotonic() > deadline:
            stopped, timed_out = stop.is_set(), not stop.is_set()
            kill()
            proc.kill()
            break
        time.sleep(0.1)
    code = proc.wait()
    for t in readers:
        t.join(timeout=2)
    decode = lambda parts: b"".join(parts).decode("utf-8", errors="replace")
    return Execution(None if (stopped or timed_out) else code, decode(out), decode(err), timed_out, stopped)


def parse(command: str, stdout: str) -> tuple[list[Page], list[str]]:
    """Firecrawl's JSON: scrape → one page, crawl → pages, map → links. A failed read is empty.
    Several pages from one scrape come as a list with an answer for each address (what Firecrawl Local
    0.1.1 prints: one real read, 2026-12-27); one answer holding them all, or one answer a line, is read
    too, in case that changes. A page that failed is left out."""
    if command == "scrape_many":
        try:
            whole = json.loads(stdout)
            answers = whole if isinstance(whole, list) else [whole]
        except (ValueError, RecursionError):
            answers = []
            for line in stdout.splitlines():  # a line of something else beside the answers is passed over
                try:
                    answer = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                answers.extend(answer if isinstance(answer, list) else [answer])
        return [page for answer in answers for page in _pages(answer)], []
    try:
        payload = json.loads(stdout.strip().splitlines()[-1] if command == "scrape" else stdout)
    except (ValueError, RecursionError, IndexError):  # ValueError: not JSON, or a number too long to read
        return [], []
    if not isinstance(payload, dict) or payload.get("success") is not True:
        return [], []
    if command == "map":
        return [], [link for link in payload.get("links") or [] if isinstance(link, str)]
    return _pages(payload), []


def _pages(payload: object) -> list[Page]:
    """The pages in one of Firecrawl's answers; none from a failed one."""
    if not isinstance(payload, dict) or payload.get("success") is not True:
        return []
    data = payload.get("data")
    items = data if isinstance(data, list) else [data]
    pages = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("markdown"), str):
            continue
        meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        url = meta.get("sourceURL") or meta.get("url") or ""
        pages.append(Page(str(url), str(meta.get("title") or ""), item["markdown"], _status(meta.get("statusCode"))))
    return pages


class WebReader:
    def __init__(self, dev: DevContainer, audit: AuditLog):
        self.dev = dev
        self.audit = audit
        self._building = threading.Lock()  # one image build, however many reads arrive at once

    def ensure(self, on_status: Callable[[str], None] = lambda s: None) -> str:
        """Docker, and the pinned image (built once, from the checked archive)."""
        docker = find_docker()
        with self._building:
            return self._ensure(docker, on_status)

    def _ensure(self, docker: str, on_status: Callable[[str], None]) -> str:
        # Checked on every call, never remembered (Aura's condition, 2026-12-12): another checkout's
        # build can retire this image while Aura runs, and the next use must rebuild it, not fail.
        probe = inspect_image(docker, IMAGE)  # bounded
        if _daemon_down(probe.stderr):
            raise SandboxUnavailable("Docker isn't running. Start Docker Desktop and try again.")
        if probe.returncode != 0:
            on_status("Preparing the web reader (one-time, several minutes)…")
            build = subprocess.run([docker, "build", "-t", IMAGE, "-"], input=DOCKERFILE, capture_output=True,
                                   text=True, timeout=BUILD_TIMEOUT, check=False)  # fmt: skip
            if build.returncode != 0:
                raise SandboxUnavailable(f"couldn't build the web reader: {build.stderr[-500:]}")
            self.audit.record("web_reader_image_built", image=IMAGE, commit=FIRECRAWL_COMMIT)
            retire_old_images(docker, IMAGE, self.audit)
        return docker

    def argv(self, docker: str, name: str, hosts: tuple[str, ...], proxy_ip: str, command: list[str],
             network: str) -> list[str]:  # fmt: skip
        """`network` is the checked Developer network's full ID (the proxy's), never its name."""
        if not NETWORK_ID.fullmatch(network):
            raise SandboxUnavailable("a read joins the checked Developer network by its ID")
        return [docker, "run", "--rm", "--name", name, "--network", network,
                *[a for h in hosts for a in ("--add-host", f"{h}:{proxy_ip}")],
                "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                "--memory", "1g", "--cpus", "2", "--pids-limit", "256",
                "--read-only", "--tmpfs", "/tmp:rw,size=256m,uid=1000,gid=1000",
                "-e", f"FIRECRAWL_LOCAL_USER_AGENT={USER_AGENT}",  # every command reads it: scrape, crawl, map (packet 35)
                IMAGE, "--browser", "never", *command]  # fmt: skip

    def _unstarted(self, outcome: ReadOutcome, kind: str, url: str, error: str, why: str) -> ReadOutcome:
        """A read that never started, recorded: before, it left no row, and nothing said it had been asked for
        (packet 33). Where the address itself was refused, `url` is its length in words and never its text: such
        an address can hold a password or hidden characters (the code review; Aura's review). A row that can't
        be written is logged and the refusal still returned: the caller is owed its answer. The row of a read
        that ran (`_read`) lets that error out, as before: there the read happened, and it must not go unrecorded
        in silence."""
        outcome.error, outcome.why = error, why
        try:
            self.audit.record("web_read", read=kind, url=url, pages=0, links=0, allowed=[], denied=[], error=True,
                              site_errors=0, site_statuses=[], stopped=False, seconds=0.0, why=why)  # fmt: skip
        except OSError:
            log.exception("couldn't record a read that did not start")
        return outcome

    # ── the three reads ─────────────────────────────────────────────────────────────────────

    def scrape(self, url: str, stop: threading.Event | None = None) -> ReadOutcome:
        return self._read("scrape", url, ["scrape", url, "--timeout", str(PAGE_TIMEOUT_MS)], stop)

    def map(self, url: str, limit: int = MAP_LIMIT, stop: threading.Event | None = None) -> ReadOutcome:
        return self._read("map", url, ["map", url, "--limit", str(max(1, min(limit, MAP_LIMIT)))], stop)

    def crawl(self, url: str, limit: int = CRAWL_LIMIT, stop: threading.Event | None = None) -> ReadOutcome:
        return self._read("crawl", url, ["crawl", url, "--limit", str(max(1, min(limit, CRAWL_LIMIT))),
                                         "--concurrency", "4"], stop)  # fmt: skip

    def scrape_many(self, urls: list[str], stop: threading.Event | None = None) -> ReadOutcome:
        """Chosen pages of ONE site in one run (the goal-directed read): at most CRAWL_LIMIT addresses,
        each passing host_of and all on the first one's host, so the run reaches the one approved
        host through the one proxy, as a crawl of that site does. Anything else is refused whole,
        before a container or a proxy starts."""
        outcome = ReadOutcome()
        try:
            if not isinstance(urls, list) or not urls:
                raise WebReaderError("There are no pages to read.")
            if not all(isinstance(url, str) for url in urls):
                raise WebReaderError("Every page of a read must be an address in plain text.")
            wanted = list(dict.fromkeys(url.strip() for url in urls))
            hosts = {host_of(url) for url in wanted}
            if len(hosts) != 1:
                raise WebReaderError("The pages of one read must all be on the same site.")
        except WebReaderError as e:  # refused whole: recorded as asked for, with none of its addresses
            return self._unstarted(outcome, "scrape_many", "", str(e), "address refused")
        wanted = wanted[:CRAWL_LIMIT]
        return self._read("scrape_many", wanted[0], ["scrape", *wanted, "--timeout", str(PAGE_TIMEOUT_MS),
                                                     "--concurrency", "4"], stop)  # fmt: skip

    def _read(self, kind: str, url: str, command: list[str], stop: threading.Event | None) -> ReadOutcome:
        outcome = ReadOutcome()
        stop = stop or threading.Event()
        try:
            hosts = (host_of(url),)
        except WebReaderError as e:  # an address that is refused is never written down (packet 22): only its length
            return self._unstarted(outcome, kind, _unwritten(url), str(e), "address refused")
        try:
            docker = self.ensure()
        except (WebReaderError, SandboxUnavailable, OSError, subprocess.SubprocessError) as e:
            return self._unstarted(outcome, kind, url, str(e), "not started")
        name = f"aura-dev-web-{uuid.uuid4().hex[:8]}"  # aura-dev-: swept by cleanup_aura_docker
        proxy: EgressProxy | None = None
        started = time.monotonic()
        egress: list[str] = []
        ran = False  # set as the reader's run is about to be asked for: a failure before that is "not started"
        unexpected = False
        coded: str | None = None
        try:
            proxy = self.dev.start_proxy(docker, hosts, public_only=True)
            argv = self.argv(docker, name, hosts, proxy.ip, command, proxy.network)
            self.audit.record("container_started", container=name, kind="web_reader", read=kind,
                              allowed_hosts=list(hosts), **named_network(container_limits(argv)))  # fmt: skip
            # Here, as above: lineage's imports reach back to this package
            from aura import lineage

            # T4j: the address asked for goes to the site: on record before the reader starts.
            with lineage.sending(getattr(self, "records", None), lineage.current(), "web:reader") as sent:
                ran = True
                run = execute(argv, READ_TIMEOUT[kind], stop,
                              kill=lambda: subprocess.run([docker, "kill", name], capture_output=True, check=False))
                if run.timed_out or run.stopped:
                    sent.outcome = "unknown"
            outcome.stopped = run.stopped
            outcome.pages, outcome.links = parse(kind, run.stdout)
            outcome.warnings = run.stderr.strip()[-2_000:]
            if run.timed_out:
                outcome.error = f"The {kind} took longer than {READ_TIMEOUT[kind]:.0f} seconds and was stopped."
                outcome.why = "timed out"
            elif run.exit_code not in (0, None) or (not outcome.pages and not outcome.links and not run.stopped):
                outcome.error = run.stderr.strip()[-400:] or f"Nothing could be read from {url}."
                outcome.why = "the reader failed" if run.exit_code not in (0, None) else "nothing came back"
                if not outcome.pages and not outcome.links and not run.stopped:
                    coded = failed_why(run.stdout)  # Firecrawl's own code: used below, once the proxy has said its part
        except (SandboxUnavailable, OSError, subprocess.SubprocessError) as e:
            outcome.error, outcome.why = str(e), "the run broke" if ran else "not started"
        except Exception:
            # An error nobody expected: it is raised on as before. First
            # the read is recorded, since it left no row and nothing said it had been asked for (packet 34). The
            # row holds the fixed words alone, never the error's own, and a row that can't be written doesn't
            # replace the error that is on its way.
            outcome.pages, outcome.links = [], []
            outcome.error, outcome.why = "The read broke.", "the run broke" if ran else "not started"
            unexpected = True
            raise
        finally:
            try:
                subprocess.run([docker, "rm", "-f", name], capture_output=True, check=False)
            finally:
                try:
                    if proxy is not None:
                        egress = self.dev.stop_proxy(docker, proxy)
                finally:
                    if unexpected:
                        try:
                            self._recorded(kind, url, outcome, egress, started)
                        except Exception:
                            log.exception("couldn't record a read that broke")
        self._recorded(kind, url, outcome, egress, started, coded)
        return outcome

    def _recorded(self, kind: str, url: str, outcome: ReadOutcome, egress: list[str], started: float,
                  coded: str | None = None) -> None:  # fmt: skip
        """The read's row, with the hosts its proxy passed and refused. `coded`: why Firecrawl says a read that
        returned nothing failed (packet 35). It is taken only where Aura's own proxy is seen to have let the
        host through and refused nothing: a host the proxy turned away also comes back as "could not fetch",
        and that is not the site's doing (the code review); and a proxy whose log was lost says nothing either
        way, which is not "refused nothing" (Aura's review). Nor for a read the person stopped. In each of
        those the row and the person keep what they had before, and the refused hosts beside it."""
        outcome.allowed = sorted({line.split()[1] for line in egress if line.startswith("ALLOW") and len(line.split()) > 1})
        outcome.denied = sorted({line.split()[1] for line in egress if line.startswith("DENY") and len(line.split()) > 1})
        if coded and outcome.allowed and not outcome.denied and not outcome.stopped:
            outcome.error, outcome.why = WHY_SAID[coded].format(url=url), coded
        self.audit.record("web_read", read=kind, url=url, pages=len(outcome.pages), links=len(outcome.links),
                          allowed=outcome.allowed, denied=outcome.denied[:20], error=bool(outcome.error),
                          site_errors=sum(site_said(page.status) is not None for page in outcome.pages),
                          site_statuses=sorted({page.status for page in outcome.pages if site_said(page.status)}),
                          stopped=outcome.stopped, seconds=round(time.monotonic() - started, 2),
                          why=outcome.why)  # fmt: skip


# ── The bridge for Neo, his crew and Trinity (spec T5/T6) ────────────────────────────────────

OFFERS = "offers"  # the file in the run's responses folder that names the tools it has beyond the two reads
BRIDGE_TOOLS = ("read_page", "map_site")  # no crawl from inside a turn: Phase 4's Stage a site does that
SITE_WAIT = 120.0  # seconds a new site's request waits for the user; no answer is a Deny
BRIDGE_WORKERS = 4


class _Either:
    """The Stop a site request watches: the run's, or the bridge's own when the run ends."""

    def __init__(self, bridge: WebBridge):
        self.bridge = bridge

    def is_set(self) -> bool:
        return self.bridge.stopped()


class WebBridge(ComputerBridge):
    """Serves one run's web mailbox (web_mcp.py in the container). The file handling is the computer
    bridge's (no links followed, a fresh folder each run, answers in a folder the container can only
    read); what differs is `handle`. Each request is answered on its own thread, since a new site's
    request waits for the user."""

    def __init__(self, reading, mailbox, who: str, on_action: Callable[[dict], None], stop: threading.Event,
                 wait: float = SITE_WAIT, search=None):
        self.reading, self.mailbox, self.who, self.on_action, self.wait = reading, mailbox, who, on_action, wait
        # Search under Claude Code (T5; Aura's ruling, 2026-12-28): the session's searches go through this
        # `WebSearch`, each on its own card. None: this run has no search, and the tool's name is unknown to
        # it. Only Trinity's bridge is made with one (HolAgent.web_bridge): Neo may follow, the crew never.
        self.search = search
        self.held: Callable[[], bool] = lambda: False  # does a hold reach this session? Set by its maker
        self.run_stop = stop  # the run's Stop: a waiting request is refused at once
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._workers = threading.BoundedSemaphore(BRIDGE_WORKERS)

    def poll_once(self) -> bool:
        folder = self.mailbox / "requests"
        if folder.is_symlink() or not folder.is_dir():
            return False
        names = sorted(name for name in os.listdir(folder) if name.endswith(".json"))
        for name in names:
            if self._stop.is_set():  # stopped part-way through a batch: the rest is not taken up
                break
            request_id = name[:-5]
            if not REQUEST_ID.match(request_id):
                continue
            request = self._read_request(folder / name)
            if request is None:
                continue
            self._workers.acquire()
            from aura import (
                lineage,  # here: this module loads while aura.holds is still loading
            )

            # T4j: as the session whose bridge this is, when one is named (`holder`): the address it
            # asks for is then on the outbound ledger, and a page it reads is the session's input.
            holder = getattr(self, "holder", None)
            work = partial(lineage.run_as, holder, self._answer) if holder else lineage.in_background("job:web-bridge", self._answer)
            threading.Thread(target=work, args=(request_id, request), name="aura-web-bridge", daemon=True).start()
        return bool(names)

    _unallowed = 0  # this turn's site requests the user didn't allow (a Deny, a Stop, or no answer)
    _asking = 0  # and those waiting on the user's answer now
    _searches_unallowed = 0  # the same two counts for this turn's searches
    _searches_asking = 0

    def start(self) -> None:
        super().start()
        self.offer()

    def offer(self) -> None:
        """Tell the container's tool server which tools this run has beyond the two reads: it lists `web_search`
        only on this word (web_mcp.offered). Written into the folder the container can only read."""
        try:
            self._write_response(OFFERS, {"tools": ["web_search"] if self.search is not None else []})
        except OSError:
            log.exception("couldn't write the web tools this run is offered: it has the two reads only")

    def _search(self, args: dict) -> dict:
        """One search for the session, on the user's own card (search under Claude Code, T5). Refused with no
        card: a query that can't be shown whole, a run that ended, a hold, and a turn that already asked for
        MAX_SEARCH_ASKS searches the user didn't allow. The record of a search keeps its query's length: the
        query itself is at the grant and its use, where the chat's search records it."""
        from aura.tools.egress import NOTHING_LEFT, PermissionDenied, SearchRequests

        query = args.get("query")
        asked = query if isinstance(query, str) else ""  # `_refuse` records its length, never its text
        sent = f"({len(asked):,} characters, not recorded)" if asked else ""
        try:
            query = SearchRequests.shown(query)
        except PermissionDenied as e:
            # The session is told why in full, the labels of the characters included. The record keeps fixed
            # words: those labels are chosen by the session, a few code points of its query (the security review).
            self._refused({"tool": "web_search", "url": sent, "host": "", "allowed": False,
                           "reason": "The query can't be shown whole on a card."}, "query")
            return {"ok": False, "error": str(e)}
        if self.stopped():
            return self._refuse("web_search", asked, "", "The run ended before the search." + NOTHING_LEFT, "run ended")
        try:
            held = bool(self.held())
        except Exception:  # a hold that can't be read is a hold  # noqa: BLE001
            held = True
        if held:
            return self._refuse("web_search", asked, "", "A hold is on, so no search is asked for." + NOTHING_LEFT, "hold")
        with self._refusal_guard():
            taken = self._searches_unallowed + self._searches_asking < MAX_SEARCH_ASKS
            ended = self._searches_unallowed >= MAX_SEARCH_ASKS
            self._searches_asking += taken
        if not taken and not ended:
            return self._refuse("web_search", asked, "", "Other searches are waiting for the user's answer. Ask for this "
                                                         "one again once they are answered.", "searches waiting")
        if not taken:
            return self._refuse("web_search", asked, "", f"{MAX_SEARCH_ASKS} searches weren't allowed this turn, so no more "
                                                         "are asked for. Go on with what you have, or tell the user what "
                                                         "you wanted to look up.", "searches not asked")
        allowed = False
        try:
            results = self.search.search_asked(query, who=self.who, timeout=self.wait, stop=_Either(self), held=self.held)
            allowed = True
        except PermissionDenied as e:
            return self._refuse("web_search", asked, "", str(e), "not allowed")
        except OSError:  # a row of the search couldn't be written: no search without its record
            log.exception("a search's record couldn't be written, so the search wasn't made")
            return self._refuse("web_search", asked, "", "Aura couldn't record the search, so it wasn't made." + NOTHING_LEFT,
                                "not recorded")
        finally:
            with self._refusal_guard():
                self._searches_asking -= 1
                self._searches_unallowed += not allowed
        self.on_action({"tool": "web_search", "url": sent, "host": "", "allowed": True})
        return {"ok": True, "text": results.text}

    def _settle(self, wait: float = 2.0) -> None:
        """Wait for the requests in hand to end, `wait` seconds at most: one waiting on the user's card is
        refused a moment after the stop, on its own thread (as TurnBudget.settled does for skills)."""
        deadline, held = time.monotonic() + wait, 0
        while held < BRIDGE_WORKERS and self._workers.acquire(timeout=max(0.0, deadline - time.monotonic())):
            held += 1
        for _ in range(held):
            self._workers.release()

    def stopped(self) -> bool:
        """The run was stopped, or it ended: a waiting request is refused and nothing more is read."""
        return self.run_stop.is_set() or self._stop.is_set()

    def _answer(self, request_id: str, request: dict) -> None:
        try:
            try:
                response = self.handle(request)
            except Exception as e:  # noqa: BLE001 - answered at once, never left to the tool's timeout
                response = {"ok": False, "error": f"Aura couldn't read it: {e}"}
            self._write_response(request_id, response)
        except OSError:
            pass  # the run ended and its mailbox went with it
        finally:
            self._workers.release()

    def handle(self, request: dict) -> dict:
        tool = str(request.get("tool") or "")
        args = request.get("args") if isinstance(request.get("args"), dict) else {}
        url = str(args.get("url") or "")[:2_000]
        if tool == "web_search" and self.search is not None:
            return self._search(args)
        if tool not in BRIDGE_TOOLS:  # its name is the agent's own words: the record keeps its length (packet 22)
            sent = f"({len(tool):,} characters, not recorded)" if tool else ""
            # Nor what came as its address: no tool is going to read it, so it is only more of the agent's words.
            return self._refuse(sent, url, "", f"Unknown tool {sent}.", "unknown tool")
        try:
            host = host_of(url)
        except WebReaderError as e:
            # An address the reader won't read need not be one at all: the record keeps the host where one can be
            # read from it, for the user to see which site was asked for, and the length of the rest (Aura's
            # ruling on packet 22).
            return self._refuse(tool, url, _host_named(url), str(e), e.kind)
        # Which part of the page to show. Used on this Mac only, so neither needs a card. A position a
        # client wrote as "5500" or 5500.0 is read as one; anything else is refused, never read as 0.
        from aura.tools.web import clean_find  # here: aura.tools imports this module

        start, find = args.get("start"), args.get("find")
        if (isinstance(start, str) and start.strip().isdigit()) or (type(start) is float and start.is_integer()):
            start = int(start)
        if start is not None and (type(start) is not int or start < 0):
            return self._refuse(tool, url, host, "start must be a character position: a whole number, 0 or more.", "start")
        part = {"start": start or 0, "find": clean_find(find)}  # cleaned once: the same text is used, recorded and shown
        # R2 on the bridge: Neo and Trinity always hold private Vault content, so an address with a query
        # or fragment (where data can ride along) needs the user's card each time, even for an approved site.
        parts = urlsplit(url)
        carries = bool(parts.query or parts.fragment)
        # Nothing is asked of the user once the run has ended: each request left in a batch was still asked for,
        # and wrote its request and its refusal to the audit log (code review, packet 23).
        if self.stopped():
            return self._refuse(tool, url, host, "The run ended before the read.", "run ended")
        # Nor after a few sites of this turn went unallowed (Aura's ruling on packet 23). Each ask writes
        # `site_requested` and, unanswered, `site_denied`, with a host the agent chose, and puts a request in
        # front of the user: a turn that keeps asking is refused here, with no ask and no row but the count's.
        # A request that will ask takes its place first, under the lock: several run at once, and each read
        # the count before any had added to it, so eight could ask where five may (Aura on packet 24). A place
        # is given back when the user allows the site, and kept when they don't.
        asks = carries or not self.reading.sites.approved(host)
        if asks:
            with self._refusal_guard():
                taken = self._unallowed + self._asking < MAX_SITE_ASKS
                ended = self._unallowed >= MAX_SITE_ASKS
                self._asking += taken
            if not taken and not ended:  # every place is held by a request still waiting: not a refusal by the user
                return self._refuse(tool, url, host, "Other site requests are waiting for the user's answer. Ask for "
                                                     "this one again once they are answered.", "sites waiting")
            if not taken:
                return self._refuse(tool, url, host, f"{MAX_SITE_ASKS} sites weren't allowed this turn, so no more are "
                                                     "asked for. Read a site the user has approved, or go on without it.",
                                    "sites not asked")
        allowed = False
        try:
            allowed = self.reading.sites.ask(host, who=self.who, purpose=f"{tool} {url}", timeout=self.wait,
                                             stop=_Either(self), always=carries)
        finally:
            if asks:
                with self._refusal_guard():
                    self._asking -= 1
                    self._unallowed += not allowed
        if not allowed:
            return self._refuse(tool, url, host, f"The user didn't allow reading {host}"
                                                 + (" at that address." if carries else "."), "not allowed")
        if self.stopped():
            return self._refuse(tool, url, host, "The run ended before the read.", "run ended")
        # The record says which part was asked for, as it was understood (a plain read adds nothing).
        asked = {k: v for k, v in part.items() if v} if tool == "read_page" else {}
        self.on_action({"tool": tool, "url": url, "host": host, "allowed": True, **asked})
        return {"ok": True, "text": self.reading.read(tool, url, **(part if tool == "read_page" else {}))}

    def _refuse(self, tool: str, url: str, host: str, reason: str, kind: str = "bad request") -> dict:
        """A refusal's record keeps the host, where there is one, and the address's length: the whole address
        is recorded only for a read that was allowed (code review, packet 23). `kind`: a fixed word for the count."""
        self._refused({"tool": tool, "url": f"({len(url):,} characters, not recorded)" if url else "", "host": host,
                       "allowed": False, "reason": reason}, kind)
        return {"ok": False, "error": reason}
