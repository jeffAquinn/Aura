@testable import AuraKit
import Foundation
import Testing
@testable import AuraUI

/// Counts the planning requests; each answers with one line, after a moment.
private final class Sent: AuraTransport, @unchecked Sendable {
    private(set) var plans = 0
    var hang = false
    var fail = false
    func planChat(engine: String) -> AsyncThrowingStream<AuraEvent, Error> {
        plans += 1
        if fail { return AsyncThrowingStream { $0.yield(.error("Claude Code timed out.")); $0.finish() } }
        if hang { return AsyncThrowingStream { $0.yield(.text("Here.")) } }
        return AsyncThrowingStream { $0.yield(.text("Here.")); $0.yield(.done); $0.finish() }
    }
    func chat(_ text: String) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { if !hang { $0.finish() } } }
    func approve(_ approvals: [Bool]) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func newConversation() async throws {}
    func warmup() async throws {}
    func health() async throws -> Health { throw URLError(.notConnectedToInternet) }
}

/// P9 and P10: between two cycles of a goal the app sends the server's due request once, when the chat is free, and the
/// user's answer names the goal the card showed.
@MainActor
struct GoalChainTests {
    private func state(due: String = "", complete: String = "", plan: String = "shipped", paused: Bool = false) throws -> NeoOrchestrationState {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        var neo = NeoOrchestrationState(dispatchPolicy: "sequential", humanApprovalRequired: true, mandate: "safe",
                                        budget: nil, threads: nil, agents: [], tasks: [], events: [])
        neo.plan = try decoder.decode(NeoPlanState.self, from: Data("""
        {"state": "\(plan)", "digest": "", "problem": "", "tickets": [], "goal_check": "", "expected_failure": "",
         "goal": {"state": "open", "complete": "\(complete)", "max": 4, "due": "\(due)", "paused": \(paused), "ack": "\(String(repeating: "d", count: 64))",
                         "cycles": [{"cycle": 1, "state": "shipped", "commit": "c0ffee", "goal_check": "passed", "files": 2,
                                     "goal_command": "python3 -m unittest", "paths": ["Aura/wc.py +1 −0"], "outcomes": ["Build it: passed"],
                                     "tickets": [{"title": "Write the test", "handoff": "Goal: Write the test\\nNon-goals: no tool"}, {"title": "Build it", "handoff": "Goal: Build it"}]}]}}
        """.utf8))
        return neo
    }

    @Test func sendsEachDueRequestOnceAndSaysSoInTheChat() async throws {
        let sent = Sent()
        let store = ChatStore()
        store.transport = sent
        store.setHOLSessionActive(true)
        store.mirrorHOLNeo(try state(due: "learn-1"))
        store.mirrorHOLNeo(try state(due: "learn-1"))  // the next poll
        await store.turnTask?.value
        #expect(sent.plans == 1 && store.items.contains { $0.text.contains("draft the handoff") })
        store.mirrorHOLNeo(try state(due: "cycle-2.0"))
        await store.turnTask?.value
        #expect(sent.plans == 2 && store.items.contains { $0.text.contains("cycle 2 of at most 4") })
        store.mirrorHOLNeo(try state())
        #expect(sent.plans == 2)
    }

    @Test func aRequestThatFindsTheChatBusyGoesWhenTheTurnEnds() async throws {
        let sent = Sent()
        let store = ChatStore()
        store.transport = sent
        store.setHOLSessionActive(true)
        store.mirrorHOLNeo(try state(due: "learn-1"))
        store.mirrorHOLNeo(try state(due: "cycle-2.0"))  // Trinity is still drafting
        #expect(sent.plans == 1)
        for _ in 0..<500 where sent.plans < 2 { try await Task.sleep(for: .milliseconds(5)) }
        #expect(sent.plans == 2)
    }

    @Test func theUsersAnswerCarriesTheGoalTheCardShowed() async throws {
        let store = ChatStore(items: [])
        store.setHOLSessionActive(true)
        store.mirrorHOLNeo(try state(complete: "It counts words."))
        var answers: [String] = []
        store.onGoalAnswer = { _, answer in answers.append(answer); return nil }
        let shown = try #require(store.holPlan?.goal)
        store.answerGoal(try #require(try state().plan?.goal), "end")  // another card
        #expect(answers.isEmpty)
        store.answerGoal(shown, "complete")
        while store.decidingHOLPlan { await Task.yield() }
        #expect(answers == ["complete"])
    }

    /// Code review: the answer's reply brings the next request while the card is still busy with the answer.
    @Test func theRequestThatAnAnswerBringsIsSentOnceTheAnswerIsDone() async throws {
        let sent = Sent()
        let store = ChatStore()
        store.transport = sent
        store.setHOLSessionActive(true)
        store.mirrorHOLNeo(try state(complete: "It counts words."))
        let next = try state(due: "cycle-2.1")
        store.onGoalAnswer = { [weak store] _, _ in store?.mirrorHOLNeo(next); return nil }
        store.answerGoal(try #require(store.holPlan?.goal), "next")
        for _ in 0..<500 where sent.plans < 1 { try await Task.sleep(for: .milliseconds(5)) }
        #expect(sent.plans == 1)
    }

    @Test func aRefusedRequestCanBeSentAgainByTheUser() async throws {
        let sent = Sent()
        sent.fail = true
        let store = ChatStore()
        store.transport = sent
        store.setHOLSessionActive(true)
        store.mirrorHOLNeo(try state(due: "learn-1"))
        await store.turnTask?.value
        let goal = try #require(store.holPlan?.goal)  // still due: the server didn't take it
        #expect(store.goalRequestFailed(goal) && GoalChainView.question(goal, failed: true)?.contains("until you say so") == true)
        sent.fail = false
        store.retryGoalRequest(goal)
        #expect(sent.plans == 2)
        await store.turnTask?.value
        #expect(!store.goalRequestFailed(goal))  // answered: the next poll brings the next one
    }

    /// Aura's review, round 1: the server says the draft is still owed, and the app never sends it by itself.
    @Test func aPausedRequestWaitsForTheUser() async throws {
        let sent = Sent()
        let store = ChatStore()
        store.transport = sent
        store.setHOLSessionActive(true)
        store.mirrorHOLNeo(try state(due: "learn-1", paused: true))
        for _ in 0..<20 { await Task.yield() }
        let goal = try #require(store.holPlan?.goal)
        #expect(sent.plans == 0 && store.goalRequestFailed(goal))
        #expect(GoalChainView.question(goal, failed: true)?.contains("the Learn draft") == true)
        store.retryGoalRequest(goal)
        #expect(sent.plans == 1)
    }

    /// Review of round 1: a waiting plan hid the only way to get an owed draft, and Approve dropped it unsaid.
    @Test func theCardOffersWhatTheStateAllows() throws {
        let owed = try #require(try state(due: "learn-1", paused: true).plan?.goal)
        #expect(GoalChainView.actions(owed, planWaits: false, failed: true) == [.ask, .skip, .end])
        #expect(GoalChainView.actions(owed, planWaits: true, failed: true) == [.ask, .end])
        #expect(GoalChainView.question(owed, planWaits: true, failed: true)?.contains("Approving this plan skips the draft") == true)
        #expect(GoalChainView.actions(owed, planWaits: false, failed: false) == [.end])  // Aura sends it
        let plan = try #require(try state(due: "cycle-2.0", paused: true).plan?.goal)
        #expect(GoalChainView.actions(plan, planWaits: false, failed: true) == [.ask, .end])
        #expect(GoalChainView.actions(try #require(try state().plan?.goal), planWaits: false, failed: false) == [.next, .end])
        #expect(GoalChainView.actions(try #require(try state(complete: "Done.").plan?.goal), planWaits: false, failed: false) == [.complete, .notYet])
        #expect(GoalChainView.question(owed, asking: true) == "Trinity is answering Aura's request.")
    }

    /// The text must not promise a request that only the user can send, also while the chat is busy with something else.
    @Test func aPausedRequestStaysNamedWhileTheChatIsBusy() throws {
        let sent = Sent()
        sent.hang = true
        let store = ChatStore()
        store.transport = sent
        store.setHOLSessionActive(true)
        store.mirrorHOLNeo(try state(due: "learn-1", paused: true))
        let goal = try #require(store.holPlan?.goal)
        #expect(store.send("What did cycle 1 change?") && !store.canSend && !store.goalRequestRuns)  // the user's own turn
        let failed = store.goalRequestFailed(goal)
        let question = GoalChainView.question(goal, failed: failed, asking: store.goalRequestRuns)
        #expect(question == "Trinity hasn't answered Aura's last request, the Learn draft. Nothing more is asked until you say so.")
        #expect(GoalChainView.actions(goal, planWaits: false, failed: failed) == [.ask, .skip, .end])
        store.retryGoalRequest(goal)  // the button is off while the chat is busy, and a press sends nothing
        #expect(sent.plans == 0)
    }

    @Test func aRequestThatRunsIsNeitherFailedNorSentTwice() throws {
        let sent = Sent()
        sent.hang = true
        let store = ChatStore()
        store.transport = sent
        store.setHOLSessionActive(true)
        store.mirrorHOLNeo(try state(due: "learn-1", paused: true))
        let goal = try #require(store.holPlan?.goal)
        store.retryGoalRequest(goal)  // it runs: not failed, and not offered twice
        #expect(!store.canSend && store.goalRequestRuns && !store.goalRequestFailed(goal))
        store.retryGoalRequest(goal)
        #expect(sent.plans == 1)
    }

    @Test func anEarlierCycleShowsItsPlanWholeAndWhatCameOfIt() throws {
        let cycle = try #require(try state().plan?.goal?.cycles.first)
        #expect(cycle.tickets.first?.handoff == "Goal: Write the test\nNon-goals: no tool")
        #expect(EarlierCycleView.outcome(cycle) == ["Build it: passed", "Whole-goal check `python3 -m unittest`: passed", "Aura/wc.py +1 −0"])
    }

    @Test func stopEndsTheRequestsThatWouldFollowByThemselves() async throws {
        let sent = Sent()
        sent.hang = true
        let store = ChatStore()
        store.transport = sent
        store.setHOLSessionActive(true)
        store.mirrorHOLNeo(try state(due: "learn-1"))
        store.stop()
        store.mirrorHOLNeo(try state(due: "cycle-2.0"))
        for _ in 0..<500 where !store.canSend { try await Task.sleep(for: .milliseconds(5)) }
        for _ in 0..<20 { await Task.yield() }
        #expect(store.canSend && sent.plans == 1)
    }

    /// Re-check: the server pauses the chain when New Chat ends a request, so the app must not send the next one.
    @Test func newChatDuringARequestSendsNoOther() async throws {
        let sent = Sent()
        sent.hang = true
        let store = ChatStore()
        store.transport = sent
        store.setHOLSessionActive(true)
        store.mirrorHOLNeo(try state(due: "learn-1"))
        store.mirrorHOLNeo(try state(due: "cycle-2.0"))
        await store.newConversation()
        for _ in 0..<20 { await Task.yield() }
        #expect(store.canSend && sent.plans == 1)
    }

    @Test func theCardSaysWhichCycleAndAsksWithoutDeciding() throws {
        let complete = try #require(try state(complete: "It counts words.").plan)
        #expect(NeoPlanCard.title(complete) == "Cycle 1 of this goal has shipped")
        #expect(GoalChainView.question(try #require(complete.goal))?.contains("Do you accept?") == true)
        #expect(complete.goal?.cycles.first?.line == "Cycle 1: shipped · 2 files · whole-goal check passed · commit c0ffee")
        let ticket = NeoPlanTicket(number: 0, title: "t", check: "c", handoff: "Goal: t")
        var next = NeoPlanState(state: "proposed", digest: String(repeating: "a", count: 64), tickets: [ticket], goalCheck: "c", expectedFailure: "e")
        #expect(NeoPlanCard.title(next) == "Trinity's plan · 1 tickets")
        next.goal = complete.goal
        #expect(NeoPlanCard.title(next) == "Trinity's plan · 1 tickets · cycle 2 of at most 4")
    }
}
