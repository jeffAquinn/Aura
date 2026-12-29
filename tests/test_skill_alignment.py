"""Skill alignment (the user's decision, 2026-12-11): a skill's three copies must not drift apart.

Aura's skill as it runs (the live registry), its source in the repository's `skills/` folder, and its
Claude Code port in `.claude/skills/`, which Claude Code and Neo's crew read."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

from aura import skill_alignment as sa
from aura.neo_agents import TEAM_SKILLS

REPO = Path(__file__).resolve().parents[1]
MANIFEST = 'name = "{name}"\nversion = "{version}"\npurpose = "A test skill."\n'
PORT = ("---\nname: {slug}\ndescription: A test port.\n---\n\n# Title\n\n"
        "Claude Code version of Aura's `{name}` skill (v{version}): what it is for.\n")


def _skill(root: Path, name: str, version: str = "1.0.0", code: str = "def run(args):\n    return ''\n") -> Path:
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "skill.toml").write_text(MANIFEST.format(name=name, version=version))
    (folder / "skill.py").write_text(code)
    (folder / "test_skill.py").write_text("def test_it():\n    pass\n")
    return folder


def _port(project: Path, name: str, version: str = "1.0.0", slug: str | None = None, text: str | None = None) -> Path:
    slug = slug or name.replace("_", "-")
    folder = project / ".claude" / "skills" / slug
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(text or PORT.format(slug=slug, name=name, version=version))
    return folder / "SKILL.md"


def test_source_and_live_registry_that_match_have_no_drift(tmp_path):
    for root in (tmp_path / "skills", tmp_path / "live"):
        _skill(root, "to_tickets")
    _skill(tmp_path / "live", "neo_session_protocol")  # the server writes this one itself
    (tmp_path / "skills" / "aura-session-review").mkdir()  # a Claude Code file, not an Aura skill
    assert sa.source_drift(tmp_path / "skills", tmp_path / "live") == []


def test_each_way_the_source_and_the_live_registry_can_differ_is_named(tmp_path):
    source, live = tmp_path / "skills", tmp_path / "live"
    _skill(source, "behind", "1.0.0")
    _skill(live, "behind", "1.1.0")
    _skill(source, "edited", code="def run(args):\n    return 'new'\n")
    _skill(live, "edited")
    _skill(source, "never_deployed")
    _skill(live, "no_source")
    _skill(live, "aura_session_review")  # retired in Step 4e: no longer a built-in without a source
    problems = sa.source_drift(source, live)
    assert "aura_session_review is in the live registry and has no source in the repository's skills/." in problems
    problems.remove("aura_session_review is in the live registry and has no source in the repository's skills/.")
    assert "behind/skill.toml differs from the live registry." in problems
    assert "edited/skill.py differs from the live registry." in problems
    assert "never_deployed is in the repository's skills/ and not in the live registry." in problems
    assert "no_source is in the live registry and has no source in the repository's skills/." in problems
    assert len(problems) == 4


def test_every_file_in_a_skills_folder_is_compared(tmp_path):
    """A shared module's copy (skills-audit-plan.md Step 4a) is part of the skill: drift in it, or a
    file on one side only, is named. Cache folders are left out."""
    source, live = tmp_path / "skills", tmp_path / "live"
    for root in (source, live):
        _skill(root, "spec_review")
        _skill(root, "handoff")
        (root / "spec_review" / "__pycache__").mkdir()
        (root / "spec_review" / "__pycache__" / "skill.pyc").write_bytes(b"x" if root == source else b"y")
    (live / "spec_review" / ".DS_Store").write_bytes(b"finder")  # junk the Workshop's copies skip too
    (source / "handoff" / "stray.pyc").write_bytes(b"x")
    (source / "spec_review" / "difftools.py").write_text("NEW = 1\n")
    (live / "spec_review" / "difftools.py").write_text("OLD = 1\n")
    (source / "handoff" / "difftools.py").write_text("ONLY_HERE = 1\n")
    problems = sa.source_drift(source, live)
    assert problems == ["handoff/difftools.py differs from the live registry.",
                        "spec_review/difftools.py differs from the live registry."]


def test_a_port_names_its_aura_skill_and_the_version_it_was_written_against(tmp_path):
    _skill(tmp_path / "skills", "to_tickets", "1.2.0")
    _port(tmp_path, "to_tickets", "1.2.0")
    assert sa.port_drift(tmp_path, team={"to_tickets"}, unported=set()) == []


def test_a_port_behind_its_skill_fails_until_it_is_checked_again(tmp_path):
    _skill(tmp_path / "skills", "to_tickets", "1.3.0")
    _port(tmp_path, "to_tickets", "1.2.0")
    (problem,) = sa.port_drift(tmp_path, team={"to_tickets"}, unported=set())
    assert "to-tickets" in problem and "v1.2.0" in problem and "v1.3.0" in problem


def test_each_way_a_port_can_be_out_of_line_is_named(tmp_path):
    _skill(tmp_path / "skills", "to_tickets")
    _skill(tmp_path / "skills", "retro")
    _skill(tmp_path / "skills", "handoff")
    _port(tmp_path, "to_tickets", text="---\nname: to-tickets\ndescription: x\n---\n\nNo word of its skill.\n")
    _port(tmp_path, "retro", slug="retrospective")  # the folder isn't the skill's slug
    _port(tmp_path, "gone")  # no such Aura skill
    problems = sa.port_drift(tmp_path, team={"to_tickets", "retro", "handoff", "pdf_text"}, unported={"pdf_text"})
    text = "\n".join(problems)
    assert "to-tickets: doesn't say which Aura skill and version" in text
    assert "retrospective: is the port of `retro`, so its folder must be retro" in text
    assert "gone: Aura has no skill `gone`" in text
    assert "handoff: a team skill with no Claude Code port" in text
    assert "pdf_text" not in text  # listed as left to its generated description


def test_a_port_written_for_a_skill_listed_as_unported_says_to_update_the_list(tmp_path):
    _skill(tmp_path / "skills", "pdf_text")
    _port(tmp_path, "pdf_text")
    (problem,) = sa.port_drift(tmp_path, team={"pdf_text"}, unported={"pdf_text"})
    assert "pdf-text: has a port now; take `pdf_text` out of UNPORTED" in problem


def test_a_linked_port_is_left_to_the_field_notes_gate(tmp_path):
    _skill(tmp_path / "skills", "to_tickets")
    _port(tmp_path, "to_tickets")
    real = tmp_path / "skills" / "aura-session-review"
    real.mkdir()
    (real / "SKILL.md").write_text("---\nname: aura-session-review\n---\n")
    (tmp_path / ".claude" / "skills" / "aura-session-review").symlink_to(real)
    assert sa.port_drift(tmp_path, team={"to_tickets"}, unported=set()) == []


def test_this_repositorys_ports_are_in_line_with_aura_skill_sources():
    assert sa.port_drift(REPO) == []
    assert sa.UNPORTED <= TEAM_SKILLS | sa.STANDALONE and sa.BUILTIN.isdisjoint(TEAM_SKILLS)
    assert sa.UNPORTED & sa.STANDALONE == {"web_browsing"}  # a standalone skill is ported, but for this one, named
    ported = {p.name for p in (REPO / ".claude" / "skills").iterdir() if p.is_dir() and not p.is_symlink()}
    assert sa.STANDALONE.isdisjoint(TEAM_SKILLS)
    sources = {p.parent.name for p in (REPO / "skills").glob("*/skill.toml")}
    assert sources == TEAM_SKILLS | sa.STANDALONE
    assert ported == {name.replace("_", "-") for name in sources - sa.UNPORTED}


def test_a_port_that_isnt_text_is_named_and_a_two_part_version_is_read(tmp_path):
    _skill(tmp_path / "skills", "to_tickets", "1.2")
    _port(tmp_path, "to_tickets", "1.2")
    assert sa.port_drift(tmp_path, team={"to_tickets"}, unported=set()) == []
    (tmp_path / ".claude" / "skills" / "to-tickets" / "SKILL.md").write_bytes(b"\xff\xfe not text")
    assert sa.port_drift(tmp_path, team=set(), unported=set()) == ["to-tickets: its SKILL.md isn't UTF-8 text."]


def test_the_vault_integrity_ports_example_records_what_its_procedure_says():
    """Aura's condition (2026-12-11): the sample command gives each file's SHA-256 and size, and
    stops at the skill's 500 files, as step 2 of the port says."""
    text = (REPO / ".claude" / "skills" / "vault-integrity" / "SKILL.md").read_text(encoding="utf-8")
    command = text.split("```")[1]
    limit = (REPO / "skills" / "vault_integrity" / "skill.py").read_text(encoding="utf-8")
    assert "MAX_FILES = 500" in limit
    assert "shasum -a 256" in command and "wc -c" in command and "head -n 500" in command
    assert "! -name '.*'" in command and "-type f" in command  # no hidden files, links or folders
    # Code review, 2026-12-11: nothing that only macOS has, each file hashed from standard input (a
    # backslash in a name puts a marker before the digest otherwise), and a name with a line break is
    # looked for first, since the lines are one file each only without one.
    assert "stat " not in command and "sha256sum" in command
    assert '< "$f"' in command and '-a 256 "$f"' not in command
    assert command.strip().splitlines()[0].endswith("-name $'*\\n*'")


def test_the_checker_claims_only_the_copies_it_compared(tmp_path, monkeypatch, capsys):
    """Aura's condition (2026-12-11): with no live registry the success line must not name it."""
    spec = importlib.util.spec_from_file_location("check_skill_alignment", REPO / "scripts" / "check-skill-alignment.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    monkeypatch.setattr(script.Settings, "from_env", classmethod(lambda cls: SimpleNamespace(skills_dir=tmp_path / "none")))
    assert script.main() == 0
    out = capsys.readouterr().out
    assert "were not compared" in out and "Skill sources and the Claude Code ports are level." in out
    assert "the live registry and" not in out
    live = tmp_path / "live"
    for folder in (REPO / "skills").iterdir():  # a registry that holds exactly the sources
        if (folder / "skill.toml").is_file():
            for file in sa._files(folder):  # every file, a shared module's copy included
                (live / folder.name / file).parent.mkdir(parents=True, exist_ok=True)
                (live / folder.name / file).write_bytes((folder / file).read_bytes())
    monkeypatch.setattr(script.Settings, "from_env", classmethod(lambda cls: SimpleNamespace(skills_dir=live)))
    assert script.main() == 0
    assert "Skill sources, the live registry and the Claude Code ports are level." in capsys.readouterr().out


def _script():
    spec = importlib.util.spec_from_file_location("check_skill_alignment", REPO / "scripts" / "check-skill-alignment.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    return script


def test_a_port_that_ships_anything_but_markdown_fails_the_check(tmp_path):
    """R13 condition 5: a port is instructions only, so no skill code can reach the host through one."""
    script = _script()
    port = _port(tmp_path, "diff_tool")
    assert script.port_code(tmp_path) == []
    (port.parent / "helper.py").write_text("print('ran')\n")
    (port.parent / "notes").mkdir()
    (port.parent / "notes" / "run.sh").write_text("echo hi\n")
    (port.parent / "notes" / "more.md").write_text("# fine\n")
    assert script.port_code(tmp_path) == ["diff-tool/helper.py ships code: a port holds Markdown only",
                                          "diff-tool/notes/run.sh ships code: a port holds Markdown only"]


def test_a_markdown_named_link_in_a_port_fails_the_check(tmp_path):
    script = _script()
    port = _port(tmp_path, "diff_tool")
    target = tmp_path / "skill.py"
    target.write_text("print('ran')\n")
    (port.parent / "EXTRA.md").symlink_to(target)
    assert script.port_code(tmp_path) == ["diff-tool/EXTRA.md is a link: a port holds Markdown only"]


def test_a_governor_linked_port_is_checked_through_its_link_for_markdown(tmp_path):
    script = _script()
    target = tmp_path / "skills" / "aura-session-review"
    target.mkdir(parents=True)
    (target / "SKILL.md").write_text("# port\n")
    (tmp_path / ".claude" / "skills").mkdir(parents=True)
    (tmp_path / ".claude" / "skills" / "aura-session-review").symlink_to("../../skills/aura-session-review")
    assert script.port_code(tmp_path) == []
    (target / "run.py").write_text("print('ran')\n")
    assert script.port_code(tmp_path) == ["aura-session-review/run.py ships code: a port holds Markdown only"]
    (tmp_path / ".claude" / "skills" / "other").symlink_to("../../skills/aura-session-review")
    assert "other is a link: a port holds Markdown only" in script.port_code(tmp_path)


def test_this_repositorys_ports_hold_markdown_only_and_main_checks_it(tmp_path, monkeypatch):
    script = _script()
    assert script.port_code(REPO) == []
    calls = []
    monkeypatch.setattr(script, "port_code", lambda repo: calls.append(repo) or ["x.py ships code"])
    monkeypatch.setattr(script.Settings, "from_env", classmethod(lambda cls: SimpleNamespace(skills_dir=tmp_path / "none")))
    assert script.main() == 1 and calls == [REPO]


def test_the_release_notes_port_carries_the_rules_its_drafts_depend_on():
    """Aura's condition (2026-12-11): the path refusal, every test-file form and the 200-character
    cap, each read from the skill's source so the two can't part unseen."""
    folder = REPO / "skills" / "release_notes"  # the path refusal lives in the shared difftools.py (Step 4a)
    source = "\n".join((folder / f).read_text(encoding="utf-8") for f in ("skill.py", "difftools.py"))
    port = (REPO / ".claude" / "skills" / "release-notes" / "SKILL.md").read_text(encoding="utf-8")
    assert "unsafe or non-canonical file path" in source and "unsafe or non-canonical path" in port
    assert '(?:tests?|Tests)/' in source and "`test/`, `tests/` or `Tests/`" in port
    assert r"Tests?\.swift$" in source and "`…Test.swift`, `…Tests.swift`" in port
    assert "splitlines()[0][:200]" in source and "200 characters at most" in port


def test_contradiction_bundle_uses_current_resolver():
    skills = Path(__file__).resolve().parents[1] / "skills"
    assert (skills / "resolve_contradictions/resolve_why.py").read_bytes() == (skills / "resolve_why/skill.py").read_bytes()
