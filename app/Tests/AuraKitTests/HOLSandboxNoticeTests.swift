import Foundation
import Testing
@testable import AuraKit

/// S6d (docker-sandboxes-s6.md, revision 3): the notice above the HOL Terminal's output and the
/// launch sentence. Cases 20 to 23.
@MainActor
@Suite struct HOLSandboxNoticeTests {
    private let session = "h-0000000c"

    private func state(tool: Bool = true, link: Bool = true, installed: Bool = true, journal: Bool = false,
                       reason: String = "the removal couldn't be confirmed", report: String = "") -> HOLSandboxState {
        HOLSandboxState(installed: installed, tool: tool, keychainLink: link,
                        journals: journal ? [.init(session: session, state: "removing", reason: reason, name: "aura-\(session)",
                                                   report: report, at: "", job: "j1", jobState: report.isEmpty ? "" : "done")] : [])
    }

    @Test func aCleanStateShowsNothing() {
        #expect(HOLSandboxNotice.make(state: nil, checks: [:]).rows.isEmpty)
        #expect(HOLSandboxNotice.make(state: state(), checks: [:]).rows.isEmpty)
        #expect(HOLSandboxNotice.make(state: state(tool: false, link: false), checks: [:]).rows.isEmpty)  // the tool is off
        #expect(HOLSandboxNotice.make(state: state(link: false, installed: false), checks: [:]).rows.isEmpty)
    }

    @Test func aJournalIsShownWithItsReasonItsReportAndCheckAgainWhateverTheSwitchSays() {
        for tool in [true, false] {
            let notice = HOLSandboxNotice.make(state: state(tool: tool, journal: true, report: "kept: the removal couldn't be confirmed"),
                                               checks: [:])
            #expect(notice.rows.count == 1)
            let row = notice.rows[0]
            #expect(row.text == "A sandbox of session h-0000000c wasn't cleaned up: the removal couldn't be confirmed. "
                    + "The sandbox tool is closed until it is.")
            #expect(row.report == "kept: the removal couldn't be confirmed" && row.status == nil)
            #expect(row.control == .checkAgain(session: session, enabled: true))
        }
        // No reason recorded: the journal's state stands in for it; no report yet: none is shown.
        let bare = HOLSandboxNotice.make(state: state(journal: true, reason: ""), checks: [:]).rows[0]
        #expect(bare.text.contains("wasn't cleaned up: removing.") && bare.report == nil)
    }

    /// Code review: a call writes its journal before it runs. That journal is the call's own, not a
    /// kept one: no row, no Check again, and its job is not joined.
    @Test func theJournalOfACallStillRunningIsNotShown() async {
        let running = HOLSandboxState(installed: true, tool: true, keychainLink: true,
                                      journals: [.init(session: session, state: "running", name: "aura-\(session)", active: true)])
        #expect(HOLSandboxNotice.make(state: running, checks: [:]).rows.isEmpty)
        let recovering = HOLSandboxState(installed: true, tool: true, keychainLink: true,
                                         journals: [.init(session: session, state: "running", job: "recovery-1",
                                                          jobState: "running", active: true)],
                                         jobs: [.init(session: session, job: "recovery-1", jobState: "running")])
        let store = HOLStore(transport: { nil })
        store.absorbSandbox(recovering)
        #expect(store.sandboxChecks.isEmpty && store.sandboxWaits.isEmpty)
        // The same journal once its call has ended (`active` false, or a server that sends none) is kept.
        for active in [false, nil] as [Bool?] {
            let kept = HOLSandboxState(installed: true, tool: true, keychainLink: true,
                                       journals: [.init(session: session, state: "removing", active: active)])
            #expect(HOLSandboxNotice.make(state: kept, checks: [:]).rows.count == 1)
        }
    }

    @Test func aMissingKeychainLinkIsSaidOnlyWithTheToolOn() {
        let rows = HOLSandboxNotice.make(state: state(link: false), checks: [:]).rows
        #expect(rows.map(\.text) == ["The sandbox tool can't read your Docker sign-in: Aura's sandbox home has no keychain link. "
                                     + "A refused call prints the two commands that add it."])
        #expect(rows[0].control == .none && rows[0].report == nil && rows[0].status == nil)
        // A journal and a missing link: both, the journal first.
        let both = HOLSandboxNotice.make(state: state(link: false, journal: true), checks: [:]).rows
        #expect(both.count == 2 && both[0].control == .checkAgain(session: session, enabled: true) && both[1].control == .none)
    }

    @Test func theStatusLineFollowsTheAppsOwnStateAndTheButtonIsOffOnlyWhileItWorks() {
        func row(_ check: HOLSandboxCheck?) -> HOLSandboxNotice.Row {
            HOLSandboxNotice.make(state: state(journal: true), checks: check.map { [session: $0] } ?? [:]).rows[0]
        }
        #expect(row(nil).status == nil && row(nil).control == .checkAgain(session: session, enabled: true))
        for busy in [HOLSandboxCheck.starting, .waiting(job: "j1")] {
            #expect(row(busy).status == "Checking…" && row(busy).control == .checkAgain(session: session, enabled: false))
        }
        let timedOut = row(.timedOut(job: "j1"))
        #expect(timedOut.status == "Still checking. Press Check again to look once more.")
        #expect(timedOut.control == .checkAgain(session: session, enabled: true))
        let refused = row(.failed(job: nil, message: "Docker Sandboxes isn't installed"))
        #expect(refused.status == "Check again didn't run: Docker Sandboxes isn't installed")
        let unanswered = row(.failed(job: "j1", message: "Aura is offline. Please check your connection."))
        #expect(unanswered.status == "Aura's server didn't answer: Aura is offline. Please check your connection. "
                + "The check may still be running. Press Check again to look once more.")
        #expect(refused.control == .checkAgain(session: session, enabled: true) && unanswered.control == refused.control)
        let finished = row(.finished(job: "j1", report: "kept: busy"))  // the row's own report says how it went
        #expect(finished.status == nil && finished.control == .checkAgain(session: session, enabled: true))
    }

    @Test func aFinishedCheckWhoseJournalIsGoneShowsItsReportUntilClosedOrCheckedAgain() async {
        let done = HOLSandboxNotice.make(state: state(), checks: [session: .cleaned(job: "j1", report: "removed")]).rows
        #expect(done.map(\.text) == ["The sandbox of session h-0000000c is cleaned up: removed."])
        #expect(done[0].control == .close(session: session))
        // Any other state without a journal shows nothing: there is no row to hang it on.
        #expect(HOLSandboxNotice.make(state: state(), checks: [session: .timedOut(job: "j1")]).rows.isEmpty)
        // Code review: a check that ended "kept" is never read as cleaned up, even once its journal
        // leaves the list for another reason (a server restarted without `sbx` lists none).
        let keptReport = HOLSandboxCheck.finished(job: "j1", report: "kept: the removal couldn't be confirmed")
        #expect(HOLSandboxNotice.make(state: state(), checks: [session: keptReport]).rows.isEmpty)
        #expect(HOLSandboxNotice.make(state: state(installed: false), checks: [session: keptReport]).rows.isEmpty)

        let clock = FakeSandboxClock()
        let transport = SandboxTransport(clock: clock)
        let gone = HOLSandboxState(installed: true, tool: true, keychainLink: true, journals: [],
                                   jobs: [.init(session: session, job: "j1", jobState: "done", report: "removed")])
        transport.rest = { _ in .state(gone) }
        let store = HOLStore(transport: { transport }, sandboxClock: clock)
        await store.checkSandboxAgain(session)
        await store.sandboxWaits[session]?.value
        #expect(store.sandboxNotice.rows.map(\.control) == [.close(session: session)])
        store.closeSandboxCheck(session)
        #expect(store.sandboxNotice.rows.isEmpty)
        await store.checkSandboxAgain(session)  // a new check replaces the line while it runs
        await store.sandboxWaits[session]?.value
        #expect(store.sandboxNotice.rows.count == 1)
        transport.postGate = SandboxGate()
        let press = Task { await store.checkSandboxAgain(session) }
        for _ in 0..<50 { await Task.yield() }
        #expect(store.sandboxNotice.rows.isEmpty)  // starting: the old line is gone
        transport.postGate?.release()
        await press.value
    }

    @Test func theLaunchSentenceIsInBothTextsOnlyWithTheToolOn() {
        let sentence = "Commands the agents send to the sandbox run in a Docker microVM on this Mac, with no network and a "
            + "read-only copy of the session's files."
        #expect(NeoSessionLaunchPrompt.sandboxSentence == sentence)
        let on = NeoSessionLaunchPrompt.message(vault: nil, sandbox: true)
        let off = NeoSessionLaunchPrompt.message(vault: nil)
        #expect(on.contains("to Anthropic or OpenAI. " + sentence + " Changes reach the Vault"))  // after what leaves this Mac
        #expect(!off.contains("microVM") && off == on.replacingOccurrences(of: " " + sentence, with: ""))
        let card = NeoSessionLaunchPrompt.blueprintStart(sandbox: true)
        #expect(card == "Create starts on Claude Code at Low belief, in a no-network Docker container on a copy of your Vault. "
                + sentence + " Does this capture your intent?")
        #expect(NeoSessionLaunchPrompt.blueprintStart(sandbox: false)
                == "Create starts on Claude Code at Low belief, in a no-network Docker container on a copy of your Vault. "
                + "Does this capture your intent?")
    }
}
