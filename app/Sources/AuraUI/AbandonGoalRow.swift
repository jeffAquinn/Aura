import AuraKit
import SwiftUI

/// "Abandon goal" (P8): the user's way out of a plan they approved. It shows above the terminal's output while
/// the plan runs, asks first with the files that would be dropped, and keeping the goal is the default.
struct AbandonGoalRow: View {
    let store: HOLStore
    @State private var asked: GoalToAbandon?

    var body: some View {
        HStack {
            VStack(alignment: .leading, spacing: 2) {
                Text("Approved plan · \(store.neo?.plan?.tickets.count ?? 0) tickets")
                    .foregroundStyle(MatrixTerminalTheme.whiteGreen.opacity(0.78))
                if let budget = store.neo?.plan?.budget, let progress = budget.progress {
                    Text(progress)
                        .foregroundStyle(budget.isSpent ? Color.orange : MatrixTerminalTheme.whiteGreen.opacity(0.6))
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer()
            Button("Abandon goal…") { Task { asked = await store.goalToAbandon() } }
                .buttonStyle(MatrixTerminalButtonStyle())
                .disabled(!store.canAbandonGoal)
                .opacity(store.canAbandonGoal ? 1 : 0.45)
                .help(!store.canAbandonGoal ? "You can abandon the goal when Create's turn ends, until it ships."
                      : "Ends the plan and drops its unshipped files. You are asked first.")
        }
        .font(.caption)
        .padding(.horizontal, 12).padding(.vertical, 6)
        .background(Color.black.opacity(0.55))
        .sheet(item: $asked) { goal in
            AbandonGoalSheet(goal: goal, keep: { asked = nil }) {
                asked = nil
                Task { await store.abandonGoal(goal) }
            }
        }
    }
}

/// The question, with every file that would be dropped: a system dialog can't scroll, so a long list would
/// have to be cut (Aura's P8 review, finding 1). Return and Escape both keep the goal.
struct AbandonGoalSheet: View {
    let goal: GoalToAbandon
    let keep: () -> Void
    let abandon: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Abandon this goal?").font(.headline)
            Text(goal.dropped).fixedSize(horizontal: false, vertical: true)
            if !goal.files.isEmpty {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 3) {
                        ForEach(goal.files, id: \.self) { path in
                            Text(verbatim: path).font(.callout.monospaced()).textSelection(.enabled)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                    }
                    .padding(8)
                }
                .scrollIndicators(.visible)
                .frame(height: min(220, CGFloat(goal.files.count) * 22 + 24))
                .background(Color.primary.opacity(0.05), in: .rect(cornerRadius: 6))
                .accessibilityLabel("Files that would be dropped")
            }
            Text(goal.kept).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack {
                Spacer()
                Button("Abandon goal", role: .destructive, action: abandon).tint(.red)
                Button("Keep the goal", role: .cancel, action: keep).keyboardShortcut(.defaultAction)
            }
        }
        .padding(18)
        .frame(width: 460)
        .onExitCommand(perform: keep)
    }
}
