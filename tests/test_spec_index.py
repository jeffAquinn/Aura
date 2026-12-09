"""The index of the specs folder (ticket F1 of sop-md-audit.md): one generated file Aura reads first."""

from datetime import date

from aura import spec_index
from aura.tools.vault import READ_LIMIT


def _specs(tmp_path):
    folder = tmp_path / "specs"
    folder.mkdir()
    (folder / "docker-sandboxes-design.md").write_text(
        "# Docker Sandboxes for Aura's agents: a microVM on request\n\n"
        "Status: revision 3; S2 held for Aura's ruling.\n\nBody.\n\n"
        "## Questions for Aura\n\n1. Is root inside acceptable?\n2. Should image names be pinned?\n\n"
        "## Notes\n\n1. Not a question.\n")
    (folder / "docker-sandboxes-code.md").write_text("# Docker Sandboxes: the code the spec cites\n\ncode\n")
    (folder / "create-full-cycle-design.md").write_text("# The full Create cycle\n\n" + "x" * (READ_LIMIT * 2 + 10) + "\n")
    (folder / "sop-md-audit.md").write_text(
        "# SOP.md: security scan\n\ntext\n\n## 6. Questions\n\nFor the user:\n\n1. One?\n\nFor Aura:\n\n1. Two?\n2. Three?\n")
    (folder / "notes.txt").write_text("not a spec")
    (folder / "INDEX.md").write_text("an old index")
    return folder


def test_each_spec_gets_one_entry_with_what_a_reader_needs_first(tmp_path):
    entries = {entry.name: entry for entry in spec_index.entries(_specs(tmp_path))}
    assert set(entries) == {"docker-sandboxes-design.md", "docker-sandboxes-code.md", "create-full-cycle-design.md",
                            "sop-md-audit.md"}  # Markdown only, and never the index itself
    design = entries["docker-sandboxes-design.md"]
    assert design.title == "Docker Sandboxes for Aura's agents: a microVM on request"
    assert design.status == "revision 3; S2 held for Aura's ruling."
    assert (design.kind, design.reads, design.packet, design.questions) == ("design", 1, "docker-sandboxes-code.md", 2)
    assert entries["docker-sandboxes-code.md"].kind == "code packet" and entries["docker-sandboxes-code.md"].packet == ""
    big = entries["create-full-cycle-design.md"]
    assert big.reads == 3 and big.status == "" and big.questions == 0
    assert entries["sop-md-audit.md"].questions == 3 and entries["sop-md-audit.md"].kind == "audit"


def test_the_index_is_one_table_newest_first_and_says_how_to_read_a_long_file(tmp_path):
    folder = _specs(tmp_path)
    text = spec_index.render(folder, today=date(2026, 12, 9), commit="42f3f90")
    assert text.startswith("# Index of the specs in this folder\n")
    assert "Generated on 2026-12-09 from the repository at `42f3f90`" in text and "do not edit" in text
    rows = [line for line in text.splitlines() if line.startswith("| `")]
    assert len(rows) == 4
    big = next(row for row in rows if "create-full-cycle-design.md" in row)
    assert "| 3 |" in big and "not recorded" in big
    assert f"offset={READ_LIMIT}" in text  # how to read the next part of a long file
    design = next(row for row in rows if "docker-sandboxes-design.md" in row)
    assert "`docker-sandboxes-code.md`" in design and "| 2 |" in design
    assert "|" not in design.split("| ")[2].replace("\\|", "")  # a pipe in a title can't break the table
    assert len(text) <= spec_index.ONE_READ  # the index itself is one read


def test_a_title_or_status_cannot_break_the_table_or_run_long(tmp_path):
    folder = tmp_path / "specs"
    folder.mkdir()
    (folder / "odd-design.md").write_text("# A | B `code` title\n\nStatus: " + "very long " * 60 + "\n")
    (folder / "untitled.md").write_text("no heading here\n")
    text = spec_index.render(folder, today=date(2026, 12, 9), commit="abc1234")
    odd = next(line for line in text.splitlines() if "odd-design.md" in line)
    assert "A \\| B" in odd and len(odd) < 420
    assert "(no title)" in next(line for line in text.splitlines() if "untitled.md" in line)


def test_files_over_one_read_are_reported_for_splitting(tmp_path):
    over = spec_index.over_one_read(_specs(tmp_path))
    assert [name for name, _ in over] == ["create-full-cycle-design.md"] and over[0][1] > READ_LIMIT * 2
