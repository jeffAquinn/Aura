"""The model and effort each Developer runs on (the user, 2026-12-22): Opus 5.5 and GPT-6.2-Astra, both
on medium, by default. Two separate choices: the ChatView's (Model settings: Trinity's `</>` replies and
ask_developer jobs) and the HOL Terminal's (Create: Neo, his crew, the reviewers, the goals check)."""

from __future__ import annotations

import json

import pytest
from conftest import make_aura
from fastapi.testclient import TestClient
from test_vault_tasks import TASK, FakeVaultContainer, tidy, vault_files  # noqa: F401 (fixture)

from aura.developer.engines import (
    ClaudeCode,
    ClaudeCodeReviewer,
    ClaudeCodeWithCrew,
    Codex,
)
from aura.developer.model_choice import ModelChoices
from aura.server import create_app

TOKEN = "t0ken-" + "m" * 40
LEVELS = [{"effort": e, "description": "x"} for e in ("low", "medium", "high", "xhigh", "max", "ultra")]


def codex_home(tmp_path, models=None):
    home = tmp_path / "codex"
    home.mkdir(exist_ok=True)
    models = models if models is not None else [
        {"slug": "gpt-6.3-astra", "display_name": "GPT-6.3-Astra", "visibility": "list", "supported_reasoning_levels": LEVELS},
        {"slug": "gpt-6.2-astra", "display_name": "GPT-6.2-Astra", "visibility": "list", "supported_reasoning_levels": LEVELS},
        {"slug": "gpt-reserve", "display_name": "GPT-Reserve", "visibility": "hide", "supported_reasoning_levels": LEVELS},
        {"slug": "gpt-6-luna", "display_name": "GPT-6-Luna", "visibility": "list",
         "supported_reasoning_levels": [{"effort": "low"}, {"effort": "medium"}]},
        {"slug": "bad name; rm -rf", "display_name": "x", "visibility": "list", "supported_reasoning_levels": LEVELS},
    ]
    (home / "models_cache.json").write_text(json.dumps({"models": models}))
    return home


def choices(tmp_path, **kw):
    return ModelChoices(tmp_path / "data" / "developer_models.json", codex_home=kw.get("home") or codex_home(tmp_path))


def test_defaults_are_opus_and_astra_on_medium(tmp_path):
    c = choices(tmp_path)
    assert c.choice("claude") == ("claude-opus-5-5", "medium")
    assert c.choice("codex") == ("gpt-6.2-astra", "medium")
    assert c.label("claude") == "Opus 5.5" and c.label("codex") == "GPT-6.2-Astra"


def test_each_developer_lists_its_models_and_their_efforts(tmp_path):
    c = choices(tmp_path)
    claude = c.models("claude")
    assert [m["id"] for m in claude] == ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2"]
    assert claude[0]["efforts"] == ["low", "medium", "high", "xhigh", "max"]
    codex = c.models("codex")  # Codex's own list: hidden models and unsafe names left out
    assert [m["id"] for m in codex] == ["gpt-6.3-astra", "gpt-6.2-astra", "gpt-6-luna"]
    assert codex[2]["efforts"] == ["low", "medium"]
    unreadable = choices(tmp_path, home=tmp_path / "nowhere")
    assert unreadable.models("codex") == [{"id": "gpt-6.2-astra", "label": "GPT-6.2-Astra",
                                           "efforts": ["low", "medium", "high"]}]  # no made-up levels


def test_a_codex_list_without_astra_6_2_starts_on_its_first_model(tmp_path):
    home = codex_home(tmp_path, models=[
        {"slug": "gpt-7-astra", "display_name": "GPT-7-Astra", "visibility": "list",
         "supported_reasoning_levels": [{"effort": "low"}, {"effort": "high"}]}])
    c = choices(tmp_path, home=home)
    assert c.choice("codex") == ("gpt-7-astra", "low")  # listed, with a level it takes
    assert c.public("codex")["model"] in [m["id"] for m in c.public("codex")["models"]]


def test_two_saves_at_once_keep_both(tmp_path):
    import threading

    c = choices(tmp_path)
    picks = [("claude", "claude-sonnet-5-5", "high"), ("codex", "gpt-6-luna", "low")] * 20
    threads = [threading.Thread(target=c.put, args=pick) for pick in picks]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert c.choice("claude") == ("claude-sonnet-5-5", "high") and c.choice("codex") == ("gpt-6-luna", "low")


def test_a_choice_is_saved_checked_and_falls_back_when_no_longer_listed(tmp_path):
    c = choices(tmp_path)
    assert c.put("claude", "claude-sonnet-5-5", "high") == ("claude-sonnet-5-5", "high")
    assert c.put("codex", "gpt-6-luna", "low") == ("gpt-6-luna", "low")
    assert ModelChoices(c.path, codex_home=c.codex_home).choice("claude") == ("claude-sonnet-5-5", "high")
    with pytest.raises(ValueError, match="isn't one of"):
        c.put("codex", "gpt-reserve", "medium")  # hidden in Codex's list
    with pytest.raises(ValueError, match="takes effort"):
        c.put("codex", "gpt-6-luna", "max")
    with pytest.raises(ValueError, match="isn't one of"):
        c.put("claude", 'x" --dangerously-skip-permissions', "medium")
    with pytest.raises(ValueError, match="Claude Code or Codex"):
        c.put("gemini", "x", "low")
    codex_home(tmp_path, models=[])  # Luna leaves Codex's list: the default comes back
    assert c.choice("codex") == ("gpt-6.2-astra", "medium")
    c.path.write_text("{not json")
    assert c.choice("claude") == ("claude-opus-5-5", "medium")


def test_the_command_names_the_chosen_model_and_effort(tmp_path):
    c = choices(tmp_path)
    c.put("claude", "claude-sonnet-5-5", "high")
    claude = c.apply(ClaudeCode())
    assert isinstance(claude, ClaudeCode)  # a copy, not a wrapper: checks for the engine's type still hold
    argv = claude.command(0.0)
    at = argv.index("--model")
    assert argv[at:at + 4] == ["--model", "claude-sonnet-5-5", "--effort", "high"]
    assert argv.count("--model") == 1 and argv.count("--effort") == 1
    codex = c.apply(Codex(codex_home(tmp_path)))
    assert isinstance(codex, Codex)
    argv = codex.command(0.0)
    assert argv[-5:] == ["-m", "gpt-6.2-astra", "-c", 'model_reasoning_effort="medium"', "-"]
    assert argv[:2] == ["codex", "exec"]
    plain = ClaudeCode()
    assert plain.model is None and "--effort" not in plain.command(0.0)  # the shared engine itself is untouched


def test_the_chat_and_create_choices_are_separate(tmp_path):
    c = choices(tmp_path)
    assert c.choice("claude", "create") == ("claude-opus-5-5", "medium")
    assert c.choice("codex", "create") == ("gpt-6.2-astra", "medium")
    c.put("claude", "claude-fable-5-2", "high", scope="create")
    c.put("claude", "claude-haiku-5-5", "low")
    c.put("codex", "gpt-6-luna", "low", scope="create")
    assert c.choice("claude") == ("claude-haiku-5-5", "low")
    assert c.choice("claude", "create") == ("claude-fable-5-2", "high")
    assert c.choice("codex") == ("gpt-6.2-astra", "medium") and c.choice("codex", "create") == ("gpt-6-luna", "low")
    with pytest.raises(ValueError, match="chat or Create"):
        c.put("claude", "claude-opus-5-5", "low", scope="workshop")
    for runner in (ClaudeCodeWithCrew({}), ClaudeCodeReviewer()):  # Neo's and the reviewers' runs
        chosen = c.apply(runner, "create")
        assert type(chosen) is type(runner)
        argv = chosen.command(0.0)
        assert argv[argv.index("--model") + 1:argv.index("--model") + 4] == ["claude-fable-5-2", "--effort", "high"]
    assert c.public("claude")["create"] == {"model": "claude-fable-5-2", "model_label": "Fable 5.2", "effort": "high"}


class ReadyClaude(ClaudeCode):
    def problem(self, secrets):
        return None


class ReadyCodex(Codex):
    def problem(self, secrets):
        return None


class CommandContainer(FakeVaultContainer):
    def __init__(self):
        super().__init__(tidy)
        self.commands: list[list[str]] = []

    def run(self, engine, workspace, run_dir, prompt, budget_usd, timeout, on_event, stop):
        self.commands.append(engine.command(budget_usd))
        return super().run(engine, workspace, run_dir, prompt, budget_usd, timeout, on_event, stop)


@pytest.mark.parametrize("name", ["claude", "codex"])
def test_an_ask_developer_job_runs_on_the_chosen_model(settings, vault_files, tmp_path, name):  # noqa: F811
    aura, _ = make_aura(settings)
    d = aura.toolbox.developer
    d.container = CommandContainer()
    d.engines = {"claude": ReadyClaude(), "codex": ReadyCodex(codex_home(tmp_path))}
    d.models = choices(tmp_path)
    d.run_task("k1", TASK, name, ".", aura.toolbox.vault)
    first = d.container.commands[-1]
    assert ("claude-opus-5-5" if name == "claude" else "gpt-6.2-astra") in first
    d.models.put(name, "claude-haiku-5-5" if name == "claude" else "gpt-6.3-astra", "high")
    d.run_task("k2", TASK, name, ".", aura.toolbox.vault)
    second = d.container.commands[-1]
    assert ("claude-haiku-5-5" if name == "claude" else "gpt-6.3-astra") in second
    assert "high" in second or 'model_reasoning_effort="high"' in second


def test_the_server_shows_and_saves_each_developers_model(settings, tmp_path):
    aura, _ = make_aura(settings)
    aura.toolbox.developer.models = choices(tmp_path)
    client = TestClient(create_app(aura, TOKEN, None), base_url="http://127.0.0.1")
    user = {"Authorization": f"Bearer {TOKEN}"}
    engines = {e["name"]: e for e in client.get("/v1/developer", headers=user).json()["engines"]}
    assert (engines["claude"]["model"], engines["claude"]["effort"]) == ("claude-opus-5-5", "medium")
    assert engines["codex"]["model_label"] == "GPT-6.2-Astra"
    assert [m["id"] for m in engines["codex"]["models"]] == ["gpt-6.3-astra", "gpt-6.2-astra", "gpt-6-luna"]
    reply = client.put("/v1/developer/claude/model", json={"model": "claude-fable-5-2", "effort": "max"}, headers=user)
    assert reply.status_code == 200 and reply.json()["model"] == "claude-fable-5-2" and reply.json()["effort"] == "max"
    reply = client.put("/v1/developer/codex/model", json={"model": "gpt-6-luna", "effort": "max"}, headers=user)
    assert reply.status_code == 422 and "takes effort" in reply.json()["error"]
    reply = client.put("/v1/developer/claude/model", json={"model": "claude-opus-5-5", "effort": "low"},
                       headers={**user, "X-Aura-Actor": "neo"})
    assert reply.status_code == 403  # Create can't choose its own model through the app
    assert aura.toolbox.developer.models.choice("claude") == ("claude-fable-5-2", "max")
    reply = client.put("/v1/developer/codex/model", json={"model": "gpt-6-luna", "effort": "low", "scope": "create"},
                       headers=user)
    assert reply.status_code == 200 and reply.json()["create"]["model"] == "gpt-6-luna"
    assert aura.toolbox.developer.models.choice("codex") == ("gpt-6.2-astra", "medium")  # the chat's is unchanged
    reply = client.put("/v1/developer/codex/model", json={"model": "gpt-6-luna", "effort": "low", "scope": "x"}, headers=user)
    assert reply.status_code == 422


def test_a_choice_that_cant_be_read_leaves_the_engine_on_its_default(tmp_path, monkeypatch):
    c = choices(tmp_path)
    monkeypatch.setattr(c, "choice", lambda *a: (_ for _ in ()).throw(RuntimeError("disk")))
    engine = ClaudeCode()
    assert c.apply(engine) is engine  # the run goes on, on Opus 5.5 with no effort flag
    monkeypatch.setattr(c, "choice", lambda *a: ("opus 5; rm", "medium"))
    assert c.apply(engine) is engine
