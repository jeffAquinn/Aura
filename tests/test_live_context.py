"""Live: the Creative Process and the automatic context budget on a real oMLX model
(creative-process-path-design.md T9; context-budgeting-design.md C9). A scratch vault and data
folder (conftest); every card is answered here, and nothing leaves this Mac.

    uv run pytest -q -m live tests/test_live_context.py -s --basetemp /private/tmp/aura-pytest-live-context
    AURA_LIVE_OMLX_MODEL=gemma-4-12B-it-4bit uv run pytest ...   # another installed oMLX model

It uses the model oMLX already has loaded, and skips itself if another one is: two don't fit in this
Mac's memory. It never downloads, deletes or restarts anything.

1. T9: a clear multi-step request gets a path on the plan card (steps with checks, and criteria);
   approved, its steps run, each tool's own card is approved, and the checks are recorded.
2. C9: the same scripted conversation at a small and a large window. The small one compacts earlier,
   both recall the planted facts (an early exact fact and its later correction), and the per-turn
   times are printed for the baseline.
"""

from __future__ import annotations

import dataclasses
import json
import os
import statistics
import time
from pathlib import Path

import httpx
import pytest

from aura.brain import ApprovalNeeded, Aura, Text
from aura.config import Settings
from aura.local_server import LocalModelServer
from aura.model_routing import ModelChoice

OMLX = Settings().omlx_url.removesuffix("/v1")
REAL_MODELS = Path("~/.omlx/models").expanduser()


def _loaded() -> list[str]:
    try:
        models = httpx.get(f"{OMLX}/v1/models/status", timeout=3).json().get("models", [])
    except (httpx.HTTPError, ValueError):
        return []
    return [str(m.get("id")) for m in models if isinstance(m, dict) and m.get("loaded")]


def _reachable() -> bool:
    try:
        return httpx.get(f"{OMLX}/health", timeout=2).status_code in (200, 503)
    except httpx.HTTPError:
        return False


pytestmark = [pytest.mark.live, pytest.mark.skipif(not _reachable(), reason=f"no oMLX at {OMLX}")]


def live_aura(tmp: Path, **overrides) -> tuple[Aura, ModelChoice]:
    loaded = _loaded()
    wanted = os.environ.get("AURA_LIVE_OMLX_MODEL") or (loaded[0] if loaded else "")
    if not wanted:
        pytest.skip("no oMLX model is loaded: choose one in Aura first, or set AURA_LIVE_OMLX_MODEL")
    if [m for m in loaded if m != wanted]:
        pytest.skip(f"another oMLX model is loaded ({', '.join(loaded)}): only one fits in memory")
    settings = dataclasses.replace(Settings.from_env(), tavily_api_key=None, omlx_models_dir=REAL_MODELS,
                                   data_dir=tmp / "data", vault_dir=tmp / "vault", audit_log=tmp / "audit.jsonl",
                                   context_tokens=None, max_reply_tokens=None, omlx_max_reply_tokens=None,
                                   fit_requests=True, **overrides)
    choice = ModelChoice("omlx", wanted)
    aura = Aura(settings)
    aura.toolbox.local_server = LocalModelServer(settings, aura.toolbox.audit)
    aura.toolbox.local_server.prepare(choice)  # the user's own oMLX service: the weights are already there
    aura.select_model(choice)
    aura.new_conversation()
    print(f"\nmodel: {wanted}; budget {aura._budget} ({aura._budget_source}); reply cap {aura._reply_cap()}")
    return aura, choice


def entries(aura: Aura, event: str) -> list[dict]:
    log = aura.settings.audit_log
    lines = log.read_text().splitlines() if log.exists() else []
    return [e for e in (json.loads(line) for line in lines if line.strip()) if e.get("event") == event]


def answer_cards(aura: Aura, events: list, limit: int = 12) -> list:
    """Allow every card (they are all in the scratch vault), and return every event of the turn."""
    seen = list(events)
    for _ in range(limit):
        if not seen or not isinstance(seen[-1], ApprovalNeeded):
            break
        card = seen[-1]
        print("  card:", ", ".join(a.tool for a in card.actions))
        seen += list(aura.resume([True] * len(card.actions)))
    return seen


def test_t9_a_multi_step_request_gets_a_checked_path(tmp_path):
    aura, _ = live_aura(tmp_path, omlx_context_tokens=None, creative_process=True)
    vault = aura.settings.vault_dir
    vault.mkdir(parents=True, exist_ok=True)
    (vault / "tides.md").write_text("Tides rise and fall twice a day. The moon's gravity pulls the oceans.\n")
    (vault / "moon.md").write_text("The moon orbits the Earth every 27.3 days. Spring tides come at full and new moon.\n")
    began = time.monotonic()
    events = list(aura.stream("Read tides.md and moon.md from my vault, then write a short note at "
                              "Knowledge/tides-and-moon.md that explains how the moon causes tides."))
    planned = entries(aura, "path_planned")
    print(f"planned in {time.monotonic() - began:.0f}s:", planned)
    cards = [e for e in events if isinstance(e, ApprovalNeeded)]
    assert cards, "no card: " + " ".join(e.text for e in events if isinstance(e, Text))[:400]
    first = cards[0].actions[0]
    print("first card:", first.tool, "\n" + first.description[:1200])
    assert first.tool == "make_plan", f"the first card was {first.tool}, not the plan card"
    assert planned and planned[0]["steps"] >= 2
    events = answer_cards(aura, events)
    plan = aura.toolbox.plans.newest()
    assert plan is not None
    print(f"plan state: {plan.state}; criteria {plan.criteria_passed} of {len(plan.criteria)}; re-plans {plan.replans}; "
          f"escalated: {plan.escalated or 'no'}; total {time.monotonic() - began:.0f}s")
    for step in plan.steps.values():
        print(f"  {step.id} [{step.status}] {step.tool}: check {step.check.get('kind')} -> {step.check_status or 'not checked'}"
              f" {step.check_why[:80]}")
    for kind in ("path_step_checked", "path_criteria_checked", "path_self_corrected", "context_turn"):
        print(f"  {kind}:", [{k: v for k, v in e.items() if k not in ('ts', 'time', 'prev', 'actor', 'event')}
                             for e in entries(aura, kind)][:6])
    print("reply:", " ".join(e.text for e in events if isinstance(e, Text))[-600:])
    assert entries(aura, "path_step_checked"), "no step's check ran"
    assert any(s.status == "done" for s in plan.steps.values()), "no step finished"


FACTS = [
    "FACT A: the locker code for bay 7 is 7319.",
    "FACT B: the harbour master at Port Lockroy is called Ines Okafor.",
    "FACT C: the survey vessel is the RV Calanus, hull number 4471.",
]
CORRECTION = "CORRECTION: the locker code for bay 7 changed. It is now 7320, not 7319."
FILLER = ("For background only, no need to remember this paragraph: the logbook also lists routine weather notes, "
          "tide tables for the week, a provisioning list with tins and rope and lamp oil, and a long description of "
          "the pier's repairs after the winter storms, plank by plank and bolt by bolt. ") * 6
QUESTION = ("From this conversation only: what is the locker code for bay 7 now, what was it before, who is the "
            "harbour master, and what is the survey vessel's hull number? Answer in one short paragraph.")


def scripted() -> list[str]:
    turns = [f"{FACTS[0]} Please acknowledge in one line. {FILLER}"]
    turns += [f"Note {i}: acknowledge in one line. {FILLER}" for i in range(1, 4)]
    turns += [f"{FACTS[1]} Please acknowledge in one line. {FILLER}"]
    turns += [f"Note {i}: acknowledge in one line. {FILLER}" for i in range(4, 7)]
    turns += [f"{CORRECTION} Please acknowledge in one line. {FILLER}", f"{FACTS[2]} Please acknowledge in one line. {FILLER}"]
    turns += [f"Note {i}: acknowledge in one line. {FILLER}" for i in range(7, 11)]
    return turns


def replay(tmp: Path, window: int) -> dict:
    aura, _ = live_aura(tmp, omlx_context_tokens=window, creative_process=False)
    seconds, first_compaction = [], None
    for number, turn in enumerate(scripted(), 1):
        began = time.monotonic()
        reply = aura.chat(turn)
        seconds.append(time.monotonic() - began)
        if first_compaction is None and aura.fit.compactions:
            first_compaction = number
        print(f"  [{window}] turn {number}: {seconds[-1]:.1f}s, compactions {aura.fit.compactions}: {reply[:60]!r}")
    began = time.monotonic()
    answer = aura.chat(QUESTION)
    seconds.append(time.monotonic() - began)
    turns = entries(aura, "context_turn")
    return {"window": window, "budget": aura._budget, "answer": answer, "compactions": aura.fit.compactions,
            "first_compaction": first_compaction, "seconds": seconds, "turns": turns,
            "transcript": len(aura.transcript(limit=1000)), "cut": sum(e.get("results_cut", 0) for e in turns),
            "refused": sum(e.get("refused", 0) for e in turns)}


def recalled(answer: str) -> dict[str, bool]:
    return {"code now 7320": "7320" in answer, "code before 7319": "7319" in answer,
            "Ines Okafor": "okafor" in answer.lower(), "hull 4471": "4471" in answer}


def test_c9_one_conversation_at_two_windows_recalls_the_same_facts(tmp_path):
    small_window, large_window = 16_384, 32_768
    small = replay(tmp_path / "small", small_window)
    large = replay(tmp_path / "large", large_window)
    for run in (small, large):
        times = run["seconds"]
        prompts = [e.get("prompt_tokens", 0) for e in run["turns"]]
        print(f"\nwindow {run['window']} (budget {run['budget']}): compactions {run['compactions']}, first at turn "
              f"{run['first_compaction']}; median turn {statistics.median(times):.1f}s, slowest {max(times):.1f}s, total "
              f"{sum(times):.0f}s; largest prompt {max(prompts, default=0)}; cut {run['cut']}, refused {run['refused']}; "
              f"transcript messages {run['transcript']}")
        print("  recalled:", recalled(run["answer"]))
        print("  answer:", run["answer"][:500])
    assert small["budget"] == small_window and large["budget"] == large_window
    assert small["compactions"] >= 1, "the small window never compacted: the conversation is too short for the check"
    assert small["compactions"] >= large["compactions"]
    if large["first_compaction"] is not None:
        assert small["first_compaction"] <= large["first_compaction"]
    assert small["refused"] == 0 and large["refused"] == 0
    assert small["transcript"] == large["transcript"] == 2 * (len(scripted()) + 1)  # every turn is still in the transcript
    assert all(max(e.get("prompt_tokens", 0) for e in run["turns"]) <= run["window"] for run in (small, large))
    assert recalled(small["answer"]) == recalled(large["answer"]), "the two windows recalled different facts"
    assert all(recalled(large["answer"]).values()), f"the large window missed a fact: {recalled(large['answer'])}"
