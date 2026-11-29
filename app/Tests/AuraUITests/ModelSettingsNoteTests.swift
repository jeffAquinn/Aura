import Foundation
@testable import AuraKit
import Testing
@testable import AuraUI

/// Model settings shows what is in effect and where it comes from (docs/model-advice.md item 7).
@MainActor
struct ModelSettingsNoteTests {
    static let json = """
    {"provider": "llamacpp", "model": "Ternary-Bonsai-2.5-27B-Q2_0", "saved": {"context_budget": 32768},
     "effective": {"context_budget": 32768, "temperature": 0.7}, "recommended": {"temperature": 0.7},
     "accepted": ["context_budget", "temperature", "effort", "top_p"], "efforts": ["none", "low"],
     "ranges": {"temperature": [0, 2]},
     "in_effect": {"context_budget": {"value": 32768, "source": "saved"},
                   "temperature": {"value": 0.7, "source": "recommended"},
                   "effort": {"value": "none", "source": "aura"},
                   "top_p": {"value": null, "source": "model"}}}
    """

    func row(_ name: String, _ info: ModelSettingsInfo) -> SettingRow {
        let field = ModelSettingsPage.fields.first { $0.name == name }!
        return SettingRow(field: field, info: info, text: .constant(""))
    }

    @Test func eachSettingSaysItsValueAndWhereItComesFrom() throws {
        let info = try JSONDecoder().decode(ModelSettingsInfo.self, from: Data(Self.json.utf8))

        #expect(row("context_budget", info).inEffectNote == "In effect: 32768 · saved by you")
        #expect(row("temperature", info).inEffectNote == "In effect: 0.7 · recommended for this model")
        #expect(row("effort", info).inEffectNote == "In effect: none · Aura's default")
        #expect(row("top_p", info).inEffectNote == "In effect: not sent: the model's own default")
    }

    @Test func anOlderServerWithoutInEffectShowsNoNote() throws {
        let older = Self.json.replacingOccurrences(of: #""in_effect""#, with: #""ignored""#)
        let info = try JSONDecoder().decode(ModelSettingsInfo.self, from: Data(older.utf8))

        #expect(info.inEffect == nil)
        #expect(row("temperature", info).inEffectNote == nil)
    }
}

/// The advice card's one-line effect (docs/model-advice.md T6).
@MainActor
struct AdviceCardTests {
    @Test func theEffectSaysWhatChangesAndAnyReload() throws {
        let json = #"""
        {"id": "a1", "problem": "p", "model": {"provider": "ollama", "model": "gemma4:12b"}, "window": 65536,
         "settings": {}, "summaries_now": 4, "summaries_after": 0, "leaves_mac": false,
         "current": {"provider": "ollama", "model": "gemma4:26b", "window": 16384}, "reload": true}
        """#
        let advice = try JSONDecoder().decode(ModelAdvice.self, from: Data(json.utf8))

        #expect(AdviceCard.effect(advice) == "Aura wouldn't need to summarize its memory during this task (now: about 4 times)."
                + " Using it unloads gemma4:26b and loads gemma4:12b: a few seconds.")
    }
}
