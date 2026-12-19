import AuraKit
import SwiftUI

/// P9 (Aura's ruling 14): the goal's earlier cycles, their plans and outcomes, beside the next plan's tickets. Between two
/// cycles it also holds the user's answers. Nothing here is a default button: the goal goes on only as the user says.
struct GoalChainView: View {
    let store: ChatStore
    let goal: NeoGoal
    /// A plan waits on the same card, with its own Approve and Deny.
    let planWaits: Bool
    @Environment(\.chatText) private var chat

    /// What stands between two cycles. `failed`: the last request ended without an answer, `asking`: one runs now.
    static func question(_ goal: NeoGoal, planWaits: Bool = false, failed: Bool = false, asking: Bool = false) -> String? {
        if asking { return "Trinity is answering Aura's request." }
        let draft = goal.due.hasPrefix("learn")
        if failed && planWaits { return draft ? "Trinity hasn't drafted the handoff for the next session. Approving this plan skips the draft." : nil }
        if planWaits { return nil }
        if failed { return "Trinity hasn't answered Aura's last request\(draft ? ", the Learn draft" : ""). Nothing more is asked until you say so." }
        if !goal.complete.isEmpty { return "Trinity says the goal is complete: \(goal.complete) Do you accept?" }
        if !goal.due.isEmpty { return "Aura asks Trinity for the next step when the chat is free." }
        return goal.canContinue ? "Trinity hasn't offered a next plan yet."
            : "This goal has had its \(goal.max) cycles. To go on, stop this session and start a new goal."
    }

    enum Action: String { case complete = "Goal complete", ask = "Ask Trinity now", skip = "Skip the draft and plan the next cycle"
        case next = "Ask for the next plan", notYet = "Not yet: plan the next cycle", end = "End the goal here" }

    /// The answers the card offers, in order. None is a default button.
    static func actions(_ goal: NeoGoal, planWaits: Bool, failed: Bool) -> [Action] {
        let draft = goal.due.hasPrefix("learn")
        var offered: [Action] = goal.complete.isEmpty ? [] : [.complete]
        if failed && (draft || !planWaits) { offered.append(.ask) }  // a draft is no plan: it can come while one waits
        if goal.canContinue && !planWaits {
            if failed && draft { offered.append(.skip) } else if goal.due.isEmpty { offered.append(goal.complete.isEmpty ? .next : .notYet) }
        }
        if goal.complete.isEmpty { offered.append(.end) }
        return offered
    }

    private static func help(_ action: Action) -> String {
        switch action {
        case .complete: "Ends the goal. What shipped stays in Aura_Vault."
        case .ask: "Sends Aura's request again, on the engine chosen in the chat box."
        case .skip: "Aura asks Trinity for the next cycle's plan, without the Learn draft. It waits for your Approve."
        case .next, .notYet: "Aura asks Trinity for the next cycle's plan. It waits for your Approve."
        case .end: "No further cycle is planned, and a plan that waits is dropped. What shipped stays in Aura_Vault."
        }
    }

    private func press(_ action: Action) {
        switch action {
        case .complete: store.answerGoal(goal, "complete")
        case .ask: store.retryGoalRequest(goal)
        case .skip, .next, .notYet: store.answerGoal(goal, "next")
        case .end: store.answerGoal(goal, "end")
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            ForEach(goal.earlier) { cycle in
                DisclosureGroup {
                    ScrollView { EarlierCycleView(cycle: cycle) }.frame(maxHeight: 240)
                } label: { Text(verbatim: cycle.line) }
            }
            if goal.isBetweenCycles {
                let failed = store.goalRequestFailed(goal)
                if let question = Self.question(goal, planWaits: planWaits, failed: failed, asking: store.goalRequestRuns) {
                    Text(verbatim: question).font(chat.font(0.8, weight: .semibold)).fixedSize(horizontal: false, vertical: true)
                }
                HStack {
                    Spacer()
                    ForEach(Self.actions(goal, planWaits: planWaits, failed: failed), id: \.self) { action in
                        Button(action.rawValue) { press(action) }.help(Self.help(action)).disabled(action == .ask && !store.canSend)
                    }
                }
                .disabled(store.decidingHOLPlan)
            }
        }
        .font(chat.font(0.76))
        .accessibilityElement(children: .contain)
        .accessibilityLabel("The goal's cycles")
    }
}

/// One earlier cycle: its plan as the user approved it, word for word, and what came of it.
struct EarlierCycleView: View {
    let cycle: NeoGoal.Cycle
    @Environment(\.chatText) private var chat

    /// What came of the cycle, as the server's record has it.
    static func outcome(_ cycle: NeoGoal.Cycle) -> [String] {
        cycle.outcomes + ["Whole-goal check `\(cycle.goalCommand)`: \(cycle.goalCheck.isEmpty ? "not recorded" : cycle.goalCheck)"]
            + cycle.paths
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            ForEach(Array(cycle.tickets.enumerated()), id: \.offset) { number, ticket in
                DisclosureGroup {
                    Text(verbatim: ticket.handoff).font(chat.font(0.74).monospaced())
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .fixedSize(horizontal: false, vertical: true)
                        .textSelection(.enabled)
                } label: {
                    Text(verbatim: "Ticket \(number): \(ticket.title)").fixedSize(horizontal: false, vertical: true)
                }
            }
            Text("What came of it").fontWeight(.semibold)
            ForEach(Array(Self.outcome(cycle).enumerated()), id: \.offset) { _, line in
                Text(verbatim: line).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}
