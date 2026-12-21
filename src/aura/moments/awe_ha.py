"""English cues for review. No claim about the speaker's experience."""

import re


def signals(text: str, previous: str | None, extra: set[str]) -> tuple[str, set[str]]:
    line = " ".join(text.lower().split())
    technical = re.search(r"\b(run|build|fix|debug|test|deploy|commit|error|traceback)\b", line)
    context = "technical" if technical else "reflective"
    cues = set(extra)
    if re.search(
        r"\b(i (?:finally |now )?(?:get it|understand|realize[d]?)|it (?:just |finally )?clicked|that explains why)\b",
        line,
    ):
        cues.add("comprehension")
    if re.search(
        r"\b(i (?:had|got) (?:it|this) (?:all )?backwards?|i.ve been thinking .*backwards?|i used to think .+ but now)\b",
        line,
    ):
        cues.add("inversion")
    if re.search(r"\b(so it.s (?:basically|like)|in other words|the same pattern as|it.s as if)\b", line):
        cues.add("reframing")
    if previous == "technical" and not technical and re.search(r"\b(why|what if|does that mean|wait)\b", line):
        cues.add("pivot")
    if re.search(r"\b(wild|unreal|wow|mind.blown|mind.blowing|incredible)\b", line):
        cues.add("wonder")
    if re.search(r"\b(remember|save|mark) (?:this|that) as an? (?:awe.ha|aha) moment\b", line):
        cues.add("explicit")
    return context, cues


def candidate(cues: set[str]) -> bool:
    return bool(
        cues & {"explicit", "comprehension", "inversion"}
        or ("reframing" in cues and cues & {"cadence", "delivery", "pivot", "wonder"})
    )
