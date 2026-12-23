import AppKit
@testable import AuraKit
import SwiftUI
import Testing
@testable import AuraUI

/// The Observer's Security page (Security T6), drawn the way the app draws it.
@MainActor
struct SecurityCaseViewTests {
    private func list() throws -> SecurityCaseList {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let reply = #"""
        {"state": "active", "cases": [{"id": "0a1b2c3d", "file": "Projects/**report**\\u{202e} [x](http:example.invalid).md", "present": true,
          "flagged": "2026-12-23T18:04:11Z", "source": "You flagged this file. Aura holds its exact content, and whatever is at its place.",
          "affected": {"known": true, "work": [{"kind": "Conversation", "count": 1}, {"kind": "Developer job", "count": 2}]},
          "stops": {"confirmed": [{"kind": "Developer job", "count": 1}], "pending": [{"kind": "Developer job", "count": 1}],
                    "uncertain": [{"kind": "Conversation", "count": 1}]},
          "blocked_outputs": {"count": 3, "files": ["_scratch/summary.md"]},
          "sends": {"confirmed": [{"destination": "model:anthropic", "count": 2}], "possible": [{"destination": "engine:openai", "count": 1}],
                    "failed": [], "note": "Only sends Aura made and recorded are listed. An empty list is not proof."},
          "sync": {"state": "likely", "note": "The Vault is in a folder that sync programs usually copy."},
          "earlier_use": "Reads from before Aura kept records of file use are unknown.",
          "remaining_access": [{"name": "HOL Terminal", "note": "Your own shell has the whole Vault mounted and writable."}]}]}
        """#
        return try decoder.decode(SecurityCaseList.self, from: Data(reply.utf8))
    }

    @Test func theLinesSayWhatWasStoppedWhatWaitsAndWhatIsWithheld() throws {
        let one = try list().cases[0]
        #expect(SecurityCaseCard.stops(one.stops) == [
            "Stopped: Developer job (1)", "Told to stop, not yet ended: Developer job (1)",
            "Could not be told to stop: Conversation (1). Aura tries again.",
        ])
        #expect(SecurityCaseCard.outputs(one.blockedOutputs) == [
            "3 files written from it are on record. Aura withholds what was written; a file changed since then isn't told apart here.",
            "_scratch/summary.md", "and 2 more, not listed or no longer in the Vault",
        ])
        let none = SecurityCase.Stops(confirmed: [], pending: [], uncertain: [])
        #expect(SecurityCaseCard.stops(none) == ["No stop is on record for this case."])  // not "nothing was running"
        let others = SecurityCaseList(state: .active, cases: try list().cases, otherStops: [SecurityCase.Count(kind: "Build", count: 2)])
        #expect(SecurityCaseView.summary(others) == "1 file is held · 2 other stops on record, from an earlier case or shared content")
        #expect(SecurityCaseCard.sends("Confirmed", one.sends.confirmed) == ["Confirmed: model:anthropic (2)"])
        #expect(SecurityCaseView.summary(try list()) == "1 file is held")
        #expect(SecurityCaseView.summary(SecurityCaseList(state: .unavailable)) == "The hold records can't be read")
    }

    /// Covered until the user presses Show; shown, a name is plain text (its Markdown marks and its
    /// link are drawn as written); leaving the page drops it.
    @Test func thePageIsCoveredUntilAskedAndDrawsNamesAsPlainText() throws {
        let window = NSWindow(contentRect: CGRect(x: 0, y: 0, width: 760, height: 620), styleMask: [.titled],
                              backing: .buffered, defer: false)
        window.appearance = NSAppearance(named: .aqua)
        let covered = SecurityCaseStore()
        let shown = SecurityCaseStore()
        shown.list = try list()
        shown.hidden = false
        #expect(covered.hidden && covered.list.cases.isEmpty)
        #expect(shown.list.cases[0].title.contains("**report**"))  // as written: nothing reads it as Markdown
        for (name, store) in [("security-covered", covered), ("security-case", shown)] {
            let host = NSHostingView(rootView: SecurityCaseView(store: store).frame(width: 760, height: 620))
            window.contentView = host
            host.layoutSubtreeIfNeeded()
            guard let rep = host.bitmapImageRepForCachingDisplay(in: host.bounds) else { Issue.record("no bitmap"); return }
            host.cacheDisplay(in: host.bounds, to: rep)
            try? rep.representation(using: .png, properties: [:])?.write(to: SnapshotTests.outDir.appending(path: "\(name).png"))
        }
        #expect(shown.hide() || shown.list.cases.isEmpty)  // leaving the page drops it, if it hasn't already
        #expect(shown.hidden && shown.list.cases.isEmpty)
    }
}
