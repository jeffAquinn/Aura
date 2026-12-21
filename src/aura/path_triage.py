"""Small, deterministic gates for deciding when a user turn needs a path plan."""

from __future__ import annotations

import re

# A new plan asked for in plain words. "Show me the plan" is about one that exists; a meal plan is a document.
_NEW_PLAN = (r"(?:(?:step[- ]by[- ]step|detailed|structured|simple|short|quick|rough|clear|new|better|good|proper|full|complete|"
             r"careful|brief|solid|project)\s+){0,2}plan\b")
_EXPLICIT_PLAN = re.compile(
    r"(?im)^\s*(?:please\s+)?(?:plan\s*:|project\s*:|plan\s+mode\b|plan\s+(?=\S))"
    r"|\b(?:use|enter|switch\s+to)\s+plan\s+mode\b"
    r"|\b(?:make|create|write(?:\s+up)?|draft|give|show|propose|prepare|come\s+up\s+with|put\s+together|work\s+out)\s+"
    rf"(?:me\s+|us\s+)?an?\s+{_NEW_PLAN}"
    r"|\bmake\s+(?:the|that)\s+plan(?=\s*(?:$|[.!?,]))"
    rf"|(?<!do )(?<!should )\bI(?:\s+would|['’]d)?\s+(?:want|need|like)\s+an?\s+{_NEW_PLAN}"
    r"|\b(?:can|could|will|would)\s+you\s+(?:please\s+)?plan\s+(?=\S)|\bhelp\s+me\s+plan\b"
)
_PLAN_COMMAND = re.compile(r"(?is)\s*/plan(?:\s+(.*?))?\s*")
# "Don't make a plan": the refusal has to govern the words that ask, so "Don't start yet, make a plan" still asks.
_NOT_THIS = re.compile(r"(?i)\b(?:don['’]?t|do\s+not|never|not|no\s+need|rather\s+not)\s+(?:(?:want|need|have|you|to|just|even|bother|please)\s+)*$")
_DROPS_PLAN = re.compile(
    r"(?i)\b(?:(?:don['’]?t|do\s+not|no\s+need\s+to)\s+(?:want|need|make|use|write|bother\s+with)\s+(?:an?|any|the)\s+plan"
    r"|(?:without|skip|forget|drop|no\s+need\s+for)\s+(?:an?|any|the)\s+plan|no\s+plan|never\s*mind)\b"
)
_YES = re.compile(r"(?i)\s*(?:(?:yes|yep|yeah|ok|okay|sure|please|go ahead|do it|do that)[ ,.!]*)+")
_MULTI_ARTIFACT = re.compile(
    r"\b(?:multiple|several|across)\s+(?:[\w-]+\s+){0,2}"
    r"(?:files?|folders?|documents?|repositories|repos|systems)\b"
    r"|\b(?:multi[- ]file|cross[- ]file|cross[- ]folder)\b",
    re.IGNORECASE,
)
_MULTI_SOURCE = re.compile(
    r"\b(?:multiple|several|different)\s+(?:independent\s+)?sources\b"
    r"|\bmulti[- ]source\b"
    r"|\b(?:compare|synthesize|reconcile)\b.{0,100}\b(?:sources|studies|papers|articles|reports|"
    r"datasets|documents|options|systems)\b",
    re.IGNORECASE,
)
_TRANSFORMATIVE = re.compile(
    r"\b(?:refactor|migrate|reorganize|architect(?:ure|ural)?|end[- ]to[- ]end|"
    r"long[- ]term project|build a new skill|audit the entire)\b",
    re.IGNORECASE,
)
_HIGH_RISK_CHANGE = re.compile(
    r"\b(?:delete|remove|overwrite|migrate|deploy|publish|change permissions|"
    r"rotate credentials|production rollout)\b"
    r"|\b(?:change|disable|grant|modify|weaken|remove)\b.{0,60}"
    r"\b(?:security|authentication|encryption|permissions|credentials|production)\b",
    re.IGNORECASE,
)
_SEQUENCED_ACTIONS = re.compile(
    r"\b(?:then|after that|before that|once .*? is done|first .*? then)\b",
    re.IGNORECASE,
)
_ACTION = re.compile(
    r"\b(?:read|search|compare|summari[sz]e|draft|write|create|update|edit|report|"
    r"review|verify|test|deploy|publish|send|delete|migrate|refactor)\b",
    re.IGNORECASE,
)
_FILE_PATH = re.compile(r"(?<!\w)[\w./-]+\.(?:py|swift|js|ts|tsx|jsx|md|toml|json|yaml|yml|sh)\b", re.IGNORECASE)


# A vague request (resolution-design.md, S4): nothing but a broad verb and a broad thing. Any detail, such as a
# file, a number, "by …" or "until …", makes it clear enough to start.
_ASKING = r"(?:(?:please|can you|could you|would you|will you|i want (?:you )?to|i need (?:you )?to|i'd like (?:you )?to|let's|aura),?\s+)*"
_THING = (r"(?:(?:my|our|the|this|these|some|all(?: my| the)?)\s+)?(?:notes?|files?|folders?|documents?|docs|vault|project|work|writing|"
          r"report|workflow|ideas?|research|plans?|code|app|website|schedule|thoughts|stuff|things?|everything|life|system)")
_VAGUE = (
    (re.compile(rf"{_ASKING}(?:tidy|tidy up|sort|sort out|clean|clean up|organi[sz]e|reorgani[sz]e|declutter)\s+{_THING}", re.IGNORECASE),
     ("Everything is grouped by subject", "Duplicates and out-of-date parts are found", "There is one overview of what is where")),
    (re.compile(rf"{_ASKING}(?:improve|fix|enhance|polish|upgrade|optimi[sz]e|make)\s+{_THING}(?:\s+(?:better|nicer|good|great|work better))?",
                re.IGNORECASE),
     ("It is shorter and easier to follow", "Mistakes are found and corrected", "What is missing is added")),
    (re.compile(rf"{_ASKING}(?:help(?: me)?(?: with| on)?|work on|look (?:at|into|over)|deal with|handle|do something (?:about|with))\s+{_THING}",
                re.IGNORECASE),
     ("You know where it stands now", "What is wrong or missing is listed", "The next steps are decided")),
)
_PLAN_PREFIX = re.compile(r"(?i)^\s*(?:please\s+)?(?:plan|project)\s*:\s*")
AIM_QUESTION = "What would make this a success?"


# Complex work the planner found no agreement for, twice (Aura's design review, 2026-12-18): the user gives it.
AGREEMENT_QUESTION = ("I couldn't turn this into a plan with a clear finish. What should be true when it is done?\n\n"
                      "Answer in one line, or say “go ahead” and I'll start without a plan.")
_GO_AHEAD = re.compile(r"(?i)\s*(?:yes|yep|ok|okay|sure|please)?[ ,.!]*(?:go ahead|go on|go|start|do it|just do it|just start|proceed|continue|yes|ok|okay|sure)[ .!]*")


def goes_ahead(answer: str) -> bool:
    return bool(_GO_AHEAD.fullmatch(answer))


def vague_aims(request: str) -> list[str]:
    """Two to four aims to choose from when a request names no result at all; none for any other request."""
    text = _PLAN_PREFIX.sub("", " ".join((request or "").split())).rstrip(" .!?")
    return next((list(aims) for pattern, aims in _VAGUE if pattern.fullmatch(text)), [])


def aim_question(aims: list[str]) -> str:
    return "\n".join([AIM_QUESTION, "", *(f"{i}. {aim}." for i, aim in enumerate(aims, 1)), "",
                      "Answer with a number, or in your own words."])


# Not an aim: a short refusal or greeting by itself, a change of mind, or a message that opens as a new request.
# In doubt the turn runs as an ordinary one: the question is still in the conversation.
_ASKS = r"(?:please|can you|could you|now)\s+"
_ACTS = r"(?:tell|give|send|write|create|make(?! sure\b)|delete|move|remind|add|explain|what|what's|who|when|where|which|why|how|is|are|do|does|did|can|could|would|will|let's)"
_MAY_ACT = r"(?:open|show|read|search|look|find|play|call|check|run|list)"  # "Open Safari", but "Open points have an owner"
_NOT_AN_AIM = re.compile(
    r"(?:(?:no|nope|yes|yep|ok|okay|sure|stop|skip|cancel|nothing|later|hi|hello|hey|thanks|thank you)[ ,.!]*$"
    r"|(?:hi|hello|hey|thanks|thank you|never ?mind|forget (?:it|that)|not now|don't|do not|actually|instead|wait)\b"
    rf"|(?:{_ASKS})+(?:{_ACTS}|{_MAY_ACT})\b|{_ACTS}(?![\w-])|{_MAY_ACT}(?![\w-]))",
    re.IGNORECASE)
# What follows such a word when it opens a statement about the result (Aura's review, 2026-12-18): it says how each
# thing is, and neither points at a thing nor at the user.
_STATES = re.compile(rf"(?i){_MAY_ACT}\s+(?!(?:the|a|an|this|that|these|those|it|them|out|up|for|at|if|whether)\b)(?!.*\b(?:me|my|mine|us|our)\b)"
                     r".*\b(?:each|every|all|both|no|is|are|has|have|exists?)\b")


def chosen_aim(asked: object, answer: str) -> str | None:
    """The request with the aim the user gave, by number or in words. None when the answer stands by itself: a
    question, a new request, a "never mind", or words about a request that needs no plan."""
    if not isinstance(asked, dict):
        return None
    request, said = str(asked.get("request") or ""), " ".join(answer.split())
    if number := re.fullmatch(r"(\d)\s*[.)]?", said):
        aims, n = asked.get("aims") or [], int(number[1])
        return f"{request}. What success means: {aims[n - 1]}" if 1 <= n <= len(aims) else None
    if (not needs_path_plan(request) or needs_path_plan(said) or not said or len(said) > 300 or said.endswith("?")
            or (_NOT_AN_AIM.match(said) and not _STATES.match(said))):
        return None
    return f"{request}. What success means: {said}"


def has_explicit_plan_intent(request: str) -> bool:
    """Recognize deliberate plan commands while avoiding incidental mentions of plan mode."""
    text = request or ""
    return any(not _NOT_THIS.search(text[:found.start()]) for found in _EXPLICIT_PLAN.finditer(text))


def drops_plan(text: str) -> bool:
    """The user refuses a plan, or takes a request for one back."""
    return bool(_DROPS_PLAN.search(text)) and not has_explicit_plan_intent(text)


def mentions_plan(text: str) -> bool:
    return bool(re.search(r"(?i)\bplan(?:s|ned|ning)?\b", text))


def accepts_plan(offer: str, answer: str) -> bool:
    """A plain yes to a message in which Aura offered a plan."""
    return "?" in offer and mentions_plan(offer) and bool(_YES.fullmatch(answer))


def plan_command(text: str) -> str | None:
    """What follows /plan at the start of a message ("" when nothing does); None for any other message."""
    said = _PLAN_COMMAND.fullmatch(text or "")
    return (said[1] or "") if said else None


def needs_path_plan(request: str) -> bool:
    """Return whether the request clearly needs multi-step structure or explicitly asks for it.

    Unclear conceptual requests stay in ordinary dialogue, where Aura can ask the user to choose a
    goal or clarify scope before proposing a path. This classifier only selects the planning call;
    it never approves a plan or any tool action.
    """
    text = " ".join((request or "").split())
    if not text:
        return False
    if has_explicit_plan_intent(text):
        return True
    if (_MULTI_ARTIFACT.search(text) or _MULTI_SOURCE.search(text)
            or _TRANSFORMATIVE.search(text) or _HIGH_RISK_CHANGE.search(text)):
        return True
    if len(_FILE_PATH.findall(text)) >= 2:
        return True
    return bool(_SEQUENCED_ACTIONS.search(text) and len(_ACTION.findall(text)) >= 2)
