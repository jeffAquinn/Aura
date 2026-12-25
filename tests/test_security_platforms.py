"""docs/security-platforms.toml: every control that differs by platform says what stands for it on
each one (the Windows design, phase W0, T8; Aura's ruling, 2026-12-24).

A proof is a test that exists and runs on the platform it is named for. A limit, "not applicable"
and "blocks" carry their reason, and the controls in each of those three states are listed here by
name, so that none can be added, or quietly change state, without this file changing. What this
can't check is that a test proves what its control says: that is read by a reviewer."""

import ast
import tomllib
from pathlib import Path

import conftest
import pytest

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = tomllib.loads((ROOT / "docs/security-platforms.toml").read_text())
CONTROLS = INVENTORY["controls"]
PLATFORMS = ("macos", "linux")
KINDS = ("proof", "not_applicable", "limit", "blocks")
# What stops the Windows release today.
BLOCKING = {("hold-owner-command", "linux"), ("secrets-store-kept", "linux")}
# What a control doesn't do on a platform, accepted and stated.
LIMITS = {("hold-line-outside-saves", "macos"), ("vault-disk", "macos"), ("secrets-store-pinned", "macos"), ("secrets-store-kept", "macos")}
NOT_APPLICABLE = {("locked-file-copied-unlocked", "linux")}
# Tests that skip themselves on one platform: they prove nothing there and may not be named for it.
SKIPS_ON = {"tests/test_first_seen.py::test_on_the_mac_nothing_is_recorded_and_the_line_is_the_creation_time": "linux",
            "tests/test_personal_data.py::test_a_clone_keeps_its_flags_and_a_locked_file_is_copied_unlocked": "linux"}


def _function(path: Path, qualified: str) -> tuple[ast.AST, str] | None:
    """The function `Class.method` or `function` defined in the file, with its source."""
    source = path.read_text()
    body, node = ast.parse(source).body, None
    for part in qualified.split("."):
        node = next((n for n in body if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == part), None)
        if node is None:
            return None
        body = node.body
    return (node, ast.get_source_segment(source, node) or "") if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else None


# The table's conditions that every Mac the gate runs on meets. The others (Ollama, a sign-in, how Aura
# was installed) can be missing on a Mac as well as on Linux.
MAC_HAS = {"the Mac's creation time", "a disk that ignores letter case", "the Mac's ship gate", "a git checkout", "the Mac's voices"}


def _skipped_by_the_table(proof: str, platform: str) -> bool:
    """Whether tests/conftest.py's table can skip this test, or any variant of it, on the platform. A
    proof is written without parameters, so an entry for one variant ("test[*ending]") counts for it:
    a test partly skipped doesn't prove its control (code review, 2026-12-25)."""
    for entry, where in conftest.MACHINE_TESTS.items():
        names = proof.startswith(entry[:-1]) if entry.endswith("::*") else entry.partition("[")[0] == proof
        if names and (platform == "linux" or where not in MAC_HAS):
            return True
    return False


def test_a_proof_the_table_skips_is_seen_whole_file_one_variant_or_either_platform():
    assert MAC_HAS <= set(conftest.ONLY_WHERE) and set(conftest.MACHINE_TESTS.values()) <= set(conftest.ONLY_WHERE)
    variant = "tests/test_chats.py::test_a_saved_chat_read_as_a_vault_file_brings_its_private_mark"
    assert any(entry.startswith(variant + "[") for entry in conftest.MACHINE_TESTS)  # named in the table by one variant only
    assert _skipped_by_the_table(variant, "linux") and not _skipped_by_the_table(variant, "macos")
    assert _skipped_by_the_table("tests/test_push_gate.py::test_anything_in_that_file", "linux")
    ollama = "tests/test_models_tool.py::test_the_models_window_and_list_models_share_one_local_state"
    assert _skipped_by_the_table(ollama, "macos") and _skipped_by_the_table(ollama, "linux")
    assert not _skipped_by_the_table("tests/test_first_seen.py::test_an_edit_today_doesnt_move_the_line", "linux")


def _proofs(said) -> list[str]:
    return [said] if isinstance(said, str) else list(said)


def _states(kind: str) -> set[tuple[str, str]]:
    return {(name, platform) for name, control in CONTROLS.items() for platform in PLATFORMS if kind in control[platform]}


@pytest.mark.parametrize("name", sorted(CONTROLS))
def test_each_control_says_one_thing_for_each_platform(name):
    control = CONTROLS[name]
    assert len(control.get("what", "")) > 20, name
    assert set(control) == {"what", *PLATFORMS}, name
    for platform in PLATFORMS:
        entry = control[platform]
        assert len(entry) == 1 and next(iter(entry)) in KINDS, (name, platform)
        kind, said = next(iter(entry.items()))
        if kind != "proof":
            assert isinstance(said, str) and len(said) > 60, f"{name} on {platform}: {kind} needs its reason"
            continue
        assert _proofs(said), (name, platform)
        for proof in _proofs(said):
            file, _, test = proof.partition("::")
            assert file.startswith("tests/test_") and file.endswith(".py") and test.startswith("test_"), f"{proof} isn't a test"
            found = _function(ROOT / file, test) if (ROOT / file).is_file() else None
            assert found is not None, f"{name} on {platform}: no such test as {proof}"
            node, source = found
            skips = ("pytest.skip(" in source or any("skip" in ast.unparse(d) for d in node.decorator_list)
                     or "pytestmark" in (ROOT / file).read_text())  # a mark on the whole file counts too
            assert skips == (proof in SKIPS_ON), f"{proof}: say in SKIPS_ON which platform it skips on, or take it off"
            assert SKIPS_ON.get(proof) != platform, f"{proof} skips itself on {platform}: it proves nothing there"
            # Nor may it be skipped from outside: every entry of tests/conftest.py's table is something the
            # Linux run doesn't have (Aura's review, 2026-12-25: two controls were skipped there unseen).
            assert not _skipped_by_the_table(proof, platform), (
                f"{proof} is in MACHINE_TESTS, so all or part of it doesn't run on {platform} and it proves nothing there")


def test_the_controls_that_block_have_a_limit_or_nothing_to_prove_are_exactly_these():
    assert _states("blocks") == BLOCKING
    assert _states("limit") == LIMITS
    assert _states("not_applicable") == NOT_APPLICABLE
    assert all(platform == "linux" for _, platform in BLOCKING)  # the Mac ships today: nothing blocks it


def test_the_controls_built_in_phase_w0_are_all_here():
    assert set(CONTROLS) == {"hold-line", "hold-line-outside-saves", "hold-owner-command", "vault-disk", "secrets-store-pinned",
                             "secrets-store-kept", "rename-never-replaces", "cleanup-only-unused", "locked-file-copied-unlocked",
                             "package-file-chosen-for-this-machine", "removal-is-recoverable",
                             "skill-names-that-differ-only-by-case", "skill-folders-out-of-a-developers-copy"}


def test_the_writers_unknown_on_linux_are_real_and_dont_pass_the_recording_step():
    unknown = INVENTORY["unknown_on_linux"]
    assert len(unknown["reason"]) > 60 and len(unknown["writers"]) == len(set(unknown["writers"])) >= 16
    for writer in unknown["writers"]:
        file, _, qualified = writer.partition(":")
        found = _function(ROOT / "src/aura" / file, qualified)
        assert found is not None, f"{writer}: no such function"
        assert "keep_birth_time" not in found[1] and "fresh_copy" not in found[1], f"{writer} records after all: take it off the list"
    # The commands that never install the record: still true of each (holds.install is the Toolbox's).
    for command in unknown["commands"]:
        module = command.removeprefix("python -m aura.")
        path = ROOT / "src/aura" / module / "__main__.py"
        source = (path if path.is_file() else ROOT / "src/aura" / f"{module}.py").read_text()
        assert "holds.install" not in source and "install_first_seen" not in source and "Toolbox" not in source, f"{command} installs the record now: take it off the list"


def test_the_limits_and_the_pc_proofs_say_what_they_are():
    assert set(INVENTORY["limits"]) == {"first-seen-growth", "first-seen-key", "approved-modules", "memory-store", "scripts", "temp-cleanup", "memory-reading",
                                        "removed-files-wording", "removed-files-odd-names", "removed-files-no-vault"}
    assert set(INVENTORY["prove_on_the_pc"]) == {"suite", "machine", "creation-time", "device-number", "loopback", "token", "lifetime", "outside-writers", "containers"}
    for said in (*INVENTORY["limits"].values(), *INVENTORY["prove_on_the_pc"].values()):
        assert len(said) > 40
    assert set(INVENTORY) == {"controls", "unknown_on_linux", "limits", "prove_on_the_pc"}
