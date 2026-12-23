import Foundation
import Testing
@testable import AuraKit

/// Security T6: the user's private, read-only case in the Observer. The server builds it
/// (src/aura/security_case.py); the app shows it only when the user asks, and takes it off the
/// screen before it carries out any action of Neo's in its own window.
@MainActor
struct SecurityCaseTests {
    private let decoder: JSONDecoder = {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }()

    /// As GET /v1/security/cases answers (tests/test_security_case.py pins the same shape).
    static let reply = #"""
    {"state": "active", "cases": [{"id": "0a1b2c3d", "file": "Projects/report.md", "present": true,
      "flagged": "2026-12-23T18:04:11Z", "source": "You flagged this file.",
      "affected": {"known": true, "work": [{"kind": "Conversation", "count": 1}, {"kind": "Developer job", "count": 2}]},
      "stops": {"confirmed": [{"kind": "Developer job", "count": 1}], "pending": [{"kind": "Developer job", "count": 1}],
                "uncertain": [{"kind": "Conversation", "count": 1}]},
      "blocked_outputs": {"count": 1, "files": ["_scratch/summary.md"]},
      "sends": {"confirmed": [{"destination": "model:anthropic", "count": 2}], "possible": [{"destination": "engine:openai", "count": 1}],
                "failed": [], "note": "An empty list is not proof."},
      "sync": {"state": "likely", "note": "This file may already be on another machine."},
      "earlier_use": "Reads from before Aura kept records are unknown.",
      "remaining_access": [{"name": "HOL Terminal", "note": "Your own shell has the whole Vault."}]}]}
    """#

    private func list() throws -> SecurityCaseList {
        try decoder.decode(SecurityCaseList.self, from: Data(Self.reply.utf8))
    }

    @Test func aCaseIsReadAsTheServerSendsIt() throws {
        let found = try list()
        #expect(found.state == .active && found.cases.count == 1)
        let one = found.cases[0]
        #expect(one.file == "Projects/report.md" && one.present == true && one.affected.known && found.otherStops.isEmpty)
        #expect(one.placeLine == "A file is at the place where you flagged it. Aura leaves it there.")
        #expect(one.stops.pending == [SecurityCase.Count(kind: "Developer job", count: 1)])
        #expect(one.blockedOutputs.count == 1 && one.blockedOutputs.files == ["_scratch/summary.md"])
        #expect(one.sends.confirmed == [SecurityCase.Send(destination: "model:anthropic", count: 2)])
        #expect(one.remainingAccess.map(\.name) == ["HOL Terminal"])
    }

    @Test func theHeadlineSaysWhatIsHeldStoppedAndStillWaiting() throws {
        let one = try list().cases[0]
        #expect(one.title == "Held: Projects/report.md")
        #expect(one.headline == "3 pieces of work reached · 1 stopped · 1 stop pending · 1 stop not confirmed")
        let lost = try decoder.decode(SecurityCase.self, from: Data(#"""
        {"id": "0a1b2c3d", "file": null, "present": false, "flagged": "2026-12-23T18:04:11Z", "source": "You flagged this file.",
         "affected": {"known": false, "work": []}, "stops": {"confirmed": [], "pending": [], "uncertain": []},
         "blocked_outputs": {"count": null, "files": []},
         "sends": {"confirmed": [], "possible": [], "failed": [], "note": "They can't be shown."},
         "sync": {"state": "unknown", "note": "Aura can't tell."}, "earlier_use": "Unknown.", "remaining_access": []}
        """#.utf8))
        #expect(lost.title == "Held: a file that is no longer at its place")
        #expect(lost.headline == "What it reached can't be shown: the records of file use were lost or can't be read")
        #expect(lost.sendsLine == "The sends can't be shown.")  // they were never asked: not "none on record"
        #expect(lost.placeLine.hasPrefix("Nothing is at the place"))
    }

    @Test func sendsThatAreConfirmedAreKeptApartFromThoseThatMayHaveGone() throws {
        let one = try list().cases[0]
        #expect(one.sendsLine == "2 confirmed sends · 1 possible send by the affected work")
        #expect(one.sync.state == "likely")
    }

    @Test func nothingIsShownUntilTheUserAsksAndHidingDropsIt() async throws {
        let fake = FakeTransport()
        fake.securityCaseList = try list()
        let store = SecurityCaseStore()
        store.transport = fake
        #expect(store.hidden && store.list.cases.isEmpty)
        await store.reveal()
        #expect(!store.hidden && store.list.cases.count == 1)
        #expect(store.hide())  // something was on screen
        #expect(store.hidden && store.list.cases.isEmpty)  // dropped, not only covered
        #expect(!store.hide())
    }

    @Test func aRefusedRequestLeavesItHidden() async {
        let fake = FakeTransport()  // no list: the server refuses (as it does while Neo acts in the app)
        let store = SecurityCaseStore()
        store.transport = fake
        await store.reveal()
        #expect(store.hidden && store.list.cases.isEmpty && store.error != nil)
    }

    /// A Show whose answer is still on its way when the page is hidden (Neo's action began) is dropped,
    /// and counts as something showing, so the window gets its pause to redraw (code review).
    @Test func anAnswerThatArrivesAfterAHideIsDropped() async throws {
        let fake = FakeTransport()
        fake.securityCaseList = try list()
        let gate = AsyncStream<Void>.makeStream()
        fake.securityCasesGate = gate.stream
        let store = SecurityCaseStore()
        store.transport = fake
        let showing = Task { await store.reveal() }
        while fake.securityCasesAsked == 0 { await Task.yield() }
        #expect(store.hide())  // nothing drawn yet, but a case is on its way
        gate.continuation.finish()
        await showing.value
        #expect(store.hidden && store.list.cases.isEmpty)
    }

    @Test func nothingIsFetchedOrShownWhileNeoActsInAura() async throws {
        final class Clock: @unchecked Sendable { var now = Date(timeIntervalSince1970: 1_000) }
        let clock = Clock()
        let acting = NeoActing(now: { clock.now })
        let fake = FakeTransport()
        fake.securityCaseList = try list()
        let store = SecurityCaseStore(acting: acting)
        store.transport = fake
        acting.begin()
        await store.reveal()
        #expect(store.hidden && fake.securityCasesAsked == 0)
        acting.end()
        clock.now += 5
        await store.reveal()
        #expect(!store.hidden)
    }

    /// The real wiring: the store puts itself in front of every action of Neo's in Aura's own window.
    @Test func theStoreHidesItselfBeforeNeoActsInAura() async throws {
        final class Transport: ComputerChannel, @unchecked Sendable {
            var actions: [ComputerAction?]
            init(_ actions: [ComputerAction?]) { self.actions = actions }
            func nextComputerAction() async throws -> ComputerAction? { actions.removeFirst() }
            func sendComputerResult(_ result: ComputerResult) async throws {}
        }
        final class Performer: ComputerPerforming, @unchecked Sendable {
            let store: SecurityCaseStore
            var sawHidden: [Bool] = []
            init(_ store: SecurityCaseStore) { self.store = store }
            func perform(_ action: ComputerAction) async -> ComputerResult {
                sawHidden.append(await MainActor.run { store.hidden && store.list.cases.isEmpty })
                return ComputerResult(actionId: action.actionId, ok: true, text: "")
            }
        }
        let acting = NeoActing()
        let fake = FakeTransport()
        fake.securityCaseList = try list()
        let store = SecurityCaseStore(acting: acting)
        store.transport = fake
        store.hideBeforeNeoActs(pause: .milliseconds(1))
        await store.reveal()
        #expect(!store.hidden)
        let performer = Performer(store)
        let transport = Transport([ComputerAction(actionId: "a1", tool: "screenshot", app: NeoActing.auraBundle, apps: [NeoActing.auraBundle])])
        await ComputerActionLoop(transport: { transport }, performer: performer, acting: acting).step()
        #expect(performer.sawHidden == [true] && store.hidden)
    }

    /// Neo may use Aura's own window at The ONE. Before the app carries out any action of his
    /// there (a screenshot is one), whatever the case view shows is taken off the screen.
    @Test func theCaseIsOffTheScreenBeforeNeoActsInAura() async {
        final class Transport: ComputerChannel, @unchecked Sendable {
            var actions: [ComputerAction?]
            init(_ actions: [ComputerAction?]) { self.actions = actions }
            func nextComputerAction() async throws -> ComputerAction? { actions.removeFirst() }
            func sendComputerResult(_ result: ComputerResult) async throws {}
        }
        final class Performer: ComputerPerforming, @unchecked Sendable {
            let order: Order
            init(_ order: Order) { self.order = order }
            func perform(_ action: ComputerAction) async -> ComputerResult {
                order.add("perform \(action.app ?? "")")
                return ComputerResult(actionId: action.actionId, ok: true, text: "")
            }
        }
        final class Order: @unchecked Sendable {
            private let lock = NSLock()
            private var steps: [String] = []
            func add(_ step: String) { lock.withLock { steps.append(step) } }
            var all: [String] { lock.withLock { steps } }
        }
        let order = Order()
        let acting = NeoActing()
        acting.willAct = { order.add("hide") }
        let aura = NeoActing.auraBundle
        let transport = Transport([
            ComputerAction(actionId: "a1", tool: "screenshot", app: "com.apple.dt.Xcode", apps: ["com.apple.dt.Xcode", aura]),
            ComputerAction(actionId: "a2", tool: "screenshot", app: aura, apps: ["com.apple.dt.Xcode", aura]),
        ])
        let loop = ComputerActionLoop(transport: { transport }, performer: Performer(order), acting: acting)
        await loop.step()
        await loop.step()
        #expect(order.all == ["perform com.apple.dt.Xcode", "hide", "perform \(aura)"])
    }
}
