#!/usr/bin/env bash
# Aura on Windows: the proof that an edit made from Windows never draws a hold's line later than the
# truth (docs/windows-pc-setup.md, section 5; docs/security-platforms.toml [prove_on_the_pc]
# outside-writers). Run inside the WSL2 distro, in two steps with the edit between them:
#
#   scripts/pc-outside-edit.sh before    Aura's writer makes a note in a scratch Vault and records where it began
#   (edit that note from Windows, through \\wsl$, and save it)
#   scripts/pc-outside-edit.sh after     reads that same note again: its record, and the line a hold would draw
#
# What it looks at is the edited note itself, not files a test makes for itself (Aura's review,
# 2026-12-25). After the edit the note is either the same file, still named by the record, or another
# file in its place (the editor saved by replacing), which the record doesn't name. Either way the
# line a hold would draw from it must be no later than where the note began: the recorded time, or 0.
# The line is drawn by the rule itself, holds.line_since, the function a hold calls (not a copy of
# it; Aura's review, 2026-12-25), and tests/test_first_seen.py proves that rule. This shows what a
# Windows editor really does to the file on this disk.
#
# Scratch folders under ~/aura-scratch only. Never a real Vault, starts no server, sends nothing.
set -eu
set -o pipefail
cd "$(dirname "$0")/.."
step="${1:-}"
case "$step" in before|after) ;; *) echo "usage: scripts/pc-outside-edit.sh before|after" >&2; exit 2 ;; esac
commit="$(git rev-parse --short HEAD)"
out="proofs/$commit"
mkdir -p "$out"
scratch="$HOME/aura-scratch/outside-edit"
if [ "$step" = before ]; then rm -rf "$scratch"; fi
mkdir -p "$scratch"
export AURA_VAULT_DIR="$scratch/Vault" AURA_DATA_DIR="$scratch/data" AURA_AUDIT_LOG="$scratch/logs/actions.jsonl"
export AURA_DEV_DIR="$scratch/dev" AURA_SECRETS_BACKEND=memory
uv run --locked python - "$step" <<'PY' 2>&1 | tee -a "$out/outside-edit.log"
import json, os, sys, time
from pathlib import Path
from aura import first_seen, holds

vault, data = Path(os.environ["AURA_VAULT_DIR"]), Path(os.environ["AURA_DATA_DIR"])
note, kept, seen = vault / "Edit me from Windows.md", data / "outside-edit.json", first_seen.FirstSeen(data)


def named(path):  # the file as the record names it: its inode and its creation time together
    return f"{os.stat(path).st_ino}:{first_seen.born_ns(path)}"


print(f"--- {sys.argv[1]}, {time.strftime('%Y-%m-%d %H:%M:%S %z')}")
if sys.argv[1] == "before":
    vault.mkdir(parents=True, exist_ok=True)
    data.mkdir(parents=True, exist_ok=True)
    note.unlink(missing_ok=True)  # a fresh note each time: one saved over a file Aura didn't make would be as unknown as that file
    new = vault / ".edit-me.tmp"
    new.write_text("Aura wrote this line. Add a line below it from Windows, and save.\n")
    seen.follows(note, new)  # the step each of Aura's writers takes before it publishes a file
    os.replace(new, note)
    first = seen.first(note)
    assert first, "the record doesn't name a note Aura has just made"
    kept.write_text(json.dumps({"first": first, "file": named(note), "text": note.read_text()}))
    print(f"made {note}\nfile {named(note)}\nbegan {first}")
    print("Now edit it from Windows and save: in Explorer, \\\\wsl$\\<the distro>" + str(note).replace("/", "\\"))
else:
    if not kept.exists():
        sys.exit("nothing to compare with: run `scripts/pc-outside-edit.sh before` first")
    was = json.loads(kept.read_text())
    assert note.read_text() != was["text"], "the note reads as Aura left it: edit it from Windows and save, then run this again"
    first = seen.first(note)
    # A hold's line, by the function a hold calls, as it is where a save can't carry a creation time
    # (the PC, and this distro: holds.CARRIES_BIRTH is False there, so naming it changes nothing).
    since = holds.line_since(os.stat(note), first, carries_birth=False)
    same = named(note) == was["file"]
    if holds.CARRIES_BIRTH:
        print("NOTE  this system carries a creation time over a save (a Mac): a hold here draws its line from that, not from the record")
    print("the same file, edited in place" if same else "another file in its place: the editor saved by replacing")
    print(f"file {named(note)}\nthe record says it began {first}\nit began {was['first']}\na hold's line would start at {since}")
    assert since <= was["first"], "a hold's line would start later than the note began"
    assert same or first is None, "the record names a file Aura didn't make"
    print("PASS: the line is no later than where the note began")
PY
