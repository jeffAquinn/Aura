"""Model advice (docs/model-advice.md): measuring how well the model fits the task (T3)."""

from __future__ import annotations

import pytest
from conftest import call, make_aura, tool_turn
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from aura import model_settings as ms
from aura.brain import ApprovalNeeded, Changed
from aura.model_advice import Advice, FitRecord, ModelOption, TaskNeed, advise, options
from aura.model_routing import ModelChoice


def measured(prompt: int, output: int = 40, seconds: float = 2.0, kind: str = "agent") -> dict:
    return {"kind": kind, "prompt_tokens": prompt, "output_tokens": output, "generation_duration": seconds,
            "output_tokens_per_second": output / seconds, "total_duration": seconds + 1}


def test_a_record_keeps_recent_calls_compactions_and_overflows():
    fit = FitRecord("ollama:gemma4:26b", budget=16_384)
    for prompt in (9_000, 12_000):
        fit.called(measured(prompt))
    fit.called(measured(3_000, output=3_500, seconds=280, kind="summary"))
    fit.compacted(room=7_600, overhead=8_800, summary_tokens=5_900)
    fit.called(measured(16_500))  # over the window

    assert [c.kind for c in fit.calls] == ["agent", "agent", "summary", "agent"]
    assert fit.agent_calls() == 3 and fit.compactions == 1
    assert (fit.room, fit.overhead, fit.summary_tokens) == (7_600, 8_800, 5_900)
    assert fit.overflows() == 1
    assert fit.compaction_share() == 1 / 3  # compactions per agent call, over the recent calls
    assert fit.summary_seconds() == 281  # the time the summaries took


def test_a_turn_fills_the_record_and_the_app_sees_only_agent_calls(settings):
    import dataclasses

    from langchain_core.messages.utils import count_tokens_approximately

    probe, probe_model = make_aura(settings)
    probe.chat("hi")
    budget = max(2000, 2 * count_tokens_approximately(probe_model.agent_calls()[0][:1]))  # room: about half
    aura, _ = make_aura(dataclasses.replace(settings, data_dir=settings.data_dir / "2"),
                            context_tokens=budget, report_usage=True)  # fmt: skip
    shown = []
    # The room to fill is as large as the system prompt, so the turns it takes grow with the prompt: 60
    # stopped being enough on 2027-01-01 (tests/test_brain.py's TURNS_TO_FIRE says the same).
    for i in range(90):
        shown += [e for e in aura.stream(f"Fact {i}: " + "detail " * 20)
                  if isinstance(e, Changed) and e.kind == "performance"]
        if aura.fit.compactions:  # the record keeps only recent calls: stop while the summary is one
            break

    fit = aura.fit
    assert fit.model == f"{aura.active_model.provider}:{aura.active_model.model}" and fit.budget == budget
    assert fit.compactions >= 1 and fit.summary_tokens and fit.room
    assert {c.kind for c in fit.calls} == {"agent", "summary"}
    assert shown and all(e.data.get("kind", "agent") == "agent" for e in shown)  # a summary's speed isn't the reply's


def test_switching_models_starts_a_new_record(settings):
    aura, _ = make_aura(settings, report_usage=True)
    aura.chat("hi")
    assert aura.fit.calls
    aura.select_model(ModelChoice("ollama", "qwen3.5:9b"))

    assert aura.fit.model == "ollama:qwen3.5:9b" and not aura.fit.calls


# ── T4: the advice rules ───────────────────────────────────────────────────────────────────


GB = 1 << 30
GEMMA26 = ModelOption(ModelChoice("ollama", "gemma4:26b"), weights_bytes=16 * GB, max_window=131_072,
                      window=16_384, kv_bytes_per_token=0, effort="high")
GEMMA12 = ModelOption(ModelChoice("ollama", "gemma4:12b"), weights_bytes=8 * GB, max_window=131_072, window=16_384)
CLAUDE = ModelOption(ModelChoice("anthropic", "claude-sonnet-5-5"), weights_bytes=0, max_window=200_000,
                     window=200_000, local=False)
TIDES = TaskNeed(tools=["search_vault", "think", "review", "write_file"], overhead=8_800, summary=5_900, history=4_000)


def test_todays_case_gets_a_larger_window_for_the_same_model_and_lower_effort():
    advice = advise(TIDES, GEMMA26, [GEMMA26, GEMMA12, CLAUDE], memory_bytes=24 * GB)

    assert advice is not None
    # A larger window for the same model: 64k, since the 5.9k summary stays in the history and 32k
    # would still summarize twice in four steps (gemma4:26b's window costs almost no memory).
    assert advice.choice == GEMMA26.choice and advice.window == 65_536
    assert advice.settings == {"effort": "low"}  # summaries at high effort cost minutes each
    assert advice.summaries_now > advice.summaries_after <= 1
    assert not advice.leaves_mac
    assert "memory" in advice.problem and "16,384" in advice.problem


def test_a_task_that_fits_gets_no_advice():
    small = TaskNeed(tools=["search_vault"], overhead=3_000, summary=0, history=500)
    assert advise(small, GEMMA26, [GEMMA26, GEMMA12], memory_bytes=24 * GB) is None


def test_a_model_that_doesnt_fit_memory_is_never_offered():
    dense = ModelOption(ModelChoice("ollama", "gemma4:26b"), weights_bytes=16 * GB, max_window=131_072,
                        window=16_384, kv_bytes_per_token=400_000)  # 32k would need about 12 GB more
    advice = advise(TIDES, dense, [dense, GEMMA12], memory_bytes=24 * GB)

    assert advice is not None and advice.choice == GEMMA12.choice  # the smaller model, with room
    assert advice.window is not None and advice.window >= 32_768


def test_cloud_is_offered_only_when_nothing_local_fits_and_says_it_leaves_the_mac():
    tiny = ModelOption(ModelChoice("ollama", "gemma4:26b"), weights_bytes=16 * GB, max_window=16_384, window=16_384)
    advice = advise(TIDES, tiny, [tiny, CLAUDE], memory_bytes=24 * GB)

    assert advice is not None and advice.choice == CLAUDE.choice and advice.leaves_mac
    assert advice.window is None  # a cloud model's window isn't Aura's to set


# ── T6: the advice card, before a plan ─────────────────────────────────────────────────────



STEPS = [{"does": "Find notes", "tool": "search_vault", "done_when": "listed"},
         {"does": "Draft", "tool": "think", "after": [1], "done_when": "a draft"},
         {"does": "Save it", "tool": "write_file", "after": [2], "done_when": "written"}]
ADVICE = Advice("This task needs more memory.", ModelChoice("ollama", "gemma4:26b"), 65_536, {"effort": "low"},
                summaries_now=3, summaries_after=0, leaves_mac=False)


def plan_turn(settings, advisor):
    aura, _ = make_aura(settings, tool_turn(call("make_plan", goal="A tides note", steps=STEPS)), AIMessage("ok"))
    asked = []
    aura.advisor = (lambda need: asked.append(need) or advisor(need)) if advisor else None
    return aura, list(aura.stream("Plan a note on tides.")), asked


def test_a_plan_card_comes_with_advice_when_the_model_will_struggle(settings):
    aura, events, asked = plan_turn(settings, lambda need: ADVICE)

    (need,) = asked
    assert need.tools == ["search_vault", "think", "write_file"] and need.overhead > 0
    advice = next(e for e in events if isinstance(e, Changed) and e.kind == "advice")
    assert events.index(advice) == len(events) - 2 and isinstance(events[-1], ApprovalNeeded)  # just before the card
    data = advice.data
    assert data["problem"] == ADVICE.problem and data["model"] == {"provider": "ollama", "model": "gemma4:26b"}
    assert data["window"] == 65_536 and data["settings"] == {"effort": "low"} and data["leaves_mac"] is False
    assert data["current"]["model"] == aura.active_model.model and data["id"] in aura.advice


def test_no_advice_when_the_task_fits_or_no_advisor_is_set(settings):
    _, events, _ = plan_turn(settings, lambda need: None)
    assert not any(isinstance(e, Changed) and e.kind == "advice" for e in events)
    _, events, _ = plan_turn(settings, None)
    assert not any(isinstance(e, Changed) and e.kind == "advice" for e in events)


def test_a_failing_advisor_never_stops_the_plan_card(settings):
    def broken(need):
        raise RuntimeError("Ollama is down")

    _, events, _ = plan_turn(settings, broken)
    assert isinstance(events[-1], ApprovalNeeded)
    assert not any(isinstance(e, Changed) and e.kind == "advice" for e in events)


def test_options_come_from_what_the_servers_report():
    current = ModelChoice("ollama", "gemma4:26b")
    found = options(current, 16_384, {"gemma4:26b": 16 * GB, "gemma4:12b": 8 * GB},
                    loaded=[{"name": "gemma4:26b", "context_length": 16_384, "size_vram": 16 * GB + 16_384 * 1_000}],
                    max_windows={"gemma4:26b": 262_144}, ggufs={"Ternary-Bonsai-2.5-27B-Q2_0": 7 * GB},
                    llamacpp_window=32_768, efforts={"ollama:gemma4:26b": "high"}, cloud=["claude-sonnet-5-5"])
    by = {o.choice.model: o for o in found}

    assert by["gemma4:26b"].kv_bytes_per_token == 1_000  # measured: its size in memory less its file
    assert by["gemma4:26b"].max_window == 262_144 and by["gemma4:26b"].effort == "high"
    assert by["gemma4:12b"].kv_bytes_per_token is None  # not loaded: the cautious estimate applies
    assert by["Ternary-Bonsai-2.5-27B-Q2_0"].choice.provider == "llamacpp"
    assert not by["claude-sonnet-5-5"].local


def test_review_fixes_unknown_cost_tagless_names_split_files_and_the_cheap_check(tmp_path):
    from aura.model_advice import bottleneck, payload
    from aura.server import gguf_bytes

    current = ModelChoice("ollama", "gemma4")  # no tag: Ollama lists it as gemma4:latest
    found = options(current, 16_384, {"gemma4:latest": 16 * GB},
                    loaded=[{"name": "gemma4:latest", "context_length": 16_384, "size_vram": 15 * GB}],  # partial offload
                    max_windows={}, ggufs={"m": 7 * GB}, llamacpp_window=32_768, efforts={}, cloud=[])
    gemma = next(o for o in found if o.choice.provider == "ollama")
    assert gemma.choice == current and gemma.window == 16_384  # matched to the model in use, by its full name
    assert gemma.kv_bytes_per_token is None  # less in memory than its file: unknown, never free
    assert next(o for o in found if o.choice.provider == "llamacpp").max_window == 32_768  # not a guessed 131k

    for n in (1, 2, 3):
        (tmp_path / f"big-0000{n}-of-00003.gguf").write_bytes(b"x" * 10)
    assert gguf_bytes(tmp_path / "big-00001-of-00003.gguf") == 30  # every part

    assert not bottleneck(TaskNeed(["search_vault"], 3_000, 0, 500), 16_384)
    assert bottleneck(TIDES, 16_384)
    cloud = Advice("p", ModelChoice("anthropic", "claude-sonnet-5-5"), None, {}, 4, 0, leaves_mac=True)
    assert payload(cloud, "x", current, 16_384, private="read_file")["private"] == "read_file"  # R2 named
    assert payload(ADVICE, "x", current, 16_384, private="read_file")["private"] is None  # local: nothing leaves


# ── T7: using advice for this task, or from now on ─────────────────────────────────────────




@pytest.fixture(autouse=True)
def _no_task_settings():
    ms.clear_task_settings()
    yield
    ms.clear_task_settings()


def test_advice_for_this_task_applies_in_memory_and_ends_with_the_task(settings):
    aura, _ = make_aura(settings, AIMessage("ok"))
    before = aura.active_model
    smaller = ModelChoice("ollama", "gemma4:12b")

    aura.use_for_task(smaller, {"effort": "low", "context_budget": 65_536})
    assert aura.active_model == smaller and aura.task_override.previous == before
    assert ms.ModelSettingsStore(settings).get(smaller)["effort"] == "low"  # in effect...
    assert ms.ModelSettingsStore(settings).stored(smaller) is None  # ...and never saved

    events = list(aura.stream("Thanks."))  # a turn ends with no plan and no card: the task is over
    ended = [e for e in events if isinstance(e, Changed) and e.kind == "advice_ended"]
    assert ended and ended[0].data["model"] == before.public()
    assert aura.active_model == before and aura.task_override is None
    assert "effort" not in ms.ModelSettingsStore(settings).get(smaller)


def test_advice_for_a_task_holds_while_its_plan_runs(settings):
    aura, _ = make_aura(settings, tool_turn(call("make_plan", goal="A tides note", steps=STEPS)), AIMessage("ok"),
                        AIMessage("on it"))
    smaller = ModelChoice("ollama", "gemma4:12b")
    list(aura.stream("Plan a note on tides."))  # the plan card waits
    aura.use_for_task(smaller, {})
    list(aura.resume([True]))  # approved: the plan runs, and stops between steps
    assert aura.toolbox.plans.active() and aura.active_model == smaller and aura.task_override is not None


def test_the_advice_endpoint_for_this_task_and_from_now_on(settings):
    from test_model_routing import AUTH, TOKEN, NoopKeeper

    from aura.model_routing import ModelRouting
    from aura.server import create_app

    aura, _ = make_aura(settings, AIMessage("ok"))
    app = create_app(aura, TOKEN, NoopKeeper())
    client = TestClient(app, base_url="http://127.0.0.1")
    smaller = ModelChoice("ollama", "gemma4:12b")
    advice = Advice("p", smaller, 65_536, {"effort": "low"}, 4, 0, leaves_mac=False)

    assert client.post("/v1/advice", json={"id": "nope", "scope": "task"}, headers=AUTH).status_code == 404
    aura.advice["a1"] = advice
    app.state.turn.acquire()
    try:
        assert client.post("/v1/advice", json={"id": "a1", "scope": "task"}, headers=AUTH).status_code == 409
    finally:
        app.state.turn.release()

    used = client.post("/v1/advice", json={"id": "a1", "scope": "task"}, headers=AUTH)
    assert used.status_code == 200 and used.json()["settings"] == {"effort": "low", "context_budget": 65_536}
    assert aura.active_model == smaller and "a1" not in aura.advice
    assert ModelRouting(settings).choice("chat") != smaller  # for this task: nothing saved

    aura.advice["a2"] = advice
    saved = client.post("/v1/advice", json={"id": "a2", "scope": "role"}, headers=AUTH)
    assert saved.status_code == 200 and aura.task_override is None
    assert ModelRouting(settings).choice("chat") == smaller
    assert ms.ModelSettingsStore(settings).stored(smaller) == {"effort": "low", "context_budget": 65_536}


def test_advice_whose_switch_fails_leaves_nothing_recorded(settings):
    # Aura's review of the busy-server fix, 2026-12-25: taking advice up, ending a task and saving advice
    # as the default each wrote their record first and switched after. A switch that failed left the
    # record naming a model Aura wasn't on.
    from test_model_routing import AUTH, TOKEN, NoopKeeper

    from aura.model_routing import ModelRouting
    from aura.server import create_app

    aura, _ = make_aura(settings, AIMessage("ok"))
    app = create_app(aura, TOKEN, NoopKeeper())
    client = TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False)
    before, smaller, rebuild, budget = aura.active_model, ModelChoice("ollama", "gemma4:12b"), aura.reload_tools, aura._budget

    def full():
        raise OSError(28, "No space left on device")

    # Taken up for a task: no task is recorded, and none of its settings are in effect.
    aura.reload_tools = full
    with pytest.raises(OSError):
        aura.use_for_task(smaller, {"effort": "low"})
    assert aura.active_model == before and aura.task_override is None and ms.task_settings() == {}
    with pytest.raises(OSError):  # the same model with new settings: a refresh, undone the same way
        aura.use_for_task(before, {"context_budget": 65_536})
    assert aura.task_override is None and ms.task_settings() == {} and aura._budget == budget
    aura.reload_tools = rebuild

    # A task that can't be ended is still recorded, with its settings: its end is tried again.
    aura.use_for_task(smaller, {"effort": "low"})
    task, kept = aura.task_override, ms.task_settings()
    aura.reload_tools = full
    with pytest.raises(OSError):
        aura.end_task("the task ended")
    assert aura.active_model == smaller and aura.task_override == task and ms.task_settings() == kept
    aura.reload_tools = rebuild
    aura.end_task("the task ended")
    assert aura.active_model == before and aura.task_override is None and ms.task_settings() == {}

    # Saved as the default while a task is recorded: one switch, and where it fails the task is as it was.
    aura.use_for_task(smaller, {"effort": "low"})
    task, third = aura.task_override, ModelChoice("ollama", "qwen3.5:9b")
    aura.advice["a0"] = Advice("p", third, 65_536, {}, 4, 0, leaves_mac=False)
    aura.reload_tools = full
    assert client.post("/v1/advice", json={"id": "a0", "scope": "role"}, headers=AUTH).status_code == 500
    assert aura.active_model == smaller and aura.task_override == task and ModelRouting(settings).choice("chat") != third
    aura.reload_tools = rebuild
    aura.end_task("the task ended")
    aura.advice.clear()

    # Saved as the default: the stored default and the model's saved settings are as they were.
    store, chat = ms.ModelSettingsStore(settings), ModelRouting(settings).choice("chat")
    store.put(smaller, {"effort": "high"})
    aura.advice["a1"] = Advice("p", smaller, 65_536, {"effort": "low"}, 4, 0, leaves_mac=False)
    aura.reload_tools = full
    assert client.post("/v1/advice", json={"id": "a1", "scope": "role"}, headers=AUTH).status_code == 500
    aura.reload_tools = rebuild
    assert ModelRouting(settings).choice("chat") == chat and store.stored(smaller) == {"effort": "high"}
    assert aura.active_model == before and "a1" in aura.advice  # and the advice can be taken again
    assert not app.state.turn.locked()
    assert client.post("/v1/advice", json={"id": "a1", "scope": "role"}, headers=AUTH).status_code == 200
    assert ModelRouting(settings).choice("chat") == smaller and aura.active_model == smaller


def test_a_task_that_cant_be_ended_holds_nothing_up(settings):
    # Code review, 2026-12-25: with the task's record put back when its end fails, a task whose earlier
    # model could no longer be built (its key removed) could never be ended, and every message and New Chat
    # failed until a restart. Now its end is tried again at each turn and holds none of them up, and the
    # user's own pick ends it without the earlier model.
    from test_model_routing import AUTH, TOKEN, NoopKeeper

    from aura.server import create_app

    aura, _ = make_aura(settings, AIMessage("one"), AIMessage("two"), AIMessage("three"))
    client = TestClient(create_app(aura, TOKEN, NoopKeeper()), base_url="http://127.0.0.1")
    before, smaller, switch = aura.active_model, ModelChoice("ollama", "gemma4:12b"), aura.select_model

    def gone(choice):
        if choice == before:
            raise ValueError("Add an Anthropic API key in the Models window before using a cloud model.")
        return switch(choice)

    aura.use_for_task(smaller, {"effort": "low"})
    aura.select_model = gone
    answered = client.post("/v1/chat", json={"text": "Go on."}, headers=AUTH)
    assert answered.status_code == 200 and "one" in answered.text  # answered, by the task's model
    assert aura.active_model == smaller and aura.task_override is not None and ms.task_settings() != {}
    assert client.post("/v1/conversation/new", json={}, headers=AUTH).status_code == 204  # and a new chat starts
    assert aura.task_override is not None
    aura.select_model = switch  # the earlier model can be built again: the next message ends the task
    assert client.post("/v1/chat", json={"text": "Go on."}, headers=AUTH).status_code == 200
    assert aura.active_model == before and aura.task_override is None and ms.task_settings() == {}

    aura.use_for_task(smaller, {"effort": "low"})
    aura.toolbox.plans.active = lambda: [object()]  # a plan runs: the task goes on
    aura.select_model = gone
    picked = client.post("/v1/chat", json={"text": "Go on.", "model": {"provider": "ollama", "model": "qwen3.5:9b"}}, headers=AUTH)
    assert picked.status_code == 200 and aura.active_model.model == "qwen3.5:9b"  # without the model that can't be built
    assert aura.task_override is None and ms.task_settings() == {}

    # Advice saved as the default ends a task the same way: straight to its model (the re-check, 2026-12-25).
    from aura.model_routing import ModelRouting
    aura.select_model = switch
    aura.select_model(before)
    aura.use_for_task(smaller, {"effort": "low"})
    aura.select_model = gone
    other = ModelChoice("ollama", "qwen3.5:9b")
    aura.advice["a1"] = Advice("p", other, 65_536, {}, 4, 0, leaves_mac=False)
    assert client.post("/v1/advice", json={"id": "a1", "scope": "role"}, headers=AUTH).status_code == 200
    assert aura.active_model == other and aura.task_override is None and ModelRouting(settings).choice("chat") == other


def test_chat_goes_back_to_the_tasks_model_after_a_code_request_left_aura_on_another(settings):
    # The re-check, 2026-12-25: a code request sends Aura to a small local model while the Developer works.
    # With a task recorded, "the task's model answers" was then true of that small model for every chat turn
    # after. A chat turn now puts her back on the task's model first.
    from test_model_routing import AUTH, TOKEN, NoopKeeper

    from aura.server import create_app

    aura, _ = make_aura(settings, AIMessage("one"), AIMessage("two"))
    client = TestClient(create_app(aura, TOKEN, NoopKeeper()), base_url="http://127.0.0.1")
    before, smaller, small = aura.active_model, ModelChoice("ollama", "gemma4:12b"), ModelChoice("ollama", "qwen3.5:9b")
    aura.toolbox.plans.active = lambda: [object()]  # a plan runs: the task goes on
    aura.use_for_task(smaller, {})
    aura.select_model(small)  # as the code request's turn leaves her
    assert client.post("/v1/chat", json={"text": "Go on."}, headers=AUTH).status_code == 200
    assert aura.active_model == smaller and aura.task_override is not None
    aura.select_model(small)
    client.post("/v1/chat", json={"text": "Go on.", "model": before.public()}, headers=AUTH)  # the chat box still shows the earlier model
    assert aura.active_model == smaller and aura.task_override is not None


def test_saved_advice_is_put_back_even_when_part_of_the_undo_fails(settings, monkeypatch):
    # Code review, 2026-12-25: the undo put the stored default back and then the model's settings, in one
    # block. Where the first couldn't be written (the same full drive), the second was never tried.
    from test_model_routing import AUTH, TOKEN, NoopKeeper

    from aura.model_routing import ModelRouting
    from aura.server import create_app

    aura, _ = make_aura(settings, AIMessage("ok"))
    client = TestClient(create_app(aura, TOKEN, NoopKeeper()), base_url="http://127.0.0.1", raise_server_exceptions=False)
    smaller, store, chat = ModelChoice("ollama", "gemma4:12b"), ms.ModelSettingsStore(settings), ModelRouting(settings).choice("chat")
    store.put(smaller, {"effort": "high"})
    aura.advice["a1"] = Advice("p", smaller, 65_536, {"effort": "low"}, 4, 0, leaves_mac=False)

    def full(self):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(ModelRouting, "_save", full)
    assert client.post("/v1/advice", json={"id": "a1", "scope": "role"}, headers=AUTH).status_code == 500
    monkeypatch.undo()
    assert store.stored(smaller) == {"effort": "high"} and ModelRouting(settings).choice("chat") == chat
    assert client.get("/v1/models", headers=AUTH).json()["roles"]["chat"]["model"] == chat.model  # nor in the running server's own list


def test_a_turn_keeps_the_task_model_unless_the_user_picks_another(settings):
    from test_model_routing import AUTH, TOKEN, NoopKeeper

    from aura.server import create_app

    aura, _ = make_aura(settings, AIMessage("one"), AIMessage("two"))
    client = TestClient(create_app(aura, TOKEN, NoopKeeper()), base_url="http://127.0.0.1")
    smaller = ModelChoice("ollama", "gemma4:12b")
    aura.toolbox.plans.active = lambda: [object()]  # a plan runs: the task goes on
    aura.use_for_task(smaller, {})

    client.post("/v1/chat", json={"text": "Go on."}, headers=AUTH)  # automatic: the task's model answers
    assert aura.active_model == smaller and aura.task_override is not None
    client.post("/v1/chat", json={"text": "Go on.", "model": {"provider": "ollama", "model": "qwen3.5:9b"}},
                headers=AUTH)  # the user's own pick wins, and the task's advice ends
    assert aura.task_override is None and aura.active_model.model == "qwen3.5:9b"


def test_review_fixes_for_using_advice(settings):
    from test_model_routing import AUTH, TOKEN, NoopKeeper

    from aura.server import create_app

    smaller = ModelChoice("ollama", "gemma4:12b")
    # A failed turn with no plan running ends the task, too (not only a turn that finishes).
    aura, model = make_aura(settings)
    app = create_app(aura, TOKEN, NoopKeeper())  # as at server start: it selects the Startup model
    client = TestClient(app, base_url="http://127.0.0.1")
    before = aura.active_model
    aura.use_for_task(smaller, {"effort": "low"})
    model.script = []
    original = aura._run_once

    def failing(*args, **kwargs):
        yield from ()
        raise RuntimeError("the model server went away")

    aura._run_once = failing
    with pytest.raises(RuntimeError):
        list(aura.stream("Hello"))
    aura._run_once = original
    assert aura.task_override is None and aura.active_model == before and not ms.TASK

    # A new conversation ends it.
    aura.use_for_task(smaller, {})
    aura.new_conversation()
    assert aura.task_override is None and aura.active_model == before

    # A bad value changes nothing: the running task keeps its settings.
    aura.use_for_task(smaller, {"effort": "low"})
    with pytest.raises(ValueError):
        aura.use_for_task(smaller, {"effort": "extreme"})
    assert ms.TASK and aura.task_override is not None

    # The chat box still showing the earlier model is no new pick; a code request goes to the Developer.
    aura.toolbox.plans.active = lambda: [object()]
    model.script = [AIMessage("ok")]
    client.post("/v1/chat", json={"text": "Go on.", "model": before.public()}, headers=AUTH)
    assert aura.task_override is not None and aura.active_model == smaller

    # The endpoint checks values before it changes anything.
    aura.advice["bad"] = Advice("p", smaller, None, {"effort": "extreme"}, 4, 0, leaves_mac=False)
    refused = client.post("/v1/advice", json={"id": "bad", "scope": "role"}, headers=AUTH)
    assert refused.status_code == 422 and aura.task_override is not None  # the task wasn't ended

    # A task whose plan is gone (stopped from the progress line) ends when the next message is routed.
    aura.toolbox.plans.active = list
    model.script = [AIMessage("ok")]
    client.post("/v1/chat", json={"text": "Hello."}, headers=AUTH)
    assert aura.task_override is None
