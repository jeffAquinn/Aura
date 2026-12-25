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


def test_every_run_of_the_proofs_starts_from_a_fresh_scratch_folder():
    assert 'scratch="$HOME/aura-scratch/proofs-$commit-$(date' in SCRIPT and "device-number-history.log" in SCRIPT
