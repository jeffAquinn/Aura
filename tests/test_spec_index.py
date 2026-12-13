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
    # Aura's review of F1: the stage, whose the questions are, and words to find the file by.
    assert design.stage == "held" and design.asks == (("Aura", 2),)
    assert entries["sop-md-audit.md"].asks == (("Aura", 2), ("user", 1))
    assert big.stage == "not recorded" and big.asks == ()
    assert design.words[:4] == ("docker", "sandboxes", "agents", "microvm") and "questions" in design.words


def test_the_stage_is_read_from_the_status_line_in_a_fixed_order(tmp_path):
    cases = {
        "Status: built 2026-12-02 (`7c36383`), awaiting Aura's review.": "in review",
        "Status: **approved by Aura (architect), 2026-11-26.** Implementation in progress.": "approved",
        "Status: approved by the user 2026-12-02; built and pushed (`1ddb5f9`).": "built",
        "Status: draft, 2026-12-02. Needs the user's approval and Aura's architecture review.": "draft",  # it says so first
        "Status: design only. No code is written until Aura has reviewed it.": "in review",
        "Status: revision 3. The adapter is built. S2 is held for Aura's ruling.": "held",
        "Status: superseded by w9-design.md; it was built in November.": "superseded",
        "Status: proposed 2026-12-02.": "draft",
        "Status: something nobody anticipated": "not recorded",
        # A line that names its stage first means it, whatever else it mentions.
        "Status: draft (living spec): steps 1 and 3 built; N4 is held.": "draft",
        "Status: in review. Built on 2026-12-02 and approved by the user.": "in review",
    }
    folder = tmp_path / "specs"
    folder.mkdir()
    for number, line in enumerate(cases):
        (folder / f"s{number}.md").write_text(f"# Title {number}\n\n{line}\n")
    found = {entry.status: entry.stage for entry in spec_index.entries(folder)}
    for line, stage in cases.items():
        assert found[line.split(":", 1)[1].strip()] == stage, line


def test_a_keywords_line_wins_and_questions_without_an_owner_say_so(tmp_path):
    folder = tmp_path / "specs"
    folder.mkdir()
    (folder / "x-design.md").write_text(
        "# Something long about retrieval\n\nKeywords: search, vault map, tides\n\n## Open questions\n\n"
        "1. Whose is this?\n\n### For the user\n\n1. And this?\n")
    (entry,) = spec_index.entries(folder)
    assert entry.words == ("search", "vault map", "tides")
    assert entry.asks == (("unassigned", 1), ("user", 1))


def test_notes_that_are_only_in_the_scratch_folder_are_named_as_outside_the_inventory(tmp_path):
    folder = _specs(tmp_path)
    scratch = tmp_path / "_scratch"
    scratch.mkdir()
    (scratch / "sop-md-audit.md").write_text("a review copy")
    (scratch / "w4-verify-gate-review.md").write_text("a note kept only here")
    (scratch / "notes.txt").write_text("not Markdown")
    assert spec_index.outside(folder, scratch) == ["w4-verify-gate-review.md"]
    text = spec_index.render(folder, today=date(2026, 12, 9), commit="42f3f90", other=scratch)
    assert "## In `_scratch` only, and not specs" in text and "- `w4-verify-gate-review.md`" in text
    assert "whole inventory of specs" in text


def test_the_index_is_one_table_newest_first_and_says_how_to_read_a_long_file(tmp_path):
    folder = _specs(tmp_path)
    text = spec_index.render(folder, today=date(2026, 12, 9), commit="42f3f90")
    assert text.startswith("# Index of the specs in this folder\n")
    assert "Generated on 2026-12-09 from the repository at `42f3f90`" in text and "do not edit" in text
    rows = [line for line in text.splitlines() if line.startswith("| `")]
    assert len(rows) == 4
    big = next(row for row in rows if "create-full-cycle-design.md" in row)
    assert "| 3 |" in big and "| not recorded |" in big
    assert f"offset={READ_LIMIT}" in text  # how to read the next part of a long file
    design = next(row for row in rows if "docker-sandboxes-design.md" in row)
    assert "`docker-sandboxes-code.md`" in design and "| Aura 2 |" in design and "| held |" in design
    assert "|" not in design.split("| ")[2].replace("\\|", "")  # a pipe in a title can't break the table
    assert len(text) <= spec_index.INDEX_LIMIT


def test_the_index_may_run_to_25000_characters():
    assert spec_index.INDEX_LIMIT == 25_000  # the user, 2026-12-13: the specs outgrew one read (23,500)


def test_a_title_or_status_cannot_break_the_table_or_run_long(tmp_path):
    folder = tmp_path / "specs"
    folder.mkdir()
    (folder / "odd-design.md").write_text("# A | B `code` title\n\nStatus: " + "very long " * 60 + "\n")
    (folder / "untitled.md").write_text("no heading here\n")
    text = spec_index.render(folder, today=date(2026, 12, 9), commit="abc1234")
    odd = next(line for line in text.splitlines() if "odd-design.md" in line)
    assert "A \\| B" in odd and len(odd) < 420
    # The Stage column already gives the stage, so Status keeps only its first words: with 74 files the
    # index itself reached one read (2026-12-11), and a longer status cell cost four rows.
    status = [cell.strip() for cell in odd.split(" | ")][4]
    assert status.startswith("very long") and status.endswith("…") and len(status) <= spec_index.STATUS_SHOWN == 50
    assert "(no title)" in next(line for line in text.splitlines() if "untitled.md" in line)


def test_a_file_over_one_read_gets_a_row_per_section_with_the_offset_to_read_it_from(tmp_path):
    """F2 (Aura's sixth review): one read, or a row per section with its offset."""
    folder = tmp_path / "specs"
    folder.mkdir()
    body = "# Orchestration\n\nintro\n\n## One\n\n" + "a" * 12_000 + "\n\n## Two\n\n" + "b" * 14_000 + "\n"
    (folder / "orchestration.md").write_text(body)
    marks = spec_index.sections(folder / "orchestration.md")
    assert [heading for _, heading in marks] == ["Orchestration", "One", "Two"]
    for offset, heading in marks:
        assert body[offset:].startswith(("# " if heading == "Orchestration" else "## ") + heading)  # what read_file returns
    assert spec_index.unindexable(folder) == []
    text = spec_index.render(folder, today=date(2026, 12, 9), commit="abc1234")
    assert "## Sections of the files over one read" in text
    assert f"| `orchestration.md` | {marks[2][0]} | Two |" in text


def test_a_file_over_one_read_that_cannot_be_given_section_rows_fails_the_index(tmp_path):
    folder = tmp_path / "specs"
    folder.mkdir()
    (folder / "wall.md").write_text("# Wall\n\n" + "x" * (READ_LIMIT + 500) + "\n")          # no sections at all
    (folder / "lump.md").write_text("# Lump\n\n## A\n\n" + "y" * (READ_LIMIT + 500) + "\n\n## B\n\nshort\n")  # one too long
    (folder / "fine.md").write_text("# Fine\n\n## A\n\n" + "z" * 15_000 + "\n\n## B\n\n" + "z" * 15_000 + "\n")
    assert sorted(spec_index.unindexable(folder)) == ["lump.md", "wall.md"]
    text = spec_index.render(folder, today=date(2026, 12, 9), commit="abc1234")
    assert "| `fine.md` |" in text.split("## Sections of the files over one read")[1]
    assert "`wall.md` |" not in text.split("## Sections of the files over one read")[1]


def test_files_over_one_read_are_reported_for_splitting(tmp_path):
    over = spec_index.over_one_read(_specs(tmp_path))
    assert [name for name, _ in over] == ["create-full-cycle-design.md"] and over[0][1] > READ_LIMIT * 2


def test_an_archive_folder_is_named_but_its_files_are_not_listed(tmp_path):
    folder = _specs(tmp_path)
    plain = spec_index.render(folder, today=date(2026, 12, 10), commit="a5d6d29")
    assert "archive/" not in plain  # nothing said when there is no archive
    (folder / "archive").mkdir()
    (folder / "archive" / "f7-field-notes-round8.md").write_text("# F7 round 8\n\nStatus: HOLD, answered in round 9.\n")
    text = spec_index.render(folder, today=date(2026, 12, 10), commit="a5d6d29")
    assert "f7-field-notes-round8.md" not in text
    assert "`archive/`" in text and "read_file" in text.split("`archive/`", 1)[1].split("\n", 1)[0]
