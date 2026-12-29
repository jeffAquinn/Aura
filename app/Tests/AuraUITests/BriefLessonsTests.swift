import AuraKit
import SwiftUI
import Testing
@testable import AuraUI

@MainActor
struct BriefLessonsTests {
    private var folder: URL { SnapshotTests.repo.appending(path: "contract/creation") }

    @Test func choicesAreIndependentAndResetWithTheBrief() {
        var choices = BriefLearning()
        for topic in BriefTopic.allCases { #expect(choices[topic] == .teaching) }
        choices[.storage] = .deeper
        choices[.permissions] = .short
        #expect(choices[.storage] == .deeper)
        #expect(choices[.permissions] == .short)
        #expect(choices[.cost] == .teaching)
        #expect(BriefLearning()[.storage] == .teaching)
        choices[.storage] = .teaching
        #expect(choices[.permissions] == .short)
    }

    @Test func depthChangesOnlyTheLesson() throws {
        let book = try #require(BriefLesson.load(folder.appending(path: "brief_lessons.json")))
        let rules = try #require(ImpactRules.load(folder.appending(path: "impact_rules.json")))
        let template = try #require(BriefField.load(folder.appending(path: "brief_template.json")))
        let draft = ProjectBrief(template: template + rules.questions)
        let initial = rules.review(draft.fields)
        var choices = BriefLearning()
        for topic in BriefTopic.allCases {
            let lesson = try #require(book[topic])
            for (level, count) in [(LessonDepth.short, 1), (.teaching, 2), (.deeper, 4)] {
                choices[topic] = level
                let sections = lesson.sections(at: choices[topic])
                #expect(sections.count == count)
                #expect(sections.first == lesson.what)
                #expect(rules.review(draft.fields) == initial)
                #expect(!draft.edited)
            }
        }
        #expect(BriefLesson.load(nil) == nil)
    }

    @Test func learningDoesNotAskTheServerOrChangeDefaults() async throws {
        let book = try #require(BriefLesson.load(folder.appending(path: "brief_lessons.json")))
        let store = ChatStore(items: [])
        let spy = SetupSpy("unavailable")
        store.transport = spy
        defer { store.transport = nil }
        for _ in 0..<100 where store.health == nil { try await Task.sleep(for: .milliseconds(10)) }
        try #require(store.health != nil)
        let calls = spy.calls
        let model = store.chatModel
        let center = NotificationCenter.default
        let observer = center.addObserver(forName: UserDefaults.didChangeNotification,
                                          object: UserDefaults.standard, queue: nil) { _ in
            if Thread.isMainThread { Issue.record("Learning wrote defaults") }
        }
        defer { center.removeObserver(observer) }
        var choices = BriefLearning()
        for topic in BriefTopic.allCases {
            choices.topic = topic
            choices[topic] = .deeper
            let view = BriefLessonsView(choices: .constant(choices), book: book)
            let host = NSHostingView(rootView: view.frame(width: 400))
            #expect(host.fittingSize.height > 100)
        }
        #expect(store.chatModel == model)
        #expect(spy.calls == calls)
    }
}
