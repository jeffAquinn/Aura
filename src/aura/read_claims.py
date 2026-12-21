"""Aura can't say she read a file she never opened (the user, 2026-12-21).

On that day she passed a review with "I have read the file … in full", and no tool had opened it. Whether a
file was opened is read from the conversation's tool results, never from what the model says. A claim without
an opened file becomes a read_file call, once a turn, and the model answers again with the text before it. If the
file still isn't open, the answer says so.

It sees claims in English about a file the user named with its extension. A first answer that claims nothing, or a
long file read only in part, is not caught here. In doubt it stays quiet: a wrong alarm would disown a good answer."""

from __future__ import annotations

import os
import re
import uuid
from collections.abc import Callable, Sequence
from typing import Any

from langchain.agents.middleware import AgentMiddleware, AgentState
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langgraph.runtime import Runtime

from aura.events import emit

MARK = "This file wasn't opened:"
OPENED = "aura_opened_for_claim"  # on the message whose claim became a read: the files
SHOWN = "aura_shown"  # on the same message: what the user saw, for the chat's history
MOST = 3  # files opened for one answer; with more, the answer is marked

_EXT = (r"(?:md|markdown|txt|text|rst|csv|tsv|json|jsonl|ya?ml|toml|ini|cfg|conf|log|xml|html?|css|py|swift|jsx?|tsx?|sh|sql|"
        r"rs|go|java|kt|c|h|cpp|rb|php|ipynb|pdf|docx?|xlsx?|pptx?|rtf|tex)")
# A quoted name may hold spaces, but not a clause: a stray quote mark opens nothing.
_QUOTED = re.compile(rf"(?<!\w)[`\"“']((?!\s)[^`\"“”',;:\n]{{1,120}}\.{_EXT})[`\"”'](?!\w)", re.IGNORECASE)
_BARE = re.compile(rf"(?<![\w/.@:-])(?:[~.]{{0,2}}/)?[\w+-][\w./+-]*\.{_EXT}(?![\w/]|\.\w)", re.IGNORECASE)
_PATH = re.compile(rf"[^\n]{{0,300}}\.{_EXT}", re.IGNORECASE)
_FAILED = re.compile(r"(?:Blocked:|Error:|Exit code (?!0\b)|The skill couldn't run|.{0,80} couldn't run:)")
_URL = re.compile(r"\w+://\S+")
_LIBRARY = re.compile(r"[A-Z]\w*\.js")  # Node.js, Vue.js: a name, not a file

_ADVERB = r"(?:\s+(?:now|just|also|already|fully|carefully|thoroughly|personally|indeed))*"
_DONE = r"(?:read|reviewed|opened|examined|analy[sz]ed|studied|gone\s+(?:through|over)|went\s+(?:through|over)|looked\s+(?:at|through|over))"
_READING = r"(?:reading|reviewing|examining|opening|going\s+through)"
# "After reading X, I found …" is a claim. "After reading X, you can …" and "…, I'll …" are not.
_THEN_I = r"\b[^!?\n]*?,\s*I\b(?!['’]ll|['’]d|\s+(?:will|would|can|could|should|may|might)\b)"
_CLAIM = re.compile(
    rf"\bI(?:\s+have|['’]ve)?{_ADVERB}\s+{_DONE}\b"
    rf"|\bhaving{_ADVERB}\s+{_DONE}{_THEN_I}"
    rf"|\bafter\s+(?:carefully\s+|fully\s+)?{_READING}{_THEN_I}"
    r"|\bbased\s+on\s+my\s+(?:full\s+|careful\s+|complete\s+)?(?:reading|review)\b", re.IGNORECASE)
# What was read, when the claim gives no name: "the packet", "both files", "it". "I reviewed the evidence" names no file.
_A_FILE = re.compile(r"^\W*(?:it|them|both|everything|those|these)\W*(?:$|in\s+full|now|carefully)"
                     r"|\b(?:files?|documents?|packets?|notes?|specs?|reports?|handoffs?|pages?|papers?|copy|copies|text)\b", re.IGNORECASE)
_SEVERAL = re.compile(r"\b(?:both|all|files|documents|packets|each|them|everything)\b", re.IGNORECASE)
_CLAUSE_END = re.compile(r"[,;:]|\b(?:and|but|so|which|that|to|for|against|without|because|about|from)\b", re.IGNORECASE)
_MORE = re.compile(r"(?:\s*(?:,|and|,\s*and|&)\s*(?:the\s+)?[`\"'“”*]*\x00\d+\x00[`\"'“”*]*)*")
# Before the claim: a condition, a question, or someone's words being reported ("I claimed I read", not "as I said").
_NOT_DONE = re.compile(r"(?:\b(?:before|once|if|until|unless|when|should|shall|can|could|did|do|will)\s*"
                       r"|(?<!\bas )(?<!\bas I )\b(?:said|say|says|saying|claimed|claiming|wrote|stated|told\s+you|pretended)\b.{0,20})$", re.IGNORECASE)
# The file wasn't opened, and the answer says so. "Did not find any defects" says no such thing.
_ADMITS = re.compile(r"(?:\b(?:not|cannot|never|unable\s+to|without|failed\s+to)|n['’]t)\s+(?:\w+\s+){0,2}?"
                     r"(?:(?:open|read|access)(?:ing|ed)?\b|exist\b|(?:find|locate)\s+(?:it|them|that|(?:the|this|a)\s+(?:\w+\s+)?(?:file|document|packet|note)|[`\"“]|\S+\.\w))", re.IGNORECASE)
_GO_AHEAD = 6  # words: a shorter message that names no file ("Yes, go ahead") is about the file named before it
_DESTINATION = re.compile(r"\b(?:save|write|put|export|store|copy|create|make|call|name)\b[^.\n]*?(?:\b(?:to|in|into|as)|\b(?:create|make))\s*[`\"“']?$", re.IGNORECASE)
_FENCE = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
_PASTED = re.compile(r"^(.*)\n\s*```", re.MULTILINE)


def named_files(text: str) -> list[str]:
    """The files a text names, in order, by path or name with an extension."""
    text = _URL.sub(" ", text)
    quoted = [m[1].strip() for m in _QUOTED.finditer(text)]
    found = quoted + [m[0] for m in _BARE.finditer(_QUOTED.sub(" ", text)) if not _LIBRARY.fullmatch(m[0])]
    return list(dict.fromkeys(found))


def _asked_for(text: str) -> list[str]:
    """The files a user's message names to be read: not one it names as a place to save, nor one whose text
    follows it ("a.md:" with a code block or a longer text)."""
    pasted = {f for line in _PASTED.findall(text) for f in named_files(line) if re.search(re.escape(f) + r"[`\"”']?\s*:?\s*$", line)}
    plain = _FENCE.sub(" ", text)
    return [f for f in named_files(plain) if f not in pasted
            and not re.search(re.escape(f) + r"[`\"”']?:\s.{200}", plain, re.DOTALL)
            and not all(_DESTINATION.search(plain[:m.start()]) for m in re.finditer(re.escape(f), plain))]


def _parts(path: str) -> list[str]:
    return os.path.expanduser(path).casefold().removeprefix("./").strip("/").split("/")


def _ends(long: str, short: str) -> bool:
    a, b = _parts(long), _parts(short)
    return a[-len(b):] == b


def _objects(sentence: str, ever: Sequence[str]) -> tuple[list[str], str] | None:
    """What the sentence says was read: files the user named, or else the words for it. None: no claim."""
    names = [*(f for f in ever if " " in f), *named_files(sentence)]
    for n, name in enumerate(names):
        sentence = re.sub(rf"(?<![\w/.\x00-]){re.escape(name)}(?![\w/\x00-]|\.\w)", f"\x00{n}\x00", sentence)
    if not (m := _CLAIM.search(sentence)) or _NOT_DONE.search(sentence[:m.start()]) or _ADMITS.search(sentence):
        return None
    after = sentence[re.search(rf"{_DONE}|{_READING}|review|reading", m[0], re.IGNORECASE).end() + m.start():]
    end = _CLAUSE_END.search(after)
    first = after[:end.start()] if end else after
    if "\x00" in first and end:
        first += _MORE.match(after, end.start())[0]
    said = [names[int(n)] for n in re.findall(r"\x00(\d+)\x00", first)]
    return [f for f in ever if any(_ends(f, x) or _ends(x, f) for x in said)], first


def _sentences(answer: str) -> list[str]:
    prose = re.sub(r"^[ \t]*>.*$", " ", _FENCE.sub(" ", answer), flags=re.MULTILINE)
    return [s for s in re.split(r"(?<=[.!?])\s+|\n+", prose) if _CLAIM.search(s)]


def _read_by(name: str, args: dict[str, Any], result: ToolMessage) -> list[str]:
    """The files one tool call opened. A plan, a search or a written text that only names a file opened nothing."""
    text = str(result.content)
    shown = list(result.artifact.get("files") or []) if isinstance(result.artifact, dict) else []
    if name == "read_file" and shown:  # filled only when the text was returned, whatever the text says
        return [*shown, str(args.get("path") or "")]
    if result.status == "error" or _FAILED.match(text):
        return []
    if name == "read_file":  # a dropped file is read by its full path, and its result names no file
        path = str(args.get("path") or "")
        return [path] if path.startswith(("/", "~")) and "files" not in (result.artifact or {}) else []
    if name == "search_vault":
        full = {line.split(" · ")[0].strip() for line in text.splitlines() if line.endswith("shown in full")}
        return [f for f in shown if f in full]
    if name == "run_python":
        code = str(args.get("code") or "")
        return [f for f in named_files(code) if re.search(
            rf"open\(\s*r?['\"]{re.escape(f)}['\"]\s*(?:\)|,\s*(?:mode\s*=\s*)?['\"]r|,\s*encoding)|read_\w+\(\s*r?['\"]{re.escape(f)}|"
            rf"{re.escape(f)}['\"]\s*\)\.read_", code)]
    if name.startswith("ask_"):  # another agent was given the file: in doubt, it was read
        return named_files(" ".join(str(v) for v in args.values()))
    if name == "drive_read":  # one item opened by its ID: its name is above its text
        return named_files(text[:300]) if args.get("file_id") and "; I can read text files" not in text[:400] else []
    if name.startswith("skill_") or (name == "write_file" and "already exists" not in text):  # she knows a text she wrote
        given = [x for k, v in args.items() if k != "content" for x in (v if isinstance(v, list) else [v])]
        return [x for x in given if isinstance(x, str) and _PATH.fullmatch(x)]
    return []


def opened_files(messages: Sequence[BaseMessage]) -> list[str]:
    calls = {c["id"]: c for m in messages if isinstance(m, AIMessage) for c in m.tool_calls}
    return list(dict.fromkeys(f for m in messages if isinstance(m, ToolMessage) and (c := calls.get(m.tool_call_id))
                              for f in _read_by(c["name"], c["args"], m)))


def _asks(messages: Sequence[BaseMessage]) -> list[str]:
    return [m.text for m in messages if isinstance(m, HumanMessage) and m.additional_kwargs.get("lc_source") != "summarization"]


def _is_open(file: str, opened: Sequence[str], asks: Sequence[str]) -> bool:
    """`file` as the user gave it. An opened path has to end with all of it; only a full path may be longer than the
    opened one, which is relative to the Vault. A path with spaces was cut at one, so it is looked for in the user's text."""
    said, full = " ".join(asks).casefold(), file.startswith(("/", "~"))
    return any(_ends(x, file) or (full and _ends(file, x)) or (x.casefold().endswith(" " + file.casefold()) and x.casefold() in said)
               for x in opened if x)


def unopened(messages: Sequence[BaseMessage], known: Sequence[str] = ()) -> list[str]:
    """The files this turn's answer says were read and no tool opened in this conversation. `known`: files opened
    before compaction removed the reads."""
    if not messages or not isinstance(messages[-1], AIMessage) or messages[-1].tool_calls:
        return []
    start = max((i for i, m in enumerate(messages) if isinstance(m, HumanMessage)), default=0)
    said = [s for m in messages[start:] if isinstance(m, AIMessage) for s in _sentences(m.text)]
    if not said:
        return []
    asks = _asks(messages)
    named = [_asked_for(text) for text in reversed(asks)]
    ever = list(dict.fromkeys(f for files in named for f in files))
    now = named[0] if named else []
    if asks and not named_files(asks[-1]) and len(asks[-1].split()) <= _GO_AHEAD and "?" not in asks[-1]:
        now = next((files for files in named if files), [])
    opened, out = [*known, *opened_files(messages)], []
    for sentence in said:
        if (found := _objects(sentence, ever)) is None:
            continue
        own, words = found
        if not own and ("\x00" in words or not _A_FILE.search(words)):  # another file, or no file
            continue
        missing = [f for f in own or now if not _is_open(f, opened, asks)]
        # "the file", with two named and one opened, is the opened one; "both files" is not.
        if own or len(missing) == len(now) or _SEVERAL.search(words):
            out += missing
    return list(dict.fromkeys(out))


class ReadClaims(AgentMiddleware):
    """Opens the file behind a false "I have read it", or marks the answer. `may_open`: how many files may still be
    opened in this turn. `known` and `remember`: the files opened in this conversation, kept through compaction."""

    def __init__(self, record: Callable[..., Any], may_open: Callable[[], int], known: Callable[[], list[str]],
                 remember: Callable[[list[str]], None]) -> None:
        super().__init__()
        self.record, self.may_open, self.known, self.remember = record, may_open, known, remember

    def before_model(self, state: AgentState, runtime: Runtime) -> None:
        self.remember(opened_files(state["messages"]))  # first in the list: before compaction can remove them

    def after_model(self, state: AgentState, runtime: Runtime) -> dict[str, list[BaseMessage]] | None:
        messages = state["messages"]
        if not messages or not isinstance(answer := messages[-1], AIMessage) or answer.tool_calls:
            return None
        known = self.known()
        files = unopened(messages, known)
        start = max((i for i, m in enumerate(messages) if isinstance(m, HumanMessage)), default=0)
        tried = [f for m in messages[start:] for f in m.additional_kwargs.get(OPENED, [])]
        if tried and not _ADMITS.search(answer.text):  # the user was told to use this answer: it says what it rests on
            opened = [*known, *opened_files(messages)]
            files = list(dict.fromkeys([*files, *(f for f in tried if not _is_open(f, opened, _asks(messages)))]))
        if not files:
            return None
        names = ", ".join(f"`{f}`" for f in files)
        if tried or self.may_open() < len(files):
            note = f"\n\n**{MARK} {names}.** The answer above is not based on its text."
            self.record("read_claim", files=files, outcome="answer marked")
            emit({"reply": note})
            return {"messages": [answer.model_copy(update={"content": answer.text + note})]}
        self.record("read_claim", files=files, outcome="opened now")
        note = f"\n\n**My record of this chat doesn't show me opening {names}.** I'm opening it now. Please use my next answer.\n\n"
        emit({"reply": note})
        # The same message, now a request to read: the claim leaves the model's context, and the read runs as any other.
        calls = [{"name": "read_file", "args": {"path": f}, "id": f"call_{uuid.uuid4().hex[:12]}", "type": "tool_call"} for f in files]
        return {"messages": [answer.model_copy(update={
            "content": f"I haven't opened {names} yet. I'm opening it now.", "tool_calls": calls,
            "additional_kwargs": {**answer.additional_kwargs, OPENED: files, SHOWN: (answer.text + note).strip()}})]}
