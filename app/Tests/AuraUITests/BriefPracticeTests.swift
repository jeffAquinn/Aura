import AuraKit
import SwiftUI
import Testing
@testable import AuraUI

@MainActor
struct BriefPracticeTests {
    private func sample() throws -> BriefPractice {
        try #require(BriefPractice.load(SnapshotTests.repo.appending(path: "contract/creation/brief_practice.json")))
    }

    @Test func bothQuestionsAreRequired() throws {
        let example = try sample()
        #expect(BriefPractice.load(nil) == nil)
        for step in PracticeStep.allCases {
            let options = step.options(example)
            #expect(!step.prompt(example).isEmpty)
            #expect(Set(options.map(\.label)).count == options.count)
            switch step {
            case .impact, .retryImpact:
                #expect(options.map(\.next) == [.retryImpact, .meaning])
            case .meaning, .retryMeaning:
                #expect(options.map(\.next) == [.finished, .retryMeaning])
            case .finished: #expect(options.isEmpty)
            }
        }
    }

    @Test func completionLeavesPendingCardUnanswered() async throws {
        let example = try sample()
        let card = ChatStore.Item(role: .approval, text: "unrelated",
                                  actions: [PendingAction(tool: "apply_change", description: "edit example")])
        let store = ChatStore(items: [card])
        let spy = SetupSpy("unavailable")
        store.transport = spy
        defer { store.transport = nil }
        for _ in 0..<100 where store.health == nil { try await Task.sleep(for: .milliseconds(10)) }
        try #require(store.health != nil)
        let initial = spy.calls
        let host = NSHostingView(rootView: BriefPracticeView(example: example).frame(width: 410).environment(store))
        #expect(host.fittingSize.height > 100)
        var step = PracticeStep.impact
        for index in [0, 1, 1, 0] {
            let options = step.options(example)
            try #require(options.indices.contains(index))
            step = options[index].next
            #expect(store.items.count == 1)
            #expect(store.items.first?.id == card.id)
            #expect(store.items.first?.decisions == nil)
        }
        #expect(step == .finished)
        #expect(spy.calls == initial)
        #expect(!spy.calls.contains("approval"))
    }
}
