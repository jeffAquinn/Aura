import Foundation
import Testing
@testable import AuraKit

/// Live: the app's own client against a real Aura server, for the plan lines of the Creative Process
/// (T4, T7, T8). It runs only when AURA_LIVE_PORT and AURA_LIVE_TOKEN name a scratch server whose data
/// folder was seeded with a plan (scripts in the session's notes; never the user's own server).
/// AURA_LIVE_PHASE: "gap" (a running plan with one gap) or "stopped" (a plan that stopped itself).
enum LivePlanWire {
    static let port = ProcessInfo.processInfo.environment["AURA_LIVE_PORT"].flatMap(Int.init)
    static let token = ProcessInfo.processInfo.environment["AURA_LIVE_TOKEN"]
    static let phase = ProcessInfo.processInfo.environment["AURA_LIVE_PHASE"] ?? ""
}

@MainActor
@Suite struct LivePlanWireTests {
    private func store() -> ChatStore? {
        guard let port = LivePlanWire.port, let token = LivePlanWire.token else { return nil }
        let store = ChatStore(items: [])
        store.transport = AuraClient(port: port, token: token)
        return store
    }

    @Test(.enabled(if: LivePlanWire.port != nil && LivePlanWire.phase == "gap"))
    func theGapButtonsReachTheServerAndTheLineGoesAway() async throws {
        let store = try #require(store())
        await store.loadActivePlan()
        let plan = try #require(store.activePlan)
        #expect(plan.openGaps.map(\.name) == ["chart_maker"] && plan.openGaps.first?.why == "draw the tide chart")
        #expect(plan.steps.map(\.checkMark) == ["✓", "~", ""])  // proved, done without proof, not run yet
        #expect(PlanProgressLineText.details(plan).contains("s1 [done ✓]"))
        #expect(store.escalatedPlan == nil)

        await store.answerGap(plan.openGaps[0], choice: "python")  // the Use Python button
        let after = try #require(store.activePlan)
        #expect(after.openGaps.isEmpty && after.gaps.first?.choice == "python")
        #expect(after.total == plan.total + 1)  // the step that covers it, with run_python's own card to come
        #expect(after.steps.last?.does.contains("chart_maker") == true)
    }

    @Test(.enabled(if: LivePlanWire.port != nil && LivePlanWire.phase == "stopped"))
    func aPlanThatStoppedItselfShowsItsReasonAndCanBeDismissed() async throws {
        let store = try #require(store())
        await store.loadActivePlan()
        #expect(store.activePlan == nil)
        let stopped = try #require(store.escalatedPlan)
        #expect(stopped.escalated.contains("you denied"))
        #expect(stopped.steps.first?.status == "failed")
        store.dismissEscalated()  // the Dismiss button
        #expect(store.escalatedPlan == nil)
        await store.loadActivePlan()
        #expect(store.escalatedPlan == nil)  // it stays put away while that plan is the newest
    }
}

/// The progress line's tooltip text lives in AuraUI; this mirrors its one rule for AuraKit's test.
enum PlanProgressLineText {
    static func details(_ plan: ActivePlan) -> String {
        plan.steps.map { step in
            "\(step.id) [\(step.status)\(step.checkMark.isEmpty ? "" : " " + step.checkMark)] \(step.does)"
        }.joined(separator: "\n")
    }
}
