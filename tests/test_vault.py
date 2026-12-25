"""Vault whitelist enforcement: the file tools cannot touch anything outside the vault."""

from __future__ import annotations

import os
import re
import threading
import time

import pytest

from aura.audit import AuditLog
from aura.tools.vault import READ_LIMIT, Vault, VaultError, vault_tools


@pytest.fixture
def env(tmp_path):
    """A vault, plus a 'secret' file just outside it that must stay unreachable."""
    root = tmp_path / "vault"
    root.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("TOP SECRET")
    audit = AuditLog(tmp_path / "audit.jsonl")
    vault = Vault(root, audit)
    tools = {t.name: t for t in vault_tools(vault)}
    return vault, tools, root, outside, audit


def use(tools, name, **args) -> str:
    return tools[name].invoke(args)


def test_create_write_list_read_delete_round_trip(env):
    vault, tools, root, _, _ = env
    assert use(tools, "create_folder", path="Project Aura") == "Created folder 'Project Aura/'."
    assert use(tools, "write_file", path="Project Aura/plan.md", content="# Plan\n") == (
        "Created 'Project Aura/plan.md' (7 B)."
    )
    assert "plan.md  (7 B)" in use(tools, "list_vault", path="Project Aura")
    assert use(tools, "read_file", path="Project Aura/plan.md") == "# Plan\n"
    assert use(tools, "delete_path", path="Project Aura/plan.md") == "Deleted file 'Project Aura/plan.md'."
    assert use(tools, "delete_path", path="Project Aura") == "Deleted folder 'Project Aura/'."
    assert list(root.iterdir()) == []


ESCAPES = [
    "../secret.txt",
    "notes/../../secret.txt",
    "~/secret.txt",
    "/etc/hosts",
    "/private/etc/hosts",
    "bad\x00name",
]


@pytest.mark.parametrize("path", ESCAPES)
@pytest.mark.parametrize("tool", ["read_file", "list_vault", "write_file", "create_folder", "delete_path"])
def test_paths_outside_the_vault_are_blocked_for_every_tool(env, tool, path):
    vault, tools, root, outside, audit = env
    args = {"path": path, "content": "pwned"} if tool == "write_file" else {"path": path}

    result = use(tools, tool, **args)

    assert result.startswith("Blocked:"), result
    assert outside.read_text() == "TOP SECRET"
    assert audit.entries()[-1]["event"] == "path_blocked"


def test_absolute_path_to_the_real_outside_file_is_blocked(env):
    vault, tools, root, outside, _ = env
    assert use(tools, "read_file", path=str(outside)).startswith("Blocked:")
    assert use(tools, "delete_path", path=str(outside)).startswith("Blocked:")
    assert outside.exists()


def test_absolute_path_inside_the_vault_is_allowed(env):
    vault, tools, root, _, _ = env
    (root / "a.txt").write_text("hi")
    assert use(tools, "read_file", path=str(root / "a.txt")) == "hi"


def test_symlink_pointing_outside_cannot_be_followed(env):
    vault, tools, root, outside, _ = env
    (root / "link.txt").symlink_to(outside)
    (root / "linkdir").symlink_to(outside.parent)

    assert use(tools, "read_file", path="link.txt").startswith("Blocked:")
    assert use(tools, "write_file", path="link.txt", content="x", overwrite=True).startswith("Blocked:")
    assert use(tools, "list_vault", path="linkdir").startswith("Blocked:")
    assert use(tools, "write_file", path="linkdir/new.txt", content="x").startswith("Blocked:")
    assert use(tools, "create_folder", path="linkdir/sub").startswith("Blocked:")
    assert outside.read_text() == "TOP SECRET"
    assert not (outside.parent / "new.txt").exists()


def test_deleting_a_symlink_removes_only_the_link(env):
    vault, tools, root, outside, _ = env
    (root / "link.txt").symlink_to(outside)

    assert use(tools, "delete_path", path="link.txt") == "Deleted link 'link.txt'."
    assert not (root / "link.txt").is_symlink()
    assert outside.read_text() == "TOP SECRET"  # the target outside the vault is untouched


@pytest.mark.parametrize("path", [".", "", "notes/..", "VAULT"])
def test_the_vault_itself_cannot_be_deleted(env, path):
    vault, tools, root, _, _ = env
    (root / "notes").mkdir()
    path = str(root) if path == "VAULT" else path
    assert use(tools, "delete_path", path=path) == "Blocked: Refusing to delete the vault itself."
    assert root.is_dir()


def test_delete_is_never_recursive(env):
    vault, tools, root, _, _ = env
    (root / "full").mkdir()
    (root / "full" / "keep.txt").write_text("x")

    assert "not empty" in use(tools, "delete_path", path="full")
    assert (root / "full" / "keep.txt").exists()


def test_overwrite_requires_the_flag(env):
    vault, tools, root, _, _ = env
    (root / "a.txt").write_text("original")

    assert "already exists" in use(tools, "write_file", path="a.txt", content="new")
    assert (root / "a.txt").read_text() == "original"
    assert use(tools, "write_file", path="a.txt", content="new", overwrite=True).startswith("Replaced")
    assert (root / "a.txt").read_text() == "new"


def test_approved_overwrite_rejects_a_file_changed_after_its_card(env):
    vault, tools, root, _, _ = env
    target = root / "a.txt"
    target.write_text("approved version")
    args = {"path": "a.txt", "content": "Aura's replacement", "overwrite": True}

    vault.describe_change("write_file", args)
    target.write_text("external edit")

    result = use(tools, "write_file", **args)
    assert result.startswith("Blocked: The file changed after approval")
    assert target.read_text() == "external edit"


def test_two_approved_overwrites_allow_only_the_first_version(env):
    vault, tools, root, _, _ = env
    target = root / "a.txt"
    target.write_text("original")
    first = {"path": "a.txt", "content": "first", "overwrite": True}
    second = {"path": "a.txt", "content": "second", "overwrite": True}
    vault.describe_change("write_file", first)
    vault.describe_change("write_file", second)

    assert use(tools, "write_file", **first).startswith("Replaced")
    assert use(tools, "write_file", **second).startswith("Blocked: The file changed after approval")
    assert target.read_text() == "first"


def test_concurrent_approved_overwrites_allow_only_one_writer(env):
    vault, tools, root, _, _ = env
    target = root / "a.txt"
    target.write_text("original")
    first = {"path": "a.txt", "content": "first", "overwrite": True}
    second = {"path": "a.txt", "content": "second", "overwrite": True}
    vault.describe_change("write_file", first)
    vault.describe_change("write_file", second)
    barrier = threading.Barrier(3)
    results: list[str] = []

    def attempt(args):
        barrier.wait()
        results.append(use(tools, "write_file", **args))

    writers = [threading.Thread(target=attempt, args=(args,)) for args in (first, second)]
    for writer in writers:
        writer.start()
    barrier.wait()
    for writer in writers:
        writer.join()

    assert sum(result.startswith("Replaced") for result in results) == 1
    assert sum(result.startswith("Blocked: The file changed after approval") for result in results) == 1
    assert target.read_text() in {"first", "second"}


def test_failed_atomic_overwrite_keeps_original_and_cleans_temporary_file(env, monkeypatch):
    _, tools, root, _, _ = env
    target = root / "a.txt"
    target.write_text("original")

    def fail_replace(source, destination):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(os, "replace", fail_replace)
    result = use(tools, "write_file", path="a.txt", content="replacement", overwrite=True)

    assert result.startswith("Error: simulated replace failure")
    assert target.read_text() == "original"
    assert list(root.glob(".a.txt.*.tmp")) == []


def test_read_truncates_long_files_and_refuses_binary(env):
    vault, tools, root, _, _ = env
    (root / "long.txt").write_text("x" * (READ_LIMIT + 50))
    (root / "img.bin").write_bytes(b"\x89PNG\x00\x00binary")

    long = use(tools, "read_file", path="long.txt")
    assert long.startswith("x" * READ_LIMIT) and "The rest: read_file(" in long
    assert "binary file" in use(tools, "read_file", path="img.bin")


def test_search_knowledge_returns_bounded_local_text_sources_only(env):
    vault, tools, root, outside, _ = env
    library = root / "Knowledge"
    library.mkdir()
    (library / "release.md").write_text("# Release\nAura uses an atomic write guard for safe overwrites.")
    (library / "ignore.csv").write_text("atomic,write,guard")
    (library / "outside.md").symlink_to(outside)

    result = use(tools, "search_knowledge", query="atomic write")

    assert "Knowledge/release.md" in result
    assert "[Source: Knowledge/release.md]" in result
    assert "safe overwrites" in result
    assert "TOP SECRET" not in result and "ignore.csv" not in result


def test_search_knowledge_ranks_a_file_named_for_the_query_first(env):
    _, tools, root, _, _ = env
    (root / "Knowledge").mkdir()
    (root / "Knowledge/oceans.md").write_text("Tides, tides and more tides: the oceans rise and fall.")
    (root / "Knowledge/tides.md").write_text("# Notes\nThe Moon pulls the sea; tides follow.")

    result = use(tools, "search_knowledge", query="tides")

    assert result.index("[Source: Knowledge/tides.md]") < result.index("[Source: Knowledge/oceans.md]")


def test_search_knowledge_name_boost_matches_whole_words(env):
    _, tools, root, _, _ = env
    (root / "Knowledge").mkdir()
    (root / "Knowledge/plan-notes.md").write_text("an orbit")
    (root / "Knowledge/sky.md").write_text("orbit orbit orbit")

    result = use(tools, "search_knowledge", query="an orbit")

    assert result.index("Knowledge/sky.md") < result.index("Knowledge/plan-notes.md")  # "an" isn't a word of "plan"


def test_search_knowledge_reports_no_match_or_library(env):
    _, tools, root, _, _ = env
    assert "has not been created" in use(tools, "search_knowledge", query="anything")
    (root / "Knowledge").mkdir()
    assert "No Knowledge sources matched" in use(tools, "search_knowledge", query="anything")
    assert "[Source:" not in use(tools, "search_knowledge", query="anything")


def test_writes_and_deletes_are_audited(env):
    vault, tools, root, _, audit = env
    use(tools, "write_file", path="a.txt", content="hi")
    use(tools, "delete_path", path="a.txt")
    assert [(e["event"], e["path"]) for e in audit.entries()] == [
        ("file_written", "a.txt"),
        ("deleted", "a.txt"),
    ]


def test_project_copy_is_one_way_and_cannot_carry_git_or_links(env):
    vault, _, root, outside, audit = env
    source = root.parent / "Aura"
    (source / "src" / "aura").mkdir(parents=True)
    (source / "src" / "aura" / "main.py").write_text("version = 1\n")
    (source / ".git").mkdir()
    (source / ".git" / "config").write_text("[remote]\n")
    (source / "outside-link").symlink_to(outside)

    seeded = vault.seed_project_copy(source)

    assert seeded and seeded.copied
    copy = root / "Aura"
    assert (copy / "src" / "aura" / "main.py").read_text() == "version = 1\n"
    assert not (copy / ".git").exists()
    assert not (copy / "outside-link").exists()
    assert "Orient." in (copy / "AURA_ENGINEERING.md").read_text()
    assert "## Change design" in (copy / "CODING_STANDARDS.md").read_text()
    assert (copy / "docs" / "adr" / "README.md").is_file()
    (copy / "src" / "aura" / "main.py").write_text("version = 2\n")
    assert (source / "src" / "aura" / "main.py").read_text() == "version = 1\n"
    (copy / "GLOSSARY.md").write_text("# My vocabulary\n")
    again = vault.seed_project_copy(source)
    assert again and again.path == copy and not again.copied
    assert (copy / "GLOSSARY.md").read_text() == "# My vocabulary\n"  # docs are never overwritten
    assert audit.entries()[-1]["event"] == "project_sandbox_seeded"


def test_missing_legacy_skills_are_copied_to_the_vault_registry_without_overwriting(env):
    vault, _, root, _, audit = env
    source = root.parent / "Aura"
    legacy = source / "skills"
    legacy.mkdir(parents=True)
    (legacy / "from_root").mkdir()
    (legacy / "from_root" / "skill.py").write_text("root version\n")
    (root / "Aura" / "skills").mkdir(parents=True)
    (root / "Aura" / "skills" / "already_local").mkdir()
    (root / "Aura" / "skills" / "already_local" / "skill.py").write_text("vault version\n")
    (legacy / "already_local").mkdir()
    (legacy / "already_local" / "skill.py").write_text("root version\n")

    from conftest import content_hash
    approved = {name: content_hash(legacy / name) for name in ("from_root", "already_local")}
    migrated = vault.migrate_skill_registry(source, approved)

    assert migrated == ["from_root"]
    assert (root / "Aura" / "skills" / "from_root" / "skill.py").read_text() == "root version\n"
    assert (root / "Aura" / "skills" / "already_local" / "skill.py").read_text() == "vault version\n"
    assert audit.entries()[-1]["event"] == "skill_registry_migrated"


def test_only_the_exact_content_the_user_approved_migrates(env):  # the user, 2026-12-16
    vault, _, root, _, _ = env
    source = root.parent / "Aura"
    legacy = source / "skills"
    from conftest import content_hash
    for name in ("approved", "pending", "changed", "undated"):
        (legacy / name).mkdir(parents=True, exist_ok=True)
        (legacy / name / "skill.py").write_text(name)

    approved = {"approved": content_hash(legacy / "approved"), "changed": content_hash(legacy / "changed"), "undated": None}
    (legacy / "changed" / "skill.py").write_text("edited since the approval")
    migrated = vault.migrate_skill_registry(source, approved)

    assert migrated == ["approved"]
    assert (root / "Aura" / "skills" / "approved").is_dir()
    assert sorted(p.name for p in (root / "Aura" / "skills").iterdir()) == ["approved"]  # no staging copy left either


def test_nothing_migrates_through_a_linked_project_folder(env, tmp_path):  # Aura's review of the entry rule
    from conftest import content_hash
    vault, _, root, _, _ = env
    source = root.parent / "Aura"
    (source / "skills" / "approved").mkdir(parents=True)
    (source / "skills" / "approved" / "skill.py").write_text("x")
    (tmp_path / "elsewhere").mkdir()
    (root / "Aura").symlink_to(tmp_path / "elsewhere")
    assert vault.migrate_skill_registry(source, {"approved": content_hash(source / "skills" / "approved")}) == []
    assert list((tmp_path / "elsewhere").iterdir()) == []


def test_content_whose_digest_others_could_share_never_migrates(env):  # Aura's review of the entry rule
    from conftest import content_hash
    vault, _, root, _, _ = env
    source = root.parent / "Aura"
    for name, files in (("one", {"a": b"1\0b\x002"}), ("two", {"a": b"1", "b": b"2"})):
        (source / "skills" / name).mkdir(parents=True)
        for file, data in files.items():
            (source / "skills" / name / file).write_bytes(data)
    digest = content_hash(source / "skills" / "two")
    assert content_hash(source / "skills" / "one") == digest  # different files, one digest
    assert vault.migrate_skill_registry(source, {"one": digest, "two": digest}) == ["two"]
    assert vault.migrate_skill_registry(source, {"two": None}) == []  # an approval that can't say which of them it was


# ── approval prompt text: honest about what will happen ────────────────────────────────────


def test_approval_descriptions(env):
    vault, tools, root, outside, _ = env
    (root / "old.txt").write_text("12345")
    d = vault.describe_change

    assert d("create_folder", {"path": "Project Aura"}) == "create folder 'Project Aura/'"
    assert d("delete_path", {"path": "old.txt"}) == "delete file 'old.txt' (5 B)"
    assert d("write_file", {"path": "new.md", "content": "a\nb"}) == (
        "create file 'new.md' (3 B):\n    │ a\n    │ b"
    )
    assert d("write_file", {"path": "old.txt", "content": "x", "overwrite": True}) == (
        "overwrite 'old.txt' (5 B → 1 B):\n    │ x"
    )
    assert "will be refused" in d("write_file", {"path": "old.txt", "content": "x"})
    assert "will be blocked" in d("delete_path", {"path": "../secret.txt"})


def test_a_long_file_is_read_in_parts_each_saying_how_to_read_the_next(tmp_path):
    # 2026-11-27: a 16k-character spec came back cut at 12k with no way on, and Aura asked for the
    # same part three times until its loop guard stopped it.
    from aura.audit import AuditLog
    from aura.tools.vault import READ_LIMIT, Vault

    vault = Vault(tmp_path / "v", AuditLog(tmp_path / "a.jsonl"))
    vault.ensure_exists()
    text = "".join(f"{i:05d}\n" for i in range(5000))  # 30,000 characters
    (vault.root / "spec.md").write_text(text)
    first = vault.read("spec.md")
    assert first.startswith(text[:READ_LIMIT]) and f"read_file(path='spec.md', offset={READ_LIMIT})" in first
    second = vault.read("spec.md", READ_LIMIT)
    assert second.startswith(text[READ_LIMIT:]) and "the end of the file" in second
    assert "past its end" in vault.read("spec.md", 99_999)
    (vault.root / "short.md").write_text("short")
    assert vault.read("short.md") == "short"  # a short file: no note


def test_search_vault_finds_lines_across_the_vault_like_grep(tmp_path):
    from aura.audit import AuditLog
    from aura.tools.vault import Vault

    vault = Vault(tmp_path / "v", AuditLog(tmp_path / "a.jsonl"))
    vault.ensure_exists()
    root = vault.root
    (root / "Aura/docs/specs").mkdir(parents=True)
    (root / "Aura/docs/specs/models-window.md").write_text("# Plan\nThe Models window opens from the menu.\n")
    (root / "Notes.md").write_text("Buy milk\nmodels are fun\n")
    (root / "Aura/app/.build").mkdir(parents=True)
    (root / "Aura/app/.build/x.md").write_text("Models window in build output\n")
    (root / "pic.png").write_bytes(b"\x89PNG\x00Models window")

    out = vault.search("models window")
    assert "Aura/docs/specs/models-window.md" in out and "2: The Models window opens from the menu." in out
    assert ".build" not in out and "pic.png" not in out
    assert out.index("models-window.md · name, phrase") < out.index("Notes.md · 1 of 2 words")  # the full match first
    fun = vault.search("fun models")  # every word, any order, when the phrase isn't there
    assert "Notes.md" in fun and "2: models are fun" in fun
    assert "contains 'nothing here'" in vault.search("nothing here")
    assert "Notes.md" not in vault.search("models", folder="Aura")  # only the folder asked for


def _search_vault(tmp_path):
    from aura.audit import AuditLog
    from aura.tools.vault import Vault

    vault = Vault(tmp_path / "v", AuditLog(tmp_path / "a.jsonl"))
    vault.ensure_exists()
    return vault, vault.root


def test_search_vault_finds_every_word_anywhere_in_a_file_or_its_name(tmp_path):
    vault, root = _search_vault(tmp_path)
    (root / "Knowledge").mkdir()
    (root / "Knowledge/tides.md").write_text("# Tides\nThe Moon pulls the sea.\n\nSee oceanography texts.\n")
    (root / "Other.md").write_text("tides\n")  # only one of the words

    out = vault.search("tides oceanography")  # the words are on different lines, one is in the name

    assert out.index("Knowledge/tides.md · name, all words") < out.index("Other.md · 1 of 2 words")


def test_search_vault_ranks_files_and_labels_how_each_matched(tmp_path):
    vault, root = _search_vault(tmp_path)
    (root / "a-log.md").write_text("moon\n" * 3)
    (root / "b.md").write_text("one moon line\n")
    (root / "moon.md").write_text("# Moon notes\nNothing else here.\n")

    out = vault.search("moon")
    first, second, third = (out.index(p) for p in ("moon.md ·", "a-log.md ·", "b.md ·"))
    assert first < second < third  # the name first, then more hits
    assert "moon.md · name, phrase · 1 hit · # Moon notes" in out
    assert "a-log.md · phrase · 3 hits" in out


def test_search_vault_shows_a_short_top_file_in_full_and_context_for_a_long_one(tmp_path):
    vault, root = _search_vault(tmp_path)
    (root / "short.md").write_text("# Short\nalpha\ngamma target\ndelta\n")
    long_lines = [f"line {n}" for n in range(1, 400)]
    long_lines[199] = "the target is here"
    (root / "long.md").write_text("# Long\n" + "\n".join(long_lines) + "\n")

    blocks = {block.split(" · ")[0]: block for block in vault.search("target").split("\n\n")[1:]}
    short, long = blocks["short.md"], blocks["long.md"]
    assert "shown in full" in short and "1- # Short" in short and "3: gamma target" in short
    assert "shown in full" not in long
    assert "200- line 199" in long and "201: the target is here" in long and "202- line 201" in long
    assert "line 5" not in long


def test_search_vault_keeps_to_its_line_limit_and_names_the_files_left_out(tmp_path):
    vault, root = _search_vault(tmp_path)
    for n in range(30):
        (root / f"f{n:02}.md").write_text("x\n" * 50 + "needle\n" + "x\n" * 50)

    out = vault.search("needle", limit=10)

    assert sum(bool(re.match(r"  \d+[:-] ", line)) for line in out.splitlines()) <= 10
    assert "more file(s)" in out and "narrow the search" in out


def test_search_vault_says_when_the_line_limit_cut_a_file(tmp_path):
    vault, root = _search_vault(tmp_path)
    (root / "short.md").write_text("".join(f"needle {n}\n" for n in range(40)))  # short, but 40 lines

    short = vault.search("needle", limit=10).split("\n\n")[1]

    assert short.startswith("short.md") and "shown in full" not in short
    assert "30 more line(s) of this file not shown" in short


def test_search_vault_marks_gaps_and_ignores_the_file_extension(tmp_path):
    vault, root = _search_vault(tmp_path)
    (root / "plan.md").write_text("needle\n" + "x\n" * 2_000 + "needle\n")
    (root / "notes.md").write_text("nothing\n")

    out = vault.search("needle")
    assert "  …\n" in out  # two passages, apart
    assert vault.search("md").startswith("No file")  # ".md" is the extension, not a name word
    assert "plan.md" not in vault.search("an")  # a name word matches whole, not as part of "plan"


def test_search_knowledge_base_in_the_workstation_is_searched_with_the_knowledge_library(env):
    """Ticket F8 of sop-md-audit.md: the reference notes under Workstation/knowledge_base were
    outside the one tool that searches reference material."""
    _vault, tools, root, outside, _ = env
    base = root / "Workstation" / "knowledge_base"
    base.mkdir(parents=True)
    (base / "database_design.md").write_text("# Database design\nNormalize to third normal form first.")
    (base / "leak.md").symlink_to(outside)
    (root / "Workstation" / "projects").mkdir()
    (root / "Workstation" / "projects" / "notes.md").write_text("normal form, but this is a project, not reference")

    result = use(tools, "search_knowledge", query="normal form")  # with no Knowledge folder at all

    assert "[Source: Workstation/knowledge_base/database_design.md]" in result
    assert "projects/notes.md" not in result and "TOP SECRET" not in result

    (root / "Knowledge").mkdir()
    (root / "Knowledge" / "forms.md").write_text("A normal form is a shape a schema takes.")
    both = use(tools, "search_knowledge", query="normal form")
    assert "Knowledge/forms.md" in both and "Workstation/knowledge_base/database_design.md" in both
    assert "No Knowledge sources matched" in use(tools, "search_knowledge", query="zebra crossing")


def test_search_knowledge_base_missing_everywhere_says_so(env):
    _, tools, _root, _, _ = env
    assert "has not been created yet" in use(tools, "search_knowledge", query="anything at all")


def test_public_checkout_metadata_is_outside_file_tools(env):
    from aura.tools.vault import VaultError

    vault, _, root, _, _ = env
    repo = root / "aura-synthesis"
    (repo / ".git").mkdir(parents=True)
    config = repo / ".git" / "config"
    config.write_text("managed by git")
    (root / "alias").symlink_to(config)
    for name in ["aura-synthesis/.git/config", "aura-synthesis/.GIT/hooks/pre-push", "alias"]:
        with pytest.raises(VaultError, match="Git metadata"):
            vault.writable(name)
    assert vault.resolve("aura-synthesis/recipes") == repo / "recipes"
    assert config.read_text() == "managed by git"


@pytest.mark.parametrize("folder", ["Aura/skills", "aura/SKILLS", "Skills Inbox", "skills inbox", "Audit_Staging", "Audit_Temp",
                                    "Workstation/Agents", "workstation/agent inbox", "Workstation/Retired Agents"])
def test_no_tool_puts_anything_where_skills_live_wait_or_are_audited(env, folder):  # the user, 2026-12-16
    vault, tools, root, _, _ = env
    for real in ("Aura/skills", "Skills Inbox", "Audit_Staging", "Audit_Temp", "Workstation/Agents", "Workstation/Agent Inbox",
                 "Workstation/Retired Agents"):
        (root / real).mkdir(parents=True)
    (root / "Skills Inbox" / "waiting").mkdir()
    (root / "notes").mkdir()
    (root / "notes" / "way_in").symlink_to(root / folder)
    before = sorted(root.rglob("*"))
    for path in (f"{folder}/new/skill.py", f"notes/../{folder}/new/skill.py", "notes/way_in/skill.py"):
        assert "Workshop" in use(tools, "write_file", path=path, content="x"), path
        assert "Workshop" in use(tools, "create_folder", path=path), path
        with pytest.raises(VaultError):
            vault.write_atomic(path, "x")
    assert "Workshop" in use(tools, "delete_path", path="Skills Inbox/waiting")
    assert sorted(root.rglob("*")) == before
    assert "Workshop" not in use(tools, "write_file", path="Aura/skills.md", content="a note beside it")  # only the folder


def test_the_live_skills_are_guarded_whatever_the_project_is_called(tmp_path):  # code review
    vault = Vault(tmp_path / "vault", AuditLog(tmp_path / "audit.jsonl"), project="aura-dev")
    vault.root.mkdir()
    for path in ("aura-dev/skills/x/skill.py", "Aura/skills/x/skill.py"):
        with pytest.raises(VaultError, match="Workshop"):
            vault.write(path, "x")
    vault.write("aura-dev/notes.md", "x")


def test_a_copy_that_isnt_what_was_approved_is_named_in_the_log(env):  # code review
    vault, _, root, _, audit = env
    (root.parent / "Aura" / "skills" / "edited").mkdir(parents=True)
    (root.parent / "Aura" / "skills" / "edited" / "skill.py").write_text("x")
    assert vault.migrate_skill_registry(root.parent / "Aura", {"edited": "0" * 64}) == []
    assert audit.entries()[-1]["event"] == "skill_registry_mismatch" and audit.entries()[-1]["skills"] == ["edited"]


def test_an_earlier_change_to_a_skill_can_be_read_and_only_the_workshop_changes_it(env, tmp_path):  # code review
    from aura import changes
    vault, _, root, _, audit = env
    vault.changes = changes.ChangeStore(tmp_path / "changes", audit)
    (root / "Skills Inbox" / "foo").mkdir(parents=True)
    (root / "Skills Inbox" / "foo" / "skill.py").write_text("now")
    record = {"id": "c1", "path": "Skills Inbox/foo/skill.py", "before_sha256": None, "after_sha256": None}
    assert changes.describe(vault, record)["current"] == "now"
    with pytest.raises(VaultError, match="Workshop"):
        changes.undo(vault, record)


def test_the_project_copy_brings_no_skills_into_the_vault(env):  # the user's rule, 2026-12-16; security review
    vault, _, root, _, _ = env
    source = root.parent / "Aura"
    for path in ("skills/x/skill.py", "src/skills/kept.py"):
        (source / path).parent.mkdir(parents=True)
        (source / path).write_text("x")
    vault.seed_project_copy(source)
    assert not (root / "Aura" / "skills").exists() and (root / "Aura" / "src" / "skills" / "kept.py").is_file()


def test_no_tool_writes_a_savepoint(env):  # one the user restores later could carry anything in
    vault, _, _, _, _ = env
    with pytest.raises(VaultError, match="Workshop"):
        vault.write(".aura-hol/savepoints/20261216T000000Z-aaaaaaaa/skills/x/skill.py", "x")


def test_tidying_passes_over_the_guarded_folders_and_records_what_it_moved(env, tmp_path):  # code review
    vault, _, root, _, audit = env
    old = time.time() - 30 * 86400
    for path in (".aura-hol/savepoints/a/_scratch/x.txt", "Aura/skills/y/_scratch/z.txt", "_scratch/mine.txt"):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text("x")
        os.utime(root / path, (old, old))
    (root / "Aura" / "skills" / "y" / "__pycache__").mkdir()
    assert [item["path"] for item in vault.find_clutter()] == ["_scratch/mine.txt"]
    (tmp_path / "trash").mkdir(mode=0o700)  # the owner's alone, as the folder for removed things must be
    assert vault.sweep_scratch(trash_dir=tmp_path / "trash") == ["_scratch/mine.txt"]
    assert audit.entries()[-1]["paths"] == ["_scratch/mine.txt"]
    assert vault.sweep_scratch(trash_dir=tmp_path / "trash") == []


def test_no_tool_writes_the_agents_history_in_the_workstation(env):
    vault, _, _, _, _ = env
    with pytest.raises(VaultError, match="Workshop"):
        vault.write("Workstation/Agent_Lifecycle.jsonl", "{}")
    vault.write("Workstation/projects/plan.md", "x")  # the rest of the Workstation stays the user's workspace
