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

    static func question(_ goal: NeoGoal, failed: Bool = false) -> String {
        if failed { return "Trinity hasn't taken Aura's last request. Nothing more is asked until you say so." }
        if !goal.complete.isEmpty { return "Trinity says the goal is complete: \(goal.complete) Do you accept?" }
        if !goal.due.isEmpty { return "Aura asks Trinity for the next step when the chat is free." }
        return goal.canContinue ? "Trinity hasn't offered a next plan yet."
            : "This goal has had its \(goal.max) cycles. To go on, stop this session and start a new goal."
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            ForEach(goal.earlier) { cycle in
                DisclosureGroup {
                    VStack(alignment: .leading, spacing: 2) {
                        ForEach(Array(cycle.tickets.enumerated()), id: \.offset) { number, title in
                            Text(verbatim: "Ticket \(number): \(title)").fixedSize(horizontal: false, vertical: true)
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading)
                } label: { Text(verbatim: cycle.line) }
            }
            if goal.isBetweenCycles {
                if !planWaits {
                    Text(verbatim: Self.question(goal, failed: store.goalRequestFailed(goal))).font(chat.font(0.8, weight: .semibold))
                        .fixedSize(horizontal: false, vertical: true)
                }
                HStack {
                    Spacer()
                    if !goal.complete.isEmpty {
                        Button("Goal complete") { store.answerGoal(goal, "complete") }
                            .help("Ends the goal. What shipped stays in Aura_Vault.")
                    }
                    if !planWaits, store.goalRequestFailed(goal) {
                        Button("Ask Trinity now") { store.retryGoalRequest(goal) }
                            .help("Sends Aura's request again, on the engine chosen in the chat box.")
                    }
                    if goal.canContinue, !planWaits, goal.due.isEmpty {
                        Button(goal.complete.isEmpty ? "Ask for the next plan" : "Not yet: plan the next cycle") { store.answerGoal(goal, "next") }
                            .help("Aura asks Trinity for the next cycle's plan. It waits for your Approve.")
                    }
                    if goal.complete.isEmpty {
                        Button("End the goal here") { store.answerGoal(goal, "end") }
                            .help("No further cycle is planned, and a plan that waits is dropped. What shipped stays in Aura_Vault.")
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
