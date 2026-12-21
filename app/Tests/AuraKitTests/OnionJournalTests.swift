import Foundation
import Testing
@testable import AuraKit

struct OnionJournalTests {
    private func inFolder(_ body: (URL) throws -> Void) throws {
        let folder = FileManager.default.temporaryDirectory.appending(path: "onion-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: folder) }
        try body(folder)
    }

    @Test func savesPrivatelyAndReadsBack() throws {
        try inFolder { folder in
            let journal = OnionJournal(file: folder.appending(path: "a/journal.json"))
            #expect(try journal.load() == .init())
            try journal.save(#"{"a":1}"#)
            #expect(try journal.load().json == #"{"a":1}"#)
            let mode = try FileManager.default.attributesOfItem(atPath: journal.file.path)[.posixPermissions] as? Int
            #expect(mode == 0o600)
        }
    }

    @Test func refusesWhatIsNotAJournalAndKeepsTheOldOne() throws {
        try inFolder { folder in
            let journal = OnionJournal(file: folder.appending(path: "journal.json"))
            try journal.save(#"{"a":1}"#)
            #expect(throws: OnionJournal.Failure.notAnObject) { try journal.save("[1]") }
            #expect(throws: OnionJournal.Failure.tooLarge) {
                try journal.save("{\"a\":\"" + String(repeating: "x", count: OnionJournal.maxBytes) + "\"}")
            }
            #expect(try journal.load().json == #"{"a":1}"#)
        }
    }

    @Test func anUnreadableFileIsMovedAsideNotLost() throws {
        try inFolder { folder in
            let journal = OnionJournal(file: folder.appending(path: "journal.json"))
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            try Data("{\"a\":".utf8).write(to: journal.file)
            let loaded = try journal.load()
            #expect(loaded.json == nil)
            let left = try FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)
            #expect(left.count == 1 && left[0].lastPathComponent.hasPrefix("onion-journal.unreadable-"))
            #expect(loaded.movedAside == left[0].lastPathComponent)
            #expect(try Data(contentsOf: left[0]) == Data("{\"a\":".utf8))
        }
    }
}

@MainActor
struct OnionCaptureTests {
    @Test func capturesOnlyCompletedLearningTurns() async throws {
        let folder = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: folder) }
        let journal = OnionJournal(file: folder.appending(path: "journal.json"))
        let saved = #"{"interests":["Art","Math"],"activeInterest":"Math","selectedLayer":"l2"}"#
        try journal.save(saved)
        let store = ChatStore()
        store.growthJournal = journal
        let reply: [AuraEvent] = [.text("Great work."), .done]
        store.transport = FakeTransport(chat: [
            reply, reply, reply, [.text("Partial"), .stopped(partial: true), .done],
            [.error("Failed"), .done], reply, reply
        ])
        for text in ["How do I learn to paint?", "I learned about Art and Math.", "I learned my secret key.",
                     "I learned how to shade.", "I finished a drawing.", "I finished an Art portfolio. I’ve learned how to frame it.",
                     "Thanks! I finally figured out fractions. Other chat content."] {
            #expect(store.send(text))
            await store.turnTask?.value
        }
        let events = try journal.pendingGrowth()
        #expect(events.count == 2)
        guard events.count == 2 else { return }
        #expect(events[0]["interest"] == "Art")
        #expect(events[0]["layer"] == "l1")
        #expect(events[0]["project"] == "an Art portfolio")
        #expect(events[0]["lesson"] == "I've learned how to frame it")
        #expect(events[1]["interest"] == "Math")
        #expect(events[1]["layer"] == "l2")
        #expect(events[1]["lesson"] == "I finally figured out fractions")
        let receipt = try JSONEncoder().encode(["logs": [events[0]]])
        try journal.acknowledgeGrowth(in: String(decoding: receipt, as: UTF8.self))
        #expect(try journal.pendingGrowth() == [events[1]])
        try journal.save(#"{"interests":["Art"],"activeInterest":"Art","autoGrowth":false}"#)
        #expect(try journal.moment("I learned how to paint.", id: UUID()) == nil)
    }
}
