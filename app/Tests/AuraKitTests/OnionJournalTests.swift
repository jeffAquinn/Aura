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
