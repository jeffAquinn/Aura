import AuraKit
import SwiftUI
import Testing
@testable import AuraUI

@MainActor
struct ProjectBriefTests {
    private var template: [BriefField] {
        BriefField.load(SnapshotTests.repo.appending(path: "contract/creation/brief_template.json")) ?? []
    }

    @Test func editedBriefNeedsExplicitDiscardAndReopeningStartsFresh() throws {
        let fields = template
        try #require(fields.count == 5)
        var draft = ProjectBrief(template: fields)
        let initiallyCloses = draft.requestClose()
        #expect(initiallyCloses)
        for index in draft.fields.indices {
            draft.fields[index].example = "Offline edit \(index)"
            let closes = draft.requestClose()
            #expect(!closes)
            #expect(draft.confirmingDiscard)
            draft.confirmingDiscard = false
            #expect(draft.fields[index].example == "Offline edit \(index)")
        }
        let reopened = ProjectBrief(template: template)
        #expect(!reopened.edited && reopened.fields == fields)
        draft.fields = fields
        let restoredCloses = draft.requestClose()
        #expect(restoredCloses)
        #expect(BriefField.load(nil) == nil)
    }

    @Test func editorWorksWithoutAStoreOrModel() throws {
        let rules = try #require(ImpactRules.load(SnapshotTests.repo.appending(path: "contract/creation/impact_rules.json")))
        let editor = NSHostingView(rootView: ProjectBriefEditor(template: template, rules: rules))
        editor.layoutSubtreeIfNeeded()
        #expect(editor.fittingSize.width == 460)
        #expect(editor.fittingSize.height == 536)
    }

    @Test func offlineDraftDoesNotWriteOrSend() async throws {
        let store = ChatStore(items: [])
        let spy = SetupSpy("unavailable")
        store.transport = spy
        defer { store.transport = nil }
        for _ in 0..<100 where store.health == nil {
            try await Task.sleep(for: .milliseconds(10))
        }
        try #require(SetupStatus.current(store) == .missing)
        let before = spy.calls
        let marker = "test-brief-" + UUID().uuidString
        let center = NotificationCenter.default
        let observation = center.addObserver(forName: UserDefaults.didChangeNotification,
                                             object: UserDefaults.standard, queue: nil) { _ in
            if Thread.isMainThread { Issue.record("Defaults changed while editing the brief") }
        }
        defer { center.removeObserver(observation) }
        var draft = ProjectBrief(template: template)
        try #require(draft.fields.count == 5)
        draft.fields[0].example = marker
        let rules = try #require(ImpactRules.load(SnapshotTests.repo.appending(path: "contract/creation/impact_rules.json")))
        let preview = rules.review(draft.fields)
        #expect(preview.summary.first?.value == marker)
        _ = draft.requestClose()
        #expect(spy.calls == before)
        #expect(store.items.isEmpty)
    }
}
