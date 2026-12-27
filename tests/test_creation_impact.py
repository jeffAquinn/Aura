"""The same plain-language projections the offline Mac brief displays."""
import json
from pathlib import Path

ROOT = Path(__file__).parents[1]
CONTRACT = ROOT / "contract/creation"


def test_impact_examples():
    rules = json.loads((CONTRACT / "impact_rules.json").read_text())
    examples = json.loads((CONTRACT / "impact_examples.json").read_text())
    assert len(examples) >= 4
    assert rules["unknown"] == "Unknown – needs your answer"
    assert [r["id"] for r in rules["summary"]] == ["function", "audience", "data", "destination", "cost", "recovery"]
    assert [r["id"] for r in rules["questions"]] == ["cost", "recovery"]
    assert all(not r["example"] for r in rules["questions"])
    for example in examples:
        for section in ("summary", "checks"):
            rows = [row | {"value": example["input"].get(row["id"], "").strip() or rules["unknown"]}
                    for row in rules[section]]
            assert rows == example[section]
    assert 'cp "$ROOT/contract/creation/impact_rules.json" "$OUT/"' in (ROOT / "scripts/build-assets.sh").read_text()


def test_impact_view_has_no_controls_or_authority():
    source = (ROOT / "app/Sources/AuraUI/BriefImpact.swift").read_text()
    for forbidden in ("Button", "Toggle", "Link(", "onTapGesture", "openURL", "ChatStore", "UserDefaults",
                      "FileManager", ".write(", "URLSession", "NSPasteboard", "digest(", "approve("):
        assert forbidden not in source


def test_lessons_are_bundled_and_separate_from_approval_and_profile_state():
    lessons = json.loads((CONTRACT / "brief_lessons.json").read_text())
    assert set(lessons) == {"storage", "permissions", "cost", "recovery"}
    for lesson in lessons.values():
        assert set(lesson) == {"title", "what", "why", "tryIt", "reflect"}
        assert all(text.strip() for text in lesson.values())
    assert 'cp "$ROOT/contract/creation/brief_lessons.json" "$OUT/"' in (ROOT / "scripts/build-assets.sh").read_text()
    source = (ROOT / "app/Sources/AuraUI/BriefLessons.swift").read_text()
    for forbidden in ("import AuraKit", "URLSession", "@AppStorage", "@SceneStorage", "UserDefaults",
                      "FileManager", ".write(", "OnionJournal", "ChatStore", "NSPasteboard", "approve("):
        assert forbidden not in source


def test_practice_is_fictional_and_isolated():
    example = json.loads((CONTRACT / "brief_practice.json").read_text())
    assert example["title"].startswith("Practice only")
    assert "made-up" in example["scenario"]
    for fact in ("Moon League", "$2", "scores"):
        assert fact in example["scenario"] and fact in example["remote"]
    assert "separate decision" in example["finish"]
    assert 'cp "$ROOT/contract/creation/brief_practice.json" "$OUT/"' in (ROOT / "scripts/build-assets.sh").read_text()
    source = (ROOT / "app/Sources/AuraUI/BriefPractice.swift").read_text()
    editor = (ROOT / "app/Sources/AuraUI/ProjectBrief.swift").read_text()
    assert 'Button("Practice a decision") { practicing = true }' in editor
    assert "Button { step = option.next }" in source
    for file in (source, editor):
        for api in ("StoreKit", "PassKit", "SKPayment", "purchase(", "payment(", "approve(", "decideHOLTask(",
                    "URLSession", "openURL", "AuraTransport", "ChatStore"):
            assert api not in file
    for forbidden in ("import AuraKit", "URLSession", "@AppStorage", "@SceneStorage", "UserDefaults",
                      "FileManager", ".write(", "OnionJournal", "ChatStore", "NSPasteboard", "approve(",
                      "@Environment", "@Binding", "ProjectBrief", "NotificationCenter", "openURL"):
        assert forbidden not in source
