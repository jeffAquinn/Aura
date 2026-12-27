"""The startup guide must also work before any model can answer."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).parents[1]


def test_welcome_has_one_first_step_and_preserves_create_disclosures():
    source = (ROOT / "app/Sources/AuraUI/ChatView.swift").read_text()
    welcome = source.split("struct WelcomeView: View {", 1)[1].split("struct TranscriptView:", 1)[0]
    for disclosure in (
        "Create leads implementation; Trinity plans and reviews, with specialist agents handling focused tasks.",
        "Create receives Trinity's plan only when you forward it. At the default belief level, you approve every file change.",
    ):
        assert welcome.count(disclosure) == 1
        welcome = welcome.replace(disclosure, "")
    plain = re.sub(r"[\W_]+", "", welcome.casefold())
    for term in ("framework", "ecosystem", "selfgoverning", "multiagent", "sustainedexecution", "friction", "complexlogic"):
        assert term not in plain
    assert "Open Setup help to see what’s ready." in welcome
    assert "You can open Setup help while you wait." in welcome
    assert "⌥Space shows or hides this panel" in welcome
    assert re.findall(r"\b(?:Button|Toggle|Menu|Link|TextField|Picker|Slider)\(.*", welcome) == [
        'Button("Setup help", systemImage: "questionmark.circle", action: onSetupHelp)'
    ]


def test_setup_copy_is_actionable_and_packaged():
    copy = json.loads((ROOT / "contract/creation/setup_help.json").read_text())
    assert set(copy) == {"ready", "missing", "idle", "loading", "offline", "unknown"}
    for key, page in copy.items():
        assert page["title"].strip() and page["steps"], key
        for step in page["steps"]:
            assert step["action"].strip() and step["recovery"].strip(), key
    assert 'cp "$ROOT/contract/creation/setup_help.json" "$OUT/"' in (ROOT / "scripts/build-assets.sh").read_text()


def test_guide_has_no_direct_access_to_credentials_or_transport():
    source = (ROOT / "app/Sources/AuraUI/SetupHelp.swift").read_text()
    for forbidden in ("Keychain", "SecItem", "import Security", "URLSession", "transport",
                      "store.secrets", "store.send(", "UserDefaults", "@AppStorage"):
        assert forbidden not in source


def test_scorekeeper_template_has_five_portable_fields():
    template = json.loads((ROOT / "contract/creation/brief_template.json").read_text())
    assert [field["id"] for field in template] == ["function", "audience", "data", "destination", "done"]
    for field in template:
        assert field["label"].strip() and field["example"].strip()
    assert 'cp "$ROOT/contract/creation/brief_template.json" "$OUT/"' in (ROOT / "scripts/build-assets.sh").read_text()


def test_brief_editor_has_no_persistence_or_transport():
    editor = (ROOT / "app/Sources/AuraUI/ProjectBrief.swift").read_text()
    for forbidden in ("UserDefaults", "@AppStorage", "@SceneStorage", "FileManager", ".write(",
                      "NSPasteboard", "URLSession", "ChatStore", "AuraTransport", "print(", "Logger("):
        assert forbidden not in editor


def test_both_quit_menu_items_use_the_editor_guard():
    # The delegate tests alone passed even when AppKit didn't reach the delegate
    # with the editor sheet open. Check both entry points in the executable too.
    app = (ROOT / "app/Sources/Aura/AuraApp.swift").read_text()
    assert "CommandGroup(replacing: .appTermination)" in app
    assert 'Button("Quit Aura") { delegate.quitFromMenu() }' in app
    assert 'NSMenuItem(title: "Quit Aura", action: #selector(quitFromMenu)' in app
    assert "quit.target = self" in app
    action = app.split("@objc func quitFromMenu()", 1)[1].split("\n    }", 1)[0]
    assert "briefQuitGuard.menuQuit { NSApp.terminate(nil) }" in action
