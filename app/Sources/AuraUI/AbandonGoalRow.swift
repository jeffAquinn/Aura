import AuraKit
import SwiftUI

/// "Abandon goal" (P8): the user's way out of a plan they approved. It shows above the terminal's output while
/// the plan runs, asks first with the files that would be dropped, and keeping the goal is the default.
struct AbandonGoalRow: View {
    let store: HOLStore
    @State private var asked: GoalToAbandon?

    var body: some View {
        HStack {
            Text("Approved plan · \(store.neo?.plan?.tickets.count ?? 0) tickets")
                .foregroundStyle(MatrixTerminalTheme.whiteGreen.opacity(0.78))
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
        .confirmationDialog("Abandon this goal?", isPresented: Binding(get: { asked != nil }, set: { if !$0 { asked = nil } }),
                            titleVisibility: .visible, presenting: asked) { goal in
            Button("Abandon goal", role: .destructive) { Task { await store.abandonGoal(goal) } }
            Button("Keep the goal", role: .cancel) {}.keyboardShortcut(.defaultAction)
        } message: { goal in
            Text(verbatim: goal.message)  // file names as they are
        }
    }
}
