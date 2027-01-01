"""Agent-loop tests (offline, deterministic), grouped by Gemma's review checkpoints."""

from __future__ import annotations

import dataclasses
import hashlib
import itertools
import shutil
import uuid
from pathlib import Path
from typing import Any

import pytest
from conftest import ScriptedModel, approving, call, content_hash, make_aura, tool_turn
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.messages.utils import count_tokens_approximately
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, LLMResult

from aura.audit import AuditLog
from aura.tools import Toolbox
from aura import brain
from aura.brain import ApprovalNeeded, Aura, Event, Status, Text, _LocalPerformanceRecorder, relevant_turn_tools
from aura.config import Settings
from aura.middleware import (
    DENIAL,
    RETRY_LIMIT,
    FilesystemReviewBudget,
    ProviderThinkingSanitizer,
    filesystem_call_limit,
    filesystem_evidence_limit,
    without_provider_thinking,
)
from aura.tools.web import FALLBACK_NOTICE, Hit, WebSearch


def said(events: list[Event]) -> str:
    return "".join(e.text for e in events if isinstance(e, Text))


def statuses(events: list[Event]) -> list[str]:
    return [e.text for e in events if isinstance(e, Status)]


def texts(messages: list[BaseMessage]) -> list[str]:
    return [m.text for m in messages]


def history(aura: Aura) -> list[BaseMessage]:
    return aura._agent.get_state(aura._config).values.get("messages", [])


def test_local_performance_uses_reported_tokens_and_the_observed_model_stream(monkeypatch):
    ticks = iter([10.0, 11.0, 12.0, 13.0])
    monkeypatch.setattr(brain.time, "perf_counter", lambda: next(ticks))
    recorder, run_id = _LocalPerformanceRecorder(), uuid.uuid4()
    recorder.on_chat_model_start({}, [[SystemMessage("You are Aura.")]], run_id=run_id)  # Aura's own call
    recorder.on_llm_new_token("ans", run_id=run_id)
    recorder.on_llm_new_token("wer", run_id=run_id)
    reply = AIMessage(content="answer", usage_metadata={"input_tokens": 34, "output_tokens": 8, "total_tokens": 42})
    recorder.on_llm_end(LLMResult(generations=[[ChatGeneration(message=reply)]]), run_id=run_id)

    assert recorder.drain() == [{
        "kind": "agent",
        "total_duration": 3.0,
        "prompt_duration": 1.0,
        "prompt_tokens": 34,
        "prompt_tokens_per_second": 34.0,
        "generation_duration": 1.0,  # first token (11) to last (12), as mlx_lm.generate measures
        "output_tokens": 8,
        "output_tokens_per_second": 8.0,
    }]


def test_local_performance_without_a_streamed_generation_uses_the_whole_call(monkeypatch):
    # A tool-call-only reply often arrives as one chunk at the end: no generation window to measure.
    ticks = iter([10.0, 14.0, 14.0001])
    monkeypatch.setattr(brain.time, "perf_counter", lambda: next(ticks))
    recorder, run_id = _LocalPerformanceRecorder(), uuid.uuid4()
    recorder.on_chat_model_start({}, [[]], run_id=run_id)
    recorder.on_llm_new_token("", run_id=run_id)
    reply = AIMessage(content="", usage_metadata={"input_tokens": 500, "output_tokens": 104, "total_tokens": 604})
    recorder.on_llm_end(LLMResult(generations=[[ChatGeneration(message=reply)]]), run_id=run_id)

    [measured] = recorder.drain()
    assert measured["output_tokens_per_second"] == pytest.approx(104 / 4.0001)
    assert measured["generation_duration"] == pytest.approx(4.0001)


def test_local_performance_prefers_engine_timings_when_the_server_reports_them(monkeypatch):
    ticks = iter([10.0, 11.0, 13.0])
    monkeypatch.setattr(brain.time, "perf_counter", lambda: next(ticks))
    recorder, run_id = _LocalPerformanceRecorder(), uuid.uuid4()
    recorder.on_chat_model_start({}, [[SystemMessage("You are Aura.")]], run_id=run_id)
    recorder.on_llm_new_token("answer", run_id=run_id)
    reply = AIMessage(content="answer", usage_metadata={"input_tokens": 34, "output_tokens": 8, "total_tokens": 42})
    result = LLMResult(
        generations=[[ChatGeneration(message=reply)]],
        llm_output={"token_usage": {
            "prompt_tokens": 34, "completion_tokens": 8, "total_tokens": 42,
            "prompt_eval_duration": 0.25, "generation_duration": 2.0,
            "total_time": 2.25, "generation_tokens_per_second": 4.0,
        }},
    )
    recorder.on_llm_end(result, run_id=run_id)

    [measured] = recorder.drain()
    assert measured["total_duration"] == 2.25
    assert measured["prompt_duration"] == 0.25
    assert measured["generation_duration"] == 2.0
    assert measured["output_tokens_per_second"] == 4.0


def test_local_performance_uses_omlx_decode_tail_when_stream_timing_repeats_request_time(monkeypatch):
    ticks = iter([10.0, 11.0, 13.0])
    monkeypatch.setattr(brain.time, "perf_counter", lambda: next(ticks))
    recorder, run_id = _LocalPerformanceRecorder(), uuid.uuid4()
    recorder.on_chat_model_start({}, [[SystemMessage("You are Aura.")]], run_id=run_id)
    recorder.on_llm_new_token("answer", run_id=run_id)
    reply = AIMessage(content="answer", usage_metadata={"input_tokens": 3017, "output_tokens": 22, "total_tokens": 3039})
    result = LLMResult(
        generations=[[ChatGeneration(message=reply)]],
        llm_output={"token_usage": {
            "prompt_tokens": 3017, "completion_tokens": 22, "total_tokens": 3039,
            "time_to_first_token": 13.16, "total_time": 13.78,
            # This is the inconsistent shape observed in oMLX's streaming payload.
            "generation_duration": 13.78, "generation_tokens_per_second": 1.60,
        }},
    )
    recorder.on_llm_end(result, run_id=run_id)

    [measured] = recorder.drain()
    assert measured["generation_duration"] == pytest.approx(0.62)
    assert measured["output_tokens_per_second"] == pytest.approx(22 / 0.62)


def test_local_performance_reads_preserved_omlx_usage_from_streamed_message(monkeypatch):
    ticks = iter([10.0, 11.0, 13.0])
    monkeypatch.setattr(brain.time, "perf_counter", lambda: next(ticks))
    recorder, run_id = _LocalPerformanceRecorder(), uuid.uuid4()
    recorder.on_chat_model_start({}, [[SystemMessage("You are Aura.")]], run_id=run_id)
    recorder.on_llm_new_token("answer", run_id=run_id)
    reply = AIMessage(content="answer", usage_metadata={"input_tokens": 3017, "output_tokens": 22, "total_tokens": 3039},
                      additional_kwargs={brain.ENGINE_TIMING: [brain._engine_timing({"usage": {
                          "prompt_tokens": 3017, "completion_tokens": 22, "total_tokens": 3039,
                          "time_to_first_token": 13.16, "total_time": 13.78,
                          "generation_duration": 13.78, "generation_tokens_per_second": 1.60,
                      }})]})
    recorder.on_llm_end(LLMResult(generations=[[ChatGeneration(message=reply)]]), run_id=run_id)

    [measured] = recorder.drain()
    assert measured["output_tokens_per_second"] == pytest.approx(22 / 0.62)


def test_only_plainly_requested_tool_schemas_are_visible_to_a_local_turn():
    tools = [type("Tool", (), {"name": name})() for name in [
        "read_file", "search_knowledge", "write_file", "web_search", "run_python", "set_voice", "ask_developer", "gmail_read",
    ]]

    assert relevant_turn_tools(tools, "Explain recursion in two sentences.") == []
    assert [tool.name for tool in relevant_turn_tools(tools, "Read notes.txt from my vault.")] == ["read_file", "search_knowledge", "write_file"]
    assert [tool.name for tool in relevant_turn_tools(tools, "Use the Knowledge source document.")] == [
        "read_file", "search_knowledge", "write_file",
    ]
    assert [tool.name for tool in relevant_turn_tools(tools, "Search the latest weather online.")] == ["web_search"]
    assert [tool.name for tool in relevant_turn_tools(tools, "Use Claude Code to fix the repository test suite.")] == ["ask_developer"]


def test_compound_requests_receive_every_explicitly_needed_tool_family():
    tools = [type("Tool", (), {"name": name})() for name in [
        "read_file", "write_file", "web_search", "run_python", "ask_developer",
    ]]

    assert [tool.name for tool in relevant_turn_tools(tools, "Search the latest news and summarize it.")] == ["web_search"]
    assert [tool.name for tool in relevant_turn_tools(
        tools, "Search the web, calculate the totals, and save them in report.csv."
    )] == ["read_file", "write_file", "web_search", "run_python"]


def test_a_direct_developer_handoff_keeps_its_required_schema_only():
    tools = [type("Tool", (), {"name": name})() for name in ["read_file", "ask_developer", "web_search"]]
    assert [tool.name for tool in relevant_turn_tools(tools, "Anything", developer="claude")] == ["ask_developer"]


def test_an_approved_continuation_restores_every_visible_tool_schema(settings):
    aura, _ = make_aura(settings, tool_turn(call("create_folder", path="Receipts")), AIMessage("Created it."))
    all_tools = frozenset(tool.name for tool in aura.toolbox.all_tools()) | {"find_capabilities"}

    events = list(aura.stream("Create a folder named Receipts."))
    assert isinstance(events[-1], ApprovalNeeded)
    assert aura._visible_tool_names < all_tools and "create_folder" in aura._visible_tool_names

    list(aura.resume([True]))
    assert aura._visible_tool_names == all_tools


# ── Sprint 1 · Integrity: persona initialization prevents model identity leakage ──────────


def test_persona_is_the_first_thing_the_model_sees(settings):
    aura, model = make_aura(settings)
    aura.chat("Hello")

    first = model.calls[0][0]
    assert isinstance(first, SystemMessage)
    assert "You are Aura" in first.text
    assert "Concise" in first.text and "Sophisticated" in first.text
    # Without an explicit identity rule, the engine answers "I am Gemma" (seen live, 6/6).
    assert "never as the engine" in first.text
    assert "gemma4:26b" in first.text  # ...but stays honest about what powers it, if asked.


def test_persona_describes_the_tools_and_their_limits(settings):
    aura, model = make_aura(settings)
    aura.chat("Hello")

    prompt = model.calls[0][0].text
    assert str(settings.vault_dir.name) in prompt
    assert "name in `files`" in prompt and "under /vault" in prompt and "no internet" in prompt  # T3
    assert "Aura project sandbox" in prompt and "never update the root project or GitHub" in prompt
    assert "never ask for permission in chat" in prompt  # no double confirmation
    assert "Never say an action happened unless a tool result confirms it" in prompt
    assert "use English for every user-facing chat reply" in prompt
    assert "Unslop pass (always on in Chat)" in prompt
    assert "Preserve facts, numbers, names, code, quoted text" in prompt


def test_live_skill_registry_prompt_overrides_stale_conversation_claims(settings):
    aura, model = make_aura(settings)
    example = Path(__file__).resolve().parents[1] / "examples" / "skills" / "pdf_text"
    live = aura.toolbox.skills.dir / "pdf_text"
    if not live.exists():
        shutil.copytree(example, live, ignore=shutil.ignore_patterns("__pycache__"))
    aura.toolbox.skills.approve("pdf_text", content_hash(live), "1.0.0", "aura-deps:test", exact=True)

    aura.chat("Use the installed PDF skill.")

    prompt = model.agent_calls()[0][0].text
    assert "Active and callable now: pdf_text" in prompt
    assert "Under audit: none" in prompt
    assert "overrides chat history" in prompt
    assert "Do not invent files" in prompt
    # 2026-12-13: Aura read this skills list as her whole tool list and said her file tools were off.
    assert "skills only, not your tools" in prompt
    assert "find_capabilities" in prompt
    assert "before telling the user you can't" in prompt


def test_provider_thinking_blocks_are_removed_without_losing_text_or_tool_calls(settings):
    message = AIMessage(
        content=[
            {"type": "thinking", "thinking": "private reasoning", "signature": "signed-by-provider"},
            {"type": "reasoning", "reasoning": "normalised private reasoning", "extras": {"signature": "also-signed"}},
            {"type": "text", "text": "Visible answer."},
            {"type": "redacted_thinking", "data": "opaque"},
        ],
        tool_calls=[call("list_vault", path="")],
    )

    cleaned = without_provider_thinking(message)

    assert isinstance(cleaned, AIMessage)
    assert cleaned.content == [{"type": "text", "text": "Visible answer."}]
    assert cleaned.tool_calls == message.tool_calls


def test_provider_thinking_blocks_never_reach_a_durable_checkpoint(settings):
    reply = AIMessage(content=[
        {"type": "thinking", "thinking": "private reasoning", "signature": "provider-bound"},
        {"type": "text", "text": "Visible answer."},
    ])
    aura, _ = make_aura(settings, reply)

    aura.chat("Hello.")

    saved = next(message for message in history(aura) if isinstance(message, AIMessage))
    assert saved.content == [{"type": "text", "text": "Visible answer."}]


def test_thinking_sanitizer_repairs_an_old_checkpoint_before_a_model_reads_it(settings):
    stale = AIMessage(content=[
        {"type": "thinking", "thinking": "private", "signature": "no-longer-valid"},
        {"type": "text", "text": "Previous visible answer."},
    ])
    aura, model = make_aura(settings, AIMessage("Fresh answer."))
    # This represents a checkpoint written before ProviderThinkingSanitizer was introduced.
    aura._agent.update_state(aura._config, {"messages": [stale]}, as_node="model")

    assert ProviderThinkingSanitizer().before_model(aura._agent.get_state(aura._config).values, None)
    aura.chat("Continue safely.")

    seen = model.agent_calls()[0]
    previous = next(message for message in seen if isinstance(message, AIMessage) and message.text == "Previous visible answer.")
    assert previous.content == [{"type": "text", "text": "Previous visible answer."}]


def test_repeated_identical_tool_result_halts_the_turn_after_three_attempts(settings):
    repeated = [tool_turn(call("list_vault", path="")) for _ in range(RETRY_LIMIT)]
    aura, model = make_aura(settings, *repeated, AIMessage("This fourth model reply must not run."))

    reply = aura.chat("List my vault until it works.")

    assert reply.startswith("HALT: RECURSION DETECTED")
    assert "list_vault" in reply
    assert f"Last {RETRY_LIMIT} attempts" in reply
    # The guard ends the graph before it can ask the model to issue another command.
    assert len(model.agent_calls()) == RETRY_LIMIT
    assert aura.toolbox.audit.entries()[-1]["event"] == "recursion_halted"


def test_varying_empty_filesystem_searches_halt_without_new_evidence(settings):
    # A local model can change the query after every miss, so the full call/result tuple never
    # repeats even though it is still exploring the same dead end.
    misses = [
        tool_turn(call("search_knowledge", query="first missing phrase")),
        tool_turn(call("search_knowledge", query="second missing phrase")),
        tool_turn(call("search_knowledge", query="third missing phrase")),
        AIMessage("This reply must not run after the no-progress halt."),
    ]
    aura, model = make_aura(settings, *misses)

    reply = aura.chat("Find the implementation in my vault.")

    assert reply.startswith("HALT: RECURSION DETECTED")
    assert "no new evidence" in reply
    assert "search_knowledge" in reply
    assert len(model.agent_calls()) == 3
    assert aura.toolbox.audit.entries()[-1]["event"] == "recursion_halted"


def test_filesystem_review_budget_stops_varying_path_exploration(settings):
    limit = filesystem_call_limit(settings.context_tokens)
    calls = [tool_turn(call("list_vault", path=f"candidate-{i}")) for i in range(limit)]
    calls.append(tool_turn(call("list_vault", path="candidate-after-limit")))
    calls.append(AIMessage("This reply must not run after the limit report."))
    aura, model = make_aura(settings, *calls)

    reply = aura.chat("Review the vault and keep trying every candidate path until it works.")

    assert reply.startswith("HALT: MODEL REVIEW LIMIT REACHED")
    assert f"after {limit} filesystem operations" in reply
    assert len(model.agent_calls()) == limit + 1  # one model call produced the blocked next attempt
    assert aura.toolbox.audit.entries()[-1]["event"] == "model_limit_halted"


def test_model_prompt_explains_the_filesystem_limit(settings):
    aura, model = make_aura(settings, AIMessage("Done."))

    aura.chat("Review one file.")

    prompt = model.agent_calls()[0][0].text
    assert f"{filesystem_call_limit(settings.context_tokens)} operations" in prompt
    assert "continue in a new turn only with a narrower target" in prompt


def test_filesystem_review_budget_accounts_for_large_evidence_results():
    budget = FilesystemReviewBudget()
    budget.begin(32_768, "llamacpp:Ternary-Bonsai-2.5-27B-Q2_0")
    result = ToolMessage("x" * (filesystem_evidence_limit(32_768) * 4), tool_call_id="read")

    assert budget.observe("read_file", {"path": "large.md"}) is None
    budget.observe_result("read_file", result)
    stopped = budget.observe("read_file", {"path": "next.md"})

    assert stopped is not None
    assert stopped.reason == "evidence"
    assert stopped.evidence_limit == filesystem_evidence_limit(32_768)
    assert "estimated evidence tokens" in stopped.message


# ── Sprint 1 · Robustness: .env configuration flows into the logic ─────────────────────────


def test_every_model_call_has_a_length_cap():
    from aura.brain import build_model

    # A looping model stops, not runs forever. With no number set, the reply follows the window: a
    # quarter of it (of the fallback, when nothing is known about the window).
    assert build_model(Settings(context_tokens=16384)).extra_body["max_tokens"] == 4096
    assert build_model(Settings()).extra_body["max_tokens"] == 2048
    assert build_model(Settings(context_tokens=16384, max_reply_tokens=8192)).extra_body["max_tokens"] == 8192
    assert build_model(Settings(max_reply_tokens=2048)).extra_body["max_tokens"] == 2048


def test_chat_input_capacity_reserves_reply_headroom_and_exposes_model(settings):
    aura, _ = make_aura(settings)

    capacity = aura.chat_input_capacity()

    assert capacity["provider"] == aura.active_model.provider
    assert capacity["model"] == aura.active_model.model
    assert capacity["context_tokens"] == settings.context_tokens
    assert capacity["reply_reserve_tokens"] >= 1_024
    assert capacity["available_input_tokens"] > 0
    assert capacity["max_characters"] < capacity["transport_max_characters"]


def test_chat_input_validation_never_truncates_and_reports_the_loaded_model(settings):
    aura, _ = make_aura(settings)
    capacity = aura.chat_input_capacity()
    oversized = "x " * (capacity["available_input_tokens"] * 5)

    with pytest.raises(brain.InputLimitError, match="Shorten or split"):
        aura.validate_chat_input(oversized)

    assert oversized == "x " * (capacity["available_input_tokens"] * 5)


def test_cloud_turns_do_not_inherit_local_context_or_filesystem_limits(settings):
    from aura.model_routing import ModelChoice

    aura, _ = make_aura(settings)
    aura.select_model(ModelChoice("anthropic", "claude-sonnet-5-5"))

    capacity = aura.chat_input_capacity()
    assert aura._budget is None
    assert capacity["context_tokens"] is None and capacity["max_characters"] is None
    assert aura._summarization is None
    aura._filesystem_budget.begin(None, "anthropic:claude-sonnet-5-5")
    assert aura._filesystem_budget.observe("read_file", {"path": "one.md"}) is None
    aura.validate_chat_input("x " * 100_000)  # only the HTTP transport applies its 64k character cap


def test_the_length_cap_reaches_a_local_server_in_a_field_it_enforces(tmp_path):
    # langchain-openai sends its max_tokens as max_completion_tokens, which Ollama (0.40) ignores: a
    # looping gemma4 reply ran 15 minutes and ~47k tokens (2026-11-28). Local servers get max_tokens
    # in the request body, the field both Ollama and llama-server enforce.
    from langchain_core.messages import HumanMessage

    from aura.brain import build_model
    from aura.model_routing import ModelChoice

    settings = Settings(data_dir=tmp_path / "data", context_tokens=16384)
    for choice in (ModelChoice("ollama", "gemma4:26b"), ModelChoice("llamacpp", "bonsai")):
        payload = build_model(settings, choice)._get_request_payload([HumanMessage("hi")])
        body = {**payload, **payload.get("extra_body", {})}
        expected = 4096  # Bonsai's recommended reply; a quarter of Ollama's 16,384 window
        assert body.get("max_tokens") == expected and "max_completion_tokens" not in body, (choice, payload)


def test_settings_come_from_env(monkeypatch: pytest.MonkeyPatch, tmp_path):
    env = {
        "AURA_BASE_URL": "http://example.local/v1",
        "AURA_API_KEY": "k",
        "AURA_MODEL": "some-model",
        "AURA_REASONING_EFFORT": "",  # empty -> omit the parameter
        "AURA_CONTEXT_TOKENS": "4096",
        "AURA_MODEL_KEEP_ALIVE": "45s",
        "AURA_MAX_REPLY_TOKENS": "2048",
        "AURA_VAULT_DIR": str(tmp_path / "v"),
        "TAVILY_API_KEY": "tvly-x",
        "AURA_SANDBOX_IMAGE": "img:2",
        "AURA_SANDBOX_TIMEOUT": "12",
        "AURA_AUDIT_LOG": str(tmp_path / "a.jsonl"),
        "AURA_DATA_DIR": str(tmp_path / "d"),
        "AURA_DEV_DIR": str(tmp_path / "dev"),
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)

    assert Settings.from_env() == Settings(
        base_url="http://example.local/v1",
        api_key="k",
        model="some-model",
        reasoning_effort=None,
        context_tokens=4096,
        model_keep_alive="45s",
        max_reply_tokens=2048,
        vault_dir=tmp_path / "v",
        tavily_api_key="tvly-x",
        sandbox_image="img:2",
        sandbox_timeout=12.0,
        audit_log=tmp_path / "a.jsonl",
        data_dir=tmp_path / "d",
        dev_dir=tmp_path / "dev",
    )


def test_vault_is_created_on_startup(settings):
    assert not settings.vault_dir.exists()
    make_aura(settings)
    assert settings.vault_dir.is_dir()


def test_project_sandbox_is_seeded_in_the_vault_on_startup(settings, tmp_path):
    source = tmp_path / "Aura"
    (source / "src").mkdir(parents=True)
    (source / "src" / "feature.py").write_text("enabled = False\n")
    aura, _ = make_aura(dataclasses.replace(settings, project_dir=source))

    sandbox = aura.settings.project_sandbox_dir
    assert sandbox == settings.vault_dir / "Aura"
    assert (sandbox / "src" / "feature.py").read_text() == "enabled = False\n"
    assert (sandbox / "AURA_ENGINEERING.md").is_file()
    assert (sandbox / "docs" / "reviews" / "README.md").is_file()
    (sandbox / "src" / "feature.py").write_text("enabled = True\n")
    assert (source / "src" / "feature.py").read_text() == "enabled = False\n"


# ── Sprint 1 · Reliability: compaction triggers on token count ─────────────────────────────


def run_turns(aura: Aura, model: ScriptedModel, n: int) -> list[tuple[int, bool]]:
    """Chat n turns; per turn return (estimated history tokens, whether compaction ran)."""
    turns = []
    for i in range(n):
        prompt = f"Fact {i}: " + "detail " * 20
        size = count_tokens_approximately([*history(aura), HumanMessage(prompt)])
        before = len(model.calls)
        aura.chat(prompt)
        turns.append((size, len(model.calls) - before > 1))  # 2 calls = summarizer + reply
    return turns


def test_compaction_triggers_at_60_percent_of_context_budget(settings):
    aura, model = make_aura(settings, context_tokens=1000)  # -> compact at 600 tokens, keep 300
    turns = run_turns(aura, model, 40)

    for i, (size, compacted) in enumerate(turns):
        assert compacted == (size >= 600), f"turn {i}: {size} tokens, compacted={compacted}"
    assert sum(c for _, c in turns) >= 2  # fired, and fired again after re-growing
    for c in model.agent_calls():
        assert count_tokens_approximately(c[1:]) < 600  # history never reaches the trigger


# The room these two fill is as large as the system prompt, so the turns it takes grow with every line
# added to the prompt: 60 stopped being enough on 2027-01-01, when the guidance for keeping a project's record grew by 270 characters.
TURNS_TO_FIRE = 90


def test_compaction_counts_tokens_the_local_estimate_cannot_see(settings):
    # The local estimate counts only the conversation. The server's reported usage also counts
    # the system prompt and tool schemas, so compaction must start earlier: at 60% of the room the
    # fixed prompt leaves. The budget is twice the system prompt (at least 2000), so that room is
    # about half the budget.
    probe, probe_model = make_aura(settings)
    probe.chat("hi")
    system = count_tokens_approximately(probe_model.agent_calls()[0][:1])
    budget = max(2000, 2 * system)
    aura, model = make_aura(dataclasses.replace(settings, data_dir=settings.data_dir / "2"),
                            context_tokens=budget, report_usage=True)  # fmt: skip
    turns = run_turns(aura, model, TURNS_TO_FIRE)

    first = next(i for i, (_, compacted) in enumerate(turns) if compacted)
    assert turns[first][0] < budget * 0.6  # the conversation-only estimate alone would not have fired
    room = budget - count_tokens_approximately(model.agent_calls()[0][:1])
    assert count_tokens_approximately(model.agent_calls()[first][1:]) < room * 0.6  # the history, after
    for c in model.agent_calls():
        assert count_tokens_approximately(c) < budget  # whole prompt, system prompt included


def test_reported_usage_does_not_recompact_on_the_next_turn(settings):
    probe, probe_model = make_aura(settings)
    probe.chat("hi")
    budget = max(2000, 2 * count_tokens_approximately(probe_model.agent_calls()[0][:1]))
    aura, model = make_aura(dataclasses.replace(settings, data_dir=settings.data_dir / "2"),
                            context_tokens=budget, report_usage=True)  # fmt: skip

    turns = run_turns(aura, model, TURNS_TO_FIRE)  # the budget scales with the system prompt; leave room to fire
    compactions = [i for i, (_, compacted) in enumerate(turns) if compacted]
    assert compactions  # it fired
    assert all(b - a >= 10 for a, b in itertools.pairwise(compactions)), compactions  # stale usage never re-fires it soon


def _plan_memory(budget: int, summary_tokens: int):
    """The compaction middleware, as Aura builds it, with a summarizer that answers at once."""
    from langchain_core.outputs import ChatResult
    from langchain_openai import ChatOpenAI

    class Summarizer(ChatOpenAI):
        calls: int = 0

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            self.calls += 1
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="fact " * summary_tokens))])

    model = Summarizer(model="m", api_key="k", base_url="http://127.0.0.1:9")
    return brain.UsageAwareSummarizationMiddleware(
        model=model, trigger=("tokens", int(budget * 0.6)), keep=("tokens", int(budget * 0.3)),
        summary_prompt=brain.MEMORY_PROMPT, trim_tokens_to_summarize=int(budget * 0.6), budget=budget)


def _run_plan(memory, overhead: int, results: list[int]) -> list[bool]:
    """Model calls of a plan, one per tool result (its size in words). Each AI message reports what
    a server would: the fixed prompt plus the history it was sent. Returns whether each call
    compacted first, and checks that every prompt really fits the window."""
    messages: list[BaseMessage] = [HumanMessage("Write a research note on tides.")]
    compacted = []
    for step, words in enumerate(results):
        update = memory.before_model({"messages": messages}, None)
        compacted.append(update is not None)
        if update:
            messages = [m for m in update["messages"] if m.type != "remove"]
        sent = count_tokens_approximately(messages)
        assert overhead + sent < memory.budget, f"call {step}: the prompt overflows the window"
        messages += [AIMessage("", tool_calls=[{"name": "search_vault", "args": {}, "id": f"c{step}"}],
                               usage_metadata={"input_tokens": overhead + sent, "output_tokens": 40,
                                               "total_tokens": overhead + sent + 40},
                               response_metadata={"model_provider": "openai"}),
                     ToolMessage("result " * words, tool_call_id=f"c{step}", name="search_vault")]
    return compacted


def test_a_large_fixed_prompt_does_not_compact_before_every_model_call():
    # Seen 2026-11-28 (gemma4:26b, Ollama's 16k budget): the system prompt, tool schemas and skills
    # took ~8.8k of the ~16.2k tokens the server reported, so the whole-prompt trigger (60% = 9.8k)
    # fired whenever the history passed ~1k tokens, and a two-minute summarizer call ran before
    # nearly every model call of a plan. The trigger and the kept history now come from the room
    # the fixed prompt leaves, so a summary frees a worthwhile amount and then holds.
    small = _run_plan(_plan_memory(16_384, summary_tokens=600), overhead=8_800, results=[800] * 12)
    assert sum(small) <= 4 and not any(a and b for a, b in itertools.pairwise(small)), small  # was 10 of 12
    # A larger summary leaves this window little room, so compaction stays frequent (and every
    # prompt still fits); a 32k window is what makes it rare.
    assert sum(_run_plan(_plan_memory(16_384, summary_tokens=1_500), overhead=8_800, results=[800] * 12)) <= 8
    assert sum(_run_plan(_plan_memory(32_768, summary_tokens=1_500), overhead=8_800, results=[800] * 12)) <= 1


def test_a_large_result_after_the_last_call_still_compacts_in_time():
    # The server's count covers the prompt sent before the last AI message; a big tool result
    # after it must not be mistaken for room (the fixed prompt is measured without it).
    memory = _plan_memory(16_384, summary_tokens=1_500)

    _run_plan(memory, overhead=8_800, results=[300, 300, 1_500, 300, 1_500, 300, 1_500])  # asserts every prompt fits


def test_a_fixed_prompt_that_fills_the_window_falls_back_to_the_conversation_count(caplog):
    memory = _plan_memory(16_384, summary_tokens=200)
    messages = [HumanMessage("hi"),
                AIMessage("ok", usage_metadata={"input_tokens": 14_000, "output_tokens": 2, "total_tokens": 14_002},
                          response_metadata={"model_provider": "openai"})]

    assert memory._room(messages) is None
    assert "leaves" in caplog.text  # said once, in the log


def test_another_providers_count_is_ignored():
    memory = _plan_memory(16_384, summary_tokens=200)
    messages = [HumanMessage("hi"),
                AIMessage("ok", usage_metadata={"input_tokens": 40_000, "output_tokens": 2, "total_tokens": 40_002},
                          response_metadata={"model_provider": "anthropic"})]

    assert memory._room(messages) is None  # a cloud model's count before a switch measures nothing here


def test_compaction_folds_old_turns_into_a_summary(settings):
    aura, model = make_aura(settings, context_tokens=200)
    run_turns(aura, model, 8)

    last_prompt = " ".join(texts(model.agent_calls()[-1]))
    assert "Fact 7" in last_prompt  # recent turns kept verbatim
    assert "Fact 0" not in last_prompt  # oldest turns folded away...
    assert "summary" in last_prompt.lower()  # ...into a summary, rather than silently dropped


def test_streaming_shows_only_auras_reply_during_compaction(settings):
    aura, model = make_aura(settings, context_tokens=200)
    run_turns(aura, model, 4)
    before = len(model.calls)

    out = said(list(aura.stream("One more.")))
    assert len(model.calls) - before == 2  # this turn ran the summarizer, then Aura
    assert out == f"reply {len(model.calls)}"  # and only Aura's reply reached the screen


def summarizer_calls(model: ScriptedModel) -> list[str]:
    """The prompt text of each memory-compaction call (i.e. not Aura's own agent calls)."""
    return [c[-1].text for c in model.calls if not isinstance(c[0], SystemMessage)]


def test_compaction_uses_auras_lossless_fact_prompt(settings):
    aura, model = make_aura(settings, context_tokens=200)
    aura.chat("My locker code is 7319.")
    run_turns(aura, model, 4)

    prompt = summarizer_calls(model)[0]
    assert "Perform lossless fact extraction" in prompt
    assert "Never round, reformat, convert or paraphrase a number" in prompt
    assert "carry every fact in it forward unchanged" in prompt
    assert "## Current state and progress (historical snapshot; as of these messages)" in prompt
    assert "newer messages or tool results take precedence over this snapshot" in prompt
    assert "Mark uncertain status as unknown" in prompt
    assert "My locker code is 7319." in prompt


def test_compaction_at_full_budget_never_drops_what_it_summarizes(settings):
    # LangChain's default pre-trim (4k tokens, oldest dropped first) made every compaction at
    # the real 16k budget miss the earliest message and, later, the previous summary: the
    # locker code was gone before the summarizer ever saw it (seen: 4/4 compactions).
    aura, model = make_aura(settings)  # default context_tokens=16384
    aura.chat("Remember: my locker code is 7319.")
    for i in range(40):
        aura.chat(f"Note {i}: " + "detail " * 400)

    first, *later = summarizer_calls(model)
    assert len(later) >= 2  # compacted repeatedly
    assert "my locker code is 7319" in first
    for prompt in later:  # each re-summarization sees the summary that carries the facts
        assert "Here is a summary of the conversation to date" in prompt


# ── Sprint 1 · Memory ───────────────────────────────────────────────────────────────────────


def test_remembers_previous_turns(settings):
    aura, model = make_aura(settings)
    assert aura.chat("My name is Ada.") == "reply 1"
    assert aura.chat("What is my name?") == "reply 2"

    assert texts(model.calls[1][1:]) == ["My name is Ada.", "reply 1", "What is my name?"]


def test_streamed_replies_are_remembered_too(settings):
    aura, model = make_aura(settings)
    assert said(list(aura.stream("Remember: the code is 42."))) == "reply 1"
    aura.chat("What was the code?")

    assert texts(model.calls[1][1:3]) == ["Remember: the code is 42.", "reply 1"]


def test_new_conversation_starts_clean(settings):
    aura, model = make_aura(settings)
    aura.chat("My name is Ada.")
    aura.new_conversation()
    aura.chat("What is my name?")

    assert texts(model.calls[1][1:]) == ["What is my name?"]


# ── Sprint 2 · Confirmation Step ────────────────────────────────────────────────────────────


def test_vault_change_pauses_for_approval_and_runs_once_approved(settings):
    aura, model = make_aura(
        settings, tool_turn(call("create_folder", path="Project Aura")), AIMessage("Created it.")
    )

    events = list(aura.stream("Create a folder named 'Project Aura'."))
    assert isinstance(events[-1], ApprovalNeeded)
    (action,) = events[-1].actions
    assert action.tool == "create_folder"
    assert action.description == "create folder 'Project Aura/'"
    assert not (settings.vault_dir / "Project Aura").exists()  # nothing happens before approval

    events = list(aura.resume([True]))
    assert statuses(events) == ["[Tool: File_System_Tool] Creating folder 'Project Aura'..."]
    assert said(events) == "Created it."
    assert (settings.vault_dir / "Project Aura").is_dir()

    log = [(e["event"], e.get("decision")) for e in aura.toolbox.audit.entries()]
    assert [event for event in log if event[0] != "project_sandbox_seeded"] == [
        ("approval", "approved"), ("folder_created", None)
    ]


def test_overwrite_approval_binds_the_file_version_shown_on_its_card(settings):
    settings.vault_dir.mkdir()
    target = settings.vault_dir / "notes.txt"
    target.write_text("before")
    aura, _ = make_aura(settings, tool_turn(call("write_file", path="notes.txt", content="after", overwrite=True)))

    events = list(aura.stream("Replace notes.txt."))

    action = events[-1].actions[0]
    assert action.args["expected_sha256"] == hashlib.sha256(b"before").hexdigest()


@pytest.mark.parametrize(
    "request_call",
    [
        call("write_file", path="notes.txt", content="hello"),
        call("create_folder", path="Project Aura"),
        call("delete_path", path="keep.txt"),
    ],
    ids=["write", "create_folder", "delete"],
)
def test_denied_action_gets_the_exact_denial_and_nothing_happens(settings, request_call):
    aura, model = make_aura(settings, tool_turn(request_call))
    (settings.vault_dir / "keep.txt").write_text("precious")

    events = list(aura.stream("Do the thing."))
    assert isinstance(events[-1], ApprovalNeeded)
    events = list(aura.resume([False]))

    assert said(events) == DENIAL  # exact wording, no apology or retry
    assert statuses(events) == []  # the tool never ran
    assert len(model.agent_calls()) == 1  # the model wasn't asked to improvise a reply
    # Aura's isolated project copy is seeded at startup; the denied action adds nothing else.
    assert sorted(p.name for p in settings.vault_dir.iterdir()) == ["Aura", "keep.txt"]
    assert (settings.vault_dir / "keep.txt").read_text() == "precious"
    assert aura.toolbox.audit.entries()[-1]["decision"] == "denied"


def test_after_a_denial_the_conversation_continues_and_remembers_it(settings):
    aura, model = make_aura(settings, tool_turn(call("create_folder", path="X")))
    aura.chat("Create folder X.")  # chat() denies by default
    aura.chat("OK, never mind.")

    seen = model.agent_calls()[-1]
    assert any(isinstance(m, ToolMessage) and "declined" in m.text for m in seen)
    assert any(isinstance(m, AIMessage) and m.text == DENIAL for m in seen)


def test_partly_approved_batch_lets_aura_report_both_outcomes(settings):
    aura, model = make_aura(
        settings,
        tool_turn(call("create_folder", path="A"), call("create_folder", path="B")),
        AIMessage("Made A; you declined B."),
    )
    events = list(aura.stream("Make folders A and B."))
    assert [a.description for a in events[-1].actions] == ["create folder 'A/'", "create folder 'B/'"]

    events = list(aura.resume([True, False]))
    assert said(events) == "Made A; you declined B."  # not the blanket denial
    assert (settings.vault_dir / "A").is_dir() and not (settings.vault_dir / "B").exists()


def test_reads_and_lists_need_no_approval(settings):
    (settings.vault_dir).mkdir()
    (settings.vault_dir / "budget.csv").write_text("item,amount\nrent,1200\n")
    aura, model = make_aura(
        settings,
        tool_turn(call("list_vault"), call("read_file", path="budget.csv")),
        AIMessage("Rent is 1200."),
    )

    events = list(aura.stream("What's in budget.csv?"))
    assert not any(isinstance(e, ApprovalNeeded) for e in events)
    # The two calls run concurrently, so their status lines can arrive in either order.
    assert sorted(statuses(events)) == [
        "[Tool: File_System_Tool] Listing '.'...",
        "[Tool: File_System_Tool] Reading 'budget.csv'...",
    ]
    results = {m.name: m.text for m in history(aura) if isinstance(m, ToolMessage)}
    assert "budget.csv" in results["list_vault"] and "rent,1200" in results["read_file"]


def test_runaway_tool_loops_are_capped(settings):
    loop = [tool_turn(call("list_vault")) for _ in range(12)]
    aura, model = make_aura(settings, *loop, AIMessage("Stopping."))

    events = list(aura.stream("List forever."))
    assert len(statuses(events)) == RETRY_LIMIT
    assert said(events).startswith("HALT: RECURSION DETECTED")


# ── Sprint 2 · Search fallback is announced ────────────────────────────────────────────────


def test_fallback_search_tells_the_user(settings):
    aura, model = make_aura(
        settings, tool_turn(call("web_search", query="weather London")), AIMessage("12°C, rain.")
    )

    events = approving(aura, aura.stream("Weather in London?"))
    assert statuses(events) == ["[Tool: Web_Search_Tool] Searching for 'weather London'..."]
    assert said(events) == FALLBACK_NOTICE + "\n\n" + "12°C, rain."


def test_fallback_notice_is_said_once_per_turn_even_after_several_searches(settings):
    aura, model = make_aura(
        settings,
        tool_turn(call("web_search", query="weather London")),
        tool_turn(call("web_search", query="London temperature now")),
        AIMessage("12°C."),
    )
    events = approving(aura, aura.stream("Weather in London?"))
    assert len(statuses(events)) == 2
    assert said(events) == FALLBACK_NOTICE + "\n\n" + "12°C."


def test_primary_search_has_no_fallback_notice(settings):
    tavily = lambda q, n: [Hit("Met Office", "https://metoffice.example", "11°C")]  # noqa: E731
    aura, model = make_aura(
        settings,
        tool_turn(call("web_search", query="weather London")),
        AIMessage("11°C."),
        tavily=tavily,
        tavily_api_key="tvly-test",
    )

    assert said(approving(aura, aura.stream("Weather in London?"))) == "11°C."


# ── Gemma's Sprint 4 mandate: code execution needs a formal approval card ──────────────────


class FakeSandbox:
    timeout = 30.0

    holds = audit = None

    def __init__(self):
        self.runs: list[str] = []
        self.shown: dict[str, str] = {}
        self.vault_dir = Path("/nonexistent-vault")  # these runs name no files

    def run(self, code: str, on_status=lambda s: None, **how):
        from aura.tools.sandbox import RunResult

        self.runs.append(code)
        return RunResult("832040\n", "", 0, False, 0.4, "aura-run-fake")


def make_code_aura(settings, *script):
    from conftest import fake_ddg

    sandbox = FakeSandbox()
    search = WebSearch(None, AuditLog(settings.audit_log), duckduckgo=fake_ddg)
    toolbox = Toolbox.from_settings(settings, search=search, sandbox=sandbox)
    return Aura(settings=settings, model=ScriptedModel(script=list(script)), toolbox=toolbox), sandbox


FIB = "a, b = 0, 1\nfor _ in range(30):\n    a, b = b, a + b\nprint(a)"


def test_code_runs_wait_for_an_approval_card_showing_the_code(settings):
    aura, sandbox = make_code_aura(settings, tool_turn(call("run_python", code=FIB)), AIMessage("832040."))
    events = list(aura.stream("Compute the 30th Fibonacci number with Python."))
    assert isinstance(events[-1], ApprovalNeeded)
    card = events[-1].actions[0].description
    assert card.startswith("run Python in the sandbox (no internet, only the files listed, 30-second limit):")
    assert card.splitlines()[1] == "no Vault files: /vault is empty for this run"  # before the code: never cut off
    assert "    │ for _ in range(30):" in card
    assert sandbox.runs == []  # nothing runs before Allow

    events = list(aura.resume([True]))
    assert sandbox.runs == [FIB]
    assert "[Tool: Code_Interpreter_Tool] Running Python in the sandbox..." in statuses(events)
    assert said(events) == "832040."


def test_denied_code_never_runs(settings):
    aura, sandbox = make_code_aura(settings, tool_turn(call("run_python", code="print(1)")))
    list(aura.stream("Run some code."))
    events = list(aura.resume([False]))
    assert said(events) == DENIAL and sandbox.runs == []


def test_llamacpp_reports_its_own_timings_and_the_recorder_uses_them(monkeypatch):
    # llama-server's final streamed chunk carries `timings` (tools/server/README.md); its
    # predicted_per_second is the decode rate llama.cpp itself reports. Wall time here is far slower.
    ticks = iter([10.0, 11.0, 12.0, 40.0])
    monkeypatch.setattr(brain.time, "perf_counter", lambda: next(ticks))
    model = brain._LocalChatOpenAI(model="gemma", api_key="x", base_url="http://127.0.0.1:1/v1")
    final = {"choices": [], "usage": {"prompt_tokens": 2891, "completion_tokens": 40, "total_tokens": 2931},
             "timings": {"prompt_n": 2891, "prompt_ms": 2500.0, "prompt_per_second": 1156.4,
                         "predicted_n": 40, "predicted_ms": 2814.9, "predicted_per_second": 14.21}}
    generated = model._convert_chunk_to_generation_chunk(final, AIMessageChunk, {})
    recorder, run_id = _LocalPerformanceRecorder(), uuid.uuid4()
    recorder.on_chat_model_start({}, [[SystemMessage("You are Aura.")]], run_id=run_id)
    recorder.on_llm_new_token("ans", run_id=run_id)
    recorder.on_llm_new_token("wer", run_id=run_id)
    reply = AIMessage(content="answer", usage_metadata={"input_tokens": 2891, "output_tokens": 40, "total_tokens": 2931},
                      additional_kwargs=generated.message.additional_kwargs)
    recorder.on_llm_end(LLMResult(generations=[[ChatGeneration(message=reply)]]), run_id=run_id)

    [measured] = recorder.drain()
    assert measured["output_tokens_per_second"] == 14.21
    assert measured["generation_duration"] == pytest.approx(2.8149)
    assert measured["prompt_duration"] == pytest.approx(2.5)
    assert measured["prompt_tokens_per_second"] == 1156.4
    assert measured["total_duration"] == 30.0  # the call as Aura waited for it


def test_mlx_rate_follows_mlx_lms_own_formula_from_first_to_last_token(monkeypatch):
    # mlx_lm.generate: generation_tps = tokens / (time of the last token - time of the first).
    # The usage-only chunk that ends the stream is not a generated token.
    ticks = iter([10.0, 11.0, 12.0, 13.0, 15.0])
    monkeypatch.setattr(brain.time, "perf_counter", lambda: next(ticks))
    recorder, run_id = _LocalPerformanceRecorder(), uuid.uuid4()
    recorder.on_chat_model_start({}, [[SystemMessage("You are Aura.")]], run_id=run_id)
    recorder.on_llm_new_token("ans", run_id=run_id)
    recorder.on_llm_new_token("w", run_id=run_id)
    recorder.on_llm_new_token("er", run_id=run_id)
    usage_only = ChatGenerationChunk(message=AIMessageChunk(
        content="", usage_metadata={"input_tokens": 34, "output_tokens": 8, "total_tokens": 42}))
    recorder.on_llm_new_token("", run_id=run_id, chunk=usage_only)
    reply = AIMessage(content="answer", usage_metadata={"input_tokens": 34, "output_tokens": 8, "total_tokens": 42})
    recorder.on_llm_end(LLMResult(generations=[[ChatGeneration(message=reply)]]), run_id=run_id)

    [measured] = recorder.drain()
    assert measured["prompt_duration"] == 1.0
    assert measured["generation_duration"] == 2.0
    assert measured["output_tokens_per_second"] == 4.0
    assert measured["total_duration"] == 5.0


def test_a_repeated_engine_timing_report_merges_instead_of_failing_the_turn():
    model = brain._LocalChatOpenAI(model="m", api_key="x", base_url="http://127.0.0.1:1/v1")
    done = {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            "timings": {"predicted_ms": 100.0, "predicted_per_second": 20.0}}
    usage = {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
             "timings": {"predicted_ms": 101.0, "predicted_per_second": 19.8}}
    merged = (model._convert_chunk_to_generation_chunk(done, AIMessageChunk, {})
              + model._convert_chunk_to_generation_chunk(usage, AIMessageChunk, {}))
    assert merged.message.additional_kwargs[brain.ENGINE_TIMING][-1]["output_tokens_per_second"] == 19.8


def test_finish_chunks_are_not_tokens_but_empty_reasoning_chunks_are(monkeypatch):
    # LangChain drops reasoning_content, so a thinking model's reasoning streams as empty chunks:
    # those are decoding. The empty finish chunk that ends the stream is not.
    ticks = iter([10.0, 11.0, 12.0, 13.0, 20.0])
    monkeypatch.setattr(brain.time, "perf_counter", lambda: next(ticks))
    recorder, run_id = _LocalPerformanceRecorder(), uuid.uuid4()
    recorder.on_chat_model_start({}, [[SystemMessage("You are Aura.")]], run_id=run_id)
    recorder.on_llm_new_token("", run_id=run_id, chunk=ChatGenerationChunk(message=AIMessageChunk(content="")))
    recorder.on_llm_new_token("a", run_id=run_id)
    recorder.on_llm_new_token("b", run_id=run_id)
    recorder.on_llm_new_token("", run_id=run_id, chunk=ChatGenerationChunk(
        message=AIMessageChunk(content=""), generation_info={"finish_reason": "stop"}))
    reply = AIMessage(content="ab", usage_metadata={"input_tokens": 10, "output_tokens": 30, "total_tokens": 40})
    recorder.on_llm_end(LLMResult(generations=[[ChatGeneration(message=reply)]]), run_id=run_id)

    [measured] = recorder.drain()
    assert measured["prompt_duration"] == 1.0
    assert measured["output_tokens_per_second"] == 15.0  # 30 tokens from 11 to 13


def test_an_engine_duration_without_a_rate_gives_the_rate_and_blocks_dont_erase_each_other(monkeypatch):
    assert brain._engine_timing({"usage": {"prompt_eval_duration": 0.25, "completion_tokens": 8},
                                 "timings": {"predicted_ms": 2000.0}}) == {
        "prompt_duration": 0.25, "generation_duration": 2.0}
    ticks = iter([10.0, 10.5, 11.0, 11.5])
    monkeypatch.setattr(brain.time, "perf_counter", lambda: next(ticks))
    recorder, run_id = _LocalPerformanceRecorder(), uuid.uuid4()
    recorder.on_chat_model_start({}, [[SystemMessage("You are Aura.")]], run_id=run_id)
    recorder.on_llm_new_token("a", run_id=run_id)
    recorder.on_llm_new_token("b", run_id=run_id)
    reply = AIMessage(content="ab", usage_metadata={"input_tokens": 10, "output_tokens": 8, "total_tokens": 18},
                      additional_kwargs={brain.ENGINE_TIMING: [{"generation_duration": 2.0}]})
    recorder.on_llm_end(LLMResult(generations=[[ChatGeneration(message=reply)]]), run_id=run_id)

    [measured] = recorder.drain()
    assert measured["output_tokens_per_second"] == 4.0
    assert brain.ENGINE_TIMING not in reply.additional_kwargs  # not kept in the saved conversation



def test_auras_turn_carries_the_wisdom_chosen_for_the_users_latest_message(settings, monkeypatch):
    """Wisdom applied by relevance, T3: the query is the user's message, and the Toolbox installs the index."""
    from aura import wisdom

    asked: list[str] = []
    monkeypatch.setattr(wisdom, "section", lambda query: asked.append(query) or "WISDOM-REFERENCE-MARKER")
    assistant, model = make_aura(settings)
    assert isinstance(wisdom._index, wisdom.WisdomIndex)  # the Toolbox installed one
    assistant.chat("What did the release notes say?")
    system = model.agent_calls()[0][0].content
    assert system.count("WISDOM-REFERENCE-MARKER") == 1
    assert system.rstrip().endswith("WISDOM-REFERENCE-MARKER")  # last: the cached prefix stays the same
    assert "What did the release notes say?" in asked
