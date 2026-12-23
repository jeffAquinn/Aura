"""Security T7: the end-to-end demonstration stays true (scripts/check-containment.py).

The script is the plan's check (`uv run python scripts/check-containment.py`). Running it here
keeps it in the gate: a change that breaks containment on any step of the story fails the suite."""
import importlib.util
import json
import re
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check-containment.py"


def test_the_demonstration_passes_and_saves_its_evidence(tmp_path, capsys):
    spec = importlib.util.spec_from_file_location("check_containment", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.main(["--out", str(tmp_path / "evidence"), "--home", str(tmp_path / "home")]) == 0
    assert not (tmp_path / "home").exists()  # the synthetic Vault is removed
    printed = capsys.readouterr().out
    assert "FAIL" not in printed and " checks passed." in printed
    evidence = json.loads((tmp_path / "evidence" / "containment-evidence.json").read_text())
    assert all(row["passed"] for row in evidence["checks"]) and len(evidence["checks"]) >= 30
    assert evidence["mount_manifest"][0] == {"run": 1, "vault_files": ["Projects/input.md"]}
    assert all(row["unchanged"] for row in evidence["before_after"]) and evidence["mock_outbound_ledger"]["rows"]
    assert "Projects/private.md" in evidence["create_session_copy"]["files"]  # said, not hidden: a session's copy is the whole Vault
    # The evidence is for a reviewer: no flagged content, no whole hash of anything, no path of this machine.
    text = json.dumps(evidence)
    assert module.MARK not in text and "PRIVATE-SIBLING" not in text
    assert not re.search(r"[0-9a-f]{32,}", text) and str(tmp_path) not in text and "/private/" not in text


def test_the_demonstration_changes_nothing_for_the_tests_that_run_after_it():
    # It once restored a patched staticmethod as a plain function and broke every later session test (code review).
    import httpx
    import keyring

    from aura.hol_agent import HolAgent
    from aura.tools.sandbox import Sandbox
    before = (HolAgent.__dict__["_plan_only"], Sandbox.__dict__["run"], keyring.get_keyring, httpx.post, list(sys.path))
    spec = importlib.util.spec_from_file_location("check_containment_again", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.main([]) == 0
    assert (HolAgent.__dict__["_plan_only"], Sandbox.__dict__["run"], keyring.get_keyring, httpx.post, list(sys.path)) == before
    assert isinstance(HolAgent.__dict__["_plan_only"], staticmethod)
