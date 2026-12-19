@testable import AuraKit
import Foundation
import Testing
@testable import AuraUI

/// Counts the planning requests; each answers with one line, after a moment.
private final class Sent: AuraTransport, @unchecked Sendable {
    private(set) var plans = 0
    var hang = false
    func planChat(engine: String) -> AsyncThrowingStream<AuraEvent, Error> {
        plans += 1
        if hang { return AsyncThrowingStream { $0.yield(.text("Here.")) } }
        return AsyncThrowingStream { $0.yield(.text("Here.")); $0.yield(.done); $0.finish() }
    }
    func chat(_ text: String) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func approve(_ approvals: [Bool]) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func newConversation() async throws {}
    func warmup() async throws {}
    func health() async throws -> Health { throw URLError(.notConnectedToInternet) }
}

/// P9 and P10: between two cycles of a goal the app sends the server's due request once, when the chat is free, and the
/// user's answer names the goal the card showed.
@MainActor
struct GoalChainTests {
    private func state(due: String = "", complete: String = "", plan: String = "shipped") throws -> NeoOrchestrationState {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        var neo = NeoOrchestrationState(dispatchPolicy: "sequential", humanApprovalRequired: true, mandate: "safe",
                                        budget: nil, threads: nil, agents: [], tasks: [], events: [])
        neo.plan = try decoder.decode(NeoPlanState.self, from: Data("""
        {"state": "\(plan)", "digest": "", "problem": "", "tickets": [], "goal_check": "", "expected_failure": "",
         "goal": {"state": "open", "complete": "\(complete)", "max": 4, "due": "\(due)", "ack": "\(String(repeating: "d", count: 64))",
                         "cycles": [{"cycle": 1, "state": "shipped", "commit": "c0ffee", "goal_check": "passed", "files": 2, "tickets": ["Write the test", "Build it"]}]}}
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
        let store = ChatStore()
        store.transport = sent
        store.setHOLSessionActive(true)
        store.mirrorHOLNeo(try state(due: "learn-1"))
        await store.turnTask?.value
        let goal = try #require(store.holPlan?.goal)  // still due: the server didn't take it
        #expect(store.goalRequestFailed(goal) && GoalChainView.question(goal, failed: true).contains("until you say so"))
        store.retryGoalRequest(goal)
        #expect(sent.plans == 2)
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
        #expect(GoalChainView.question(try #require(complete.goal)).contains("Do you accept?"))
        #expect(complete.goal?.cycles.first?.line == "Cycle 1: shipped · 2 files · whole-goal check passed · commit c0ffee")
        let ticket = NeoPlanTicket(number: 0, title: "t", check: "c", handoff: "Goal: t")
        var next = NeoPlanState(state: "proposed", digest: String(repeating: "a", count: 64), tickets: [ticket], goalCheck: "c", expectedFailure: "e")
        #expect(NeoPlanCard.title(next) == "Trinity's plan · 1 tickets")
        next.goal = complete.goal
        #expect(NeoPlanCard.title(next) == "Trinity's plan · 1 tickets · cycle 2 of at most 4")
    }
}
