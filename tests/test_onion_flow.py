"""A new conversation may reuse evidence, never another interest's scaffolding."""
import json
import threading

import pytest
from conftest import make_aura
from langchain_core.messages import AIMessage

from aura import onion, onion_flow
from aura.model_routing import ModelChoice

QUESTION = "How does the sharding of this database affect latency?"


def setup_journal(folder, interest="Engineering", **extra):
    folder.mkdir(exist_ok=True, parents=True)
    (folder / onion.FILE).write_text(json.dumps({
        "activeInterest": interest, "interests": ["Engineering", "Art"], "logs": [
            {"interest": "Engineering", "project": name, "xp": 25, "note": "NEVER QUOTE"}
            for name in ("Night Market", "Red Lantern")
        ], **extra,
    }))


def turn(folder, text, chat="local", **kwargs):
    flow = onion_flow.plan(folder, text, chat, **kwargs)
    assert flow is not None
    flow.commit(folder)
    return flow.index["topics"][0]


def test_language_is_a_hint_and_clarity_can_be_demonstrated(tmp_path):
    setup_journal(tmp_path)
    first = turn(tmp_path, QUESTION)
    assert first["dense"] and first["mode"] == "deep" and not first["resolved"]
    click = turn(tmp_path, "Now I understand. Latency rises because a query crosses shards.")
    assert click["quick"] and click["lastResolution"] == 2 and click["synthesis"]
    assert click["mode"] == "core"
    assert turn(tmp_path, "I'm still confused about sharding. Use a simpler analogy.")["mode"] == "bridge"
    assert turn(tmp_path, "Go deeper.")["mode"] == "deep"
    assert turn(tmp_path, "Go deeper.")["mode"] == "core"
    assert turn(tmp_path, "Start from scratch.")["mode"] == "bridge"


def test_quick_acknowledgement_is_weaker_than_synthesis(tmp_path):
    turn(tmp_path, "Explain recursion.")
    row = turn(tmp_path, "Got it.")
    assert row["quick"] and not row["synthesis"] and row["mode"] == "deep"


def test_velocity_and_recovery_are_scoped(tmp_path):
    setup_journal(tmp_path)
    for n in range(1, 4):
        row = turn(tmp_path, "Explain recursion.")
        assert row["turns"] == n
        assert row["resistance"] == (n == 3)
    click = turn(tmp_path, "Now I get it.")
    assert not click["quick"] and click["lastResolution"] == 4
    assert turn(tmp_path, "Explain pottery.")["turns"] == 1
    assert onion_flow.plan(tmp_path, "Why?", "unrelated") is None
    setup_journal(tmp_path, "Art")
    assert turn(tmp_path, "Explain recursion.")["turns"] == 1
    assert turn(tmp_path, "Explain Night Market.")["connections"] == 0


def test_links_are_distinct_and_reusable(tmp_path):
    setup_journal(tmp_path)
    row = turn(tmp_path, "Compare Night Market with Night Market.")
    assert row["connections"] == 1
    row = turn(tmp_path, "Compare Night Market with Red Lantern.")
    assert row["connections"] == 2 and row["mode"] == "core"
    row = turn(tmp_path, "Explain the Wisdom behind Night Market.", wisdom="[source: Wisdom/Principles.md, Night Market]")
    assert row["connections"] == 3
    assert turn(tmp_path, "Explain the Wisdom behind Night Market.", wisdom="[source: Wisdom/Principles.md, Night Market]")["connections"] == 3
    turn(tmp_path, "Explain recursion.")
    turn(tmp_path, "Now I understand recursion.")
    assert turn(tmp_path, "Explain the Useful Lie of recursion.")["connections"] >= 1
    assert (tmp_path / onion_flow.FILE).stat().st_mode & 0o777 == 0o600
    assert "NEVER QUOTE" not in (tmp_path / onion_flow.FILE).read_text()


@pytest.mark.parametrize("text", ["Thanks.", "How do I rename this file?", "Explain my password abc.",
                                  "Explain Engineering and Art.", "/explain recursion", "Open the calendar."])
def test_skip_unrelated_or_sensitive_requests(tmp_path, text):
    setup_journal(tmp_path)
    assert onion_flow.plan(tmp_path, text, "local") is None


def test_pause_reset_and_bad_data(tmp_path):
    setup_journal(tmp_path)
    turn(tmp_path, QUESTION)
    setup_journal(tmp_path, autoGrowth=False)
    assert onion_flow.plan(tmp_path, QUESTION, "local") is None
    setup_journal(tmp_path, flowEpoch="after-reset")
    assert turn(tmp_path, QUESTION)["turns"] == 1
    (tmp_path / onion_flow.FILE).write_text("not-json")
    assert onion_flow.plan(tmp_path, QUESTION, "local") is None


def test_real_prompt_is_local_and_does_not_include_the_index(settings):
    setup_journal(settings.data_dir)
    aura, model = make_aura(settings, AIMessage("First"), AIMessage("Next"))
    aura.active_model = ModelChoice("omlx", "m")
    list(aura.stream(QUESTION))
    first = model.agent_calls()[-1][0].content
    assert "Skip introductory definitions" in first and "Leave out trade-offs" not in first
    assert "NEVER QUOTE" not in first and "Night Market" not in first
    list(aura.stream("I'm confused."))
    assert "Offer a bridge" in model.agent_calls()[-1][0].content
    assert json.loads((settings.data_dir / onion_flow.FILE).read_text())["topics"][0]["mode"] == "bridge"


@pytest.mark.parametrize(("provider", "origin"), [("anthropic", "mac"), ("omlx", "slack")])
def test_cloud_and_remote_turns_do_not_observe(settings, provider, origin):
    setup_journal(settings.data_dir)
    aura, model = make_aura(settings, AIMessage("ok"))
    aura.active_model = ModelChoice(provider, "m")
    list(aura.stream(QUESTION, origin=origin))
    assert "Skip introductory definitions" not in model.agent_calls()[-1][0].content
    assert not (settings.data_dir / onion_flow.FILE).exists()


def test_cancelled_reply_does_not_count(settings):
    setup_journal(settings.data_dir)
    aura, _ = make_aura(settings, AIMessage("ok"))
    aura.active_model = ModelChoice("omlx", "m")
    cancel = threading.Event()
    for _ in aura.stream(QUESTION, cancel=cancel):
        cancel.set()
    assert not (settings.data_dir / onion_flow.FILE).exists()


def test_a_related_but_distinct_topic_can_use_prior_resolution(tmp_path):
    turn(tmp_path, "Explain the moral code.")
    turn(tmp_path, "Now I understand the moral code.")
    row = turn(tmp_path, "How do ethical frameworks compare?")
    assert row["mode"] == "core" and row["connections"] == 1


def test_a_pivot_can_inform_the_bridge_without_exposing_a_note(tmp_path):
    from datetime import UTC, datetime

    setup_journal(tmp_path, logs=[{"xp": 25, "interest": "Engineering", "pivot": {"why": "private"},
                                  "ts": datetime.now(UTC).isoformat()}])
    flow = onion_flow.plan(tmp_path, "I'm stuck on recursion.", "chat")
    assert "blocking assumption" in flow.guidance and "private" not in flow.guidance
    setup_journal(tmp_path, autoGrowth=False)
    flow.commit(tmp_path)
    assert not (tmp_path / onion_flow.FILE).exists()
