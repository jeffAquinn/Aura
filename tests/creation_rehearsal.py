"""Offline scorekeeper rehearsal. Choices are fixture labels, never parsed chat."""

import argparse
from dataclasses import dataclass, replace
from enum import Enum, auto
from uuid import uuid4


class Step(Enum):
    START = auto()
    BRIEF = auto()
    PLAN = auto()
    SETUP = auto()
    CHECK = auto()
    CLARIFY = auto()
    DECIDE = auto()
    PAUSED = auto()
    DRAFT = auto()
    DONE = auto()


PROMPTS = {
    Step.START: "Let's make a scorekeeper. Checking the simulated model.",
    Step.BRIEF: "Does this fit? Change it with 'brief: your new idea'.",
    Step.PLAN: "Local plan ready for review. Nothing has been built.",
    Step.SETUP: "No model here. Keep your draft or rehearse a cloud test?",
    Step.CHECK: "A provider would receive a sample and could charge up to $0.01. "
                "No game files. What would leave your laptop and could it cost money?",
    Step.CLARIFY: "Only the game runs offline. The test would send a sample and may cost money. Try again?",
    Step.DECIDE: "Allow one simulated sample test with a $0.01 cap? You can decline.",
    Step.PAUSED: "No answer. Paused without permission.",
    Step.DRAFT: "Draft kept for this rehearsal. Nothing sent.",
    Step.DONE: "Simulated permission only. No network request or charge.",
}

LESSONS = {
    "storage": {
        "what": "The scores can stay in this browser profile.",
        "why": "Other people sharing the profile can see them. Clearing site data can erase them.",
        "try": "Reload the game, then compare a separate browser profile. Which one remembers?",
    },
    "permissions": {
        "what": "One test can send a sample only.",
        "why": "Connecting a service and sharing the game are separate decisions.",
        "try": "Decline the test. What can you still do with the draft?",
    },
}

DEPTHS = {"short": "short", "learn": "learn", "teach": "deep"}

TRANSITIONS = {
    Step.START: {"ready": Step.BRIEF, "missing": Step.SETUP},
    Step.BRIEF: {"accept brief": Step.PLAN},
    Step.SETUP: {"simulate": Step.CHECK},
    Step.CHECK: {"sample and possible charge": Step.DECIDE, "offline": Step.CLARIFY},
    Step.CLARIFY: {"retry": Step.CHECK},
}


@dataclass(frozen=True)
class Session:
    step: Step = Step.START
    permissions: str = "learn"
    storage: str = "learn"
    brief: str = "One screen, two players, undo and resume offline."
    missing: bool = False
    card: str | None = None
    paused_at: Step | None = None

    def lesson(self, topic):
        sections = LESSONS[topic]
        count = {"short": 1, "learn": 2, "deep": 3}[getattr(self, topic)]
        return dict(list(sections.items())[:count])

    @property
    def simulated_grant(self):
        return self.step is Step.DONE

    def answer(self, choice: str, *, card: str | None = None):
        if self.step in (Step.DRAFT, Step.DONE):
            return self
        if choice in ("decline", "stop"):
            return replace(self, step=Step.DRAFT, card=None)
        if self.step is Step.PAUSED:
            if choice != "retry":
                return self
            return replace(self, step=self.paused_at, paused_at=None)
        if not choice.strip():
            resume = Step.SETUP if self.step in (Step.CHECK, Step.CLARIFY, Step.DECIDE) else self.step
            return replace(self, step=Step.PAUSED, card=None, paused_at=resume)
        mode, _, topic = choice.partition(" ")
        if mode in DEPTHS and topic in LESSONS:
            return replace(self, **{topic: DEPTHS[mode]})
        if choice == "edit" and self.step is not Step.START:
            return replace(self, step=Step.BRIEF, card=None)
        if self.step is Step.BRIEF and choice.startswith("brief:"):
            return replace(self, brief=choice[6:].strip() or self.brief)
        if self.step is Step.START and choice == "missing":
            return replace(self, step=Step.SETUP, missing=True)
        if self.step is Step.BRIEF and choice == "accept brief" and self.missing:
            return replace(self, step=Step.SETUP)
        if self.step is Step.SETUP and choice == "simulate":
            return replace(self, step=Step.CHECK, card=uuid4().hex[:12])
        if self.step is Step.DECIDE:
            if choice == "allow once" and card and card == self.card:
                return replace(self, step=Step.DONE)
            return replace(self, step=Step.CLARIFY, card=None)
        if self.step is Step.CLARIFY and choice == "retry":
            return replace(self, step=Step.CHECK, card=uuid4().hex[:12])
        return replace(self, step=TRANSITIONS.get(self.step, {}).get(choice, self.step))


def interact(read=input, write=print):
    """Run one in-memory session. A blank or exhausted input ends the loop."""
    s = Session()
    write("Simulation only. Use fictional details. Nothing is saved or sent.")
    write("Try short, learn or teach followed by storage or permissions. Type stop to leave.")
    while True:
        write(f"[{s.step.name}] {PROMPTS[s.step]}")
        if s.step in (Step.BRIEF, Step.PLAN, Step.SETUP, Step.DRAFT):
            write(f"Brief: {s.brief}")
        if s.step in (Step.DRAFT, Step.DONE, Step.PAUSED):
            return s
        choices = list(TRANSITIONS.get(s.step, {}))
        if s.step is Step.PLAN:
            choices.append("finish")
        if s.step is Step.DECIDE:
            choices.append(f"allow once {s.card}")
        if s.step is not Step.START:
            choices.extend(["edit", "decline"])
        write(" | ".join(choices))
        try:
            choice = read()
        except (EOFError, StopIteration):
            choice = ""
        if choice == "finish" and s.step is Step.PLAN:
            return s
        if choice.startswith("allow once "):
            s = s.answer("allow once", card=choice.removeprefix("allow once "))
        else:
            s = s.answer(choice)
        mode, _, topic = choice.partition(" ")
        if mode in DEPTHS and topic in LESSONS:
            for title, line in s.lesson(topic).items():
                write(f"{title}: {line}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interactive", action="store_true")
    if parser.parse_args().interactive:
        interact()
        raise SystemExit
    for path in [
        ["ready", "accept brief", "edit"],
        ["missing", "simulate", "short permissions", "teach storage", "offline",
         "retry", "sample and possible charge", "", "retry", "simulate", "sample and possible charge", "decline"],
    ]:
        s = Session()
        print(PROMPTS[s.step])
        for event in path:
            s = s.answer(event)
            print(f"> {event or '[empty reply]'}\n{PROMPTS[s.step]}")
