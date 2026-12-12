import Foundation
import Testing
@testable import AuraKit

/// S6c (docker-sandboxes-s6.md, revision 3): Check again in the store, cases 8 to 19. Every test runs
/// on a clock that moves only when the wait sleeps or a request is said to take time, so the 2
/// seconds, the 10 and the 5 minutes are counted and nothing waits.
final class FakeSandboxClock: HOLSandboxClock, @unchecked Sendable {
    private let lock = NSLock()
    private var time: TimeInterval = 0
    private var slept: [TimeInterval] = []

    func now() -> TimeInterval { lock.withLock { time } }
    var sleeps: [TimeInterval] { lock.withLock { slept } }
    func sleep(_ seconds: TimeInterval) async {
        lock.withLock { time += seconds; slept.append(seconds) }
        await Task.yield()
    }
    /// A request took this long.
    func pass(_ seconds: TimeInterval) { lock.withLock { time += seconds } }
}

@MainActor
final class SandboxGate {
    private var open: Bool
    private var waiting: [CheckedContinuation<Void, Never>] = []
    init(open: Bool = false) { self.open = open }
    func pass() async {
        if open { return }
        await withCheckedContinuation { waiting.append($0) }
    }
    func release() {
        open = true
        waiting.forEach { $0.resume() }
        waiting = []
    }
}

final class SandboxTransport: AuraTransport, @unchecked Sendable {
    enum Read {
        case state(HOLSandboxState)
        case fail
        /// Never answers: the request's own timeout ends it.
        case hang
        /// Answers after this many seconds.
        case slow(TimeInterval, HOLSandboxState)
    }

    let clock: FakeSandboxClock
    @MainActor var script: [Read] = []
    /// What every read after the script gets (by its number, from 0).
    @MainActor var rest: (Int) -> Read = { _ in .fail }
    @MainActor var reads = 0
    @MainActor var timeouts: [TimeInterval] = []
    @MainActor var readGate: SandboxGate?
    /// Which reads wait at the gate (by number).
    @MainActor var gated: (Int) -> Bool = { _ in true }
    @MainActor var posts: [String] = []
    @MainActor var postAnswers: [Result<String, Error>] = []
    @MainActor var postGate: SandboxGate?

    init(clock: FakeSandboxClock) { self.clock = clock }

    func chat(_ text: String) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func approve(_ approvals: [Bool]) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func newConversation() async throws {}
    func warmup() async throws {}
    func health() async throws -> Health { throw URLError(.notConnectedToInternet) }
    func hol() async throws -> HOLOverview { holTestOverview() }

    @MainActor func holSandbox(timeout: TimeInterval) async throws -> HOLSandboxState {
        let number = reads
        reads += 1
        timeouts.append(timeout)
        let read = script.isEmpty ? rest(number) : script.removeFirst()
        if gated(number) { await readGate?.pass() }
        switch read {
        case let .state(state): return state
        case .fail: throw URLError(.cannotConnectToHost)
        case .hang:
            clock.pass(timeout)
            throw URLError(.timedOut)
        case let .slow(seconds, state):
            if seconds >= timeout {
                clock.pass(timeout)
                throw URLError(.timedOut)
            }
            clock.pass(seconds)
            return state
        }
    }

    @MainActor func checkHOLSandboxAgain(_ session: String) async throws -> String {
        posts.append(session)
        await postGate?.pass()
        return try (postAnswers.isEmpty ? .success("j1") : postAnswers.removeFirst()).get()
    }
}

private let S = "h-0000000c"

/// The journal is still there and its latest job is `job`.
private func kept(_ job: String, _ jobState: String, report: String = "", others: [HOLSandboxState.Job] = []) -> HOLSandboxState {
    HOLSandboxState(installed: true, tool: true, keychainLink: true,
                    journals: [.init(session: S, state: "removing", reason: "the removal couldn't be confirmed",
                                     name: "aura-\(S)", report: report, at: "", job: job, jobState: jobState)],
                    jobs: [.init(session: S, job: job, jobState: jobState, report: report)] + others)
}

/// Cleanup succeeded: the journal is gone and the job stays by its id.
private func cleaned(_ job: String, report: String = "removed") -> HOLSandboxState {
    HOLSandboxState(installed: true, tool: true, keychainLink: true, journals: [],
                    jobs: [.init(session: S, job: job, jobState: "done", report: report)])
}

@MainActor
@Suite struct HOLSandboxCheckTests {
    private func make() -> (HOLStore, SandboxTransport, FakeSandboxClock) {
        let clock = FakeSandboxClock()
        let transport = SandboxTransport(clock: clock)
        return (HOLStore(transport: { transport }, sandboxClock: clock), transport, clock)
    }

    private func settle() async { for _ in 0..<50 { await Task.yield() } }

    @Test func aPressPostsOnceAndPollsTheReturnedJobEveryTwoSeconds() async {
        let (store, transport, clock) = make()
        transport.script = [.state(kept("j1", "running")), .state(kept("j1", "running")), .state(cleaned("j1"))]
        await store.checkSandboxAgain(S)
        #expect(store.sandboxChecks[S] == .waiting(job: "j1"))
        await store.sandboxWaits[S]?.value
        #expect(transport.posts == [S] && transport.reads == 3)
        #expect(clock.sleeps == [2, 2] && transport.timeouts == [10, 10, 10])
        #expect(store.sandboxChecks[S] == .cleaned(job: "j1", report: "removed"))
        #expect(store.sandbox == cleaned("j1"))  // the state from that same GET
    }

    @Test func anotherJobOnTheSameSessionDoesntEndTheWait() async {
        let (store, transport, _) = make()
        let other = HOLSandboxState.Job(session: S, job: "recovery-9", jobState: "done", report: "kept: busy")
        transport.script = [.state(kept("j1", "running", others: [other])), .state(cleaned("j1"))]
        await store.checkSandboxAgain(S)
        await store.sandboxWaits[S]?.value
        #expect(transport.reads == 2 && store.sandboxChecks[S] == .cleaned(job: "j1", report: "removed"))
    }

    @Test func theSessionIsReservedBeforeThePostAnswers() async {
        let (store, transport, _) = make()
        transport.postGate = SandboxGate()
        transport.rest = { _ in .state(kept("j1", "running")) }
        let press = Task { await store.checkSandboxAgain(S) }
        await settle()
        #expect(store.sandboxChecks[S] == .starting && store.sandboxChecks[S]?.busy == true)
        await store.checkSandboxAgain(S)  // a second press, while the POST is in flight
        #expect(transport.posts == [S])
        await store.refreshSandbox()  // a state read that shows the session's job running
        #expect(store.sandboxChecks[S] == .starting && store.sandboxWaits[S] == nil && transport.reads == 1)
        transport.rest = { _ in .state(cleaned("j1")) }
        transport.postGate?.release()
        await press.value
        await store.sandboxWaits[S]?.value
        #expect(transport.posts == [S] && transport.reads == 2)  // one loop, one read
        #expect(store.sandboxChecks[S] == .cleaned(job: "j1", report: "removed"))
    }

    @Test func aPressWhileWaitingSendsNoPostAndStartsNoSecondLoop() async {
        let (store, transport, _) = make()
        transport.readGate = SandboxGate()
        transport.rest = { _ in .state(cleaned("j1")) }
        await store.checkSandboxAgain(S)
        await settle()
        #expect(store.sandboxChecks[S] == .waiting(job: "j1") && store.sandboxChecks[S]?.busy == true && transport.reads == 1)
        await store.checkSandboxAgain(S)
        await settle()
        #expect(transport.posts == [S] && transport.reads == 1)
        transport.readGate?.release()
        await store.sandboxWaits[S]?.value
        #expect(transport.reads == 1 && store.sandboxChecks[S] == .cleaned(job: "j1", report: "removed"))
    }

    @Test func aRunningJobTheAppDidntStartIsJoinedWithoutAPost() async {
        let (store, transport, _) = make()
        transport.script = [.state(kept("recovery-1", "running"))]  // the read at refresh
        transport.rest = { _ in .state(cleaned("recovery-1")) }
        let gate = SandboxGate(open: true)
        transport.readGate = gate
        await store.refreshSandbox()
        #expect(store.sandboxChecks[S] == .waiting(job: "recovery-1") && transport.posts.isEmpty)
        let first = store.sandboxWaits[S]
        store.absorbSandbox(kept("recovery-1", "running"))  // a second such read during the wait
        #expect(store.sandboxWaits[S] == first)
        await first?.value
        #expect(transport.posts.isEmpty && transport.reads == 2)
        #expect(store.sandboxChecks[S] == .cleaned(job: "recovery-1", report: "removed"))
    }

    @Test func fiveMinutesOfRunningEndTheWaitAndThatJobIsNotJoinedAgain() async {
        let (store, transport, clock) = make()
        transport.rest = { _ in .state(kept("j1", "running")) }
        await store.checkSandboxAgain(S)
        await store.sandboxWaits[S]?.value
        #expect(store.sandboxChecks[S] == .timedOut(job: "j1") && store.sandboxChecks[S]?.busy == false)
        #expect(clock.now() == 300 && transport.reads == 150)
        store.absorbSandbox(kept("j1", "running"))  // a later read: the same job still runs
        await settle()
        #expect(store.sandboxChecks[S] == .timedOut(job: "j1") && transport.reads == 150)
        store.absorbSandbox(cleaned("j1"))  // a later read: it ended
        #expect(store.sandboxChecks[S] == .cleaned(job: "j1", report: "removed"))
    }

    @Test func aPressAfterATimeoutWaitsOnWhateverJobThePostReturns() async {
        for returned in ["j1", "j2"] {  // the old job still runs, or the server started a new one
            let (store, transport, clock) = make()
            transport.rest = { _ in .state(kept("j1", "running")) }
            await store.checkSandboxAgain(S)
            await store.sandboxWaits[S]?.value
            #expect(store.sandboxChecks[S] == .timedOut(job: "j1"))
            transport.postAnswers = [.success(returned)]
            transport.rest = { number in number < 152 ? .state(kept(returned, "running")) : .state(cleaned(returned)) }
            await store.checkSandboxAgain(S)
            #expect(store.sandboxChecks[S] == .waiting(job: returned))
            await store.sandboxWaits[S]?.value
            #expect(transport.posts == [S, S] && store.sandboxChecks[S] == .cleaned(job: returned, report: "removed"))
            #expect(clock.now() == 304)  // a new five minutes began at the press
        }
    }

    @Test func aFailedPostIsShownAndThePressCanBeMadeAgain() async {
        let (store, transport, _) = make()
        transport.postAnswers = [.failure(AuraClientError.http(status: 409, message: "Docker Sandboxes isn't installed"))]
        await store.checkSandboxAgain(S)
        #expect(store.sandboxChecks[S] == .failed(job: nil, message: "Docker Sandboxes isn't installed"))
        #expect(store.sandboxChecks[S]?.busy == false && store.sandboxWaits[S] == nil && transport.reads == 0)
        transport.rest = { _ in .state(cleaned("j1")) }
        await store.checkSandboxAgain(S)
        await store.sandboxWaits[S]?.value
        #expect(transport.posts == [S, S] && store.sandboxChecks[S] == .cleaned(job: "j1", report: "removed"))
    }

    @Test func onlyAShortRefusalIsShownInTheServersOwnWords() {
        let refused = AuraClientError.http(status: 409, message: "Docker Sandboxes isn't installed")
        #expect(HOLStore.sandboxFailure(refused) == "Docker Sandboxes isn't installed")
        let page = AuraClientError.http(status: 500, message: "Traceback (most recent call last):\n  File \"/Users/x/server.py\"")
        #expect(HOLStore.sandboxFailure(page) == FriendlyMessage.describe(page) && !HOLStore.sandboxFailure(page).contains("Traceback"))
        let long = AuraClientError.http(status: 409, message: String(repeating: "x", count: 201))
        #expect(HOLStore.sandboxFailure(long) == FriendlyMessage.describe(long))
        let signedOut = AuraClientError.http(status: 401, message: "bad token")
        #expect(HOLStore.sandboxFailure(signedOut) == FriendlyMessage.describe(signedOut))
    }

    @Test func threeFailedReadsInARowEndTheWaitAndThatJobIsNotJoinedAgain() async {
        let (store, transport, _) = make()
        transport.script = [.fail, .fail, .state(kept("j1", "running")), .fail, .fail, .fail]
        await store.checkSandboxAgain(S)
        await store.sandboxWaits[S]?.value
        guard case let .failed(job, message) = store.sandboxChecks[S] else { Issue.record("not failed"); return }
        #expect(job == "j1" && !message.isEmpty && transport.reads == 6)  // one or two in a row were skipped
        store.absorbSandbox(kept("j1", "running"))
        await settle()
        #expect(store.sandboxChecks[S] == .failed(job: "j1", message: message) && transport.reads == 6)
        store.absorbSandbox(cleaned("j1", report: "removed"))
        #expect(store.sandboxChecks[S] == .cleaned(job: "j1", report: "removed"))
        // From `failed`, a press POSTs.
        let (again, wire, _) = make()
        wire.script = [.fail, .fail, .fail]
        wire.rest = { _ in .state(cleaned("j1")) }
        await again.checkSandboxAgain(S)
        await again.sandboxWaits[S]?.value
        await again.checkSandboxAgain(S)
        await again.sandboxWaits[S]?.value
        #expect(wire.posts == [S, S] && again.sandboxChecks[S] == .cleaned(job: "j1", report: "removed"))
    }

    @Test func theDeadlineHoldsThroughRequestsThatFailOrNeverAnswer() async {
        // A read that never answers is given up after 10 seconds, and skipped.
        var (store, transport, clock) = make()
        transport.script = [.hang]
        transport.rest = { _ in .state(cleaned("j1")) }
        await store.checkSandboxAgain(S)
        await store.sandboxWaits[S]?.value
        #expect(transport.timeouts.first == 10 && clock.now() == 12)
        #expect(store.sandboxChecks[S] == .cleaned(job: "j1", report: "removed"))

        // Two failures and a success, over and over: never three in a row, so only the deadline ends it.
        (store, transport, clock) = make()
        transport.rest = { number in number % 3 == 2 ? .state(kept("j1", "running")) : .fail }
        await store.checkSandboxAgain(S)
        await store.sandboxWaits[S]?.value
        #expect(store.sandboxChecks[S] == .timedOut(job: "j1") && clock.now() == 300)

        // Slow reads: none is given longer than the time left, and one in flight at the deadline is abandoned.
        (store, transport, clock) = make()
        transport.rest = { _ in .slow(9, kept("j1", "running")) }
        await store.checkSandboxAgain(S)
        await store.sandboxWaits[S]?.value
        #expect(store.sandboxChecks[S] == .timedOut(job: "j1") && clock.now() == 300)
        #expect((transport.timeouts.last ?? 10) < 9 && transport.timeouts.allSatisfy { $0 <= 10 })
    }

    @Test func aServerThatNoLongerKnowsTheJobEndsTheWaitAndARunningJobIsJoined() async {
        var (store, transport, _) = make()
        transport.script = [.state(HOLSandboxState(installed: true, tool: true, keychainLink: true))]  // restarted, clean
        await store.checkSandboxAgain(S)
        await store.sandboxWaits[S]?.value
        #expect(store.sandboxChecks[S] == nil && transport.reads == 1)

        (store, transport, _) = make()
        transport.script = [.state(kept("recovery-2", "running"))]  // restarted: recovery is this journal's job now
        transport.rest = { _ in .state(cleaned("recovery-2")) }
        await store.checkSandboxAgain(S)
        await settle()
        await store.sandboxWaits[S]?.value
        #expect(transport.posts == [S] && store.sandboxChecks[S] == .cleaned(job: "recovery-2", report: "removed"))
    }

    @Test func aWaitOutlivesARefreshAndANewCheckReplacesAFinishedOne() async {
        let (store, transport, _) = make()
        let gate = SandboxGate()
        transport.readGate = gate
        transport.gated = { $0 == 0 }  // the wait's first read is held; the refreshes' reads are not
        transport.rest = { _ in .state(kept("j1", "running")) }
        await store.checkSandboxAgain(S)
        await settle()
        let wait = store.sandboxWaits[S]
        await store.refresh()  // the panel's refresh, twice: neither cancels the wait
        await store.refresh()
        #expect(store.sandboxWaits[S] == wait && wait?.isCancelled == false && store.sandboxChecks[S] == .waiting(job: "j1"))
        transport.rest = { _ in .state(kept("j1", "done", report: "kept: the removal couldn't be confirmed")) }
        gate.release()
        await wait?.value
        #expect(store.sandboxChecks[S] == .finished(job: "j1", report: "kept: the removal couldn't be confirmed"))
        store.closeSandboxCheck(S)  // only a cleaned-up line can be closed
        #expect(store.sandboxChecks[S] != nil)
        transport.postAnswers = [.success("j2")]
        transport.rest = { _ in .state(cleaned("j2")) }
        await store.checkSandboxAgain(S)
        await store.sandboxWaits[S]?.value
        #expect(store.sandboxChecks[S] == .cleaned(job: "j2", report: "removed"))
        store.closeSandboxCheck(S)
        #expect(store.sandboxChecks[S] == nil)
    }

    /// Aura's post-build review: the poll's read must never hold the terminal's poll. `pollSandbox`
    /// returns at once with its read still suspended, starts no second read meanwhile, and stands
    /// aside while a wait is on.
    @Test func thePollsReadNeverHoldsItsCaller() async {
        let (store, transport, _) = make()
        let gate = SandboxGate()
        transport.readGate = gate
        transport.rest = { _ in .state(kept("j1", "done", report: "kept: busy")) }
        store.pollSandbox()  // not awaited: the terminal's poll goes on to its next tick
        store.pollSandbox()
        await settle()
        #expect(transport.reads == 1 && store.sandbox == nil)  // one read, still suspended
        gate.release()
        await settle()
        #expect(store.sandbox?.journals.count == 1)
        store.pollSandbox()  // the first has ended: the next tick reads again
        await settle()
        #expect(transport.reads == 2)
        // While a wait follows a job it reads the state itself every 2 seconds: the poll adds none.
        transport.readGate = SandboxGate()
        await store.checkSandboxAgain(S)
        await settle()
        let during = transport.reads
        store.pollSandbox()
        await settle()
        #expect(transport.reads == during && store.sandboxChecks[S]?.busy == true)
        transport.rest = { _ in .state(cleaned("j1")) }
        transport.readGate?.release()
        await store.sandboxWaits[S]?.value
    }

    @Test func theStateIsReadAboutEveryFiveSecondsWhileASessionRuns() {
        let due = (0..<60).filter { HOLStore.sandboxReadDue(tick: $0) }
        #expect(due == [14, 29, 44, 59])  // every 15th tick of 350 ms
    }
}
