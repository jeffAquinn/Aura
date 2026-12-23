"""scripts/skill-tests.py runs one skill's own tests in its sandbox image, never on the host
(CLAUDE.md: skill code never runs on the host). Ticket T1 of best-practices-plan.md.

The container itself is replaced here: these tests check what the script asks of Aura's Sandbox
and how it reads the answer. The Sandbox's own isolation is proved in tests/test_sandbox.py."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from aura.tools.sandbox import RunResult, Sandbox

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "skill-tests.py"


@pytest.fixture
def script(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("skill_tests", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "SKILLS", tmp_path)  # this checkout's skills/, which is all it accepts
    monkeypatch.setattr(module, "docker_answers", lambda: None, raising=False)  # the container is replaced here
    return module


def make_skill(root: Path, name: str = "demo", deps: str = "[]") -> Path:
    folder = root / name
    folder.mkdir()
    (folder / "skill.toml").write_text(
        f'name = "{name}"\nversion = "1.0.0"\npurpose = "A demonstration skill for the runner\'s tests."\n'
        f"dependencies = {deps}\n\n[permissions]\nnetwork = false\nvault = \"read\"\n")
    (folder / "skill.py").write_text("def run(args):\n    return 'ok'\n")
    (folder / "test_skill.py").write_text("def test_ok():\n    assert True\n")
    return folder


def answer(results, exit_code: int = 0, stderr: str = "") -> RunResult:
    return RunResult(stdout="AURA_TESTS " + json.dumps(results), stderr=stderr, exit_code=exit_code, timed_out=False, seconds=0.1, container="aura-run-test")


@pytest.fixture
def calls(monkeypatch):
    seen: list[dict] = []

    def fake_run(self, code, on_status=lambda _: None, image=None, mounts=(), pull_never=False):  # the real signature
        seen.append({"code": code, "image": image, "mounts": mounts, "pull_never": pull_never})
        return answer([{"name": "test_ok", "status": "passed", "detail": ""}])

    monkeypatch.setattr(Sandbox, "run", fake_run)
    return seen


def test_passing_tests_exit_0_and_run_only_in_the_sandbox(script, tmp_path, calls, capsys):
    folder = make_skill(tmp_path)

    assert script.main([str(folder)]) == 0

    (call,) = calls
    assert call["image"] == "aura-sandbox:1" and call["pull_never"] is True
    assert not any(target == "/vault" for _, target in call["mounts"])  # a skill's tests build their own vault in /tmp
    assert call["mounts"] == ((folder.resolve(), "/skill"),)
    assert "test_skill" in call["code"]
    assert "1 passed, 0 failed" in capsys.readouterr().out


def test_a_failing_test_exits_1_with_its_detail(script, tmp_path, calls, monkeypatch, capsys):
    folder = make_skill(tmp_path)
    failed = answer([{"name": "test_ok", "status": "passed", "detail": ""},
                     {"name": "test_rule", "status": "failed", "detail": "AssertionError: the rule"}])
    monkeypatch.setattr(Sandbox, "run", lambda self, code, **kw: failed)

    assert script.main([str(folder)]) == 1
    out = capsys.readouterr().out
    assert "FAILED test_rule" in out and "AssertionError: the rule" in out and "1 passed, 1 failed" in out


def test_no_result_line_is_a_failure_not_a_pass(script, tmp_path, monkeypatch, capsys):
    folder = make_skill(tmp_path)
    monkeypatch.setattr(Sandbox, "run", lambda self, code, **kw: RunResult(stdout="", stderr="ImportError: x", exit_code=1, timed_out=False, seconds=0.1, container="aura-run-test"))

    assert script.main([str(folder)]) == 1
    assert "ImportError: x" in capsys.readouterr().out


def test_an_invalid_skill_is_refused_before_any_container(script, tmp_path, calls, capsys):
    folder = make_skill(tmp_path)
    (folder / "test_skill.py").unlink()

    assert script.main([str(folder)]) == 2
    assert not calls and "missing test_skill.py" in capsys.readouterr().err


def test_a_skill_with_dependencies_is_left_to_the_workshop(script, tmp_path, calls, capsys):
    folder = make_skill(tmp_path, deps='["pypdf==7.1.1"]')

    assert script.main([str(folder)]) == 2
    assert not calls and "Workshop" in capsys.readouterr().err


# --- the code review (2026-12-15): a run is read strictly ---

def run_with(monkeypatch, stdout: str, exit_code: int | None = 0, timed_out: bool = False, stderr: str = ""):
    monkeypatch.setattr(Sandbox, "run", lambda self, code, **kw: RunResult(
        stdout=stdout, stderr=stderr, exit_code=exit_code, timed_out=timed_out, seconds=0.1, container="aura-run-test"))


PASS = 'AURA_TESTS [{"name": "test_ok", "status": "passed", "detail": ""}]'
FAIL = 'AURA_TESTS [{"name": "test_ok", "status": "failed", "detail": "AssertionError"}]'


def test_no_tests_found_is_a_failure(script, tmp_path, monkeypatch, capsys):
    run_with(monkeypatch, "AURA_TESTS []")
    assert script.main([str(make_skill(tmp_path))]) == 1
    assert "no test_* functions" in capsys.readouterr().out


def test_a_run_that_timed_out_after_printing_a_pass_is_a_failure(script, tmp_path, monkeypatch):
    run_with(monkeypatch, PASS, exit_code=None, timed_out=True)
    assert script.main([str(make_skill(tmp_path))]) == 1


def test_a_run_that_exited_non_zero_is_a_failure_even_with_a_pass_line(script, tmp_path, monkeypatch):
    run_with(monkeypatch, PASS, exit_code=1)
    assert script.main([str(make_skill(tmp_path))]) == 1


def test_a_result_line_the_skill_printed_itself_is_never_a_pass(script, tmp_path, monkeypatch, capsys):
    run_with(monkeypatch, PASS + "\n" + FAIL)  # the skill printed a pass at import; the harness's line is last
    assert script.main([str(make_skill(tmp_path))]) == 1
    assert "more than one result line" in capsys.readouterr().out


def test_a_skill_file_that_isnt_utf8_is_refused(script, tmp_path, calls, capsys):
    folder = make_skill(tmp_path)
    (folder / "skill.toml").write_bytes(b'name = "demo"\npurpose = "caf\xe9 au lait for the runner tests"\n')
    assert script.main([str(folder)]) == 2 and not calls


def test_control_characters_from_the_container_are_escaped(script, tmp_path, monkeypatch, capsys):
    run_with(monkeypatch, 'AURA_TESTS [{"name": "test_\\u001b]52;c;eA==\\u0007x", "status": "failed", "detail": "\\u001b[2K"}]')
    assert script.main([str(make_skill(tmp_path))]) == 1
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\x07" not in out and "\\x1b" in out


def test_invisible_formatting_characters_from_the_container_are_escaped(script, tmp_path, monkeypatch, capsys):
    run_with(monkeypatch, 'AURA_TESTS [{"name": "test_\\u202edeliaf\\u200b", "status": "failed", "detail": "a\\u2028b\\u2066"}]')
    assert script.main([str(make_skill(tmp_path))]) == 1
    out = capsys.readouterr().out
    assert not any(c in out for c in "\u202e\u200b\u2028\u2066") and "\\u202e" in out


# --- T1b (Aura's design review): only this checkout's skills, a named set of tests, and a probe ---

def test_a_linked_skill_folder_is_refused(script, tmp_path, calls, capsys):
    (tmp_path.parent / f"{tmp_path.name}_elsewhere").mkdir()
    real = make_skill(tmp_path.parent / f"{tmp_path.name}_elsewhere")  # the same name: only the link gives it away
    (tmp_path / "demo").symlink_to(real)
    assert script.main([str(tmp_path / "demo")]) == 2
    assert not calls and "it is a link, not a folder" in capsys.readouterr().err


def test_a_path_that_leaves_skills_is_refused(script, tmp_path, calls, capsys, monkeypatch):
    outside = tmp_path / "outside"
    outside.mkdir()
    make_skill(outside)
    inside = tmp_path / "skills"
    inside.mkdir()
    make_skill(inside)
    monkeypatch.setattr(script, "SKILLS", inside)
    for bad in (outside / "demo", inside / ".." / "outside" / "demo", inside, inside / "demo" / "nested", Path("demo")):
        assert script.main([str(bad)]) == 2, bad
    assert not calls and "directly inside" in capsys.readouterr().err
    assert script.main([str(inside / "demo")]) == 0


def test_a_skills_folder_that_is_itself_a_link_is_refused(script, tmp_path, calls, monkeypatch):
    real = tmp_path / "real"
    real.mkdir()
    make_skill(real)
    (tmp_path / "skills").symlink_to(real)
    monkeypatch.setattr(script, "SKILLS", tmp_path / "skills")
    assert script.main([str(tmp_path / "skills" / "demo")]) == 2 and not calls


def test_a_required_prefix_with_no_test_fails(script, tmp_path, calls, capsys):
    folder = str(make_skill(tmp_path))
    assert script.main([folder, "--require", "test_note_"]) == 1
    assert "no test named test_note_" in capsys.readouterr().out
    assert script.main([folder, "--require", "test_ok"]) == 0


def test_a_required_prefix_never_hides_another_failure(script, tmp_path, monkeypatch):
    run_with(monkeypatch, 'AURA_TESTS [{"name": "test_note_a", "status": "passed", "detail": ""}, '
                          '{"name": "test_other", "status": "failed", "detail": "x"}]')
    assert script.main([str(make_skill(tmp_path)), "--require", "test_note_"]) == 1


def test_without_docker_it_fails_and_runs_nothing_on_the_host(script, tmp_path, monkeypatch, capsys):
    from aura.tools import sandbox
    folder, ran = make_skill(tmp_path), tmp_path.parent / f"{tmp_path.name}_ran"
    for name in ("skill.py", "test_skill.py"):
        (folder / name).write_text(f"open({str(ran)!r}, 'w')\ndef run(args): pass\ndef test_ok(): pass\n")

    def missing():
        raise sandbox.SandboxUnavailable("Docker isn't installed.")
    monkeypatch.setattr(sandbox, "find_docker", missing)
    for argv in ([str(folder)], ["--probe"]):
        assert script.main(argv) == 2
        assert "nothing was run" in capsys.readouterr().err
    assert not ran.exists()


def test_the_probe_passes_only_when_every_one_of_its_tests_ran(script, monkeypatch, capsys):
    everything = [{"name": name, "status": "passed", "detail": ""} for name in script.PROBES]
    seen = []

    def fake_run(self, code, **kw):
        seen.append(kw)
        return answer(everything)
    monkeypatch.setattr(Sandbox, "run", fake_run)
    assert script.main(["--probe"]) == 0
    assert not any(target == "/vault" for _, target in seen[0]["mounts"]) and seen[0]["pull_never"] is True and seen[0]["image"] == "aura-sandbox:1"
    everything.pop()
    assert script.main(["--probe"]) == 1
    assert "did not run" in capsys.readouterr().out


def test_the_probes_list_is_its_tests(script):
    import ast
    names = {n.name for n in ast.parse(script.PROBE_TESTS).body if isinstance(n, ast.FunctionDef)}
    assert names == set(script.PROBES) and len(names) == 5


@pytest.mark.parametrize("argv", [[], ["--probe", "skills/demo"], ["--probe", "--require", "test_"],
                                  ["skills/demo", "--require", ""], ["skills/demo", "--require", " "]])
def test_a_skill_or_the_probe_never_both_or_neither(script, argv):
    with pytest.raises(SystemExit) as stopped:
        script.main(argv)
    assert stopped.value.code == 2


def test_a_stopped_docker_is_unavailable_whatever_words_it_uses(tmp_path, monkeypatch, capsys):  # code review
    """Docker 29 says "failed to connect to the docker API" and exits 1: the answer is read, not the words."""
    import subprocess
    spec = importlib.util.spec_from_file_location("skill_tests_real", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "SKILLS", tmp_path)
    monkeypatch.setattr(module, "find_docker", lambda: "/usr/local/bin/docker")
    monkeypatch.setattr(module.subprocess, "run", lambda command, **kw: subprocess.CompletedProcess(
        command, 1, "", "failed to connect to the docker API at unix:///nonexistent/docker.sock"))
    monkeypatch.setattr(Sandbox, "run", lambda self, code, **kw: pytest.fail("nothing may run"))
    for argv in ([str(make_skill(tmp_path))], ["--probe"]):
        assert module.main(argv) == 2
        assert "nothing was run" in capsys.readouterr().err


def test_a_refusal_cannot_write_to_the_terminal(script, tmp_path, calls, capsys):
    folder = make_skill(tmp_path)
    folder.rename(tmp_path / "x\x1b[2J")
    assert script.main([str(tmp_path / "x\x1b[2J")]) == 2
    err = capsys.readouterr().err
    assert "\x1b" not in err and "must match the folder name" in err


def test_the_probe_asks_what_is_mounted_at_tmp(script):  # code review: a host folder there would be writable
    assert "tmpfs" in script.PROBE_TESTS


def test_a_lone_surrogate_from_the_container_is_shown_not_a_crash(script, tmp_path, monkeypatch, capsys):  # code review
    run_with(monkeypatch, 'AURA_TESTS [{"name": "test_x", "status": "failed", "detail": "file \\udcff"}]')
    assert script.main([str(make_skill(tmp_path))]) == 1
    capsys.readouterr().out.encode("utf-8")  # what a terminal does with it
