import Foundation
import Testing
@testable import AuraKit

/// The Trust Ledger in the Observer (T8): the Changes view's records, diff, Undo with its confirmation,
/// corrections and the integrity badge.
@MainActor
struct ChangesTests {
    private let decoder: JSONDecoder = {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }()

    @Test func aChangeRecordIsReadAsTheServerListsIt() throws {
        let json = #"{"changes": [{"ts": "2026-12-04T23:00:00+00:00", "event": "agent_change", "actor": "neo", "id": "c-1", "path": "Wisdom/a.md", "kind": "changed", "before_sha256": "aa", "after_sha256": "bb", "lines_before": 3, "lines_after": 5, "by": "neo", "session": "h-1", "tickets": ["T1"], "approval": "Neo (High belief)", "prev": "x", "flag": "wrong file", "earlier_expired": false, "followed_by": null}]}"#
        struct Reply: Decodable { let changes: [ChangeRecord] }
        let change = try decoder.decode(Reply.self, from: Data(json.utf8)).changes[0]
        #expect(change.id == "c-1" && change.linesAfter == 5 && change.flag == "wrong file")
        #expect(change.summary == "changed · 3 → 5 lines · by neo (approved himself) · h-1")
    }

    @Test func theDiffShowsWhatWentAndWhatCame() {
        #expect(ChangeDiff.lines("a\nb\nc\n", "a\nB\nc\nd\n") == [.same("a"), .removed("b"), .added("B"), .same("c"), .added("d")])
        #expect(ChangeDiff.lines(nil, "new\n") == [.added("new")])
        #expect(ChangeDiff.lines("gone\n", nil) == [.removed("gone")])
    }

    @Test func theBadgeSaysIntactOrWhereItBroke() throws {
        #expect(IntegrityReport(intact: true).badge == "Ledger intact")
        let broken = try decoder.decode(IntegrityReport.self, from: Data(#"{"intact": false, "chained": 4, "before_chain": 0, "broken_at": {"line": 5, "ts": "", "why": "it doesn't link"}, "neo_logs": {"files": 1, "chained": 2, "broken": []}}"#.utf8))
        #expect(broken.badge == "Ledger broken at entry 5")
        let neo = try decoder.decode(IntegrityReport.self, from: Data(#"{"intact": false, "chained": 4, "broken_at": null, "neo_logs": {"broken": [{"session": "h-1"}]}, "ledgers": {"broken": []}}"#.utf8))
        #expect(neo.badge == "Ledger broken: Neo_Logs")
    }

    @Test func anUndoOverALaterChangeWaitsForTheUserToConfirmWhatTheySaw() async {
        let fake = FakeTransport()
        fake.ledgerChanges = [ChangeRecord(id: "c-1", ts: "2026-12-04T23:00:00+00:00", path: "a.md", kind: "changed", actor: "aura")]
        fake.integrityReport = IntegrityReport(intact: true)
        fake.undoConflicts = 1
        let store = ChangesStore()
        store.transport = fake
        await store.load()
        #expect(store.changes.count == 1 && store.integrity?.intact == true)

        await store.undo("c-1")
        #expect(store.conflict?.current == "newer\n" && store.conflict?.currentSha256 == "abc")
        await store.confirmUndo()
        #expect(store.conflict == nil && store.error == nil)
        #expect(fake.ledgerCalls.filter { $0.hasPrefix("undo") } == ["undo c-1 confirm=-", "undo c-1 confirm=abc"])
    }

    @Test func flagCorrectAndFiltersGoToTheServer() async {
        let fake = FakeTransport()
        let store = ChangesStore()
        store.transport = fake
        store.actor = "neo"
        store.path = "Wisdom/"
        await store.flag("c-1", note: "wrong")
        await store.correct(text: "Not Wisdom/", scope: "neo", fence: "Wisdom/**", changes: ["c-1"])
        #expect(fake.ledgerCalls.contains("flag c-1 wrong"))
        #expect(fake.ledgerCalls.contains("correct neo Wisdom/** c-1"))
        #expect(fake.ledgerCalls.contains("changes actor=neo session= path=Wisdom/"))
    }

    /// Code review, Phase 2: a conflict on Edit is never confirmed as an Undo, and Edit refuses a binary file.
    @Test func anEditConflictIsNotAnUndoAndABinaryFileIsNotEdited() async {
        let fake = FakeTransport()
        fake.editConflict = true
        fake.ledgerDetail = ChangeDetail(change: ChangeRecord(id: "c-1", ts: "", path: "img.png", kind: "created", actor: "neo"),
                                         earlier: nil, current: nil, currentSha256: "beef")
        let store = ChangesStore()
        store.transport = fake
        await store.edit("c-1", content: "mine", expectedSha256: "old")
        #expect(store.conflict?.action == .edit)
        await store.confirmUndo()
        #expect(!fake.ledgerCalls.contains { $0.hasPrefix("undo") })
        #expect(await store.editable("c-1") == nil && store.error?.contains("isn't text") == true)
    }
}
