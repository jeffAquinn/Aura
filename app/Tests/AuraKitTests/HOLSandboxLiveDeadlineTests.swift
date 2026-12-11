import Foundation
import Testing
@testable import AuraKit

/// Live, and five minutes long: the app's own client, store and clock against a stand-in server that
/// keeps the job `running` and, near the deadline, answers a read by trickling bytes for ever (Aura's
/// post-build ruling on S6: an in-flight GET near the deadline, through the production transport).
/// It runs only when AURA_LIVE_SANDBOX_PORT names that server; never against the user's own.
enum LiveSandboxDeadline {
    static let port = ProcessInfo.processInfo.environment["AURA_LIVE_SANDBOX_PORT"].flatMap(Int.init)
}

@MainActor
@Suite struct HOLSandboxLiveDeadlineTests {
    @Test(.enabled(if: LiveSandboxDeadline.port != nil), .timeLimit(.minutes(7)))
    func theAppStopsWaitingByFiveMinutesWithAReadInFlight() async throws {
        let port = try #require(LiveSandboxDeadline.port)
        let client = AuraClient(port: port, token: "stand-in")
        let store = HOLStore(transport: { client })  // the real clock
        let session = "h-5e600002"
        let started = Date()
        await store.checkSandboxAgain(session)
        #expect(store.sandboxChecks[session] == .waiting(job: "0123456789ab"))
        await store.sandboxWaits[session]?.value
        let took = Date().timeIntervalSince(started)
        print("LIVE the wait ended after \(String(format: "%.2f", took)) s as \(String(describing: store.sandboxChecks[session]))")
        #expect(store.sandboxChecks[session] == .timedOut(job: "0123456789ab"))
        #expect(took >= 299 && took <= 303)  // by five minutes, with the last read abandoned
        #expect(store.sandboxChecks[session]?.busy == false)  // the button is the user's again
    }
}
