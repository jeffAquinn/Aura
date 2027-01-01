"""scripts/check-packet.py: is a packet ready to send to Aura? (retro, 2026-12-31: a fake token in a
test made her copy of the Vault leave a whole diff out, and three Status lines carried guessed times.)"""

from __future__ import annotations

import importlib.util
import os
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("check_packet", ROOT / "scripts/check-packet.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

NOW = datetime(2026, 12, 31, 14, 50)
GOOD = "# A packet\n\nStatus: written 2026-12-31 14:44 MST by Claude Code.\n\nWhat was built.\n"


@pytest.fixture
def vault(tmp_path):
    (tmp_path / "Aura/docs/specs").mkdir(parents=True)
    (tmp_path / "_scratch").mkdir()
    return tmp_path


def both(vault, name="a-review.md", text=GOOD):
    for folder in ("Aura/docs/specs", "_scratch"):
        (vault / folder / name).write_text(text)
    return vault / "Aura/docs/specs" / name, vault / "_scratch" / name


def test_a_packet_in_both_folders_with_a_time_that_has_passed_is_ready(vault):
    specs, scratch = both(vault)
    assert check.problems(specs, NOW, vault) == [] and check.problems(scratch, NOW, vault) == []


def test_a_file_whose_contents_would_be_left_out_of_auras_copy_is_not_ready(vault):
    # What happened on 2026-12-31: one unsplit fake token in a test, inside a 3,000-line diff.
    token = "xoxe.xoxp-" + "1-old-0123456789abcdef"
    diff = vault / "_scratch/a-diff.md"
    diff.write_text(f'# The diff\n\n```diff\n+    secrets.store("slack_tokens", json.dumps({{"access_token": "{token}"}}))\n```\n')
    found = check.problems(diff, NOW, vault)
    assert len(found) == 1 and "contents would be left out of Aura's copy" in found[0]


def test_a_file_whose_name_would_be_left_out_is_not_ready_and_is_said_once(vault):
    named = vault / "_scratch/passport-scan-review.md"
    named.write_text(GOOD)
    found = check.problems(named, NOW, vault)
    assert len(found) == 1 and "its name or its folder would be left out" in found[0]  # not a second time as "contents"


def test_a_file_in_a_folder_auras_copy_leaves_out_is_not_ready(vault):
    # The copier judges the place in the Vault, not the file's name alone (code review, 2026-12-31).
    (vault / "Projects/finance").mkdir(parents=True)
    inside = vault / "Projects/finance/plan-review.md"
    inside.write_text(GOOD)
    assert any("its name or its folder would be left out" in line for line in check.problems(inside, NOW, vault))
    (vault / "Projects/plans").mkdir()
    fine = vault / "Projects/plans/plan-review.md"
    fine.write_text(GOOD)
    assert check.problems(fine, NOW, vault) == []


@pytest.mark.parametrize("status, late", [
    ("Status: written 2026-12-31 14:44 MST.", []),
    ("Status: written 2026-12-31 14:51 MST.", []),  # the same minute, give or take
    ("Status: written 2026-12-31 15:00 MST.", ["2026-12-31 15:00"]),  # as guessed at 14:50
    ("Status: reviewed 2026-12-31 11:55 MST; suite passed at 14:34 MST; next 2027-01-01 09:00.", ["2027-01-01 09:00"]),
    ("Status: reviewed 2026-12-31 11:55 MST; suite passed at 16:34 MST.", ["2026-12-31 16:34"]),  # a later time on the same day
    ("No status line at all, 2099-01-01 10:00", []),
    # The shapes real packets carry (code review, 2026-12-31).
    ("Status: reviewed by Aura on 2026-12-31 (15:30).", ["2026-12-31 15:30"]),
    ("Status: 2026-12-31 (sent 14:42, answered 15:45).", ["2026-12-31 15:45"]),
    ("Status: written 2026-12-31 14:40 MST.\nAura passed it on 2026-12-31\nat 16:37 MST.", ["2026-12-31 16:37"]),
    ("Status: sent 2026-12-30 (23:50), answered 2026-12-31 00:10.", []),
    ("Status: suite ran 26:10 minutes on 2026-12-31; ratio 10:30:15.", []),
])
def test_a_status_time_later_than_now_is_found(status, late):
    assert check.later_than_now(f"# Packet\n\n{status}\n\nBody with 2099-12-31 23:59 in it.\n", NOW) == late


def test_a_guessed_time_makes_the_packet_not_ready(vault):
    specs, _ = both(vault, text=GOOD.replace("14:44", "15:00"))
    assert any("later than now" in line and "run `date`" in line for line in check.problems(specs, NOW, vault))


def test_the_two_copies_must_be_the_same_and_a_specs_file_needs_its_copy(vault):
    specs, scratch = both(vault)
    scratch.write_text(GOOD + "one more line\n")
    assert any("differs from" in line for line in check.problems(specs, NOW, vault))
    assert any("differs from" in line for line in check.problems(scratch, NOW, vault))
    scratch.unlink()
    assert any("has no copy at" in line for line in check.problems(specs, NOW, vault))
    alone = vault / "_scratch/only-a-diff.md"  # a diff lives in _scratch alone, and needs no twin
    alone.write_text("# A diff\n")
    assert check.problems(alone, NOW, vault) == []


def test_a_file_drive_still_holds_is_not_ready_whichever_copy_is_named(vault):
    specs, scratch = both(vault, name="b-review.md")
    os.link(scratch, vault / "_scratch/.drive-upload-of-b-review")
    assert any("Drive still holds a link on it" in line for line in check.problems(scratch, NOW, vault))
    # Named by its specs copy, the held _scratch copy is still found: it is the one Aura reads.
    assert any("Drive still holds a link on its copy at" in line for line in check.problems(specs, NOW, vault))


def test_a_bare_name_given_from_inside_the_folder_is_checked_like_the_full_path(vault, monkeypatch):
    specs, scratch = both(vault)
    scratch.write_text(GOOD + "one more line\n")
    monkeypatch.chdir(specs.parent)
    assert any("differs from" in line for line in check.problems(Path("a-review.md"), NOW, vault))


def test_only_the_vaults_two_folders_have_twins(vault, tmp_path):
    # The repository is a folder named Aura with docs/specs too: a spec there has no copy to look for.
    repo = tmp_path / "code/Aura/docs/specs"
    repo.mkdir(parents=True)
    (repo / "a-spec.md").write_text(GOOD)
    assert check.problems(repo / "a-spec.md", NOW, vault) == []
    other = tmp_path / "elsewhere/_scratch"
    other.mkdir(parents=True)
    (other / "a-review.md").write_text(GOOD)
    both(vault)
    assert check.problems(other / "a-review.md", NOW, vault) == []


def test_a_missing_or_empty_file_is_not_ready_and_no_file_is_a_usage_error(vault, capsys):
    assert check.problems(vault / "_scratch/none.md", NOW, vault) == ["it isn't there"]
    empty = vault / "_scratch/empty.md"
    empty.write_text("  \n")
    assert "it is empty" in check.problems(empty, NOW, vault)
    assert check.main([]) == 2


def test_the_command_reads_the_vault_from_the_settings_and_exits_1_on_a_finding(vault, monkeypatch, capsys):
    monkeypatch.setenv("AURA_VAULT_DIR", str(vault))
    specs, scratch = both(vault)
    assert check.main([str(specs), str(scratch)]) == 0 and "NOT READY" not in capsys.readouterr().out
    scratch.write_text(GOOD + "changed\n")
    assert check.main([str(specs)]) == 1 and "differs from" in capsys.readouterr().out
    assert check.main([str(vault / "_scratch/none.md")]) == 1 and "NOT READY" in capsys.readouterr().out


def test_it_changes_nothing(vault):
    specs, scratch = both(vault)
    before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in (specs, scratch)}
    check.problems(specs, NOW, vault), check.problems(scratch, NOW, vault)
    assert {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in (specs, scratch)} == before
    assert sorted(p.name for p in (vault / "_scratch").iterdir()) == ["a-review.md"]


def test_a_link_is_not_ready_because_auras_copy_never_holds_one(vault):
    # Aura on packet 40, Q4: the check followed the link and judged the real file. Her copier copies no
    # link, so "ready" was printed for a file she would never receive.
    real, _ = both(vault)
    link = vault / "_scratch/link.md"
    link.symlink_to(real)
    assert any("is a link" in line for line in check.problems(link, NOW, vault))


def test_a_file_in_a_linked_folder_is_not_ready(vault):
    (vault / "Projects/real").mkdir(parents=True)
    (vault / "Projects/real/a-review.md").write_text(GOOD)
    (vault / "Projects/linked").symlink_to(vault / "Projects/real")
    assert any("is a link" in line for line in check.problems(vault / "Projects/linked/a-review.md", NOW, vault))
    assert check.problems(vault / "Projects/real/a-review.md", NOW, vault) == []


def test_a_hidden_file_or_folder_is_not_ready(vault):
    (vault / "_scratch/.hidden").mkdir()
    (vault / "_scratch/.hidden/a.md").write_text(GOOD)
    (vault / "_scratch/.a-review.md").write_text(GOOD)
    assert any("hidden" in line for line in check.problems(vault / "_scratch/.hidden/a.md", NOW, vault))
    assert any("hidden" in line for line in check.problems(vault / "_scratch/.a-review.md", NOW, vault))


def test_a_bold_status_line_is_checked_too():
    assert check.later_than_now("# P\n\n**Status:** written 2026-12-31 15:30 MST.\n", NOW) == ["2026-12-31 15:30"]


def test_a_twin_that_is_a_link_is_not_ready(vault):
    # Code review, 2026-12-31: an easy way to keep the two copies level, and Aura would receive neither.
    specs = vault / "Aura/docs/specs/a-review.md"
    specs.write_text(GOOD)
    (vault / "_scratch/a-review.md").symlink_to(specs)
    assert any("its copy at" in line and "is a link" in line for line in check.problems(specs, NOW, vault))


def test_a_vault_file_reached_by_another_way_in_is_not_ready(vault, tmp_path_factory):
    # Code review, 2026-12-31: typed through a link above the Vault's root, the file lost its folder and
    # twin checks and was printed ready.
    specs, scratch = both(vault)
    scratch.unlink()
    door = tmp_path_factory.mktemp("outside") / "door"  # a link outside the Vault that leads into it
    door.symlink_to(vault)
    found = check.problems(door / "Aura/docs/specs/a-review.md", NOW, vault)
    assert len(found) == 1 and "reached by another way in" in found[0]
    assert any("has no copy at" in line for line in check.problems(specs, NOW, vault))
