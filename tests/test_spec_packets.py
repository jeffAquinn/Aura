"""Code packets for specs (ticket F3 of sop-md-audit.md): generated from a manifest at one commit, and
checked against the quoted content at that commit (Aura's ruling: provenance, not file age)."""

import pytest

from aura import spec_packets
from aura.spec_packets import PacketError

SOURCE = {
    "src/a.py": "import os\n\n\nclass Tool:\n    def run(self):\n        return 1\n\n\ndef other():\n    return '```'\n",
    "src/b.py": "x = 1\ny = 2\n",
}
MANIFEST = """
[sandboxes]
title = "Sandboxes: the code the spec cites"
spec = "sandboxes-design.md"
note = "Nothing calls it yet."

[[sandboxes.cite]]
path = "src/b.py"

[[sandboxes.cite]]
path = "src/a.py"
start = "class Tool:"
lines = 3
about = "The tool the design copies."
"""


def _read(path: str) -> str:
    return SOURCE[path]


def test_a_packet_quotes_each_citation_with_its_commit_lines_and_hash():
    (packet,) = spec_packets.load(MANIFEST)
    assert (packet.name, packet.file, packet.spec) == ("sandboxes", "sandboxes-code.md", "sandboxes-design.md")
    text = spec_packets.render(packet, _read, "abc1234")
    assert text.startswith("# Sandboxes: the code the spec cites\n\nStatus: generated packet for `sandboxes-design.md`")
    assert "at commit `abc1234`" in text and "Nothing calls it yet." in text
    assert "`src/b.py`, lines 1 to 2 at `abc1234`, sha256 `" in text  # a whole file
    assert "`src/a.py`, lines 4 to 6 at `abc1234`, sha256 `" in text and "The tool the design copies." in text
    assert "class Tool:\n    def run(self):\n        return 1\n" in text and "def other" not in text


def test_a_packet_checks_out_against_its_own_commit_and_a_changed_quote_is_caught():
    (packet,) = spec_packets.load(MANIFEST)
    text = spec_packets.render(packet, _read, "abc1234")
    asked = []

    def read_at(commit: str, path: str) -> str:
        asked.append((commit, path))
        return SOURCE[path]

    assert spec_packets.check(text, read_at) == []
    assert asked == [("abc1234", "src/b.py"), ("abc1234", "src/a.py")]  # the commit the packet names, not HEAD

    edited = text.replace("        return 1", "        return 2")  # someone changed the quote in the Vault
    assert any("src/a.py" in problem and "differs" in problem for problem in spec_packets.check(edited, read_at))
    moved = {**SOURCE, "src/a.py": "# a new first line\n" + SOURCE["src/a.py"]}  # or the commit doesn't hold those lines
    assert any("src/a.py" in problem for problem in spec_packets.check(text, lambda _commit, path: moved[path]))
    assert spec_packets.check("# A packet with no quotes\n", read_at) == ["The packet quotes no code."]


def test_a_quote_holding_a_code_fence_stays_one_block():
    packet = spec_packets.load('[p]\ntitle = "T"\nspec = "p-design.md"\n[[p.cite]]\npath = "src/a.py"\n')[0]
    text = spec_packets.render(packet, _read, "abc1234")
    assert spec_packets.check(text, lambda _commit, path: SOURCE[path]) == []  # the ``` inside didn't end the block


def test_what_is_out_of_date_is_told_apart_from_what_is_wrong():
    (packet,) = spec_packets.load(MANIFEST)
    text = spec_packets.render(packet, _read, "abc1234")
    now = {**SOURCE, "src/b.py": "x = 1\ny = 3\n"}
    assert spec_packets.stale(packet, text, lambda path: now[path]) == ["src/b.py"]
    assert spec_packets.stale(packet, text, _read) == []


def test_two_quotes_of_one_file_are_each_compared_with_their_own_lines():
    """2026-12-09: a packet quoting one file twice was reported behind the moment it was written,
    because the two quotes were kept under the file's name and the second replaced the first."""
    manifest = ('[p]\ntitle = "T"\nspec = "p-design.md"\n'
                '[[p.cite]]\npath = "src/a.py"\nstart = "class Tool:"\nlines = 3\n'
                '[[p.cite]]\npath = "src/a.py"\nstart = "def other():"\nlines = 2\n')
    (packet,) = spec_packets.load(manifest)
    text = spec_packets.render(packet, _read, "abc1234")
    assert spec_packets.stale(packet, text, _read) == []
    assert spec_packets.check(text, lambda _commit, path: SOURCE[path]) == []
    later = {**SOURCE, "src/a.py": SOURCE["src/a.py"].replace("return 1", "return 2")}
    assert spec_packets.stale(packet, text, lambda path: later[path]) == ["src/a.py"]


@pytest.mark.parametrize("manifest, why", [
    ('[p]\ntitle = "T"\nspec = "p-design.md"\n[[p.cite]]\npath = "src/a.py"\nstart = "return"\nlines = 2\n', "more than one"),
    ('[p]\ntitle = "T"\nspec = "p-design.md"\n[[p.cite]]\npath = "src/a.py"\nstart = "class Nope"\nlines = 2\n', "not found"),
    ('[p]\ntitle = "T"\nspec = "p-design.md"\n[[p.cite]]\npath = "src/a.py"\nstart = "class Tool:"\n', "lines"),
    ('[p]\ntitle = "T"\nspec = "p-design.md"\n', "cites nothing"),
    ('[p]\nspec = "p-design.md"\n[[p.cite]]\npath = "src/a.py"\n', "title"),
    ('[p]\ntitle = "T"\nspec = "p-design.md"\n[[p.cite]]\npath = "../outside.py"\n', "inside the repository"),
    ('[p]\ntitle = "T"\nspec = "p-design.md"\n[[p.cite]]\npath = "/etc/passwd"\n', "inside the repository"),
    ('[Bad_Name]\ntitle = "T"\nspec = "p-design.md"\n[[Bad_Name.cite]]\npath = "src/a.py"\n', "name"),
])
def test_a_manifest_that_cannot_be_followed_exactly_is_refused(manifest, why):
    with pytest.raises(PacketError, match=why):
        for packet in spec_packets.load(manifest):
            spec_packets.render(packet, _read, "abc1234")


def test_a_packet_over_one_read_is_refused():
    big = {"src/big.py": "\n".join(f"line_{n} = {n}" for n in range(3000)) + "\n"}
    packet = spec_packets.load('[p]\ntitle = "T"\nspec = "p-design.md"\n[[p.cite]]\npath = "src/big.py"\n')[0]
    with pytest.raises(PacketError, match="one read"):
        spec_packets.render(packet, lambda path: big[path], "abc1234")


def test_a_quote_whose_range_ends_on_blank_lines_checks_out():
    # 7a7975e: a cited range that ended on the blank lines between two definitions rendered without
    # them but kept them in its line range and hash, so it could never check out.
    source = {"src/c.py": "def one():\n    return 1\n\n\ndef two():\n    return 2\n"}
    packet = spec_packets.load('[p]\ntitle = "T"\nspec = "p-design.md"\n[[p.cite]]\npath = "src/c.py"\n'
                               'start = "def one():"\nlines = 4\n')[0]
    text = spec_packets.render(packet, lambda path: source[path], "abc1234")
    assert "lines 1 to 2 at" in text
    assert spec_packets.check(text, lambda _commit, path: source[path]) == []
    assert spec_packets.stale(packet, text, lambda path: source[path]) == []


def test_a_packet_still_true_of_the_code_keeps_its_commit():  # Aura's HOLD on ff58cdd: re-stamped by a later commit
    (packet,) = spec_packets.load(MANIFEST)
    landed = {"abc1234"}.__contains__  # the commits in HEAD's history
    old = spec_packets.render(packet, _read, "abc1234")
    assert spec_packets.keeps(packet, old, lambda commit, path: SOURCE[path], "def5678", landed)
    changed = {**SOURCE, "src/b.py": "x = 1\ny = 3\n"}  # cited code moved on at HEAD
    assert not spec_packets.keeps(packet, old, lambda commit, path: (SOURCE if commit == "abc1234" else changed)[path],
                                  "def5678", landed)
    (renamed,) = spec_packets.load(MANIFEST.replace("Nothing calls it yet.", "The tool calls it."))
    assert not spec_packets.keeps(renamed, old, lambda commit, path: SOURCE[path], "def5678", landed)  # the manifest did
    assert not spec_packets.keeps(packet, old.replace("return 1", "return 2"), lambda commit, path: SOURCE[path],
                                  "def5678", landed)  # edited by hand
    assert not spec_packets.keeps(packet, "", lambda commit, path: SOURCE[path], "def5678", landed)
    assert not spec_packets.keeps(packet, old, lambda commit, path: SOURCE[path], "def5678",
                                  lambda commit: False)  # readable, but never landed (code review)


def test_a_packet_cut_mid_character_is_written_again(tmp_path):  # code review: it stopped every ship
    import subprocess
    import sys
    from pathlib import Path
    repo = Path(__file__).parents[1]
    (packet, *_) = spec_packets.load(subprocess.run(["git", "-C", str(repo), "show", "HEAD:docs/spec-packets.toml"],
                                                    capture_output=True, text=True, check=True).stdout)
    (tmp_path / packet.file).write_bytes("# cut é".encode()[:-1])
    done = subprocess.run([sys.executable, str(repo / "scripts/spec-packets.py"), "--specs", str(tmp_path),
                           "--copy-to", str(tmp_path / "none")], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr[-400:]
    assert f"wrote {packet.file}" in done.stdout and "Status: generated packet" in (tmp_path / packet.file).read_text()
