"""scripts/pc-proofs.sh and docs/windows-pc-setup.md: the proofs made on the PC (the Windows design).

The script runs inside a WSL2 distro, which no test here has. These hold the parts that can be held
without one: it parses, every log the guide promises is one the script writes, every proof the
inventory says can only be shown on the PC is in the guide, and it keeps to scratch folders."""

import re
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (ROOT / "scripts/pc-proofs.sh").read_text()
GUIDE = (ROOT / "docs/windows-pc-setup.md").read_text()


def test_the_script_parses():
    assert subprocess.run(["bash", "-n", str(ROOT / "scripts/pc-proofs.sh")], capture_output=True, text=True, check=False).returncode == 0
    assert (ROOT / "scripts/pc-proofs.sh").stat().st_mode & 0o111


def test_every_log_the_guide_names_is_one_the_script_writes():
    written = set(re.findall(r"^check ([a-z-]+) ", SCRIPT, re.MULTILINE))
    table = GUIDE[GUIDE.index("## 4. What the script proves"):GUIDE.index("## 5.")]
    named = {name for row in table.splitlines() if row.startswith("| `") for name in re.findall(r"`([a-z-]+)`", row.split("|")[1])}
    assert named == written and len(written) >= 9


def test_the_guide_covers_everything_that_can_only_be_shown_on_the_pc():
    inventory = tomllib.loads((ROOT / "docs/security-platforms.toml").read_text())["prove_on_the_pc"]
    said = {"suite": "`suite`", "machine": "`machine`", "creation-time": "`creation-time`", "device-number": "device number across a restart",
            "loopback": "loopback port", "token": "token on standard input", "lifetime": "server's lifetime",
            "outside-writers": "edit from Windows", "containers": "hardened containers"}
    assert set(said) == set(inventory)
    for name, words in said.items():
        assert words in GUIDE, f"the guide doesn't cover {name}"


def test_the_script_keeps_to_scratch_folders_and_the_memory_store():
    assert "AURA_SECRETS_BACKEND=memory" in SCRIPT and 'scratch="$HOME/aura-scratch/' in SCRIPT
    for variable in ("AURA_VAULT_DIR", "AURA_DATA_DIR", "AURA_AUDIT_LOG", "AURA_DEV_DIR"):
        assert f'{variable}="$scratch/' in SCRIPT, variable
    assert "uv run aura-server" not in SCRIPT and "git push" not in SCRIPT and "git commit" not in SCRIPT  # starts nothing, sends nothing


def test_the_scratch_server_script_parses_and_keeps_to_scratch_too():
    path = ROOT / "scripts/pc-server-scratch.sh"
    text = path.read_text()
    assert subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True, check=False).returncode == 0 and path.stat().st_mode & 0o111
    assert "AURA_SECRETS_BACKEND=memory" in text and 'scratch="$HOME/aura-scratch/' in text
    for variable in ("AURA_VAULT_DIR", "AURA_DATA_DIR", "AURA_AUDIT_LOG", "AURA_DEV_DIR"):
        assert f'{variable}="$scratch/' in text, variable
    assert GUIDE.count("scripts/pc-server-scratch.sh") >= 2  # the guide starts the server only through it


def test_the_edit_from_windows_is_proved_on_the_edited_note_itself():
    # Aura's review, 2026-12-25: the guide ran two test files after a Notepad edit, and those make
    # their own files, so the edit never reached them. The step now runs a script on the note itself.
    path = ROOT / "scripts/pc-outside-edit.sh"
    text = path.read_text()
    assert subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True, check=False).returncode == 0 and path.stat().st_mode & 0o111
    assert "AURA_SECRETS_BACKEND=memory" in text and 'scratch="$HOME/aura-scratch/' in text and "set -o pipefail" in text
    for variable in ("AURA_VAULT_DIR", "AURA_DATA_DIR", "AURA_AUDIT_LOG", "AURA_DEV_DIR"):
        assert f'{variable}="$scratch/' in text, variable
    assert "aura-server" not in text and "git push" not in text and "git commit" not in text  # starts nothing, sends nothing
    step = GUIDE[GUIDE.index("5. **An edit from Windows.**"):GUIDE.index("6. **The hardened containers.**")]
    assert "scripts/pc-outside-edit.sh before" in step and "scripts/pc-outside-edit.sh after" in step and "outside-edit.log" in step
    assert "pytest" not in step  # no test file stands in for the edited note


def test_the_edit_script_passes_for_both_ways_an_editor_saves_and_fails_for_a_line_drawn_late(tmp_path):
    # The script's own Python, run for real on temporary folders (not through the script: `uv run` in
    # a test would point this checkout's environment somewhere else). An edit in place, a save by
    # replacing, a note left as it was, and a record made to say the note began later than it did.
    import json
    import os
    import sys
    text = (ROOT / "scripts/pc-outside-edit.sh").read_text()
    code = text[text.index("<<'PY'"):].split("\n", 1)[1].rsplit("\nPY\n", 1)[0]
    env = {**os.environ, "AURA_VAULT_DIR": str(tmp_path / "Vault"), "AURA_DATA_DIR": str(tmp_path / "data")}

    def run(step):
        return subprocess.run([sys.executable, "-", step], input=code, env=env, capture_output=True, text=True, check=False)

    note, kept = tmp_path / "Vault" / "Edit me from Windows.md", tmp_path / "data" / "outside-edit.json"
    assert "before` first" in (early := run("after")).stderr and early.returncode != 0  # nothing to compare with yet
    assert run("before").returncode == 0 and note.is_file()
    assert "edit it from Windows" in (left := run("after")).stderr and left.returncode != 0
    note.write_text(note.read_text() + "a line added in place\n")
    assert (said := run("after")).returncode == 0 and "the same file" in said.stdout and "PASS" in said.stdout
    assert run("before").returncode == 0
    (note.parent / "new").write_text("saved by replacing\n")
    os.replace(note.parent / "new", note)
    assert (said := run("after")).returncode == 0 and "another file in its place" in said.stdout and "would start at 0" in said.stdout
    assert run("before").returncode == 0
    note.write_text(note.read_text() + "edited\n")
    was = json.loads(kept.read_text())
    kept.write_text(json.dumps({**was, "first": was["first"] - 10**12}))  # as if the note began a quarter of an hour earlier
    assert (late := run("after")).returncode != 0 and "later than the note began" in late.stderr


def test_every_run_of_the_proofs_starts_from_a_fresh_scratch_folder():
    assert 'scratch="$HOME/aura-scratch/proofs-$commit-$(date' in SCRIPT and "device-number-history.log" in SCRIPT
